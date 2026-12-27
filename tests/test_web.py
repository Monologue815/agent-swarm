from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple
from urllib.parse import urlparse

from agent_swarm.store import SwarmStore
from agent_swarm.web_server import SwarmWebServer


class TestSwarmWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / ".swarm" / "swarm.db"
        self.store = SwarmStore(self.db_path)
        self.store.set_title("Web Dashboard Test Swarm")
        self.store.set_plan(
            {
                "goal": {"title": "Dashboard Check", "line": "Verify HTTP & SSE"},
                "threads": [{"name": "ui", "workers": ["web"], "status": "working"}],
            }
        )
        self.store.add_member("web-worker", brief="Build frontend", driver="mock")
        self.server = SwarmWebServer(self.store, host="127.0.0.1", port=0)
        self.base_url = self.server.start_in_thread()

    def tearDown(self) -> None:
        self.server.stop()
        self.tmpdir.cleanup()

    def _get(self, path: str) -> Tuple[int, Dict[str, str], bytes]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, headers, resp.read()

    def _post_json(self, path: str, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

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

    def test_sse_events_streaming_wakeup(self) -> None:
        parsed = urlparse(self.base_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=6)
        try:
            start_seq = self.store.head_seq()
            conn.request("GET", f"/api/events?since={start_seq}")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))

            def post_soon() -> None:
                time.sleep(0.25)
                bg_store = SwarmStore(self.db_path)
                bg_store.post_message("human", "SSE live event payload 98765", channel="main")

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
            conn.close()


if __name__ == "__main__":
    unittest.main()
