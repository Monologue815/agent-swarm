from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Type, Union

from agent_swarm.protocol import resolve_db_path
from agent_swarm.store import SwarmStore

STATIC_DIR = Path(__file__).resolve().parent / "web_static"

STATIC_ASSETS: Dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}

ALLOWED_MEDIA_MIMES: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

MAX_MEDIA_BYTES = 25 * 1024 * 1024
MAX_BODY_BYTES = 4 * 1024 * 1024

DEFAULT_SECURITY_HEADERS: Dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
}

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _to_dict(obj: Any) -> Dict[str, Any]:
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return dict(obj.to_dict())
    if isinstance(obj, dict):
        return dict(obj)
    return dict(vars(obj))


def _get_version() -> str:
    try:
        import agent_swarm

        ver = getattr(agent_swarm, "__version__", None)
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    except Exception:
        pass
    return "1.5.0"


def _close_store_quietly(store: Any) -> None:
    close_fn = getattr(store, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


def _resolve_repo_root(store: SwarmStore, member: Optional[Any] = None) -> Path:
    """Resolve git workspace root for worktree inspection, merges, and tool handlers."""
    ws_meta = store.get_meta("workspace_root") or store.get_meta("repo_root")
    if ws_meta:
        candidate = Path(ws_meta).expanduser().resolve()
        if candidate.exists():
            return candidate

    db_path = Path(store.db_path).expanduser().resolve()
    if db_path.parent.name == ".swarm":
        return db_path.parent.parent

    if member is not None:
        ws_path_raw = getattr(member, "workspace_path", None)
        if ws_path_raw:
            ws_path = Path(ws_path_raw).expanduser().resolve()
            if ws_path.parent.parent.name == ".swarm":
                return ws_path.parent.parent.parent

    if (db_path.parent / ".git").exists():
        return db_path.parent

    return Path.cwd().resolve()


def _safe_list_timeline(store: SwarmStore, channel: Optional[str] = None) -> List[Dict[str, Any]]:
    fn = getattr(store, "list_timeline_items", None)
    if callable(fn):
        return list(fn(channel))
    return []


def _safe_task_graph(store: SwarmStore) -> Dict[str, Any]:
    fn = getattr(store, "build_task_graph", None)
    if callable(fn):
        return dict(fn())
    return {"tasks": [], "edges": [], "layers": [], "counts": {}}


def _safe_member_policy(store: SwarmStore, name: str) -> Dict[str, Any]:
    fn = getattr(store, "get_member_policy", None)
    if callable(fn):
        return dict(fn(name))
    return {"worker": name, "owned_paths": [], "verify_cmd": ""}


def _safe_list_policies(store: SwarmStore) -> Dict[str, Dict[str, Any]]:
    fn = getattr(store, "list_member_policies", None)
    if callable(fn):
        return dict(fn())
    return {}


def _safe_scope_collisions(store: SwarmStore) -> List[Dict[str, Any]]:
    fn = getattr(store, "check_scope_collisions", None)
    if callable(fn):
        return list(fn())
    return []


def _safe_list_checkpoints(store: SwarmStore) -> List[Dict[str, Any]]:
    fn = getattr(store, "list_checkpoints", None)
    if callable(fn):
        return list(fn())
    return []


def _safe_list_hooks(store: SwarmStore) -> List[Dict[str, Any]]:
    fn = getattr(store, "list_hooks", None)
    if callable(fn):
        return [_to_dict(h) for h in fn()]
    return []


def _safe_list_hook_deliveries(
    store: SwarmStore,
    hook_id: Optional[str] = None,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    fn = getattr(store, "list_hook_deliveries", None)
    if callable(fn):
        return list(fn(hook_id=hook_id, limit=limit))
    return []


def _safe_list_memory(
    store: SwarmStore,
    *,
    namespace: Optional[str] = None,
    pinned_only: bool = False,
    tag: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    fn = getattr(store, "list_memory", None)
    if callable(fn):
        return [_to_dict(m) for m in fn(namespace=namespace, pinned_only=pinned_only, tag=tag, limit=limit)]
    return []


def _safe_memory_counts(store: SwarmStore) -> tuple[int, int]:
    fn = getattr(store, "list_memory", None)
    if not callable(fn):
        return (0, 0)
    try:
        total = len(fn(limit=10000))
        pinned = len(fn(pinned_only=True, limit=10000))
        return (total, pinned)
    except TypeError:
        all_items = list(fn())
        pinned_items = [m for m in all_items if getattr(m, "pinned", False)]
        return (len(all_items), len(pinned_items))


def _safe_telemetry_summary(
    store: SwarmStore,
    worker: Optional[str] = None,
    recent_limit: int = 30,
) -> Dict[str, Any]:
    fn = getattr(store, "get_telemetry_summary", None)
    if callable(fn):
        return dict(fn(worker=worker, recent_limit=recent_limit))
    return {
        "total_turns": 0,
        "ok_turns": 0,
        "failed_turns": 0,
        "interrupted_turns": 0,
        "quota_events": 0,
        "total_duration_ms": 0,
        "avg_duration_ms": 0.0,
        "total_output_chars": 0,
        "by_worker": {},
        "by_driver": {},
        "recent_turns": [],
    }


def _build_state_snapshot(store: SwarmStore) -> Dict[str, Any]:
    members = [_to_dict(m) for m in store.list_members(include_killed=True)]
    channels = [_to_dict(c) for c in store.list_channels(include_archived=True)]
    stall = store.detect_stall()
    timeline_items = _safe_list_timeline(store, None)
    task_graph = _safe_task_graph(store)
    telemetry = _safe_telemetry_summary(store, worker=None, recent_limit=0)
    policies = _safe_list_policies(store)
    scope_collisions = _safe_scope_collisions(store)
    checkpoints = _safe_list_checkpoints(store)
    hooks = _safe_list_hooks(store)
    memory_count, pinned_memory_count = _safe_memory_counts(store)
    return {
        "version": _get_version(),
        "title": store.get_title(),
        "db_path": str(store.db_path),
        "head_seq": store.head_seq(),
        "plan": store.get_plan(),
        "members": members,
        "channels": channels,
        "stall": stall,
        "timeline_count": len(timeline_items),
        "task_counts": task_graph.get("counts", {}),
        "total_turns": int(telemetry.get("total_turns", 0)),
        "checkpoint_count": len(checkpoints),
        "hook_count": len(hooks),
        "memory_count": memory_count,
        "pinned_memory_count": pinned_memory_count,
        "policies": policies,
        "scope_collisions": scope_collisions,
        "auth_enabled": bool(getattr(store, "is_auth_enabled", lambda: store.get_meta("auth_enabled") == "1")()),
        "quota_fallback": store.get_meta("quota_fallback") or "",
        "web_url": store.get_meta("web_url"),
        "runner_pid": store.get_meta("runner_pid"),
    }


def _compute_state_digest(snapshot: Dict[str, Any]) -> str:
    stall = snapshot.get("stall") or {}
    comparable = {
        "title": snapshot.get("title"),
        "head_seq": snapshot.get("head_seq"),
        "plan": snapshot.get("plan"),
        "members": snapshot.get("members"),
        "channels": snapshot.get("channels"),
        "timeline_count": snapshot.get("timeline_count"),
        "task_counts": snapshot.get("task_counts"),
        "total_turns": snapshot.get("total_turns"),
        "checkpoint_count": snapshot.get("checkpoint_count"),
        "hook_count": snapshot.get("hook_count"),
        "memory_count": snapshot.get("memory_count"),
        "pinned_memory_count": snapshot.get("pinned_memory_count"),
        "policies": snapshot.get("policies"),
        "scope_collisions": snapshot.get("scope_collisions"),
        "quota_fallback": snapshot.get("quota_fallback"),
        "stalled": bool(stall.get("stalled")),
        "unfinished_work": bool(stall.get("unfinished_work")),
        "working_members": stall.get("working_members"),
        "waiting_members": stall.get("waiting_members"),
    }
    encoded = json.dumps(comparable, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(encoded).hexdigest()


class _SwarmThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Any, RequestHandlerClass: Any) -> None:
        self._active_handler_threads: Set[threading.Thread] = set()
        self._threads_lock = threading.Lock()
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self) -> None:
        # Bypass HTTPServer.server_bind()'s socket.getfqdn() reverse-DNS lookup,
        # which can stall 30s on macOS mDNS / CI runners when binding 127.0.0.1.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        current = threading.current_thread()
        with self._threads_lock:
            self._active_handler_threads.add(current)
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._threads_lock:
                self._active_handler_threads.discard(current)

    def join_handler_threads(self, timeout: float = 0.6) -> None:
        deadline = time.monotonic() + timeout
        with self._threads_lock:
            active = list(self._active_handler_threads)
        for t in active:
            if t is not threading.current_thread() and t.is_alive():
                remaining = max(0.01, deadline - time.monotonic())
                t.join(timeout=remaining)


class SwarmWebServer:
    """Zero-dependency HTTP + Server-Sent Events dashboard server for Agent Swarm."""

    def __init__(
        self,
        store: SwarmStore,
        host: str = "127.0.0.1",
        port: int = 0,
        *,
        require_auth: Optional[bool] = None,
    ) -> None:
        self.store = store
        self.host = host
        self.requested_port = int(port)
        self.require_auth = bool(require_auth)
        self._stop_event = threading.Event()
        self._started_event = threading.Event()
        self._lock = threading.Lock()
        self._serving = False
        self._closed = False
        self._in_thread_mode = False
        self._spawned_runner_pids: Set[int] = set()
        self._thread: Optional[threading.Thread] = None

        is_loopback = str(self.host).strip().lower() in LOOPBACK_HOSTS
        if require_auth is True or not is_loopback:
            set_auth_fn = getattr(self.store, "set_auth_enabled", None)
            if callable(set_auth_fn):
                set_auth_fn(True)
            else:
                self.store.set_meta("auth_enabled", "1")
            ensure_tok_fn = getattr(self.store, "ensure_auth_token", None)
            if callable(ensure_tok_fn):
                ensure_tok_fn()

        self._httpd = _SwarmThreadingHTTPServer(
            (self.host, self.requested_port),
            self._build_handler_class(),
        )
        bound_host, bound_port = self._httpd.server_address[:2]
        display_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else str(bound_host)
        self._port = int(bound_port)
        self._url = f"http://{display_host}:{self._port}"
        self._persist_meta()

    def _is_auth_required(self) -> bool:
        if self.require_auth:
            return True
        fn = getattr(self.store, "is_auth_enabled", None)
        if callable(fn):
            return bool(fn())
        return self.store.get_meta("auth_enabled") == "1"

    def _verify_auth_token(self, candidate: Optional[str]) -> bool:
        if not candidate:
            return False
        fn = getattr(self.store, "verify_auth_token", None)
        if callable(fn):
            return bool(fn(candidate))
        expected = self.store.get_meta("auth_token") or ""
        if not expected:
            return False
        return hmac.compare_digest(
            expected.encode("utf-8"),
            str(candidate).strip().encode("utf-8"),
        )

    @property
    def url(self) -> str:
        return self._url

    @property
    def port(self) -> int:
        return self._port

    def _persist_meta(self) -> None:
        try:
            self.store.set_meta("web_url", self._url)
            self.store.set_meta("web_pid", str(os.getpid()))
        except Exception:
            pass

    def _track_spawned_runner(self, before_pid: Optional[str]) -> None:
        after_pid = self.store.get_meta("runner_pid")
        if (
            self._in_thread_mode
            and after_pid
            and after_pid != before_pid
            and after_pid.isdigit()
        ):
            with self._lock:
                self._spawned_runner_pids.add(int(after_pid))

    def _run_loop(self) -> None:
        with self._lock:
            self._serving = True
            self._started_event.set()
        try:
            self._httpd.serve_forever(poll_interval=0.12)
        finally:
            with self._lock:
                self._serving = False

    def start_in_thread(self) -> str:
        self._persist_meta()
        with self._lock:
            self._in_thread_mode = True
            if self._thread is not None and self._thread.is_alive():
                return self._url
            self._stop_event.clear()
            self._started_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"swarm-web-{self._port}",
                daemon=True,
            )
            self._thread.start()
        self._started_event.wait(timeout=1.0)
        return self._url

    def serve_forever(self) -> None:
        self._persist_meta()
        self._stop_event.clear()
        self._started_event.clear()
        try:
            self._run_loop()
        finally:
            self.stop()

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            self._started_event.wait(timeout=0.5)

        with self._lock:
            was_serving = self._serving
            already_closed = self._closed
            in_thread_mode = self._in_thread_mode
            runner_pids = list(self._spawned_runner_pids)
            self._spawned_runner_pids.clear()
            self._closed = True

        if was_serving:
            try:
                self._httpd.shutdown()
            except Exception:
                pass

        if not already_closed:
            try:
                self._httpd.server_close()
            except Exception:
                pass

        try:
            self._httpd.join_handler_threads(timeout=0.6)
        except Exception:
            pass

        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

        if in_thread_mode and runner_pids:
            for rpid in runner_pids:
                if rpid and rpid != os.getpid():
                    try:
                        os.kill(rpid, signal.SIGTERM)
                    except OSError:
                        pass

    def _build_handler_class(self) -> Type[BaseHTTPRequestHandler]:
        server_owner = self

        class SwarmRequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:
                if os.environ.get("SWARM_WEB_DEBUG"):
                    sys.stderr.write("[swarm-web] " + (fmt % args) + "\n")

            def _send_bytes(
                self,
                status: int,
                body: bytes,
                content_type: str,
                extra_headers: Optional[Dict[str, str]] = None,
            ) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                    self.send_header("Connection", "close")
                    merged_headers = dict(DEFAULT_SECURITY_HEADERS)
                    if extra_headers:
                        merged_headers.update(extra_headers)
                    for key, val in merged_headers.items():
                        self.send_header(key, val)
                    self.end_headers()
                    if body:
                        self.wfile.write(body)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    self.close_connection = True

            def _send_json(
                self,
                status: int,
                payload: Dict[str, Any],
                extra_headers: Optional[Dict[str, str]] = None,
            ) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers=extra_headers)

            def _check_content_length(self) -> Optional[int]:
                length_str = self.headers.get("Content-Length", "0")
                try:
                    length = int(length_str)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length header"})
                    return None
                if length < 0:
                    self._send_json(400, {"ok": False, "error": "Negative Content-Length header"})
                    return None
                if length > MAX_BODY_BYTES:
                    self._send_json(
                        413,
                        {"ok": False, "error": f"Request payload exceeds {MAX_BODY_BYTES} byte limit"},
                    )
                    return None
                return length

            def _read_json_body(self) -> Optional[Dict[str, Any]]:
                length = self._check_content_length()
                if length is None:
                    return None
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    decoded = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"Malformed JSON body: {exc}"})
                    return None
                if not isinstance(decoded, dict):
                    self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
                    return None
                return decoded

            def _check_auth(
                self,
                query: Optional[Dict[str, List[str]]] = None,
                *,
                allow_query_token: bool = False,
            ) -> bool:
                if not server_owner._is_auth_required():
                    return True

                candidate = ""
                auth_header = (self.headers.get("Authorization") or "").strip()
                if auth_header.lower().startswith("bearer "):
                    candidate = auth_header[7:].strip()
                elif allow_query_token and query is not None:
                    candidate = ((query.get("token") or [""])[0] or "").strip()

                if candidate and server_owner._verify_auth_token(candidate):
                    return True

                self._send_json(
                    401,
                    {
                        "ok": False,
                        "error": "Unauthorized: valid Bearer token required",
                        "auth_required": True,
                    },
                    extra_headers={"WWW-Authenticate": 'Bearer realm="agent-swarm"'},
                )
                return False

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                route = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                if route in STATIC_ASSETS:
                    filename, mime_type = STATIC_ASSETS[route]
                    asset_path = STATIC_DIR / filename
                    if not asset_path.is_file():
                        self._send_json(404, {"ok": False, "error": f"Static asset missing: {filename}"})
                        return
                    self._send_bytes(200, asset_path.read_bytes(), mime_type)
                    return

                if route == "/favicon.ico":
                    self._send_bytes(204, b"", "image/x-icon")
                    return

                if route == "/api/health":
                    self._handle_health()
                    return

                if not self._check_auth(query, allow_query_token=True):
                    return

                if route == "/mcp":
                    self._handle_mcp_info()
                    return

                if route == "/api/swarms":
                    self._handle_list_swarms()
                    return

                if route == "/api/state":
                    self._handle_state()
                    return

                if route == "/api/messages":
                    self._handle_messages(query)
                    return

                if route == "/api/timeline":
                    self._handle_timeline(query)
                    return

                if route == "/api/media":
                    self._handle_media(query)
                    return

                if route == "/api/members/diff":
                    self._handle_member_diff(query)
                    return

                if route == "/api/members/check-merge":
                    self._handle_member_check_merge(query)
                    return

                if route == "/api/members/policy":
                    self._handle_get_member_policy(query)
                    return

                if route == "/api/members/logs":
                    self._handle_member_logs(query)
                    return

                if route == "/api/presets":
                    self._handle_get_presets()
                    return

                if route == "/api/doctor":
                    self._handle_doctor(query)
                    return

                if route == "/api/config/export":
                    self._handle_config_export()
                    return

                if route == "/api/tasks":
                    self._handle_get_tasks()
                    return

                if route == "/api/search":
                    self._handle_search(query)
                    return

                if route == "/api/stats":
                    self._handle_stats(query)
                    return

                if route == "/api/export":
                    self._handle_export_report(query)
                    return

                if route == "/api/checkpoints":
                    self._handle_get_checkpoints()
                    return

                if route == "/api/hooks":
                    self._handle_get_hooks(query)
                    return

                if route == "/api/benchmark":
                    self._handle_get_benchmark(query)
                    return

                if route == "/api/memory":
                    self._handle_get_memory(query)
                    return

                if route == "/api/events":
                    self._handle_events(query)
                    return

                self._send_json(404, {"ok": False, "error": f"Not found: {route}"})

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                route = parsed.path

                if self._check_content_length() is None:
                    return

                if not self._check_auth(None, allow_query_token=False):
                    return

                if route == "/mcp":
                    self._handle_mcp_post()
                    return

                if route == "/api/post":
                    self._handle_post_message()
                    return

                if route == "/api/channels":
                    self._handle_create_channel()
                    return

                if route == "/api/channels/archive":
                    self._handle_archive_channel()
                    return

                if route == "/api/members/kill":
                    self._handle_kill_member()
                    return

                if route == "/api/members/merge":
                    self._handle_merge_member()
                    return

                if route == "/api/members/policy":
                    self._handle_set_member_policy()
                    return

                if route == "/api/members/verify":
                    self._handle_verify_member()
                    return

                if route == "/api/members/interrupt":
                    self._handle_interrupt_member()
                    return

                if route == "/api/members/model":
                    self._handle_switch_member_model()
                    return

                if route == "/api/presets/apply":
                    self._handle_apply_preset()
                    return

                if route == "/api/doctor/repair":
                    self._handle_doctor_repair()
                    return

                if route == "/api/config/apply":
                    self._handle_config_apply()
                    return

                if route == "/api/tasks":
                    self._handle_post_tasks()
                    return

                if route == "/api/compact":
                    self._handle_compact_board()
                    return

                if route == "/api/checkpoints":
                    self._handle_post_checkpoints()
                    return

                if route == "/api/hooks":
                    self._handle_post_hooks()
                    return

                if route == "/api/benchmark":
                    self._handle_post_benchmark()
                    return

                if route == "/api/memory":
                    self._handle_post_memory()
                    return

                if route == "/api/title":
                    self._handle_set_title()
                    return

                self._send_json(404, {"ok": False, "error": f"Not found: {route}"})

            def _handle_health(self) -> None:
                store = server_owner.store
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": _get_version(),
                        "pid": os.getpid(),
                        "title": store.get_title(),
                        "head_seq": store.head_seq(),
                        "auth_required": server_owner._is_auth_required(),
                        "mcp_url": f"{server_owner.url}/mcp",
                    },
                )

            def _handle_mcp_info(self) -> None:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": _get_version(),
                        "transport": "streamable-http",
                        "protocol": "mcp",
                        "server": "agent-swarm",
                        "post_endpoint": "/mcp",
                        "mcp_url": f"{server_owner.url}/mcp",
                    },
                )

            def _handle_mcp_post(self) -> None:
                length = self._check_content_length()
                if length is None:
                    return
                raw = self.rfile.read(length) if length > 0 else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json(
                        400,
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": f"Parse error: {exc}"},
                        },
                    )
                    return

                raw_caller = (self.headers.get("X-Swarm-Agent") or "").strip().lstrip("@")
                if raw_caller and re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$", raw_caller):
                    caller = raw_caller.lower()
                else:
                    caller = "coordinator"

                store = server_owner.store
                before_runner_pid = store.get_meta("runner_pid")
                try:
                    from agent_swarm.mcp_server import MCPServer
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=_resolve_repo_root(store),
                        caller=caller,
                        auto_daemon=(not server_owner._in_thread_mode),
                        auto_web=False,
                    )
                    mcp_srv = MCPServer(handler)
                    dispatch_fn = getattr(mcp_srv, "dispatch_jsonrpc_payload", None)
                    if callable(dispatch_fn):
                        rpc_result = dispatch_fn(payload)
                    elif isinstance(payload, list):
                        if not payload:
                            rpc_result = {
                                "jsonrpc": "2.0",
                                "id": None,
                                "error": {"code": -32600, "message": "Invalid Request: empty batch"},
                            }
                        else:
                            items = [mcp_srv._handle_message(item) for item in payload]
                            non_null = [r for r in items if r is not None]
                            rpc_result = non_null if non_null else None
                    elif isinstance(payload, dict):
                        rpc_result = mcp_srv._handle_message(payload)
                    else:
                        rpc_result = {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32600, "message": "Invalid Request"},
                        }

                    server_owner._track_spawned_runner(before_runner_pid)
                except Exception as exc:
                    self._send_json(
                        500,
                        {
                            "jsonrpc": "2.0",
                            "id": payload.get("id") if isinstance(payload, dict) else None,
                            "error": {"code": -32603, "message": f"Internal error: {exc}"},
                        },
                    )
                    return

                if rpc_result is None:
                    self._send_bytes(202, b"", "application/json; charset=utf-8")
                    return

                encoded = json.dumps(rpc_result, ensure_ascii=False).encode("utf-8")
                self._send_bytes(200, encoded, "application/json; charset=utf-8")

            def _handle_list_swarms(self) -> None:
                store = server_owner.store
                try:
                    try:
                        from agent_swarm.runner import discover_swarms

                        swarms = list(discover_swarms())
                    except ImportError:
                        from agent_swarm.protocol import list_registered_swarms

                        swarms = list(list_registered_swarms())
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "current_db": str(store.db_path),
                            "mcp_url": f"{server_owner.url}/mcp",
                            "swarms": swarms,
                        },
                    )
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_state(self) -> None:
                try:
                    snapshot = _build_state_snapshot(server_owner.store)
                    snapshot["auth_required"] = server_owner._is_auth_required()
                    snapshot["mcp_url"] = f"{server_owner.url}/mcp"
                    self._send_json(200, snapshot)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_messages(self, query: Dict[str, List[str]]) -> None:
                try:
                    since = max(0, int((query.get("since") or ["0"])[0] or "0"))
                    limit = int((query.get("limit") or ["300"])[0] or "300")
                    limit = max(1, min(2000, limit))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "since and limit must be integers"})
                    return

                raw_seqs = query.get("seqs") or query.get("seq") or []
                seqs_list: Optional[List[int]] = None
                if raw_seqs:
                    parsed_seqs: List[int] = []
                    try:
                        for token in raw_seqs:
                            for part in token.split(","):
                                part = part.strip()
                                if part:
                                    parsed_seqs.append(int(part))
                    except ValueError:
                        self._send_json(400, {"ok": False, "error": "seqs must be integers"})
                        return
                    seqs_list = parsed_seqs

                channel = (query.get("channel") or ["*"])[0] or "*"
                store = server_owner.store
                try:
                    if seqs_list is not None:
                        records = store.read_messages(since=since, seqs=seqs_list, channel=channel, limit=limit)
                    else:
                        records = store.read_messages(since=since, channel=channel, limit=limit)
                    self._send_json(
                        200,
                        {
                            "messages": [_to_dict(m) for m in records],
                            "head_seq": store.head_seq(),
                        },
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_timeline(self, query: Dict[str, List[str]]) -> None:
                raw_ch = ((query.get("channel") or [""])[0] or "").strip().lstrip("#")
                channel_arg = None if raw_ch in ("", "*") else raw_ch
                try:
                    items = _safe_list_timeline(server_owner.store, channel_arg)
                    self._send_json(200, {"ok": True, "items": items})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_media(self, query: Dict[str, List[str]]) -> None:
                # SECURITY: Never accept arbitrary file paths from query parameters.
                # Only serve allowlisted extensions indexed by exact (seq, index) on the board timeline.
                if "path" in query or "file" in query:
                    self._send_json(403, {"ok": False, "error": "Direct path access is forbidden; use seq and index"})
                    return

                seq_raw = ((query.get("seq") or [""])[0] or "").strip()
                idx_raw = ((query.get("index") or [""])[0] or "").strip()
                if not seq_raw or not idx_raw:
                    self._send_json(400, {"ok": False, "error": "Query parameters 'seq' and 'index' are required"})
                    return
                try:
                    seq_num = int(seq_raw)
                    idx_num = int(idx_raw)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "'seq' and 'index' must be integers"})
                    return
                if seq_num < 1 or idx_num < 0:
                    self._send_json(404, {"ok": False, "error": "Timeline item out of bounds"})
                    return

                items = _safe_list_timeline(server_owner.store, None)
                matched: Optional[Dict[str, Any]] = None
                for item in items:
                    if int(item.get("seq", -1)) == seq_num and int(item.get("index", -1)) == idx_num:
                        matched = item
                        break

                if matched is None:
                    self._send_json(
                        404,
                        {"ok": False, "error": f"Timeline media item not found for seq={seq_num}, index={idx_num}"},
                    )
                    return

                raw_item_path = str(matched.get("path") or "").strip()
                if not raw_item_path:
                    self._send_json(404, {"ok": False, "error": "Empty timeline item path"})
                    return

                resolved_path = Path(raw_item_path).expanduser().resolve(strict=False)
                ext = resolved_path.suffix.lower()
                mime_type = ALLOWED_MEDIA_MIMES.get(ext)
                if mime_type is None:
                    self._send_json(
                        403,
                        {"ok": False, "error": f"Disallowed media file extension: {ext or '<none>'}"},
                    )
                    return

                if not resolved_path.is_file():
                    self._send_json(404, {"ok": False, "error": "Referenced timeline file not found on disk"})
                    return

                try:
                    size = resolved_path.stat().st_size
                    if size > MAX_MEDIA_BYTES:
                        self._send_json(413, {"ok": False, "error": "Media file exceeds 25MB preview limit"})
                        return
                    data = resolved_path.read_bytes()
                except OSError as exc:
                    self._send_json(404, {"ok": False, "error": f"Unable to read media file: {exc}"})
                    return

                extra_headers: Dict[str, str] = {
                    "X-Content-Type-Options": "nosniff",
                }
                if ext == ".svg":
                    extra_headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"

                self._send_bytes(200, data, mime_type, extra_headers=extra_headers)

            def _handle_member_diff(self, query: Dict[str, List[str]]) -> None:
                name = ((query.get("name") or [""])[0] or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Query parameter 'name' is required"})
                    return

                try:
                    max_patch_chars = int((query.get("max_patch_chars") or ["40000"])[0] or "40000")
                    max_patch_chars = max(1000, min(500000, max_patch_chars))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "max_patch_chars must be an integer"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                try:
                    from agent_swarm.workspaces import WorkspaceManager

                    repo_root = _resolve_repo_root(store, member)
                    wm = WorkspaceManager(repo_root)
                    ws_mode = member.workspace_mode or "inherit"
                    ws_path = member.workspace_path or str(repo_root)
                    policy = _safe_member_policy(store, member.name)
                    owned_paths = policy.get("owned_paths") or []
                    inspect_fn = getattr(wm, "inspect_workspace", None)
                    if not callable(inspect_fn):
                        self._send_json(
                            501,
                            {"ok": False, "error": "WorkspaceManager.inspect_workspace is unavailable"},
                        )
                        return
                    try:
                        res = dict(
                            inspect_fn(
                                member.name,
                                ws_mode,
                                ws_path,
                                member.branch_name,
                                max_patch_chars=max_patch_chars,
                                owned_paths=owned_paths,
                            )
                        )
                    except TypeError:
                        res = dict(
                            inspect_fn(
                                member.name,
                                ws_mode,
                                ws_path,
                                member.branch_name,
                                max_patch_chars=max_patch_chars,
                            )
                        )
                    res.setdefault("workspace_mode", ws_mode)
                    res.setdefault("member_status", member.status)
                    res.setdefault("policy", policy)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_member_check_merge(self, query: Dict[str, List[str]]) -> None:
                name = ((query.get("name") or [""])[0] or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Query parameter 'name' is required"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                repo_root = _resolve_repo_root(store, member)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", {"action": "check_merge", "name": name}))
                    except ValueError as tool_exc:
                        if "check_merge" not in str(tool_exc):
                            raise
                        from agent_swarm.workspaces import WorkspaceManager

                        wm = WorkspaceManager(repo_root)
                        res = dict(
                            wm.check_merge(
                                member.name,
                                member.branch_name,
                                member.workspace_path,
                                mode=member.workspace_mode or "inherit",
                            )
                        )
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_member_logs(self, query: Dict[str, List[str]]) -> None:
                name = ((query.get("name") or [""])[0] or "").strip().lstrip("@")
                if not name or "/" in name or "\\" in name or ".." in name:
                    self._send_json(400, {"ok": False, "error": "Valid query parameter 'name' is required"})
                    return

                try:
                    lines = int((query.get("lines") or ["200"])[0] or "200")
                    lines = max(1, min(5000, lines))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "lines must be an integer"})
                    return

                store = server_owner.store
                try:
                    from agent_swarm.runner import read_worker_log

                    res = dict(read_worker_log(store.db_path, name, tail_lines=lines))
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_merge_member(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                name = str(body.get("name") or "").strip().lstrip("@")
                sender = str(body.get("sender") or "human").strip() or "human"
                force = bool(body.get("force", False))
                if not name:
                    self._send_json(400, {"ok": False, "error": "Member name is required"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                policy = _safe_member_policy(store, member.name)
                owned_paths = policy.get("owned_paths") or []
                if "verify_cmd" in body and body.get("verify_cmd") is not None:
                    verify_cmd = str(body.get("verify_cmd")).strip()
                else:
                    verify_cmd = str(policy.get("verify_cmd") or "").strip()

                try:
                    verify_timeout = float(body.get("verify_timeout", 180.0))
                except (TypeError, ValueError):
                    verify_timeout = 180.0

                try:
                    from agent_swarm.workspaces import WorkspaceManager

                    repo_root = _resolve_repo_root(store, member)
                    wm = WorkspaceManager(repo_root)
                    try:
                        res = dict(
                            wm.merge_workspace(
                                member.name,
                                member.branch_name,
                                member.workspace_path,
                                owned_paths=owned_paths,
                                verify_cmd=verify_cmd or None,
                                force=force,
                                verify_timeout=verify_timeout,
                            )
                        )
                    except TypeError:
                        res = dict(
                            wm.merge_workspace(
                                member.name,
                                member.branch_name,
                                member.workspace_path,
                            )
                        )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if res.get("ok"):
                    audit_text = (
                        f"Merged branch {member.branch_name or member.name} "
                        f"from {member.name}: {res.get('summary', '')}"
                    ).strip()
                    try:
                        audit_msg = store.post_message(sender, audit_text, "main")
                        res["audit_message"] = _to_dict(audit_msg)
                    except Exception:
                        pass
                    try:
                        from agent_swarm.runner import fire_lifecycle_hooks

                        fire_lifecycle_hooks(
                            store,
                            "on_merge",
                            {"worker": member.name, **res},
                            repo_root=_resolve_repo_root(store, member),
                        )
                    except Exception:
                        pass
                    self._send_json(200, res)
                else:
                    res.setdefault("error", str(res.get("summary") or "Workspace merge failed"))
                    self._send_json(409, res)

            def _handle_get_member_policy(self, query: Dict[str, List[str]]) -> None:
                name = ((query.get("name") or [""])[0] or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Query parameter 'name' is required"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=_resolve_repo_root(store, member),
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", {"action": "policy", "name": name}))
                    except ValueError as tool_exc:
                        if "policy" not in str(tool_exc):
                            raise
                        res = {
                            "ok": True,
                            "policy": _safe_member_policy(store, name),
                            "scope_collisions": _safe_scope_collisions(store),
                        }
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_set_member_policy(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                name = str(body.get("name") or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Member name is required"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                tool_args: Dict[str, Any] = {"action": "policy", "name": name}
                if "owned_paths" in body and body.get("owned_paths") is not None:
                    raw_own = body["owned_paths"]
                    if isinstance(raw_own, str):
                        tool_args["owned_paths"] = [
                            p.strip() for p in re.split(r"[,\n]", raw_own) if p.strip()
                        ]
                    elif isinstance(raw_own, list):
                        tool_args["owned_paths"] = [
                            str(p).strip() for p in raw_own if str(p).strip()
                        ]
                    else:
                        self._send_json(400, {"ok": False, "error": "owned_paths must be a list or string"})
                        return

                if "verify_cmd" in body and body.get("verify_cmd") is not None:
                    tool_args["verify_cmd"] = str(body["verify_cmd"]).strip()

                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=_resolve_repo_root(store, member),
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", tool_args))
                    except ValueError as tool_exc:
                        if "policy" not in str(tool_exc):
                            raise
                        updated = store.set_member_policy(
                            name,
                            owned_paths=tool_args.get("owned_paths"),
                            verify_cmd=tool_args.get("verify_cmd"),
                        )
                        res = {
                            "ok": True,
                            "policy": updated,
                            "scope_collisions": _safe_scope_collisions(store),
                        }
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_verify_member(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                name = str(body.get("name") or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Member name is required"})
                    return

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                tool_args: Dict[str, Any] = {"action": "verify", "name": name}
                if "verify_cmd" in body and body.get("verify_cmd") is not None:
                    tool_args["verify_cmd"] = str(body["verify_cmd"]).strip()
                if "timeout" in body and body.get("timeout") is not None:
                    try:
                        tool_args["timeout"] = float(body["timeout"])
                    except (TypeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "timeout must be a number"})
                        return

                repo_root = _resolve_repo_root(store, member)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", tool_args))
                    except ValueError as tool_exc:
                        if "verify" not in str(tool_exc):
                            raise
                        from agent_swarm.workspaces import WorkspaceManager

                        wm = WorkspaceManager(repo_root)
                        pol = _safe_member_policy(store, name)
                        ws_path = member.workspace_path or str(repo_root)
                        insp = wm.inspect_workspace(
                            member.name,
                            member.workspace_mode or "inherit",
                            ws_path,
                            member.branch_name,
                            owned_paths=pol.get("owned_paths") or [],
                        )
                        scope_audit = insp.get("scope_audit") or {"enforced": False, "ok": True}
                        cmd = str(tool_args.get("verify_cmd") or pol.get("verify_cmd") or "").strip()
                        gate = (
                            wm.run_verification_gate(
                                ws_path,
                                cmd,
                                timeout=float(tool_args.get("timeout", 180.0)),
                            )
                            if cmd
                            else None
                        )
                        res = {
                            "ok": bool(scope_audit.get("ok", True)) and (gate is None or bool(gate.get("ok"))),
                            "member": name,
                            "scope_audit": scope_audit,
                            "verification": gate,
                        }
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_interrupt_member(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                name = str(body.get("name") or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Member name is required"})
                    return

                steer_val = body.get("steer") if body.get("steer") is not None else body.get("brief")
                steer = str(steer_val).strip() if isinstance(steer_val, str) else ""
                sender = str(body.get("sender") or "human").strip() or "human"
                auto_daemon = bool(body.get("auto_daemon", True))

                store = server_owner.store
                member = store.get_member(name)
                if member is None:
                    self._send_json(404, {"ok": False, "error": f"Member not found: {name}"})
                    return

                before_runner_pid = store.get_meta("runner_pid")
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store, member)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller=sender,
                        auto_daemon=auto_daemon,
                        auto_web=False,
                    )
                    tool_args: Dict[str, Any] = {
                        "action": "interrupt",
                        "name": name,
                        "brief": steer,
                    }
                    if steer:
                        tool_args["steer"] = steer
                    res = dict(handler.handle_tool("swarm", tool_args))
                    res.setdefault("ok", True)
                    server_owner._track_spawned_runner(before_runner_pid)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_switch_member_model(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                tool_args: Dict[str, Any] = {"action": "model"}
                raw_name = body.get("name")
                if isinstance(raw_name, str) and raw_name.strip():
                    tool_args["name"] = raw_name.strip().lstrip("@")

                raw_model = body.get("model")
                if isinstance(raw_model, str) and raw_model.strip():
                    tool_args["model"] = raw_model.strip()

                raw_driver = body.get("driver")
                if isinstance(raw_driver, str) and raw_driver.strip():
                    tool_args["driver"] = raw_driver.strip()

                if "quota_fallback" in body and body.get("quota_fallback") is not None:
                    tool_args["quota_fallback"] = str(body.get("quota_fallback")).strip()

                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", tool_args))
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_get_presets(self) -> None:
                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", {"action": "preset"}))
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_apply_preset(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                preset_name = str(body.get("preset") or "").strip()
                task_text = str(body.get("task") or "").strip()
                if not preset_name or preset_name == "list":
                    self._send_json(400, {"ok": False, "error": "Field 'preset' is required"})
                    return
                if not task_text:
                    self._send_json(400, {"ok": False, "error": "Field 'task' is required"})
                    return

                tool_args: Dict[str, Any] = {
                    "action": "preset",
                    "preset": preset_name,
                    "task": task_text,
                }
                author_driver = body.get("author_driver")
                if isinstance(author_driver, str) and author_driver.strip():
                    tool_args["author_driver"] = author_driver.strip()
                verifier_driver = body.get("verifier_driver")
                if isinstance(verifier_driver, str) and verifier_driver.strip():
                    tool_args["verifier_driver"] = verifier_driver.strip()

                auto_daemon = bool(body.get("auto_daemon", True))
                store = server_owner.store
                before_runner_pid = store.get_meta("runner_pid")

                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=auto_daemon,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", tool_args))
                    res.setdefault("ok", True)
                    server_owner._track_spawned_runner(before_runner_pid)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_doctor(self, query: Dict[str, List[str]]) -> None:
                raw_repair = ((query.get("repair") or ["0"])[0] or "0").strip().lower()
                repair_flag = raw_repair in ("1", "true", "yes", "on")
                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", {"action": "doctor", "repair": repair_flag}))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_doctor_repair(self) -> None:
                # Consume any optional request body cleanly (supports empty POST or JSON {}).
                length_str = self.headers.get("Content-Length", "0")
                try:
                    length = int(length_str)
                except ValueError:
                    length = 0
                if length > 0:
                    _ = self.rfile.read(min(length, 2 * 1024 * 1024))

                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", {"action": "doctor", "repair": True}))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_config_export(self) -> None:
                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", {"action": "config", "op": "export"}))
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_get_tasks(self) -> None:
                try:
                    graph = _safe_task_graph(server_owner.store)
                    payload: Dict[str, Any] = {"ok": True}
                    payload.update(graph)
                    self._send_json(200, payload)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_search(self, query: Dict[str, List[str]]) -> None:
                q_str = ((query.get("q") or query.get("query") or [""])[0] or "").strip()
                if not q_str:
                    self._send_json(400, {"ok": False, "error": "Query parameter 'q' is required"})
                    return

                raw_ch = ((query.get("channel") or [""])[0] or "").strip().lstrip("#")
                channel_arg = None if raw_ch in ("", "*") else raw_ch
                raw_sender = ((query.get("sender") or [""])[0] or "").strip().lstrip("@")
                sender_arg = raw_sender or None

                raw_inc = ((query.get("include_artifacts") or ["1"])[0] or "1").strip().lower()
                include_artifacts = raw_inc not in ("0", "false", "no")

                try:
                    limit = int((query.get("limit") or ["50"])[0] or "50")
                    limit = max(1, min(500, limit))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "limit must be an integer"})
                    return

                store = server_owner.store
                try:
                    search_fn = getattr(store, "search_messages", None)
                    if not callable(search_fn):
                        self._send_json(501, {"ok": False, "error": "SwarmStore.search_messages is unavailable"})
                        return
                    results = list(
                        search_fn(
                            q_str,
                            channel=channel_arg,
                            sender=sender_arg,
                            include_artifacts=include_artifacts,
                            limit=limit,
                        )
                    )
                    self._send_json(200, {"ok": True, "query": q_str, "results": results})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_stats(self, query: Dict[str, List[str]]) -> None:
                raw_worker = ((query.get("worker") or query.get("name") or [""])[0] or "").strip().lstrip("@")
                worker_arg = raw_worker or None
                try:
                    limit = int((query.get("limit") or ["30"])[0] or "30")
                    limit = max(0, min(500, limit))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "limit must be an integer"})
                    return

                try:
                    summary = _safe_telemetry_summary(
                        server_owner.store,
                        worker=worker_arg,
                        recent_limit=limit,
                    )
                    payload: Dict[str, Any] = {"ok": True}
                    payload.update(summary)
                    self._send_json(200, payload)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_compact_board(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                tool_args: Dict[str, Any] = {"action": "compact"}
                if body.get("before_seq") is not None and str(body.get("before_seq")).strip() != "":
                    try:
                        tool_args["before_seq"] = int(body["before_seq"])
                    except (TypeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "before_seq must be an integer"})
                        return

                if body.get("keep_recent") is not None and str(body.get("keep_recent")).strip() != "":
                    try:
                        tool_args["keep_recent"] = int(body["keep_recent"])
                    except (TypeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "keep_recent must be an integer"})
                        return

                if body.get("summary") is not None:
                    tool_args["summary"] = str(body["summary"]).strip()

                if body.get("preserve_milestones") is not None:
                    tool_args["preserve_milestones"] = bool(body["preserve_milestones"])

                store = server_owner.store
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", tool_args))
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_export_report(self, query: Dict[str, List[str]]) -> None:
                raw_fmt = ((query.get("format") or query.get("fmt") or ["html"])[0] or "html").strip().lower()
                if raw_fmt not in ("html", "markdown", "md", "json"):
                    self._send_json(
                        400,
                        {"ok": False, "error": f"Unsupported export format {raw_fmt!r}; expected html, markdown, or json"},
                    )
                    return

                download_raw = ((query.get("download") or ["0"])[0] or "0").strip().lower()
                is_download = download_raw in ("1", "true", "yes", "on")

                try:
                    from agent_swarm.runner import export_swarm_report

                    res = dict(export_swarm_report(server_owner.store, fmt=raw_fmt))
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                norm_fmt = str(res.get("format") or raw_fmt).lower()
                content = str(res.get("content") or "")
                if norm_fmt == "html":
                    mime_type = "text/html; charset=utf-8"
                    ext = "html"
                elif norm_fmt == "json":
                    mime_type = "application/json; charset=utf-8"
                    ext = "json"
                else:
                    mime_type = "text/markdown; charset=utf-8"
                    ext = "md"

                extra_headers: Dict[str, str] = {
                    "X-Content-Type-Options": "nosniff",
                }
                if is_download:
                    extra_headers["Content-Disposition"] = f'attachment; filename="swarm-report.{ext}"'

                self._send_bytes(200, content.encode("utf-8"), mime_type, extra_headers=extra_headers)

            def _handle_get_checkpoints(self) -> None:
                try:
                    items = _safe_list_checkpoints(server_owner.store)
                    self._send_json(200, {"ok": True, "checkpoints": items})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_get_hooks(self, query: Dict[str, List[str]]) -> None:
                raw_hid = ((query.get("hook_id") or query.get("id") or [""])[0] or "").strip()
                hid_arg = raw_hid or None
                try:
                    limit = int((query.get("limit") or ["25"])[0] or "25")
                    limit = max(1, min(500, limit))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "limit must be an integer"})
                    return

                try:
                    store = server_owner.store
                    hooks = _safe_list_hooks(store)
                    deliveries = _safe_list_hook_deliveries(store, hook_id=hid_arg, limit=limit)
                    self._send_json(200, {"ok": True, "hooks": hooks, "deliveries": deliveries})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_post_hooks(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                op = str(body.get("op") or "add").strip().lower()
                tool_args: Dict[str, Any] = dict(body)
                tool_args["action"] = "hook"
                tool_args["op"] = op
                if "id" in body and "hook_id" not in tool_args:
                    tool_args["hook_id"] = body["id"]
                if "timeout_sec" in body and "timeout" not in tool_args:
                    tool_args["timeout"] = body["timeout_sec"]

                raw_events = tool_args.get("events")
                if isinstance(raw_events, str):
                    tool_args["events"] = [e.strip() for e in raw_events.split(",") if e.strip()]

                store = server_owner.store
                repo_root = _resolve_repo_root(store)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", tool_args))
                    except ValueError as tool_exc:
                        if "Invalid swarm action 'hook'" not in str(tool_exc):
                            raise
                        hid = tool_args.get("hook_id") or tool_args.get("name")
                        if op in ("add", "create"):
                            created = store.add_hook(
                                hid,
                                events=tool_args.get("events") or [],
                                kind=str(tool_args.get("kind") or ""),
                                target=str(tool_args.get("target") or ""),
                                secret=str(tool_args.get("secret") or ""),
                                enabled=True if tool_args.get("enabled") is None else bool(tool_args.get("enabled")),
                                timeout_sec=float(tool_args.get("timeout", 10.0)),
                            )
                            res = {"ok": True, "hook": _to_dict(created)}
                        elif op == "list":
                            ev_filter = tool_args.get("event") if "event" in body else None
                            res = {
                                "ok": True,
                                "hooks": [_to_dict(h) for h in store.list_hooks(event=ev_filter)],
                            }
                        elif op in ("get", "show"):
                            if not hid:
                                raise ValueError("hook_id is required")
                            found = store.get_hook(str(hid))
                            if found is None:
                                raise ValueError(f"Hook not found: {hid}")
                            res = {"ok": True, "hook": _to_dict(found)}
                        elif op in ("update", "enable", "disable"):
                            if not hid:
                                raise ValueError("hook_id is required")
                            upd_fields: Dict[str, Any] = {}
                            if op == "enable":
                                upd_fields["enabled"] = True
                            elif op == "disable":
                                upd_fields["enabled"] = False
                            for k in ("events", "kind", "target", "secret", "enabled"):
                                if k in tool_args and tool_args[k] is not None:
                                    upd_fields[k] = tool_args[k]
                            if "timeout" in body and body.get("timeout") is not None:
                                upd_fields["timeout_sec"] = float(tool_args["timeout"])
                            updated = store.update_hook(str(hid), **upd_fields)
                            res = {"ok": True, "hook": _to_dict(updated)}
                        elif op == "delete":
                            if not hid:
                                raise ValueError("hook_id is required")
                            res = {
                                "ok": True,
                                "hook_id": str(hid),
                                "deleted": bool(store.delete_hook(str(hid))),
                            }
                        elif op == "test":
                            from agent_swarm.runner import fire_lifecycle_hooks

                            ev_name = str(tool_args.get("event") or "on_done").strip() or "on_done"
                            deliveries = fire_lifecycle_hooks(
                                store,
                                ev_name,
                                {"test": True, "hook_id": hid},
                                repo_root=repo_root,
                                hook_id=str(hid) if hid else None,
                            )
                            res = {"ok": True, "deliveries": deliveries}
                        elif op == "deliveries":
                            lim = int(tool_args.get("limit", 50))
                            res = {
                                "ok": True,
                                "deliveries": store.list_hook_deliveries(
                                    hook_id=str(hid) if hid else None,
                                    limit=lim,
                                ),
                            }
                        else:
                            raise ValueError(f"Unsupported hook op: {op}")
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _run_benchmark_request(self, message_count: int, reader_threads: int) -> None:
                store = server_owner.store
                repo_root = _resolve_repo_root(store)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(
                            handler.handle_tool(
                                "swarm",
                                {
                                    "action": "benchmark",
                                    "message_count": message_count,
                                    "reader_threads": reader_threads,
                                },
                            )
                        )
                    except ValueError as tool_exc:
                        if "Invalid swarm action 'benchmark'" not in str(tool_exc):
                            raise
                        bench_fn = getattr(store, "run_micro_benchmark", None)
                        if not callable(bench_fn):
                            raise
                        res = dict(
                            bench_fn(
                                message_count=message_count,
                                reader_threads=reader_threads,
                            )
                        )
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_get_benchmark(self, query: Dict[str, List[str]]) -> None:
                raw_msgs = ((query.get("message_count") or query.get("messages") or ["200"])[0] or "200").strip()
                raw_readers = ((query.get("reader_threads") or query.get("readers") or ["4"])[0] or "4").strip()
                try:
                    message_count = int(raw_msgs)
                    reader_threads = int(raw_readers)
                except ValueError:
                    self._send_json(
                        400,
                        {"ok": False, "error": "message_count and reader_threads must be integers"},
                    )
                    return
                self._run_benchmark_request(message_count, reader_threads)

            def _handle_post_benchmark(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                raw_msgs = body.get("message_count", body.get("messages", 200))
                raw_readers = body.get("reader_threads", body.get("readers", 4))
                if raw_msgs is None:
                    raw_msgs = 200
                if raw_readers is None:
                    raw_readers = 4
                if isinstance(raw_msgs, bool) or isinstance(raw_readers, bool):
                    self._send_json(
                        400,
                        {"ok": False, "error": "message_count and reader_threads must be integers"},
                    )
                    return
                try:
                    message_count = int(raw_msgs)
                    reader_threads = int(raw_readers)
                except (TypeError, ValueError):
                    self._send_json(
                        400,
                        {"ok": False, "error": "message_count and reader_threads must be integers"},
                    )
                    return
                self._run_benchmark_request(message_count, reader_threads)

            def _handle_get_memory(self, query: Dict[str, List[str]]) -> None:
                raw_ns = ((query.get("namespace") or query.get("ns") or [""])[0] or "").strip()
                ns_arg = None if raw_ns in ("", "*") else raw_ns

                raw_pinned = ((query.get("pinned_only") or query.get("pinned") or ["0"])[0] or "0").strip().lower()
                pinned_only = raw_pinned in ("1", "true", "yes", "on")

                raw_tag = ((query.get("tag") or [""])[0] or "").strip()
                tag_arg = raw_tag or None

                raw_q = ((query.get("q") or query.get("query") or [""])[0] or "").strip()

                try:
                    limit = int((query.get("limit") or ["100"])[0] or "100")
                    limit = max(1, min(1000, limit))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "limit must be an integer"})
                    return

                store = server_owner.store
                try:
                    if raw_q:
                        search_fn = getattr(store, "search_memory", None)
                        if callable(search_fn):
                            entries = [_to_dict(m) for m in search_fn(raw_q, namespace=ns_arg, limit=limit)]
                        else:
                            entries = []
                        if pinned_only:
                            entries = [e for e in entries if bool(e.get("pinned"))]
                        if tag_arg:
                            entries = [e for e in entries if tag_arg in (e.get("tags") or [])]
                    else:
                        entries = _safe_list_memory(
                            store,
                            namespace=ns_arg,
                            pinned_only=pinned_only,
                            tag=tag_arg,
                            limit=limit,
                        )
                    self._send_json(200, {"ok": True, "entries": entries})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_post_memory(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                op = str(body.get("op") or "set").strip().lower()
                sender = str(body.get("sender") or body.get("author") or "human").strip() or "human"

                tool_args: Dict[str, Any] = dict(body)
                tool_args["action"] = "memory"
                tool_args["op"] = op
                if "ns" in body and "namespace" not in tool_args:
                    tool_args["namespace"] = body["ns"]
                if "q" in body and "query" not in tool_args:
                    tool_args["query"] = body["q"]

                raw_tags = tool_args.get("tags")
                if isinstance(raw_tags, str):
                    tool_args["tags"] = [t.strip() for t in raw_tags.split(",") if t.strip()]

                store = server_owner.store
                repo_root = _resolve_repo_root(store)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller=sender,
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", tool_args))
                    except ValueError as tool_exc:
                        if "Invalid swarm action 'memory'" not in str(tool_exc):
                            raise
                        ns = str(tool_args.get("namespace") or "global").strip() or "global"
                        key = str(tool_args.get("key") or "").strip()
                        limit = int(tool_args.get("limit", 100))
                        if op in ("set", "put"):
                            if not key:
                                raise ValueError("Memory 'key' is required")
                            if "value" not in tool_args or tool_args.get("value") is None:
                                raise ValueError("Memory 'value' is required")
                            pinned_arg = tool_args.get("pinned")
                            if pinned_arg is not None:
                                pinned_arg = bool(pinned_arg)
                            src_seq = tool_args.get("source_seq")
                            src_seq_int = int(src_seq) if src_seq is not None else None
                            rec = store.set_memory(
                                key,
                                str(tool_args.get("value")),
                                namespace=ns,
                                author=sender,
                                tags=tool_args.get("tags"),
                                pinned=pinned_arg,
                                source_seq=src_seq_int,
                            )
                            res = {"ok": True, "entry": _to_dict(rec)}
                        elif op == "get":
                            if not key:
                                raise ValueError("Memory 'key' is required")
                            rec_opt = store.get_memory(key, namespace=ns)
                            res = {
                                "ok": True,
                                "found": rec_opt is not None,
                                "entry": _to_dict(rec_opt) if rec_opt is not None else None,
                            }
                        elif op == "list":
                            raw_ns_val = tool_args.get("namespace")
                            ns_filter = None if raw_ns_val in (None, "", "*") else str(raw_ns_val).strip()
                            tag_val = str(tool_args.get("tag") or "").strip() or None
                            res = {
                                "ok": True,
                                "entries": [
                                    _to_dict(m)
                                    for m in store.list_memory(
                                        namespace=ns_filter,
                                        pinned_only=bool(tool_args.get("pinned")),
                                        tag=tag_val,
                                        limit=limit,
                                    )
                                ],
                            }
                        elif op == "search":
                            q_str = str(tool_args.get("query") or "").strip()
                            raw_ns_val = tool_args.get("namespace")
                            ns_filter = None if raw_ns_val in (None, "", "*") else str(raw_ns_val).strip()
                            res = {
                                "ok": True,
                                "query": q_str,
                                "entries": [
                                    _to_dict(m)
                                    for m in store.search_memory(q_str, namespace=ns_filter, limit=limit)
                                ],
                            }
                        elif op == "delete":
                            if not key:
                                raise ValueError("Memory 'key' is required")
                            res = {
                                "ok": True,
                                "namespace": ns,
                                "key": key,
                                "deleted": bool(store.delete_memory(key, namespace=ns)),
                            }
                        else:
                            raise ValueError(f"Unsupported memory op: {op}")
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_post_checkpoints(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                op = str(body.get("op") or "create").strip().lower()
                tool_args: Dict[str, Any] = dict(body)
                tool_args["action"] = "checkpoint"
                tool_args["op"] = op
                if "id" in body and "checkpoint_id" not in tool_args:
                    tool_args["checkpoint_id"] = body["id"]

                store = server_owner.store
                repo_root = _resolve_repo_root(store)
                try:
                    from agent_swarm.tools import SwarmToolHandler

                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=False,
                        auto_web=False,
                    )
                    try:
                        res = dict(handler.handle_tool("swarm", tool_args))
                    except ValueError as tool_exc:
                        if "Invalid swarm action 'checkpoint'" not in str(tool_exc):
                            raise
                        cp_id = tool_args.get("checkpoint_id") or tool_args.get("name")
                        if op == "create":
                            git_state = None
                            if bool(tool_args.get("include_git", True)):
                                try:
                                    from agent_swarm.workspaces import WorkspaceManager

                                    wm = WorkspaceManager(repo_root)
                                    snap_fn = getattr(wm, "snapshot_git_state", None)
                                    if callable(snap_fn):
                                        git_state = snap_fn(store.list_members(include_killed=False))
                                except Exception:
                                    git_state = None
                            cp = store.create_checkpoint(
                                cp_id,
                                label=str(tool_args.get("label") or ""),
                                git_state=git_state,
                            )
                            res = {"ok": True, "checkpoint": cp}
                        elif op == "list":
                            res = {"ok": True, "checkpoints": _safe_list_checkpoints(store)}
                        elif op in ("get", "show"):
                            if not cp_id:
                                raise ValueError("checkpoint_id is required")
                            found = store.get_checkpoint(str(cp_id))
                            if found is None:
                                raise ValueError(f"Checkpoint not found: {cp_id}")
                            res = {"ok": True, "checkpoint": found}
                        elif op == "restore":
                            if not cp_id:
                                raise ValueError("checkpoint_id is required")
                            res = dict(
                                store.restore_checkpoint(
                                    str(cp_id),
                                    create_safety_backup=bool(tool_args.get("safety_backup", True)),
                                    post_notice=bool(tool_args.get("post_notice", True)),
                                )
                            )
                            if bool(tool_args.get("restore_git", True)):
                                restored_manifest = res.get("restored") or {}
                                gs = restored_manifest.get("git_state")
                                if gs:
                                    try:
                                        from agent_swarm.workspaces import WorkspaceManager

                                        wm = WorkspaceManager(repo_root)
                                        rest_fn = getattr(wm, "restore_git_state", None)
                                        if callable(rest_fn):
                                            res["git_restore"] = rest_fn(
                                                gs,
                                                restore_main=bool(tool_args.get("restore_main", False)),
                                            )
                                    except Exception:
                                        pass
                        elif op == "delete":
                            if not cp_id:
                                raise ValueError("checkpoint_id is required")
                            res = {
                                "ok": True,
                                "checkpoint_id": str(cp_id),
                                "deleted": bool(store.delete_checkpoint(str(cp_id))),
                            }
                        else:
                            raise ValueError(f"Unsupported checkpoint op: {op}")
                    res.setdefault("ok", True)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_post_tasks(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                op = str(body.get("op") or "create").strip().lower()
                tool_args: Dict[str, Any] = dict(body)
                tool_args["action"] = "task"
                tool_args["op"] = op
                if "id" in body and "task_id" not in tool_args:
                    tool_args["task_id"] = body["id"]

                raw_deps = tool_args.get("depends_on")
                if isinstance(raw_deps, str):
                    tool_args["depends_on"] = [p.strip() for p in raw_deps.split(",") if p.strip()]

                sender = str(body.get("sender") or "coordinator").strip() or "coordinator"
                auto_daemon = bool(body.get("auto_daemon", True))
                store = server_owner.store
                before_runner_pid = store.get_meta("runner_pid")

                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller=sender,
                        auto_daemon=auto_daemon,
                        auto_web=False,
                    )
                    res = dict(handler.handle_tool("swarm", tool_args))
                    res.setdefault("ok", True)
                    server_owner._track_spawned_runner(before_runner_pid)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_config_apply(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return

                op = str(body.get("op") or "apply").strip().lower()
                if op not in ("apply", "validate"):
                    self._send_json(
                        400,
                        {"ok": False, "error": f"Invalid config op {op!r}; expected 'apply' or 'validate'"},
                    )
                    return

                raw_toml = body.get("toml") if body.get("toml") is not None else body.get("toml_text")
                if not isinstance(raw_toml, str) or not raw_toml.strip():
                    self._send_json(
                        400,
                        {"ok": False, "error": "Field 'toml' must be a non-empty swarm.toml string"},
                    )
                    return

                auto_daemon = bool(body.get("auto_daemon", op == "apply"))
                store = server_owner.store
                before_runner_pid = store.get_meta("runner_pid")

                try:
                    from agent_swarm.tools import SwarmToolHandler

                    repo_root = _resolve_repo_root(store)
                    handler = SwarmToolHandler(
                        store,
                        repo_root=repo_root,
                        caller="coordinator",
                        auto_daemon=auto_daemon,
                        auto_web=False,
                    )
                    res = dict(
                        handler.handle_tool(
                            "swarm",
                            {
                                "action": "config",
                                "op": op,
                                "toml_text": raw_toml,
                            },
                        )
                    )
                    res.setdefault("ok", True)
                    server_owner._track_spawned_runner(before_runner_pid)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _write_sse_frame(
                self,
                event: str,
                payload: Dict[str, Any],
                event_id: Optional[int] = None,
            ) -> None:
                lines: List[str] = []
                if event_id is not None:
                    lines.append(f"id: {event_id}")
                lines.append(f"event: {event}")
                lines.append("data: " + json.dumps(payload, ensure_ascii=False))
                lines.append("")
                lines.append("")
                self.wfile.write("\n".join(lines).encode("utf-8"))
                self.wfile.flush()

            def _write_sse_comment(self, text: str = "keepalive") -> None:
                self.wfile.write(f": {text}\n\n".encode("utf-8"))
                self.wfile.flush()

            def _handle_events(self, query: Dict[str, List[str]]) -> None:
                try:
                    cursor = max(0, int((query.get("since") or ["0"])[0] or "0"))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "since must be an integer"})
                    return

                header_since = self.headers.get("Last-Event-ID")
                if header_since:
                    try:
                        cursor = max(cursor, int(header_since))
                    except ValueError:
                        pass

                store = server_owner.store
                stop_event = server_owner._stop_event

                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-transform")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    for sk, sv in DEFAULT_SECURITY_HEADERS.items():
                        self.send_header(sk, sv)
                    self.end_headers()

                    self._write_sse_comment("connected")

                    head_now = store.head_seq()
                    if head_now > cursor:
                        backlog = store.read_messages(since=cursor, channel="*", limit=500)
                        for rec in backlog:
                            msg_dict = _to_dict(rec)
                            seq_val = int(msg_dict.get("seq", cursor))
                            self._write_sse_frame("message", msg_dict, event_id=seq_val)
                            if seq_val > cursor:
                                cursor = seq_val

                    snapshot = _build_state_snapshot(store)
                    last_digest = _compute_state_digest(snapshot)
                    self._write_sse_frame("state", snapshot)
                    now = time.monotonic()
                    last_state_time = now
                    last_write_time = now

                    while not stop_event.is_set():
                        if stop_event.wait(timeout=0.15):
                            break

                        now = time.monotonic()
                        current_head = store.head_seq()
                        emitted_messages = False
                        if current_head > cursor:
                            new_msgs = store.read_messages(since=cursor, channel="*", limit=500)
                            for rec in new_msgs:
                                msg_dict = _to_dict(rec)
                                seq_val = int(msg_dict.get("seq", cursor))
                                self._write_sse_frame("message", msg_dict, event_id=seq_val)
                                if seq_val > cursor:
                                    cursor = seq_val
                            emitted_messages = True
                            last_write_time = now

                        if emitted_messages or (now - last_state_time) >= 1.0:
                            snapshot = _build_state_snapshot(store)
                            digest = _compute_state_digest(snapshot)
                            if digest != last_digest or (now - last_state_time) >= 1.0:
                                self._write_sse_frame("state", snapshot)
                                last_digest = digest
                                last_state_time = now
                                last_write_time = now
                        else:
                            snapshot = _build_state_snapshot(store)
                            digest = _compute_state_digest(snapshot)
                            if digest != last_digest:
                                self._write_sse_frame("state", snapshot)
                                last_digest = digest
                                last_state_time = now
                                last_write_time = now

                        if (now - last_write_time) >= 2.0:
                            self._write_sse_comment("keepalive")
                            last_write_time = now

                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
                    pass
                finally:
                    self.close_connection = True

            def _handle_post_message(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                sender = str(body.get("sender") or "human").strip() or "human"
                channel = str(body.get("channel") or "main").strip().lstrip("#") or "main"
                text = body.get("text")
                if not isinstance(text, str) or not text.strip():
                    self._send_json(400, {"ok": False, "error": "Message text must be non-empty"})
                    return
                try:
                    msg = server_owner.store.post_message(sender, text, channel=channel)
                    if sender == "coordinator" and "[done]" in text.lower():
                        try:
                            from agent_swarm.runner import fire_lifecycle_hooks

                            fire_lifecycle_hooks(
                                server_owner.store,
                                "on_done",
                                {"message": _to_dict(msg)},
                                repo_root=_resolve_repo_root(server_owner.store),
                            )
                        except Exception:
                            pass
                    self._send_json(200, {"ok": True, "message": _to_dict(msg)})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_create_channel(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                raw_name = str(body.get("name") or "").strip().lstrip("#")
                topic = str(body.get("topic") or "").strip()
                creator = str(body.get("creator") or "coordinator").strip() or "coordinator"
                if not raw_name:
                    self._send_json(400, {"ok": False, "error": "Channel name is required"})
                    return
                try:
                    ch = server_owner.store.create_channel(raw_name, topic=topic, creator=creator)
                    self._send_json(200, {"ok": True, "channel": _to_dict(ch)})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_archive_channel(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                raw_name = str(body.get("name") or "").strip().lstrip("#")
                if not raw_name:
                    self._send_json(400, {"ok": False, "error": "Channel name is required"})
                    return
                try:
                    server_owner.store.archive_channel(raw_name)
                    self._send_json(200, {"ok": True, "archived": raw_name})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

            def _handle_kill_member(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                name = str(body.get("name") or "").strip().lstrip("@")
                if not name:
                    self._send_json(400, {"ok": False, "error": "Member name is required"})
                    return
                store = server_owner.store
                try:
                    killed = store.kill_member(name)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                try:
                    from agent_swarm.workspaces import WorkspaceManager

                    for member in killed:
                        ws_mode = getattr(member, "workspace_mode", "inherit")
                        ws_path = getattr(member, "workspace_path", None)
                        branch_name = getattr(member, "branch_name", None)
                        if ws_mode and ws_mode != "inherit" and ws_path:
                            try:
                                wm = WorkspaceManager(_resolve_repo_root(store, member))
                                wm.cleanup(member.name, ws_mode, ws_path, branch_name)
                            except Exception:
                                pass
                except Exception:
                    pass

                self._send_json(200, {"ok": True, "killed": [_to_dict(m) for m in killed]})

            def _handle_set_title(self) -> None:
                body = self._read_json_body()
                if body is None:
                    return
                title = body.get("title")
                if not isinstance(title, str):
                    self._send_json(400, {"ok": False, "error": "title must be a string"})
                    return
                try:
                    server_owner.store.set_title(title.strip())
                    self._send_json(200, {"ok": True, "title": server_owner.store.get_title()})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

        return SwarmRequestHandler


def _is_web_healthy(url: str, timeout: float = 0.5) -> bool:
    if not url:
        return False
    health_url = url.rstrip("/") + "/api/health"
    try:
        req = urllib.request.Request(health_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            payload = json.loads(resp.read().decode("utf-8"))
            return bool(isinstance(payload, dict) and payload.get("ok") is True)
    except Exception:
        return False


def ensure_web_daemon(
    db_path: Union[str, Path],
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    require_auth: bool = False,
) -> str:
    """Ensure a background SwarmWebServer daemon is running for `db_path` and return its URL."""
    resolved_db = resolve_db_path(db_path)
    store = SwarmStore(resolved_db)
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        if require_auth or str(host).strip().lower() not in LOOPBACK_HOSTS:
            set_auth_fn = getattr(store, "set_auth_enabled", None)
            if callable(set_auth_fn):
                set_auth_fn(True)
            ensure_tok_fn = getattr(store, "ensure_auth_token", None)
            if callable(ensure_tok_fn):
                ensure_tok_fn()

        existing_url = store.get_meta("web_url")
        if existing_url:
            port_matches = int(port) == 0 or existing_url.rstrip("/").endswith(f":{int(port)}")
            if port_matches and _is_web_healthy(existing_url, timeout=0.5):
                return existing_url

        store.set_meta("web_url", "")

        python_bin = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
        repo_root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        existing_py_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{repo_root}{os.pathsep}{existing_py_path}" if existing_py_path else str(repo_root)
        )

        log_dir = resolved_db.parent
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "web.log"

        cmd = [
            python_bin,
            "-m",
            "agent_swarm.web_server",
            "--db",
            str(resolved_db),
            "--host",
            str(host),
            "--port",
            str(int(port)),
        ]
        if require_auth:
            cmd.append("--require-auth")

        with open(log_path, "ab") as log_fh:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                cwd=str(repo_root),
                env=env,
                start_new_session=True,
            )

        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            candidate_url = store.get_meta("web_url")
            if candidate_url and _is_web_healthy(candidate_url, timeout=0.4):
                if proc.returncode is None:
                    proc.returncode = 0
                return candidate_url
            if proc.poll() is not None:
                break
            time.sleep(0.08)

        candidate_url = store.get_meta("web_url")
        if candidate_url and _is_web_healthy(candidate_url, timeout=0.5):
            if proc.returncode is None:
                proc.returncode = 0
            return candidate_url

        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                pass

        raise RuntimeError(
            f"Timed out waiting for agent_swarm web daemon to start (log: {log_path})"
        )
    finally:
        if proc is not None and proc.returncode is None:
            proc.returncode = 0
        _close_store_quietly(store)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-swarm-web",
        description="Real-time local Web & SSE dashboard server for Agent Swarm",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Path to swarm SQLite database (defaults to SWARM_DB or .swarm/swarm.db)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host interface (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Bind TCP port (default: 0 for ephemeral free port)",
    )
    parser.add_argument(
        "--require-auth",
        action="store_true",
        help="Require Bearer token authentication on all API and /mcp routes",
    )
    args = parser.parse_args(argv)

    resolved_db = resolve_db_path(args.db)
    store = SwarmStore(resolved_db)
    server = SwarmWebServer(
        store,
        host=args.host,
        port=args.port,
        require_auth=True if args.require_auth else None,
    )

    def _shutdown_handler(signum: int, frame: Any) -> None:
        server.stop()

    signal.signal(signal.SIGTERM, _shutdown_handler)
    signal.signal(signal.SIGINT, _shutdown_handler)

    sys.stderr.write(f"[swarm-web] Serving {resolved_db} at {server.url} (pid={os.getpid()})\n")
    sys.stderr.flush()
    try:
        server.serve_forever()
    finally:
        server.stop()
        _close_store_quietly(store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
