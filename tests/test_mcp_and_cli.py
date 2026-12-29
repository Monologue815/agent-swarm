from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = REPO_ROOT / "bin" / "agent-swarm"


def _stop_daemons_for_db(db_path: Path, repo_dir: Path) -> None:
    if db_path.exists() and CLI_BIN.exists():
        subprocess.run(
            [sys.executable, str(CLI_BIN), "--db", str(db_path), "--repo", str(repo_dir), "down"],
            capture_output=True,
            timeout=10,
        )


class TestMCPStdioServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        subprocess.run(["git", "init"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "MCP Test"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "mcp@example.com"],
            cwd=str(self.root),
            check=True,
            capture_output=True,
        )
        self.db_path = self.root / ".swarm" / "swarm.db"
        self._opened_stores: list[Any] = []

    def _open_store(self, path: Optional[Path] = None) -> Any:
        from agent_swarm.store import SwarmStore

        st = SwarmStore(path or self.db_path)
        self._opened_stores.append(st)
        return st

    def tearDown(self) -> None:
        for st in reversed(self._opened_stores):
            if hasattr(st, "close"):
                try:
                    st.close()
                except Exception:
                    pass
        self._opened_stores.clear()
        _stop_daemons_for_db(self.db_path, self.root)
        self.tmpdir.cleanup()

    def _spawn_mcp(self) -> subprocess.Popen:
        env = os.environ.copy()
        env["SWARM_DB"] = str(self.db_path)
        return subprocess.Popen(
            [sys.executable, str(CLI_BIN), "--db", str(self.db_path), "--repo", str(self.root), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

    def test_mcp_newline_delimited_jsonrpc(self) -> None:
        proc = self._spawn_mcp()
        assert proc.stdin is not None and proc.stdout is not None
        try:
            def send_ndjson(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                raw = (json.dumps(payload) + "\n").encode("utf-8")
                proc.stdin.write(raw)
                proc.stdin.flush()
                if "id" not in payload:
                    return None
                line = proc.stdout.readline()
                self.assertTrue(line, "Expected newline-delimited JSON-RPC response on stdout")
                return json.loads(line.decode("utf-8"))

            # 1. initialize
            init_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "unittest", "version": "1.0"},
                    },
                }
            )
            assert init_resp is not None
            self.assertEqual(init_resp["id"], 1)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agent-swarm")
            self.assertIn("tools", init_resp["result"]["capabilities"])
            self.assertIn("resources", init_resp["result"]["capabilities"])

            # notification
            send_ndjson({"jsonrpc": "2.0", "method": "notifications/initialized"})

            # resources/list & resources/read (v0.3.0 MCP Resources)
            res_list = send_ndjson({"jsonrpc": "2.0", "id": 101, "method": "resources/list", "params": {}})
            assert res_list is not None
            uris = {r["uri"] for r in res_list["result"]["resources"]}
            expected_uris = {
                "swarm://board/status",
                "swarm://board/messages",
                "swarm://board/timeline",
                "swarm://board/tasks",
                "swarm://board/stats",
                "swarm://board/checkpoints",
                "swarm://board/hooks",
                "swarm://ui/dashboard",
            }
            self.assertTrue(expected_uris.issubset(uris), f"Missing MCP resources: {uris}")

            for idx_u, uri in enumerate(sorted(expected_uris), start=102):
                r_read = send_ndjson(
                    {"jsonrpc": "2.0", "id": idx_u, "method": "resources/read", "params": {"uri": uri}}
                )
                assert r_read is not None
                contents = r_read["result"]["contents"]
                self.assertGreaterEqual(len(contents), 1)
                self.assertEqual(contents[0]["uri"], uri)
                self.assertTrue(contents[0]["text"])

            # 2. tools/list
            list_resp = send_ndjson({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            assert list_resp is not None
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertEqual(tool_names, {"swarm", "post_message", "read_board", "swarm_wait"})

            # 3. tools/call -> swarm title & join
            title_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "swarm", "arguments": {"action": "title", "title": "NDJSON Swarm"}},
                }
            )
            assert title_resp is not None
            self.assertFalse(title_resp["result"].get("isError", False))

            join_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "swarm",
                        "arguments": {"action": "join", "name": "peer1", "brief": "Joining via MCP"},
                    },
                }
            )
            assert join_resp is not None
            self.assertFalse(join_resp["result"].get("isError", False))

            # 4. post_message
            post_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "post_message",
                        "arguments": {"text": "@peer1 ping over ndjson", "channel": "main"},
                    },
                }
            )
            assert post_resp is not None
            self.assertFalse(post_resp["result"].get("isError", False))

            # 5. read_board
            read_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "read_board", "arguments": {"since": 0}},
                }
            )
            assert read_resp is not None
            read_text = read_resp["result"]["content"][0]["text"]
            self.assertIn("ping over ndjson", read_text)

            # 6. swarm_wait (immediate hit since since=0 and mentions_only=False)
            wait_resp = send_ndjson(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "swarm_wait",
                        "arguments": {"since": 0, "mentions_only": False, "timeout": 1},
                    },
                }
            )
            assert wait_resp is not None
            self.assertFalse(wait_resp["result"].get("isError", False))
            self.assertIn("ping over ndjson", wait_resp["result"]["content"][0]["text"])
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            proc.terminate()
            proc.wait(timeout=5)

    def test_mcp_content_length_framed_jsonrpc(self) -> None:
        proc = self._spawn_mcp()
        assert proc.stdin is not None and proc.stdout is not None
        try:
            def send_framed(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                body = json.dumps(payload).encode("utf-8")
                header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                proc.stdin.write(header + body)
                proc.stdin.flush()
                if "id" not in payload:
                    return None
                content_len: Optional[int] = None
                while True:
                    line = proc.stdout.readline()
                    self.assertTrue(line, "Unexpected EOF reading Content-Length headers from MCP server")
                    decoded = line.decode("ascii", errors="replace").strip()
                    if not decoded:
                        break
                    if decoded.lower().startswith("content-length:"):
                        content_len = int(decoded.split(":", 1)[1].strip())
                self.assertIsNotNone(content_len, "Missing Content-Length header in framed response")
                assert content_len is not None
                resp_body = proc.stdout.read(content_len)
                return json.loads(resp_body.decode("utf-8"))

            init_resp = send_framed(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                }
            )
            assert init_resp is not None
            self.assertEqual(init_resp["id"], 10)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agent-swarm")

            list_resp = send_framed({"jsonrpc": "2.0", "id": 11, "method": "tools/list", "params": {}})
            assert list_resp is not None
            self.assertEqual(len(list_resp["result"]["tools"]), 4)

            status_resp = send_framed(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "swarm", "arguments": {"action": "status"}},
                }
            )
            assert status_resp is not None
            self.assertFalse(status_resp["result"].get("isError", False))

            post_resp = send_framed(
                {
                    "jsonrpc": "2.0",
                    "id": 13,
                    "method": "tools/call",
                    "params": {"name": "post_message", "arguments": {"text": "framed hello"}},
                }
            )
            assert post_resp is not None
            self.assertFalse(post_resp["result"].get("isError", False))

            read_resp = send_framed(
                {
                    "jsonrpc": "2.0",
                    "id": 14,
                    "method": "tools/call",
                    "params": {"name": "read_board", "arguments": {"since": 0}},
                }
            )
            assert read_resp is not None
            self.assertIn("framed hello", read_resp["result"]["content"][0]["text"])

            wait_resp = send_framed(
                {
                    "jsonrpc": "2.0",
                    "id": 15,
                    "method": "tools/call",
                    "params": {"name": "swarm_wait", "arguments": {"since": 0, "mentions_only": False, "timeout": 1}},
                }
            )
            assert wait_resp is not None
            self.assertIn("framed hello", wait_resp["result"]["content"][0]["text"])
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            proc.terminate()
            proc.wait(timeout=5)


