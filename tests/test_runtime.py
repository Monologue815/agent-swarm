from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from agent_swarm.adapters import (
    AdapterResult,
    ClaudeAdapter,
    CodexAdapter,
    CommandAdapter,
    MockAdapter,
    build_gui_safe_path,
    build_worker_prompt,
    get_adapter,
    list_available_drivers,
)
from agent_swarm.runner import (
    CoordinatorSupervisor,
    SwarmRunner,
    discover_swarms,
    export_swarm_report,
    fire_lifecycle_hooks,
    interrupt_member_process,
    read_worker_log,
    run_environment_diagnostics,
)
from agent_swarm.store import SwarmStore
from agent_swarm.workspaces import WorkspaceManager


def _init_git_repo(repo_dir: Path, with_commit: bool = False) -> None:
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Swarm Test"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "swarm-test@example.com"],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
    )
    if with_commit:
        (repo_dir / "README.md").write_text("# Base Repo\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "Initial commit"],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
        )


class TestWorkspaceManager(unittest.TestCase):
    def test_zero_commit_fresh_repo_worktree_merge_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "fresh_repo"
            repo_dir.mkdir()
            _init_git_repo(repo_dir, with_commit=False)

            wm = WorkspaceManager(repo_dir)
            inh_path, inh_branch = wm.prepare("inh", mode="inherit")
            self.assertEqual(Path(inh_path).resolve(), repo_dir.resolve())
            self.assertIsNone(inh_branch)

            wt_path_str, branch_name = wm.prepare("alpha", mode="worktree")
            wt_path = Path(wt_path_str)
            self.assertTrue(wt_path.exists())
            self.assertEqual(branch_name, "swarm/alpha")

            # Edit and commit inside isolated worktree
            (wt_path / "alpha.txt").write_text("from zero-commit worktree\n", encoding="utf-8")
            subprocess.run(["git", "add", "alpha.txt"], cwd=str(wt_path), check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "Add alpha.txt"],
                cwd=str(wt_path),
                check=True,
                capture_output=True,
            )

            # Main repo should NOT have alpha.txt before merge
            self.assertFalse((repo_dir / "alpha.txt").exists())

            merge_res = wm.merge_workspace("alpha", branch_name, str(wt_path))
            self.assertTrue(merge_res.get("ok"), f"Merge failed: {merge_res}")
            self.assertTrue((repo_dir / "alpha.txt").exists())
            self.assertEqual(
                (repo_dir / "alpha.txt").read_text(encoding="utf-8"),
                "from zero-commit worktree\n",
            )

            wm.cleanup("alpha", "worktree", str(wt_path), branch_name)
            self.assertFalse(wt_path.exists())
            self.assertTrue((repo_dir / "alpha.txt").exists())

    def test_existing_commit_repo_worktree_and_branch_clone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "existing_repo"
            repo_dir.mkdir()
            _init_git_repo(repo_dir, with_commit=True)

            wm = WorkspaceManager(repo_dir)
            wt_path_str, branch_name = wm.prepare("beta", mode="worktree")
            wt_path = Path(wt_path_str)
            self.assertTrue((wt_path / "README.md").exists())

            (wt_path / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
            subprocess.run(["git", "add", "feature.py"], cwd=str(wt_path), check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "Add feature.py"],
                cwd=str(wt_path),
                check=True,
                capture_output=True,
            )

            merge_res = wm.merge_workspace("beta", branch_name, str(wt_path))
            self.assertTrue(merge_res.get("ok"), f"Merge failed: {merge_res}")
            self.assertTrue((repo_dir / "feature.py").exists())

            wm.cleanup("beta", "worktree", str(wt_path), branch_name)
            self.assertFalse(wt_path.exists())

            # Test branch clone mode preparation and cleanup
            clone_path_str, clone_branch = wm.prepare("gamma", mode="branch")
            clone_path = Path(clone_path_str)
            self.assertTrue(clone_path.exists())
            self.assertEqual(clone_branch, "swarm/gamma")
            wm.cleanup("gamma", "branch", str(clone_path), clone_branch)
            self.assertFalse(clone_path.exists())
            self.assertTrue(repo_dir.exists())

    def test_inspect_workspace_worktree_diff_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "inspect_repo"
            repo_dir.mkdir()
            _init_git_repo(repo_dir, with_commit=True)

            wm = WorkspaceManager(repo_dir)
            wt_path_str, branch_name = wm.prepare("inspector", mode="worktree")
            wt_path = Path(wt_path_str)

            # Committed change in worktree
            (wt_path / "committed.py").write_text("def answer() -> int:\n    return 42\n", encoding="utf-8")
            subprocess.run(["git", "add", "committed.py"], cwd=str(wt_path), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "Add committed.py"], cwd=str(wt_path), check=True, capture_output=True)

            # Uncommitted dirty change in worktree
            (wt_path / "README.md").write_text("# Base Repo\nModified in worktree\n", encoding="utf-8")

            info = wm.inspect_workspace("inspector", "worktree", wt_path_str, branch_name)
            self.assertTrue(info["ok"])
            self.assertEqual(info["worker"], "inspector")
            self.assertEqual(info["branch_name"], branch_name)
            self.assertTrue(info["dirty"])
            self.assertGreaterEqual(info["commits_ahead"], 1)
            self.assertGreaterEqual(len(info["commit_log"]), 1)
            status_paths = {entry["path"] for entry in info["status_files"]}
            self.assertIn("README.md", status_paths)
            self.assertIn("committed.py", info["patch"])
            self.assertIn("+def answer()", info["patch"])
            self.assertFalse(info["truncated"])

            trunc_info = wm.inspect_workspace("inspector", "worktree", wt_path_str, branch_name, max_patch_chars=25)
            self.assertTrue(trunc_info["truncated"])
            self.assertLessEqual(len(trunc_info["patch"]), 200)

            wm.cleanup("inspector", "worktree", wt_path_str, branch_name)


