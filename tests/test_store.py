from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from agent_swarm.protocol import (
    VALID_HOOK_EVENTS,
    VALID_HOOK_KINDS,
    VALID_TASK_STATUSES,
    ChannelRecord,
    HookRecord,
    MemberRecord,
    MessageRecord,
    TaskRecord,
    audit_owned_paths,
    dump_swarm_config_toml,
    list_registered_swarms,
    load_swarm_config,
    match_owned_path,
    parse_mentions,
    parse_screenshots,
    parse_simple_toml,
    parse_swarm_config_text,
    register_swarm_instance,
    render_swarm_config_template,
    resolve_db_path,
    resolve_registry_path,
    validate_checkpoint_id,
    validate_hook_id,
    validate_member_name,
    validate_task_id,
)
from agent_swarm.store import SwarmStore


class TestProtocolAndMentions(unittest.TestCase):
    def test_resolve_db_path_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            explicit_db = tmp_path / "custom" / "my.db"
            resolved = resolve_db_path(db_path=explicit_db, workspace=tmp_path)
            self.assertEqual(resolved, explicit_db.resolve() if resolved.is_absolute() else explicit_db)
            self.assertTrue(resolved.parent.exists())

            env_db = tmp_path / "env_dir" / "env.db"
            old_env = os.environ.get("SWARM_DB")
            try:
                os.environ["SWARM_DB"] = str(env_db)
                resolved_env = resolve_db_path(workspace=tmp_path)
                self.assertEqual(Path(resolved_env).resolve(), env_db.resolve())
                self.assertTrue(resolved_env.parent.exists())
            finally:
                if old_env is None:
                    os.environ.pop("SWARM_DB", None)
                else:
                    os.environ["SWARM_DB"] = old_env

            ws_dir = tmp_path / "ws"
            ws_dir.mkdir()
            old_env = os.environ.pop("SWARM_DB", None)
            try:
                resolved_ws = resolve_db_path(workspace=ws_dir)
                self.assertEqual(Path(resolved_ws).resolve(), (ws_dir / ".swarm" / "swarm.db").resolve())
            finally:
                if old_env is not None:
                    os.environ["SWARM_DB"] = old_env

    def test_validate_member_name(self) -> None:
        self.assertEqual(validate_member_name("worker"), "worker")
        self.assertEqual(validate_member_name("worker-1"), "worker-1")
        self.assertEqual(validate_member_name("a_b-99"), "a_b-99")
        self.assertEqual(validate_member_name("x" * 24), "x" * 24)

        for invalid in [
            "",
            "Worker",
            "-bad",
            "_bad",
            "x" * 25,
            "all",
            "coordinator",
            "coordinator-1",
            "coordinator-helper",
            "bad.name",
            "bad/name",
        ]:
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    validate_member_name(invalid)

    def test_parse_mentions(self) -> None:
        members, channels, mention_all = parse_mentions(
            "Hello @core and @worker-1! Contact user@example.com or foo@bar.org, check @#design and @all."
        )
        self.assertIn("core", members)
        self.assertIn("worker-1", members)
        self.assertNotIn("all", members)
        self.assertNotIn("example", members)
        self.assertNotIn("bar", members)
        self.assertEqual(channels, ["design"])
        self.assertTrue(mention_all)

    def test_parse_mentions_start_and_punctuation(self) -> None:
        members, channels, mention_all = parse_mentions("@alpha, (@beta) [@#ops]!")
        self.assertEqual(members, ["alpha", "beta"])
        self.assertEqual(channels, ["ops"])
        self.assertFalse(mention_all)


class TestSwarmStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / ".swarm" / "swarm.db"
        self.store = SwarmStore(self.db_path)

    def tearDown(self) -> None:
        if hasattr(self.store, "close"):
            self.store.close()
        self.tmpdir.cleanup()

    def test_meta_title_and_plan_persistence(self) -> None:
        self.assertIsNone(self.store.get_meta("nonexistent"))
        self.assertEqual(self.store.get_meta("nonexistent", "fallback"), "fallback")
        self.store.set_meta("custom_key", "custom_val")
        self.assertEqual(self.store.get_meta("custom_key"), "custom_val")

        self.store.set_title("Swarm Engine Build")
        self.assertEqual(self.store.get_title(), "Swarm Engine Build")

        self.assertIsNone(self.store.get_plan())
        plan_obj = {
            "goal": {"title": "Build Swarm", "line": "Ship universal multi-agent swarm"},
            "threads": [{"name": "core", "workers": ["core"], "status": "in_progress"}],
        }
        self.store.set_plan(plan_obj)
        reopened = SwarmStore(self.db_path)
        try:
            self.assertEqual(reopened.get_plan(), plan_obj)
            self.assertEqual(reopened.get_title(), "Swarm Engine Build")
        finally:
            if hasattr(reopened, "close"):
                reopened.close()

    def test_add_member_brief_wakeup_cursor_and_killed_name_rejection(self) -> None:
        # Post an earlier message before adding worker
        m0 = self.store.post_message("coordinator", "Initial note on board")
        self.assertEqual(m0.seq, 1)

        member = self.store.add_member(
            "author",
            brief="Implement parser module",
            mode="spawn",
            driver="mock",
        )
        self.assertIsInstance(member, MemberRecord)
        self.assertEqual(member.last_seen_seq, 1)
        self.assertEqual(self.store.head_seq(), 2)

        # Brief message should have seq=2 > last_seen_seq=1 and wake 'author'
        unread = self.store.get_unread_for_worker("author")
        self.assertEqual(len(unread), 1)
        self.assertEqual(unread[0].seq, 2)
        self.assertIn("@author", unread[0].text)
        self.assertIn("Implement parser module", unread[0].text)
        self.assertIsInstance(member.to_dict(), dict)
        self.assertIsInstance(unread[0].to_dict(), dict)

        # Duplicate active member rejected
        with self.assertRaises(ValueError):
            self.store.add_member("author", brief="Duplicate")

        # Kill and verify killed name cannot be reused by add_member or join_member
        killed = self.store.kill_member("author")
        self.assertEqual(len(killed), 1)
        self.assertEqual(killed[0].status, "killed")

        with self.assertRaises(ValueError):
            self.store.add_member("author", brief="Try resurrect")
        with self.assertRaises(ValueError):
            self.store.join_member("author", brief="Try external resurrect")

    def test_join_member_and_rejoin_and_group_kill(self) -> None:
        self.store.create_channel("backend", topic="Backend discussions")
        ext = self.store.join_member(
            "term-agent",
            channels=["backend"],
            brief="Joined from second terminal",
        )
        self.assertEqual(ext.mode, "external")
        self.assertEqual(ext.status, "waiting")
        self.assertIn("backend", ext.channels)

        self.store.update_member("term-agent", status="stopped", last_seen_seq=self.store.head_seq())
        rejoined = self.store.join_member("term-agent")
        self.assertEqual(rejoined.mode, "external")
        self.assertEqual(rejoined.status, "waiting")
        self.assertIn("backend", rejoined.channels)

        # Numbered group add, @group mention wakeup, and group kill
        self.store.add_member("shard-1", brief="Slice 1", post_brief=False)
        self.store.add_member("shard-2", brief="Slice 2", post_brief=False)
        self.store.add_member("shard-extra", brief="Not numbered", post_brief=False)

        msg = self.store.post_message("coordinator", "@shard run your assigned slices")
        self.assertTrue(self.store.message_wakes_member(msg, "shard-1"))
        self.assertTrue(self.store.message_wakes_member(msg, "shard-2"))
        self.assertFalse(self.store.message_wakes_member(msg, "shard-extra"))
        self.assertEqual(len(self.store.get_unread_for_worker("shard-1")), 1)
        self.assertEqual(len(self.store.get_unread_for_worker("shard-2")), 1)
        self.assertEqual(len(self.store.get_unread_for_worker("shard-extra")), 0)

        # Sender never wakes themselves
        own = self.store.post_message("shard-1", "@shard I finished slice 1")
        self.assertFalse(self.store.message_wakes_member(own, "shard-1"))
        self.assertTrue(self.store.message_wakes_member(own, "shard-2"))

        # Group kill kills shard-1 and shard-2, leaves shard-extra alive
        killed_group = self.store.kill_member("shard")
        killed_names = sorted(m.name for m in killed_group)
        self.assertEqual(killed_names, ["shard-1", "shard-2"])
        self.assertEqual(self.store.get_member("shard-extra").status, "waiting")

        # Killing already-killed group with no active members left raises ValueError
        with self.assertRaises(ValueError):
            self.store.kill_member("shard")
        with self.assertRaises(ValueError):
            self.store.kill_member("does-not-exist")

    def test_channels_cross_channel_wakeup_archive_and_main_rejection(self) -> None:
        channels = self.store.list_channels()
        self.assertTrue(any(c.name == "main" for c in channels))

        feat = self.store.create_channel("feature", topic="Feature work")
        self.assertIsInstance(feat, ChannelRecord)
        self.assertIsInstance(feat.to_dict(), dict)

        # Reject @#main
        with self.assertRaises(ValueError):
            self.store.post_message("coordinator", "Do not allow @#main broadcast")

        # Reject posting to non-existent channel
        with self.assertRaises(ValueError):
            self.store.post_message("coordinator", "hello", channel="unknown-ch")

        # Subscriptions and @#channel wakeup
        self.store.add_member("subbed", post_brief=False, channels=["feature"])
        self.store.add_member("unsubbed", post_brief=False)

        ch_msg = self.store.post_message("coordinator", "@#feature please check API spec", channel="feature")
        self.assertEqual(len(self.store.get_unread_for_worker("subbed")), 1)
        self.assertEqual(len(self.store.get_unread_for_worker("unsubbed")), 0)
        self.assertFalse(self.store.message_wakes_member(ch_msg, "coordinator"))
        self.assertTrue(self.store.message_wakes_member(ch_msg, "monitor"))
        self.assertTrue(self.store.message_wakes_member(ch_msg, "narrator"))

        # Cross-channel direct @name mention wakes unsubbed worker and appears in viewer's default read!
        cross_msg = self.store.post_message("subbed", "@unsubbed need your help in feature", channel="feature")
        unsub_unread = self.store.get_unread_for_worker("unsubbed")
        self.assertEqual(len(unsub_unread), 1)
        self.assertEqual(unsub_unread[0].seq, cross_msg.seq)

        visible_to_unsub = self.store.read_messages(since=0, viewer="unsubbed", channel=None)
        visible_seqs = [m.seq for m in visible_to_unsub]
        self.assertIn(cross_msg.seq, visible_seqs)
        self.assertNotIn(ch_msg.seq, visible_seqs)

        # Unsubscribe
        self.store.unsubscribe("feature", "subbed")
        updated_subbed = self.store.get_member("subbed")
        self.assertNotIn("feature", updated_subbed.channels)

        # Archiving main is forbidden; archiving feature blocks new posts
        with self.assertRaises(ValueError):
            self.store.archive_channel("main")

        self.store.archive_channel("feature")
        active_channels = self.store.list_channels(include_archived=False)
        self.assertFalse(any(c.name == "feature" for c in active_channels))

        with self.assertRaises(ValueError):
            self.store.post_message("coordinator", "late post", channel="feature")

    def test_wait_for_messages_concurrent_wakeup_and_timeout(self) -> None:
        self.store.add_member("listener", post_brief=False)
        start_seq = self.store.head_seq()

        # Timeout when nothing posted
        t0 = time.monotonic()
        empty = self.store.wait_for_messages(
            since=start_seq,
            viewer="listener",
            mentions_only=True,
            timeout=0.2,
            poll_interval=0.05,
        )
        self.assertEqual(empty, [])
        self.assertGreaterEqual(time.monotonic() - t0, 0.15)

        # Concurrent wakeup from background thread
        def delayed_poster() -> None:
            time.sleep(0.18)
            poster_store = SwarmStore(self.db_path)
            try:
                poster_store.post_message("coordinator", "unaddressed note")
                poster_store.post_message("coordinator", "@listener wake up now!")
            finally:
                if hasattr(poster_store, "close"):
                    poster_store.close()

        poster = threading.Thread(target=delayed_poster, daemon=True)
        poster.start()
        woken = self.store.wait_for_messages(
            since=start_seq,
            viewer="listener",
            mentions_only=True,
            timeout=3.0,
            poll_interval=0.05,
        )
        poster.join(timeout=2.0)

        self.assertEqual(len(woken), 1)
        self.assertIsInstance(woken[0], MessageRecord)
        self.assertIn("@listener wake up now!", woken[0].text)

    def test_detect_stall(self) -> None:
        self.store.add_member("worker1", post_brief=False, status="waiting")
        self.store.post_message("coordinator", "kickoff")

        not_stalled = self.store.detect_stall(idle_seconds=60.0)
        self.assertIn("stalled", not_stalled)
        self.assertIn("idle_seconds", not_stalled)
        self.assertIn("head_seq", not_stalled)
        self.assertIn("working_members", not_stalled)
        self.assertIn("waiting_members", not_stalled)
        self.assertFalse(not_stalled["stalled"])

        time.sleep(0.06)
        stalled_check = self.store.detect_stall(idle_seconds=0.01)
        self.assertIsInstance(stalled_check["stalled"], bool)
        self.assertIn("worker1", stalled_check["waiting_members"])

    def test_large_message_artifact_offloading_preserves_mentions(self) -> None:
        self.store.add_member("mid-worker", post_brief=False)
        self.store.add_member("tail-worker", post_brief=False)

        saved_path = Path(self.store.save_artifact("design_doc", "# Full Spec\nDetails here.\n"))
        self.assertTrue(saved_path.exists())
        self.assertEqual(saved_path.parent.name, "artifacts")
        self.assertIn("# Full Spec", saved_path.read_text(encoding="utf-8"))

        # Construct a >8000-char payload with @mid-worker in the middle stripped region and @tail-worker at the end
        head_chunk = "HEADER " + ("A" * 2600)
        middle_chunk = " please check this @mid-worker in middle " + ("B" * 4500)
        tail_chunk = ("C" * 1100) + " and final handoff to @tail-worker!"
        huge_text = head_chunk + middle_chunk + tail_chunk
        self.assertGreater(len(huge_text), 8000)

        msg = self.store.post_message("coordinator", huge_text, channel="main")
        # Stored DB text is compacted
        self.assertLess(len(msg.text), len(huge_text))
        self.assertIn("offloaded", msg.text)

        # Artifact file on disk contains full original huge_text
        artifacts_dir = self.db_path.parent / "artifacts"
        self.assertTrue(artifacts_dir.exists())
        msg_artifacts = sorted(artifacts_dir.glob("*msg_coordinator*.md"))
        self.assertGreaterEqual(len(msg_artifacts), 1)
        self.assertEqual(msg_artifacts[-1].read_text(encoding="utf-8"), huge_text)

        # Both @mid-worker and @tail-worker mentions from full original text must still be parsed and wake them!
        self.assertIn("mid-worker", msg.mentions)
        self.assertIn("tail-worker", msg.mentions)
        self.assertEqual(len(self.store.get_unread_for_worker("mid-worker")), 1)
        self.assertEqual(len(self.store.get_unread_for_worker("tail-worker")), 1)

    def test_detect_stall_unfinished_work_and_record_stall_alert_dedup(self) -> None:
        self.store.add_member("worker-a", post_brief=False, status="waiting")
        m1 = self.store.post_message("worker-a", "Still working on edge cases")
        time.sleep(0.05)

        info = self.store.detect_stall(idle_seconds=0.01)
        self.assertTrue(info["stalled"])
        self.assertTrue(info["unfinished_work"])

        # record_stall_alert deduplicates at the same head_seq
        self.assertTrue(self.store.record_stall_alert(m1.seq))
        self.assertFalse(self.store.record_stall_alert(m1.seq))

        # Once coordinator posts [done], unfinished_work becomes False even when idle
        m2 = self.store.post_message("coordinator", "[done] All tasks finished")
        self.assertTrue(self.store.record_stall_alert(m2.seq))
        time.sleep(0.05)
        done_info = self.store.detect_stall(idle_seconds=0.01)
        self.assertFalse(done_info["unfinished_work"])

    def test_v030_seqs_point_read_timeline_and_fork_handoff_digests(self) -> None:
        # 1. parse_screenshots
        sample_text = (
            "Finished UI pass!\n"
            "Screenshot: `/tmp/board_dark.png` | Dark mode dashboard\n"
            "Screenshot: /tmp/board_dark.png | Duplicate should be ignored\n"
            "Artifact: '/tmp/perf_report.md' | Latency numbers\n"
            "... [offloaded 9400 chars to /tmp/.swarm/artifacts/msg_ui_1.md] ...\n"
        )
        items = parse_screenshots(sample_text)
        self.assertEqual(len(items), 3)
        self.assertEqual(
            items[0],
            {"kind": "screenshot", "path": "/tmp/board_dark.png", "caption": "Dark mode dashboard"},
        )
        self.assertEqual(
            items[1],
            {"kind": "artifact", "path": "/tmp/perf_report.md", "caption": "Latency numbers"},
        )
        self.assertEqual(items[2]["kind"], "artifact")
        self.assertEqual(items[2]["path"], "/tmp/.swarm/artifacts/msg_ui_1.md")

        # 2. read_messages(seqs=[...]) exact point-read across channels, ignoring since & limit
        self.store.create_channel("design", topic="Design assets")
        m1 = self.store.post_message("coordinator", "Post one on main", channel="main")
        m2 = self.store.post_message("coordinator", "Screenshot: /tmp/a.svg | Wireframe A", channel="design")
        m3 = self.store.post_message("coordinator", "Post three on main", channel="main")
        m4 = self.store.post_message("coordinator", "Artifact: /tmp/spec.md | API contract", channel="design")

        self.assertEqual(self.store.read_messages(seqs=[]), [])
        picked = self.store.read_messages(since=999, seqs=[m4.seq, 99999, m1.seq, m2.seq], limit=1)
        self.assertEqual([m.seq for m in picked], [m1.seq, m2.seq, m4.seq])

        design_only = self.store.read_messages(seqs=[m1.seq, m2.seq, m4.seq], channel="design")
        self.assertEqual([m.seq for m in design_only], [m2.seq, m4.seq])

        # 3. list_timeline_items
        all_tl = self.store.list_timeline_items()
        self.assertEqual(len(all_tl), 2)
        self.assertEqual(all_tl[0]["seq"], m2.seq)
        self.assertEqual(all_tl[0]["kind"], "screenshot")
        self.assertEqual(all_tl[0]["path"], "/tmp/a.svg")
        self.assertEqual(all_tl[1]["seq"], m4.seq)
        self.assertEqual(all_tl[1]["kind"], "artifact")
        self.assertEqual(len(self.store.list_timeline_items(channel="main")), 0)
        self.assertEqual(len(self.store.list_timeline_items(channel="design")), 2)

        # 4. build_context_digest, record_fork, and record_handoff
        self.store.set_title("v0.3.0 Fork Test")
        self.store.set_plan({"goal": {"title": "Forking", "line": "Warm memory"}, "threads": []})
        self.store.add_member(
            "parent-w",
            brief="Investigate auth bug",
            driver="claude",
            model="claude-sonnet-4-5",
            workspace_mode="worktree",
            workspace_path="/tmp/wt/parent-w",
            branch_name="swarm/parent-w",
        )
        self.store.update_member("parent-w", session_id="claude-parent-sess-77")
        self.store.post_message("parent-w", "Found root cause in token refresh handler")

        digest = self.store.build_context_digest("parent-w")
        self.assertEqual(digest["source"], "parent-w")
        self.assertIn("token refresh handler", digest["summary_text"])
        coord_digest = self.store.build_context_digest("coordinator")
        self.assertEqual(coord_digest["source"], "coordinator")
        self.assertTrue(coord_digest["summary_text"])

        fork_rec = self.store.record_fork("child-w", "parent-w")
        self.assertEqual(fork_rec["source"], "parent-w")
        self.assertEqual(fork_rec["source_session_id"], "claude-parent-sess-77")
        self.assertEqual(fork_rec["source_branch_name"], "swarm/parent-w")
        loaded_fork = self.store.get_fork_info("child-w")
        assert loaded_fork is not None
        self.assertFalse(loaded_fork.get("consumed", False))
        self.store.mark_fork_consumed("child-w")
        consumed_fork = self.store.get_fork_info("child-w")
        assert consumed_fork is not None
        self.assertTrue(consumed_fork.get("consumed"))

        handoff_rec = self.store.record_handoff(
            "parent-w",
            "claude",
            "claude-sonnet-4-5",
            "claude-parent-sess-77",
            reason="quota_exhausted",
        )
        self.assertEqual(handoff_rec["old_driver"], "claude")
        self.assertEqual(handoff_rec["reason"], "quota_exhausted")
        self.assertIsNotNone(self.store.get_handoff_info("parent-w"))
        self.store.clear_handoff_info("parent-w")
        self.assertIsNone(self.store.get_handoff_info("parent-w"))

    def test_v040_toml_parser_config_roundtrip_and_store_health_check(self) -> None:
        # 1. parse_simple_toml: comments, tables, subtables, [[array_of_tables]], multiline triple-quoted strings, arrays
        sample_toml = '''
        # Top-level swarm config comment
        title = "Declarative Swarm #1" # inline comment
        quota_fallback = "claude,mock"
        stall_timeout = 90.5

        [plan.goal]
        title = "Ship v0.4.0"
        line = "Declarative swarm.toml & self-repairing doctor"

        [[channels]]
        name = "arch"
        topic = "Architecture design"

        [[workers]]
        name = "backend-1"
        driver = "mock"
        workspace = "worktree"
        channels = [
            "arch",
            "main",
        ]
        brief = """Implement declarative config loader.
Keep 100% Python 3.9 compatibility."""
        '''
        parsed_raw = parse_simple_toml(sample_toml)
        self.assertEqual(parsed_raw["title"], "Declarative Swarm #1")
        self.assertEqual(parsed_raw["plan"]["goal"]["title"], "Ship v0.4.0")
        self.assertEqual(len(parsed_raw["channels"]), 1)
        self.assertEqual(parsed_raw["workers"][0]["channels"], ["arch", "main"])
        self.assertIn("Python 3.9", parsed_raw["workers"][0]["brief"])

        # Malformed TOML raises ValueError
        with self.assertRaises(ValueError):
            parse_simple_toml("broken = [1, 2")

        # 2. Normalized config parsing, template rendering, and dump -> parse round-trip
        norm = parse_swarm_config_text(sample_toml)
        self.assertEqual(norm["title"], "Declarative Swarm #1")
        self.assertEqual(norm["quota_fallback"], "claude,mock")
        self.assertAlmostEqual(float(norm["stall_timeout"]), 90.5, places=1)
        self.assertEqual(norm["channels"][0]["name"], "arch")
        self.assertEqual(norm["workers"][0]["name"], "backend-1")

        dumped = dump_swarm_config_toml(norm)
        roundtripped = parse_swarm_config_text(dumped)
        self.assertEqual(roundtripped["title"], norm["title"])
        self.assertEqual(roundtripped["quota_fallback"], norm["quota_fallback"])
        self.assertEqual(len(roundtripped["channels"]), 1)
        self.assertEqual(roundtripped["workers"][0]["name"], "backend-1")

        tpl = render_swarm_config_template(title="Template Swarm")
        tpl_cfg = parse_swarm_config_text(tpl)
        self.assertEqual(tpl_cfg["title"], "Template Swarm")

        toml_file = Path(self.tmpdir.name) / "swarm.toml"
        toml_file.write_text(dumped, encoding="utf-8")
        loaded_from_disk = load_swarm_config(toml_file)
        self.assertEqual(loaded_from_disk["title"], "Declarative Swarm #1")

        # 3. SwarmStore.health_check()
        self.store.create_channel("ops", topic="Operations")
        self.store.add_member("w-alive", brief="Active", driver="mock")
        self.store.add_member("w-dead", brief="To kill", driver="mock")
        self.store.kill_member("w-dead")

        hc = self.store.health_check()
        self.assertTrue(hc["ok"], f"Store health_check failed: {hc}")
        self.assertEqual(hc["integrity"].lower(), "ok")
        self.assertEqual(hc["journal_mode"].lower(), "wal")
        self.assertGreater(hc["db_size_bytes"], 0)
        self.assertEqual(hc["head_seq"], self.store.head_seq())
        self.assertGreaterEqual(hc["member_counts"].get("waiting", 0), 1)
        self.assertGreaterEqual(hc["member_counts"].get("killed", 0), 1)
        self.assertGreaterEqual(hc["channel_count"], 2)
        self.assertTrue(hc["dirs_writable"])

    def test_v050_task_dag_store_cycles_unblocking_and_toml_roundtrip(self) -> None:
        self.assertIn("blocked", VALID_TASK_STATUSES)
        self.assertIn("review", VALID_TASK_STATUSES)
        self.assertEqual(validate_task_id("t-1"), "t-1")
        with self.assertRaises(ValueError):
            validate_task_id("Invalid_Upper")
        with self.assertRaises(ValueError):
            validate_task_id("-bad")

        # 1. Auto-ID & explicit ID creation + initial pending vs blocked status
        auto1 = self.store.create_task(title="Auto task 1")
        auto2 = self.store.create_task(title="Auto task 2")
        self.assertEqual(auto1.id, "t-1")
        self.assertEqual(auto2.id, "t-2")
        self.assertIsInstance(auto1, TaskRecord)

        t_a = self.store.create_task("schema", title="Design DB schema")
        t_b = self.store.create_task("auth", title="Build auth middleware")
        t_c = self.store.create_task(
            "api",
            title="Implement REST API",
            assignee="api-worker",
            verifier="qa",
            depends_on=["schema", "auth"],
        )
        self.assertEqual(t_a.status, "pending")
        self.assertEqual(t_b.status, "pending")
        self.assertEqual(t_c.status, "blocked")

        # 2. Missing dependency, self-dependency, and cycle rejection
        with self.assertRaises(ValueError):
            self.store.create_task("bad-dep", title="Missing dep", depends_on=["does-not-exist"])
        with self.assertRaises(ValueError):
            self.store.update_task("schema", depends_on=["schema"])
        with self.assertRaises(ValueError) as ctx:
            self.store.update_task("schema", depends_on=["api"])
        self.assertIn("cycle", str(ctx.exception).lower())

        # 3. Fan-in unblock: t_c unblocks ONLY after BOTH schema and auth are done
        _, unblocked_partial = self.store.update_task("schema", status="done")
        self.assertEqual(unblocked_partial, [])
        self.assertEqual(self.store.get_task("api").status, "blocked")

        _, unblocked_all = self.store.update_task("auth", status="done")
        self.assertEqual([t.id for t in unblocked_all], ["api"])
        self.assertEqual(self.store.get_task("api").status, "pending")

        # 4. delete_task dependency guard
        self.store.create_task("deploy", title="Deploy prod", depends_on=["api"])
        with self.assertRaises(ValueError):
            self.store.delete_task("api")
        self.assertTrue(self.store.delete_task("deploy"))

        # 5. claim_ready_tasks & build_task_graph topological layers
        claimed = self.store.claim_ready_tasks()
        self.assertEqual([t.id for t in claimed], ["api"])
        self.assertEqual(self.store.get_task("api").status, "in_progress")
        self.assertTrue(self.store.get_task("api").dispatched)
        self.assertEqual(self.store.claim_ready_tasks(), [])

        graph = self.store.build_task_graph()
        self.assertGreaterEqual(len(graph["edges"]), 2)
        layers = graph["layers"]
        self.assertGreaterEqual(len(layers), 2)
        self.assertIn("schema", layers[0])
        self.assertIn("auth", layers[0])
        self.assertIn("api", layers[1])

        # 6. [[tasks]] in swarm.toml round-trip
        toml_with_tasks = (
            'title = "DAG Swarm"\n\n'
            "[[tasks]]\n"
            'id = "step-1"\n'
            'title = "Prepare schema"\n'
            'assignee = "w1"\n\n'
            "[[tasks]]\n"
            'id = "step-2"\n'
            'title = "Build endpoint"\n'
            'assignee = "w2"\n'
            'verifier = "qa"\n'
            'depends_on = ["step-1"]\n'
        )
        cfg = parse_swarm_config_text(toml_with_tasks)
        self.assertEqual(len(cfg["tasks"]), 2)
        self.assertEqual(cfg["tasks"][1]["depends_on"], ["step-1"])
        dumped = dump_swarm_config_toml(cfg)
        cfg2 = parse_swarm_config_text(dumped)
        self.assertEqual(len(cfg2["tasks"]), 2)
        self.assertEqual(cfg2["tasks"][1]["id"], "step-2")
        self.assertEqual(cfg2["tasks"][1]["depends_on"], ["step-1"])

    def test_v060_fts5_search_turn_telemetry_and_board_compaction(self) -> None:
        # 1. search_messages: keyword, special chars (no FTS5 syntax error), filters, and offloaded artifacts
        self.store.create_channel("search-ch", topic="Search testing")
        m_main = self.store.post_message("alice", "Migrating storage index to WAL FTS5 engine", channel="main")
        m_sub = self.store.post_message("bob", "@backend [done] #4 -foo:bar special token check", channel="search-ch")

        # Offloaded >8000-char message with unique needle only in the stripped middle section
        huge_doc = ("H" * 2600) + " NEEDLE_IN_ARTIFACT_9911 " + ("T" * 6000)
        self.store.post_message("alice", huge_doc, channel="main")

        hits_wal = self.store.search_messages("FTS5 engine")
        self.assertTrue(any(h.get("seq") == m_main.seq for h in hits_wal))

        # Special characters must never raise sqlite3.OperationalError: fts5: syntax error
        hits_special = self.store.search_messages('@backend [done] #4 -foo:bar "special" * ()')
        self.assertIsInstance(hits_special, list)

        # Channel & sender filtering
        hits_ch = self.store.search_messages("special token", channel="search-ch", sender="bob")
        self.assertEqual([h.get("seq") for h in hits_ch if h.get("kind") == "message"], [m_sub.seq])
        self.assertEqual(self.store.search_messages("special token", channel="main"), [])

        # Artifact search
        art_hits = self.store.search_messages("NEEDLE_IN_ARTIFACT_9911", include_artifacts=True)
        self.assertTrue(any(h.get("kind") == "artifact" for h in art_hits))
        self.assertEqual(self.store.search_messages("NEEDLE_IN_ARTIFACT_9911", include_artifacts=False), [])

        # 2. record_turn_telemetry & get_telemetry_summary
        self.store.record_turn_telemetry(
            "w-fast",
            "codex",
            model="gpt-5-codex",
            ok=True,
            duration_ms=420,
            unread_count=2,
            output_chars=180,
            max_seq=3,
        )
        self.store.record_turn_telemetry(
            "w-fast",
            "codex",
            ok=False,
            interrupted=True,
            duration_ms=150,
            unread_count=1,
            output_chars=0,
            max_seq=4,
            error="interrupted",
        )
        self.store.record_turn_telemetry(
            "w-backup",
            "claude",
            ok=False,
            quota_exhausted=True,
            duration_ms=90,
            unread_count=1,
            output_chars=0,
            max_seq=5,
            error="429 quota",
        )
        summary = self.store.get_telemetry_summary()
        self.assertEqual(summary["total_turns"], 3)
        self.assertEqual(summary["ok_turns"], 1)
        self.assertEqual(summary["interrupted_turns"], 1)
        self.assertEqual(summary["quota_events"], 1)
        self.assertEqual(summary["total_duration_ms"], 660)
        self.assertGreater(summary["avg_duration_ms"], 0.0)
        self.assertIn("w-fast", summary["by_worker"])
        self.assertIn("codex", summary["by_driver"])
        self.assertEqual(self.store.get_telemetry_summary(worker="w-backup")["total_turns"], 1)

        # 3. compact_messages: archive chatter, preserve [done] milestones, monotonic seq even after full compact
        c1 = self.store.post_message("bob", "early chatter 1")
        c2 = self.store.post_message("bob", "@coordinator [done] critical milestone alpha")
        c3 = self.store.post_message("bob", "early chatter 2")
        c4 = self.store.post_message("bob", "recent active context")

        comp1 = self.store.compact_messages(
            before_seq=c3.seq,
            summary="Archived early chatter",
            preserve_milestones=True,
        )
        self.assertTrue(comp1["ok"])
        self.assertGreaterEqual(comp1["archived_count"], 2)
        self.assertTrue(Path(comp1["archive_path"]).exists())
        self.assertIsNotNone(comp1["summary_seq"])

        remaining_seqs = {m.seq for m in self.store.read_messages(since=0, channel="*", limit=500)}
        self.assertNotIn(c1.seq, remaining_seqs)
        self.assertNotIn(c3.seq, remaining_seqs)
        self.assertIn(c2.seq, remaining_seqs, "[done] milestone must be preserved when preserve_milestones=True")
        self.assertIn(c4.seq, remaining_seqs)

        # Full compaction up to current head_seq with preserve_milestones=False must keep future seq strictly monotonic
        head_before_full = self.store.head_seq()
        comp2 = self.store.compact_messages(before_seq=head_before_full, preserve_milestones=False)
        self.assertTrue(comp2["ok"])
        self.assertGreater(comp2["summary_seq"], head_before_full)
        after_msg = self.store.post_message("coordinator", "Fresh post after full compaction")
        self.assertGreater(after_msg.seq, comp2["summary_seq"])

    def test_v070_get_board_digest_snapshot(self) -> None:
        self.store.set_title("v0.7.0 TUI Digest Swarm")
        self.store.create_channel("tui-ch", topic="TUI feed")
        self.store.add_member("tui-worker", brief="Render terminal panes", driver="mock", channels=["tui-ch"])
        self.store.create_task("t-tui", title="Build TUI", assignee="tui-worker")
        self.store.record_turn_telemetry("tui-worker", "mock", ok=True, duration_ms=55, unread_count=1, output_chars=40)
        self.store.post_message("coordinator", "Main board update", channel="main")
        self.store.post_message("tui-worker", "[done] TUI pane ready", channel="tui-ch")

        digest = self.store.get_board_digest(channel="*", message_limit=20)
        self.assertEqual(digest["title"], "v0.7.0 TUI Digest Swarm")
        self.assertEqual(digest["head_seq"], self.store.head_seq())
        self.assertTrue(any(m["name"] == "tui-worker" for m in digest["members"]))
        self.assertTrue(any(c["name"] == "tui-ch" for c in digest["channels"]))
        self.assertIn("pending", digest["task_counts"])
        self.assertGreaterEqual(digest["telemetry"]["total_turns"], 1)
        self.assertIn("stalled", digest["stall"])
        self.assertGreaterEqual(len(digest["messages"]), 2)

        ch_digest = self.store.get_board_digest(channel="tui-ch", message_limit=10)
        self.assertTrue(all(m["channel"] == "tui-ch" for m in ch_digest["messages"]))

    def test_v080_owned_path_globs_member_policies_collisions_and_toml(self) -> None:
        # 1. match_owned_path & audit_owned_paths
        self.assertTrue(match_owned_path("any/file.py", []))
        patterns = ["src/**", "!src/generated/**", "README.md"]
        self.assertTrue(match_owned_path("src/app.py", patterns))
        self.assertTrue(match_owned_path("./src/deep/nested/mod.py", patterns))
        self.assertTrue(match_owned_path("README.md", patterns))
        self.assertFalse(match_owned_path("src/generated/proto.py", patterns))
        self.assertFalse(match_owned_path("tests/test_app.py", patterns))
        self.assertFalse(match_owned_path("docs/README.md", patterns))

        # Negation-only patterns start allowed=True
        neg_only = ["!secrets/**", "!*.lock"]
        self.assertTrue(match_owned_path("src/main.py", neg_only))
        self.assertFalse(match_owned_path("secrets/token.txt", neg_only))
        self.assertFalse(match_owned_path("uv.lock", neg_only))

        # **/basename patterns match root and nested paths
        self.assertTrue(match_owned_path("config.json", ["**/config.json"]))
        self.assertTrue(match_owned_path("pkg/sub/config.json", ["**/config.json"]))

        unenforced = audit_owned_paths(["a.py", "b.py"], [])
        self.assertFalse(unenforced["enforced"])
        self.assertTrue(unenforced["ok"])

        audited = audit_owned_paths(["src/a.py", "src/generated/x.py", "tests/t.py"], patterns)
        self.assertTrue(audited["enforced"])
        self.assertFalse(audited["ok"])
        self.assertEqual(audited["allowed_files"], ["src/a.py"])
        self.assertEqual(audited["violations"], ["src/generated/x.py", "tests/t.py"])

        # 2. Member policies & scope collision detection (error on inherit vs warn on worktree)
        self.assertEqual(self.store.get_member_policy("unset-w")["owned_paths"], [])
        self.store.add_member("inh-a", post_brief=False, workspace_mode="inherit")
        self.store.add_member("inh-b", post_brief=False, workspace_mode="inherit")
        self.store.add_member("wt-a", post_brief=False, workspace_mode="worktree")
        self.store.add_member("wt-b", post_brief=False, workspace_mode="worktree")

        self.store.set_member_policy("inh-a", owned_paths=["src/**"], verify_cmd="python3 -m unittest")
        self.store.set_member_policy("inh-b", owned_paths=["src/api/**"])
        self.store.set_member_policy("wt-a", owned_paths=["docs/**"])
        self.store.set_member_policy("wt-b", owned_paths=["docs/**"])

        pol_a = self.store.get_member_policy("inh-a")
        self.assertEqual(pol_a["owned_paths"], ["src/**"])
        self.assertEqual(pol_a["verify_cmd"], "python3 -m unittest")
        self.assertIn("inh-a", self.store.list_member_policies())

        collisions = self.store.check_scope_collisions()
        inh_col = [c for c in collisions if set(c["workers"]) == {"inh-a", "inh-b"}]
        wt_col = [c for c in collisions if set(c["workers"]) == {"wt-a", "wt-b"}]
        self.assertEqual(len(inh_col), 1)
        self.assertEqual(inh_col[0]["severity"], "error")
        self.assertEqual(len(wt_col), 1)
        self.assertEqual(wt_col[0]["severity"], "warn")

        # 3. swarm.toml owned_paths & verify_cmd round-trip
        toml_guard = (
            'title = "Guarded Swarm"\n'
            'verify_cmd = "python3 -m unittest"\n\n'
            "[[workers]]\n"
            'name = "api-author"\n'
            'driver = "mock"\n'
            'workspace = "worktree"\n'
            'owned_paths = ["src/api/**", "!src/api/vendor/**"]\n'
            'verify_cmd = "python3 -m unittest tests/test_store.py"\n'
            'brief = "Implement API"\n'
        )
        cfg = parse_swarm_config_text(toml_guard)
        self.assertEqual(cfg["workers"][0]["owned_paths"], ["src/api/**", "!src/api/vendor/**"])
        self.assertIn("test_store.py", cfg["workers"][0]["verify_cmd"])
        dumped = dump_swarm_config_toml(cfg)
        cfg2 = parse_swarm_config_text(dumped)
        self.assertEqual(cfg2["workers"][0]["owned_paths"], ["src/api/**", "!src/api/vendor/**"])
        self.assertEqual(cfg2["workers"][0]["verify_cmd"], cfg["workers"][0]["verify_cmd"])

    def test_v090_multi_swarm_registry_and_constant_time_bearer_auth(self) -> None:
        # 1. Sandbox-safe registry resolution, multi-DB registration, ordering, and prune_missing
        reg_file = Path(self.tmpdir.name) / "isolated_registry.json"
        self.assertEqual(Path(resolve_registry_path(reg_file)).resolve(), reg_file.resolve())
        # Default resolve_registry_path() must never raise PermissionError inside restricted sandboxes
        default_reg = resolve_registry_path()
        self.assertIsInstance(default_reg, Path)

        db_one = Path(self.tmpdir.name) / "proj1" / ".swarm" / "swarm.db"
        db_two = Path(self.tmpdir.name) / "proj2" / ".swarm" / "swarm.db"
        st_one = SwarmStore(db_one)
        st_two = SwarmStore(db_two)
        try:
            st_one.set_title("Swarm One")
            st_two.set_title("Swarm Two")
        finally:
            if hasattr(st_one, "close"):
                st_one.close()
            if hasattr(st_two, "close"):
                st_two.close()

        register_swarm_instance(db_one, title="Swarm One", workspace_root=str(db_one.parent.parent), registry_path=reg_file)
        time.sleep(0.02)
        register_swarm_instance(
            db_two,
            title="Swarm Two",
            workspace_root=str(db_two.parent.parent),
            web_url="http://127.0.0.1:9999",
            registry_path=reg_file,
        )

        listed = list_registered_swarms(registry_path=reg_file, prune_missing=True)
        self.assertEqual(len(listed), 2)
        self.assertEqual(listed[0]["title"], "Swarm Two")
        self.assertEqual(listed[1]["title"], "Swarm One")

        # Deleting db_one prunes it automatically when prune_missing=True
        db_one.unlink()
        pruned = list_registered_swarms(registry_path=reg_file, prune_missing=True)
        self.assertEqual(len(pruned), 1)
        self.assertEqual(pruned[0]["title"], "Swarm Two")

        # 2. Cryptographic Bearer-Token auth lifecycle & constant-time verification
        self.assertFalse(self.store.is_auth_enabled())
        self.assertIsNone(self.store.get_auth_token())
        self.assertFalse(self.store.verify_auth_token("any-token"))

        state_on = self.store.set_auth_enabled(True)
        self.assertTrue(state_on["auth_enabled"])
        self.assertTrue(state_on["has_token"])
        self.assertTrue(self.store.is_auth_enabled())

        tok1 = self.store.ensure_auth_token()
        self.assertGreaterEqual(len(tok1), 32)
        self.assertEqual(self.store.ensure_auth_token(rotate=False), tok1)
        self.assertTrue(self.store.verify_auth_token(tok1))
        self.assertTrue(self.store.verify_auth_token(f"  {tok1}  "))
        self.assertFalse(self.store.verify_auth_token("wrong-token"))
        self.assertFalse(self.store.verify_auth_token(""))
        self.assertFalse(self.store.verify_auth_token(None))

        tok2 = self.store.ensure_auth_token(rotate=True)
        self.assertNotEqual(tok2, tok1)
        self.assertFalse(self.store.verify_auth_token(tok1))
        self.assertTrue(self.store.verify_auth_token(tok2))

        self.store.set_auth_enabled(False)
        self.assertFalse(self.store.is_auth_enabled())

        # v1.1.0: get_message(seq) helper & driver="python" config validation
        m_exact = self.store.post_message("coordinator", "Exact get_message lookup check")
        fetched = self.store.get_message(m_exact.seq)
        assert fetched is not None
        self.assertEqual(fetched.seq, m_exact.seq)
        self.assertEqual(fetched.text, "Exact get_message lookup check")
        self.assertIsNone(self.store.get_message(9999999))

        py_cfg = parse_swarm_config_text(
            'title = "Python SDK Swarm"\n\n[[workers]]\nname = "py-w"\ndriver = "python"\nbrief = "Callable"\n'
        )
        self.assertEqual(py_cfg["workers"][0]["driver"], "python")

    def test_v120_online_sqlite_checkpoints_and_undoable_time_travel_restore(self) -> None:
        # 1. validate_checkpoint_id security & format validation
        self.assertEqual(validate_checkpoint_id("cp-1"), "cp-1")
        self.assertEqual(validate_checkpoint_id("pre_merge-2026"), "pre_merge-2026")
        for bad_cp in ("", "../escape", "sub/cp", "sub\\cp", "UpperCase", "bad space", "-lead"):
            with self.subTest(bad_cp=bad_cp):
                with self.assertRaises(ValueError):
                    validate_checkpoint_id(bad_cp)

        # 2. Baseline state -> create auto & named checkpoints
        self.store.set_title("Baseline Clean State")
        self.store.add_member("good-worker", brief="Clean task", driver="mock")
        self.store.create_task("t-good", title="Approved baseline task")
        m_base = self.store.post_message("coordinator", "Approved baseline milestone")
        baseline_head = self.store.head_seq()
        self.assertEqual(m_base.seq, baseline_head)

        cp_auto = self.store.create_checkpoint(label="Auto cp-1")
        self.assertEqual(cp_auto["id"], "cp-1")
        cp_named = self.store.create_checkpoint("safe-point", label="Before risky experiment")
        self.assertEqual(cp_named["id"], "safe-point")
        self.assertEqual(cp_named["head_seq"], baseline_head)
        with self.assertRaises(ValueError):
            self.store.create_checkpoint("safe-point", label="Duplicate ID")

        # 3. Mutate messages, members, tasks, and title
        self.store.set_title("Mutated Experimental State")
        self.store.add_member("rogue-worker", brief="Unwanted worker", driver="mock")
        self.store.create_task("t-rogue", title="Unwanted task")
        self.store.post_message("rogue-worker", "Experimental noise 1")
        self.store.post_message("rogue-worker", "Experimental noise 2")
        mutated_head = self.store.head_seq()
        self.assertGreater(mutated_head, baseline_head)

        # 4. Restore 'safe-point' (creating automatic pre-restore-* safety backup!)
        restore_res = self.store.restore_checkpoint("safe-point", create_safety_backup=True, post_notice=False)
        self.assertTrue(restore_res["ok"])
        safety_id = restore_res["safety_checkpoint_id"]
        self.assertIsNotNone(safety_id)
        assert safety_id is not None
        self.assertTrue(safety_id.startswith("pre-restore-"))

        self.assertEqual(self.store.get_title(), "Baseline Clean State")
        self.assertEqual(self.store.head_seq(), baseline_head)
        self.assertIsNone(self.store.get_member("rogue-worker"))
        self.assertIsNone(self.store.get_task("t-rogue"))

        # 5. Undo the restore (roll forward!) by restoring the automatic safety_checkpoint_id
        forward_res = self.store.restore_checkpoint(safety_id, create_safety_backup=False, post_notice=False)
        self.assertTrue(forward_res["ok"])
        self.assertEqual(self.store.get_title(), "Mutated Experimental State")
        self.assertEqual(self.store.head_seq(), mutated_head)
        self.assertIsNotNone(self.store.get_member("rogue-worker"))
        self.assertIsNotNone(self.store.get_task("t-rogue"))

        # 6. list_checkpoints, get_checkpoint, delete_checkpoint
        all_cps = self.store.list_checkpoints()
        cp_ids = {c["id"] for c in all_cps}
        self.assertIn("cp-1", cp_ids)
        self.assertIn("safe-point", cp_ids)
        self.assertIn(safety_id, cp_ids)
        self.assertIsNotNone(self.store.get_checkpoint("safe-point"))
        self.assertTrue(self.store.delete_checkpoint("cp-1"))
        self.assertFalse(self.store.delete_checkpoint("cp-1"))

    def test_v130_hooks_store_redaction_wildcard_toml_and_deliveries(self) -> None:
        self.assertIn("on_done", VALID_HOOK_EVENTS)
        self.assertIn("*", VALID_HOOK_EVENTS)
        self.assertEqual(set(VALID_HOOK_KINDS), {"http", "command"})
        self.assertEqual(validate_hook_id("hook-1"), "hook-1")
        for bad_hid in ("", "../bad", "Upper", "a/b"):
            with self.assertRaises(ValueError):
                validate_hook_id(bad_hid)

        # 1. Auto & named hook creation + input validation
        h_auto = self.store.add_hook(
            events=["on_done", "on_stall"],
            kind="http",
            target="https://hooks.example.com/notify",
            secret="top_secret_hmac_key_42",
        )
        self.assertIsInstance(h_auto, HookRecord)
        self.assertEqual(h_auto.id, "hook-1")
        d_redacted = h_auto.to_dict(redact_secret=True)
        self.assertTrue(d_redacted["has_secret"])
        self.assertEqual(d_redacted["secret"], "***")
        self.assertNotIn("top_secret_hmac_key_42", str(d_redacted))

        # Validation errors: non-HTTP target for http hook, invalid event, duplicate ID
        with self.assertRaises(ValueError):
            self.store.add_hook("bad-url", events=["on_done"], kind="http", target="ftp://example.com")
        with self.assertRaises(ValueError):
            self.store.add_hook("bad-ev", events=["on_nonexistent"], kind="command", target="echo 1")
        with self.assertRaises(ValueError):
            self.store.add_hook("hook-1", events=["on_done"], kind="command", target="echo dup")

        # 2. Wildcard '*' matching & enabled_only filter
        h_wild = self.store.add_hook("wild-cmd", events=["*"], kind="command", target="echo wild")
        self.assertEqual(h_wild.id, "wild-cmd")
        on_err_hooks = self.store.list_hooks(event="on_error", enabled_only=True)
        self.assertEqual([h.id for h in on_err_hooks], ["wild-cmd"])

        self.store.update_hook("wild-cmd", enabled=False)
        self.assertEqual(self.store.list_hooks(event="on_error", enabled_only=True), [])
        self.assertEqual(len(self.store.list_hooks(event="on_error", enabled_only=False)), 1)

        # 3. [[hooks]] TOML round-trip without leaking secrets
        toml_hooks = (
            'title = "Hooked Swarm"\n\n'
            "[[hooks]]\n"
            'id = "ci-hook"\n'
            'kind = "http"\n'
            'target = "https://ci.example.com/webhook"\n'
            'events = ["on_done", "on_merge"]\n'
            "enabled = true\n"
            "timeout_sec = 12.5\n"
        )
        cfg = parse_swarm_config_text(toml_hooks)
        self.assertEqual(len(cfg["hooks"]), 1)
        cfg["hooks"][0]["secret"] = "DO_NOT_LEAK_SECRET_999"
        dumped = dump_swarm_config_toml(cfg)
        self.assertNotIn("DO_NOT_LEAK_SECRET_999", dumped)
        cfg2 = parse_swarm_config_text(dumped)
        self.assertEqual(cfg2["hooks"][0]["id"], "ci-hook")
        self.assertEqual(cfg2["hooks"][0]["events"], ["on_done", "on_merge"])

        # 4. Delivery audit log & delete_hook
        rec = self.store.record_hook_delivery(
            "hook-1",
            "on_done",
            "http",
            "https://hooks.example.com/notify",
            ok=True,
            status_code=200,
            duration_ms=34,
        )
        self.assertTrue(rec["ok"])
        delivs = self.store.list_hook_deliveries(hook_id="hook-1")
        self.assertEqual(len(delivs), 1)
        self.assertEqual(delivs[0]["status_code"], 200)
        self.assertTrue(self.store.delete_hook("wild-cmd"))
        self.assertFalse(self.store.delete_hook("wild-cmd"))

    def test_v140_opencode_driver_validation_and_micro_benchmark(self) -> None:
        # 1. driver = "opencode" validation and swarm.toml round-trip
        toml_oc = (
            'title = "OpenCode Swarm"\n\n'
            "[[workers]]\n"
            'name = "oc-author"\n'
            'driver = "opencode"\n'
            'model = "anthropic/claude-sonnet-4-5"\n'
            'workspace = "worktree"\n'
            'brief = "Implement slice with OpenCode"\n'
        )
        cfg = parse_swarm_config_text(toml_oc)
        self.assertEqual(cfg["workers"][0]["driver"], "opencode")
        dumped = dump_swarm_config_toml(cfg)
        cfg2 = parse_swarm_config_text(dumped)
        self.assertEqual(cfg2["workers"][0]["driver"], "opencode")
        self.assertEqual(cfg2["workers"][0]["model"], "anthropic/claude-sonnet-4-5")

        # 2. SwarmStore.run_micro_benchmark isolated execution (zero live DB or registry pollution)
        self.store.post_message("coordinator", "Live board seed before micro-benchmark")
        head_before = self.store.head_seq()
        bench_reg = Path(self.tmpdir.name) / "bench_isolated_registry.json"
        old_reg = os.environ.get("SWARM_REGISTRY")
        try:
            os.environ["SWARM_REGISTRY"] = str(bench_reg)
            res = self.store.run_micro_benchmark(message_count=60, reader_threads=2)
        finally:
            if old_reg is None:
                os.environ.pop("SWARM_REGISTRY", None)
            else:
                os.environ["SWARM_REGISTRY"] = old_reg

        self.assertTrue(res["ok"], f"run_micro_benchmark failed: {res}")
        self.assertEqual(res["message_count"], 60)
        self.assertEqual(res["reader_threads"], 2)
        self.assertIsInstance(res["fts5_enabled"], bool)
        self.assertGreater(res["write_msgs_per_sec"], 0.0)
        self.assertGreaterEqual(res["write_p50_ms"], 0.0)
        self.assertGreaterEqual(res["write_p95_ms"], res["write_p50_ms"])
        self.assertGreater(res["point_read_ops_per_sec"], 0.0)
        self.assertGreater(res["fts_search_ops_per_sec"], 0.0)
        self.assertGreaterEqual(res["checkpoint_ms"], 0.0)
        self.assertGreater(res["total_elapsed_ms"], 0.0)

        # Live DB head_seq and isolated registry must remain untouched
        self.assertEqual(self.store.head_seq(), head_before)
        self.assertEqual(list_registered_swarms(registry_path=bench_reg), [])

    def test_v150_versioned_knowledge_memory_store_and_toml(self) -> None:
        from agent_swarm.protocol import (
            MemoryRecord,
            validate_memory_key,
            validate_memory_namespace,
        )

        # 1. Namespace & key validation rules
        self.assertEqual(validate_memory_namespace("global"), "global")
        self.assertEqual(validate_memory_namespace("arch_v2-team"), "arch_v2-team")
        self.assertEqual(validate_memory_key("api/auth.jwt-v2_key"), "api/auth.jwt-v2_key")

        for bad_ns in ("", "Upper", "bad space", "-lead", "a/b", "../x"):
            with self.subTest(bad_ns=bad_ns):
                with self.assertRaises(ValueError):
                    validate_memory_namespace(bad_ns)

        for bad_key in ("", "../escape", "a/../b", "/leading", "trailing/", "bad space", "-lead"):
            with self.subTest(bad_key=bad_key):
                with self.assertRaises(ValueError):
                    validate_memory_key(bad_key)

        # 2. Versioned set_memory (v1 -> v2 preserving pinned & tags when None), get, list, search, digest, delete
        m_v1 = self.store.set_memory(
            "api.auth",
            "Use Bearer tokens on /mcp",
            namespace="arch",
            author="core",
            tags=["security", "auth"],
            pinned=True,
            source_seq=42,
        )
        self.assertIsInstance(m_v1, MemoryRecord)
        self.assertEqual(m_v1.version, 1)
        self.assertTrue(m_v1.pinned)
        self.assertEqual(m_v1.tags, ["security", "auth"])
        self.assertEqual(m_v1.source_seq, 42)
        d1 = m_v1.to_dict()
        self.assertEqual(d1["namespace"], "arch")
        self.assertEqual(d1["key"], "api.auth")
        self.assertEqual(d1["version"], 1)

        m_v2 = self.store.set_memory(
            "api.auth",
            "Use constant-time hmac.compare_digest Bearer tokens on /mcp",
            namespace="arch",
            author="interfaces",
        )
        self.assertEqual(m_v2.version, 2)
        self.assertTrue(m_v2.pinned, "Updating value with pinned=None must preserve existing pinned=True")
        self.assertEqual(m_v2.tags, ["security", "auth"], "Updating value with tags=None must preserve existing tags")
        self.assertEqual(m_v2.author, "interfaces")

        self.store.set_memory(
            "db.wal",
            "SQLite WAL busy_timeout=15000ms",
            namespace="global",
            author="core",
            tags=["sqlite", "perf"],
            pinned=False,
        )

        fetched = self.store.get_memory("api.auth", namespace="arch")
        assert fetched is not None
        self.assertEqual(fetched.version, 2)
        self.assertIn("compare_digest", fetched.value)
        self.assertIsNone(self.store.get_memory("nonexistent", namespace="arch"))

        pinned_only = self.store.list_memory(pinned_only=True)
        self.assertEqual([(m.namespace, m.key) for m in pinned_only], [("arch", "api.auth")])

        by_ns = self.store.list_memory(namespace="global")
        self.assertEqual([(m.namespace, m.key) for m in by_ns], [("global", "db.wal")])

        by_tag = self.store.list_memory(tag="sqlite")
        self.assertEqual([(m.namespace, m.key) for m in by_tag], [("global", "db.wal")])

        hits = self.store.search_memory("compare_digest security")
        self.assertEqual([(m.namespace, m.key) for m in hits], [("arch", "api.auth")])
        self.assertEqual(self.store.search_memory("compare_digest", namespace="global"), [])

        digest = self.store.get_board_digest()
        self.assertEqual(digest.get("memory_count"), 2)
        self.assertEqual(digest.get("pinned_memory_count"), 1)
        hc = self.store.health_check()
        self.assertEqual(hc.get("memory_count"), 2)
        self.assertEqual(hc.get("pinned_memory_count"), 1)

        self.assertTrue(self.store.delete_memory("db.wal", namespace="global"))
        self.assertFalse(self.store.delete_memory("db.wal", namespace="global"))
        self.assertEqual(len(self.store.list_memory()), 1)

        # 3. [[memory]] TOML parsing & dump round-trip
        toml_mem = (
            'title = "Memory Enabled Swarm"\n\n'
            "[[memory]]\n"
            'namespace = "arch"\n'
            'key = "python.target"\n'
            'value = "Python 3.9+ zero external deps"\n'
            'tags = ["python", "stdlib"]\n'
            "pinned = true\n"
        )
        cfg = parse_swarm_config_text(toml_mem)
        self.assertEqual(len(cfg["memory"]), 1)
        self.assertEqual(cfg["memory"][0]["namespace"], "arch")
        self.assertEqual(cfg["memory"][0]["key"], "python.target")
        self.assertTrue(cfg["memory"][0]["pinned"])

        dumped = dump_swarm_config_toml(cfg)
        cfg2 = parse_swarm_config_text(dumped)
        self.assertEqual(len(cfg2["memory"]), 1)
        self.assertEqual(cfg2["memory"][0]["key"], "python.target")
        self.assertEqual(cfg2["memory"][0]["tags"], ["python", "stdlib"])
        self.assertTrue(cfg2["memory"][0]["pinned"])


if __name__ == "__main__":
    unittest.main()
