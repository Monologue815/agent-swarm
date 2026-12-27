from __future__ import annotations

from typing import Any

__version__ = "0.9.0"

__all__ = [
    "__version__",
    "ChannelRecord",
    "CoordinatorSupervisor",
    "MCPServer",
    "MemberRecord",
    "MessageRecord",
    "PRESETS",
    "SwarmPermissionError",
    "SwarmRunner",
    "SwarmStore",
    "SwarmToolHandler",
    "SwarmWebServer",
    "TOOL_SCHEMAS",
    "TaskRecord",
    "VALID_TASK_STATUSES",
    "WorkspaceManager",
    "audit_owned_paths",
    "build_gui_safe_path",
    "discover_swarms",
    "dump_swarm_config_toml",
    "ensure_runner_daemon",
    "ensure_web_daemon",
    "export_swarm_report",
    "interrupt_member_process",
    "list_registered_swarms",
    "load_swarm_config",
    "match_owned_path",
    "parse_mentions",
    "parse_screenshots",
    "parse_simple_toml",
    "parse_swarm_config_text",
    "read_worker_log",
    "register_swarm_instance",
    "render_swarm_config_template",
    "render_tui_snapshot",
    "resolve_db_path",
    "resolve_registry_path",
    "run_curses_tui",
    "run_environment_diagnostics",
    "send_desktop_notification",
    "validate_member_name",
    "validate_task_id",
]


def __getattr__(name: str) -> Any:
    if name in (
        "ChannelRecord",
        "MemberRecord",
        "MessageRecord",
        "TaskRecord",
        "VALID_TASK_STATUSES",
        "audit_owned_paths",
        "dump_swarm_config_toml",
        "list_registered_swarms",
        "load_swarm_config",
        "match_owned_path",
        "parse_mentions",
        "parse_screenshots",
        "parse_simple_toml",
        "parse_swarm_config_text",
        "register_swarm_instance",
        "render_swarm_config_template",
        "resolve_db_path",
        "resolve_registry_path",
        "validate_member_name",
        "validate_task_id",
    ):
        from agent_swarm import protocol

        return getattr(protocol, name)
    if name == "SwarmStore":
        from agent_swarm.store import SwarmStore

        return SwarmStore
    if name in ("PRESETS", "SwarmPermissionError", "SwarmToolHandler", "TOOL_SCHEMAS"):
        from agent_swarm import tools

        return getattr(tools, name)
    if name == "MCPServer":
        from agent_swarm.mcp_server import MCPServer

        return MCPServer
    if name in ("render_tui_snapshot", "run_curses_tui"):
        from agent_swarm import tui

        return getattr(tui, name)
    if name == "WorkspaceManager":
        from agent_swarm.workspaces import WorkspaceManager

        return WorkspaceManager
    if name == "build_gui_safe_path":
        from agent_swarm.adapters import build_gui_safe_path

        return build_gui_safe_path
    if name in (
        "CoordinatorSupervisor",
        "SwarmRunner",
        "discover_swarms",
        "ensure_runner_daemon",
        "export_swarm_report",
        "interrupt_member_process",
        "read_worker_log",
        "run_environment_diagnostics",
        "send_desktop_notification",
    ):
        from agent_swarm import runner

        return getattr(runner, name)
    if name in ("SwarmWebServer", "ensure_web_daemon"):
        from agent_swarm import web_server

        return getattr(web_server, name)
    raise AttributeError(f"module 'agent_swarm' has no attribute {name!r}")
