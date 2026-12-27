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
        self.assertEqual(__version__, "1.1.0")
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


if __name__ == "__main__":
    unittest.main()
