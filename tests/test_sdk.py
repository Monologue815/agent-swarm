from __future__ import annotations

import http.client
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Dict, Tuple
from urllib.parse import urlparse

from agent_swarm import (
    PythonWorkerContext,
    SwarmClient,
    SwarmRPCError,
    __version__,
    clear_python_workers,
    get_python_worker,
    register_python_worker,
    unregister_python_worker,
)
from agent_swarm.store import SwarmStore
from agent_swarm.web_server import SwarmWebServer

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSwarmPythonSDKAndCallableDriver(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.reg_path = self.root / "sdk_registry.json"
        self._old_reg = os.environ.get("SWARM_REGISTRY")
        os.environ["SWARM_REGISTRY"] = str(self.reg_path)
        clear_python_workers()

    def tearDown(self) -> None:
        clear_python_workers()
        if self._old_reg is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = self._old_reg
        self.tmpdir.cleanup()

    def test_local_swarm_client_and_in_process_python_callable_dag(self) -> None:
        self.assertTrue(__version__ and __version__[0].isdigit())
        db_path = self.root / "local_sdk" / ".swarm" / "swarm.db"
        ws_dir = self.root / "local_ws"
        ws_dir.mkdir()

        def analyzer_fn(ctx: PythonWorkerContext) -> str:
            msgs = ctx.read(since=0)
            (ctx.workspace_path / "analysis.txt").write_text(
                f"analyzed {len(msgs)} msgs\n",
                encoding="utf-8",
            )
            # Return string -> auto-posted by SwarmRunner safety net!
            return "@coordinator [done] [task:t-analyze] python_callable_marker_5150 ready"

        def reviewer_fn(ctx: PythonWorkerContext) -> str:
            assert (ctx.workspace_path / "analysis.txt").is_file()
            ctx.post("@coordinator [done] [task:t-review] verified analysis.txt in-process")
            return ""

        with SwarmClient(
            db_path=db_path,
            repo_root=ws_dir,
            agent_name="coordinator",
            auto_daemon=False,
            auto_web=False,
        ) as client:
            client.set_title("Local Python SDK Swarm")
            client.create_channel("sdk", topic="SDK workflow")

            client.register_callable_worker(
                "py-analyzer",
                analyzer_fn,
                channels=["sdk"],
                workspace="inherit",
            )
            client.register_callable_worker(
                "py-reviewer",
                reviewer_fn,
                channels=["sdk"],
                workspace="inherit",
            )
            self.assertIsNotNone(get_python_worker("py-analyzer"))
            self.assertIsNotNone(get_python_worker("py-reviewer"))

            client.create_task(
                "Analyze repository metrics",
                task_id="t-analyze",
                assignee="py-analyzer",
                channel="sdk",
            )
            client.create_task(
                "Review analysis artifact",
                task_id="t-review",
                assignee="py-reviewer",
                channel="sdk",
                depends_on=["t-analyze"],
            )

            # Drive causal ticks until both DAG tasks reach done
            for _ in range(6):
                client.tick()
                graph = client.task_graph()
                by_id = {t["id"]: t for t in graph["tasks"]}
                if by_id["t-analyze"]["status"] == "done" and by_id["t-review"]["status"] == "done":
                    break

            graph = client.task_graph()
            by_id = {t["id"]: t for t in graph["tasks"]}
            self.assertEqual(by_id["t-analyze"]["status"], "done")
            self.assertEqual(by_id["t-review"]["status"], "done")
            self.assertTrue((ws_dir / "analysis.txt").is_file())

            # Exercise point-read, FTS5 search, stats, logs, doctor, and report export
            a_seq = by_id["t-analyze"]["result_seq"]
            self.assertIsNotNone(a_seq)
            point = client.read(seqs=[int(a_seq)])
            self.assertEqual(len(point["messages"]), 1)

            hits = client.search("python_callable_marker_5150")
            self.assertGreaterEqual(len(hits["results"]), 1)

            stats = client.stats()
            self.assertGreaterEqual(stats["total_turns"], 2)

            log_res = client.logs("py-analyzer", lines=30)
            self.assertTrue(log_res["exists"])

            doc = client.doctor()
            self.assertIn("checks", doc)

            rep = client.export_report(fmt="markdown")
            self.assertIn("Local Python SDK Swarm", rep["content"])

        # Registry helpers cleanup check
        register_python_worker("temp-fn", analyzer_fn)
        self.assertTrue(unregister_python_worker("temp-fn"))
        self.assertIsNone(get_python_worker("temp-fn"))

    def test_remote_http_mcp_swarm_client_with_bearer_auth(self) -> None:
        db_path = self.root / "remote_sdk" / ".swarm" / "swarm.db"
        with SwarmStore(db_path) as store:
            tok = store.ensure_auth_token()
            store.set_auth_enabled(True)
            srv = SwarmWebServer(store, host="127.0.0.1", port=0, require_auth=True)
            srv.start_in_thread()
            try:
                parsed = urlparse(srv.url)

                def sandbox_safe_transport(
                    url: str,
                    body: bytes,
                    headers: Dict[str, str],
                ) -> Tuple[int, bytes]:
                    u = urlparse(url)
                    path = u.path + (f"?{u.query}" if u.query else "")
                    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
                    try:
                        try:
                            conn.connect()
                        except PermissionError:
                            c_sock, s_sock = socket.socketpair()
                            c_sock.settimeout(5.0)
                            httpd = srv._httpd

                            def _serve_once(ss=s_sock) -> None:
                                try:
                                    httpd.RequestHandlerClass(ss, ("127.0.0.1", 0), httpd)
                                except Exception:
                                    pass
                                finally:
                                    try:
                                        ss.close()
                                    except Exception:
                                        pass

                            threading.Thread(target=_serve_once, daemon=True).start()
                            conn.sock = c_sock

                        req_headers = dict(headers)
                        req_headers["Content-Length"] = str(len(body))
                        conn.request("POST", path, body=body, headers=req_headers)
                        resp = conn.getresponse()
                        raw = resp.read()
                        status_code = resp.status
                        resp.close()
                        return status_code, raw
                    finally:
                        conn.close()

                # 1. Invalid Bearer token raises SwarmRPCError (401)
                with SwarmClient(
                    http_url=f"{srv.url}/mcp",
                    auth_token="invalid-token",
                    agent_name="sdk-bot",
                    http_transport=sandbox_safe_transport,
                ) as bad_client:
                    with self.assertRaises(SwarmRPCError):
                        bad_client.status()

                # 2. Valid Bearer token succeeds and propagates X-Swarm-Agent caller identity
                with SwarmClient(
                    http_url=f"{srv.url}/mcp",
                    auth_token=tok,
                    agent_name="sdk-bot",
                    http_transport=sandbox_safe_transport,
                ) as remote:
                    remote.set_title("Remote HTTP MCP Client Swarm")
                    st = remote.status()
                    self.assertEqual(st["title"], "Remote HTTP MCP Client Swarm")

                    posted = remote.post("Sent via remote SwarmClient over /mcp!")
                    msg_obj = posted.get("message") or posted
                    seq_id = int(msg_obj["seq"])
                    stored_msg = store.get_message(seq_id)
                    assert stored_msg is not None
                    self.assertEqual(stored_msg.sender, "sdk-bot")
                    self.assertIn("Sent via remote SwarmClient", stored_msg.text)

                    res_payload = remote.read_resource("swarm://board/status")
                    self.assertIn("Remote HTTP MCP Client Swarm", str(res_payload))
            finally:
                srv.stop()

    def test_sdk_quickstart_example_executes_cleanly(self) -> None:
        quickstart = REPO_ROOT / "examples" / "sdk_quickstart.py"
        self.assertTrue(quickstart.is_file(), "examples/sdk_quickstart.py is missing")

        env = os.environ.copy()
        env["SWARM_REGISTRY"] = str(self.reg_path)
        proc = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", str(quickstart)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"examples/sdk_quickstart.py failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertTrue(proc.stdout.strip())
        self.assertNotIn("Traceback (most recent call last)", proc.stderr)

    def test_v120_sdk_combined_db_and_git_worktree_time_travel_rollback(self) -> None:
        from agent_swarm.workspaces import WorkspaceManager

        repo_dir = self.root / "sdk_time_travel_repo"
        repo_dir.mkdir()
        subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "SDK Test"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "sdk@example.com"],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
        )
        (repo_dir / "README.md").write_text("# SDK Repo\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Init"], cwd=str(repo_dir), check=True, capture_output=True)

        db_path = repo_dir / ".swarm" / "swarm.db"
        wt_path_str = ""
        branch_name = ""
        with SwarmClient(
            db_path=db_path,
            repo_root=repo_dir,
            agent_name="coordinator",
            auto_daemon=False,
            auto_web=False,
        ) as client:
            client.set_title("SDK Time-Travel Swarm")
            add_res = client.add_worker("wt-sdk", "Build v1", driver="mock", workspace="worktree")
            created_list = add_res.get("added") or [add_res.get("member")]
            wt_info = created_list[0]
            wt_path_str = wt_info["workspace_path"]
            branch_name = wt_info["branch_name"]
            wt_path = Path(wt_path_str)

            # Commit v1 inside wt-sdk worktree
            (wt_path / "feature.txt").write_text("v1-clean\n", encoding="utf-8")
            subprocess.run(["git", "add", "feature.txt"], cwd=wt_path_str, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "v1 clean"], cwd=wt_path_str, check=True, capture_output=True)

            cp_out = client.create_checkpoint("cp-v1", label="Verified v1 DB + Worktree")
            cp_obj = cp_out.get("checkpoint") or cp_out
            self.assertEqual(cp_obj["id"], "cp-v1")

            # Mutate both SQLite DB and worktree Git history
            client.create_task("Bad experimental task", task_id="t-bad")
            client.post("Rogue experimental message")
            (wt_path / "feature.txt").write_text("v2-broken\n", encoding="utf-8")
            subprocess.run(["git", "add", "feature.txt"], cwd=wt_path_str, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "v2 broken"], cwd=wt_path_str, check=True, capture_output=True)
            (wt_path / "untracked.tmp").write_text("dirty\n", encoding="utf-8")

            # Single-call combined DB + Git worktree rollback
            rest = client.restore_checkpoint("cp-v1", restore_git=True)
            self.assertTrue(rest["ok"])
            self.assertEqual(client.task_graph()["tasks"], [])
            self.assertEqual((wt_path / "feature.txt").read_text(encoding="utf-8"), "v1-clean\n")
            self.assertFalse((wt_path / "untracked.tmp").exists())

            cps = client.list_checkpoints()
            cp_list = cps.get("checkpoints") if isinstance(cps, dict) else cps
            self.assertGreaterEqual(len(cp_list), 2)
            del_res = client.delete_checkpoint("cp-v1")
            self.assertTrue(del_res.get("deleted", True))

        if wt_path_str:
            WorkspaceManager(repo_dir).cleanup("wt-sdk", "worktree", wt_path_str, branch_name)

    def test_v130_sdk_hooks_and_auto_checkpoint_trigger(self) -> None:
        db_path = self.root / "sdk_hooks" / ".swarm" / "swarm.db"
        ws_dir = self.root / "sdk_hooks_ws"
        ws_dir.mkdir()
        cmd_target = f'"{sys.executable}" -c "print(\'sdk_hook_ping\')"'

        with SwarmClient(
            db_path=db_path,
            repo_root=ws_dir,
            agent_name="coordinator",
            auto_daemon=False,
            auto_web=False,
        ) as client:
            client.set_title("SDK Lifecycle Hooks Swarm")
            h_res = client.add_hook(
                hook_id="sdk-hook",
                events=["on_done", "on_checkpoint"],
                kind="command",
                target=cmd_target,
            )
            self.assertTrue(h_res.get("ok", True))

            # Creating a checkpoint automatically triggers on_checkpoint hook
            client.create_checkpoint("cp-hook-trig", label="Trigger hook")
            # Explicit test_hook triggers on_done
            t_res = client.test_hook("sdk-hook", event="on_done")
            self.assertTrue(t_res.get("ok", True))

            delivs_out = client.hook_deliveries("sdk-hook")
            delivs = delivs_out.get("deliveries") if isinstance(delivs_out, dict) else delivs_out
            self.assertGreaterEqual(len(delivs), 2)
            self.assertTrue(all(d["ok"] for d in delivs))

            rm_res = client.delete_hook("sdk-hook")
            self.assertTrue(rm_res.get("deleted", True))

    def test_v140_sdk_benchmark_and_standalone_bench_script(self) -> None:
        import json

        db_path = self.root / "sdk_bench" / ".swarm" / "swarm.db"
        ws_dir = self.root / "sdk_bench_ws"
        ws_dir.mkdir()

        with SwarmClient(
            db_path=db_path,
            repo_root=ws_dir,
            agent_name="coordinator",
            auto_daemon=False,
            auto_web=False,
        ) as client:
            res = client.benchmark(message_count=50, reader_threads=2)
            self.assertTrue(res["ok"], f"SwarmClient.benchmark failed: {res}")
            self.assertEqual(res["message_count"], 50)
            self.assertGreater(res["write_msgs_per_sec"], 0.0)
            self.assertGreater(res["point_read_ops_per_sec"], 0.0)
            self.assertGreater(res["fts_search_ops_per_sec"], 0.0)
            self.assertGreaterEqual(res["checkpoint_ms"], 0.0)

        bench_script = REPO_ROOT / "benchmarks" / "bench_swarm.py"
        self.assertTrue(bench_script.is_file(), "benchmarks/bench_swarm.py is missing")

        env = os.environ.copy()
        isolated_reg = self.root / "bench_script_registry.json"
        env["SWARM_REGISTRY"] = str(isolated_reg)

        proc_human = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", str(bench_script), "--messages", "80"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc_human.returncode,
            0,
            f"benchmarks/bench_swarm.py failed:\nSTDOUT:\n{proc_human.stdout}\nSTDERR:\n{proc_human.stderr}",
        )
        self.assertTrue(proc_human.stdout.strip())
        self.assertNotIn("Traceback (most recent call last)", proc_human.stderr)

        proc_json = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", str(bench_script), "--messages", "60", "--json"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc_json.returncode,
            0,
            f"benchmarks/bench_swarm.py --json failed:\nSTDOUT:\n{proc_json.stdout}\nSTDERR:\n{proc_json.stderr}",
        )
        parsed = json.loads(proc_json.stdout)
        self.assertIsInstance(parsed, dict)
        self.assertTrue(parsed.get("ok", True))

    def test_v150_sdk_memory_crud_and_resource(self) -> None:
        db_path = self.root / "sdk_mem" / ".swarm" / "swarm.db"
        ws_dir = self.root / "sdk_mem_ws"
        ws_dir.mkdir()

        with SwarmClient(
            db_path=db_path,
            repo_root=ws_dir,
            agent_name="coordinator",
            auto_daemon=False,
            auto_web=False,
        ) as client:
            s1 = client.set_memory(
                "arch.storage",
                "SQLite WAL + FTS5",
                namespace="core",
                tags=["sqlite", "wal"],
                pinned=True,
            )
            e1 = s1.get("entry") or s1
            self.assertEqual(e1["version"], 1)
            self.assertTrue(e1["pinned"])

            s2 = client.set_memory(
                "arch.storage",
                "SQLite WAL + FTS5 + Online Backup Checkpoints",
                namespace="core",
            )
            e2 = s2.get("entry") or s2
            self.assertEqual(e2["version"], 2)
            self.assertTrue(e2["pinned"])

            got = client.get_memory("arch.storage", namespace="core")
            got_entry = got.get("entry") if isinstance(got, dict) and "entry" in got else got
            assert got_entry is not None
            self.assertEqual(got_entry["version"], 2)

            listed = client.list_memory(pinned_only=True)
            entries = listed.get("entries") if isinstance(listed, dict) else listed
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["key"], "arch.storage")

            searched = client.search_memory("Checkpoints wal")
            s_entries = searched.get("entries") if isinstance(searched, dict) else searched
            self.assertEqual(len(s_entries), 1)

            res_mem = client.read_resource("swarm://board/memory")
            self.assertIn("arch.storage", str(res_mem))

            deleted = client.delete_memory("arch.storage", namespace="core")
            self.assertTrue(deleted.get("deleted", True))
            after_get = client.get_memory("arch.storage", namespace="core")
            if isinstance(after_get, dict) and "found" in after_get:
                self.assertFalse(after_get["found"])


if __name__ == "__main__":
    unittest.main()
