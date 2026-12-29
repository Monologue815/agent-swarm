from __future__ import annotations

import argparse
import contextlib
import html
import json
import os
import sys
import traceback
from typing import Any, BinaryIO, Optional, TextIO, Tuple, Union

from agent_swarm import __version__
from agent_swarm.tools import TOOL_SCHEMAS, SwarmToolHandler

DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_VERSION = "1.5.0"

MCP_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "swarm://board/status",
        "name": "Swarm Roster & Board Status",
        "description": (
            "Live JSON snapshot of swarm title, roster members, channels, plan, "
            "stall state, and web dashboard URL."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/messages",
        "name": "Swarm Board Messages",
        "description": "Recent messages posted across all channels on the shared swarm board.",
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/tasks",
        "name": "Swarm Task DAG & Pipeline Board",
        "description": (
            "Structured task board, acyclic dependency edges, topological execution layers, "
            "and per-status task counts."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/stats",
        "name": "Swarm Turn Telemetry & Worker Statistics",
        "description": (
            "Per-worker and per-driver turn latency, success/failure counts, interrupts, "
            "quota failover events, and output volume."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/timeline",
        "name": "Swarm Visual & Artifact Timeline",
        "description": "Chronological timeline of screenshots and artifacts posted on the board.",
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/checkpoints",
        "name": "Swarm Checkpoints & Time-Travel Snapshots",
        "description": (
            "Online SQLite backup checkpoints and captured Git branch/worktree commit snapshots "
            "for non-destructive time-travel rollback."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/hooks",
        "name": "Swarm Lifecycle Webhooks & Shell Hooks",
        "description": (
            "Registered HMAC-SHA256 HTTP webhooks and shell lifecycle hooks along with "
            "recent delivery audit log entries."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://board/memory",
        "name": "Swarm Shared Knowledge Base & Pinned Memory Vault",
        "description": (
            "Versioned shared knowledge base facts and pinned architectural conventions "
            "automatically injected into worker prompts."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "swarm://ui/dashboard",
        "name": "Swarm Compact HTML Dashboard",
        "description": (
            "Self-contained HTML status, roster, recent board posts, and visual timeline widget "
            "with link to the live web dashboard."
        ),
        "mimeType": "text/html",
    },
]


def _render_dashboard_html(
    status_data: dict[str, Any],
    messages: list[dict[str, Any]],
    timeline_items: list[dict[str, Any]],
) -> str:
    title = html.escape(str(status_data.get("title") or "Agent Swarm"))
    head_seq = int(status_data.get("head_seq") or 0)
    web_url = str(status_data.get("web_url") or "")
    open_board = html.escape(str(status_data.get("open_board") or ""))

    web_link_html = (
        f'<a class="link" href="{html.escape(web_url)}" target="_blank" rel="noopener">'
        f"Open Live Dashboard ({html.escape(web_url)})</a>"
        if web_url
        else f'<span class="muted">{open_board}</span>'
    )

    member_rows: list[str] = []
    for m in status_data.get("members", []):
        st = html.escape(str(m.get("status") or "waiting"))
        member_rows.append(
            "<tr>"
            f"<td>@{html.escape(str(m.get('name') or ''))}</td>"
            f'<td><span class="badge st-{st}">{st}</span></td>'
            f"<td>{html.escape(str(m.get('driver') or ''))}</td>"
            f"<td>{html.escape(str(m.get('workspace_mode') or 'inherit'))}</td>"
            f"<td>#{int(m.get('last_seen_seq') or 0)}</td>"
            "</tr>"
        )
    roster_html = (
        "<table><thead><tr><th>Agent</th><th>Status</th><th>Driver</th>"
        "<th>Workspace</th><th>Seen</th></tr></thead><tbody>"
        + "".join(member_rows)
        + "</tbody></table>"
        if member_rows
        else '<p class="muted">No active roster members yet.</p>'
    )

    msg_items: list[str] = []
    for msg in messages[-20:]:
        seq = int(msg.get("seq") or 0)
        ch = html.escape(str(msg.get("channel") or "main"))
        sender = html.escape(str(msg.get("sender") or "?"))
        body = html.escape(str(msg.get("text") or ""))
        if len(body) > 280:
            body = body[:277] + "..."
        msg_items.append(
            f'<div class="msg"><span class="seq">#{seq}</span> '
            f'<span class="ch">[{ch}]</span> <strong>@{sender}</strong>: {body}</div>'
        )
    messages_html = (
        "".join(msg_items)
        if msg_items
        else '<p class="muted">No messages posted yet.</p>'
    )

    tl_items: list[str] = []
    for item in timeline_items[-12:]:
        seq = int(item.get("seq") or 0)
        kind = html.escape(str(item.get("kind") or "artifact"))
        path = html.escape(str(item.get("path") or ""))
        caption = html.escape(str(item.get("caption") or ""))
        tl_items.append(
            f'<div class="tl"><span class="badge">{kind}</span> '
            f'<span class="seq">#{seq}</span> <code>{path}</code>'
            + (f" — {caption}" if caption else "")
            + "</div>"
        )
    timeline_html = (
        "".join(tl_items)
        if tl_items
        else '<p class="muted">No screenshots or artifacts recorded yet.</p>'
    )

    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        f"<title>{title} — Swarm Dashboard</title>"
        "<style>"
        ":root{color-scheme:dark light;font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;}"
        "body{margin:0;padding:16px;background:#0f172a;color:#e2e8f0;line-height:1.45;}"
        "h1{font-size:18px;margin:0 0 4px 0;}h2{font-size:13px;text-transform:uppercase;"
        "letter-spacing:.06em;color:#94a3b8;margin:16px 0 8px 0;}"
        ".top{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;"
        "border-bottom:1px solid #1e293b;padding-bottom:10px;}"
        ".link{color:#38bdf8;text-decoration:none;font-size:13px;}"
        ".muted{color:#64748b;font-size:13px;}"
        "table{width:100%;border-collapse:collapse;font-size:13px;}"
        "th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #1e293b;}"
        ".badge{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;"
        "background:#1e293b;color:#cbd5e1;}"
        ".st-working{background:#1d4ed8;color:#eff6ff;}.st-waiting{background:#065f46;color:#d1fae5;}"
        ".st-killed{background:#7f1d1d;color:#fee2e2;}"
        ".msg,.tl{font-size:13px;padding:6px 8px;border-radius:6px;background:#1e293b;margin-bottom:6px;"
        "white-space:pre-wrap;word-break:break-word;}"
        ".seq{color:#38bdf8;font-family:ui-monospace,monospace;}"
        ".ch{color:#94a3b8;font-family:ui-monospace,monospace;}"
        "code{font-family:ui-monospace,monospace;font-size:12px;color:#fcd34d;}"
        "</style></head><body>"
        f'<div class="top"><div><h1>{title}</h1>'
        f'<span class="muted">Board head #{head_seq}</span></div>'
        f"<div>{web_link_html}</div></div>"
        f"<h2>Roster</h2>{roster_html}"
        f"<h2>Timeline ({len(timeline_items)})</h2>{timeline_html}"
        f"<h2>Recent Messages</h2>{messages_html}"
        "</body></html>"
    )


class MCPServer:
    """Zero-dependency MCP JSON-RPC 2.0 stdio server supporting both JSONL and Content-Length framing."""

    def __init__(
        self,
        handler: SwarmToolHandler,
        stdin: Optional[Union[BinaryIO, TextIO]] = None,
        stdout: Optional[Union[BinaryIO, TextIO]] = None,
        stderr: Optional[TextIO] = None,
    ) -> None:
        self.handler = handler
        self._in = stdin if stdin is not None else sys.stdin.buffer
        self._out = stdout if stdout is not None else sys.stdout.buffer
        self._err = stderr if stderr is not None else sys.stderr
        self._framing: str = "jsonl"

    # ------------------------------------------------------------------
    # Stream framing I/O (auto-detects JSONL vs LSP Content-Length)
    # ------------------------------------------------------------------

    def _readline_bytes(self) -> bytes:
        line = self._in.readline()
        if isinstance(line, str):
            return line.encode("utf-8")
        return line

    def _read_exact_bytes(self, length: int) -> bytes:
        buf = bytearray()
        while len(buf) < length:
            chunk = self._in.read(length - len(buf))
            if not chunk:
                break
            if isinstance(chunk, str):
                buf.extend(chunk.encode("utf-8"))
            else:
                buf.extend(chunk)
        return bytes(buf)

    def _write_bytes(self, data: bytes) -> None:
        if hasattr(self._out, "mode") and "b" not in getattr(self._out, "mode", "b"):
            self._out.write(data.decode("utf-8"))  # type: ignore[arg-type]
        else:
            try:
                self._out.write(data)  # type: ignore[arg-type]
            except TypeError:
                self._out.write(data.decode("utf-8"))  # type: ignore[arg-type]
        self._out.flush()

    def read_frame(self) -> Tuple[Optional[bytes], str]:
        """Read next JSON-RPC payload bytes and detected framing ('jsonl' or 'content-length')."""
        while True:
            line = self._readline_bytes()
            if not line:
                return None, self._framing
            stripped = line.strip()
            if not stripped:
                continue

            if stripped.lower().startswith(b"content-length:"):
                self._framing = "content-length"
                parts = stripped.split(b":", 1)
                try:
                    length = int(parts[1].strip())
                except (IndexError, ValueError) as exc:
                    raise ValueError(f"Invalid Content-Length header: {stripped!r}") from exc

                while True:
                    hline = self._readline_bytes()
                    if not hline or hline in (b"\r\n", b"\n") or not hline.strip():
                        break

                body = self._read_exact_bytes(length)
                return body, "content-length"

            # Ignore optional other headers if Content-Type precedes Content-Length
            if stripped.lower().startswith(b"content-type:"):
                continue

            self._framing = "jsonl"
            return stripped, "jsonl"

    def write_frame(self, payload: Any, framing: Optional[str] = None) -> None:
        mode = framing or self._framing
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if mode == "content-length":
            header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
            self._write_bytes(header + encoded)
        else:
            self._write_bytes(encoded + b"\n")

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 dispatch
    # ------------------------------------------------------------------

    @staticmethod
    def _ok_response(req_id: Any, result: Any) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": result,
        }

    @staticmethod
    def _error_response(
        req_id: Any,
        code: int,
        message: str,
        data: Optional[Any] = None,
    ) -> dict[str, Any]:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": err,
        }

    def dispatch_jsonrpc_payload(
        self,
        payload: Any,
    ) -> Optional[Union[dict[str, Any], list[dict[str, Any]]]]:
        """Transport-agnostic JSON-RPC 2.0 dispatcher for stdio and Streamable HTTP (/mcp)."""
        if isinstance(payload, list):
            if not payload:
                return self._error_response(None, -32600, "Invalid Request: empty batch")
            responses: list[dict[str, Any]] = []
            for item in payload:
                resp = self._handle_single(item)
                if resp is not None:
                    responses.append(resp)
            return responses if responses else None
        return self._handle_single(payload)

    def handle_message(
        self,
        message: Any,
    ) -> Optional[Union[dict[str, Any], list[dict[str, Any]]]]:
        return self.dispatch_jsonrpc_payload(message)

    def _handle_single(self, msg: Any) -> Optional[dict[str, Any]]:
        if not isinstance(msg, dict):
            return self._error_response(None, -32600, "Invalid Request: expected JSON object")

        is_notification = "id" not in msg
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params")

        if not isinstance(method, str) or not method.strip():
            return self._error_response(req_id, -32600, "Invalid Request: missing method")

        # Notifications do not receive JSON-RPC responses
        if is_notification or method.startswith("notifications/") or method == "$/cancelRequest":
            return None

        if params is not None and not isinstance(params, dict):
            return self._error_response(req_id, -32602, "Invalid params: expected object")
        params_dict: dict[str, Any] = params or {}

        if method == "initialize":
            client_version = str(
                params_dict.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
            ).strip()
            return self._ok_response(
                req_id,
                {
                    "protocolVersion": client_version or DEFAULT_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": "agent-swarm",
                        "version": __version__ or SERVER_VERSION,
                    },
                },
            )

        if method == "ping":
            return self._ok_response(req_id, {})

        if method == "tools/list":
            return self._ok_response(req_id, {"tools": TOOL_SCHEMAS})

        if method == "resources/list":
            return self._ok_response(req_id, {"resources": MCP_RESOURCES})

        if method == "resources/read":
            return self._handle_resources_read(req_id, params_dict)

        if method == "resources/templates/list":
            return self._ok_response(req_id, {"resourceTemplates": []})

        if method == "prompts/list":
            return self._ok_response(req_id, {"prompts": []})

        if method == "tools/call":
            return self._handle_tools_call(req_id, params_dict)

        return self._error_response(req_id, -32601, f"Method not found: {method}")

    def _build_readonly_status(self) -> dict[str, Any]:
        store = self.handler.store
        web_url = store.get_meta("web_url") or None
        open_board = web_url or f"agent-swarm watch --db {store.db_path}"
        members_out = []
        for m in store.list_members(include_killed=True):
            md = m.to_dict()
            if hasattr(store, "get_member_policy"):
                md["policy"] = store.get_member_policy(m.name)
            members_out.append(md)
        collisions = store.check_scope_collisions() if hasattr(store, "check_scope_collisions") else []
        return {
            "ok": True,
            "title": store.get_title(),
            "db_path": str(store.db_path),
            "repo_root": str(self.handler.repo_root),
            "head_seq": store.head_seq(),
            "quota_fallback": store.get_meta("quota_fallback") or "",
            "members": members_out,
            "scope_collisions": collisions,
            "channels": [c.to_dict() for c in store.list_channels(include_archived=False)],
            "plan": store.get_plan(),
            "stall": store.detect_stall(),
            "web_url": web_url,
            "open_board": open_board,
        }

    def _handle_resources_read(
        self,
        req_id: Any,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        uri = str(params.get("uri") or "").strip()
        if not uri:
            return self._error_response(req_id, -32602, "Invalid params: missing resource 'uri'")

        store = self.handler.store
        try:
            with contextlib.redirect_stdout(self._err):
                if uri == "swarm://board/status":
                    payload = self._build_readonly_status()
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/messages":
                    msgs = [
                        m.to_dict()
                        for m in store.read_messages(since=0, channel="*", limit=200)
                    ]
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        "head_seq": store.head_seq(),
                        "count": len(msgs),
                        "messages": msgs,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/tasks":
                    task_graph = store.build_task_graph()
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        **task_graph,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/stats":
                    stats = store.get_telemetry_summary()
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        **stats,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/timeline":
                    items = store.list_timeline_items(None)
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        "count": len(items),
                        "items": items,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/checkpoints":
                    checkpoints = store.list_checkpoints()
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        "count": len(checkpoints),
                        "checkpoints": checkpoints,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/hooks":
                    hooks = [h.to_dict() for h in store.list_hooks()]
                    deliveries = store.list_hook_deliveries(limit=25)
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        "count": len(hooks),
                        "hooks": hooks,
                        "deliveries": deliveries,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://board/memory":
                    entries = [m.to_dict() for m in store.list_memory(limit=200)]
                    pinned_count = sum(1 for e in entries if e.get("pinned"))
                    payload = {
                        "ok": True,
                        "title": store.get_title(),
                        "count": len(entries),
                        "pinned_count": pinned_count,
                        "entries": entries,
                    }
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "application/json",
                                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                                }
                            ]
                        },
                    )

                if uri == "swarm://ui/dashboard":
                    status_data = self._build_readonly_status()
                    msgs = [
                        m.to_dict()
                        for m in store.read_messages(since=0, channel="*", limit=50)
                    ]
                    tl_items = store.list_timeline_items(None)
                    html_doc = _render_dashboard_html(status_data, msgs, tl_items)
                    return self._ok_response(
                        req_id,
                        {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "text/html",
                                    "text": html_doc,
                                }
                            ]
                        },
                    )
        except Exception as exc:
            return self._error_response(req_id, -32603, f"Resource read failed: {exc}")

        return self._error_response(req_id, -32602, f"Resource not found: {uri}")

    def _handle_tools_call(
        self,
        req_id: Any,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return self._error_response(req_id, -32602, "Invalid params: missing tool 'name'")

        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            return self._error_response(
                req_id,
                -32602,
                "Invalid params: 'arguments' must be an object",
            )

        try:
            with contextlib.redirect_stdout(self._err):
                result = self.handler.handle_tool(tool_name.strip(), raw_args or {})
            return self._ok_response(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                },
            )
        except Exception as exc:
            if not isinstance(exc, (ValueError, PermissionError, KeyError, TypeError)):
                print(
                    f"[agent-swarm mcp] unexpected error in tool {tool_name!r}:\n"
                    f"{traceback.format_exc()}",
                    file=self._err,
                )
            err_payload = {
                "ok": False,
                "error": str(exc),
                "error_type": type(exc).__name__,
            }
            return self._ok_response(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(err_payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": True,
                },
            )

    def serve_forever(self) -> None:
        while True:
            try:
                raw_bytes, framing = self.read_frame()
            except ValueError as exc:
                print(f"[agent-swarm mcp] framing error: {exc}", file=self._err)
                self.write_frame(
                    self._error_response(None, -32700, f"Parse error: {exc}"),
                    framing=self._framing,
                )
                continue

            if raw_bytes is None:
                break

            try:
                decoded = json.loads(raw_bytes.decode("utf-8"))
            except Exception as exc:
                print(f"[agent-swarm mcp] JSON parse error: {exc}", file=self._err)
                self.write_frame(
                    self._error_response(None, -32700, f"Parse error: {exc}"),
                    framing=framing,
                )
                continue

            response = self.dispatch_jsonrpc_payload(decoded)
            if response is not None:
                self.write_frame(response, framing=framing)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-swarm-mcp",
        description="Run the agent-swarm MCP JSON-RPC 2.0 stdio server.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"agent-swarm-mcp {__version__}",
    )
    parser.add_argument("--db", default=None, help="Path to swarm SQLite database.")
    parser.add_argument("--repo", default=None, help="Repository root directory.")
    parser.add_argument(
        "--as",
        dest="caller",
        default=None,
        help="Agent identity on the swarm board (defaults to SWARM_AGENT_NAME or 'coordinator').",
    )
    parser.add_argument(
        "--no-daemon",
        action="store_true",
        help="Disable automatic background runner daemon startup.",
    )
    parser.add_argument(
        "--no-web",
        action="store_true",
        help="Disable automatic local web dashboard startup.",
    )
    args = parser.parse_args(argv)

    from agent_swarm.protocol import resolve_db_path
    from agent_swarm.store import SwarmStore

    db_path = resolve_db_path(args.db, args.repo)
    store = SwarmStore(db_path)
    try:
        handler = SwarmToolHandler(
            store=store,
            repo_root=args.repo,
            caller=args.caller or os.environ.get("SWARM_AGENT_NAME") or "coordinator",
            auto_daemon=not args.no_daemon,
            auto_web=not args.no_web,
        )
        server = MCPServer(handler)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
        return 0
    finally:
        if hasattr(store, "close"):
            try:
                store.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
