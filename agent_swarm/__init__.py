from __future__ import annotations

from typing import Any

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ChannelRecord",
    "MCPServer",
    "MemberRecord",
    "MessageRecord",
    "SwarmPermissionError",
    "SwarmRunner",
    "SwarmStore",
    "SwarmToolHandler",
    "SwarmWebServer",
    "TOOL_SCHEMAS",
    "WorkspaceManager",
    "ensure_runner_daemon",
    "ensure_web_daemon",
    "parse_mentions",
    "resolve_db_path",
    "validate_member_name",
]


def __getattr__(name: str) -> Any:
    if name in (
        "ChannelRecord",
        "MemberRecord",
        "MessageRecord",
        "parse_mentions",
        "resolve_db_path",
        "validate_member_name",
    ):
        from agent_swarm import protocol

        return getattr(protocol, name)
    if name == "SwarmStore":
        from agent_swarm.store import SwarmStore

        return SwarmStore
    if name in ("SwarmPermissionError", "SwarmToolHandler", "TOOL_SCHEMAS"):
        from agent_swarm import tools

        return getattr(tools, name)
    if name == "MCPServer":
        from agent_swarm.mcp_server import MCPServer

        return MCPServer
    if name == "WorkspaceManager":
        from agent_swarm.workspaces import WorkspaceManager

        return WorkspaceManager
    if name in ("SwarmRunner", "ensure_runner_daemon"):
        from agent_swarm import runner

        return getattr(runner, name)
    if name in ("SwarmWebServer", "ensure_web_daemon"):
        from agent_swarm import web_server

        return getattr(web_server, name)
    raise AttributeError(f"module 'agent_swarm' has no attribute {name!r}")
