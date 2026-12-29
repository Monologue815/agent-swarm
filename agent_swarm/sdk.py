from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

if TYPE_CHECKING:
    from agent_swarm.adapters import AdapterResult, PythonWorkerContext
    from agent_swarm.runner import SwarmRunner
    from agent_swarm.store import SwarmStore
    from agent_swarm.tools import SwarmToolHandler

HttpTransport = Callable[[str, bytes, Dict[str, str]], Tuple[int, bytes]]
PythonWorkerCallable = Callable[["PythonWorkerContext"], Optional[Union[str, "AdapterResult"]]]


class SwarmRPCError(RuntimeError):
    """Raised when an MCP tool call, resource read, or HTTP /mcp JSON-RPC request fails."""

    def __init__(
        self,
        message: str,
        *,
        code: Optional[int] = None,
        status_code: Optional[int] = None,
        error_type: Optional[str] = None,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.code: Optional[int] = code
        self.status_code: Optional[int] = status_code
        self.error_type: Optional[str] = error_type
        self.data: Any = data


def _normalize_http_mcp_url(raw_url: str) -> str:
    cleaned = raw_url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid http_url {raw_url!r}; expected an http:// or https:// URL")
    if parsed.path in ("", "/"):
        cleaned = cleaned.rstrip("/") + "/mcp"
    return cleaned


class SwarmClient:
    """High-level Python SDK client supporting both local SQLite and remote Streamable HTTP /mcp."""

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        *,
        repo_root: Optional[Union[str, Path]] = None,
        http_url: Optional[str] = None,
        auth_token: Optional[str] = None,
        agent_name: Optional[str] = None,
        embedded_runner: bool = False,
        runner_poll_interval: float = 0.05,
        runner_max_workers: int = 8,
        stall_timeout: float = 0.0,
        auto_daemon: bool = False,
        auto_web: bool = False,
        timeout: float = 120.0,
        http_transport: Optional[HttpTransport] = None,
        store: Optional[SwarmStore] = None,
        cleanup_callables_on_close: bool = True,
    ) -> None:
        if (
            http_url is None
            and isinstance(db_path, str)
            and db_path.strip().startswith(("http://", "https://"))
        ):
            http_url = db_path.strip()
            db_path = None

        raw_agent = (
            agent_name
            if agent_name is not None and str(agent_name).strip()
            else (os.environ.get("SWARM_AGENT_NAME") or "coordinator")
        )
        self._agent_name: str = str(raw_agent).strip().lstrip("@") or "coordinator"

        if auth_token is not None:
            cleaned_tok = str(auth_token).strip()
            self._auth_token: Optional[str] = cleaned_tok if cleaned_tok else None
        else:
            env_tok = os.environ.get("SWARM_AUTH_TOKEN", "").strip()
            self._auth_token = env_tok if env_tok else None

        self._http_url: Optional[str] = (
            _normalize_http_mcp_url(http_url)
            if http_url is not None and str(http_url).strip()
            else None
        )
        self._http_transport: Optional[HttpTransport] = http_transport
        self._timeout: float = max(1.0, float(timeout))
        self._embedded_runner: bool = bool(embedded_runner)
        self._runner_poll_interval: float = max(0.02, float(runner_poll_interval))
        self._runner_max_workers: int = max(1, int(runner_max_workers))
        self._stall_timeout: float = max(0.0, float(stall_timeout))
        self._cleanup_callables_on_close: bool = bool(cleanup_callables_on_close)

        self._lock = threading.RLock()
        self._rpc_id: int = 0
        self._closed: bool = False
        self._registered_callables: Dict[str, PythonWorkerCallable] = {}

        self._store: Optional[SwarmStore] = None
        self._owns_store: bool = False
        self._handler: Optional[SwarmToolHandler] = None
        self._repo_root: Optional[Path] = None
        self._runner: Optional[SwarmRunner] = None

        if self._http_url is not None:
            if self._embedded_runner:
                raise ValueError(
                    "embedded_runner=True is only supported in local SQLite mode (when http_url is None)"
                )
            if repo_root is not None:
                self._repo_root = Path(repo_root).expanduser().resolve()
        else:
            from agent_swarm.protocol import resolve_db_path
            from agent_swarm.store import SwarmStore
            from agent_swarm.tools import SwarmToolHandler

            if store is not None:
                self._store = store
                self._owns_store = False
            else:
                resolved_db = resolve_db_path(db_path, repo_root)
                self._store = SwarmStore(resolved_db)
                self._owns_store = True

            effective_auto_daemon = False if self._embedded_runner else bool(auto_daemon)
            self._handler = SwarmToolHandler(
                store=self._store,
                repo_root=repo_root,
                caller=self._agent_name,
                auto_daemon=effective_auto_daemon,
                auto_web=bool(auto_web),
            )
            self._repo_root = self._handler.repo_root

            if self._embedded_runner:
                self.start_runner()

    # ------------------------------------------------------------------
    # Properties & context manager lifecycle
    # ------------------------------------------------------------------

    @property
    def is_remote(self) -> bool:
        return self._http_url is not None

    @property
    def http_url(self) -> Optional[str]:
        return self._http_url

    @property
    def agent_name(self) -> str:
        return self._agent_name

    @property
    def db_path(self) -> Optional[Path]:
        return self._store.db_path if self._store is not None else None

    @property
    def repo_root(self) -> Optional[Path]:
        return self._repo_root

    @property
    def store(self) -> Optional[SwarmStore]:
        return self._store

    @property
    def handler(self) -> Optional[SwarmToolHandler]:
        return self._handler

    @property
    def runner(self) -> Optional[SwarmRunner]:
        return self._runner

    def _ensure_open(self) -> None:
        if self._closed:
            raise SwarmRPCError("SwarmClient is closed")

    def __enter__(self) -> SwarmClient:
        self._ensure_open()
        if self._embedded_runner and not self.is_remote:
            self.start_runner()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            registered = dict(self._registered_callables)
            self._registered_callables.clear()

        self.stop_runner(wait=True)

        if self._cleanup_callables_on_close and registered:
            try:
                from agent_swarm.adapters import get_python_worker, unregister_python_worker

                for key, fn in registered.items():
                    if get_python_worker(key) is fn:
                        unregister_python_worker(key)
            except Exception:
                pass

        with self._lock:
            store = self._store
            owns_store = self._owns_store
            self._store = None
            self._handler = None

        if owns_store and store is not None and hasattr(store, "close"):
            store.close()

    # ------------------------------------------------------------------
    # Embedded SwarmRunner management (local mode)
    # ------------------------------------------------------------------

    def _ensure_local_runner(self) -> SwarmRunner:
        self._ensure_open()
        if self.is_remote or self._store is None:
            raise SwarmRPCError("In-process SwarmRunner is only available in local SQLite mode")
        with self._lock:
            if self._runner is None:
                from agent_swarm.runner import SwarmRunner

                self._runner = SwarmRunner(
                    self._store,
                    repo_root=self._repo_root,
                    max_workers=self._runner_max_workers,
                    poll_interval=self._runner_poll_interval,
                    stall_timeout=self._stall_timeout,
                )
            return self._runner

    def tick(self, *, wait: bool = True) -> int:
        runner = self._ensure_local_runner()
        return runner.tick_once(wait=wait)

    def start_runner(self) -> SwarmRunner:
        runner = self._ensure_local_runner()
        runner.start_in_thread()
        return runner

    def stop_runner(self, *, wait: bool = True) -> None:
        with self._lock:
            runner = self._runner
            self._runner = None
        if runner is not None:
            runner.stop(wait=wait)

    # ------------------------------------------------------------------
    # Core MCP JSON-RPC 2.0 dispatch (local & Streamable HTTP /mcp)
    # ------------------------------------------------------------------

    def _next_rpc_id(self) -> int:
        with self._lock:
            self._rpc_id += 1
            return self._rpc_id

    def _send_http_jsonrpc(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        request_timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        self._ensure_open()
        if self._http_url is None:
            raise SwarmRPCError("HTTP JSON-RPC requested without http_url")

        req_id = self._next_rpc_id()
        rpc_payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": dict(params or {}),
        }
        body = json.dumps(rpc_payload, ensure_ascii=False).encode("utf-8")
        headers: Dict[str, str] = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Content-Length": str(len(body)),
            "X-Swarm-Agent": self._agent_name,
        }
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"

        effective_timeout = max(1.0, float(request_timeout if request_timeout is not None else self._timeout))

        if self._http_transport is not None:
            try:
                transport_res = self._http_transport(self._http_url, body, headers)
            except SwarmRPCError:
                raise
            except Exception as exc:
                raise SwarmRPCError(
                    f"HTTP transport hook failed for {self._http_url}: {exc}"
                ) from exc
            status_code = int(transport_res[0])
            raw_body = transport_res[1]
            raw_resp = (
                raw_body.encode("utf-8")
                if isinstance(raw_body, str)
                else bytes(raw_body)
            )
        else:
            req = urllib.request.Request(
                self._http_url,
                data=body,
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=effective_timeout) as resp:
                    code_val = getattr(resp, "status", None) or resp.getcode() or 200
                    status_code = int(code_val)
                    raw_resp = resp.read()
            except urllib.error.HTTPError as exc:
                try:
                    status_code = int(exc.code)
                    raw_resp = exc.read()
                finally:
                    try:
                        exc.close()
                    except Exception:
                        pass
            except (urllib.error.URLError, OSError) as exc:
                raise SwarmRPCError(
                    f"HTTP request to {self._http_url} failed: {exc}"
                ) from exc

        parsed_resp: Any = None
        decoded_text = raw_resp.decode("utf-8", errors="replace") if raw_resp else ""
        if decoded_text.strip():
            try:
                parsed_resp = json.loads(decoded_text)
            except Exception:
                parsed_resp = None

        if status_code >= 400 or status_code not in (200, 202):
            if isinstance(parsed_resp, dict):
                rpc_err = parsed_resp.get("error")
                if isinstance(rpc_err, dict):
                    err_msg = str(rpc_err.get("message") or f"HTTP {status_code}")
                    err_code = rpc_err.get("code")
                    raise SwarmRPCError(
                        f"HTTP {status_code}: {err_msg}",
                        code=int(err_code) if isinstance(err_code, int) else None,
                        status_code=status_code,
                        data=parsed_resp,
                    )
                if isinstance(rpc_err, str) and rpc_err.strip():
                    raise SwarmRPCError(
                        f"HTTP {status_code}: {rpc_err.strip()}",
                        status_code=status_code,
                        data=parsed_resp,
                    )
            detail = decoded_text.strip() or f"HTTP status {status_code}"
            raise SwarmRPCError(
                f"HTTP {status_code}: {detail}",
                status_code=status_code,
                data=parsed_resp,
            )

        if not isinstance(parsed_resp, dict):
            raise SwarmRPCError(
                f"Invalid JSON-RPC response from {self._http_url}: {decoded_text[:200]!r}",
                status_code=status_code,
            )

        if "error" in parsed_resp and parsed_resp["error"] is not None:
            err_obj = parsed_resp["error"]
            if isinstance(err_obj, dict):
                err_code = err_obj.get("code")
                err_msg = str(err_obj.get("message") or "JSON-RPC error")
                raise SwarmRPCError(
                    err_msg,
                    code=int(err_code) if isinstance(err_code, int) else None,
                    status_code=status_code,
                    data=err_obj,
                )
            raise SwarmRPCError(str(err_obj), status_code=status_code, data=err_obj)

        result = parsed_resp.get("result")
        if not isinstance(result, dict):
            raise SwarmRPCError(
                f"Malformed JSON-RPC result object from {self._http_url}",
                status_code=status_code,
                data=parsed_resp,
            )
        return result

    @staticmethod
    def _unwrap_tool_call_result(mcp_result: Dict[str, Any]) -> Dict[str, Any]:
        is_error = bool(mcp_result.get("isError"))
        content = mcp_result.get("content")
        first_text = ""
        parsed_payload: Any = None
        if isinstance(content, list) and content:
            first_item = content[0]
            if isinstance(first_item, dict) and isinstance(first_item.get("text"), str):
                first_text = first_item["text"]
                try:
                    parsed_payload = json.loads(first_text)
                except Exception:
                    parsed_payload = None

        if is_error:
            if isinstance(parsed_payload, dict):
                err_msg = str(parsed_payload.get("error") or first_text or "Tool execution error")
                err_type = (
                    str(parsed_payload["error_type"])
                    if parsed_payload.get("error_type") is not None
                    else None
                )
                raise SwarmRPCError(err_msg, error_type=err_type, data=parsed_payload)
            raise SwarmRPCError(first_text or "Tool execution error", data=mcp_result)

        if isinstance(parsed_payload, dict):
            return parsed_payload
        return {"ok": True, "result": parsed_payload if parsed_payload is not None else first_text}

    @staticmethod
    def _unwrap_resource_read_result(mcp_result: Dict[str, Any]) -> Any:
        contents = mcp_result.get("contents")
        if isinstance(contents, list) and contents:
            first = contents[0]
            if isinstance(first, dict):
                mime = str(first.get("mimeType") or "").lower()
                text = first.get("text")
                if isinstance(text, str):
                    if "json" in mime:
                        return json.loads(text)
                    return text
        return mcp_result

    def call_tool(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self._ensure_open()
        tool_name = str(name or "").strip()
        if not tool_name:
            raise ValueError("Tool 'name' must be a non-empty string")
        args = dict(arguments or {})

        if not self.is_remote:
            assert self._handler is not None
            return self._handler.handle_tool(tool_name, args)

        req_timeout = self._timeout
        if tool_name == "swarm_wait" and args.get("timeout") is not None:
            try:
                req_timeout = max(req_timeout, float(args["timeout"]) + 10.0)
            except (TypeError, ValueError):
                pass
        elif tool_name == "swarm" and args.get("action") == "verify" and args.get("timeout") is not None:
            try:
                req_timeout = max(req_timeout, float(args["timeout"]) + 10.0)
            except (TypeError, ValueError):
                pass

        mcp_result = self._send_http_jsonrpc(
            "tools/call",
            {"name": tool_name, "arguments": args},
            request_timeout=req_timeout,
        )
        return self._unwrap_tool_call_result(mcp_result)

    def read_resource(self, uri: str) -> Any:
        self._ensure_open()
        clean_uri = str(uri or "").strip()
        if not clean_uri:
            raise ValueError("Resource 'uri' must be a non-empty string")

        if not self.is_remote:
            assert self._handler is not None
            from agent_swarm.mcp_server import MCPServer

            mcp_srv = MCPServer(self._handler)
            rpc_resp = mcp_srv.dispatch_jsonrpc_payload(
                {
                    "jsonrpc": "2.0",
                    "id": self._next_rpc_id(),
                    "method": "resources/read",
                    "params": {"uri": clean_uri},
                }
            )
            if not isinstance(rpc_resp, dict):
                raise SwarmRPCError(f"Empty response reading resource {clean_uri!r}")
            if "error" in rpc_resp and rpc_resp["error"] is not None:
                err_obj = rpc_resp["error"]
                err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
                err_msg = (
                    str(err_obj.get("message") or "Resource read failed")
                    if isinstance(err_obj, dict)
                    else str(err_obj)
                )
                raise SwarmRPCError(
                    err_msg,
                    code=int(err_code) if isinstance(err_code, int) else None,
                    data=err_obj,
                )
            res_obj = rpc_resp.get("result")
            if not isinstance(res_obj, dict):
                raise SwarmRPCError(f"Malformed resource payload for {clean_uri!r}")
            return self._unwrap_resource_read_result(res_obj)

        mcp_result = self._send_http_jsonrpc("resources/read", {"uri": clean_uri})
        return self._unwrap_resource_read_result(mcp_result)

    def list_tools(self) -> List[Dict[str, Any]]:
        self._ensure_open()
        if not self.is_remote:
            from agent_swarm.tools import TOOL_SCHEMAS

            return list(TOOL_SCHEMAS)
        mcp_result = self._send_http_jsonrpc("tools/list", {})
        tools = mcp_result.get("tools")
        return list(tools) if isinstance(tools, list) else []

    def list_resources(self) -> List[Dict[str, Any]]:
        self._ensure_open()
        if not self.is_remote:
            from agent_swarm.mcp_server import MCP_RESOURCES

            return list(MCP_RESOURCES)
        mcp_result = self._send_http_jsonrpc("resources/list", {})
        resources = mcp_result.get("resources")
        return list(resources) if isinstance(resources, list) else []

    # ------------------------------------------------------------------
    # Swarm overview, roster & worker lifecycle
    # ------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "status"})

    def set_title(self, title: str) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "title", "title": title})

    def set_plan(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "plan", "plan": plan})

    def add_worker(
        self,
        name: str,
        brief: str = "",
        *,
        driver: str = "codex",
        model: Optional[str] = None,
        workspace: str = "inherit",
        channels: Optional[Sequence[str]] = None,
        n: int = 1,
        tasks: Optional[Sequence[str]] = None,
        fork: Optional[str] = None,
        owned_paths: Optional[Sequence[str]] = None,
        verify_cmd: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "add",
            "name": name,
            "brief": brief,
            "driver": driver,
            "workspace": workspace,
        }
        if model is not None:
            args["model"] = model
        if channels is not None:
            args["channels"] = list(channels)
        if tasks is not None:
            args["tasks"] = list(tasks)
        elif n is not None and int(n) != 1:
            args["n"] = int(n)
        if fork is not None:
            args["fork"] = fork
        if owned_paths is not None:
            args["owned_paths"] = list(owned_paths)
        if verify_cmd is not None:
            args["verify_cmd"] = verify_cmd
        return self.call_tool("swarm", args)

    def register_callable_worker(
        self,
        name: str,
        fn: PythonWorkerCallable,
        *,
        brief: str = "",
        channels: Optional[Sequence[str]] = None,
        workspace: str = "inherit",
        owned_paths: Optional[Sequence[str]] = None,
        model: Optional[str] = None,
        verify_cmd: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_open()
        if self.is_remote:
            raise SwarmRPCError(
                "register_callable_worker is only available in local SQLite mode "
                "(in-process Python callables cannot be registered over remote HTTP)"
            )
        if not callable(fn):
            raise TypeError(f"Worker handler for {name!r} must be callable")

        from agent_swarm.adapters import (
            get_python_worker,
            register_python_worker,
            unregister_python_worker,
        )
        from agent_swarm.protocol import validate_member_name

        clean_name = validate_member_name(name)
        previous_fn = get_python_worker(clean_name)
        register_python_worker(clean_name, fn)
        try:
            res = self.add_worker(
                clean_name,
                brief,
                driver="python",
                model=model,
                workspace=workspace,
                channels=channels,
                owned_paths=owned_paths,
                verify_cmd=verify_cmd,
            )
        except Exception:
            if previous_fn is not None:
                register_python_worker(clean_name, previous_fn)
            elif get_python_worker(clean_name) is fn:
                unregister_python_worker(clean_name)
            raise

        with self._lock:
            self._registered_callables[clean_name] = fn
        return res

    def join(
        self,
        name: str,
        *,
        driver: str = "external",
        channels: Optional[Sequence[str]] = None,
        brief: str = "",
        model: Optional[str] = None,
        workspace: str = "inherit",
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "join",
            "name": name,
            "driver": driver,
            "brief": brief,
            "workspace": workspace,
        }
        if channels is not None:
            args["channels"] = list(channels)
        if model is not None:
            args["model"] = model
        return self.call_tool("swarm", args)

    def leave(self, name: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "leave"}
        if name is not None:
            args["name"] = name
        return self.call_tool("swarm", args)

    # ------------------------------------------------------------------
    # Message board communication
    # ------------------------------------------------------------------

    def post(
        self,
        text: str,
        *,
        channel: str = "main",
        sender: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "text": text,
            "channel": channel,
        }
        if sender is not None:
            args["sender"] = sender
        return self.call_tool("post_message", args)

    def read(
        self,
        since: int = 0,
        *,
        seqs: Optional[Sequence[int]] = None,
        channel: Optional[str] = None,
        query: Optional[str] = None,
        mentions_only: bool = False,
        limit: int = 200,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "since": int(since),
            "mentions_only": bool(mentions_only),
            "limit": int(limit),
        }
        if seqs is not None:
            args["seqs"] = [int(s) for s in seqs]
        if channel is not None:
            args["channel"] = channel
        if query is not None:
            args["query"] = query
        return self.call_tool("read_board", args)

    def wait(
        self,
        since: int = 0,
        *,
        mentions_only: bool = True,
        channel: Optional[str] = None,
        timeout: float = 60.0,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "since": int(since),
            "mentions_only": bool(mentions_only),
            "timeout": float(timeout),
        }
        if channel is not None:
            args["channel"] = channel
        return self.call_tool("swarm_wait", args)

    # ------------------------------------------------------------------
    # Worker control, worktrees & verification gates
    # ------------------------------------------------------------------

    def interrupt(self, name: str, *, steer: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "interrupt", "name": name}
        if steer is not None:
            args["steer"] = steer
        return self.call_tool("swarm", args)

    def switch_model(
        self,
        name: Optional[str] = None,
        model: Optional[str] = None,
        *,
        driver: Optional[str] = None,
        quota_fallback: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "model"}
        if name is not None:
            args["name"] = name
        if model is not None:
            args["model"] = model
        if driver is not None:
            args["driver"] = driver
        if quota_fallback is not None:
            args["quota_fallback"] = quota_fallback
        return self.call_tool("swarm", args)

    def kill(self, name: str) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "kill", "name": name})

    def diff(self, name: str) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "diff", "name": name})

    def logs(self, name: str, *, lines: int = 200) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "logs", "name": name, "lines": int(lines)})

    def check_merge(self, name: str) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "check_merge", "name": name})

    def verify(
        self,
        name: str,
        *,
        verify_cmd: Optional[str] = None,
        timeout: float = 180.0,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "verify",
            "name": name,
            "timeout": float(timeout),
        }
        if verify_cmd is not None:
            args["verify_cmd"] = verify_cmd
        return self.call_tool("swarm", args)

    def merge(
        self,
        name: str,
        *,
        force: bool = False,
        verify_cmd: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "merge",
            "name": name,
            "force": bool(force),
        }
        if verify_cmd is not None:
            args["verify_cmd"] = verify_cmd
        return self.call_tool("swarm", args)

    # ------------------------------------------------------------------
    # Channels & structured Task DAG
    # ------------------------------------------------------------------

    def create_channel(self, name: str, *, topic: str = "") -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "channel", "op": "create", "channel": name, "topic": topic},
        )

    def list_channels(self, *, include_archived: bool = True) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "channel", "op": "list", "include_archived": bool(include_archived)},
        )

    def create_task(
        self,
        title: str,
        *,
        task_id: Optional[str] = None,
        description: str = "",
        assignee: Optional[str] = None,
        verifier: Optional[str] = None,
        channel: str = "main",
        depends_on: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "task",
            "op": "create",
            "title": title,
            "description": description,
            "channel": channel,
        }
        if task_id is not None:
            args["task_id"] = task_id
        if assignee is not None:
            args["assignee"] = assignee
        if verifier is not None:
            args["verifier"] = verifier
        if depends_on is not None:
            args["depends_on"] = list(depends_on)
        return self.call_tool("swarm", args)

    def complete_task(self, task_id: str, *, summary: str = "") -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "task", "op": "done", "task_id": task_id, "summary": summary},
        )

    def list_tasks(
        self,
        *,
        status: Optional[str] = None,
        assignee: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "task", "op": "list"}
        if status is not None:
            args["status"] = status
        if assignee is not None:
            args["assignee"] = assignee
        return self.call_tool("swarm", args)

    def get_task(self, task_id: str) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "task", "op": "get", "task_id": task_id})

    def task_graph(self) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "task", "op": "graph"})

    # ------------------------------------------------------------------
    # Search, telemetry, diagnostics & reporting
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        channel: Optional[str] = None,
        sender: Optional[str] = None,
        include_artifacts: bool = True,
        limit: int = 50,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "search",
            "query": query,
            "include_artifacts": bool(include_artifacts),
            "limit": int(limit),
        }
        if channel is not None:
            args["channel"] = channel
        if sender is not None:
            args["sender"] = sender
        return self.call_tool("swarm", args)

    def stats(self, worker: Optional[str] = None, *, limit: int = 30) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "stats", "limit": int(limit)}
        if worker is not None:
            args["name"] = worker
        return self.call_tool("swarm", args)

    def timeline(self, channel: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "timeline"}
        if channel is not None:
            args["channel"] = channel
        return self.call_tool("swarm", args)

    def doctor(self, repair: bool = False) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "doctor", "repair": bool(repair)})

    def benchmark(
        self,
        *,
        message_count: int = 200,
        reader_threads: int = 4,
    ) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {
                "action": "benchmark",
                "message_count": int(message_count),
                "reader_threads": int(reader_threads),
            },
        )

    def export_report(
        self,
        fmt: str = "markdown",
        *,
        output_path: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "export", "format": fmt}
        if output_path is not None:
            args["output_path"] = str(output_path)
        return self.call_tool("swarm", args)

    # ------------------------------------------------------------------
    # Online SQLite + Git worktree time-travel checkpoints
    # ------------------------------------------------------------------

    def create_checkpoint(
        self,
        checkpoint_id: Optional[str] = None,
        *,
        label: str = "",
        include_git: bool = True,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "checkpoint",
            "op": "create",
            "label": label,
            "include_git": bool(include_git),
        }
        if checkpoint_id is not None:
            args["checkpoint_id"] = checkpoint_id
        return self.call_tool("swarm", args)

    def list_checkpoints(self) -> Dict[str, Any]:
        return self.call_tool("swarm", {"action": "checkpoint", "op": "list"})

    def get_checkpoint(self, checkpoint_id: str) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "checkpoint", "op": "get", "checkpoint_id": checkpoint_id},
        )

    def restore_checkpoint(
        self,
        checkpoint_id: str,
        *,
        restore_git: bool = True,
        restore_main: bool = False,
        safety_backup: bool = True,
        post_notice: bool = True,
    ) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {
                "action": "checkpoint",
                "op": "restore",
                "checkpoint_id": checkpoint_id,
                "restore_git": bool(restore_git),
                "restore_main": bool(restore_main),
                "safety_backup": bool(safety_backup),
                "post_notice": bool(post_notice),
            },
        )

    def delete_checkpoint(self, checkpoint_id: str) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "checkpoint", "op": "delete", "checkpoint_id": checkpoint_id},
        )

    # ------------------------------------------------------------------
    # Event webhooks & shell lifecycle hooks
    # ------------------------------------------------------------------

    def add_hook(
        self,
        *,
        events: Union[str, Sequence[str]],
        kind: str,
        target: str,
        hook_id: Optional[str] = None,
        secret: str = "",
        enabled: bool = True,
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        events_list = (
            [p.strip() for p in events.split(",") if p.strip()]
            if isinstance(events, str)
            else [str(e).strip() for e in events if str(e).strip()]
        )
        args: Dict[str, Any] = {
            "action": "hook",
            "op": "add",
            "events": events_list,
            "kind": kind,
            "target": target,
            "secret": secret,
            "enabled": bool(enabled),
            "timeout": float(timeout),
        }
        if hook_id is not None:
            args["hook_id"] = hook_id
        return self.call_tool("swarm", args)

    def list_hooks(self, *, event: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {"action": "hook", "op": "list"}
        if event is not None:
            args["event"] = event
        return self.call_tool("swarm", args)

    def get_hook(self, hook_id: str) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "hook", "op": "get", "hook_id": hook_id},
        )

    def update_hook(self, hook_id: str, **fields: Any) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "hook",
            "op": "update",
            "hook_id": hook_id,
        }
        for k, v in fields.items():
            if v is not None:
                args[k] = v
        return self.call_tool("swarm", args)

    def delete_hook(self, hook_id: str) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "hook", "op": "delete", "hook_id": hook_id},
        )

    def test_hook(
        self,
        hook_id: Optional[str] = None,
        *,
        event: str = "on_done",
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "hook",
            "op": "test",
            "event": event,
        }
        if hook_id is not None:
            args["hook_id"] = hook_id
        return self.call_tool("swarm", args)

    def hook_deliveries(
        self,
        hook_id: Optional[str] = None,
        *,
        limit: int = 50,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "hook",
            "op": "deliveries",
            "limit": int(limit),
        }
        if hook_id is not None:
            args["hook_id"] = hook_id
        return self.call_tool("swarm", args)

    # ------------------------------------------------------------------
    # Versioned shared knowledge base & pinned agent memory vault
    # ------------------------------------------------------------------

    def set_memory(
        self,
        key: str,
        value: str,
        *,
        namespace: str = "global",
        tags: Optional[Sequence[str]] = None,
        pinned: Optional[bool] = None,
        source_seq: Optional[int] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "memory",
            "op": "set",
            "key": key,
            "value": str(value),
            "namespace": namespace,
        }
        if tags is not None:
            args["tags"] = list(tags)
        if pinned is not None:
            args["pinned"] = bool(pinned)
        if source_seq is not None:
            args["source_seq"] = int(source_seq)
        return self.call_tool("swarm", args)

    def get_memory(
        self,
        key: str,
        *,
        namespace: str = "global",
    ) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "memory", "op": "get", "key": key, "namespace": namespace},
        )

    def list_memory(
        self,
        *,
        namespace: Optional[str] = None,
        pinned_only: bool = False,
        tag: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "memory",
            "op": "list",
            "pinned": bool(pinned_only),
            "limit": int(limit),
        }
        if namespace is not None:
            args["namespace"] = namespace
        if tag is not None:
            args["tag"] = tag
        return self.call_tool("swarm", args)

    def search_memory(
        self,
        query: str,
        *,
        namespace: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "action": "memory",
            "op": "search",
            "query": query,
            "limit": int(limit),
        }
        if namespace is not None:
            args["namespace"] = namespace
        return self.call_tool("swarm", args)

    def delete_memory(
        self,
        key: str,
        *,
        namespace: str = "global",
    ) -> Dict[str, Any]:
        return self.call_tool(
            "swarm",
            {"action": "memory", "op": "delete", "key": key, "namespace": namespace},
        )
