from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from agent_swarm.runner import SwarmRunner
from agent_swarm.store import SwarmStore
from agent_swarm.web_server import SwarmWebServer
from agent_swarm.workspaces import WorkspaceManager

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = REPO_ROOT / "bin" / "agent-swarm"


class TestSwarmWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.repo_dir = Path(self.tmpdir.name) / "web_repo"
        self.repo_dir.mkdir()
        subprocess.run(["git", "init"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Web Test"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "web@example.com"],
            cwd=str(self.repo_dir),
            check=True,
            capture_output=True,
        )
        (self.repo_dir / "README.md").write_text("# Web Repo\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(self.repo_dir), check=True, capture_output=True)

        self.db_path = self.repo_dir / ".swarm" / "swarm.db"
        self.store = SwarmStore(self.db_path)
        self.store.set_meta("workspace_root", str(self.repo_dir))
        self.store.set_title("Web Dashboard Test Swarm")
        self.store.set_plan(
            {
                "goal": {"title": "Dashboard Check", "line": "Verify HTTP & SSE"},
                "threads": [{"name": "ui", "workers": ["web"], "status": "working"}],
            }
        )
        self.store.add_member("web-worker", brief="Build frontend", driver="mock", workspace_path=str(self.repo_dir))
        self.server = SwarmWebServer(self.store, host="127.0.0.1", port=0)
        self.base_url = self.server.start_in_thread()

    def tearDown(self) -> None:
        self.server.stop()
        if hasattr(self.store, "close"):
            self.store.close()
        self.tmpdir.cleanup()

    def _open_conn(self, timeout: float = 6.0) -> http.client.HTTPConnection:
        parsed = urlparse(self.base_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
        try:
            conn.connect()
            return conn
        except PermissionError:
            # In restricted sandboxes where outbound AF_INET loopback connect is blocked,
            # wire an AF_UNIX socketpair directly into the live HTTPServer RequestHandlerClass.
            client_sock, server_sock = socket.socketpair()
            client_sock.settimeout(timeout)
            httpd = self.server._httpd

            def _serve_one() -> None:
                try:
                    httpd.RequestHandlerClass(server_sock, ("127.0.0.1", 0), httpd)
                except Exception:
                    pass
                finally:
                    try:
                        server_sock.close()
                    except Exception:
                        pass

            threading.Thread(target=_serve_one, daemon=True).start()
            conn.sock = client_sock
            return conn

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        conn = self._open_conn(timeout=5.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            raw_bytes = resp.read()
            resp.close()
            return resp.status, resp_headers, raw_bytes
        finally:
            conn.close()

    def _get(self, path: str) -> Tuple[int, Dict[str, str], bytes]:
        return self._request("GET", path)

    def _post_json(self, path: str, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        status, _, raw = self._request(
            "POST",
            path,
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
        )
        return status, json.loads(raw.decode("utf-8"))

    def test_static_assets_and_rest_api_endpoints(self) -> None:
        # Static UI assets
        status, headers, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn(b"<html", html.lower())

        status, headers, js = self._get("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("content-type", ""))
        self.assertGreater(len(js), 50)

        status, headers, css = self._get("/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("content-type", ""))
        self.assertGreater(len(css), 50)

        # GET /api/health
        status, _, raw_health = self._get("/api/health")
        self.assertEqual(status, 200)
        health = json.loads(raw_health.decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertEqual(health["title"], "Web Dashboard Test Swarm")

        # Verify SwarmWebServer bind never invokes blocking socket.getfqdn() (macOS CI regression guard)
        import socket
        from unittest.mock import patch

        with patch.object(socket, "getfqdn", side_effect=AssertionError("server_bind must not call socket.getfqdn")):
            extra_srv = SwarmWebServer(self.store, host="127.0.0.1", port=0)
            extra_srv.stop()

        # POST /api/channels
        ch_status, ch_resp = self._post_json("/api/channels", {"name": "ui-feed", "topic": "UI updates"})
        self.assertIn(ch_status, (200, 201))

        # POST /api/post (human operator interjection)
        post_status, post_resp = self._post_json(
            "/api/post",
            {"sender": "human", "channel": "ui-feed", "text": "@web-worker looks great from browser!"},
        )
        self.assertIn(post_status, (200, 201))
        self.assertTrue(post_resp.get("ok", True))

        # GET /api/state
        status, _, raw_state = self._get("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(raw_state.decode("utf-8"))
        self.assertEqual(state["title"], "Web Dashboard Test Swarm")
        self.assertIsNotNone(state["plan"])
        member_names = {m["name"] for m in state["members"]}
        channel_names = {c["name"] for c in state["channels"]}
        self.assertIn("web-worker", member_names)
        self.assertIn("ui-feed", channel_names)

        # GET /api/messages
        status, _, raw_msgs = self._get("/api/messages?since=0&channel=*&limit=300")
        self.assertEqual(status, 200)
        msgs_payload = json.loads(raw_msgs.decode("utf-8"))
        texts = [m["text"] for m in msgs_payload["messages"]]
        self.assertTrue(any("looks great from browser!" in t for t in texts))

        # POST /api/title & POST /api/members/kill
        t_status, _ = self._post_json("/api/title", {"title": "Updated Via Web UI"})
        self.assertIn(t_status, (200, 201))
        self.assertEqual(self.store.get_title(), "Updated Via Web UI")

        k_status, _ = self._post_json("/api/members/kill", {"name": "web-worker"})
        self.assertIn(k_status, (200, 201))
        self.assertEqual(self.store.get_member("web-worker").status, "killed")

    def test_v020_diff_logs_merge_and_presets_endpoints(self) -> None:
        # Prepare a worktree worker, run a mock turn to generate logs, and commit a new file in the worktree
        wm = WorkspaceManager(self.repo_dir)
        wt_path_str, branch_name = wm.prepare("wt-ui", mode="worktree")
        wt_path = Path(wt_path_str)
        self.store.add_member(
            "wt-ui",
            brief="Create ui_widget.py",
            mode="spawn",
            driver="mock",
            workspace_mode="worktree",
            workspace_path=wt_path_str,
            branch_name=branch_name,
        )
        runner = SwarmRunner(self.store, repo_root=self.repo_dir, poll_interval=0.05)
        runner.tick_once()

        (wt_path / "ui_widget.py").write_text("WIDGET = 'ready'\n", encoding="utf-8")
        subprocess.run(["git", "add", "ui_widget.py"], cwd=str(wt_path), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Add ui_widget.py"], cwd=str(wt_path), check=True, capture_output=True)

        # 1. GET /api/members/diff?name=wt-ui
        status, _, raw_diff = self._get("/api/members/diff?name=wt-ui")
        self.assertEqual(status, 200)
        diff_data = json.loads(raw_diff.decode("utf-8"))
        self.assertTrue(diff_data["ok"])
        self.assertGreaterEqual(diff_data["commits_ahead"], 1)
        self.assertIn("ui_widget.py", diff_data["patch"])

        # 2. GET /api/members/logs?name=wt-ui&lines=100
        status, _, raw_logs = self._get("/api/members/logs?name=wt-ui&lines=100")
        self.assertEqual(status, 200)
        logs_data = json.loads(raw_logs.decode("utf-8"))
        self.assertTrue(logs_data["ok"])
        self.assertTrue(logs_data["exists"])
        self.assertIn("Turn", logs_data["content"])

        # 3. POST /api/members/merge -> 1-click merge into main repo + board audit message
        self.assertFalse((self.repo_dir / "ui_widget.py").exists())
        m_status, m_resp = self._post_json("/api/members/merge", {"name": "wt-ui", "sender": "human"})
        self.assertEqual(m_status, 200, f"Web merge failed: {m_resp}")
        self.assertTrue(m_resp["ok"])
        self.assertTrue((self.repo_dir / "ui_widget.py").exists())
        board_texts = [m.text for m in self.store.read_messages(since=0, channel="main")]
        self.assertTrue(any("Merged branch" in t and "wt-ui" in t for t in board_texts))

        # 4. GET /api/presets & POST /api/presets/apply
        status, _, raw_presets = self._get("/api/presets")
        self.assertEqual(status, 200)
        presets_data = json.loads(raw_presets.decode("utf-8"))
        self.assertTrue(presets_data["ok"])
        self.assertTrue(presets_data["presets"])

        p_status, p_resp = self._post_json(
            "/api/presets/apply",
            {
                "preset": "review-council",
                "task": "Audit architecture and security",
                "author_driver": "mock",
                "verifier_driver": "mock",
                "auto_daemon": False,
            },
        )
        self.assertIn(p_status, (200, 201), f"Preset apply via Web API failed: {p_resp}")
        self.assertTrue(p_resp.get("ok", True))
        member_names = {m.name for m in self.store.list_members(include_killed=False)}
        self.assertIn("arch-reviewer", member_names)
        self.assertIn("security-reviewer", member_names)

    def test_v030_timeline_media_security_interrupt_and_model_endpoints(self) -> None:
        svg_path = self.repo_dir / "diagram.svg"
        svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>', encoding="utf-8")
        disallowed_py = self.repo_dir / "secret.py"
        disallowed_py.write_text("SECRET = 123\n", encoding="utf-8")

        m_svg = self.store.post_message("web-worker", f"Screenshot: {svg_path} | Architecture SVG")
        m_bad = self.store.post_message("web-worker", f"Artifact: {disallowed_py} | Disallowed py")

        # 1. GET /api/timeline & /api/state timeline_count
        status, _, raw_tl = self._get("/api/timeline")
        self.assertEqual(status, 200)
        tl = json.loads(raw_tl.decode("utf-8"))
        self.assertTrue(tl["ok"])
        self.assertGreaterEqual(len(tl["items"]), 2)

        status, _, raw_state = self._get("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(raw_state.decode("utf-8"))
        self.assertGreaterEqual(state.get("timeline_count", 0), 2)
        self.assertIn("quota_fallback", state)

        # 2. GET /api/media serves valid timeline SVG with nosniff + CSP, rejects unlisted seq/index & .py!
        status, headers, media_bytes = self._get(f"/api/media?seq={m_svg.seq}&index=0")
        self.assertEqual(status, 200)
        self.assertIn("svg", headers.get("content-type", ""))
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertIn("default-src 'none'", headers.get("content-security-policy", ""))
        self.assertIn(b"<svg", media_bytes)

        status_unlisted, _, _ = self._get("/api/media?seq=999999&index=0")
        self.assertEqual(status_unlisted, 404)

        status_disallowed, _, _ = self._get(f"/api/media?seq={m_bad.seq}&index=0")
        self.assertIn(status_disallowed, (403, 404))

        # 3. POST /api/members/interrupt (with steer text) & POST /api/members/model
        i_status, i_resp = self._post_json(
            "/api/members/interrupt",
            {"name": "web-worker", "steer": "Switch to mobile layout", "sender": "human", "auto_daemon": False},
        )
        # Clean up any daemon if web handler ignored auto_daemon
        self.server._spawned_runner_pids = getattr(self.server, "_spawned_runner_pids", set())
        self.assertIn(i_status, (200, 201), f"Interrupt endpoint failed: {i_resp}")
        self.assertTrue(i_resp.get("ok", True))
        msgs = [m.text for m in self.store.read_messages(since=0, channel="*")]
        self.assertTrue(any("[steer]" in t and "Switch to mobile layout" in t for t in msgs))

        mod_status, mod_resp = self._post_json(
            "/api/members/model",
            {
                "name": "web-worker",
                "driver": "claude",
                "model": "claude-sonnet-4-5",
                "quota_fallback": "claude,mock",
            },
        )
        self.assertIn(mod_status, (200, 201), f"Model switch endpoint failed: {mod_resp}")
        self.assertTrue(mod_resp.get("ok", True))
        updated_member = self.store.get_member("web-worker")
        assert updated_member is not None
        self.assertEqual(updated_member.driver, "claude")
        self.assertEqual(self.store.get_meta("quota_fallback"), "claude,mock")

    def test_v040_doctor_and_config_export_apply_endpoints(self) -> None:
        # 1. GET /api/doctor & POST /api/doctor/repair
        exited = subprocess.Popen([sys.executable, "-c", "pass"])
        exited.wait(timeout=5)
        self.store.add_member("web-wedged", brief="Stuck worker", mode="spawn", driver="mock")
        self.store.update_member("web-wedged", status="working", pid=exited.pid)

        status, _, raw_doc = self._get("/api/doctor")
        self.assertEqual(status, 200)
        doc = json.loads(raw_doc.decode("utf-8"))
        self.assertIn("checks", doc)

        r_status, r_doc = self._post_json("/api/doctor/repair", {})
        self.assertEqual(r_status, 200, f"Web doctor repair failed: {r_doc}")
        healed = self.store.get_member("web-wedged")
        assert healed is not None
        self.assertEqual(healed.status, "waiting")
        self.assertIsNone(healed.pid)

        # 2. GET /api/config/export
        status, _, raw_exp = self._get("/api/config/export")
        self.assertEqual(status, 200)
        exp = json.loads(raw_exp.decode("utf-8"))
        self.assertTrue(exp["ok"])
        self.assertIn("web-worker", exp["toml"])

        # 3. POST /api/config/apply: 400 on invalid TOML, 200 on valid TOML
        bad_status, _ = self._post_json("/api/config/apply", {"op": "validate", "toml": "invalid = [1, 2"})
        self.assertEqual(bad_status, 400)

        good_toml = (
            'title = "Web Applied Config"\n\n'
            "[[channels]]\n"
            'name = "web-cfg"\n'
            'topic = "Applied from browser"\n\n'
            "[[workers]]\n"
            'name = "web-cfg-worker"\n'
            'driver = "mock"\n'
            'channels = ["web-cfg"]\n'
            'brief = "Created from Web swarm.toml modal"\n'
        )
        ok_status, ok_resp = self._post_json(
            "/api/config/apply",
            {"op": "apply", "toml": good_toml, "auto_daemon": False},
        )
        self.assertIn(ok_status, (200, 201), f"Web config apply failed: {ok_resp}")
        self.assertTrue(ok_resp.get("ok", True))
        self.assertIsNotNone(self.store.get_member("web-cfg-worker"))

    def test_v050_tasks_dag_api_and_cycle_validation(self) -> None:
        # 1. Create upstream & dependent downstream task via POST /api/tasks
        s1, r1 = self._post_json(
            "/api/tasks",
            {"op": "create", "task_id": "web-t1", "title": "Upstream spec", "auto_dispatch": False},
        )
        self.assertIn(s1, (200, 201), f"Create web-t1 failed: {r1}")

        s2, r2 = self._post_json(
            "/api/tasks",
            {
                "op": "create",
                "task_id": "web-t2",
                "title": "Downstream UI",
                "depends_on": ["web-t1"],
                "auto_dispatch": False,
            },
        )
        self.assertIn(s2, (200, 201), f"Create web-t2 failed: {r2}")
        self.assertEqual(r2["task"]["status"], "blocked")

        # 2. Missing dependency & cycle attempts return 400
        s_missing, _ = self._post_json(
            "/api/tasks",
            {"op": "create", "task_id": "web-bad", "title": "Bad dep", "depends_on": ["no-such-task"]},
        )
        self.assertEqual(s_missing, 400)

        s_cycle, _ = self._post_json(
            "/api/tasks",
            {"op": "update", "task_id": "web-t1", "depends_on": ["web-t2"]},
        )
        self.assertEqual(s_cycle, 400)

        # 3. GET /api/tasks & GET /api/state task_counts
        g_status, _, raw_tasks = self._get("/api/tasks")
        self.assertEqual(g_status, 200)
        graph = json.loads(raw_tasks.decode("utf-8"))
        self.assertTrue(graph["ok"])
        self.assertEqual(len(graph["tasks"]), 2)
        self.assertEqual(graph["counts"].get("blocked"), 1)

        # 4. Mark web-t1 done -> confirms web-t2 unblocks in /api/tasks & /api/state
        sd, rd = self._post_json(
            "/api/tasks",
            {"op": "done", "task_id": "web-t1", "summary": "Spec approved", "auto_dispatch": False},
        )
        self.assertEqual(sd, 200, f"Mark done failed: {rd}")

        _, _, raw_after = self._get("/api/tasks")
        after_graph = json.loads(raw_after.decode("utf-8"))
        by_id = {t["id"]: t for t in after_graph["tasks"]}
        self.assertEqual(by_id["web-t1"]["status"], "done")
        self.assertEqual(by_id["web-t2"]["status"], "pending")

        _, _, raw_state = self._get("/api/state")
        state = json.loads(raw_state.decode("utf-8"))
        self.assertIn("task_counts", state)
        self.assertEqual(state["task_counts"].get("done"), 1)

    def test_v060_search_stats_compact_and_html_export_endpoints(self) -> None:
        # Run a worker turn so telemetry has >= 1 recorded turn, and post searchable + XSS test messages
        runner = SwarmRunner(self.store, repo_root=self.repo_dir, poll_interval=0.05)
        runner.tick_once()
        self.store.post_message("human", "Searchable token web_fts_needle_8899 and <script>alert(9)</script>")
        self.store.post_message("human", "Older chatter line to compact")
        self.store.post_message("human", "Newest message kept")

        # 1. GET /api/state includes total_turns & GET /api/stats returns telemetry summary
        _, _, raw_state = self._get("/api/state")
        state = json.loads(raw_state.decode("utf-8"))
        self.assertGreaterEqual(state.get("total_turns", 0), 1)

        st_code, _, raw_stats = self._get("/api/stats")
        self.assertEqual(st_code, 200)
        stats = json.loads(raw_stats.decode("utf-8"))
        self.assertTrue(stats["ok"])
        self.assertGreaterEqual(stats["total_turns"], 1)

        # 2. GET /api/search?q=... (and 400 when q is empty)
        empty_code, _, _ = self._get("/api/search?q=")
        self.assertEqual(empty_code, 400)

        s_code, _, raw_search = self._get("/api/search?q=web_fts_needle_8899")
        self.assertEqual(s_code, 200)
        s_data = json.loads(raw_search.decode("utf-8"))
        self.assertTrue(s_data["ok"])
        self.assertGreaterEqual(len(s_data["results"]), 1)

        # 3. GET /api/export?format=html&download=1 (Content-Disposition + nosniff + XSS escaping)
        e_code, e_headers, e_body = self._get("/api/export?format=html&download=1")
        self.assertEqual(e_code, 200)
        self.assertIn("text/html", e_headers.get("content-type", ""))
        self.assertEqual(e_headers.get("x-content-type-options"), "nosniff")
        self.assertIn("attachment", e_headers.get("content-disposition", ""))
        html_text = e_body.decode("utf-8")
        self.assertNotIn("<script>alert(9)</script>", html_text)
        self.assertIn("&lt;script&gt;alert(9)&lt;/script&gt;", html_text)

        # 4. POST /api/compact
        c_code, c_resp = self._post_json(
            "/api/compact",
            {"keep_recent": 1, "summary": "Compacted from Web UI", "preserve_milestones": True},
        )
        self.assertEqual(c_code, 200, f"Web compact failed: {c_resp}")
        self.assertTrue(c_resp["ok"])

    def test_v070_web_check_merge_clean_conflict_and_404(self) -> None:
        conflict_file = self.repo_dir / "web_shared.txt"
        conflict_file.write_text("row1\nbase_row2\nrow3\n", encoding="utf-8")
        subprocess.run(["git", "add", "web_shared.txt"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Add web_shared.txt"], cwd=str(self.repo_dir), check=True, capture_output=True)

        wm = WorkspaceManager(self.repo_dir)
        wt_ok_str, br_ok = wm.prepare("web-cm-ok", mode="worktree")
        wt_bad_str, br_bad = wm.prepare("web-cm-conflict", mode="worktree")
        self.store.add_member(
            "web-cm-ok",
            brief="Clean web worktree",
            driver="mock",
            workspace_mode="worktree",
            workspace_path=wt_ok_str,
            branch_name=br_ok,
        )
        self.store.add_member(
            "web-cm-conflict",
            brief="Conflicting web worktree",
            driver="mock",
            workspace_mode="worktree",
            workspace_path=wt_bad_str,
            branch_name=br_bad,
        )

        (Path(wt_ok_str) / "web_clean_add.txt").write_text("clean\n", encoding="utf-8")
        subprocess.run(["git", "add", "web_clean_add.txt"], cwd=wt_ok_str, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Clean add"], cwd=wt_ok_str, check=True, capture_output=True)

        (Path(wt_bad_str) / "web_shared.txt").write_text("row1\nWORKER_ROW2\nrow3\n", encoding="utf-8")
        subprocess.run(["git", "add", "web_shared.txt"], cwd=wt_bad_str, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Worker conflict"], cwd=wt_bad_str, check=True, capture_output=True)

        conflict_file.write_text("row1\nMAIN_ROW2\nrow3\n", encoding="utf-8")
        subprocess.run(["git", "add", "web_shared.txt"], cwd=str(self.repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Main conflict"], cwd=str(self.repo_dir), check=True, capture_output=True)

        try:
            # 404 on unknown member
            s_404, _, _ = self._get("/api/members/check-merge?name=no-such-worker")
            self.assertEqual(s_404, 404)

            # Clean branch -> can_merge=True
            s_ok, _, raw_ok = self._get("/api/members/check-merge?name=web-cm-ok")
            self.assertEqual(s_ok, 200)
            data_ok = json.loads(raw_ok.decode("utf-8"))
            self.assertTrue(data_ok["can_merge"])
            self.assertEqual(data_ok["conflicting_files"], [])

            # Conflicting branch -> can_merge=False, lists web_shared.txt
            s_bad, _, raw_bad = self._get("/api/members/check-merge?name=web-cm-conflict")
            self.assertEqual(s_bad, 200)
            data_bad = json.loads(raw_bad.decode("utf-8"))
            self.assertFalse(data_bad["can_merge"])
            self.assertIn("web_shared.txt", data_bad["conflicting_files"])
        finally:
            wm.cleanup("web-cm-ok", "worktree", wt_ok_str, br_ok)
            wm.cleanup("web-cm-conflict", "worktree", wt_bad_str, br_bad)

    def test_v080_web_policy_verify_and_gated_merge_endpoints(self) -> None:
        wm = WorkspaceManager(self.repo_dir)
        wt_str, br = wm.prepare("web-guard", mode="worktree")
        self.store.add_member(
            "web-guard",
            brief="Guarded web worktree",
            driver="mock",
            workspace_mode="worktree",
            workspace_path=wt_str,
            branch_name=br,
        )
        wt = Path(wt_str)
        (wt / "src").mkdir()
        (wt / "rogue").mkdir()
        (wt / "src" / "clean.py").write_text("CLEAN = True\n", encoding="utf-8")
        (wt / "rogue" / "oops.py").write_text("OOPS = True\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=wt_str, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Web guardrail test"], cwd=wt_str, check=True, capture_output=True)

        try:
            pass_cmd = f'"{sys.executable}" -c "print(\'web gate pass\')"'
            # 1. POST /api/members/policy & GET /api/members/policy
            p_code, p_resp = self._post_json(
                "/api/members/policy",
                {"name": "web-guard", "owned_paths": ["src/**"], "verify_cmd": pass_cmd},
            )
            self.assertEqual(p_code, 200, f"Set policy failed: {p_resp}")
            self.assertEqual(p_resp["policy"]["owned_paths"], ["src/**"])

            gp_code, _, raw_gp = self._get("/api/members/policy?name=web-guard")
            self.assertEqual(gp_code, 200)
            gp_data = json.loads(raw_gp.decode("utf-8"))
            self.assertEqual(gp_data["policy"]["owned_paths"], ["src/**"])

            # GET /api/state includes policies & scope_collisions, GET /api/members/diff includes scope_audit
            _, _, raw_state = self._get("/api/state")
            state = json.loads(raw_state.decode("utf-8"))
            self.assertIn("policies", state)
            self.assertIn("scope_collisions", state)

            _, _, raw_diff = self._get("/api/members/diff?name=web-guard")
            diff_data = json.loads(raw_diff.decode("utf-8"))
            self.assertIn("scope_audit", diff_data)
            self.assertIn("rogue/oops.py", diff_data["scope_audit"]["violations"])

            # 2. POST /api/members/verify reports scope violation while running verify_cmd
            v_code, v_resp = self._post_json("/api/members/verify", {"name": "web-guard"})
            self.assertIn(v_code, (200, 409))
            self.assertFalse(v_resp["ok"])
            self.assertIn("rogue/oops.py", v_resp["scope_audit"]["violations"])

            # 3. POST /api/members/merge returns 409 when blocked by guardrail, 200 when force=True
            m_block_code, m_block_resp = self._post_json(
                "/api/members/merge",
                {"name": "web-guard", "force": False, "sender": "human"},
            )
            self.assertEqual(m_block_code, 409, f"Expected 409 on scope guardrail block: {m_block_resp}")
            self.assertEqual(m_block_resp.get("blocked_by"), "scope_violation")
            self.assertFalse((self.repo_dir / "rogue" / "oops.py").exists())

            m_force_code, m_force_resp = self._post_json(
                "/api/members/merge",
                {"name": "web-guard", "force": True, "sender": "human"},
            )
            self.assertEqual(m_force_code, 200, f"Expected 200 on force=True merge: {m_force_resp}")
            self.assertTrue(m_force_resp["ok"])
            self.assertTrue((self.repo_dir / "src" / "clean.py").exists())
        finally:
            wm.cleanup("web-guard", "worktree", wt_str, br)

    def test_v090_streamable_http_mcp_bearer_auth_dos_guard_and_swarms_hub(self) -> None:
        # 1. GET /mcp & POST /mcp Streamable HTTP JSON-RPC (initialize, 202 notification, tools/list, X-Swarm-Agent, batch)
        g_code, _, raw_meta = self._get("/mcp")
        self.assertEqual(g_code, 200)
        self.assertEqual(json.loads(raw_meta.decode("utf-8")).get("transport"), "streamable-http")

        init_code, init_rpc = self._post_json(
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        )
        self.assertEqual(init_code, 200)
        self.assertEqual(init_rpc["result"]["serverInfo"]["name"], "agent-swarm")

        notif_body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8")
        n_code, _, _ = self._request(
            "POST",
            "/mcp",
            body=notif_body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(notif_body))},
        )
        self.assertIn(n_code, (202, 204))

        call_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "post_message",
                    "arguments": {"text": "Hello over Streamable HTTP MCP!", "channel": "main"},
                },
            }
        ).encode("utf-8")
        c_code, _, raw_call = self._request(
            "POST",
            "/mcp",
            body=call_body,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(call_body)),
                "X-Swarm-Agent": "ext-bot",
            },
        )
        self.assertEqual(c_code, 200)
        call_rpc = json.loads(raw_call.decode("utf-8"))
        self.assertFalse(call_rpc["result"].get("isError", False))
        board_msgs = self.store.read_messages(since=0, channel="main")
        self.assertTrue(any(m.sender == "ext-bot" and "Streamable HTTP MCP!" in m.text for m in board_msgs))

        batch_body = json.dumps(
            [
                {"jsonrpc": "2.0", "id": 10, "method": "ping"},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/list"},
            ]
        ).encode("utf-8")
        b_code, _, raw_batch = self._request(
            "POST",
            "/mcp",
            body=batch_body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(batch_body))},
        )
        self.assertEqual(b_code, 200)
        batch_resp = json.loads(raw_batch.decode("utf-8"))
        self.assertEqual([item["id"] for item in batch_resp], [10, 11])

        # 2. GET /api/swarms
        sw_code, _, raw_sw = self._get("/api/swarms")
        self.assertEqual(sw_code, 200)
        sw_data = json.loads(raw_sw.decode("utf-8"))
        self.assertTrue(sw_data["ok"])
        self.assertTrue(sw_data["mcp_url"].endswith("/mcp"))

        # 3. Bearer Token Auth enforcement & 413 Payload Too Large DoS guard
        token = self.store.ensure_auth_token()
        self.store.set_auth_enabled(True)
        try:
            # / and /api/health stay public, reporting auth_required=True
            h_code, _, raw_h = self._get("/api/health")
            self.assertEqual(h_code, 200)
            self.assertTrue(json.loads(raw_h.decode("utf-8")).get("auth_required"))

            # Unauthenticated /api/state and /mcp return 401
            unauth_state, _, _ = self._get("/api/state")
            self.assertEqual(unauth_state, 401)

            ping_bytes = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
            unauth_mcp, _, _ = self._request(
                "POST",
                "/mcp",
                body=ping_bytes,
                headers={"Content-Type": "application/json", "Content-Length": str(len(ping_bytes))},
            )
            self.assertEqual(unauth_mcp, 401)

            # Wrong Bearer token -> 401; valid Bearer header & ?token= query -> 200
            bad_tok_code, _, _ = self._request("GET", "/api/state", headers={"Authorization": "Bearer wrong-tok"})
            self.assertEqual(bad_tok_code, 401)

            ok_hdr_code, _, _ = self._request("GET", "/api/state", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(ok_hdr_code, 200)

            ok_qry_code, _, _ = self._get(f"/api/state?token={token}")
            self.assertEqual(ok_qry_code, 200)

            ok_mcp_code, _, _ = self._request(
                "POST",
                "/mcp",
                body=ping_bytes,
                headers={
                    "Content-Type": "application/json",
                    "Content-Length": str(len(ping_bytes)),
                    "Authorization": f"Bearer {token}",
                },
            )
            self.assertEqual(ok_mcp_code, 200)

            # Oversized Content-Length (> 4MB) rejected immediately with 413 without reading body
            conn = self._open_conn(timeout=5.0)
            try:
                conn.putrequest("POST", "/api/post")
                conn.putheader("Authorization", f"Bearer {token}")
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", "10000000")
                conn.endheaders()
                resp_413 = conn.getresponse()
                _ = resp_413.read()
                self.assertEqual(resp_413.status, 413)
                resp_413.close()
            finally:
                conn.close()
        finally:
            self.store.set_auth_enabled(False)

    def test_v120_web_checkpoints_create_list_restore_and_delete(self) -> None:
        self.store.post_message("human", "Baseline before web checkpoint")
        c_code, c_resp = self._post_json(
            "/api/checkpoints",
            {"op": "create", "checkpoint_id": "web-cp1", "label": "Web Snapshot 1"},
        )
        self.assertIn(c_code, (200, 201), f"Web create checkpoint failed: {c_resp}")
        self.assertTrue(c_resp["ok"])

        _, _, raw_state = self._get("/api/state")
        state = json.loads(raw_state.decode("utf-8"))
        self.assertGreaterEqual(state.get("checkpoint_count", 0), 1)

        l_code, _, raw_list = self._get("/api/checkpoints")
        self.assertEqual(l_code, 200)
        listed = json.loads(raw_list.decode("utf-8"))
        self.assertTrue(any(cp["id"] == "web-cp1" for cp in listed["checkpoints"]))

        # Mutate board, restore web-cp1, verify post-checkpoint message rolled back
        self.store.post_message("human", "Ephemeral post after web-cp1")
        r_code, r_resp = self._post_json(
            "/api/checkpoints",
            {"op": "restore", "checkpoint_id": "web-cp1", "safety_backup": True},
        )
        self.assertEqual(r_code, 200, f"Web restore checkpoint failed: {r_resp}")
        self.assertTrue(r_resp["ok"])
        texts = [m.text for m in self.store.read_messages(since=0, channel="*")]
        self.assertFalse(any("Ephemeral post after web-cp1" in t for t in texts))

        # Missing checkpoint restore returns 400
        bad_code, _ = self._post_json("/api/checkpoints", {"op": "restore", "checkpoint_id": "missing-cp"})
        self.assertEqual(bad_code, 400)

        # Delete web-cp1
        d_code, d_resp = self._post_json("/api/checkpoints", {"op": "delete", "checkpoint_id": "web-cp1"})
        self.assertEqual(d_code, 200, f"Web delete checkpoint failed: {d_resp}")
        self.assertTrue(d_resp.get("deleted"))

    def test_v130_web_hooks_add_test_deliveries_delete_and_validation(self) -> None:
        # 1. Invalid webhook URL returns 400
        bad_code, _ = self._post_json(
            "/api/hooks",
            {"op": "add", "kind": "http", "target": "not-an-http-url", "events": ["on_done"]},
        )
        self.assertEqual(bad_code, 400)

        # 2. Add command hook, check /api/state hook_count, trigger test ping, inspect /api/hooks deliveries, delete
        cmd_target = f'"{sys.executable}" -c "print(\'web_hook_ok\')"'
        add_code, add_resp = self._post_json(
            "/api/hooks",
            {
                "op": "add",
                "hook_id": "web-hook1",
                "kind": "command",
                "target": cmd_target,
                "events": ["on_done", "on_merge"],
            },
        )
        self.assertIn(add_code, (200, 201), f"Web add hook failed: {add_resp}")

        _, _, raw_state = self._get("/api/state")
        state = json.loads(raw_state.decode("utf-8"))
        self.assertGreaterEqual(state.get("hook_count", 0), 1)

        t_code, t_resp = self._post_json(
            "/api/hooks",
            {"op": "test", "hook_id": "web-hook1", "event": "on_done"},
        )
        self.assertEqual(t_code, 200, f"Web test hook failed: {t_resp}")

        g_code, _, raw_hooks = self._get("/api/hooks?hook_id=web-hook1")
        self.assertEqual(g_code, 200)
        h_data = json.loads(raw_hooks.decode("utf-8"))
        self.assertTrue(any(h["id"] == "web-hook1" for h in h_data["hooks"]))
        self.assertGreaterEqual(len(h_data["deliveries"]), 1)
        self.assertTrue(h_data["deliveries"][0]["ok"])

        del_code, del_resp = self._post_json("/api/hooks", {"op": "delete", "hook_id": "web-hook1"})
        self.assertEqual(del_code, 200, f"Web delete hook failed: {del_resp}")
        self.assertTrue(del_resp.get("deleted"))

    def test_v140_web_benchmark_endpoints(self) -> None:
        head_before = self.store.head_seq()
        p_code, p_resp = self._post_json(
            "/api/benchmark",
            {"message_count": 40, "reader_threads": 2},
        )
        self.assertEqual(p_code, 200, f"POST /api/benchmark failed: {p_resp}")
        bench_obj = p_resp.get("benchmark") if isinstance(p_resp.get("benchmark"), dict) else p_resp
        self.assertTrue(p_resp.get("ok", True))
        self.assertEqual(bench_obj["message_count"], 40)
        self.assertGreater(bench_obj["write_msgs_per_sec"], 0.0)
        self.assertGreater(bench_obj["point_read_ops_per_sec"], 0.0)
        self.assertGreaterEqual(bench_obj["checkpoint_ms"], 0.0)
        self.assertEqual(self.store.head_seq(), head_before)

        g_code, _, raw_get = self._get("/api/benchmark")
        self.assertEqual(g_code, 200)
        g_data = json.loads(raw_get.decode("utf-8"))
        self.assertTrue(g_data.get("ok", True))

    def test_v150_web_memory_vault_endpoints_and_validation(self) -> None:
        # 1. Invalid key '../bad' rejected with HTTP 400
        bad_code, _ = self._post_json(
            "/api/memory",
            {"op": "set", "namespace": "global", "key": "../bad", "value": "reject"},
        )
        self.assertEqual(bad_code, 400)

        # 2. Set pinned memory v1 -> update to v2 -> verify /api/state counts
        s1_code, s1_resp = self._post_json(
            "/api/memory",
            {
                "op": "set",
                "namespace": "arch",
                "key": "ui.design",
                "value": "Glassmorphic dark theme",
                "tags": ["ui", "css"],
                "pinned": True,
            },
        )
        self.assertIn(s1_code, (200, 201), f"POST /api/memory set failed: {s1_resp}")
        self.assertEqual(s1_resp["entry"]["version"], 1)
        self.assertTrue(s1_resp["entry"]["pinned"])

        s2_code, s2_resp = self._post_json(
            "/api/memory",
            {
                "op": "set",
                "namespace": "arch",
                "key": "ui.design",
                "value": "Glassmorphic dark theme + high contrast badges",
            },
        )
        self.assertIn(s2_code, (200, 201))
        self.assertEqual(s2_resp["entry"]["version"], 2)
        self.assertTrue(s2_resp["entry"]["pinned"])

        _, _, raw_state = self._get("/api/state")
        state = json.loads(raw_state.decode("utf-8"))
        self.assertGreaterEqual(state.get("memory_count", 0), 1)
        self.assertGreaterEqual(state.get("pinned_memory_count", 0), 1)

        # 3. GET /api/memory (?pinned_only=1 & ?q=contrast) + POST get & delete
        p_code, _, raw_pin = self._get("/api/memory?pinned_only=1")
        self.assertEqual(p_code, 200)
        pin_entries = json.loads(raw_pin.decode("utf-8"))["entries"]
        self.assertTrue(any(e["key"] == "ui.design" and e["version"] == 2 for e in pin_entries))

        q_code, _, raw_q = self._get("/api/memory?q=contrast")
        self.assertEqual(q_code, 200)
        q_entries = json.loads(raw_q.decode("utf-8"))["entries"]
        self.assertTrue(any(e["key"] == "ui.design" for e in q_entries))

        g_code, g_resp = self._post_json(
            "/api/memory",
            {"op": "get", "namespace": "arch", "key": "ui.design"},
        )
        self.assertEqual(g_code, 200)
        self.assertTrue(g_resp["found"])

        d_code, d_resp = self._post_json(
            "/api/memory",
            {"op": "delete", "namespace": "arch", "key": "ui.design"},
        )
        self.assertEqual(d_code, 200)
        self.assertTrue(d_resp["deleted"])

    def test_sse_events_streaming_wakeup(self) -> None:
        conn = self._open_conn(timeout=6.0)
        resp = None
        try:
            start_seq = self.store.head_seq()
            conn.request("GET", f"/api/events?since={start_seq}")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))

            def post_soon() -> None:
                time.sleep(0.25)
                bg_store = SwarmStore(self.db_path)
                try:
                    bg_store.post_message("human", "SSE live event payload 98765", channel="main")
                finally:
                    if hasattr(bg_store, "close"):
                        bg_store.close()

            poster = threading.Thread(target=post_soon, daemon=True)
            poster.start()

            deadline = time.monotonic() + 4.5
            saw_message_event = False
            saw_payload = False
            while time.monotonic() < deadline:
                raw_line = resp.fp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line.startswith("event:") and "message" in line:
                    saw_message_event = True
                if "SSE live event payload 98765" in line:
                    saw_payload = True
                    break

            poster.join(timeout=2.0)
            self.assertTrue(saw_message_event, "Did not receive 'event: message' over /api/events SSE stream")
            self.assertTrue(saw_payload, "Did not receive newly posted message payload over /api/events SSE stream")
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            conn.close()


if __name__ == "__main__":
    unittest.main()
