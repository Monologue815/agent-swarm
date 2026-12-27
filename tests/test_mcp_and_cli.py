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

    def tearDown(self) -> None:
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

            # notification
            send_ndjson({"jsonrpc": "2.0", "method": "notifications/initialized"})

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

    def tearDown(self) -> None:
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

        # Check skill file copied under fake_home/.codex/skills or project/.agents/skills
        skill_files = list(self.fake_home.rglob("SKILL.md")) + list(self.root.rglob("SKILL.md"))
        self.assertGreaterEqual(len(skill_files), 1, "Expected SKILL.md to be installed by install codex --write")

        # Clean stop of any started daemons
        r = self._run_cli("down")
        self.assertEqual(r.returncode, 0, f"down failed: {r.stderr}\n{r.stdout}")

    def test_tool_handler_sharding_and_helper_kill_permissions(self) -> None:
        from agent_swarm.store import SwarmStore
        from agent_swarm.tools import SwarmToolHandler

        store = SwarmStore(self.db_path)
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


if __name__ == "__main__":
    unittest.main()
