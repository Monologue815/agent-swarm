from __future__ import annotations

import os
import re
import socket
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Union

if TYPE_CHECKING:
    from agent_swarm.store import SwarmStore


class SwarmPermissionError(PermissionError, ValueError):
    """Raised when a swarm caller lacks ownership/role permission for an action."""


VALID_ACTIONS = (
    "status",
    "models",
    "add",
    "join",
    "leave",
    "merge",
    "model",
    "kill",
    "title",
    "channel",
    "plan",
)

VALID_DRIVERS = ("codex", "claude", "gemini", "command", "mock", "external")
VALID_WORKSPACES = ("inherit", "worktree", "branch")
VALID_CHANNEL_OPS = ("create", "list", "subscribe", "unsubscribe", "archive")


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "swarm",
        "description": (
            "Manage the multi-agent swarm roster, workspaces, channels, title, and plan. "
            "Actions: 'status' lists roster, channels, board head, and dashboard URL; "
            "'models' lists available CLI agent drivers and configured models; "
            "'add' spawns one or more headless CLI workers (single, homogeneous n>1, or sharded tasks) "
            "and posts their brief as an @mention on the shared board; "
            "'join' registers an external terminal agent on the shared board; "
            "'leave' marks an external member stopped; "
            "'merge' merges a worker's isolated git worktree/branch into the main repository; "
            "'model' switches a member's model while preserving its conversation/history; "
            "'kill' permanently stops a worker (or numbered group) and cleans up its isolated workspace; "
            "'title' gets or sets the swarm title; "
            "'channel' creates, lists, subscribes, unsubscribes, or archives board channels; "
            "'plan' sets or reads the structured swarm overview plan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(VALID_ACTIONS),
                    "description": (
                        "Operation to run: status, models, add, join, leave, merge, "
                        "model, kill, title, channel, or plan."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": (
                        "Roster name of the worker (lowercase [a-z0-9][a-z0-9_-]{0,23}), "
                        "base prefix when n>1 or tasks is set, or 'all' when switching models."
                    ),
                },
                "brief": {
                    "type": "string",
                    "description": (
                        "Assignment brief for 'add' (posted publicly as '@<name> <brief>') "
                        "or optional join announcement for 'join'."
                    ),
                },
                "driver": {
                    "type": "string",
                    "enum": list(VALID_DRIVERS),
                    "description": (
                        "CLI driver for 'add' or 'join': codex, claude, gemini, command, mock, or external. "
                        "Defaults to SWARM_DEFAULT_DRIVER or 'codex' (or 'external' for join)."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "Model identifier to pin or switch the worker to (for 'add', 'join', or 'model').",
                },
                "workspace": {
                    "type": "string",
                    "enum": list(VALID_WORKSPACES),
                    "description": (
                        "Workspace isolation mode for 'add': 'inherit' shares the main repository, "
                        "'worktree' creates an isolated git worktree on branch swarm/<name>, "
                        "'branch' creates a local git clone on branch swarm/<name>."
                    ),
                },
                "n": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Number of homogeneous copies to spawn (<name>-1 .. <name>-<n>) for 'add'.",
                },
                "tasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Per-worker task slices for sharded 'add' (<name>-1 .. <name>-<k>), "
                        "each combined with the shared 'brief'."
                    ),
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Channels to subscribe the member to on 'add' or 'join'.",
                },
                "channel": {
                    "type": "string",
                    "description": "Channel name for 'channel' operations (or single channel on 'add'/'join').",
                },
                "op": {
                    "type": "string",
                    "enum": list(VALID_CHANNEL_OPS),
                    "description": "Channel sub-operation when action='channel': create, list, subscribe, unsubscribe, or archive.",
                },
                "member": {
                    "type": "string",
                    "description": "Target member name for channel subscribe/unsubscribe (defaults to caller).",
                },
                "topic": {
                    "type": "string",
                    "description": "Topic description when creating a channel (action='channel', op='create').",
                },
                "title": {
                    "type": "string",
                    "description": "Swarm title for action='title'.",
                },
                "plan": {
                    "type": "object",
                    "description": (
                        "Structured swarm plan overview object (e.g. {'goal': {...}, 'tasks': [...], 'threads': [...]}) "
                        "for action='plan'. Omit to read the current plan."
                    ),
                },
                "all": {
                    "type": "boolean",
                    "description": "Include all driver entries on action='models'.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "post_message",
        "description": (
            "Post a message to the shared swarm board. Messages are tagged with the caller's identity "
            "and wake sleeping agents explicitly named via @name, @group, @all, or @#channel. "
            "Prefix final completion reports with '[done]' after the target @mention."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Message text to post on the board.",
                },
                "channel": {
                    "type": "string",
                    "default": "main",
                    "description": "Target channel name (defaults to 'main').",
                },
                "sender": {
                    "type": "string",
                    "description": (
                        "Optional sender override; defaults to caller identity from SWARM_AGENT_NAME or 'coordinator'."
                    ),
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "read_board",
        "description": (
            "Read messages from the shared swarm board, oldest first. Pass the highest sequence number "
            "already seen as 'since' to fetch only newer posts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Return messages strictly after this sequence number (default 0).",
                },
                "channel": {
                    "type": "string",
                    "description": (
                        "Optional channel filter: '*' for all channels, a channel name for one channel, "
                        "or omit for 'main' plus caller's subscribed channels and cross-channel @mentions."
                    ),
                },
                "mentions_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, return only messages that mention/wake the caller.",
                },
                "limit": {
                    "type": "integer",
                    "default": 200,
                    "minimum": 1,
                    "description": "Maximum number of messages to return (default 200).",
                },
            },
        },
    },
    {
        "name": "swarm_wait",
        "description": (
            "Sleep until a new board message arrives after sequence number 'since' (or until 'timeout' elapses). "
            "Pass the highest sequence number you have already read as 'since' so messages posted while you worked "
            "wake you immediately instead of being slept through."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Wake for messages with seq > since (default 0).",
                },
                "mentions_only": {
                    "type": "boolean",
                    "default": True,
                    "description": (
                        "Wake only for messages mentioning @caller, caller's group prefix, @all, "
                        "or a subscribed @#channel (true by default). Set false to wake on any post."
                    ),
                },
                "channel": {
                    "type": "string",
                    "description": "Optional channel filter ('*' for all channels, or a channel name).",
                },
                "timeout": {
                    "type": "number",
                    "default": 120,
                    "minimum": 0,
                    "description": "Maximum seconds to wait before returning an empty timeout result (default 120).",
                },
            },
        },
    },
]


