from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import traceback
from typing import Any, BinaryIO, Optional, TextIO, Tuple, Union

from agent_swarm import __version__
from agent_swarm.tools import TOOL_SCHEMAS, SwarmToolHandler

DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_VERSION = "0.2.0"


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

    def handle_message(
        self,
        message: Any,
    ) -> Optional[Union[dict[str, Any], list[dict[str, Any]]]]:
        if isinstance(message, list):
            if not message:
                return self._error_response(None, -32600, "Invalid Request: empty batch")
            responses: list[dict[str, Any]] = []
            for item in message:
                resp = self._handle_single(item)
                if resp is not None:
                    responses.append(resp)
            return responses if responses else None
        return self._handle_single(message)

    def _handle_single(self, msg: Any) -> Optional[dict[str, Any]]:
        if not isinstance(msg, dict):
            return self._error_response(None, -32600, "Invalid Request: expected JSON object")

        is_notification = "id" not in msg
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params")

        if not isinstance(method, str) or not method:
            if is_notification:
                return None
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
            return self._ok_response(req_id, {"resources": []})

        if method == "resources/templates/list":
            return self._ok_response(req_id, {"resourceTemplates": []})

        if method == "prompts/list":
            return self._ok_response(req_id, {"prompts": []})

        if method == "tools/call":
            return self._handle_tools_call(req_id, params_dict)

        return self._error_response(req_id, -32601, f"Method not found: {method}")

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

            response = self.handle_message(decoded)
            if response is not None:
                self.write_frame(response, framing=framing)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-swarm-mcp",
        description="Run the agent-swarm MCP JSON-RPC 2.0 stdio server.",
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


if __name__ == "__main__":
    raise SystemExit(main())