class TestAdaptersAndRunner(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        _init_git_repo(self.root, with_commit=True)
        self.db_path = self.root / ".swarm" / "swarm.db"
        self.store = SwarmStore(self.db_path)

    def tearDown(self) -> None:
        if hasattr(self.store, "close"):
            self.store.close()
        self.tmpdir.cleanup()

    def _make_fake_cli(self, name: str, body: str) -> Path:
        script_path = self.root / name
        script_path.write_text(f"#!{sys.executable}\nfrom __future__ import annotations\n{body}\n", encoding="utf-8")
        script_path.chmod(script_path.stat().st_mode | stat.S_IEXEC)
        return script_path

    def test_build_worker_prompt_and_driver_listing(self) -> None:
        member = self.store.add_member("helper", brief="Check schema", driver="mock", workspace_path=str(self.root))
        unread = self.store.get_unread_for_worker("helper")
        prompt = build_worker_prompt(member, unread, self.db_path, Path("/Users/monologue/Documents/Swarm/bin/agent-swarm"))
        self.assertIn("helper", prompt)
        self.assertIn("Check schema", prompt)
        self.assertIn(f"#{unread[0].seq}", prompt)

        drivers = list_available_drivers()
        self.assertIsInstance(drivers, list)
        driver_names = {d.get("driver") or d.get("name") for d in drivers}
        self.assertIn("mock", driver_names)

    def test_mock_adapter_and_command_adapter(self) -> None:
        member = self.store.add_member(
            "mocker",
            brief="write:hello.txt:hello world",
            driver="mock",
            workspace_path=str(self.root),
        )
        unread = self.store.get_unread_for_worker("mocker")
        mock_adapter = get_adapter("mock")
        self.assertIsInstance(mock_adapter, MockAdapter)
        res = mock_adapter.run(member, unread, store=self.store, repo_root=self.root)
        self.assertIsInstance(res, AdapterResult)
        self.assertTrue(res.ok)

        # CommandAdapter via SWARM_CUSTOM_CMD with /usr/bin/python3 -c
        cmd_member = self.store.add_member(
            "custom",
            brief="Run custom python agent",
            driver="command",
            workspace_path=str(self.root),
        )
        cmd_unread = self.store.get_unread_for_worker("custom")
        py_snippet = (
            "import json, os, sys; "
            "prompt = sys.stdin.read(); "
            "unread = json.loads(os.environ['SWARM_UNREAD_JSON']); "
            "print(f\"@coordinator [done] custom handled {len(unread)} msgs as {os.environ['SWARM_AGENT_NAME']}\")"
        )
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(py_snippet)}"
            cmd_adapter = get_adapter("command")
            self.assertIsInstance(cmd_adapter, CommandAdapter)
            cmd_res = cmd_adapter.run(cmd_member, cmd_unread, store=self.store, repo_root=self.root)
            self.assertTrue(cmd_res.ok, f"CommandAdapter failed: {cmd_res}")
            self.assertIn("@coordinator [done] custom handled 1 msgs as custom", cmd_res.output)
        finally:
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd

    def test_gui_safe_path_binary_discovery_live_logs_and_stall_watchdog(self) -> None:
        # 1. build_gui_safe_path injects /opt/homebrew/bin without duplicates
        custom_dir = str(self.root / "custom_bin")
        gui_path = build_gui_safe_path(
            existing_path="/opt/homebrew/bin:/usr/bin:/opt/homebrew/bin",
            extra_dirs=[custom_dir],
        )
        parts = gui_path.split(os.pathsep)
        self.assertEqual(parts[0], custom_dir)
        self.assertIn("/opt/homebrew/bin", parts)
        self.assertEqual(parts.count("/opt/homebrew/bin"), 1)

        # 2. CodexAdapter.resolve_binary_path & list_available_drivers binary_path
        codex_adapter = CodexAdapter()
        resolved_bin = codex_adapter.resolve_binary_path()
        self.assertTrue(resolved_bin is None or isinstance(resolved_bin, str))

        drivers = list_available_drivers()
        for entry in drivers:
            self.assertIn("binary_path", entry)
            self.assertIn("available", entry)

        # 3. Live worker logs for both MockAdapter and CommandAdapter
        self.store.add_member(
            "log-mock",
            brief="Generate mock turn log",
            mode="spawn",
            driver="mock",
            workspace_path=str(self.root),
        )
        cmd_py = "import sys; _ = sys.stdin.read(); print('@coordinator [done] logged command line 123')"
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(cmd_py)}"
            self.store.add_member(
                "log-cmd",
                brief="Generate command turn log",
                mode="spawn",
                driver="command",
                workspace_path=str(self.root),
            )
            runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05, stall_timeout=0.03)
            runner.tick_once()

            mock_log = read_worker_log(self.db_path, "log-mock", tail_lines=100)
            self.assertTrue(mock_log["ok"])
            self.assertTrue(mock_log["exists"])
            self.assertTrue(Path(mock_log["log_path"]).exists())
            self.assertGreater(mock_log["lines"], 0)
            self.assertIn("Turn start", mock_log["content"])
            self.assertIn("Turn end", mock_log["content"])

            cmd_log = read_worker_log(self.db_path, "log-cmd", tail_lines=100)
            self.assertTrue(cmd_log["ok"])
            self.assertTrue(cmd_log["exists"])
            self.assertIn("logged command line 123", cmd_log["content"])

            # 4. SwarmRunner.check_stall_once() posts [stall] once and deduplicates at same head_seq
            self.store.post_message("log-cmd", "Waiting for next instruction without closing swarm")
            stall_head = self.store.head_seq()
            time.sleep(0.06)

            alert1 = runner.check_stall_once()
            self.assertIsNotNone(alert1, "Expected check_stall_once() to emit a [stall] alert")
            assert alert1 is not None
            self.assertEqual(alert1.sender, "monitor")
            self.assertIn("[stall]", alert1.text)
            self.assertIn("@coordinator", alert1.text)
            self.assertFalse(self.store.record_stall_alert(stall_head))

            # Pre-record current head_seq and confirm second check does not duplicate
            self.store.record_stall_alert(self.store.head_seq())
            time.sleep(0.06)
            alert2 = runner.check_stall_once()
            self.assertIsNone(alert2)
        finally:
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd

    def test_codex_and_claude_adapters_command_construction_and_quota(self) -> None:
        fake_codex = self._make_fake_cli(
            "fake_codex.py",
            textwrap.dedent(
                """
                import json, os, sys
                args = sys.argv[1:]
                log_file = os.environ["FAKE_CODEX_LOG"]
                with open(log_file, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(args) + "\\n")
                if os.environ.get("FAKE_CODEX_QUOTA") == "1":
                    sys.stderr.write("Error 429: insufficient_quota exceeded\\n")
                    sys.exit(1)
                is_resume = "resume" in args
                sid = "sess-codex-123"
                print(json.dumps({"type": "thread.started", "thread_id": sid}))
                print(json.dumps({"type": "item.completed", "text": f"@coordinator [done] resume={is_resume}"}))
                """
            ),
        )
        codex_log = self.root / "codex_args.jsonl"
        member = self.store.add_member(
            "codex-worker",
            brief="Write tests",
            driver="codex",
            model="gpt-5-codex",
            workspace_path=str(self.root),
        )
        unread = self.store.get_unread_for_worker("codex-worker")

        old_codex = os.environ.get("SWARM_CODEX_CMD")
        try:
            os.environ["SWARM_CODEX_CMD"] = str(fake_codex)
            os.environ["FAKE_CODEX_LOG"] = str(codex_log)
            os.environ.pop("FAKE_CODEX_QUOTA", None)

            adapter = get_adapter("codex")
            self.assertIsInstance(adapter, CodexAdapter)

            # 1) Initial exec turn
            res1 = adapter.run(member, unread, store=self.store, repo_root=self.root)
            self.assertTrue(res1.ok, f"Codex exec failed: {res1}")
            self.assertEqual(res1.session_id, "sess-codex-123")
            logged_calls = [line for line in codex_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertIn("exec", logged_calls[0])
            self.assertNotIn("resume", logged_calls[0])

            # 2) Resume turn when session_id is present
            member_resumed = self.store.update_member("codex-worker", session_id="sess-codex-123")
            res2 = adapter.run(member_resumed, unread, store=self.store, repo_root=self.root)
            self.assertTrue(res2.ok, f"Codex resume failed: {res2}")
            logged_calls = [line for line in codex_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertIn("resume", logged_calls[1])
            self.assertIn("sess-codex-123", logged_calls[1])

            # 3) Quota exhaustion detection
            os.environ["FAKE_CODEX_QUOTA"] = "1"
            res3 = adapter.run(member_resumed, unread, store=self.store, repo_root=self.root)
            self.assertFalse(res3.ok)
            self.assertTrue(res3.quota_exhausted)
        finally:
            os.environ.pop("FAKE_CODEX_LOG", None)
            os.environ.pop("FAKE_CODEX_QUOTA", None)
            if old_codex is None:
                os.environ.pop("SWARM_CODEX_CMD", None)
            else:
                os.environ["SWARM_CODEX_CMD"] = old_codex

        # Fake Claude CLI test
        fake_claude = self._make_fake_cli(
            "fake_claude.py",
            textwrap.dedent(
                """
                import json, sys
                args = sys.argv[1:]
                resumed = "--resume" in args
                print(json.dumps({"session_id": "claude-sid-99", "result": f"@coordinator [done] claude resumed={resumed}"}))
                """
            ),
        )
        claude_member = self.store.add_member(
            "claude-worker",
            brief="Review code",
            driver="claude",
            model="claude-sonnet-4-5",
            workspace_path=str(self.root),
        )
        claude_unread = self.store.get_unread_for_worker("claude-worker")
        old_claude = os.environ.get("SWARM_CLAUDE_CMD")
        try:
            os.environ["SWARM_CLAUDE_CMD"] = str(fake_claude)
            c_adapter = get_adapter("claude")
            self.assertIsInstance(c_adapter, ClaudeAdapter)
            cres1 = c_adapter.run(claude_member, claude_unread, store=self.store, repo_root=self.root)
            self.assertTrue(cres1.ok, f"ClaudeAdapter failed: {cres1}")
            self.assertEqual(cres1.session_id, "claude-sid-99")
            self.assertIn("resumed=False", cres1.output)

            claude_resumed = self.store.update_member("claude-worker", session_id="claude-sid-99")
            cres2 = c_adapter.run(claude_resumed, claude_unread, store=self.store, repo_root=self.root)
            self.assertTrue(cres2.ok)
            self.assertIn("resumed=True", cres2.output)
        finally:
            if old_claude is None:
                os.environ.pop("SWARM_CLAUDE_CMD", None)
            else:
                os.environ["SWARM_CLAUDE_CMD"] = old_claude

    def test_swarm_runner_tick_external_skip_safety_net_and_error_handling(self) -> None:
        # 1. External joined member must NOT be spawned by SwarmRunner
        self.store.join_member("ext-reviewer", brief="External human/codex terminal")
        self.store.post_message("coordinator", "@ext-reviewer please inspect PR")
        ext_unread_before = self.store.get_unread_for_worker("ext-reviewer")
        self.assertGreaterEqual(len(ext_unread_before), 1)

        # 2. Spawned CommandAdapter worker that prints to stdout without posting -> safety net auto-posts!
        silent_stdout_py = "import sys; _ = sys.stdin.read(); print('finished computation without calling post')"
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(silent_stdout_py)}"
            self.store.add_member(
                "stdout-worker",
                brief="Compute answer",
                mode="spawn",
                driver="command",
                workspace_path=str(self.root),
            )

            runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
            dispatched = runner.tick_once()
            self.assertGreaterEqual(dispatched, 1)

            # Verify external member was untouched by runner
            self.assertEqual(len(self.store.get_unread_for_worker("ext-reviewer")), len(ext_unread_before))

            # Verify safety net posted stdout-worker's output prefixed with @coordinator
            msgs = self.store.read_messages(since=0, channel="*")
            worker_posts = [m for m in msgs if m.sender == "stdout-worker"]
            self.assertEqual(len(worker_posts), 1)
            self.assertIn("@coordinator", worker_posts[0].text)
            self.assertIn("finished computation without calling post", worker_posts[0].text)
            self.assertEqual(self.store.get_member("stdout-worker").status, "waiting")

            # 3. Failing CLI command -> reports [error], sets last_error, advances last_seen_seq (no infinite loop!)
            fail_py = "import sys; sys.stderr.write('fatal crash in custom agent\\n'); sys.exit(2)"
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(fail_py)}"
            self.store.add_member(
                "broken-worker",
                brief="Trigger failure",
                mode="spawn",
                driver="command",
                workspace_path=str(self.root),
            )
            runner.tick_once()

            broken = self.store.get_member("broken-worker")
            self.assertEqual(broken.status, "waiting")
            self.assertIsNotNone(broken.last_error)
            all_msgs = self.store.read_messages(since=0, channel="*")
            err_posts = [m for m in all_msgs if "[error]" in m.text and "broken-worker" in m.text]
            self.assertGreaterEqual(len(err_posts), 1)

            # Second tick_once should NOT re-run broken-worker on the same failed message
            head_before = self.store.head_seq()
            runner.tick_once()
            self.assertEqual(self.store.head_seq(), head_before)

            # 4. Threaded runner wakeup test with MockAdapter
            runner.start_in_thread()
            try:
                self.store.add_member(
                    "fast-mock",
                    brief="Quick background task",
                    mode="spawn",
                    driver="mock",
                    workspace_path=str(self.root),
                )
                deadline = time.monotonic() + 4.0
                found_reply = False
                while time.monotonic() < deadline:
                    posts = [m for m in self.store.read_messages(since=0, channel="*") if m.sender == "fast-mock"]
                    if posts:
                        found_reply = True
                        break
                    time.sleep(0.08)
                self.assertTrue(found_reply, "Threaded SwarmRunner did not wake fast-mock in time")
            finally:
                runner.stop()
        finally:
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd

    def test_v030_warm_fork_branch_and_claude_fork_session(self) -> None:
        # 1. Branch-point worktree forking inherits parent's unmerged branch commits
        wm = WorkspaceManager(self.root)
        p_wt_str, p_branch = wm.prepare("parent-wt", mode="worktree")
        p_wt = Path(p_wt_str)
        (p_wt / "parent_only.py").write_text("SHARED_BASE = True\n", encoding="utf-8")
        subprocess.run(["git", "add", "parent_only.py"], cwd=str(p_wt), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Parent branch commit"], cwd=str(p_wt), check=True, capture_output=True)
        self.assertFalse((self.root / "parent_only.py").exists())

        c_wt_str, c_branch = wm.prepare("child-wt", mode="worktree", base_ref=p_branch)
        c_wt = Path(c_wt_str)
        self.assertTrue((c_wt / "parent_only.py").exists(), "Child worktree must inherit base_ref commits")

        # 2. ClaudeAdapter --fork-session flag construction when fork_session_id is passed
        claude_args_log = self.root / "claude_fork_args.jsonl"
        fake_claude = self._make_fake_cli(
            "fake_claude_fork.py",
            textwrap.dedent(
                """
                import json, os, sys
                args = sys.argv[1:]
                with open(os.environ["FAKE_CLAUDE_FORK_LOG"], "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(args) + "\\n")
                print(json.dumps({"session_id": "forked-claude-sid-2", "result": "@coordinator [done] forked turn"}))
                """
            ),
        )
        fork_member = self.store.add_member(
            "claude-child",
            brief="Continue from parent session",
            driver="claude",
            workspace_path=c_wt_str,
        )
        unread = self.store.get_unread_for_worker("claude-child")
        old_claude = os.environ.get("SWARM_CLAUDE_CMD")
        try:
            os.environ["SWARM_CLAUDE_CMD"] = str(fake_claude)
            os.environ["FAKE_CLAUDE_FORK_LOG"] = str(claude_args_log)
            c_adapter = get_adapter("claude")
            res = c_adapter.run(
                fork_member,
                unread,
                store=self.store,
                repo_root=self.root,
                warm_context="Parent found auth bug in refresh.py",
                fork_session_id="parent-claude-sid-1",
            )
            self.assertTrue(res.ok, f"Claude fork failed: {res}")
            logged = claude_args_log.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn("--resume", logged)
            self.assertIn("parent-claude-sid-1", logged)
            self.assertIn("--fork-session", logged)
            self.assertIn("Warm Context", logged)
        finally:
            os.environ.pop("FAKE_CLAUDE_FORK_LOG", None)
            if old_claude is None:
                os.environ.pop("SWARM_CLAUDE_CMD", None)
            else:
                os.environ["SWARM_CLAUDE_CMD"] = old_claude

        # 3. SwarmRunner injects warm fork context once and marks fork consumed
        self.store.add_member("src-worker", brief="Initial research", driver="command", workspace_path=str(self.root))
        self.store.post_message("src-worker", "Key finding: use WAL mode")
        self.store.add_member("forked-cmd", brief="Follow up on finding", driver="command", workspace_path=str(self.root))
        self.store.record_fork("forked-cmd", "src-worker")
        # Mark src-worker seen so only forked-cmd runs
        self.store.update_member("src-worker", last_seen_seq=self.store.head_seq())

        echo_warm_py = (
            "import sys; prompt = sys.stdin.read(); "
            "has_warm = 'Warm Context' in prompt; "
            "print(f'@coordinator [done] has_warm={has_warm}')"
        )
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(echo_warm_py)}"
            runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
            runner.tick_once()

            fork_state = self.store.get_fork_info("forked-cmd")
            assert fork_state is not None
            self.assertTrue(fork_state.get("consumed"))
            posts1 = [m for m in self.store.read_messages(since=0, channel="*") if m.sender == "forked-cmd"]
            self.assertTrue(any("has_warm=True" in m.text for m in posts1))

            # Second turn should NOT re-inject consumed fork context
            self.store.post_message("coordinator", "@forked-cmd second turn check")
            runner.tick_once()
            posts2 = [m for m in self.store.read_messages(since=0, channel="*") if m.sender == "forked-cmd"]
            self.assertTrue(any("has_warm=False" in m.text for m in posts2))
        finally:
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd
            wm.cleanup("child-wt", "worktree", c_wt_str, c_branch)
            wm.cleanup("parent-wt", "worktree", p_wt_str, p_branch)

    def test_v030_live_soft_interrupt_steer_quota_failover_and_supervisor(self) -> None:
        # 1. Live soft-interrupt & steer on a real running subprocess worker
        steerable_py = (
            "import sys, time\n"
            "prompt = sys.stdin.read()\n"
            "if '[steer]' in prompt:\n"
            "    print('@coordinator [done] steered execution complete!')\n"
            "else:\n"
            "    time.sleep(8.0)\n"
            "    print('@coordinator [done] unsteered slow finish')\n"
        )
        old_cmd = os.environ.get("SWARM_CUSTOM_CMD")
        runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
        runner.start_in_thread()
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f"{sys.executable} -c {repr(steerable_py)}"
            t0 = time.monotonic()
            self.store.add_member(
                "steerable",
                brief="Start slow task",
                mode="spawn",
                driver="command",
                workspace_path=str(self.root),
            )

            # Wait until steerable is working and live PID is recorded
            pid_deadline = time.monotonic() + 4.0
            live_pid = None
            while time.monotonic() < pid_deadline:
                m = self.store.get_member("steerable")
                if m is not None and m.status == "working" and m.pid:
                    live_pid = m.pid
                    break
                time.sleep(0.04)
            self.assertIsNotNone(live_pid, "Expected active worker PID to be recorded during turn")

            # Soft-interrupt and immediately post [steer] instruction
            int_res = interrupt_member_process(self.store, "steerable", grace_seconds=0.6)
            self.assertTrue(int_res["ok"])
            self.store.post_message("coordinator", "@steerable [steer] pivot to fast path")

            # Wait for steered [done] reply
            steer_deadline = time.monotonic() + 5.0
            steered_done = False
            while time.monotonic() < steer_deadline:
                msgs = self.store.read_messages(since=0, channel="*")
                if any(m.sender == "steerable" and "steered execution complete!" in m.text for m in msgs):
                    steered_done = True
                    break
                time.sleep(0.05)

            elapsed = time.monotonic() - t0
            self.assertTrue(steered_done, "Steered worker did not complete steered turn")
            self.assertLess(elapsed, 5.5, f"Interrupt + steer should pre-empt 8s sleep (took {elapsed:.2f}s)")
            all_msgs = self.store.read_messages(since=0, channel="*")
            self.assertFalse(
                any("[error]" in m.text and "steerable" in m.text for m in all_msgs),
                "Soft interrupt must NOT emit an [error] post",
            )
        finally:
            runner.stop()
            if old_cmd is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_cmd

        # 2. Automatic Quota Failover (codex 429 -> mock fallback)
        quota_codex = self._make_fake_cli(
            "quota_codex.py",
            "import sys; sys.stderr.write('Error 429: insufficient_quota\\n'); sys.exit(1)\n",
        )
        self.store.set_meta("quota_fallback", "mock")
        old_codex = os.environ.get("SWARM_CODEX_CMD")
        try:
            os.environ["SWARM_CODEX_CMD"] = str(quota_codex)
            self.store.add_member(
                "quota-worker",
                brief="Implement resilient feature",
                mode="spawn",
                driver="codex",
                model="gpt-5-codex",
                workspace_path=str(self.root),
            )
            failover_runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
            # First tick hits 429 on codex -> switches driver to mock and posts [quota-failover]
            failover_runner.tick_once()
            switched = self.store.get_member("quota-worker")
            assert switched is not None
            self.assertEqual(switched.driver, "mock")
            board_after_failover = self.store.read_messages(since=0, channel="*")
            self.assertTrue(any("[quota-failover]" in m.text for m in board_after_failover))

            # Second tick executes the preserved unread task on mock driver and clears handoff
            if not any(m.sender == "quota-worker" for m in board_after_failover):
                failover_runner.tick_once()
            board_after_retry = self.store.read_messages(since=0, channel="*")
            self.assertTrue(any(m.sender == "quota-worker" for m in board_after_retry))
            self.assertIsNone(self.store.get_handoff_info("quota-worker"))
        finally:
            if old_codex is None:
                os.environ.pop("SWARM_CODEX_CMD", None)
            else:
                os.environ["SWARM_CODEX_CMD"] = old_codex

        # 3. Event-driven CoordinatorSupervisor
        self.store.post_message("quota-worker", "@coordinator [done] ready for supervisor review")
        sup = CoordinatorSupervisor(self.store, repo_root=self.root, driver="mock", notify=False, poll_interval=0.05)
        step_res = sup.step_once()
        self.assertIsInstance(step_res, dict)
        run_res = sup.run_until_done(timeout=2.0, max_turns=3)
        self.assertIsInstance(run_res, dict)

    def test_v040_environment_diagnostics_and_self_repair_doctor(self) -> None:
        fake_home = self.root / "doctor_home"
        fake_home.mkdir()

        # Spawn a short-lived process and wait for exit so we have a guaranteed dead PID
        exited_proc = subprocess.Popen([sys.executable, "-c", "pass"])
        exited_proc.wait(timeout=5)
        dead_pid = exited_proc.pid

        # Simulate stale daemon metadata and a crashed working member stuck with dead_pid
        self.store.set_meta("runner_pid", str(dead_pid))
        self.store.set_meta("web_pid", str(dead_pid))
        self.store.add_member("wedged-worker", brief="Was working before crash", mode="spawn", driver="mock")
        self.store.update_member("wedged-worker", status="working", pid=dead_pid)

        # Populate valid Codex desktop config + dual skills under fake_home
        (fake_home / ".codex" / "skills" / "swarm").mkdir(parents=True)
        (fake_home / ".agents" / "skills" / "swarm").mkdir(parents=True)
        (fake_home / ".codex" / "config.toml").write_text(
            '[mcp_servers.agent_swarm]\ncommand = "agent-swarm"\nargs = ["mcp"]\n\n'
            '[mcp_servers.agent_swarm.env]\nPATH = "/opt/homebrew/bin:/usr/bin"\n',
            encoding="utf-8",
        )
        (fake_home / ".codex" / "skills" / "swarm" / "SKILL.md").write_text("# Swarm\n", encoding="utf-8")
        (fake_home / ".agents" / "skills" / "swarm" / "SKILL.md").write_text("# Swarm\n", encoding="utf-8")

        diag_before = run_environment_diagnostics(
            self.store,
            repo_root=self.root,
            repair=False,
            home_dir=fake_home,
        )
        check_ids = {c["id"] for c in diag_before["checks"]}
        for expected_id in ("python", "git", "drivers", "codex_desktop", "store", "daemons"):
            self.assertIn(expected_id, check_ids)
        codex_chk = next(c for c in diag_before["checks"] if c["id"] == "codex_desktop")
        self.assertEqual(codex_chk["status"], "ok", f"Expected codex_desktop ok: {codex_chk}")

        # Now run with repair=True and confirm wedged-worker and stale runner_pid are self-healed!
        diag_repaired = run_environment_diagnostics(
            self.store,
            repo_root=self.root,
            repair=True,
            home_dir=fake_home,
        )
        self.assertTrue(diag_repaired["ok"], f"Doctor repair failed: {diag_repaired}")
        self.assertGreaterEqual(len(diag_repaired["repaired"]), 1)

        healed = self.store.get_member("wedged-worker")
        assert healed is not None
        self.assertEqual(healed.status, "waiting")
        self.assertIsNone(healed.pid)
        self.assertFalse(self.store.get_meta("runner_pid"))

    def test_v050_three_node_mock_task_dag_auto_pipeline(self) -> None:
        # Register w1, w2, and qa with post_brief=False so only DAG task dispatch wakes them
        self.store.add_member("w1", mode="spawn", driver="mock", post_brief=False, workspace_path=str(self.root))
        self.store.add_member("w2", mode="spawn", driver="mock", post_brief=False, workspace_path=str(self.root))
        self.store.add_member("qa", mode="spawn", driver="mock", post_brief=False, workspace_path=str(self.root))

        t1 = self.store.create_task("t-1", title="Implement data model", assignee="w1")
        t2 = self.store.create_task(
            "t-2",
            title="Implement API handler",
            assignee="w2",
            verifier="qa",
            depends_on=["t-1"],
        )
        self.assertEqual(t1.status, "pending")
        self.assertEqual(t2.status, "blocked")

        runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)

        saw_review_stage = False
        for _ in range(6):
            runner.tick_once()
            cur_t2 = self.store.get_task("t-2")
            assert cur_t2 is not None
            if cur_t2.status == "review":
                saw_review_stage = True
            if cur_t2.status == "done":
                break

        final_t1 = self.store.get_task("t-1")
        final_t2 = self.store.get_task("t-2")
        assert final_t1 is not None and final_t2 is not None
        self.assertEqual(final_t1.status, "done")
        self.assertIsNotNone(final_t1.result_seq)
        self.assertTrue(saw_review_stage, "Expected t-2 to pass through 'review' when w2 hands off to @qa")
        self.assertEqual(final_t2.status, "done")
        self.assertIsNotNone(final_t2.result_seq)

    def test_v060_runner_turn_telemetry_and_standalone_report_exporter(self) -> None:
        # 1. Verify SwarmRunner records telemetry across ok, interrupted, and quota_exhausted turns
        self.store.add_member("tel-ok", brief="Quick mock turn", mode="spawn", driver="mock", workspace_path=str(self.root))
        runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
        runner.tick_once()

        # Interrupted turn (using MockAdapter interruptible sleep:3.0)
        runner.start_in_thread()
        try:
            self.store.add_member(
                "tel-intr",
                brief="sleep:3.0 long mock turn",
                mode="spawn",
                driver="mock",
                workspace_path=str(self.root),
            )
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                m = self.store.get_member("tel-intr")
                if m is not None and m.status == "working":
                    break
                time.sleep(0.03)
            interrupt_member_process(self.store, "tel-intr", grace_seconds=0.3)
            wait_idle = time.monotonic() + 3.0
            while time.monotonic() < wait_idle:
                m = self.store.get_member("tel-intr")
                if m is not None and m.status == "waiting":
                    break
                time.sleep(0.04)
        finally:
            runner.stop()

        # Quota-exhausted turn
        quota_cli = self._make_fake_cli(
            "tel_quota_codex.py",
            "import sys; sys.stderr.write('Error 429: insufficient_quota\\n'); sys.exit(1)\n",
        )
        old_codex = os.environ.get("SWARM_CODEX_CMD")
        try:
            os.environ["SWARM_CODEX_CMD"] = str(quota_cli)
            self.store.add_member(
                "tel-quota",
                brief="Hit 429",
                mode="spawn",
                driver="codex",
                workspace_path=str(self.root),
            )
            runner.tick_once()
        finally:
            if old_codex is None:
                os.environ.pop("SWARM_CODEX_CMD", None)
            else:
                os.environ["SWARM_CODEX_CMD"] = old_codex

        tel = self.store.get_telemetry_summary()
        self.assertGreaterEqual(tel["total_turns"], 3)
        self.assertGreaterEqual(tel["ok_turns"], 1)
        self.assertGreaterEqual(tel["interrupted_turns"], 1)
        self.assertGreaterEqual(tel["quota_events"], 1)

        # 2. export_swarm_report across json, markdown, and html (with XSS escaping check!)
        self.store.set_title("Report <script>alert('title')</script> Swarm")
        self.store.post_message("coordinator", "XSS payload test: <script>alert(1)</script> [done]")

        rep_json = export_swarm_report(self.store, fmt="json")
        self.assertTrue(rep_json["ok"])
        self.assertEqual(rep_json["format"], "json")
        parsed_bundle = json.loads(rep_json["content"])
        self.assertIn("telemetry", parsed_bundle)
        self.assertIn("messages", parsed_bundle)

        rep_md = export_swarm_report(self.store, fmt="md")
        self.assertTrue(rep_md["ok"])
        self.assertEqual(rep_md["format"], "markdown")
        self.assertIn("tel-ok", rep_md["content"])

        html_out = self.root / "exports" / "swarm-report.html"
        rep_html = export_swarm_report(self.store, fmt="html", output_path=html_out)
        self.assertTrue(rep_html["ok"])
        self.assertEqual(rep_html["format"], "html")
        self.assertTrue(html_out.exists())
        self.assertIn("<html", rep_html["content"].lower())
        self.assertNotIn("<script>alert(1)</script>", rep_html["content"])
        self.assertNotIn("<script>alert('title')</script>", rep_html["content"])
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rep_html["content"])

    def test_v070_non_destructive_check_merge_clean_and_conflicting(self) -> None:
        shared_file = self.root / "shared.txt"
        shared_file.write_text("line1\noriginal_line2\nline3\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Add shared.txt"], cwd=str(self.root), check=True, capture_output=True)

        wm = WorkspaceManager(self.root)

        # Case A: Clean non-conflicting worktree branch
        wt_clean_str, br_clean = wm.prepare("clean-wt", mode="worktree")
        wt_clean = Path(wt_clean_str)
        (wt_clean / "clean_feature.py").write_text("CLEAN = True\n", encoding="utf-8")
        subprocess.run(["git", "add", "clean_feature.py"], cwd=str(wt_clean), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Add clean_feature.py"], cwd=str(wt_clean), check=True, capture_output=True)

        # Case B: Conflicting worktree branch (edits same line of shared.txt as main repo)
        wt_conf_str, br_conf = wm.prepare("conflict-wt", mode="worktree")
        wt_conf = Path(wt_conf_str)
        (wt_conf / "shared.txt").write_text("line1\nWORKER_CONFLICTING_EDIT\nline3\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared.txt"], cwd=str(wt_conf), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Worker edit shared.txt"], cwd=str(wt_conf), check=True, capture_output=True)

        # Diverging commit on main repo_root
        shared_file.write_text("line1\nMAIN_REPO_EDIT\nline3\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared.txt"], cwd=str(self.root), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Main edit shared.txt"], cwd=str(self.root), check=True, capture_output=True)

        try:
            chk_clean = wm.check_merge("clean-wt", br_clean, wt_clean_str, mode="worktree")
            self.assertTrue(chk_clean["ok"])
            self.assertTrue(chk_clean["can_merge"], f"Expected clean 3-way merge: {chk_clean}")
            self.assertEqual(chk_clean["conflicting_files"], [])
            self.assertGreaterEqual(chk_clean["commits_ahead"], 1)

            insp_clean = wm.inspect_workspace("clean-wt", "worktree", wt_clean_str, br_clean)
            self.assertIn("merge_check", insp_clean)
            self.assertTrue(insp_clean["merge_check"]["can_merge"])

            chk_conf = wm.check_merge("conflict-wt", br_conf, wt_conf_str, mode="worktree")
            self.assertTrue(chk_conf["ok"])
            self.assertFalse(chk_conf["can_merge"], f"Expected conflict prediction: {chk_conf}")
            self.assertIn("shared.txt", chk_conf["conflicting_files"])
            self.assertGreaterEqual(chk_conf["commits_ahead"], 1)
            self.assertGreaterEqual(chk_conf["commits_behind"], 1)

            # Non-destructive verification: main repo working tree and shared.txt must be 100% untouched!
            porcelain = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(self.root),
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            # Ignore untracked .swarm/ directory if present
            tracked_dirty = [
                ln for ln in porcelain.splitlines() if ln.strip() and not ln.strip().endswith(".swarm/") and ".swarm/" not in ln
            ]
            self.assertEqual(tracked_dirty, [], f"Main repo working tree polluted by check_merge: {porcelain}")
            self.assertEqual(shared_file.read_text(encoding="utf-8"), "line1\nMAIN_REPO_EDIT\nline3\n")
        finally:
            wm.cleanup("clean-wt", "worktree", wt_clean_str, br_clean)
            wm.cleanup("conflict-wt", "worktree", wt_conf_str, br_conf)

    def test_v080_enforced_scope_guardrails_and_verification_gate_on_merge(self) -> None:
        wm = WorkspaceManager(self.root)
        wt_str, br = wm.prepare("guarded-wt", mode="worktree")
        wt = Path(wt_str)

        (wt / "allowed").mkdir()
        (wt / "forbidden").mkdir()
        (wt / "allowed" / "good.py").write_text("GOOD = 1\n", encoding="utf-8")
        (wt / "forbidden" / "hack.py").write_text("HACK = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=wt_str, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Mixed scope edits"], cwd=wt_str, check=True, capture_output=True)

        try:
            # Case A: Scope violation blocks merge and leaves repo_root clean
            res_scope = wm.merge_workspace(
                "guarded-wt",
                br,
                wt_str,
                owned_paths=["allowed/**"],
            )
            self.assertFalse(res_scope["ok"])
            self.assertEqual(res_scope.get("blocked_by"), "scope_violation")
            self.assertIn("forbidden/hack.py", res_scope["scope_audit"]["violations"])
            self.assertFalse((self.root / "forbidden" / "hack.py").exists())
            self.assertFalse((self.root / "allowed" / "good.py").exists())

            # Case B: Failing verify_cmd blocks merge
            fail_cmd = f'"{sys.executable}" -c "import sys; sys.stderr.write(\'gate failed\'); sys.exit(1)"'
            res_verify_fail = wm.merge_workspace(
                "guarded-wt",
                br,
                wt_str,
                owned_paths=["allowed/**", "forbidden/**"],
                verify_cmd=fail_cmd,
            )
            self.assertFalse(res_verify_fail["ok"])
            self.assertEqual(res_verify_fail.get("blocked_by"), "verify_failed")
            self.assertFalse(res_verify_fail["verification"]["ok"])
            self.assertFalse((self.root / "allowed" / "good.py").exists())

            # Case C: Passing verify_cmd succeeds and lands merge on repo_root
            pass_cmd = f'"{sys.executable}" -c "print(\'gate green\')"'
            res_pass = wm.merge_workspace(
                "guarded-wt",
                br,
                wt_str,
                owned_paths=["allowed/**", "forbidden/**"],
                verify_cmd=pass_cmd,
            )
            self.assertTrue(res_pass["ok"], f"Expected green gated merge: {res_pass}")
            self.assertTrue(res_pass["verification"]["ok"])
            self.assertTrue((self.root / "allowed" / "good.py").exists())
            self.assertTrue((self.root / "forbidden" / "hack.py").exists())
        finally:
            wm.cleanup("guarded-wt", "worktree", wt_str, br)

    def test_v090_discover_swarms_security_doctor_and_path_traversal_guards(self) -> None:
        from agent_swarm.protocol import register_swarm_instance

        # 1. discover_swarms enriches live SQLite store metadata
        reg_file = self.root / "test_registry.json"
        self.store.set_title("Primary Swarm Hub")
        self.store.add_member("hub-w1", brief="Hub worker", driver="mock")
        self.store.set_auth_enabled(True)
        register_swarm_instance(self.db_path, title="Stale Title", workspace_root=str(self.root), registry_path=reg_file)

        discovered = discover_swarms(registry_path=reg_file, prune_missing=True)
        self.assertEqual(len(discovered), 1)
        self.assertEqual(discovered[0]["title"], "Primary Swarm Hub")
        self.assertGreaterEqual(discovered[0]["head_seq"], 1)
        self.assertTrue(discovered[0]["auth_enabled"])
        self.assertIn("member_counts", discovered[0])

        # 2. run_environment_diagnostics includes 'security' check
        diag = run_environment_diagnostics(self.store, repo_root=self.root)
        check_ids = {c["id"] for c in diag["checks"]}
        self.assertIn("security", check_ids)

        # 3. Path traversal rejection on WorkspaceManager and read_worker_log
        wm = WorkspaceManager(self.root)
        for malicious in ("../../evil", "../escape", "sub/dir", "sub\\dir", ".."):
            with self.subTest(malicious=malicious):
                with self.assertRaises(ValueError):
                    wm.prepare(malicious, mode="worktree")
                with self.assertRaises(ValueError):
                    wm.cleanup(malicious, "worktree", str(self.root / ".swarm" / "worktrees" / "x"))
                with self.assertRaises(ValueError):
                    read_worker_log(self.db_path, malicious)

    def test_v120_git_worktree_snapshot_and_time_travel_rollback(self) -> None:
        wm = WorkspaceManager(self.root)
        wt_str, br = wm.prepare("wt-travel", mode="worktree")
        wt = Path(wt_str)
        self.store.add_member(
            "wt-travel",
            brief="Time-travel worktree",
            driver="mock",
            workspace_mode="worktree",
            workspace_path=wt_str,
            branch_name=br,
        )

        try:
            # Commit clean v1 in worktree
            (wt / "app_mod.py").write_text("VERSION = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app_mod.py"], cwd=wt_str, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "Commit v1"], cwd=wt_str, check=True, capture_output=True)
            v1_sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=wt_str, check=True, capture_output=True, text=True
            ).stdout.strip()

            snap = wm.snapshot_git_state(self.store.list_members(include_killed=False))
            self.assertTrue(snap["is_git_repo"])
            self.assertIsNotNone(snap["head_commit"])
            self.assertIn("wt-travel", snap["worker_branches"])
            self.assertEqual(snap["worker_branches"]["wt-travel"]["commit"], v1_sha)

            # Advance worktree to unwanted v2 commit + untracked file
            (wt / "app_mod.py").write_text("VERSION = 2\n", encoding="utf-8")
            subprocess.run(["git", "add", "app_mod.py"], cwd=wt_str, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "Rogue commit v2"], cwd=wt_str, check=True, capture_output=True)
            (wt / "rogue_untracked.tmp").write_text("temporary junk\n", encoding="utf-8")

            # Roll back worktree via restore_git_state
            rest = wm.restore_git_state(snap, restore_main=False)
            self.assertTrue(rest["ok"], f"restore_git_state failed: {rest}")
            self.assertGreaterEqual(len(rest["restored_branches"]), 1)

            rolled_sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=wt_str, check=True, capture_output=True, text=True
            ).stdout.strip()
            self.assertEqual(rolled_sha, v1_sha)
            self.assertEqual((wt / "app_mod.py").read_text(encoding="utf-8"), "VERSION = 1\n")
            self.assertFalse((wt / "rogue_untracked.tmp").exists())
        finally:
            wm.cleanup("wt-travel", "worktree", wt_str, br)

    def test_v130_hmac_webhook_command_hooks_and_runner_lifecycle_events(self) -> None:
        import hashlib
        import hmac

        # 1. HTTP webhook with HMAC-SHA256 signature verification via http_sender
        secret_key = "hmac-shared-secret-v130"
        self.store.add_hook(
            "http-sig",
            events=["on_done"],
            kind="http",
            target="https://webhook.example.test/swarm",
            secret=secret_key,
        )
        captured_http = []

        def fake_http_sender(url: str, body: bytes, headers: dict, timeout: float) -> tuple:
            captured_http.append((url, body, dict(headers), timeout))
            return 200, '{"received":true}'

        http_delivs = fire_lifecycle_hooks(
            self.store,
            "on_done",
            {"summary": "All green"},
            repo_root=self.root,
            http_sender=fake_http_sender,
        )
        self.assertEqual(len(http_delivs), 1)
        self.assertTrue(http_delivs[0]["ok"])
        self.assertEqual(len(captured_http), 1)
        sent_url, sent_body, sent_headers, _ = captured_http[0]
        self.assertEqual(sent_url, "https://webhook.example.test/swarm")
        expected_sig = "sha256=" + hmac.new(secret_key.encode("utf-8"), sent_body, hashlib.sha256).hexdigest()
        self.assertEqual(sent_headers.get("X-Swarm-Signature-256"), expected_sig)
        self.assertEqual(sent_headers.get("X-Swarm-Event"), "on_done")
        envelope = json.loads(sent_body.decode("utf-8"))
        self.assertEqual(envelope["event"], "on_done")
        self.assertEqual(envelope["data"]["summary"], "All green")

        # Disable HTTP hook before running automated SwarmRunner ticks
        self.store.update_hook("http-sig", enabled=False)

        # 2. Command hook + automatic SwarmRunner firing on on_task_done, on_error, and on_stall
        audit_jsonl = self.root / "hook_events.jsonl"
        hook_py = (
            "import json, os, sys\n"
            "payload = json.loads(sys.stdin.read())\n"
            f"with open({repr(str(audit_jsonl))}, 'a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps({'env_event': os.environ['SWARM_HOOK_EVENT'], 'body_event': payload['event']}) + '\\n')\n"
        )
        self.store.add_hook(
            "cmd-audit",
            events=["on_task_done", "on_error", "on_stall"],
            kind="command",
            target=f'"{sys.executable}" -c {repr(hook_py)}',
        )

        self.store.add_member("hook-ok", mode="spawn", driver="mock", post_brief=False, workspace_path=str(self.root))
        self.store.create_task("t-hook", title="Trigger on_task_done", assignee="hook-ok")
        self.store.add_member(
            "hook-fail",
            brief="fail:simulated_hook_error",
            mode="spawn",
            driver="mock",
            workspace_path=str(self.root),
        )

        runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05, stall_timeout=0.02)
        runner.tick_once()
        runner.tick_once()

        self.store.post_message("hook-ok", "Idle post before stall check")
        time.sleep(0.05)
        runner.check_stall_once()

        self.assertTrue(audit_jsonl.is_file(), "Command hook did not write audit log")
        recorded_events = {
            json.loads(line)["env_event"]
            for line in audit_jsonl.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        self.assertIn("on_task_done", recorded_events)
        self.assertIn("on_error", recorded_events)
        self.assertIn("on_stall", recorded_events)

        db_delivs = self.store.list_hook_deliveries(hook_id="cmd-audit")
        self.assertGreaterEqual(len(db_delivs), 3)
        self.assertTrue(all(d["ok"] for d in db_delivs))

    def test_v140_opencode_adapter_and_doctor_client_integrations(self) -> None:
        from agent_swarm.adapters import OpenCodeAdapter

        adapter = get_adapter("opencode")
        self.assertIsInstance(adapter, OpenCodeAdapter)
        self.assertEqual(adapter.driver_name, "opencode")
        self.assertIn("opencode", list_available_drivers())

        # 1. Command construction for initial turn vs --session resume turn
        m_init = self.store.add_member(
            "oc-worker",
            brief="Initial OpenCode brief",
            mode="spawn",
            driver="opencode",
            model="anthropic/claude-sonnet-4-5",
            workspace_path=str(self.root),
        )
        cmd_init = adapter.build_command(m_init, "Solve task 1", str(self.root))
        self.assertIn("run", cmd_init)
        self.assertIn("--format", cmd_init)
        self.assertIn("json", cmd_init)
        self.assertIn("-m", cmd_init)
        self.assertIn("anthropic/claude-sonnet-4-5", cmd_init)
        self.assertNotIn("--session", cmd_init)
        self.assertEqual(cmd_init[-1], "Solve task 1")

        m_res = self.store.update_member("oc-worker", session_id="ses_oc_777")
        cmd_res = adapter.build_command(m_res, "Continue task 1", str(self.root))
        self.assertIn("--session", cmd_res)
        sess_idx = cmd_res.index("--session")
        self.assertEqual(cmd_res[sess_idx + 1], "ses_oc_777")

        # 2. Fake opencode CLI execution: JSONL sessionID + text extraction, --session resume, and 429 quota detection
        fake_oc = self._make_fake_cli(
            "fake_opencode.py",
            textwrap.dedent(
                """\
                import json, sys
                argv = sys.argv[1:]
                prompt = argv[-1] if argv else ""
                if "TRIGGER_429" in prompt:
                    sys.stderr.write("Error 429: rate limit exceeded for opencode model\\n")
                    sys.exit(1)
                sid = "ses_new_101"
                if "--session" in argv:
                    sid = argv[argv.index("--session") + 1]
                sys.stdout.write(json.dumps({"type": "step_start", "sessionID": sid}) + "\\n")
                sys.stdout.write(json.dumps({
                    "type": "text",
                    "sessionID": sid,
                    "part": {"type": "text", "text": f"@coordinator [done] opencode_ok session={sid}"}
                }) + "\\n")
                """
            ),
        )
        old_oc = os.environ.get("SWARM_OPENCODE_CMD")
        try:
            os.environ["SWARM_OPENCODE_CMD"] = str(fake_oc)
            m_fresh = self.store.update_member("oc-worker", session_id=None)
            unread = self.store.get_unread_for_worker("oc-worker")
            res1 = adapter.execute(m_fresh, unread, str(self.root), str(self.db_path))
            self.assertTrue(res1.ok, f"OpenCode initial turn failed: {res1}")
            self.assertEqual(res1.session_id, "ses_new_101")
            self.assertIn("session=ses_new_101", res1.output_text)

            m_with_sid = self.store.update_member("oc-worker", session_id="ses_resumed_202")
            res2 = adapter.execute(m_with_sid, unread, str(self.root), str(self.db_path))
            self.assertTrue(res2.ok)
            self.assertEqual(res2.session_id, "ses_resumed_202")
            self.assertIn("session=ses_resumed_202", res2.output_text)

            quota_msg = self.store.post_message("coordinator", "@oc-worker TRIGGER_429 please")
            res_q = adapter.execute(m_with_sid, [quota_msg], str(self.root), str(self.db_path))
            self.assertFalse(res_q.ok)
            self.assertTrue(res_q.quota_exhausted, f"Expected quota_exhausted=True on 429: {res_q}")
        finally:
            if old_oc is None:
                os.environ.pop("SWARM_OPENCODE_CMD", None)
            else:
                os.environ["SWARM_OPENCODE_CMD"] = old_oc

        # 3. run_environment_diagnostics client_integrations probe
        oc_home = self.root / "oc_doctor_home"
        oc_home.mkdir()
        diag_empty = run_environment_diagnostics(self.store, repo_root=self.root, home_dir=oc_home)
        self.assertIn("client_integrations", diag_empty)
        ci_empty = diag_empty["client_integrations"]
        for client_key in ("claude", "gemini", "cursor", "windsurf", "opencode"):
            self.assertIn(client_key, ci_empty)
            self.assertFalse(ci_empty[client_key])

        (oc_home / ".config" / "opencode").mkdir(parents=True)
        (oc_home / ".config" / "opencode" / "opencode.json").write_text(
            '{"mcp": {"agent-swarm": {"type": "local", "enabled": true}}}\n',
            encoding="utf-8",
        )
        (oc_home / ".gemini").mkdir(parents=True)
        (oc_home / ".gemini" / "settings.json").write_text(
            '{"mcpServers": {"agent-swarm": {"command": "agent-swarm"}}}\n',
            encoding="utf-8",
        )
        diag_configured = run_environment_diagnostics(self.store, repo_root=self.root, home_dir=oc_home)
        self.assertTrue(diag_configured["client_integrations"]["opencode"])
        self.assertTrue(diag_configured["client_integrations"]["gemini"])

    def test_v150_pinned_memory_prompt_injection_python_ctx_and_report_export(self) -> None:
        from agent_swarm.adapters import clear_python_workers, register_python_worker

        pin_mem = self.store.set_memory(
            "python.rule",
            "Target Python 3.9 stdlib only <script>alert('xss_mem')</script>",
            namespace="arch",
            author="coordinator",
            tags=["python", "security"],
            pinned=True,
        )
        self.store.set_memory(
            "scratch.draft",
            "Unpinned scratch note should not be injected into prompt",
            namespace="notes",
            pinned=False,
        )

        # 1. build_worker_prompt renders Pinned Team Knowledge block when pinned_memories are supplied
        m_prompt = self.store.add_member("prompt-w", brief="Check prompt memory block", driver="mock", post_brief=True)
        unread = self.store.get_unread_for_worker("prompt-w")
        rendered_prompt = build_worker_prompt(m_prompt, unread, pinned_memories=[pin_mem])
        self.assertIn("## Pinned Team Knowledge & Architectural Decisions", rendered_prompt)
        self.assertIn("arch/python.rule", rendered_prompt)
        self.assertIn("v1", rendered_prompt)
        # Complete prompt-w's initial turn so later runner ticks only execute target workers
        self.store.update_member("prompt-w", last_seen_seq=self.store.head_seq())

        # 2. SwarmRunner auto-injects pinned_memories into CLI workers AND PythonWorkerContext memory helpers work
        prompt_capture_file = self.root / "captured_worker_prompt.txt"
        cmd_inspector = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "from agent_swarm.store import SwarmStore\n"
            "prompt_text = sys.stdin.read()\n"
            f"Path({repr(str(prompt_capture_file))}).write_text(prompt_text, encoding='utf-8')\n"
            "st = SwarmStore(os.environ['SWARM_DB'])\n"
            "try:\n"
            "    st.post_message(os.environ['SWARM_AGENT_NAME'], '@coordinator [done] inspected pinned prompt')\n"
            "finally:\n"
            "    st.close()\n"
        )

        def py_mem_worker(ctx: object) -> str:
            # Exercise ctx.get_memory & ctx.set_memory inside a live SwarmRunner turn
            got = ctx.get_memory("python.rule", namespace="arch")  # type: ignore[attr-defined]
            assert got is not None and got.version == 1
            updated = ctx.set_memory(  # type: ignore[attr-defined]
                "worker.finding",
                "Callable worker saved structured finding",
                namespace="arch",
                tags=["callable"],
                pinned=True,
            )
            assert updated.version == 1 and updated.author == "py-mem-w"
            return "@coordinator [done] callable memory helpers verified"

        old_custom = os.environ.get("SWARM_CUSTOM_CMD")
        clear_python_workers()
        try:
            os.environ["SWARM_CUSTOM_CMD"] = f'"{sys.executable}" -c {repr(cmd_inspector)}'
            register_python_worker("py-mem-w", py_mem_worker)

            self.store.add_member(
                "cmd-mem-w",
                brief="Verify stdin prompt contains pinned memories",
                mode="spawn",
                driver="command",
                workspace_path=str(self.root),
            )
            self.store.add_member(
                "py-mem-w",
                brief="Verify PythonWorkerContext memory helpers",
                mode="spawn",
                driver="python",
                workspace_path=str(self.root),
            )

            runner = SwarmRunner(self.store, repo_root=self.root, poll_interval=0.05)
            runner.tick_once()

            self.assertTrue(prompt_capture_file.is_file())
            captured = prompt_capture_file.read_text(encoding="utf-8")
            self.assertIn("## Pinned Team Knowledge & Architectural Decisions", captured)
            self.assertIn("arch/python.rule", captured)
            self.assertNotIn("Unpinned scratch note", captured)

            saved_by_py = self.store.get_memory("worker.finding", namespace="arch")
            assert saved_by_py is not None
            self.assertEqual(saved_by_py.author, "py-mem-w")
            self.assertTrue(saved_by_py.pinned)
        finally:
            clear_python_workers()
            if old_custom is None:
                os.environ.pop("SWARM_CUSTOM_CMD", None)
            else:
                os.environ["SWARM_CUSTOM_CMD"] = old_custom

        # 3. export_swarm_report includes memory in JSON, Markdown, and XSS-safe HTML
        rep_json = json.loads(export_swarm_report(self.store, fmt="json")["content"])
        self.assertIn("memory", rep_json)
        self.assertGreaterEqual(len(rep_json["memory"]), 2)

        rep_md = export_swarm_report(self.store, fmt="md")["content"]
        self.assertIn("## Shared Knowledge Memory", rep_md)
        self.assertIn("python.rule", rep_md)

        rep_html = export_swarm_report(self.store, fmt="html")["content"]
        self.assertIn("Shared Knowledge Memory", rep_html)
        self.assertNotIn("<script>alert('xss_mem')</script>", rep_html)
        self.assertIn("&lt;script&gt;alert(", rep_html)


if __name__ == "__main__":
    unittest.main()