def _env_flag_disabled(var_name: str) -> bool:
    val = os.environ.get(var_name, "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _can_bind_loopback(host: str = "127.0.0.1") -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _infer_repo_root(db_path: Union[str, Path]) -> Path:
    resolved = Path(db_path).expanduser().resolve()
    if resolved.parent.name == ".swarm":
        return resolved.parent.parent
    return Path.cwd().resolve()


class SwarmToolHandler:
    """Unified tool dispatcher backing both the MCP server and the agent-swarm CLI."""

    def __init__(
        self,
        store: SwarmStore,
        repo_root: Optional[Union[str, Path]] = None,
        caller: Optional[str] = None,
        auto_daemon: bool = True,
        auto_web: bool = True,
    ) -> None:
        self.store = store
        self.repo_root = (
            Path(repo_root).expanduser().resolve()
            if repo_root is not None
            else _infer_repo_root(store.db_path)
        )
        resolved_caller = (caller or "").strip() or os.environ.get("SWARM_AGENT_NAME", "").strip()
        self.caller = resolved_caller or "coordinator"
        self.auto_daemon = bool(auto_daemon) and not _env_flag_disabled("SWARM_NO_DAEMON")
        self.auto_web = bool(auto_web) and not _env_flag_disabled("SWARM_NO_WEB")

    def handle_tool(
        self,
        tool_name: str,
        arguments: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        args = dict(arguments or {})
        if tool_name == "swarm":
            return self.handle_swarm(args)
        if tool_name == "post_message":
            return self.handle_post_message(args)
        if tool_name == "read_board":
            return self.handle_read_board(args)
        if tool_name == "swarm_wait":
            return self.handle_swarm_wait(args)
        raise ValueError(f"Unknown tool: {tool_name}")

    # ------------------------------------------------------------------
    # Background daemon helpers
    # ------------------------------------------------------------------

    def _has_spawn_members(self) -> bool:
        try:
            for member in self.store.list_members(include_killed=False):
                if getattr(member, "mode", "spawn") == "spawn":
                    return True
        except Exception:
            return False
        return False

    def _ensure_runner_only(self) -> Optional[int]:
        if not self.auto_daemon:
            return self._read_alive_pid("runner_pid")
        try:
            from agent_swarm.runner import ensure_runner_daemon

            return ensure_runner_daemon(self.store.db_path, self.repo_root)
        except Exception as exc:
            print(f"[agent-swarm] runner daemon unavailable: {exc}", file=sys.stderr)
            return None

    def _read_alive_pid(self, meta_key: str) -> Optional[int]:
        raw = self.store.get_meta(meta_key)
        if not raw:
            return None
        try:
            pid = int(raw)
            os.kill(pid, 0)
            return pid
        except (ValueError, OSError):
            return None

    def _ensure_services(self) -> dict[str, Any]:
        runner_pid: Optional[int] = None
        if self.auto_daemon:
            runner_pid = self._ensure_runner_only()
        else:
            runner_pid = self._read_alive_pid("runner_pid")

        web_url: Optional[str] = None
        if self.auto_web:
            existing_url = self.store.get_meta("web_url")
            if existing_url and self._read_alive_pid("web_pid") is not None:
                web_url = existing_url
            elif _can_bind_loopback():
                try:
                    from agent_swarm.web_server import ensure_web_daemon

                    web_url = ensure_web_daemon(self.store.db_path)
                except Exception as exc:
                    print(f"[agent-swarm] web dashboard unavailable: {exc}", file=sys.stderr)
                    web_url = self.store.get_meta("web_url") or None
        else:
            existing_url = self.store.get_meta("web_url")
            if existing_url and self._read_alive_pid("web_pid") is not None:
                web_url = existing_url

        if web_url == "":
            web_url = None
        open_board = web_url or f"agent-swarm watch --db {self.store.db_path}"
        return {
            "runner_pid": runner_pid,
            "web_url": web_url,
            "open_board": open_board,
        }

    # ------------------------------------------------------------------
    # Tool: swarm
    # ------------------------------------------------------------------

    def handle_swarm(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        if not action:
            raise ValueError("Missing required parameter 'action' for swarm tool")
        if action not in VALID_ACTIONS:
            raise ValueError(
                f"Invalid swarm action {action!r}; expected one of {', '.join(VALID_ACTIONS)}"
            )

        if action == "status":
            return self._action_status()
        if action == "models":
            return self._action_models()
        if action == "add":
            return self._action_add(args)
        if action == "join":
            return self._action_join(args)
        if action == "leave":
            return self._action_leave(args)
        if action == "kill":
            return self._action_kill(args)
        if action == "merge":
            return self._action_merge(args)
        if action == "model":
            return self._action_model(args)
        if action == "title":
            return self._action_title(args)
        if action == "channel":
            return self._action_channel(args)
        if action == "plan":
            return self._action_plan(args)
        raise ValueError(f"Unsupported swarm action: {action}")

    def _action_status(self) -> dict[str, Any]:
        svc = self._ensure_services()
        members = [m.to_dict() for m in self.store.list_members(include_killed=True)]
        channels = [c.to_dict() for c in self.store.list_channels(include_archived=False)]
        return {
            "ok": True,
            "action": "status",
            "title": self.store.get_title(),
            "db_path": str(self.store.db_path),
            "repo_root": str(self.repo_root),
            "caller": self.caller,
            "head_seq": self.store.head_seq(),
            "members": members,
            "channels": channels,
            "plan": self.store.get_plan(),
            "stall": self.store.detect_stall(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }

    def _default_driver(self) -> str:
        env_driver = os.environ.get("SWARM_DEFAULT_DRIVER", "").strip().lower()
        if env_driver in VALID_DRIVERS:
            return env_driver
        return "codex"

    def _action_models(self) -> dict[str, Any]:
        default_driver = self._default_driver()
        default_model = os.environ.get("SWARM_DEFAULT_MODEL", "").strip() or None
        drivers: list[dict[str, Any]]
        try:
            from agent_swarm.adapters import list_available_drivers

            drivers = list(list_available_drivers())
        except Exception:
            drivers = [
                {"driver": d, "available": d in ("mock", "command", "external")}
                for d in VALID_DRIVERS
            ]

        configured_members = [
            {
                "name": m.name,
                "driver": m.driver,
                "model": m.model,
                "mode": m.mode,
                "status": m.status,
            }
            for m in self.store.list_members(include_killed=False)
        ]
        return {
            "ok": True,
            "action": "models",
            "default_driver": default_driver,
            "default_model": default_model,
            "drivers": drivers,
            "configured_members": configured_members,
        }

    def _normalize_channels(self, args: dict[str, Any]) -> list[str]:
        result: list[str] = []
        raw_channels = args.get("channels")
        if isinstance(raw_channels, str):
            parts = [p.strip().lstrip("#") for p in raw_channels.split(",") if p.strip()]
            result.extend(parts)
        elif isinstance(raw_channels, (list, tuple)):
            for item in raw_channels:
                if item is not None:
                    cleaned = str(item).strip().lstrip("#")
                    if cleaned:
                        result.append(cleaned)
        single = args.get("channel")
        if single is not None:
            cleaned_single = str(single).strip().lstrip("#")
            if cleaned_single:
                result.append(cleaned_single)

        deduped: list[str] = []
        seen: set[str] = set()
        for ch in result:
            if ch not in seen:
                seen.add(ch)
                deduped.append(ch)
        return deduped

    def _ensure_channels_exist(self, channels: list[str]) -> None:
        if not channels:
            return
        existing = {c.name: c for c in self.store.list_channels(include_archived=True)}
        for ch in channels:
            if ch == "main":
                continue
            if ch not in existing:
                created = self.store.create_channel(ch, topic="", creator=self.caller)
                existing[ch] = created
            elif existing[ch].archived:
                raise ValueError(f"Channel '#{ch}' is archived")

    @staticmethod
    def _combine_task_brief(task_item: str, shared_brief: str) -> str:
        task_clean = task_item.strip()
        brief_clean = shared_brief.strip()
        if task_clean and brief_clean:
            return f"Assigned slice: {task_clean}\n\n{brief_clean}"
        if task_clean:
            return task_clean
        return brief_clean

    @staticmethod
    def _normalize_workspace(raw_workspace: Optional[str]) -> str:
        ws = (raw_workspace or "inherit").strip().lower()
        if ws == "share":
            ws = "worktree"
        if ws not in VALID_WORKSPACES:
            raise ValueError(
                f"Invalid workspace mode {ws!r}; expected one of {', '.join(VALID_WORKSPACES)}"
            )
        return ws

    def _action_add(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import validate_member_name

        base_name = str(args.get("name") or "").strip()
        if not base_name:
            raise ValueError("Parameter 'name' is required for swarm action='add'")

        brief = str(args.get("brief") or "")
        driver = str(args.get("driver") or "").strip().lower() or self._default_driver()
        if driver not in VALID_DRIVERS:
            raise ValueError(
                f"Invalid driver {driver!r}; expected one of {', '.join(VALID_DRIVERS)}"
            )
        mode = "external" if driver == "external" else "spawn"

        raw_model = args.get("model")
        model = (
            str(raw_model).strip()
            if raw_model is not None and str(raw_model).strip()
            else (os.environ.get("SWARM_DEFAULT_MODEL", "").strip() or None)
        )
        workspace = self._normalize_workspace(args.get("workspace"))
        channels = self._normalize_channels(args)

        raw_tasks = args.get("tasks")
        tasks: Optional[list[str]] = None
        if raw_tasks is not None:
            if not isinstance(raw_tasks, list) or not all(isinstance(t, str) for t in raw_tasks):
                raise ValueError("Parameter 'tasks' must be a list of strings")
            if len(raw_tasks) > 0:
                tasks = raw_tasks

        raw_n = args.get("n")
        n: Optional[int] = None
        if raw_n is not None:
            n = int(raw_n)
            if n < 1:
                raise ValueError("Parameter 'n' must be >= 1")

        if tasks is not None and n is not None and n != len(tasks):
            raise ValueError("Cannot specify both 'tasks' and a different 'n'")

        targets: list[tuple[str, str]] = []
        if tasks is not None:
            validate_member_name(base_name)
            for idx, task_slice in enumerate(tasks, start=1):
                worker_name = validate_member_name(f"{base_name}-{idx}")
                targets.append((worker_name, self._combine_task_brief(task_slice, brief)))
        elif n is not None and n > 1:
            validate_member_name(base_name)
            for idx in range(1, n + 1):
                worker_name = validate_member_name(f"{base_name}-{idx}")
                targets.append((worker_name, brief))
        else:
            worker_name = validate_member_name(base_name)
            targets.append((worker_name, brief))

        for target_name, _ in targets:
            if self.store.get_member(target_name) is not None:
                raise ValueError(
                    f"Member {target_name!r} already exists (killed names cannot be reused)"
                )

        self._ensure_channels_exist(channels)
        added_by = self.caller

        wm = None
        if workspace in ("worktree", "branch"):
            from agent_swarm.workspaces import WorkspaceManager

            wm = WorkspaceManager(self.repo_root)

        created_members = []
        for target_name, target_brief in targets:
            if wm is not None:
                workspace_path, branch_name = wm.prepare(target_name, mode=workspace)
            else:
                workspace_path, branch_name = str(self.repo_root), None

            try:
                member = self.store.add_member(
                    target_name,
                    brief=target_brief,
                    mode=mode,
                    driver=driver,
                    model=model,
                    workspace_mode=workspace,
                    workspace_path=workspace_path,
                    branch_name=branch_name,
                    channels=channels or None,
                    added_by=added_by,
                )
            except Exception:
                if wm is not None:
                    try:
                        wm.cleanup(target_name, workspace, workspace_path, branch_name)
                    except Exception:
                        pass
                raise
            created_members.append(member)

        svc = self._ensure_services()
        added_dicts = [m.to_dict() for m in created_members]
        resp: dict[str, Any] = {
            "ok": True,
            "action": "add",
            "added": added_dicts,
            "members": added_dicts,
            "count": len(added_dicts),
            "head_seq": self.store.head_seq(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }
        if len(added_dicts) == 1:
            resp["member"] = added_dicts[0]
        return resp

    def _action_join(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import validate_member_name

        raw_name = str(args.get("name") or "").strip()
        if not raw_name:
            raise ValueError("Parameter 'name' is required for swarm action='join'")
        name = validate_member_name(raw_name)

        driver = str(args.get("driver") or "external").strip().lower()
        if driver not in VALID_DRIVERS:
            raise ValueError(
                f"Invalid driver {driver!r}; expected one of {', '.join(VALID_DRIVERS)}"
            )
        raw_model = args.get("model")
        model = str(raw_model).strip() if raw_model is not None and str(raw_model).strip() else None
        brief = str(args.get("brief") or "")
        workspace = self._normalize_workspace(args.get("workspace"))
        channels = self._normalize_channels(args)
        self._ensure_channels_exist(channels)

        branch_name: Optional[str] = None
        if workspace in ("worktree", "branch"):
            from agent_swarm.workspaces import WorkspaceManager

            wm = WorkspaceManager(self.repo_root)
            workspace_path, branch_name = wm.prepare(name, mode=workspace)
        else:
            workspace_path = str(args.get("workspace_path") or self.repo_root)

        member = self.store.join_member(
            name,
            driver=driver,
            model=model,
            workspace_path=workspace_path,
            channels=channels or None,
            brief=brief,
        )
        if workspace in ("worktree", "branch"):
            member = self.store.update_member(
                name,
                workspace_mode=workspace,
                workspace_path=workspace_path,
                branch_name=branch_name,
            )

        svc = self._ensure_services()
        return {
            "ok": True,
            "action": "join",
            "member": member.to_dict(),
            "head_seq": self.store.head_seq(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }

    def _is_privileged_caller(self) -> bool:
        return self.caller in ("coordinator", "human")

    def _action_leave(self, args: dict[str, Any]) -> dict[str, Any]:
        default_name = "" if self._is_privileged_caller() else self.caller
        name = str(args.get("name") or default_name).strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='leave'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")
        if member.status == "killed":
            raise ValueError(f"Member {name!r} is already killed")
        if (
            not self._is_privileged_caller()
            and self.caller != member.name
            and member.added_by != self.caller
        ):
            raise SwarmPermissionError(
                f"Caller {self.caller!r} cannot stop member {name!r} (added by {member.added_by!r})"
            )

        updated = self.store.update_member(name, status="stopped")
        return {
            "ok": True,
            "action": "leave",
            "member": updated.to_dict(),
        }

    def _action_kill(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='kill'")

        exact = self.store.get_member(name)
        if exact is not None:
            if not self._is_privileged_caller() and exact.added_by != self.caller:
                raise SwarmPermissionError(
                    f"Caller {self.caller!r} can only kill helpers it added "
                    f"({exact.name!r} was added by {exact.added_by!r})"
                )
        else:
            group_pattern = re.compile(rf"^{re.escape(name)}-\d+$")
            group_matches = [
                m
                for m in self.store.list_members(include_killed=False)
                if group_pattern.match(m.name)
            ]
            if not self._is_privileged_caller():
                for m in group_matches:
                    if m.added_by != self.caller:
                        raise SwarmPermissionError(
                            f"Caller {self.caller!r} can only kill helpers it added "
                            f"({m.name!r} was added by {m.added_by!r})"
                        )

        killed_members = self.store.kill_member(name)

        cleanup_warnings: list[str] = []
        needs_cleanup = [
            m
            for m in killed_members
            if m.workspace_mode in ("worktree", "branch") and m.workspace_path
        ]
        if needs_cleanup:
            try:
                from agent_swarm.workspaces import WorkspaceManager

                wm = WorkspaceManager(self.repo_root)
                for m in needs_cleanup:
                    try:
                        wm.cleanup(m.name, m.workspace_mode, m.workspace_path or "", m.branch_name)
                    except Exception as exc:
                        cleanup_warnings.append(f"{m.name}: {exc}")
            except Exception as exc:
                cleanup_warnings.append(str(exc))

        killed_dicts = [m.to_dict() for m in killed_members]
        resp: dict[str, Any] = {
            "ok": True,
            "action": "kill",
            "killed": killed_dicts,
            "members": killed_dicts,
            "count": len(killed_dicts),
        }
        if cleanup_warnings:
            resp["cleanup_warnings"] = cleanup_warnings
        return resp

    def _action_merge(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='merge'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")
        if (
            not self._is_privileged_caller()
            and member.added_by != self.caller
            and self.caller != member.name
        ):
            raise SwarmPermissionError(
                f"Caller {self.caller!r} cannot merge workspace of {name!r}"
            )
        if member.workspace_mode == "inherit" and not member.branch_name:
            raise ValueError(
                f"Member {name!r} uses workspace='inherit' and has no isolated branch to merge"
            )

        from agent_swarm.workspaces import WorkspaceManager

        wm = WorkspaceManager(self.repo_root)
        merge_result = wm.merge_workspace(
            member.name,
            member.branch_name,
            member.workspace_path,
        )
        return {
            "ok": bool(merge_result.get("ok", False)),
            "action": "merge",
            "member": member.name,
            "branch": member.branch_name,
            "summary": merge_result.get("summary", ""),
            "commit": merge_result.get("commit"),
        }

    def _action_model(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("name") or self.caller).strip()
        raw_model = args.get("model")
        resolved_model: Optional[str] = (
            str(raw_model).strip() if raw_model is not None and str(raw_model).strip() else None
        )
        if resolved_model is None and not self._is_privileged_caller():
            caller_rec = self.store.get_member(self.caller)
            if caller_rec is not None and caller_rec.model:
                resolved_model = caller_rec.model

        if target == "coordinator" and self.store.get_member("coordinator") is None:
            if not self._is_privileged_caller():
                raise SwarmPermissionError("Only coordinator can switch coordinator's model")
            self.store.set_meta("coordinator_model", resolved_model or "")
            return {
                "ok": True,
                "action": "model",
                "model": resolved_model,
                "updated": [{"name": "coordinator", "model": resolved_model}],
            }

        candidates = []
        if target == "all":
            for m in self.store.list_members(include_killed=False):
                if self._is_privileged_caller() or m.added_by == self.caller:
                    candidates.append(m)
        else:
            exact = self.store.get_member(target)
            if exact is not None:
                if exact.status == "killed":
                    raise ValueError(f"Cannot switch model of killed member {target!r}")
                if (
                    not self._is_privileged_caller()
                    and self.caller != exact.name
                    and exact.added_by != self.caller
                ):
                    raise SwarmPermissionError(
                        f"Caller {self.caller!r} cannot switch model of {exact.name!r}"
                    )
                candidates.append(exact)
            else:
                group_pattern = re.compile(rf"^{re.escape(target)}-\d+$")
                group_matches = [
                    m
                    for m in self.store.list_members(include_killed=False)
                    if group_pattern.match(m.name)
                ]
                if not group_matches:
                    raise ValueError(f"Unknown member or group: {target}")
                for m in group_matches:
                    if not self._is_privileged_caller() and m.added_by != self.caller:
                        raise SwarmPermissionError(
                            f"Caller {self.caller!r} cannot switch model of {m.name!r}"
                        )
                candidates.extend(group_matches)

        updated = [
            self.store.update_member(m.name, model=resolved_model).to_dict() for m in candidates
        ]
        return {
            "ok": True,
            "action": "model",
            "model": resolved_model,
            "updated": updated,
            "count": len(updated),
        }

    def _action_title(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_title = args.get("title")
        if raw_title is None:
            return {
                "ok": True,
                "action": "title",
                "title": self.store.get_title(),
            }
        if not self._is_privileged_caller():
            raise SwarmPermissionError("Only coordinator can set the swarm title")
        title_str = str(raw_title).strip()
        self.store.set_title(title_str)
        return {
            "ok": True,
            "action": "title",
            "title": self.store.get_title(),
        }

    def _action_channel(self, args: dict[str, Any]) -> dict[str, Any]:
        op = str(args.get("op") or "list").strip().lower()
        if op not in VALID_CHANNEL_OPS:
            raise ValueError(
                f"Invalid channel op {op!r}; expected one of {', '.join(VALID_CHANNEL_OPS)}"
            )

        if op == "list":
            include_archived = bool(args.get("include_archived", True))
            channels = [
                c.to_dict() for c in self.store.list_channels(include_archived=include_archived)
            ]
            return {
                "ok": True,
                "action": "channel",
                "op": "list",
                "channels": channels,
            }

        raw_channel = args.get("channel")
        raw_name = args.get("name")
        raw_member = args.get("member")

        if op in ("subscribe", "unsubscribe"):
            if raw_channel and raw_name and not raw_member:
                ch_name = str(raw_channel).strip().lstrip("#")
                target_member = str(raw_name).strip()
            else:
                ch_name = str(raw_channel or raw_name or "").strip().lstrip("#")
                target_member = str(raw_member or self.caller).strip()
            if not ch_name:
                raise ValueError(f"Channel name is required for channel op={op!r}")
            if op == "subscribe":
                self.store.subscribe(ch_name, target_member)
            else:
                self.store.unsubscribe(ch_name, target_member)
            return {
                "ok": True,
                "action": "channel",
                "op": op,
                "channel": ch_name,
                "member": target_member,
            }

        ch_name = str(raw_channel or raw_name or "").strip().lstrip("#")
        if not ch_name:
            raise ValueError(f"Channel name is required for channel op={op!r}")

        if op == "create":
            topic = str(args.get("topic") or "")
            record = self.store.create_channel(ch_name, topic=topic, creator=self.caller)
            if raw_member:
                self.store.subscribe(ch_name, str(raw_member).strip())
                for c in self.store.list_channels(include_archived=True):
                    if c.name == ch_name:
                        record = c
                        break
            return {
                "ok": True,
                "action": "channel",
                "op": "create",
                "channel": record.to_dict(),
            }

        if op == "archive":
            self.store.archive_channel(ch_name)
            return {
                "ok": True,
                "action": "channel",
                "op": "archive",
                "channel": ch_name,
            }

        raise ValueError(f"Unsupported channel op: {op}")

    def _action_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        plan_obj = args.get("plan")
        if plan_obj is not None:
            if not isinstance(plan_obj, dict):
                raise ValueError("Parameter 'plan' must be a JSON object")
            self.store.set_plan(plan_obj)
        return {
            "ok": True,
            "action": "plan",
            "plan": self.store.get_plan(),
        }

    # ------------------------------------------------------------------
    # Tool: post_message
    # ------------------------------------------------------------------

    def handle_post_message(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_text = args.get("text")
        if raw_text is None or not str(raw_text).strip():
            raise ValueError("Parameter 'text' is required and cannot be empty")
        text = str(raw_text)
        channel = str(args.get("channel") or "main").strip().lstrip("#") or "main"
        sender = str(args.get("sender") or "").strip() or self.caller

        msg = self.store.post_message(sender=sender, text=text, channel=channel)

        if self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()

        return {
            "ok": True,
            "seq": msg.seq,
            "message": msg.to_dict(),
            "head_seq": self.store.head_seq(),
        }

    # ------------------------------------------------------------------
    # Tool: read_board
    # ------------------------------------------------------------------

    def _advance_external_cursor(self, viewer: str, max_seq: int) -> None:
        if max_seq <= 0:
            return
        member = self.store.get_member(viewer)
        if member is not None and member.mode == "external" and max_seq > member.last_seen_seq:
            self.store.update_member(viewer, last_seen_seq=max_seq)

    def handle_read_board(self, args: dict[str, Any]) -> dict[str, Any]:
        since = int(args.get("since", 0) or 0)
        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        mentions_only = bool(args.get("mentions_only", False))
        limit = int(args.get("limit", 200) or 200)
        viewer = str(args.get("viewer") or "").strip() or self.caller

        messages = self.store.read_messages(
            since=since,
            channel=channel,
            viewer=viewer,
            mentions_only=mentions_only,
            limit=limit,
        )
        if messages:
            self._advance_external_cursor(viewer, messages[-1].seq)
        head = self.store.head_seq()
        next_since = messages[-1].seq if messages else since
        return {
            "ok": True,
            "messages": [m.to_dict() for m in messages],
            "count": len(messages),
            "since": since,
            "next_since": next_since,
            "head_seq": head,
        }

    # ------------------------------------------------------------------
    # Tool: swarm_wait
    # ------------------------------------------------------------------

    def handle_swarm_wait(self, args: dict[str, Any]) -> dict[str, Any]:
        since = int(args.get("since", 0) or 0)
        mentions_only = (
            bool(args.get("mentions_only"))
            if "mentions_only" in args and args.get("mentions_only") is not None
            else True
        )
        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        raw_timeout = args.get("timeout", 120.0)
        timeout = float(120.0 if raw_timeout is None else raw_timeout)
        viewer = str(args.get("viewer") or "").strip() or self.caller

        if self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()

        messages = self.store.wait_for_messages(
            since=since,
            viewer=viewer,
            mentions_only=mentions_only,
            channel=channel,
            timeout=timeout,
        )
        if messages:
            self._advance_external_cursor(viewer, messages[-1].seq)
        head = self.store.head_seq()
        next_since = messages[-1].seq if messages else since
        return {
            "ok": True,
            "woke": len(messages) > 0,
            "timed_out": len(messages) == 0,
            "messages": [m.to_dict() for m in messages],
            "count": len(messages),
            "since": since,
            "next_since": next_since,
            "head_seq": head,
        }
