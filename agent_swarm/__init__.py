from __future__ import annotations

from typing import Any

__version__ = "1.5.0"

__all__ = [
    "__version__",
    "AdapterResult",
    "BaseAdapter",
    "ChannelRecord",
    "CoordinatorSupervisor",
    "HookRecord",
    "MCP_RESOURCES",
    "MCPServer",
    "MemberRecord",
    "MemoryRecord",
    "MessageRecord",
    "OpenCodeAdapter",
    "PRESETS",
    "PythonCallableAdapter",
    "PythonWorkerContext",
    "SwarmClient",
    "SwarmPermissionError",
    "SwarmRPCError",
    "SwarmRunner",
    "SwarmStore",
    "SwarmToolHandler",
    "SwarmWebServer",
    "TOOL_SCHEMAS",
    "TaskRecord",
    "VALID_ACTIONS",
    "VALID_AUTH_OPS",
    "VALID_CHANNEL_OPS",
    "VALID_CHECKPOINT_OPS",
    "VALID_CONFIG_OPS",
    "VALID_DRIVERS",
    "VALID_HOOK_EVENTS",
    "VALID_HOOK_KINDS",
    "VALID_HOOK_OPS",
    "VALID_MEMORY_OPS",
    "VALID_TASK_OPS",
    "VALID_TASK_STATUSES",
    "VALID_WORKSPACES",
    "WorkspaceManager",
    "audit_owned_paths",
    "build_gui_safe_path",
    "clear_python_workers",
    "discover_swarms",
    "dump_swarm_config_toml",
    "ensure_runner_daemon",
    "ensure_web_daemon",
    "export_swarm_report",
    "fire_lifecycle_hooks",
    "get_adapter",
    "get_python_worker",
    "interrupt_member_process",
    "list_available_drivers",
    "list_registered_swarms",
    "load_swarm_config",
    "match_owned_path",
    "parse_mentions",
    "parse_screenshots",
    "parse_simple_toml",
    "parse_swarm_config_text",
    "read_worker_log",
    "register_python_worker",
    "register_swarm_instance",
    "render_swarm_config_template",
    "render_tui_snapshot",
    "resolve_db_path",
    "resolve_registry_path",
    "run_curses_tui",
    "run_environment_diagnostics",
    "send_desktop_notification",
    "unregister_python_worker",
    "validate_channel_name",
    "validate_checkpoint_id",
    "validate_hook_id",
    "validate_member_name",
    "validate_memory_key",
    "validate_memory_namespace",
    "validate_task_id",
]


def __getattr__(name: str) -> Any:
    if name in (
        "ChannelRecord",
        "HookRecord",
        "MemberRecord",
        "MemoryRecord",
        "MessageRecord",
        "TaskRecord",
        "VALID_HOOK_EVENTS",
        "VALID_HOOK_KINDS",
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
        "validate_channel_name",
        "validate_checkpoint_id",
        "validate_hook_id",
        "validate_member_name",
        "validate_memory_key",
        "validate_memory_namespace",
        "validate_task_id",
    ):
        from agent_swarm import protocol

        return getattr(protocol, name)
    if name == "SwarmStore":
        from agent_swarm.store import SwarmStore

        return SwarmStore
    if name in (
        "PRESETS",
        "SwarmPermissionError",
        "SwarmToolHandler",
        "TOOL_SCHEMAS",
        "VALID_ACTIONS",
        "VALID_AUTH_OPS",
        "VALID_CHANNEL_OPS",
        "VALID_CHECKPOINT_OPS",
        "VALID_CONFIG_OPS",
        "VALID_DRIVERS",
        "VALID_HOOK_OPS",
        "VALID_MEMORY_OPS",
        "VALID_TASK_OPS",
        "VALID_WORKSPACES",
    ):
        from agent_swarm import tools

        return getattr(tools, name)
    if name in ("MCP_RESOURCES", "MCPServer"):
        from agent_swarm import mcp_server

        return getattr(mcp_server, name)
    if name in ("render_tui_snapshot", "run_curses_tui"):
        from agent_swarm import tui

        return getattr(tui, name)
    if name == "WorkspaceManager":
        from agent_swarm.workspaces import WorkspaceManager

        return WorkspaceManager
    if name in ("SwarmClient", "SwarmRPCError"):
        from agent_swarm import sdk

        return getattr(sdk, name)
    if name in (
        "AdapterResult",
        "BaseAdapter",
        "OpenCodeAdapter",
        "PythonCallableAdapter",
        "PythonWorkerContext",
        "build_gui_safe_path",
        "clear_python_workers",
        "get_adapter",
        "get_python_worker",
        "list_available_drivers",
        "register_python_worker",
        "unregister_python_worker",
    ):
        from agent_swarm import adapters

        return getattr(adapters, name)
    if name in (
        "CoordinatorSupervisor",
        "SwarmRunner",
        "discover_swarms",
        "ensure_runner_daemon",
        "export_swarm_report",
        "fire_lifecycle_hooks",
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
