from __future__ import annotations

import ast
import os
import py_compile
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import List

from agent_swarm.runner import SwarmRunner
from agent_swarm.store import SwarmStore
from agent_swarm.tools import SwarmToolHandler

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestPython39Compatibility(unittest.TestCase):
    def _all_python_files(self) -> List[Path]:
        files: List[Path] = []
        for sub in ("agent_swarm", "examples", "benchmarks", "tests"):
            folder = REPO_ROOT / sub
            if folder.exists():
                files.extend(sorted(folder.rglob("*.py")))
        launcher = REPO_ROOT / "bin" / "agent-swarm"
        if launcher.exists():
            files.append(launcher)
        return files

    def test_py_compile_and_python39_ast_rules(self) -> None:
        files = self._all_python_files()
        self.assertGreaterEqual(len(files), 10, f"Expected all project python files, found: {files}")

        for path in files:
            with self.subTest(file=str(path.relative_to(REPO_ROOT))):
                py_compile.compile(str(path), doraise=True)
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=str(path))

                has_future_annotations = any(
                    isinstance(node, ast.ImportFrom)
                    and node.module == "__future__"
                    and any(alias.name == "annotations" for alias in node.names)
                    for node in tree.body
                )
                self.assertTrue(
                    has_future_annotations,
                    f"{path.relative_to(REPO_ROOT)} is missing 'from __future__ import annotations'",
                )

                for node in ast.walk(tree):
                    # Check no tomllib (3.11+)
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotEqual(alias.name, "tomllib", f"tomllib imported in {path}")
                    elif isinstance(node, ast.ImportFrom):
                        self.assertNotEqual(node.module, "tomllib", f"tomllib imported in {path}")

                    # Check no @dataclass(slots=True) or kw_only=True (3.10+)
                    if isinstance(node, ast.Call):
                        func_name = ""
                        if isinstance(node.func, ast.Name):
                            func_name = node.func.id
                        elif isinstance(node.func, ast.Attribute):
                            func_name = node.func.attr
                        if func_name == "dataclass":
                            for kw in node.keywords:
                                self.assertNotIn(
                                    kw.arg,
                                    ("slots", "kw_only"),
                                    f"Python 3.10+ dataclass({kw.arg}=...) used in {path}",
                                )

                        # Check no runtime isinstance(x, A | B) / issubclass(x, A | B) (3.10+)
                        if func_name in ("isinstance", "issubclass") and len(node.args) >= 2:
                            second_arg = node.args[1]
                            self.assertFalse(
                                isinstance(second_arg, ast.BinOp) and isinstance(second_arg.op, ast.BitOr),
                                f"Python 3.10+ runtime union isinstance/issubclass(x, A | B) used in {path}",
                            )

    def test_all_package_modules_import_cleanly(self) -> None:
        import importlib

        modules = [
            "agent_swarm",
            "agent_swarm.protocol",
            "agent_swarm.store",
            "agent_swarm.workspaces",
            "agent_swarm.adapters",
            "agent_swarm.runner",
            "agent_swarm.tools",
            "agent_swarm.mcp_server",
            "agent_swarm.cli",
            "agent_swarm.tui",
            "agent_swarm.sdk",
            "agent_swarm.web_server",
        ]
        for mod_name in modules:
            with self.subTest(module=mod_name):
                mod = importlib.import_module(mod_name)
                self.assertIsNotNone(mod)


class TestEndToEndSwarmPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.repo_dir = Path(self.tmpdir.name) / "repo"
        self.repo_dir.mkdir()
        subprocess.run(["git", "init"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "E2E Swarm"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "e2e@example.com"],
            cwd=str(self.repo_dir),
            check=True,
            capture_output=True,
        )
        (self.repo_dir / "README.md").write_text("# E2E Project\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Init"], cwd=str(self.repo_dir), check=True, capture_output=True)

        self.db_path = self.repo_dir / ".swarm" / "swarm.db"
        self.store = SwarmStore(self.db_path)
        self.handler = SwarmToolHandler(
            self.store,
            repo_root=self.repo_dir,
            caller="coordinator",
            auto_daemon=False,
            auto_web=False,
        )

    def tearDown(self) -> None:
        if hasattr(self.store, "close"):
            self.store.close()
        self.tmpdir.cleanup()

    def test_multi_agent_worktree_channels_external_join_merge_and_kill(self) -> None:
        # 1. Coordinator sets title, plan, and creates #feature channel
        self.handler.handle_tool("swarm", {"action": "title", "title": "E2E Multi-Agent Pipeline"})
        self.handler.handle_tool(
            "swarm",
            {
                "action": "plan",
                "plan": {
                    "goal": {"title": "Ship Feature", "line": "Worktree author + mock helper + external reviewer"},
                    "threads": [
                        {"name": "feature", "workers": ["wt-author", "ext-reviewer"], "status": "working"},
                        {"name": "docs", "workers": ["doc-helper"], "status": "working"},
                    ],
                },
            },
        )
        self.handler.handle_tool(
            "swarm",
            {"action": "channel", "op": "create", "channel": "feature", "topic": "Feature implementation"},
        )

        # 2. External terminal reviewer joins #feature
        self.handler.handle_tool(
            "swarm",
            {
                "action": "join",
                "name": "ext-reviewer",
                "channels": ["feature"],
                "brief": "External terminal reviewer watching #feature",
            },
        )
        reviewer_start_seq = self.store.head_seq()

        # 3. Custom command script for worktree author: writes & commits feature_mod.py in its git worktree,
        #    and hands off directly to @ext-reviewer in #feature!
        author_script = (
            "import os, subprocess, sys\n"
            "from pathlib import Path\n"
            "from agent_swarm.store import SwarmStore\n"
            "_ = sys.stdin.read()\n"
            "ws = Path.cwd()\n"
            "(ws / 'feature_mod.py').write_text('def greet() -> str:\\n    return \"hello swarm\"\\n', encoding='utf-8')\n"
            "subprocess.run(['git', 'add', 'feature_mod.py'], cwd=str(ws), check=True, capture_output=True)\n"
            "subprocess.run(['git', 'commit', '-m', 'Implement feature_mod.py'], cwd=str(ws), check=True, capture_output=True)\n"
            "store = SwarmStore(os.environ['SWARM_DB'])\n"
            "try:\n"
            "    store.post_message(os.environ['SWARM_AGENT_NAME'], '@ext-reviewer [done] committed feature_mod.py in worktree', channel='feature')\n"
            "finally:\n"
            "    if hasattr(store, 'close'): store.close()\n"
        )
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        runner = SwarmRunner(self.store, repo_root=self.repo_dir, poll_interval=0.05)
        runner.start_in_thread()
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(author_script)}"

            # External terminal thread waiting on #feature for @ext-reviewer mention
            ext_verified = threading.Event()

            def external_reviewer_loop() -> None:
                ext_store = SwarmStore(self.db_path)
                try:
                    cursor = reviewer_start_seq
                    loop_deadline = time.monotonic() + 15.0
                    while time.monotonic() < loop_deadline:
                        remaining = max(0.2, loop_deadline - time.monotonic())
                        woken = ext_store.wait_for_messages(
                            since=cursor,
                            viewer="ext-reviewer",
                            mentions_only=True,
                            timeout=min(3.0, remaining),
                            poll_interval=0.05,
                        )
                        if not woken:
                            continue
                        cursor = max(cursor, woken[-1].seq)
                        if any(m.sender == "wt-author" and "feature_mod.py" in m.text for m in woken):
                            ext_store.post_message(
                                "ext-reviewer",
                                "@coordinator [done] Verified wt-author worktree commit on #feature!",
                                channel="main",
                            )
                            ext_verified.set()
                            return
                finally:
                    if hasattr(ext_store, "close"):
                        ext_store.close()

            ext_thread = threading.Thread(target=external_reviewer_loop, daemon=True)
            ext_thread.start()

            # Spawn Worker 1 (command driver in isolated git worktree!)
            self.handler.handle_tool(
                "swarm",
                {
                    "action": "add",
                    "name": "wt-author",
                    "driver": "command",
                    "workspace": "worktree",
                    "channels": ["feature"],
                    "brief": "Implement feature_mod.py in your worktree and notify @ext-reviewer",
                },
            )

            # Spawn Worker 2 (mock driver in inherit workspace on #main)
            self.handler.handle_tool(
                "swarm",
                {
                    "action": "add",
                    "name": "doc-helper",
                    "driver": "mock",
                    "workspace": "inherit",
                    "brief": "Summarize docs update on #main",
                },
            )

            # Wait for external reviewer to wake up and post @coordinator [done]
            ext_thread.join(timeout=16.0)
            self.assertTrue(ext_verified.is_set(), "External reviewer did not receive @ext-reviewer handoff in time")

            # Wait briefly for doc-helper mock turn to complete too
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if any(m.sender == "doc-helper" for m in self.store.read_messages(since=0, channel="*")):
                    break
                time.sleep(0.05)

            # Verify feature_mod.py is still isolated in worktree before merge
            wt_member = self.store.get_member("wt-author")
            assert wt_member is not None and wt_member.workspace_path is not None
            self.assertTrue((Path(wt_member.workspace_path) / "feature_mod.py").exists())
            self.assertFalse((self.repo_dir / "feature_mod.py").exists())

            # 4. Coordinator lands wt-author's worktree via merge!
            merge_out = self.handler.handle_tool("swarm", {"action": "merge", "name": "wt-author"})
            self.assertTrue((self.repo_dir / "feature_mod.py").exists(), f"Merge did not land file: {merge_out}")

            # 5. Coordinator kills finished workers and verifies worktree cleanup
            wt_dir = Path(wt_member.workspace_path)
            self.handler.handle_tool("swarm", {"action": "kill", "name": "wt-author"})
            self.handler.handle_tool("swarm", {"action": "kill", "name": "doc-helper"})

            self.assertEqual(self.store.get_member("wt-author").status, "killed")
            self.assertEqual(self.store.get_member("doc-helper").status, "killed")
            self.assertFalse(wt_dir.exists(), "Worktree directory should be cleaned up on kill")

            # Verify [done] reached coordinator on board
            final_msgs = self.store.read_messages(since=0, channel="*")
            self.assertTrue(any("@coordinator [done]" in m.text for m in final_msgs))
        finally:
            runner.stop()
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd

    def test_demo_swarm_script_executes_cleanly_without_leaked_daemons(self) -> None:
        demo_script = REPO_ROOT / "examples" / "demo_swarm.py"
        self.assertTrue(demo_script.exists(), "examples/demo_swarm.py does not exist")

        proc = subprocess.run(
            [sys.executable, str(demo_script)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"demo_swarm.py exited with {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertTrue(proc.stdout.strip(), "demo_swarm.py produced empty stdout")
        self.assertNotIn("Traceback (most recent call last)", proc.stderr)


if __name__ == "__main__":
    unittest.main()