class TestCLISubcommands(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name) / "project"
        self.root.mkdir()
        self.fake_home = Path(self.tmpdir.name) / "home"
        self.fake_home.mkdir()
        subprocess.run(["git", "init"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "CLI Test"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "cli@example.com"],
            cwd=str(self.root),
            check=True,
            capture_output=True,
        )
        self.db_path = self.root / ".swarm" / "swarm.db"
        self._opened_stores: list[Any] = []

    def _open_store(self, path: Optional[Path] = None) -> Any:
        from agent_swarm.store import SwarmStore

        st = SwarmStore(path or self.db_path)
        self._opened_stores.append(st)
        return st

    def tearDown(self) -> None:
        for st in reversed(self._opened_stores):
            if hasattr(st, "close"):
                try:
                    st.close()
                except Exception:
                    pass
        self._opened_stores.clear()
        _stop_daemons_for_db(self.db_path, self.root)
        self.tmpdir.cleanup()

    def _run_cli(self, *args: str, env_overrides: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["HOME"] = str(self.fake_home)
        if env_overrides:
            env.update(env_overrides)
        cmd = [sys.executable, str(CLI_BIN), "--db", str(self.db_path), "--repo", str(self.root), *args]
        return subprocess.run(cmd, cwd=str(self.root), env=env, capture_output=True, text=True, timeout=15)

    def test_cli_lifecycle_and_codex_installer(self) -> None:
        # init & title
        r = self._run_cli("init", "--title", "CLI Test Swarm")
        self.assertEqual(r.returncode, 0, f"init failed: {r.stderr}\n{r.stdout}")
        self.assertTrue(self.db_path.exists())

        r = self._run_cli("title", "Renamed CLI Swarm")
        self.assertEqual(r.returncode, 0, f"title failed: {r.stderr}\n{r.stdout}")

        # channel create & list
        r = self._run_cli("channel", "create", "api", "--topic", "API design")
        self.assertEqual(r.returncode, 0, f"channel create failed: {r.stderr}\n{r.stdout}")

        r = self._run_cli("channel", "list")
        self.assertEqual(r.returncode, 0, f"channel list failed: {r.stderr}\n{r.stdout}")
        self.assertIn("api", r.stdout)

        # add worker & join external agent
        r = self._run_cli("add", "mock-worker", "--driver", "mock", "--brief", "Verify CLI add")
        self.assertEqual(r.returncode, 0, f"add failed: {r.stderr}\n{r.stdout}")

        r = self._run_cli("join", "ext-cli", "--channel", "api", "--brief", "External CLI join")
        self.assertEqual(r.returncode, 0, f"join failed: {r.stderr}\n{r.stdout}")

        # join with -- <cmd...>
        r = self._run_cli(
            "join",
            "ext-exec",
            "--",
            sys.executable,
            "-c",
            "import os; print('AGENT=' + os.environ['SWARM_AGENT_NAME'])",
        )
        self.assertEqual(r.returncode, 0, f"join exec failed: {r.stderr}\n{r.stdout}")
        self.assertIn("AGENT=ext-exec", r.stdout)

        # status
        r = self._run_cli("status")
        self.assertEqual(r.returncode, 0, f"status failed: {r.stderr}\n{r.stdout}")
        self.assertIn("mock-worker", r.stdout)
        self.assertIn("ext-cli", r.stdout)

        # post, read, wait
        r = self._run_cli("--as", "coordinator", "post", "@ext-cli check the new endpoint", "--channel", "api")
        self.assertEqual(r.returncode, 0, f"post failed: {r.stderr}\n{r.stdout}")

        r = self._run_cli("read", "--since", "0", "--channel", "api")
        self.assertEqual(r.returncode, 0, f"read failed: {r.stderr}\n{r.stdout}")
        self.assertIn("check the new endpoint", r.stdout)

        r = self._run_cli("--as", "ext-cli", "wait", "--since", "0", "--timeout", "3")
        self.assertEqual(r.returncode, 0, f"wait failed: {r.stderr}\n{r.stdout}")
        self.assertIn("check the new endpoint", r.stdout)

        # plan set & show
        plan_json = json.dumps({"goal": {"title": "CLI Goal", "line": "Verify CLI"}, "threads": []})
        r = self._run_cli("plan", "--json-str", plan_json)
        self.assertEqual(r.returncode, 0, f"plan set failed: {r.stderr}\n{r.stdout}")

        r = self._run_cli("plan", "--show")
        self.assertEqual(r.returncode, 0, f"plan show failed: {r.stderr}\n{r.stdout}")
        self.assertIn("CLI Goal", r.stdout)

        # kill
        r = self._run_cli("kill", "mock-worker")
        self.assertEqual(r.returncode, 0, f"kill failed: {r.stderr}\n{r.stdout}")

        # install codex dry-run vs --write into temp HOME
        codex_cfg = self.fake_home / ".codex" / "config.toml"
        r = self._run_cli("install", "codex")
        self.assertEqual(r.returncode, 0, f"install codex dry-run failed: {r.stderr}\n{r.stdout}")
        self.assertFalse(codex_cfg.exists(), "Dry-run install codex should not write ~/.codex/config.toml")

        r = self._run_cli("install", "codex", "--write")
        self.assertEqual(r.returncode, 0, f"install codex --write failed: {r.stderr}\n{r.stdout}")
        self.assertTrue(codex_cfg.exists(), "install codex --write must create ~/.codex/config.toml")
        cfg_text = codex_cfg.read_text(encoding="utf-8")
        self.assertIn("mcp_servers", cfg_text)
        self.assertIn("agent_swarm", cfg_text)
        self.assertIn("[mcp_servers.agent_swarm.env]", cfg_text)
        self.assertIn("/opt/homebrew/bin", cfg_text)

        # Dual skills directories for Codex App & Codex CLI (~/.codex/skills AND ~/.agents/skills)
        self.assertTrue((self.fake_home / ".codex" / "skills" / "swarm" / "SKILL.md").exists())
        self.assertTrue((self.fake_home / ".codex" / "skills" / "swarm-worker" / "SKILL.md").exists())
        self.assertTrue((self.fake_home / ".agents" / "skills" / "swarm" / "SKILL.md").exists())
        self.assertTrue((self.fake_home / ".agents" / "skills" / "swarm-worker" / "SKILL.md").exists())

        # Clean stop of any started daemons
        r = self._run_cli("down")
        self.assertEqual(r.returncode, 0, f"down failed: {r.stderr}\n{r.stdout}")

    def test_tool_handler_sharding_and_helper_kill_permissions(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        store = self._open_store(self.db_path)
        coord = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        coord.handle_tool(
            "swarm",
            {
                "action": "add",
                "name": "slice",
                "driver": "mock",
                "tasks": ["Part A", "Part B"],
                "brief": "Shared instructions",
            },
        )
        self.assertIsNotNone(store.get_member("slice-1"))
        self.assertIsNotNone(store.get_member("slice-2"))

        worker1 = SwarmToolHandler(store, repo_root=self.root, caller="slice-1", auto_daemon=False, auto_web=False)
        # slice-1 cannot kill coordinator-owned slice-2
        with self.assertRaises((PermissionError, ValueError)):
            worker1.handle_tool("swarm", {"action": "kill", "name": "slice-2"})

        # slice-1 CAN add and kill its own sub-helper
        worker1.handle_tool("swarm", {"action": "add", "name": "sub-helper", "driver": "mock", "brief": "Assist slice-1"})
        self.assertEqual(store.get_member("sub-helper").added_by, "slice-1")
        worker1.handle_tool("swarm", {"action": "kill", "name": "sub-helper"})
        self.assertEqual(store.get_member("sub-helper").status, "killed")

        # Coordinator can kill the whole numbered group
        coord.handle_tool("swarm", {"action": "kill", "name": "slice"})
        self.assertEqual(store.get_member("slice-1").status, "killed")
        self.assertEqual(store.get_member("slice-2").status, "killed")

    def test_diff_logs_and_preset_cli_and_tool_actions(self) -> None:
        from agent_swarm.runner import SwarmRunner
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import PRESETS, SwarmToolHandler

        (self.root / "base.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "base.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Base commit"], cwd=str(self.root), check=True, capture_output=True)

        self.assertIn("codex-claude-cross", PRESETS)
        self.assertIn("parallel-fullstack", PRESETS)
        self.assertIn("review-council", PRESETS)

        # CLI preset list & preset apply with mock driver overrides
        r_list = self._run_cli("preset", "list")
        self.assertEqual(r_list.returncode, 0, f"preset list failed: {r_list.stderr}\n{r_list.stdout}")
        self.assertIn("codex-claude-cross", r_list.stdout)

        r_apply = self._run_cli(
            "preset",
            "apply",
            "codex-claude-cross",
            "--task",
            "write:preset_out.txt:hello preset",
            "--author-driver",
            "mock",
            "--verifier-driver",
            "mock",
        )
        self.assertEqual(r_apply.returncode, 0, f"preset apply failed: {r_apply.stderr}\n{r_apply.stdout}")

        # Stop any background daemon so we can run a deterministic tick_once and inspect diff & logs
        self._run_cli("down")

        store = self._open_store(self.db_path)
        self.assertIsNotNone(store.get_plan())
        members = store.list_members(include_killed=False)
        self.assertGreaterEqual(len(members), 2)

        runner = SwarmRunner(store, repo_root=self.root, poll_interval=0.05)
        runner.tick_once()

        wt_workers = [m for m in store.list_members(include_killed=False) if m.workspace_mode == "worktree"]
        self.assertGreaterEqual(len(wt_workers), 1)
        target_worker = wt_workers[0].name

        # Tool handler diff & logs
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        diff_res = handler.handle_tool("swarm", {"action": "diff", "name": target_worker})
        self.assertTrue(diff_res.get("ok", True))
        self.assertEqual(diff_res.get("worker"), target_worker)

        logs_res = handler.handle_tool("swarm", {"action": "logs", "name": target_worker, "lines": 50})
        self.assertTrue(logs_res.get("ok", True))
        self.assertTrue(logs_res.get("exists"))

        # CLI diff & logs subcommands
        r_diff = self._run_cli("diff", target_worker)
        self.assertEqual(r_diff.returncode, 0, f"cli diff failed: {r_diff.stderr}\n{r_diff.stdout}")

        r_logs = self._run_cli("logs", target_worker, "--lines", "50")
        self.assertEqual(r_logs.returncode, 0, f"cli logs failed: {r_logs.stderr}\n{r_logs.stdout}")
        self.assertIn("Turn", r_logs.stdout)

    def test_v030_cli_seqs_fork_interrupt_model_timeline_and_supervise(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        self._run_cli("init", "--title", "v0.3.0 CLI Test")
        self._run_cli("add", "base-w", "--driver", "mock", "--brief", "Parent context")
        self._run_cli("down")

        # add --fork
        r_fork = self._run_cli("add", "fork-w", "--driver", "mock", "--fork", "base-w", "--brief", "Forked task")
        self.assertEqual(r_fork.returncode, 0, f"add --fork failed: {r_fork.stderr}\n{r_fork.stdout}")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        self.assertIsNotNone(store.get_fork_info("fork-w"))

        # Post messages including a Screenshot: line and test read --seq & timeline
        m_a = store.post_message("coordinator", "Alpha milestone note")
        m_b = store.post_message("coordinator", "Screenshot: /tmp/preview.svg | Architecture preview")
        m_c = store.post_message("coordinator", "Gamma milestone note")

        r_seq = self._run_cli("read", "--seq", str(m_c.seq), "--seq", str(m_a.seq))
        self.assertEqual(r_seq.returncode, 0, f"read --seq failed: {r_seq.stderr}\n{r_seq.stdout}")
        self.assertIn("Alpha milestone note", r_seq.stdout)
        self.assertIn("Gamma milestone note", r_seq.stdout)
        self.assertNotIn("Architecture preview", r_seq.stdout)

        # Tool handler read_board with seqs & timeline action
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        rb = handler.handle_tool("read_board", {"seqs": [m_b.seq]})
        self.assertEqual(len(rb["messages"]), 1)
        self.assertEqual(rb["messages"][0]["seq"], m_b.seq)

        tl_tool = handler.handle_tool("swarm", {"action": "timeline"})
        self.assertTrue(tl_tool.get("ok", True))
        self.assertEqual(len(tl_tool["items"]), 1)
        self.assertEqual(tl_tool["items"][0]["path"], "/tmp/preview.svg")

        r_tl = self._run_cli("timeline")
        self.assertEqual(r_tl.returncode, 0, f"timeline CLI failed: {r_tl.stderr}\n{r_tl.stdout}")
        self.assertIn("/tmp/preview.svg", r_tl.stdout)

        # interrupt --steer
        r_int = self._run_cli("interrupt", "fork-w", "--steer", "Focus on unit tests")
        self.assertEqual(r_int.returncode, 0, f"interrupt --steer failed: {r_int.stderr}\n{r_int.stdout}")
        self._run_cli("down")
        all_texts = [m.text for m in store.read_messages(since=0, channel="*")]
        self.assertTrue(any("[steer]" in t and "Focus on unit tests" in t for t in all_texts))

        # model --driver --quota-fallback
        r_mod = self._run_cli("model", "fork-w", "--driver", "claude", "--quota-fallback", "claude,mock")
        self.assertEqual(r_mod.returncode, 0, f"model --driver failed: {r_mod.stderr}\n{r_mod.stdout}")
        self.assertEqual(store.get_member("fork-w").driver, "claude")
        self.assertEqual(store.get_meta("quota_fallback"), "claude,mock")
        self.assertIsNotNone(store.get_handoff_info("fork-w"))

        # supervise --once
        store.post_message("fork-w", "@coordinator [done] ready for supervisor check")
        r_sup = self._run_cli("supervise", "--driver", "mock", "--once")
        self.assertEqual(r_sup.returncode, 0, f"supervise --once failed: {r_sup.stderr}\n{r_sup.stdout}")
        self._run_cli("down")

    def test_v040_doctor_and_declarative_swarm_toml_config_lifecycle(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        cfg_path = self.root / "swarm.toml"

        # 1. config init (and overwrite protection)
        r_init = self._run_cli("config", "init", "--file", str(cfg_path))
        self.assertEqual(r_init.returncode, 0, f"config init failed: {r_init.stderr}\n{r_init.stdout}")
        self.assertTrue(cfg_path.exists())

        r_init_dup = self._run_cli("config", "init", "--file", str(cfg_path))
        self.assertNotEqual(r_init_dup.returncode, 0, "config init without --overwrite must refuse existing file")

        r_init_ow = self._run_cli("config", "init", "--file", str(cfg_path), "--overwrite")
        self.assertEqual(r_init_ow.returncode, 0)

        # 2. Write declarative swarm.toml, validate, and apply idempotently
        custom_toml = (
            'title = "Declarative CLI Swarm"\n'
            'quota_fallback = "claude,mock"\n\n'
            "[plan.goal]\n"
            'title = "Declarative Rollout"\n'
            'line = "Test swarm.toml apply & export"\n\n'
            "[[channels]]\n"
            'name = "platform"\n'
            'topic = "Platform engineering"\n\n'
            "[[workers]]\n"
            'name = "toml-worker"\n'
            'driver = "mock"\n'
            'channels = ["platform"]\n'
            'brief = "Execute platform checklist"\n'
        )
        cfg_path.write_text(custom_toml, encoding="utf-8")

        r_val = self._run_cli("config", "validate", "--file", str(cfg_path))
        self.assertEqual(r_val.returncode, 0, f"config validate failed: {r_val.stderr}\n{r_val.stdout}")

        r_apply = self._run_cli("config", "apply", "--file", str(cfg_path))
        self.assertEqual(r_apply.returncode, 0, f"config apply failed: {r_apply.stderr}\n{r_apply.stdout}")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        self.assertEqual(store.get_title(), "Declarative CLI Swarm")
        self.assertEqual(store.get_meta("quota_fallback"), "claude,mock")
        self.assertIsNotNone(store.get_member("toml-worker"))
        self.assertTrue(any(c.name == "platform" for c in store.list_channels()))

        # Second apply via SwarmToolHandler is idempotent (skips already-added worker without error)
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        apply2 = handler.handle_tool("swarm", {"action": "config", "op": "apply", "config_path": str(cfg_path)})
        self.assertTrue(apply2.get("ok", True))
        self.assertIn("toml-worker", apply2.get("skipped_workers", []))

        # 3. config export & doctor --repair
        r_exp = self._run_cli("config", "export")
        self.assertEqual(r_exp.returncode, 0, f"config export failed: {r_exp.stderr}\n{r_exp.stdout}")
        self.assertIn("toml-worker", r_exp.stdout)

        doc_tool = handler.handle_tool("swarm", {"action": "doctor", "repair": True})
        self.assertTrue(doc_tool.get("ok", True))
        self.assertTrue(doc_tool.get("checks"))

        r_doc = self._run_cli("doctor", "--repair")
        self.assertEqual(r_doc.returncode, 0, f"doctor --repair failed: {r_doc.stderr}\n{r_doc.stdout}")

    def test_v050_task_dag_cli_mcp_and_config_tasks(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        self._run_cli("init", "--title", "v0.5.0 Task CLI Swarm")

        # 1. CLI task add, list, show, graph, done
        r_t1 = self._run_cli("task", "add", "Design schema", "--id", "t-schema")
        self.assertEqual(r_t1.returncode, 0, f"task add t-schema failed: {r_t1.stderr}\n{r_t1.stdout}")

        r_t2 = self._run_cli("task", "add", "Build service", "--id", "t-svc", "--depends-on", "t-schema")
        self.assertEqual(r_t2.returncode, 0, f"task add t-svc failed: {r_t2.stderr}\n{r_t2.stdout}")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        self.assertEqual(store.get_task("t-schema").status, "pending")
        self.assertEqual(store.get_task("t-svc").status, "blocked")

        r_list = self._run_cli("task", "list")
        self.assertEqual(r_list.returncode, 0, f"task list failed: {r_list.stderr}\n{r_list.stdout}")
        self.assertIn("t-schema", r_list.stdout)
        self.assertIn("t-svc", r_list.stdout)

        r_graph = self._run_cli("task", "graph")
        self.assertEqual(r_graph.returncode, 0, f"task graph failed: {r_graph.stderr}\n{r_graph.stdout}")
        self.assertIn("t-schema", r_graph.stdout)
        self.assertIn("t-svc", r_graph.stdout)

        r_done = self._run_cli("task", "done", "t-schema", "--summary", "Schema finalized")
        self.assertEqual(r_done.returncode, 0, f"task done failed: {r_done.stderr}\n{r_done.stdout}")
        self._run_cli("down")
        self.assertEqual(store.get_task("t-svc").status, "pending")

        # 2. SwarmToolHandler task action & config export/apply with [[tasks]]
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        g_res = handler.handle_tool("swarm", {"action": "task", "op": "graph"})
        self.assertTrue(g_res["ok"])
        self.assertEqual(len(g_res["tasks"]), 2)

        exported = handler.handle_tool("swarm", {"action": "config", "op": "export"})
        self.assertIn("[[tasks]]", exported["toml"])
        self.assertIn("t-svc", exported["toml"])

        # Apply [[tasks]] into a fresh DB via config apply
        fresh_db = self.root / ".swarm" / "fresh_tasks.db"
        fresh_store = self._open_store(fresh_db)
        fresh_handler = SwarmToolHandler(
            fresh_store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False
        )
        apply_res = fresh_handler.handle_tool(
            "swarm", {"action": "config", "op": "apply", "toml_text": exported["toml"]}
        )
        self.assertTrue(apply_res["ok"])
        self.assertIsNotNone(fresh_store.get_task("t-schema"))
        self.assertIsNotNone(fresh_store.get_task("t-svc"))

    def test_v060_search_stats_compact_and_export_cli_and_tools(self) -> None:
        from agent_swarm.runner import SwarmRunner
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        self._run_cli("init", "--title", "v0.6.0 Observability Swarm")
        self._run_cli("add", "obs-worker", "--driver", "mock", "--brief", "Index FTS5 observability_token_42")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        runner = SwarmRunner(store, repo_root=self.root, poll_interval=0.05)
        runner.tick_once()
        store.post_message("coordinator", "Extra chatter message before compaction")

        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)

        # 1. read_board(query=...) & swarm(action="search") & CLI search / read --query
        rb_q = handler.handle_tool("read_board", {"query": "observability_token_42"})
        self.assertTrue(rb_q.get("ok", True))
        self.assertGreaterEqual(len(rb_q["results"]), 1)

        s_tool = handler.handle_tool("swarm", {"action": "search", "query": "observability_token_42"})
        self.assertTrue(s_tool["ok"])
        self.assertGreaterEqual(len(s_tool["results"]), 1)

        r_search = self._run_cli("search", "observability_token_42")
        self.assertEqual(r_search.returncode, 0, f"cli search failed: {r_search.stderr}\n{r_search.stdout}")
        self.assertIn("observability_token_42", r_search.stdout)

        r_read_q = self._run_cli("read", "--query", "observability_token_42")
        self.assertEqual(r_read_q.returncode, 0, f"cli read --query failed: {r_read_q.stderr}\n{r_read_q.stdout}")

        # 2. swarm(action="stats") & CLI stats
        st_tool = handler.handle_tool("swarm", {"action": "stats"})
        self.assertTrue(st_tool["ok"])
        self.assertGreaterEqual(st_tool["total_turns"], 1)

        r_stats = self._run_cli("stats")
        self.assertEqual(r_stats.returncode, 0, f"cli stats failed: {r_stats.stderr}\n{r_stats.stdout}")
        self.assertIn("obs-worker", r_stats.stdout)

        # 3. swarm(action="export") & CLI export
        html_file = self.root / "cli_report.html"
        r_exp = self._run_cli("export", "--format", "html", "--output", str(html_file))
        self.assertEqual(r_exp.returncode, 0, f"cli export html failed: {r_exp.stderr}\n{r_exp.stdout}")
        self.assertTrue(html_file.exists())
        self.assertIn("<html", html_file.read_text(encoding="utf-8").lower())

        # 4. swarm(action="compact") & CLI compact
        r_comp = self._run_cli("compact", "--keep-recent", "1", "--summary", "Compacted via CLI")
        self.assertEqual(r_comp.returncode, 0, f"cli compact failed: {r_comp.stderr}\n{r_comp.stdout}")
        texts = [m.text for m in store.read_messages(since=0, channel="*")]
        self.assertTrue(any("[compact]" in t for t in texts))

    def test_v070_tui_snapshot_and_check_merge_cli_and_tool(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler
        from agent_swarm.tui import render_tui_snapshot

        shared = self.root / "shared_cli.txt"
        shared.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared_cli.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Base shared_cli.txt"], cwd=str(self.root), check=True, capture_output=True)

        self._run_cli("init", "--title", "v0.7.0 TUI & Merge Swarm")
        self._run_cli("add", "clean-cli", "--driver", "mock", "--workspace", "worktree", "--brief", "Clean branch")
        self._run_cli("add", "conf-cli", "--driver", "mock", "--workspace", "worktree", "--brief", "Conflict branch")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        clean_m = store.get_member("clean-cli")
        conf_m = store.get_member("conf-cli")
        assert clean_m is not None and clean_m.workspace_path is not None
        assert conf_m is not None and conf_m.workspace_path is not None

        # Commit non-conflicting file in clean-cli worktree
        (Path(clean_m.workspace_path) / "only_clean.txt").write_text("ok\n", encoding="utf-8")
        subprocess.run(["git", "add", "only_clean.txt"], cwd=clean_m.workspace_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Clean commit"], cwd=clean_m.workspace_path, check=True, capture_output=True)

        # Commit conflicting edits on shared_cli.txt in conf-cli worktree and main repo
        (Path(conf_m.workspace_path) / "shared_cli.txt").write_text("alpha\nCONF_WORKER\ngamma\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared_cli.txt"], cwd=conf_m.workspace_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Worker edit"], cwd=conf_m.workspace_path, check=True, capture_output=True)

        shared.write_text("alpha\nMAIN_REPO\ngamma\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared_cli.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Main edit"], cwd=str(self.root), check=True, capture_output=True)

        # 1. render_tui_snapshot & CLI tui --snapshot
        snap = render_tui_snapshot(store, selected_worker="clean-cli", width=100, height=28, repo_root=self.root)
        self.assertIn("v0.7.0 TUI & Merge Swarm", snap)
        self.assertIn("clean-cli", snap)
        self.assertIn("conf-cli", snap)

        r_tui = self._run_cli("tui", "--snapshot", "--width", "100", "--height", "28")
        self.assertEqual(r_tui.returncode, 0, f"cli tui --snapshot failed: {r_tui.stderr}\n{r_tui.stdout}")
        self.assertIn("v0.7.0 TUI & Merge Swarm", r_tui.stdout)
        self.assertIn("clean-cli", r_tui.stdout)

        # 2. SwarmToolHandler check_merge & CLI check-merge exit codes (0 vs 2)
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        res_clean = handler.handle_tool("swarm", {"action": "check_merge", "name": "clean-cli"})
        self.assertTrue(res_clean["can_merge"])
        self.assertEqual(res_clean["conflicting_files"], [])

        res_conf = handler.handle_tool("swarm", {"action": "check_merge", "name": "conf-cli"})
        self.assertFalse(res_conf["can_merge"])
        self.assertIn("shared_cli.txt", res_conf["conflicting_files"])

        r_cm_ok = self._run_cli("check-merge", "clean-cli")
        self.assertEqual(r_cm_ok.returncode, 0, f"check-merge clean-cli should exit 0: {r_cm_ok.stderr}\n{r_cm_ok.stdout}")

        r_cm_conf = self._run_cli("check-merge", "conf-cli")
        self.assertEqual(r_cm_conf.returncode, 2, f"check-merge conf-cli should exit 2: {r_cm_conf.stderr}\n{r_cm_conf.stdout}")
        self.assertIn("shared_cli.txt", r_cm_conf.stdout + r_cm_conf.stderr)

    def test_v080_policy_verify_and_gated_merge_cli_and_tools(self) -> None:
        from agent_swarm.store import SwarmStore

        (self.root / "seed.txt").write_text("seed\n", encoding="utf-8")
        subprocess.run(["git", "add", "seed.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Seed commit"], cwd=str(self.root), check=True, capture_output=True)

        pass_gate = f'"{sys.executable}" -c "print(\'verify ok\')"'
        fail_gate = f'"{sys.executable}" -c "import sys; sys.exit(1)"'

        self._run_cli("init", "--title", "v0.8.0 Guardrail CLI Swarm")
        r_add = self._run_cli(
            "add",
            "guarded-w",
            "--driver",
            "mock",
            "--workspace",
            "worktree",
            "--own",
            "allowed/**",
            "--verify-cmd",
            pass_gate,
            "--brief",
            "Guarded worktree slice",
        )
        self.assertEqual(r_add.returncode, 0, f"add --own --verify-cmd failed: {r_add.stderr}\n{r_add.stdout}")
        self._run_cli("down")

        store = self._open_store(self.db_path)
        member = store.get_member("guarded-w")
        assert member is not None and member.workspace_path is not None
        wt = Path(member.workspace_path)

        # Write both an in-scope and an out-of-scope file inside worktree
        (wt / "allowed").mkdir()
        (wt / "outside").mkdir()
        (wt / "allowed" / "feature.py").write_text("OK = 1\n", encoding="utf-8")
        (wt / "outside" / "intrusion.py").write_text("BAD = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(wt), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Test guardrail violation"], cwd=str(wt), check=True, capture_output=True)

        # 1. verify & merge both fail (exit 1) due to outside/intrusion.py scope violation
        r_ver_fail = self._run_cli("verify", "guarded-w")
        self.assertEqual(r_ver_fail.returncode, 1, f"verify should exit 1 on scope violation: {r_ver_fail.stdout}")

        r_mrg_block = self._run_cli("merge", "guarded-w")
        self.assertEqual(r_mrg_block.returncode, 1, f"merge should exit 1 on scope violation: {r_mrg_block.stdout}")
        self.assertFalse((self.root / "outside" / "intrusion.py").exists())

        # 2. Expand policy to allow outside/**, set failing verify_cmd -> verify & merge blocked by test gate
        r_pol = self._run_cli(
            "policy",
            "guarded-w",
            "--own",
            "allowed/**",
            "--own",
            "outside/**",
            "--verify-cmd",
            fail_gate,
        )
        self.assertEqual(r_pol.returncode, 0, f"policy update failed: {r_pol.stderr}\n{r_pol.stdout}")

        r_ver_gate_fail = self._run_cli("verify", "guarded-w")
        self.assertEqual(r_ver_gate_fail.returncode, 1)

        r_mrg_gate_block = self._run_cli("merge", "guarded-w")
        self.assertEqual(r_mrg_gate_block.returncode, 1)
        self.assertFalse((self.root / "allowed" / "feature.py").exists())

        # 3. merge --force overrides gate and lands branch into main repo
        r_mrg_force = self._run_cli("merge", "guarded-w", "--force")
        self.assertEqual(r_mrg_force.returncode, 0, f"merge --force failed: {r_mrg_force.stderr}\n{r_mrg_force.stdout}")
        self.assertTrue((self.root / "allowed" / "feature.py").exists())
        self.assertTrue((self.root / "outside" / "intrusion.py").exists())

    def test_v090_mcp_dispatcher_swarms_auth_and_http_installer(self) -> None:
        from agent_swarm.mcp_server import MCPServer
        from agent_swarm.protocol import register_swarm_instance
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        reg_file = self.root / "cli_registry.json"
        env_reg = {"SWARM_REGISTRY": str(reg_file)}

        self._run_cli("init", "--title", "v0.9.0 Hub & Auth Swarm", env_overrides=env_reg)
        store = self._open_store(self.db_path)
        register_swarm_instance(self.db_path, title=store.get_title(), workspace_root=str(self.root), registry_path=reg_file)

        # 1. MCPServer.dispatch_jsonrpc_payload (single, notification -> None, batch -> list, invalid -> -32600)
        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        mcp = MCPServer(handler)

        single = mcp.dispatch_jsonrpc_payload(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        self.assertIsInstance(single, dict)
        self.assertEqual(single["id"], 1)

        notif = mcp.dispatch_jsonrpc_payload({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(notif)

        batch = mcp.dispatch_jsonrpc_payload(
            [
                {"jsonrpc": "2.0", "id": 10, "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/list"},
            ]
        )
        self.assertIsInstance(batch, list)
        self.assertEqual([item["id"] for item in batch], [10, 11])

        invalid = mcp.dispatch_jsonrpc_payload([])
        self.assertIsInstance(invalid, dict)
        self.assertEqual(invalid["error"]["code"], -32600)

        # 2. CLI & Tool auth enable | status | rotate | disable & swarms
        r_en = self._run_cli("auth", "enable", env_overrides=env_reg)
        self.assertEqual(r_en.returncode, 0, f"auth enable failed: {r_en.stderr}\n{r_en.stdout}")
        self.assertTrue(store.is_auth_enabled())
        tok1 = store.get_auth_token()
        assert tok1 is not None

        r_st = self._run_cli("auth", "status", "--reveal", env_overrides=env_reg)
        self.assertEqual(r_st.returncode, 0)
        self.assertIn(tok1, r_st.stdout)

        r_rot = self._run_cli("auth", "rotate", env_overrides=env_reg)
        self.assertEqual(r_rot.returncode, 0)
        tok2 = store.get_auth_token()
        self.assertNotEqual(tok1, tok2)

        r_dis = self._run_cli("auth", "disable", env_overrides=env_reg)
        self.assertEqual(r_dis.returncode, 0)
        self.assertFalse(store.is_auth_enabled())

        r_sw = self._run_cli("swarms", env_overrides=env_reg)
        self.assertEqual(r_sw.returncode, 0, f"cli swarms failed: {r_sw.stderr}\n{r_sw.stdout}")
        self.assertIn("v0.9.0 Hub & Auth Swarm", r_sw.stdout)

        # 3. install codex --http-url http://127.0.0.1:8765/mcp
        r_http_inst = self._run_cli(
            "install",
            "codex",
            "--http-url",
            "http://127.0.0.1:8765/mcp",
            "--write",
            env_overrides=env_reg,
        )
        self.assertEqual(r_http_inst.returncode, 0, f"install codex --http-url failed: {r_http_inst.stderr}\n{r_http_inst.stdout}")
        codex_toml = (self.fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("http://127.0.0.1:8765/mcp", codex_toml)
        self.assertIn("SWARM_AUTH_TOKEN", codex_toml)

    def test_v120_checkpoint_cli_lifecycle(self) -> None:
        from agent_swarm import __version__

        r_ver = self._run_cli("--version")
        self.assertEqual(r_ver.returncode, 0)
        self.assertIn(__version__, r_ver.stdout + r_ver.stderr)

        self._run_cli("init", "--title", "v1.2.0 CLI Checkpoint Swarm")
        self._run_cli("post", "Milestone before CLI checkpoint")

        r_cp = self._run_cli("checkpoint", "create", "cli-cp1", "--label", "Clean milestone")
        self.assertEqual(r_cp.returncode, 0, f"checkpoint create failed: {r_cp.stderr}\n{r_cp.stdout}")

        self._run_cli("post", "Unwanted post after cli-cp1")
        r_ls = self._run_cli("checkpoint", "list")
        self.assertEqual(r_ls.returncode, 0)
        self.assertIn("cli-cp1", r_ls.stdout)

        r_rest = self._run_cli("checkpoint", "restore", "cli-cp1")
        self.assertEqual(r_rest.returncode, 0, f"checkpoint restore failed: {r_rest.stderr}\n{r_rest.stdout}")

        store = self._open_store(self.db_path)
        texts = [m.text for m in store.read_messages(since=0, channel="*")]
        self.assertTrue(any("Milestone before CLI checkpoint" in t for t in texts))
        self.assertFalse(any("Unwanted post after cli-cp1" in t for t in texts))

        r_del = self._run_cli("checkpoint", "delete", "cli-cp1")
        self.assertEqual(r_del.returncode, 0, f"checkpoint delete failed: {r_del.stderr}\n{r_del.stdout}")

    def test_v130_hook_cli_lifecycle(self) -> None:
        self._run_cli("init", "--title", "v1.3.0 CLI Hook Swarm")
        cmd_target = f'"{sys.executable}" -c "print(\'cli_hook_ok\')"'

        r_add = self._run_cli(
            "hook",
            "add",
            "--id",
            "cli-hook1",
            "--kind",
            "command",
            "--target",
            cmd_target,
            "--events",
            "on_done,on_stall",
        )
        self.assertEqual(r_add.returncode, 0, f"hook add failed: {r_add.stderr}\n{r_add.stdout}")

        r_ls = self._run_cli("hook", "list")
        self.assertEqual(r_ls.returncode, 0)
        self.assertIn("cli-hook1", r_ls.stdout)

        r_test = self._run_cli("hook", "test", "cli-hook1", "--event", "on_done")
        self.assertEqual(r_test.returncode, 0, f"hook test failed: {r_test.stderr}\n{r_test.stdout}")

        r_deliv = self._run_cli("hook", "deliveries")
        self.assertEqual(r_deliv.returncode, 0, f"hook deliveries failed: {r_deliv.stderr}\n{r_deliv.stdout}")
        self.assertIn("cli-hook1", r_deliv.stdout)

        r_dis = self._run_cli("hook", "disable", "cli-hook1")
        self.assertEqual(r_dis.returncode, 0, f"hook disable failed: {r_dis.stderr}\n{r_dis.stdout}")

        r_rm = self._run_cli("hook", "delete", "cli-hook1")
        self.assertEqual(r_rm.returncode, 0, f"hook delete failed: {r_rm.stderr}\n{r_rm.stdout}")

    def test_v140_seven_target_installers_and_benchmark_cli(self) -> None:
        from agent_swarm import __version__

        r_ver = self._run_cli("--version")
        self.assertEqual(r_ver.returncode, 0)
        self.assertIn(__version__, r_ver.stdout + r_ver.stderr)

        reg_file = self.root / "v140_registry.json"
        env_reg = {"SWARM_REGISTRY": str(reg_file)}

        # 1. User-scope stdio installers for gemini, windsurf, and opencode (with GUI-safe PATH & skills)
        r_gem = self._run_cli("install", "gemini", "--write", env_overrides=env_reg)
        self.assertEqual(r_gem.returncode, 0, f"install gemini --write failed: {r_gem.stderr}\n{r_gem.stdout}")
        gem_cfg_path = self.fake_home / ".gemini" / "settings.json"
        self.assertTrue(gem_cfg_path.is_file())
        gem_cfg = json.loads(gem_cfg_path.read_text(encoding="utf-8"))
        gem_entry = gem_cfg["mcpServers"]["agent-swarm"]
        self.assertIn("/opt/homebrew/bin", gem_entry["env"]["PATH"])
        self.assertEqual(gem_entry["env"]["PYTHONUNBUFFERED"], "1")
        self.assertTrue((self.fake_home / ".gemini" / "skills" / "swarm" / "SKILL.md").is_file())
        self.assertTrue((self.fake_home / ".gemini" / "skills" / "swarm-worker" / "SKILL.md").is_file())

        r_ws = self._run_cli("install", "windsurf", "--write", env_overrides=env_reg)
        self.assertEqual(r_ws.returncode, 0, f"install windsurf --write failed: {r_ws.stderr}\n{r_ws.stdout}")
        ws_cfg_path = self.fake_home / ".codeium" / "windsurf" / "mcp_config.json"
        self.assertTrue(ws_cfg_path.is_file())
        ws_cfg = json.loads(ws_cfg_path.read_text(encoding="utf-8"))
        ws_entry = ws_cfg["mcpServers"]["agent-swarm"]
        self.assertIn("/opt/homebrew/bin", ws_entry["env"]["PATH"])

        r_oc = self._run_cli("install", "opencode", "--write", env_overrides=env_reg)
        self.assertEqual(r_oc.returncode, 0, f"install opencode --write failed: {r_oc.stderr}\n{r_oc.stdout}")
        oc_cfg_path = self.fake_home / ".config" / "opencode" / "opencode.json"
        self.assertTrue(oc_cfg_path.is_file())
        oc_cfg = json.loads(oc_cfg_path.read_text(encoding="utf-8"))
        oc_entry = oc_cfg["mcp"]["agent-swarm"]
        self.assertEqual(oc_entry["type"], "local")
        self.assertTrue(oc_entry["enabled"])
        self.assertIsInstance(oc_entry["command"], list)
        self.assertIn("/opt/homebrew/bin", oc_entry["environment"]["PATH"])
        self.assertTrue((self.fake_home / ".agents" / "skills" / "swarm" / "SKILL.md").is_file())

        # 2. Project-scope --http-url installers for opencode, gemini, and windsurf
        http_endpoint = "http://127.0.0.1:8765/mcp"
        r_oc_http = self._run_cli(
            "install",
            "opencode",
            "--scope",
            "project",
            "--http-url",
            http_endpoint,
            "--write",
            env_overrides=env_reg,
        )
        self.assertEqual(r_oc_http.returncode, 0, f"install opencode --http-url failed: {r_oc_http.stderr}\n{r_oc_http.stdout}")
        proj_oc = json.loads((self.root / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(proj_oc["mcp"]["agent-swarm"]["type"], "remote")
        self.assertEqual(proj_oc["mcp"]["agent-swarm"]["url"], http_endpoint)
        self.assertTrue(proj_oc["mcp"]["agent-swarm"]["enabled"])

        r_gem_http = self._run_cli(
            "install",
            "gemini",
            "--scope",
            "project",
            "--http-url",
            http_endpoint,
            "--write",
            env_overrides=env_reg,
        )
        self.assertEqual(r_gem_http.returncode, 0, f"install gemini --http-url failed: {r_gem_http.stderr}\n{r_gem_http.stdout}")
        self.assertIn(http_endpoint, (self.root / ".gemini" / "settings.json").read_text(encoding="utf-8"))

        r_ws_http = self._run_cli(
            "install",
            "windsurf",
            "--scope",
            "project",
            "--http-url",
            http_endpoint,
            "--write",
            env_overrides=env_reg,
        )
        self.assertEqual(r_ws_http.returncode, 0, f"install windsurf --http-url failed: {r_ws_http.stderr}\n{r_ws_http.stdout}")
        self.assertIn(http_endpoint, (self.root / ".windsurf" / "mcp.json").read_text(encoding="utf-8"))

        # 3. CLI agent-swarm benchmark (human summary & JSON output)
        self._run_cli("init", "--title", "v1.4.0 CLI Benchmark Swarm", env_overrides=env_reg)
        r_bench = self._run_cli("benchmark", "--messages", "50", "--readers", "2", env_overrides=env_reg)
        self.assertEqual(r_bench.returncode, 0, f"cli benchmark failed: {r_bench.stderr}\n{r_bench.stdout}")
        self.assertTrue(r_bench.stdout.strip())

        r_bench_json = self._run_cli("--json", "benchmark", "--messages", "40", "--readers", "2", env_overrides=env_reg)
        self.assertEqual(
            r_bench_json.returncode,
            0,
            f"cli --json benchmark failed: {r_bench_json.stderr}\n{r_bench_json.stdout}",
        )
        bench_data = json.loads(r_bench_json.stdout)
        self.assertTrue(bench_data["ok"])
        self.assertEqual(bench_data["message_count"], 40)
        self.assertGreater(bench_data["write_msgs_per_sec"], 0.0)

    def test_v150_memory_cli_config_tui_and_ninth_mcp_resource(self) -> None:
        from agent_swarm import __version__
        from agent_swarm.mcp_server import MCPServer
        from agent_swarm.tools import SwarmToolHandler
        from agent_swarm.tui import render_tui_snapshot

        self.assertEqual(__version__, "1.5.0")
        r_ver = self._run_cli("--version")
        self.assertEqual(r_ver.returncode, 0)
        self.assertIn("1.5.0", r_ver.stdout + r_ver.stderr)

        reg_file = self.root / "v150_registry.json"
        env_reg = {"SWARM_REGISTRY": str(reg_file)}
        self._run_cli("init", "--title", "v1.5.0 Shared Memory Swarm", env_overrides=env_reg)

        # 1. CLI memory set (--pin, --tag) -> update v2 -> get -> list -> search -> --unpin
        r_set1 = self._run_cli(
            "memory",
            "set",
            "api.convention",
            "Return JSON envelope with ok boolean",
            "--ns",
            "arch",
            "--pin",
            "--tag",
            "api,json",
            env_overrides=env_reg,
        )
        self.assertEqual(r_set1.returncode, 0, f"memory set failed: {r_set1.stderr}\n{r_set1.stdout}")

        r_set2 = self._run_cli(
            "memory",
            "set",
            "api.convention",
            "Return JSON envelope with ok boolean + ISO timestamps",
            "--ns",
            "arch",
            env_overrides=env_reg,
        )
        self.assertEqual(r_set2.returncode, 0, f"memory set v2 failed: {r_set2.stderr}\n{r_set2.stdout}")

        r_get = self._run_cli("--json", "memory", "get", "api.convention", "--ns", "arch", env_overrides=env_reg)
        self.assertEqual(r_get.returncode, 0, f"memory get failed: {r_get.stderr}\n{r_get.stdout}")
        got_json = json.loads(r_get.stdout)
        self.assertTrue(got_json["found"])
        self.assertEqual(got_json["entry"]["version"], 2)
        self.assertTrue(got_json["entry"]["pinned"])

        r_list = self._run_cli("memory", "list", "--pinned", env_overrides=env_reg)
        self.assertEqual(r_list.returncode, 0)
        self.assertIn("api.convention", r_list.stdout)

        r_search = self._run_cli("memory", "search", "ISO timestamps", env_overrides=env_reg)
        self.assertEqual(r_search.returncode, 0)
        self.assertIn("api.convention", r_search.stdout)

        # 2. TUI header summary shows Mem:<pinned>/<total> & config export/apply preserves [[memory]]
        store = self._open_store(self.db_path)
        tui_snap = render_tui_snapshot(store, width=100, height=26, repo_root=self.root)
        self.assertIn("Mem:1/1", tui_snap)

        handler = SwarmToolHandler(store, repo_root=self.root, caller="coordinator", auto_daemon=False, auto_web=False)
        exp_cfg = handler.handle_tool("swarm", {"action": "config", "op": "export"})
        self.assertIn("[[memory]]", exp_cfg["toml"])
        self.assertIn("api.convention", exp_cfg["toml"])

        # 3. 9th MCP Resource: swarm://board/memory
        mcp = MCPServer(handler)
        res_list = mcp.dispatch_jsonrpc_payload({"jsonrpc": "2.0", "id": 51, "method": "resources/list"})
        assert isinstance(res_list, dict)
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        self.assertIn("swarm://board/memory", uris)
        self.assertGreaterEqual(len(uris), 9)

        res_read = mcp.dispatch_jsonrpc_payload(
            {
                "jsonrpc": "2.0",
                "id": 52,
                "method": "resources/read",
                "params": {"uri": "swarm://board/memory"},
            }
        )
        assert isinstance(res_read, dict)
        mem_payload = json.loads(res_read["result"]["contents"][0]["text"])
        self.assertEqual(len(mem_payload["entries"]), 1)
        self.assertEqual(mem_payload["entries"][0]["key"], "api.convention")

        # 4. --unpin and delete via CLI
        r_unpin = self._run_cli(
            "memory",
            "set",
            "api.convention",
            "Unpinned convention",
            "--ns",
            "arch",
            "--unpin",
            env_overrides=env_reg,
        )
        self.assertEqual(r_unpin.returncode, 0)
        self.assertFalse(store.get_memory("api.convention", namespace="arch").pinned)

        r_del = self._run_cli("memory", "delete", "api.convention", "--ns", "arch", env_overrides=env_reg)
        self.assertEqual(r_del.returncode, 0, f"memory delete failed: {r_del.stderr}\n{r_del.stdout}")
        self.assertIsNone(store.get_memory("api.convention", namespace="arch"))


if __name__ == "__main__":
    unittest.main()
