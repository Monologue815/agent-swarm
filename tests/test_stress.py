from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import List

from agent_swarm import __version__
from agent_swarm.runner import SwarmRunner
from agent_swarm.store import SwarmStore
from agent_swarm.web_server import SwarmWebServer

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = REPO_ROOT / "bin" / "agent-swarm"


def _close_store(store: SwarmStore) -> None:
    close_fn = getattr(store, "close", None)
    if callable(close_fn):
        close_fn()


class TestV100ConcurrencyStressAndReleaseGates(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.reg_path = self.root / "stress_registry.json"
        self._old_reg = os.environ.get("SWARM_REGISTRY")
        os.environ["SWARM_REGISTRY"] = str(self.reg_path)

    def tearDown(self) -> None:
        if self._old_reg is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = self._old_reg
        self.tmpdir.cleanup()

    def test_20_thread_sqlite_wal_high_contention_torture(self) -> None:
        db_path = self.root / "torture" / ".swarm" / "swarm.db"
        main_store = SwarmStore(db_path)
        try:
            main_store.set_title("20-Thread WAL Contention Torture")
            main_store.create_channel("load", topic="High-contention load channel")
            for k in range(4):
                main_store.add_member(f"waiter-{k}", post_brief=False, channels=["load"])

            num_writers = 16
            msgs_per_writer = 15
            expected_total = num_writers * msgs_per_writer  # 240 messages

            barrier = threading.Barrier(num_writers + 4)
            errors: List[str] = []
            errors_lock = threading.Lock()
            waiter_hits = [False, False, False, False]

            def record_err(label: str, exc: BaseException) -> None:
                with errors_lock:
                    errors.append(f"{label}: {type(exc).__name__}: {exc}")

            def writer_worker(wid: int) -> None:
                st = SwarmStore(db_path)
                try:
                    barrier.wait(timeout=10.0)
                    for i in range(msgs_per_writer):
                        ch = "load" if (wid + i) % 2 == 0 else "main"
                        mention = f" @waiter-{wid}" if (wid < 4 and i == msgs_per_writer // 2) else ""
                        st.post_message(
                            f"writer-{wid}",
                            f"Load burst w={wid} idx={i} token_wal_stress{mention}",
                            channel=ch,
                        )
                except BaseException as exc:
                    record_err(f"writer-{wid}", exc)
                finally:
                    _close_store(st)

            def reader_waiter_worker(rid: int) -> None:
                st = SwarmStore(db_path)
                try:
                    barrier.wait(timeout=10.0)
                    woken = st.wait_for_messages(
                        since=0,
                        viewer=f"waiter-{rid}",
                        mentions_only=True,
                        timeout=12.0,
                        poll_interval=0.03,
                    )
                    if woken and any(f"@waiter-{rid}" in m.text for m in woken):
                        waiter_hits[rid] = True
                    # Exercise concurrent FTS5 search & TUI digest reads under write load
                    for _ in range(4):
                        _ = st.search_messages("token_wal_stress", limit=15)
                        _ = st.get_board_digest(channel="*", message_limit=25)
                except BaseException as exc:
                    record_err(f"waiter-{rid}", exc)
                finally:
                    _close_store(st)

            threads: List[threading.Thread] = []
            for w in range(num_writers):
                threads.append(threading.Thread(target=writer_worker, args=(w,), daemon=True))
            for r in range(4):
                threads.append(threading.Thread(target=reader_waiter_worker, args=(r,), daemon=True))

            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=20.0)
                self.assertFalse(t.is_alive(), "Contention thread timed out")

            self.assertEqual(errors, [], f"Concurrent WAL torture encountered errors: {errors}")
            self.assertEqual(main_store.head_seq(), expected_total)

            all_msgs = main_store.read_messages(since=0, channel="*", limit=expected_total + 50)
            self.assertEqual(len(all_msgs), expected_total)
            self.assertEqual([m.seq for m in all_msgs], list(range(1, expected_total + 1)))
            self.assertTrue(all(waiter_hits), f"Not all concurrent waiters woke cleanly: {waiter_hits}")
        finally:
            _close_store(main_store)

    def test_concurrent_diamond_dag_fan_out_fan_in_stress(self) -> None:
        db_path = self.root / "dag_stress" / ".swarm" / "swarm.db"
        ws_dir = self.root / "dag_ws"
        ws_dir.mkdir()
        store = SwarmStore(db_path)
        runner = SwarmRunner(store, repo_root=ws_dir, max_workers=6, poll_interval=0.02)
        try:
            for name in ("w-root", "w-a", "w-b", "w-c", "w-join", "w-final", "qa"):
                store.add_member(name, mode="spawn", driver="mock", post_brief=False, workspace_path=str(ws_dir))

            store.create_task("t-root", title="Initialize architecture", assignee="w-root")
            store.create_task("t-a", title="Parallel slice A", assignee="w-a", depends_on=["t-root"])
            store.create_task("t-b", title="Parallel slice B", assignee="w-b", depends_on=["t-root"])
            store.create_task("t-c", title="Parallel slice C", assignee="w-c", depends_on=["t-root"])
            store.create_task(
                "t-join",
                title="Fan-in integration stage",
                assignee="w-join",
                depends_on=["t-a", "t-b", "t-c"],
            )
            store.create_task(
                "t-final",
                title="Final release signoff",
                assignee="w-final",
                verifier="qa",
                depends_on=["t-join"],
            )

            runner.start_in_thread()
            # Kick off initial ready task dispatch
            runner.dispatch_ready_tasks()

            invariant_violations: List[str] = []
            deadline = time.monotonic() + 12.0
            all_done = False
            while time.monotonic() < deadline:
                tasks = {t.id: t for t in store.list_tasks()}
                t_join = tasks["t-join"]
                if t_join.dispatched or t_join.status in ("in_progress", "review", "done"):
                    not_done_deps = [d for d in ("t-a", "t-b", "t-c") if tasks[d].status != "done"]
                    if not_done_deps:
                        invariant_violations.append(
                            f"t-join dispatched/active ({t_join.status}) before deps done: {not_done_deps}"
                        )
                if all(t.status == "done" for t in tasks.values()):
                    all_done = True
                    break
                time.sleep(0.02)

            self.assertEqual(invariant_violations, [])
            self.assertTrue(
                all_done,
                f"6-task diamond DAG did not finish in time: {[(t.id, t.status) for t in store.list_tasks()]}",
            )

            tasks_final = {t.id: t for t in store.list_tasks()}
            max_branch_seq = max(
                tasks_final["t-a"].result_seq or 0,
                tasks_final["t-b"].result_seq or 0,
                tasks_final["t-c"].result_seq or 0,
            )
            self.assertGreater(max_branch_seq, tasks_final["t-root"].result_seq or 0)

            # Verify t-join dispatch post occurred strictly after all 3 parallel branches completed
            board = store.read_messages(since=0, channel="*", limit=200)
            join_dispatches = [
                m.seq for m in board if m.sender == "coordinator" and "[task:t-join]" in m.text
            ]
            self.assertEqual(len(join_dispatches), 1)
            self.assertGreater(join_dispatches[0], max_branch_seq)
            self.assertGreater(tasks_final["t-final"].result_seq or 0, tasks_final["t-join"].result_seq or 0)
        finally:
            runner.stop()
            _close_store(store)

    def test_v100_cli_version_cookbook_validate_dag_demo_and_web_version(self) -> None:
        self.assertTrue(__version__ and __version__[0].isdigit())

        # 1. Context-manager support on SwarmStore
        cm_db = self.root / "cm" / ".swarm" / "swarm.db"
        with SwarmStore(cm_db) as cm_store:
            cm_store.set_title("Context Managed Store")
            self.assertEqual(cm_store.get_title(), "Context Managed Store")

        # 2. ./bin/agent-swarm --version outputs current __version__
        env = os.environ.copy()
        env["SWARM_REGISTRY"] = str(self.reg_path)
        ver_proc = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", str(CLI_BIN), "--version"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(ver_proc.returncode, 0, f"--version failed: {ver_proc.stderr}")
        self.assertIn(__version__, ver_proc.stdout + ver_proc.stderr)

        # 3. ./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
        cookbook_file = REPO_ROOT / "examples" / "cookbook_codex_claude.toml"
        self.assertTrue(cookbook_file.is_file(), "examples/cookbook_codex_claude.toml is missing")
        val_proc = subprocess.run(
            [
                sys.executable,
                "-W",
                "error::ResourceWarning",
                str(CLI_BIN),
                "--db",
                str(self.root / "val_db" / "swarm.db"),
                "--repo",
                str(self.root),
                "config",
                "validate",
                "--file",
                str(cookbook_file),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(
            val_proc.returncode,
            0,
            f"cookbook_codex_claude.toml validation failed:\nSTDOUT:\n{val_proc.stdout}\nSTDERR:\n{val_proc.stderr}",
        )

        # 4. /usr/bin/python3 examples/dag_pipeline_demo.py exits 0 cleanly
        dag_demo = REPO_ROOT / "examples" / "dag_pipeline_demo.py"
        self.assertTrue(dag_demo.is_file(), "examples/dag_pipeline_demo.py is missing")
        dag_proc = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", str(dag_demo)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(
            dag_proc.returncode,
            0,
            f"dag_pipeline_demo.py failed:\nSTDOUT:\n{dag_proc.stdout}\nSTDERR:\n{dag_proc.stderr}",
        )
        self.assertTrue(dag_proc.stdout.strip())
        self.assertNotIn("Traceback (most recent call last)", dag_proc.stderr)

        # 5. Web server /api/health & /api/state include version == "1.0.0"
        web_db = self.root / "web_v1" / ".swarm" / "swarm.db"
        with SwarmStore(web_db) as web_store:
            srv = SwarmWebServer(web_store, host="127.0.0.1", port=0)
            srv.start_in_thread()
            try:
                import http.client
                import socket
                from urllib.parse import urlparse

                parsed = urlparse(srv.url)
                for path in ("/api/health", "/api/state"):
                    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
                    try:
                        try:
                            conn.connect()
                        except PermissionError:
                            c_sock, s_sock = socket.socketpair()
                            c_sock.settimeout(5.0)
                            httpd = srv._httpd

                            def _one(ss=s_sock) -> None:
                                try:
                                    httpd.RequestHandlerClass(ss, ("127.0.0.1", 0), httpd)
                                except Exception:
                                    pass
                                finally:
                                    try:
                                        ss.close()
                                    except Exception:
                                        pass

                            threading.Thread(target=_one, daemon=True).start()
                            conn.sock = c_sock

                        conn.request("GET", path)
                        resp = conn.getresponse()
                        payload = json.loads(resp.read().decode("utf-8"))
                        resp.close()
                        self.assertEqual(payload.get("version"), __version__, f"Missing version in {path}: {payload}")
                    finally:
                        conn.close()
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
