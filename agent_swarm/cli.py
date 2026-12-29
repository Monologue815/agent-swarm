from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from agent_swarm import __version__
from agent_swarm.mcp_server import MCPServer
from agent_swarm.tools import (
    PRESETS,
    VALID_AUTH_OPS,
    VALID_CHANNEL_OPS,
    VALID_CONFIG_OPS,
    VALID_DRIVERS,
    SwarmToolHandler,
)


def _home_dir() -> Path:
    env_home = os.environ.get("HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return Path.home().resolve()


def _package_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_launcher_command() -> tuple[str, list[str]]:
    pkg_root = _package_root()
    repo_bin = pkg_root / "bin" / "agent-swarm"
    if repo_bin.exists():
        return str(repo_bin.resolve()), ["mcp"]
    which_bin = shutil.which("agent-swarm")
    if which_bin:
        return which_bin, ["mcp"]
    return sys.executable, ["-m", "agent_swarm.mcp_server"]


def _resolve_gui_safe_path(extra_dirs: Optional[Sequence[Union[str, Path]]] = None) -> str:
    home = _home_dir()
    standard_dirs = [
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/local/bin",
        str(home / ".local" / "bin"),
        str(home / ".cargo" / "bin"),
        str(home / ".npm-global" / "bin"),
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    raw_path = ""
    try:
        from agent_swarm.adapters import build_gui_safe_path

        raw_path = build_gui_safe_path(extra_dirs=extra_dirs)
    except Exception:
        entries: list[str] = []
        if extra_dirs:
            entries.extend(str(p) for p in extra_dirs if str(p).strip())
        existing = os.environ.get("PATH", "")
        if existing:
            entries.extend(p for p in existing.split(os.pathsep) if p.strip())
        entries.extend(standard_dirs)
        deduped: list[str] = []
        seen: set[str] = set()
        for item in entries:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        raw_path = os.pathsep.join(deduped)

    parts = [p for p in raw_path.split(os.pathsep) if p.strip()]
    seen_parts = set(parts)
    for req_dir in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        if req_dir not in seen_parts:
            parts.append(req_dir)
            seen_parts.add(req_dir)
    return os.pathsep.join(parts)


# ----------------------------------------------------------------------
# Formatting helpers
# ----------------------------------------------------------------------


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            if len(cell) > widths[idx]:
                widths[idx] = len(cell)
    header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep_line = "  ".join("-" * widths[i] for i in range(len(headers)))
    body_lines = [
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) for row in rows
    ]
    return "\n".join([header_line, sep_line] + body_lines)


def _format_message_line(msg: dict[str, Any]) -> str:
    seq = msg.get("seq", "?")
    channel = msg.get("channel") or "main"
    sender = msg.get("sender") or "?"
    text = msg.get("text") or ""
    return f"#{seq} [{channel}] {sender}: {text}"


# ----------------------------------------------------------------------
# Daemon process helpers
# ----------------------------------------------------------------------


def _pid_is_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_pid(pid: int, timeout: float = 2.0) -> bool:
    if pid <= 1 or pid == os.getpid():
        return False
    if not _pid_is_alive(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    except OSError:
        return False

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_is_alive(pid):
            return True
        time.sleep(0.05)

    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


# ----------------------------------------------------------------------
# Config installer helpers (Codex TOML + Claude/Cursor/Generic JSON)
# ----------------------------------------------------------------------


def _is_target_toml_section(header_name: str, section_name: str) -> bool:
    cleaned = header_name.strip()
    candidates = (
        section_name,
        'mcp_servers."agent_swarm"',
        "mcp_servers.'agent_swarm'",
    )
    for base in candidates:
        if cleaned == base or cleaned.startswith(base + "."):
            return True
    return False


def _merge_toml_mcp_section(
    existing_text: str,
    section_name: str,
    command: str,
    args: list[str],
    env: Optional[dict[str, str]] = None,
    http_url: Optional[str] = None,
) -> str:
    if http_url:
        lines = [
            f"[{section_name}]",
            f"url = {json.dumps(http_url)}",
            'bearer_token_env_var = "SWARM_AUTH_TOKEN"',
        ]
    else:
        args_literal = "[" + ", ".join(json.dumps(a) for a in args) + "]"
        lines = [
            f"[{section_name}]",
            f"command = {json.dumps(command)}",
            f"args = {args_literal}",
        ]
        if env:
            lines.append("")
            lines.append(f"[{section_name}.env]")
            for k, v in env.items():
                key_str = k if re.match(r"^[A-Za-z0-9_-]+$", k) else json.dumps(k)
                lines.append(f"{key_str} = {json.dumps(str(v))}")
    new_block = "\n".join(lines) + "\n"

    if not existing_text.strip():
        return new_block

    section_re = re.compile(r"(?m)^\[([^\[\]\r\n]+)\]\s*$")
    matches = list(section_re.finditer(existing_text))
    if not matches:
        trimmed = existing_text.rstrip()
        return f"{trimmed}\n\n{new_block}"

    preamble = existing_text[: matches[0].start()]
    blocks: list[tuple[str, str]] = []
    for idx, match in enumerate(matches):
        header_name = match.group(1)
        end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(existing_text)
        blocks.append((header_name, existing_text[match.start() : end_pos]))

    out_chunks: list[str] = []
    if preamble.strip():
        out_chunks.append(preamble.rstrip() + "\n")

    inserted = False
    for header_name, block_text in blocks:
        if _is_target_toml_section(header_name, section_name):
            if not inserted:
                out_chunks.append(new_block.rstrip() + "\n")
                inserted = True
            # Skip duplicate or sub-sections like [mcp_servers.agent_swarm.env]
            continue
        out_chunks.append(block_text.rstrip() + "\n")

    if not inserted:
        out_chunks.append(new_block.rstrip() + "\n")

    return "\n".join(chunk.rstrip("\n") for chunk in out_chunks) + "\n"


INSTALL_TARGETS = (
    "codex",
    "claude",
    "cursor",
    "gemini",
    "windsurf",
    "opencode",
    "generic",
)


def _merge_json_mcp_config(
    existing_text: str,
    server_key: str,
    command: str,
    args: list[str],
    env: Optional[dict[str, str]] = None,
    http_url: Optional[str] = None,
    include_http_url_alias: bool = False,
) -> str:
    data: dict[str, Any] = {}
    if existing_text.strip():
        parsed = json.loads(existing_text)
        if isinstance(parsed, dict):
            data = parsed
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    if http_url:
        entry: dict[str, Any] = {
            "type": "http",
            "url": http_url,
        }
        if include_http_url_alias:
            entry["httpUrl"] = http_url
        servers[server_key] = entry
    else:
        entry = {
            "command": command,
            "args": args,
        }
        if env:
            entry["env"] = dict(env)
        servers[server_key] = entry
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _merge_opencode_mcp_config(
    existing_text: str,
    server_key: str,
    command: str,
    args: list[str],
    env: Optional[dict[str, str]] = None,
    http_url: Optional[str] = None,
) -> str:
    data: dict[str, Any] = {}
    if existing_text.strip():
        parsed = json.loads(existing_text)
        if isinstance(parsed, dict):
            data = parsed
    if "$schema" not in data:
        data["$schema"] = "https://opencode.ai/config.json"
    mcp_map = data.get("mcp")
    if not isinstance(mcp_map, dict):
        mcp_map = {}
        data["mcp"] = mcp_map
    if http_url:
        mcp_map[server_key] = {
            "type": "remote",
            "url": http_url,
            "enabled": True,
        }
    else:
        entry: dict[str, Any] = {
            "type": "local",
            "command": [command, *args],
            "enabled": True,
        }
        if env:
            entry["environment"] = dict(env)
        mcp_map[server_key] = entry
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _safe_read_existing_text(path: Path) -> str:
    try:
        if path.exists():
            return path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return ""


def _load_skill_source(rel_path: str, fallback_name: str, fallback_desc: str) -> str:
    src = _package_root() / rel_path
    if src.exists():
        return src.read_text(encoding="utf-8")
    return (
        f"---\nname: {fallback_name}\ndescription: {fallback_desc}\n---\n\n"
        f"# {fallback_name}\n\n"
        "Use `swarm`, `post_message`, `read_board`, and `swarm_wait` MCP tools "
        "(or `agent-swarm` shell CLI commands) to collaborate on the shared swarm board.\n"
    )


def _plan_install(
    target: str,
    scope: Optional[str],
    project_root: Path,
    http_url: Optional[str] = None,
) -> dict[str, Any]:
    home = _home_dir()
    cmd, cmd_args = _resolve_launcher_command()
    clean_http_url = str(http_url).strip() if http_url and str(http_url).strip() else None
    coord_skill = _load_skill_source(
        "skills/swarm-coordinator/SKILL.md",
        "swarm",
        "Multi-agent swarm coordinator playbook for MCP and CLI agents.",
    )
    worker_skill = _load_skill_source(
        "skills/swarm-worker/SKILL.md",
        "swarm-worker",
        "Multi-agent swarm worker and external terminal join playbook.",
    )

    pkg_bin = _package_root() / "bin"
    extra_dirs = [str(pkg_bin.resolve())] if pkg_bin.exists() else []
    gui_path = _resolve_gui_safe_path(extra_dirs=extra_dirs)
    gui_env = {
        "PATH": gui_path,
        "PYTHONUNBUFFERED": "1",
    }
    stdio_env = None if clean_http_url else gui_env

    if target == "codex":
        resolved_scope = scope or "user"
        if resolved_scope == "user":
            config_path = home / ".codex" / "config.toml"
            skills_bases = [
                home / ".codex" / "skills",
                home / ".agents" / "skills",
            ]
        else:
            config_path = project_root / ".codex" / "config.toml"
            skills_bases = [
                project_root / ".agents" / "skills",
                project_root / ".codex" / "skills",
            ]

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_toml_mcp_section(
            existing,
            "mcp_servers.agent_swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        snippet = _merge_toml_mcp_section(
            "",
            "mcp_servers.agent_swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        files: list[dict[str, Any]] = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
        ]
        for skills_base in skills_bases:
            files.append(
                {
                    "path": skills_base / "swarm" / "SKILL.md",
                    "content": coord_skill,
                    "kind": "skill",
                }
            )
            files.append(
                {
                    "path": skills_base / "swarm-worker" / "SKILL.md",
                    "content": worker_skill,
                    "kind": "skill",
                }
            )
        if clean_http_url:
            cli_hint: Optional[str] = (
                f"codex mcp add agent_swarm --url {shlex.quote(clean_http_url)} "
                "--bearer-token-env-var SWARM_AUTH_TOKEN"
            )
        else:
            cli_hint = f"codex mcp add agent_swarm -- {shlex.quote(cmd)} " + " ".join(
                shlex.quote(a) for a in cmd_args
            )
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": cli_hint,
            "files": files,
        }

    if target == "claude":
        resolved_scope = scope or "project"
        if resolved_scope == "user":
            config_path = home / ".claude.json"
            skills_base = home / ".claude" / "skills"
        else:
            config_path = project_root / ".mcp.json"
            skills_base = project_root / ".claude" / "skills"

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_json_mcp_config(
            existing,
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        snippet = _merge_json_mcp_config(
            "",
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        files = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
            {
                "path": skills_base / "swarm" / "SKILL.md",
                "content": coord_skill,
                "kind": "skill",
            },
            {
                "path": skills_base / "swarm-worker" / "SKILL.md",
                "content": worker_skill,
                "kind": "skill",
            },
        ]
        if clean_http_url:
            cli_hint = f"claude mcp add --transport http agent-swarm {shlex.quote(clean_http_url)}"
        else:
            cli_hint = f"claude mcp add agent-swarm -- {shlex.quote(cmd)} " + " ".join(
                shlex.quote(a) for a in cmd_args
            )
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": cli_hint,
            "files": files,
        }

    if target == "cursor":
        resolved_scope = scope or "project"
        base_dir = home if resolved_scope == "user" else project_root
        config_path = base_dir / ".cursor" / "mcp.json"
        skills_base = base_dir / ".cursor" / "skills"

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_json_mcp_config(
            existing,
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        snippet = _merge_json_mcp_config(
            "",
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        files = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
            {
                "path": skills_base / "swarm" / "SKILL.md",
                "content": coord_skill,
                "kind": "skill",
            },
            {
                "path": skills_base / "swarm-worker" / "SKILL.md",
                "content": worker_skill,
                "kind": "skill",
            },
        ]
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": None,
            "files": files,
        }

    if target == "gemini":
        resolved_scope = scope or "user"
        base_dir = home if resolved_scope == "user" else project_root
        config_path = base_dir / ".gemini" / "settings.json"
        skills_base = base_dir / ".gemini" / "skills"

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_json_mcp_config(
            existing,
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
            include_http_url_alias=True,
        )
        snippet = _merge_json_mcp_config(
            "",
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
            include_http_url_alias=True,
        )
        files = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
            {
                "path": skills_base / "swarm" / "SKILL.md",
                "content": coord_skill,
                "kind": "skill",
            },
            {
                "path": skills_base / "swarm-worker" / "SKILL.md",
                "content": worker_skill,
                "kind": "skill",
            },
        ]
        if clean_http_url:
            cli_hint = f"gemini mcp add --transport http agent-swarm {shlex.quote(clean_http_url)}"
        else:
            cli_hint = f"gemini mcp add agent-swarm {shlex.quote(cmd)} " + " ".join(
                shlex.quote(a) for a in cmd_args
            )
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": cli_hint,
            "files": files,
        }

    if target == "windsurf":
        resolved_scope = scope or "user"
        if resolved_scope == "user":
            config_path = home / ".codeium" / "windsurf" / "mcp_config.json"
            skills_base = home / ".codeium" / "windsurf" / "skills"
        else:
            config_path = project_root / ".windsurf" / "mcp.json"
            skills_base = project_root / ".windsurf" / "skills"

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_json_mcp_config(
            existing,
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        snippet = _merge_json_mcp_config(
            "",
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        files = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
            {
                "path": skills_base / "swarm" / "SKILL.md",
                "content": coord_skill,
                "kind": "skill",
            },
            {
                "path": skills_base / "swarm-worker" / "SKILL.md",
                "content": worker_skill,
                "kind": "skill",
            },
        ]
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": None,
            "files": files,
        }

    if target == "opencode":
        resolved_scope = scope or "user"
        if resolved_scope == "user":
            config_path = home / ".config" / "opencode" / "opencode.json"
            skills_base = home / ".agents" / "skills"
        else:
            config_path = project_root / "opencode.json"
            skills_base = project_root / ".agents" / "skills"

        existing = _safe_read_existing_text(config_path)
        merged_config = _merge_opencode_mcp_config(
            existing,
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        snippet = _merge_opencode_mcp_config(
            "",
            "agent-swarm",
            cmd,
            cmd_args,
            env=stdio_env,
            http_url=clean_http_url,
        )
        files = [
            {"path": config_path, "content": merged_config, "kind": "mcp_config"},
            {
                "path": skills_base / "swarm" / "SKILL.md",
                "content": coord_skill,
                "kind": "skill",
            },
            {
                "path": skills_base / "swarm-worker" / "SKILL.md",
                "content": worker_skill,
                "kind": "skill",
            },
        ]
        return {
            "target": target,
            "scope": resolved_scope,
            "command": cmd,
            "args": cmd_args,
            "http_url": clean_http_url,
            "snippet": snippet,
            "cli_hint": None,
            "files": files,
        }

    # generic
    resolved_scope = scope or "project"
    base_dir = home if resolved_scope == "user" else project_root
    config_path = base_dir / ".agents" / "mcp.json"
    skills_base = base_dir / ".agents" / "skills"

    existing = _safe_read_existing_text(config_path)
    merged_config = _merge_json_mcp_config(
        existing,
        "agent-swarm",
        cmd,
        cmd_args,
        env=stdio_env,
        http_url=clean_http_url,
    )
    snippet = _merge_json_mcp_config(
        "",
        "agent-swarm",
        cmd,
        cmd_args,
        env=stdio_env,
        http_url=clean_http_url,
    )
    files = [
        {"path": config_path, "content": merged_config, "kind": "mcp_config"},
        {
            "path": skills_base / "swarm" / "SKILL.md",
            "content": coord_skill,
            "kind": "skill",
        },
        {
            "path": skills_base / "swarm-worker" / "SKILL.md",
            "content": worker_skill,
            "kind": "skill",
        },
    ]
    return {
        "target": target,
        "scope": resolved_scope,
        "command": cmd,
        "args": cmd_args,
        "http_url": clean_http_url,
        "snippet": snippet,
        "cli_hint": None,
        "files": files,
    }


# ----------------------------------------------------------------------
# Argument parser construction
# ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-swarm",
        description="Universal multi-agent Swarm CLI & MCP server.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"agent-swarm {__version__}",
    )
    parser.add_argument("--db", default=None, help="Path to swarm SQLite database.")
    parser.add_argument("--repo", default=None, help="Repository root directory.")
    parser.add_argument(
        "--as",
        dest="caller",
        default=None,
        help="Agent identity (defaults to SWARM_AGENT_NAME or 'coordinator').",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=False,
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--no-daemon",
        action="store_true",
        default=False,
        help="Disable automatic background runner daemon startup.",
    )
    parser.add_argument(
        "--no-web",
        action="store_true",
        default=False,
        help="Disable automatic web dashboard daemon startup.",
    )

    # Allow global flags AFTER subcommand too without overwriting top-level values
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--repo", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument(
        "--as",
        dest="caller",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    common.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    common.add_argument(
        "--no-daemon",
        action="store_true",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    common.add_argument(
        "--no-web",
        action="store_true",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )

    sub = parser.add_subparsers(dest="subcommand")

    # init
    p_init = sub.add_parser("init", parents=[common], help="Initialize .swarm/swarm.db.")
    p_init.add_argument("--title", default=None, help="Initial swarm title.")
    p_init.add_argument(
        "--up",
        dest="start_daemons",
        action="store_true",
        help="Also start background runner and web dashboard daemons.",
    )

    # up
    p_up = sub.add_parser(
        "up",
        parents=[common],
        help="Ensure runner and web dashboard daemons are running.",
    )
    p_up.add_argument("--host", default="127.0.0.1", help="Web dashboard bind host.")
    p_up.add_argument("--port", type=int, default=0, help="Web dashboard port (0 = auto).")
    p_up.add_argument(
        "--from-config",
        default=None,
        help="Optional declarative swarm.toml file to apply on startup.",
    )

    # down
    sub.add_parser(
        "down",
        parents=[common],
        help="Stop background runner and web dashboard daemons.",
    )

    # status
    sub.add_parser(
        "status",
        parents=[common],
        help="Show formatted swarm roster, channels, board head, and web URL.",
    )

    # models
    sub.add_parser(
        "models",
        parents=[common],
        help="List available CLI agent drivers and configured models.",
    )

    # watch
    p_watch = sub.add_parser(
        "watch",
        parents=[common],
        help="Live terminal stream of roster transitions and incoming board messages.",
    )
    p_watch.add_argument("--since", type=int, default=0, help="Start reading after sequence N.")
    p_watch.add_argument("--channel", default="*", help="Channel filter (default '*' = all).")
    p_watch.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Poll interval in seconds (default 0.25).",
    )
    p_watch.add_argument(
        "--once",
        action="store_true",
        help="Print current snapshot and exit instead of streaming.",
    )

    # title
    p_title = sub.add_parser("title", parents=[common], help="Get or set the swarm title.")
    p_title.add_argument("title", nargs="?", default=None, help="New swarm title.")

    # add
    p_add = sub.add_parser("add", parents=[common], help="Add one or more swarm workers.")
    p_add.add_argument("name", help="Worker name (or base name when --n > 1 or --task is set).")
    p_add.add_argument("--brief", "-b", default="", help="Worker assignment brief.")
    p_add.add_argument(
        "--fork",
        default=None,
        help="Fork warm context (and worktree branch point) from an existing member or 'coordinator'.",
    )
    p_add.add_argument(
        "--driver",
        choices=list(VALID_DRIVERS),
        default=None,
        help="Worker driver (codex, claude, gemini, opencode, python, command, mock, external).",
    )
    p_add.add_argument("--model", "-m", default=None, help="Model identifier.")
    p_add.add_argument(
        "--workspace",
        "-w",
        choices=["inherit", "worktree", "branch", "share"],
        default="inherit",
        help="Workspace mode (inherit, worktree, branch).",
    )
    p_add.add_argument("--n", type=int, default=None, help="Number of homogeneous workers.")
    p_add.add_argument(
        "--task",
        dest="tasks",
        action="append",
        default=None,
        help="Sharded task slice (repeatable: --task 'slice A' --task 'slice B').",
    )
    p_add.add_argument(
        "--channel",
        "-c",
        dest="channels",
        action="append",
        default=None,
        help="Subscribe worker to channel (repeatable).",
    )
    p_add.add_argument(
        "--own",
        dest="owned_paths",
        action="append",
        default=None,
        help="Enforced file-scope ownership glob pattern (repeatable or comma-separated, e.g. --own 'src/**' --own '!tests/**').",
    )
    p_add.add_argument(
        "--verify-cmd",
        default=None,
        help="Shell verification command required to pass before merging this worker's branch.",
    )

    # join
    p_join = sub.add_parser(
        "join",
        parents=[common],
        help="Join the swarm board as an external terminal agent.",
    )
    p_join.add_argument("name", help="Roster name for this external agent.")
    p_join.add_argument(
        "--driver",
        choices=list(VALID_DRIVERS),
        default="external",
        help="Driver tag to record (default: external).",
    )
    p_join.add_argument("--model", "-m", default=None, help="Optional model label.")
    p_join.add_argument(
        "--workspace",
        "-w",
        choices=["inherit", "worktree", "branch", "share"],
        default="inherit",
        help="Workspace isolation mode (default: inherit).",
    )
    p_join.add_argument(
        "--channel",
        "-c",
        dest="channels",
        action="append",
        default=None,
        help="Channel to subscribe to (repeatable).",
    )
    p_join.add_argument("--brief", "-b", default="", help="Optional join message/brief.")
    p_join.add_argument(
        "--print-env",
        action="store_true",
        help="Print shell `export ...` lines suitable for `eval \"$(agent-swarm join <name> --print-env)\"`.",
    )
    p_join.add_argument(
        "extra_action",
        nargs="?",
        choices=["print-env"],
        default=None,
        help=argparse.SUPPRESS,
    )

    # leave
    p_leave = sub.add_parser("leave", parents=[common], help="Mark an external member stopped.")
    p_leave.add_argument(
        "name",
        nargs="?",
        default=None,
        help="Member name (defaults to --as / SWARM_AGENT_NAME).",
    )

    # post
    p_post = sub.add_parser("post", parents=[common], help="Post a message to the swarm board.")
    p_post.add_argument("text", help="Message text (use @name, @all, or @#channel to wake peers).")
    p_post.add_argument("--channel", "-c", default="main", help="Target channel (default: main).")

    # read
    p_read = sub.add_parser("read", parents=[common], help="Read messages from the swarm board.")
    p_read.add_argument("--since", type=int, default=0, help="Read messages with seq > since.")
    p_read.add_argument(
        "--seq",
        dest="seq_list",
        type=int,
        action="append",
        default=None,
        help="Exact message sequence number to point-read (repeatable: --seq 4 --seq 8).",
    )
    p_read.add_argument(
        "--seqs",
        dest="seqs_csv",
        default=None,
        help="Comma-separated message sequence numbers to point-read (e.g. --seqs 4,8).",
    )
    p_read.add_argument("--channel", "-c", default=None, help="Channel filter ('*' for all).")
    p_read.add_argument(
        "--mentions-only",
        action="store_true",
        help="Only return messages that wake/mention the caller.",
    )
    p_read.add_argument(
        "--query",
        "-q",
        default=None,
        help="Optional full-text search query across board messages and artifacts.",
    )
    p_read.add_argument("--limit", type=int, default=200, help="Max messages to return.")

    # wait
    p_wait = sub.add_parser(
        "wait",
        parents=[common],
        help="Block until new board messages arrive.",
    )
    p_wait.add_argument("--since", type=int, default=0, help="Wait for messages with seq > since.")
    p_wait.add_argument(
        "--all-messages",
        action="store_true",
        help="Wake on any board message (default wakes on @mentions only).",
    )
    p_wait.add_argument("--channel", "-c", default=None, help="Optional channel filter.")
    p_wait.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="Wait timeout in seconds (default: 300).",
    )

    # model
    p_model = sub.add_parser(
        "model",
        parents=[common],
        help="Switch a member's model/driver or configure automatic quota failover.",
    )
    p_model.add_argument(
        "name",
        nargs="?",
        default=None,
        help="Member name, group prefix, or 'all' (optional if only setting --quota-fallback).",
    )
    p_model.add_argument(
        "model",
        nargs="?",
        default=None,
        help="New model identifier (optional when switching --driver or setting --quota-fallback).",
    )
    p_model.add_argument(
        "--driver",
        choices=list(VALID_DRIVERS),
        default=None,
        help="Hot-migrate member to another CLI driver while preserving handoff context.",
    )
    p_model.add_argument(
        "--quota-fallback",
        default=None,
        help="Comma-separated driver failover chain (e.g. claude,gemini) for automatic 429 failover.",
    )

    # interrupt
    p_interrupt = sub.add_parser(
        "interrupt",
        parents=[common],
        help="Soft-interrupt an active worker turn with SIGINT and optionally steer it.",
    )
    p_interrupt.add_argument("name", help="Worker name.")
    p_interrupt.add_argument(
        "--steer",
        "-s",
        default=None,
        help="Optional steering instruction posted as '@<name> [steer] <text>' after interrupting.",
    )

    # timeline
    p_timeline = sub.add_parser(
        "timeline",
        parents=[common],
        help="Display Screenshot and Artifact timeline items from board posts.",
    )
    p_timeline.add_argument(
        "--channel",
        "-c",
        default=None,
        help="Optional channel filter (default: all channels).",
    )

    # supervise
    p_supervise = sub.add_parser(
        "supervise",
        parents=[common],
        help="Run event-driven autonomous coordinator wakeup loop & desktop notifications.",
    )
    p_supervise.add_argument(
        "--driver",
        choices=list(VALID_DRIVERS),
        default=None,
        help="Optional CLI driver to invoke when @coordinator is woken on the board.",
    )
    p_supervise.add_argument(
        "--model",
        "-m",
        default=None,
        help="Optional model override for the coordinator driver.",
    )
    p_supervise.add_argument(
        "--notify",
        action="store_true",
        help="Send macOS Notification Center alerts when @coordinator messages arrive.",
    )
    p_supervise.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="Maximum seconds to supervise before returning (default: 600).",
    )
    p_supervise.add_argument(
        "--max-turns",
        type=int,
        default=20,
        help="Maximum coordinator turns before returning (default: 20).",
    )
    p_supervise.add_argument(
        "--once",
        action="store_true",
        help="Run a single non-blocking supervisor check (step_once) and exit.",
    )

    # kill
    p_kill = sub.add_parser(
        "kill",
        parents=[common],
        help="Permanently stop a worker (or numbered group) and clean its workspace.",
    )
    p_kill.add_argument("name", help="Worker name or group base prefix.")

    # merge
    p_merge = sub.add_parser(
        "merge",
        parents=[common],
        help="Merge a worker's isolated git worktree/branch into the main repository.",
    )
    p_merge.add_argument("name", help="Worker name.")
    p_merge.add_argument(
        "--force",
        action="store_true",
        help="Bypass scope ownership and pre-merge verification command gates.",
    )
    p_merge.add_argument(
        "--verify-cmd",
        default=None,
        help="Override pre-merge verification command for this merge.",
    )

    # policy
    p_policy = sub.add_parser(
        "policy",
        parents=[common],
        help="Inspect or update file-scope ownership globs and pre-merge verification command for a worker.",
    )
    p_policy.add_argument("name", help="Worker name.")
    p_policy.add_argument(
        "--own",
        dest="owned_paths",
        action="append",
        default=None,
        help="Owned path glob pattern (repeatable or comma-separated, e.g. --own 'src/**' --own '!tests/**').",
    )
    p_policy.add_argument(
        "--clear-own",
        action="store_true",
        help="Clear all owned_paths restrictions for this worker.",
    )
    p_policy.add_argument(
        "--verify-cmd",
        default=None,
        help="Set pre-merge shell verification command (e.g. 'python3 -m unittest').",
    )
    p_policy.add_argument(
        "--clear-verify",
        action="store_true",
        help="Clear the pre-merge verification command for this worker.",
    )

    # verify
    p_verify = sub.add_parser(
        "verify",
        parents=[common],
        help="Run file-scope ownership audit and pre-merge verification gate without merging.",
    )
    p_verify.add_argument("name", help="Worker name.")
    p_verify.add_argument(
        "--verify-cmd",
        default=None,
        help="Optional verification command override.",
    )
    p_verify.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Verification command timeout in seconds (default: 180).",
    )

    # diff
    p_diff = sub.add_parser(
        "diff",
        parents=[common],
        help="Inspect a worker's git worktree status, commits ahead, and unified patch.",
    )
    p_diff.add_argument("name", help="Worker name.")
    p_diff.add_argument(
        "--stat-only",
        action="store_true",
        help="Show only changed files, commit log, and diff stat without the full unified patch.",
    )

    # logs
    p_logs = sub.add_parser(
        "logs",
        parents=[common],
        help="Read or stream live stdout/stderr turn logs for a worker.",
    )
    p_logs.add_argument("name", help="Worker name.")
    p_logs.add_argument(
        "--lines",
        "-n",
        type=int,
        default=200,
        help="Number of tail lines to display (default: 200).",
    )
    p_logs.add_argument(
        "--follow",
        "-f",
        action="store_true",
        help="Follow live log updates until Ctrl-C.",
    )

    # preset
    p_preset = sub.add_parser(
        "preset",
        parents=[common],
        help="List or apply heterogeneous multi-agent team presets.",
    )
    p_preset.add_argument(
        "op",
        nargs="?",
        default="list",
        help="Preset subcommand: 'list' or 'apply' (or preset name directly).",
    )
    p_preset.add_argument(
        "preset_name",
        nargs="?",
        default=None,
        help="Preset name when op='apply' (e.g. codex-claude-cross, parallel-fullstack, review-council).",
    )
    p_preset.add_argument(
        "--task",
        "-t",
        default=None,
        help="Task goal description when applying a preset.",
    )
    p_preset.add_argument(
        "--author-driver",
        choices=list(VALID_DRIVERS),
        default=None,
        help="Optional driver override for author/reviewer workers.",
    )
    p_preset.add_argument(
        "--verifier-driver",
        choices=list(VALID_DRIVERS),
        default=None,
        help="Optional driver override for verifier/synthesizer worker.",
    )

    # channel
    p_chan = sub.add_parser(
        "channel",
        parents=[common],
        help="Create, list, subscribe, unsubscribe, or archive board channels.",
    )
    p_chan.add_argument(
        "op",
        nargs="?",
        choices=list(VALID_CHANNEL_OPS),
        default="list",
        help="Channel operation (create, list, subscribe, unsubscribe, archive).",
    )
    p_chan.add_argument("channel_name", nargs="?", default=None, help="Channel name.")
    p_chan.add_argument(
        "member_arg",
        nargs="?",
        default=None,
        help="Optional member name for subscribe/unsubscribe.",
    )
    p_chan.add_argument("--topic", default="", help="Topic description for channel create.")
    p_chan.add_argument("--member", default=None, help="Target member for subscribe/unsubscribe.")

    # plan
    p_plan = sub.add_parser(
        "plan",
        parents=[common],
        help="Set or show the structured swarm overview plan.",
    )
    p_plan.add_argument("--file", default=None, help="Path to JSON file containing plan object.")
    p_plan.add_argument("--json-str", default=None, help="Inline JSON string for plan object.")
    p_plan.add_argument("--show", action="store_true", help="Display current plan.")

    # mcp
    sub.add_parser("mcp", parents=[common], help="Launch the MCP JSON-RPC 2.0 stdio server.")

    # web
    p_web = sub.add_parser(
        "web",
        parents=[common],
        help="Start or print the live local web dashboard URL.",
    )
    p_web.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    p_web.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    p_web.add_argument(
        "--foreground",
        action="store_true",
        help="Run the HTTP/SSE web server in the foreground.",
    )
    p_web.add_argument(
        "--require-auth",
        action="store_true",
        help="Enable and enforce Bearer token authentication on /api/* and /mcp.",
    )

    # install
    p_install = sub.add_parser(
        "install",
        parents=[common],
        help="Preview or write MCP server config + SKILL.md files for Codex, Claude, Cursor, Gemini, Windsurf, OpenCode, or generic agents.",
    )
    p_install.add_argument(
        "target",
        choices=list(INSTALL_TARGETS),
        help="Target agent host.",
    )
    p_install.add_argument(
        "--write",
        action="store_true",
        help="Write/merge config and SKILL.md files on disk (default is safe dry-run preview).",
    )
    p_install.add_argument(
        "--scope",
        choices=["user", "project"],
        default=None,
        help="Configuration scope ('user' or 'project').",
    )
    p_install.add_argument(
        "--http-url",
        default=None,
        help="Configure Streamable HTTP MCP URL (e.g. http://127.0.0.1:8765/mcp) instead of local stdio.",
    )

    # doctor
    p_doctor = sub.add_parser(
        "doctor",
        parents=[common],
        help="Run environment, driver, Codex App, SQLite WAL, and daemon health checks.",
    )
    p_doctor.add_argument(
        "--repair",
        action="store_true",
        help="Automatically clean stale daemon PIDs and reset crashed working workers.",
    )

    # config
    p_config = sub.add_parser(
        "config",
        parents=[common],
        help="Initialize, validate, apply, or export declarative swarm.toml configurations.",
    )
    p_config.add_argument(
        "op",
        choices=list(VALID_CONFIG_OPS),
        help="Config operation: init, validate, apply, or export.",
    )
    p_config.add_argument(
        "--file",
        "-f",
        default=None,
        help="Path to swarm.toml file (defaults to <repo>/swarm.toml).",
    )
    p_config.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing swarm.toml file on init or export.",
    )

    # task
    p_task = sub.add_parser(
        "task",
        parents=[common],
        help="Manage structured DAG tasks (add, list, show, update, done, fail, cancel, delete, graph, dispatch).",
    )
    p_task.add_argument(
        "op",
        nargs="?",
        choices=[
            "add",
            "create",
            "list",
            "show",
            "get",
            "update",
            "done",
            "fail",
            "cancel",
            "delete",
            "graph",
            "dispatch",
        ],
        default="list",
        help="Task operation.",
    )
    p_task.add_argument(
        "target_arg",
        nargs="?",
        default=None,
        help="Task title (for 'add'/'create') or task ID (for 'show'/'update'/'done'/'fail'/'cancel'/'delete').",
    )
    p_task.add_argument("--id", dest="task_id", default=None, help="Explicit task ID (e.g. t-1 or build-api).")
    p_task.add_argument("--title", default=None, help="Task title.")
    p_task.add_argument(
        "--desc",
        "--description",
        dest="description",
        default=None,
        help="Detailed task instructions.",
    )
    p_task.add_argument("--assignee", default=None, help="Assigned worker name.")
    p_task.add_argument("--verifier", default=None, help="Optional verifier worker name.")
    p_task.add_argument("--channel", "-c", default=None, help="Target channel (default: main).")
    p_task.add_argument(
        "--depends-on",
        dest="depends_on",
        action="append",
        default=None,
        help="Upstream task IDs (comma-separated or repeatable: --depends-on t-1,t-2).",
    )
    p_task.add_argument("--status", default=None, help="Status filter (for list) or new status (for update).")
    p_task.add_argument("--summary", default=None, help="Completion or failure summary (for done/fail/cancel).")
    p_task.add_argument(
        "--no-dispatch",
        action="store_true",
        help="Create/update task without auto-dispatching ready tasks onto the board.",
    )

    # search
    p_search = sub.add_parser(
        "search",
        parents=[common],
        help="Full-text search across board messages and offloaded artifacts.",
    )
    p_search.add_argument("query", help="Search query string.")
    p_search.add_argument("--channel", "-c", default=None, help="Optional channel filter.")
    p_search.add_argument("--sender", "-s", default=None, help="Optional sender filter.")
    p_search.add_argument(
        "--no-artifacts",
        action="store_true",
        help="Search board messages only, skipping .swarm/artifacts/ files.",
    )
    p_search.add_argument("--limit", type=int, default=50, help="Max search hits (default: 50).")

    # stats
    p_stats = sub.add_parser(
        "stats",
        parents=[common],
        help="Show per-worker and per-driver turn telemetry statistics.",
    )
    p_stats.add_argument("--worker", "-w", default=None, help="Optional worker name filter.")
    p_stats.add_argument(
        "--recent",
        type=int,
        default=20,
        help="Number of recent turn entries to include (default: 20).",
    )

    # compact
    p_compact = sub.add_parser(
        "compact",
        parents=[common],
        help="Non-destructively archive older chatter messages to disk while preserving milestones.",
    )
    p_compact.add_argument(
        "--before-seq",
        type=int,
        default=None,
        help="Compact messages with seq <= N (overrides --keep-recent).",
    )
    p_compact.add_argument(
        "--keep-recent",
        type=int,
        default=20,
        help="Number of most recent messages to retain uncompacted (default: 20).",
    )
    p_compact.add_argument(
        "--summary",
        default="",
        help="Optional summary note appended to the [compact] milestone notice.",
    )
    p_compact.add_argument(
        "--include-milestones",
        action="store_true",
        help="Also compact '[done]' and '[compact]' milestone messages (default preserves them).",
    )

    # checkpoint
    p_checkpoint = sub.add_parser(
        "checkpoint",
        parents=[common],
        help="Create, list, inspect, restore, or delete online SQLite + Git worktree checkpoints.",
    )
    p_checkpoint.add_argument(
        "op",
        nargs="?",
        choices=["create", "list", "show", "get", "restore", "delete"],
        default="list",
        help="Checkpoint operation: create, list, show, restore, or delete.",
    )
    p_checkpoint.add_argument(
        "checkpoint_id",
        nargs="?",
        default=None,
        help="Checkpoint ID (optional on 'create'; required on 'show', 'restore', 'delete').",
    )
    p_checkpoint.add_argument(
        "--id",
        dest="checkpoint_id_flag",
        default=None,
        help="Explicit checkpoint ID override.",
    )
    p_checkpoint.add_argument(
        "--label",
        "-l",
        default="",
        help="Human-readable checkpoint label (for 'create').",
    )
    p_checkpoint.add_argument(
        "--no-git",
        action="store_true",
        help="Skip capturing or restoring worker Git branch/worktree commit snapshots.",
    )
    p_checkpoint.add_argument(
        "--restore-main",
        action="store_true",
        help="Also reset clean main repository HEAD when restoring a checkpoint.",
    )
    p_checkpoint.add_argument(
        "--no-safety-backup",
        action="store_true",
        help="Skip creating an automatic 'pre-restore-*' undo safety checkpoint before restore.",
    )
    p_checkpoint.add_argument(
        "--no-notice",
        action="store_true",
        help="Do not post a '[checkpoint]' audit message on the board after restore.",
    )

    # hook
    p_hook = sub.add_parser(
        "hook",
        parents=[common],
        help="Manage HMAC-SHA256 HTTP webhooks and shell lifecycle hooks plus delivery audit logs.",
    )
    p_hook.add_argument(
        "op",
        nargs="?",
        choices=[
            "add",
            "create",
            "list",
            "show",
            "get",
            "update",
            "enable",
            "disable",
            "delete",
            "test",
            "deliveries",
        ],
        default="list",
        help="Hook operation: add, list, show, update, enable, disable, delete, test, or deliveries.",
    )
    p_hook.add_argument(
        "hook_id",
        nargs="?",
        default=None,
        help="Hook ID (optional on 'add'/'test'/'deliveries'; required on 'show'/'update'/'enable'/'disable'/'delete').",
    )
    p_hook.add_argument(
        "--id",
        dest="hook_id_flag",
        default=None,
        help="Explicit hook ID (e.g. hook-1 or slack-alerts).",
    )
    p_hook.add_argument(
        "--kind",
        "-k",
        choices=["http", "command"],
        default=None,
        help="Hook transport kind ('http' webhook or 'command' shell command).",
    )
    p_hook.add_argument(
        "--target",
        "-t",
        default=None,
        help="HTTP(S) webhook URL or shell command string.",
    )
    p_hook.add_argument(
        "--events",
        "-e",
        action="append",
        default=None,
        help="Comma-separated or repeatable lifecycle events (e.g. on_done,on_stall).",
    )
    p_hook.add_argument(
        "--secret",
        "-s",
        default=None,
        help="Optional HMAC-SHA256 signing secret for HTTP webhooks (X-Swarm-Signature-256).",
    )
    p_hook.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Hook execution timeout in seconds (default: 10).",
    )
    p_hook.add_argument(
        "--disabled",
        action="store_true",
        help="Create hook in disabled state.",
    )
    p_hook.add_argument(
        "--event",
        default=None,
        help="Event filter for 'list' or simulated event name for 'test' (default: on_done).",
    )
    p_hook.add_argument(
        "--limit",
        "-n",
        type=int,
        default=50,
        help="Max delivery log entries to return for 'deliveries' (default: 50).",
    )

    # benchmark
    p_benchmark = sub.add_parser(
        "benchmark",
        parents=[common],
        help="Run an isolated SQLite WAL write, point-read, FTS5 search, and online checkpoint throughput micro-benchmark.",
    )
    p_benchmark.add_argument(
        "--messages",
        "-m",
        dest="message_count",
        type=int,
        default=200,
        help="Number of synthetic messages to write (20..2000, default: 200).",
    )
    p_benchmark.add_argument(
        "--readers",
        "-r",
        dest="reader_threads",
        type=int,
        default=4,
        help="Number of concurrent reader threads (1..16, default: 4).",
    )

    # memory
    p_memory = sub.add_parser(
        "memory",
        parents=[common],
        help="Manage versioned shared knowledge base facts & pinned worker prompt conventions.",
    )
    p_memory.add_argument(
        "op",
        nargs="?",
        choices=["set", "put", "get", "show", "list", "search", "delete"],
        default="list",
        help="Memory operation: set, get, list, search, or delete.",
    )
    p_memory.add_argument(
        "arg1",
        nargs="?",
        default=None,
        help="Memory key (for set/get/delete) or search query (for search).",
    )
    p_memory.add_argument(
        "arg2",
        nargs="?",
        default=None,
        help="Memory value string (for set).",
    )
    p_memory.add_argument(
        "--ns",
        "--namespace",
        "-n",
        dest="namespace",
        default=None,
        help="Memory namespace (defaults to 'global' on set/get/delete, all namespaces on list/search).",
    )
    p_memory.add_argument(
        "--pin",
        dest="pin_flag",
        action="store_true",
        help="Pin memory entry for automatic worker prompt injection.",
    )
    p_memory.add_argument(
        "--unpin",
        dest="unpin_flag",
        action="store_true",
        help="Unpin memory entry from automatic worker prompt injection.",
    )
    p_memory.add_argument(
        "--pinned",
        dest="pinned_only",
        action="store_true",
        help="Filter to pinned entries on 'list' (or pin entry on 'set').",
    )
    p_memory.add_argument(
        "--tag",
        "-t",
        dest="tags",
        action="append",
        default=None,
        help="Comma-separated or repeatable tag(s) (on 'set') or tag filter (on 'list').",
    )
    p_memory.add_argument(
        "--seq",
        dest="source_seq",
        type=int,
        default=None,
        help="Optional source board message sequence number (on 'set').",
    )
    p_memory.add_argument(
        "--value",
        "-v",
        dest="value_flag",
        default=None,
        help="Explicit value override for 'set'.",
    )
    p_memory.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum entries to return for 'list' or 'search' (default: 100).",
    )

    # export
    p_export = sub.add_parser(
        "export",
        parents=[common],
        help="Export a standalone shareable Markdown, JSON, or HTML swarm run report.",
    )
    p_export.add_argument(
        "--format",
        "-f",
        choices=["markdown", "md", "json", "html"],
        default="markdown",
        help="Report format: markdown, json, or html (default: markdown).",
    )
    p_export.add_argument(
        "--output",
        "-o",
        default=None,
        help="Optional file path to write the report (prints to stdout when omitted).",
    )

    # check-merge
    p_check_merge = sub.add_parser(
        "check-merge",
        parents=[common],
        help="Predict 3-way git worktree merge readiness and conflicting files non-destructively.",
    )
    p_check_merge.add_argument("name", help="Worker name.")

    # tui
    p_tui = sub.add_parser(
        "tui",
        parents=[common],
        help="Launch interactive zero-dependency curses TUI console (or render a framed snapshot).",
    )
    p_tui.add_argument(
        "--channel",
        "-c",
        default="*",
        help="Initial channel filter ('*' for all channels).",
    )
    p_tui.add_argument(
        "--worker",
        "-w",
        default=None,
        help="Initial selected worker name in roster inspector.",
    )
    p_tui.add_argument(
        "--snapshot",
        action="store_true",
        help="Render a single box-drawn TUI frame to stdout and exit.",
    )
    p_tui.add_argument("--width", type=int, default=110, help="Snapshot width in columns (default: 110).")
    p_tui.add_argument("--height", type=int, default=32, help="Snapshot height in rows (default: 32).")
    p_tui.add_argument(
        "--refresh",
        type=float,
        default=0.5,
        help="Live refresh interval in seconds for interactive TUI (default: 0.5).",
    )

    # swarms
    p_swarms = sub.add_parser(
        "swarms",
        parents=[common],
        help="Discover and list all registered local swarm workspaces on this machine.",
    )
    p_swarms.add_argument(
        "--no-prune",
        action="store_true",
        help="Include registry entries whose SQLite DB file no longer exists.",
    )

    # auth
    p_auth = sub.add_parser(
        "auth",
        parents=[common],
        help="Manage constant-time Bearer token authentication for HTTP API and /mcp.",
    )
    p_auth.add_argument(
        "op",
        nargs="?",
        choices=list(VALID_AUTH_OPS),
        default="status",
        help="Authentication operation: status, enable, rotate, or disable.",
    )
    p_auth.add_argument(
        "--reveal",
        action="store_true",
        help="Reveal the full Bearer token value on status.",
    )

    return parser


# ----------------------------------------------------------------------
# Subcommand handlers
# ----------------------------------------------------------------------


def _build_context(
    args: argparse.Namespace,
    *,
    auto_daemon: Optional[bool] = None,
    auto_web: Optional[bool] = None,
) -> tuple[Any, SwarmToolHandler, Path]:
    from agent_swarm.protocol import resolve_db_path
    from agent_swarm.store import SwarmStore

    repo_root = (
        Path(args.repo).expanduser().resolve() if args.repo else Path.cwd().resolve()
    )
    db_path = resolve_db_path(args.db, repo_root if args.repo else None)
    store = SwarmStore(db_path)
    opened_list = getattr(args, "_opened_stores", None)
    if isinstance(opened_list, list):
        opened_list.append(store)
    if not args.repo and Path(db_path).resolve().parent.name == ".swarm":
        repo_root = Path(db_path).resolve().parent.parent

    use_daemon = (not args.no_daemon) if auto_daemon is None else (auto_daemon and not args.no_daemon)
    use_web = (not args.no_web) if auto_web is None else (auto_web and not args.no_web)

    handler = SwarmToolHandler(
        store=store,
        repo_root=repo_root,
        caller=args.caller,
        auto_daemon=use_daemon,
        auto_web=use_web,
    )
    return store, handler, repo_root


def _cmd_init(args: argparse.Namespace) -> int:
    store, handler, _ = _build_context(
        args,
        auto_daemon=bool(args.start_daemons),
        auto_web=bool(args.start_daemons),
    )
    if args.title is not None:
        store.set_title(str(args.title))
    svc: dict[str, Any] = {"runner_pid": None, "web_url": None}
    if args.start_daemons:
        svc = handler._ensure_services()

    payload = {
        "ok": True,
        "db_path": str(store.db_path),
        "title": store.get_title(),
        "head_seq": store.head_seq(),
        "runner_pid": svc.get("runner_pid"),
        "web_url": svc.get("web_url"),
    }
    if args.json_output:
        _print_json(payload)
    else:
        print(f"Initialized swarm database: {store.db_path}")
        print(f"Title: {payload['title'] or '(untitled)'}")
        if payload["web_url"]:
            print(f"Web Dashboard: {payload['web_url']}")
    return 0


def _cmd_up(args: argparse.Namespace) -> int:
    store, cfg_handler, repo_root = _build_context(args, auto_daemon=False, auto_web=False)
    applied_cfg: Optional[dict[str, Any]] = None
    if getattr(args, "from_config", None):
        applied_cfg = cfg_handler.handle_tool(
            "swarm",
            {
                "action": "config",
                "op": "apply",
                "config_path": args.from_config,
            },
        )

    runner_pid: Optional[int] = None
    web_url: Optional[str] = None
    warnings: list[str] = []

    if not args.no_daemon:
        try:
            from agent_swarm.runner import ensure_runner_daemon

            runner_pid = ensure_runner_daemon(store.db_path, repo_root)
        except Exception as exc:
            warnings.append(f"runner: {exc}")

    if not args.no_web:
        try:
            from agent_swarm.web_server import ensure_web_daemon

            web_url = ensure_web_daemon(store.db_path, host=args.host, port=args.port)
        except Exception as exc:
            warnings.append(f"web: {exc}")

    payload: dict[str, Any] = {
        "ok": True,
        "db_path": str(store.db_path),
        "title": store.get_title(),
        "runner_pid": runner_pid,
        "web_url": web_url,
        "open_board": web_url or f"agent-swarm watch --db {store.db_path}",
    }
    if applied_cfg is not None:
        payload["applied_config"] = {
            "path": applied_cfg.get("path"),
            "added_workers": applied_cfg.get("added_workers", []),
            "skipped_workers": applied_cfg.get("skipped_workers", []),
            "created_channels": applied_cfg.get("created_channels", []),
        }
    if warnings:
        payload["warnings"] = warnings

    if args.json_output:
        _print_json(payload)
    else:
        print(f"Swarm DB:       {store.db_path}")
        if applied_cfg is not None:
            print(
                f"Applied Config: {applied_cfg.get('path')} "
                f"(+{len(applied_cfg.get('added_workers', []))} workers)"
            )
        print(f"Runner PID:     {runner_pid or '(not running)'}")
        print(f"Web Dashboard:  {web_url or '(disabled or unavailable)'}")
        print(f"Terminal Watch: agent-swarm watch --db {shlex.quote(str(store.db_path))}")
        print(f"External Join:  agent-swarm join <agent-name> --db {shlex.quote(str(store.db_path))}")
        for w in warnings:
            print(f"Warning: {w}", file=sys.stderr)
    return 0


def _cmd_down(args: argparse.Namespace) -> int:
    from agent_swarm.protocol import resolve_db_path
    from agent_swarm.store import SwarmStore

    repo_root = Path(args.repo).expanduser().resolve() if args.repo else None
    db_path = resolve_db_path(args.db, repo_root)
    if not Path(db_path).exists():
        payload = {"ok": True, "stopped": {}, "note": "No swarm database found."}
        if args.json_output:
            _print_json(payload)
        else:
            print("No active swarm database found.")
        return 0

    store = SwarmStore(db_path)
    opened_list = getattr(args, "_opened_stores", None)
    if isinstance(opened_list, list):
        opened_list.append(store)
    stopped: dict[str, Any] = {}
    for key, label in (("runner_pid", "runner"), ("web_pid", "web")):
        raw = store.get_meta(key)
        if raw:
            try:
                pid = int(raw)
                was_stopped = _terminate_pid(pid)
                stopped[label] = {"pid": pid, "terminated": was_stopped}
            except ValueError:
                stopped[label] = {"pid": raw, "terminated": False}
            store.set_meta(key, "")
    if store.get_meta("web_url"):
        store.set_meta("web_url", "")

    payload = {"ok": True, "db_path": str(store.db_path), "stopped": stopped}
    if args.json_output:
        _print_json(payload)
    else:
        if not stopped:
            print("No running swarm daemons recorded.")
        else:
            for name, info in stopped.items():
                state = "stopped" if info["terminated"] else "not running"
                print(f"{name.capitalize()} daemon (PID {info['pid']}): {state}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args)
    res = handler.handle_tool("swarm", {"action": "status"})
    if args.json_output:
        _print_json(res)
        return 0

    print(f"Swarm:      {res['title'] or '(untitled)'}")
    print(f"Database:   {res['db_path']}")
    print(f"Board Head: #{res['head_seq']}")
    print(f"Dashboard:  {res['web_url'] or res['open_board']}")
    if res.get("quota_fallback"):
        print(f"Failover:   {res['quota_fallback']}")
    channels = [f"#{c['name']}" for c in res.get("channels", [])]
    print(f"Channels:   {', '.join(channels) if channels else '#main'}")
    print()

    members = res.get("members", [])
    if not members:
        print("Roster: (no members yet)")
        return 0

    rows: list[list[str]] = []
    for m in members:
        ch_list = ",".join(m.get("channels") or ["main"])
        rows.append(
            [
                str(m.get("name") or ""),
                str(m.get("status") or ""),
                str(m.get("mode") or ""),
                str(m.get("driver") or ""),
                str(m.get("model") or "-"),
                str(m.get("workspace_mode") or "inherit"),
                ch_list,
                str(m.get("last_seen_seq", 0)),
            ]
        )
    print(
        _format_table(
            ["NAME", "STATUS", "MODE", "DRIVER", "MODEL", "WORKSPACE", "CHANNELS", "LAST_SEQ"],
            rows,
        )
    )
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool("swarm", {"action": "models"})
    if args.json_output:
        _print_json(res)
        return 0

    print(f"Default driver: {res['default_driver']}")
    print(f"Default model:  {res['default_model'] or '(driver default)'}")
    if res.get("quota_fallback"):
        print(f"Quota failover: {res['quota_fallback']}")
    print()
    rows = [
        [
            str(d.get("driver") or ""),
            "yes" if d.get("available") else "no",
            str(d.get("binary_path") or d.get("binary") or d.get("command") or "-"),
        ]
        for d in res.get("drivers", [])
    ]
    if rows:
        print(_format_table(["DRIVER", "AVAILABLE", "COMMAND"], rows))
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    store, _, _ = _build_context(args, auto_daemon=False, auto_web=False)
    cursor = max(0, int(args.since))
    channel_filter: Optional[str] = args.channel if args.channel else "*"

    print(
        f"Watching swarm '{store.get_title() or '(untitled)'}' ({store.db_path}) — press Ctrl-C to stop",
        flush=True,
    )
    last_states: dict[str, str] = {}
    for m in store.list_members(include_killed=True):
        last_states[m.name] = m.status
    if last_states:
        summary = ", ".join(f"{k}={v}" for k, v in sorted(last_states.items()))
        print(f"[roster] {summary}", flush=True)

    try:
        while True:
            current_members = store.list_members(include_killed=True)
            for m in current_members:
                prev = last_states.get(m.name)
                if prev is None:
                    print(
                        f"[roster] +{m.name} joined ({m.mode}:{m.driver}, status={m.status})",
                        flush=True,
                    )
                    last_states[m.name] = m.status
                elif prev != m.status:
                    print(f"[roster] {m.name}: {prev} -> {m.status}", flush=True)
                    last_states[m.name] = m.status

            msgs = store.read_messages(
                since=cursor,
                channel=channel_filter,
                viewer="coordinator",
                mentions_only=False,
                limit=200,
            )
            for msg in msgs:
                d = msg.to_dict()
                print(_format_message_line(d), flush=True)
                cursor = msg.seq

            if args.once:
                return 0
            time.sleep(max(0.05, float(args.interval)))
    except KeyboardInterrupt:
        return 0


def _cmd_title(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {"action": "title"}
    if args.title is not None:
        tool_args["title"] = args.title
    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        print(res["title"] or "(untitled)")
    return 0


def _cmd_add(args: argparse.Namespace) -> int:
    if not args.brief and not args.tasks:
        raise ValueError("Provide --brief <assignment> (or --task <slice>) when adding a worker")
    _, handler, _ = _build_context(args)
    tool_args: dict[str, Any] = {
        "action": "add",
        "name": args.name,
        "brief": args.brief,
        "workspace": args.workspace,
    }
    if args.fork:
        tool_args["fork"] = args.fork
    if args.driver:
        tool_args["driver"] = args.driver
    if args.model:
        tool_args["model"] = args.model
    if args.n is not None:
        tool_args["n"] = args.n
    if args.tasks:
        tool_args["tasks"] = args.tasks
    if args.channels:
        tool_args["channels"] = args.channels
    if getattr(args, "owned_paths", None):
        tool_args["owned_paths"] = _flatten_csv_items(args.owned_paths)
    if getattr(args, "verify_cmd", None) is not None:
        tool_args["verify_cmd"] = args.verify_cmd

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        names = ", ".join(m["name"] for m in res["added"])
        fork_note = f" (forked from @{res['forked_from']})" if res.get("forked_from") else ""
        print(f"Added {res['count']} worker(s): {names}{fork_note}")
        print(f"Board: {res['open_board']}")
    return 0


def _cmd_join(args: argparse.Namespace) -> int:
    remainder = list(getattr(args, "_passthrough_cmd", None) or [])
    if remainder and remainder[0] == "--":
        remainder = remainder[1:]

    print_env_only = bool(args.print_env) or getattr(args, "extra_action", None) == "print-env"
    if remainder == ["print-env"]:
        print_env_only = True
        remainder = []

    store, handler, repo_root = _build_context(args)
    tool_args: dict[str, Any] = {
        "action": "join",
        "name": args.name,
        "driver": args.driver,
        "workspace": args.workspace,
        "brief": args.brief or "",
    }
    if args.model:
        tool_args["model"] = args.model
    if args.channels:
        tool_args["channels"] = args.channels

    res = handler.handle_tool("swarm", tool_args)
    member = res["member"]
    db_abs = str(Path(store.db_path).resolve())

    bin_dirs: list[str] = []
    pkg_bin = _package_root() / "bin"
    if pkg_bin.is_dir():
        bin_dirs.append(str(pkg_bin.resolve()))
    repo_bin = repo_root / "bin"
    if repo_bin.is_dir() and str(repo_bin.resolve()) not in bin_dirs:
        bin_dirs.append(str(repo_bin.resolve()))

    new_path = _resolve_gui_safe_path(extra_dirs=bin_dirs)

    env_exports = {
        "SWARM_DB": db_abs,
        "SWARM_AGENT_NAME": member["name"],
        "SWARM_ROLE": "worker",
        "PATH": new_path,
    }
    export_lines = [
        f"export SWARM_DB={shlex.quote(db_abs)}",
        f"export SWARM_AGENT_NAME={shlex.quote(member['name'])}",
        "export SWARM_ROLE=worker",
    ]
    if bin_dirs:
        joined_bins = os.pathsep.join(shlex.quote(b) for b in bin_dirs)
        export_lines.append(f"export PATH={joined_bins}:$PATH")

    if print_env_only:
        print("\n".join(export_lines))
        return 0

    if remainder:
        child_env = os.environ.copy()
        child_env.update(env_exports)
        cwd = member.get("workspace_path") or str(repo_root)
        proc = subprocess.run(remainder, env=child_env, cwd=cwd)
        return int(proc.returncode)

    res["env"] = {
        "SWARM_DB": db_abs,
        "SWARM_AGENT_NAME": member["name"],
        "SWARM_ROLE": "worker",
    }
    res["exports"] = export_lines
    if args.json_output:
        _print_json(res)
    else:
        print(f"Joined swarm as @{member['name']} (mode=external, status={member['status']})")
        print(f"Board: {res['open_board']}")
        print("\nRun in your terminal shell to bind this session:")
        for line in export_lines:
            print(f"  {line}")
        print("\nQuick commands:")
        print("  agent-swarm read")
        print(f"  agent-swarm post \"@coordinator @{member['name']} ready\"")
        print("  agent-swarm wait")
        print(f"  agent-swarm leave {member['name']}")
    return 0


def _cmd_leave(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool("swarm", {"action": "leave", "name": args.name})
    if args.json_output:
        _print_json(res)
    else:
        m = res["member"]
        print(f"Member @{m['name']} marked {m['status']}.")
    return 0


def _cmd_post(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_web=False)
    res = handler.handle_tool(
        "post_message",
        {"text": args.text, "channel": args.channel},
    )
    if args.json_output:
        _print_json(res)
    else:
        print(_format_message_line(res["message"]))
    return 0


def _cmd_read(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    merged_seqs: Optional[list[int]] = None
    if args.seq_list or args.seqs_csv:
        collected: list[int] = []
        if args.seq_list:
            collected.extend(int(s) for s in args.seq_list)
        if args.seqs_csv:
            for part in str(args.seqs_csv).split(","):
                if part.strip():
                    collected.append(int(part.strip()))
        merged_seqs = collected

    tool_args: dict[str, Any] = {
        "since": args.since,
        "channel": args.channel,
        "mentions_only": args.mentions_only,
        "limit": args.limit,
    }
    if merged_seqs is not None:
        tool_args["seqs"] = merged_seqs
    if getattr(args, "query", None):
        tool_args["query"] = args.query

    res = handler.handle_tool("read_board", tool_args)
    if args.json_output:
        _print_json(res)
    elif res.get("query"):
        hits = res.get("results") or []
        if not hits:
            print(f"(no search hits for {res['query']!r}; head=#{res['head_seq']})")
        else:
            for item in hits:
                if item.get("kind") == "artifact":
                    print(f"[artifact] {item.get('artifact_path')}: {item.get('snippet', '')}")
                else:
                    ch = item.get("channel") or "main"
                    snd = item.get("sender") or "?"
                    print(f"#{item.get('seq', '?')} [{ch}] {snd}: {item.get('snippet', '')}")
    else:
        msgs = res["messages"]
        if not msgs:
            if merged_seqs is not None:
                print(f"(no matching messages for seqs={merged_seqs}; head=#{res['head_seq']})")
            else:
                print(f"(no messages since #{args.since}; head=#{res['head_seq']})")
        else:
            for m in msgs:
                print(_format_message_line(m))
    return 0


def _cmd_wait(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_web=False)
    res = handler.handle_tool(
        "swarm_wait",
        {
            "since": args.since,
            "mentions_only": not bool(args.all_messages),
            "channel": args.channel,
            "timeout": args.timeout,
        },
    )
    if args.json_output:
        _print_json(res)
    else:
        msgs = res["messages"]
        if not msgs:
            print(f"(timeout after {args.timeout:g}s; head=#{res['head_seq']})")
        else:
            for m in msgs:
                print(_format_message_line(m))
    return 0


def _cmd_model(args: argparse.Namespace) -> int:
    if (
        args.model is None
        and args.driver is None
        and args.quota_fallback is None
    ):
        raise ValueError(
            "Provide a new <model>, --driver <driver>, and/or --quota-fallback <drivers>"
        )

    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {"action": "model"}
    if args.name is not None:
        tool_args["name"] = args.name
    if args.model is not None:
        tool_args["model"] = args.model
    if args.driver is not None:
        tool_args["driver"] = args.driver
    if args.quota_fallback is not None:
        tool_args["quota_fallback"] = args.quota_fallback

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        updated = res.get("updated", [])
        if updated:
            names = ", ".join(
                f"{m['name']} (driver={m.get('driver')}, model={m.get('model') or '-'})"
                for m in updated
            )
            print(f"Updated model/driver for: {names}")
        if res.get("quota_fallback"):
            print(f"Quota failover chain: {res['quota_fallback']}")
    return 0


def _cmd_interrupt(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "interrupt",
        "name": args.name,
    }
    if args.steer is not None:
        tool_args["steer"] = args.steer

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        int_info = res.get("interrupt") or {}
        sig_note = "signaled active process" if int_info.get("signaled") else "flagged interrupt"
        print(f"Interrupted @{res['worker']} ({sig_note}).")
        if res.get("steer_message"):
            print("Steered: " + _format_message_line(res["steer_message"]))
    return 0


def _cmd_timeline(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {"action": "timeline"}
    if args.channel:
        tool_args["channel"] = args.channel

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    items = res.get("items", [])
    if not items:
        print("(no screenshots or artifacts in timeline)")
        return 0

    rows: list[list[str]] = []
    for item in items:
        rows.append(
            [
                f"#{item.get('seq', '?')}",
                str(item.get("index", 0)),
                str(item.get("kind", "")),
                f"#{item.get('channel', 'main')}",
                f"@{item.get('sender', '?')}",
                str(item.get("path", "")),
                str(item.get("caption", "")),
            ]
        )
    print(_format_table(["SEQ", "IDX", "KIND", "CHANNEL", "SENDER", "PATH", "CAPTION"], rows))
    return 0


def _cmd_supervise(args: argparse.Namespace) -> int:
    from agent_swarm.runner import CoordinatorSupervisor, SwarmRunner

    store, _, repo_root = _build_context(args, auto_daemon=False, auto_web=False)
    local_runner: Optional[SwarmRunner] = None

    raw_runner_pid = store.get_meta("runner_pid")
    daemon_alive = bool(
        raw_runner_pid and raw_runner_pid.isdigit() and _pid_is_alive(int(raw_runner_pid))
    )
    if not args.no_daemon and not daemon_alive:
        local_runner = SwarmRunner(store, repo_root=repo_root, poll_interval=0.15)
        local_runner.start_in_thread()

    try:
        supervisor = CoordinatorSupervisor(
            store,
            repo_root=repo_root,
            driver=args.driver,
            model=args.model,
            notify=bool(args.notify),
        )
        if args.once:
            if local_runner is not None:
                local_runner.tick_once(wait=True)
            res = supervisor.step_once()
        else:
            res = supervisor.run_until_done(
                timeout=float(args.timeout),
                max_turns=int(args.max_turns),
            )
    finally:
        if local_runner is not None:
            local_runner.stop()

    if args.json_output:
        _print_json(res)
    else:
        done_flag = res.get("done", False)
        cursor_val = res.get("cursor", store.head_seq())
        print(f"Supervisor finished (done={done_flag}, cursor=#{cursor_val}).")
    return 0


def _cmd_kill(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool("swarm", {"action": "kill", "name": args.name})
    if args.json_output:
        _print_json(res)
    else:
        names = ", ".join(m["name"] for m in res["killed"])
        print(f"Killed {res['count']} member(s): {names}")
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "merge",
        "name": args.name,
        "force": bool(getattr(args, "force", False)),
    }
    if getattr(args, "verify_cmd", None) is not None:
        tool_args["verify_cmd"] = args.verify_cmd

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        status = "Merged" if res.get("ok") else "Merge blocked/failed"
        print(f"{status} ({res['member']}): {res.get('summary', '')}")
        if not res.get("ok"):
            scope_audit = res.get("scope_audit") or {}
            violations = scope_audit.get("violations") or []
            if violations:
                print("Out-of-scope files: " + ", ".join(str(v) for v in violations))
            ver = res.get("verification") or {}
            if ver and not ver.get("ok", True) and ver.get("output"):
                print("Verification output:\n" + str(ver["output"]).rstrip())
    return 0 if res.get("ok") else 1


def _cmd_policy(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "policy",
        "name": args.name,
    }
    if args.clear_own:
        tool_args["owned_paths"] = []
    elif args.owned_paths:
        tool_args["owned_paths"] = _flatten_csv_items(args.owned_paths)

    if args.clear_verify:
        tool_args["verify_cmd"] = ""
    elif args.verify_cmd is not None:
        tool_args["verify_cmd"] = args.verify_cmd

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    pol = res.get("policy") or {}
    owned = pol.get("owned_paths") or []
    vcmd = pol.get("verify_cmd") or ""
    print(f"Policy for @{res.get('member', args.name)}:")
    print(f"  Owned Paths: {', '.join(owned) if owned else '(unrestricted)'}")
    print(f"  Verify Cmd:  {vcmd if vcmd else '(none)'}")
    collisions = res.get("scope_collisions") or []
    if collisions:
        print(f"\nScope Collisions ({len(collisions)}):")
        for col in collisions:
            sev = str(col.get("severity") or "warn").upper()
            pair = ", ".join(f"@{w}" for w in (col.get("workers") or []))
            print(f"  - [{sev}] {pair}: {col.get('overlap', '')}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "verify",
        "name": args.name,
        "timeout": args.timeout,
    }
    if args.verify_cmd is not None:
        tool_args["verify_cmd"] = args.verify_cmd

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0 if res.get("ok") else 1

    verdict = "PASSED" if res.get("ok") else "FAILED"
    print(f"[{verdict}] Verification for @{res.get('member', args.name)}")
    sa = res.get("scope_audit") or {}
    if sa.get("enforced"):
        if sa.get("ok"):
            print(f"  Scope Audit:  CLEAN ({len(sa.get('allowed_files') or [])} allowed file(s))")
        else:
            print("  Scope Audit:  VIOLATION -> " + ", ".join(sa.get("violations") or []))
    else:
        print("  Scope Audit:  (not enforced)")

    ver = res.get("verification")
    if isinstance(ver, dict):
        gate_state = "OK" if ver.get("ok") else f"EXIT {ver.get('returncode')}"
        print(
            f"  Verify Gate:  {gate_state} ({ver.get('duration_ms', 0)} ms) — {ver.get('command', '')}"
        )
        out_txt = str(ver.get("output") or "").strip()
        if out_txt and not ver.get("ok"):
            print("\nGate Output:\n" + out_txt)
    else:
        print("  Verify Gate:  (no verify_cmd configured)")
    return 0 if res.get("ok") else 1


def _cmd_diff(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool("swarm", {"action": "diff", "name": args.name})
    if args.json_output:
        _print_json(res)
        return 0

    print(
        f"Worker:   @{res.get('worker', args.name)} "
        f"(mode={res.get('mode', 'inherit')}, branch={res.get('branch_name') or '-'})"
    )
    print(f"Path:     {res.get('workspace_path', '-')}")
    print(
        f"State:    {'dirty' if res.get('dirty') else 'clean'}, "
        f"commits_ahead={res.get('commits_ahead', 0)}"
    )

    commit_log = res.get("commit_log") or []
    if commit_log:
        print("\nCommits Ahead:")
        for entry in commit_log:
            print(f"  {entry}")

    status_files = res.get("status_files") or []
    if status_files:
        print("\nUncommitted Files:")
        for item in status_files:
            print(f"  {str(item.get('status') or '?').ljust(3)} {item.get('path', '')}")

    diff_stat = str(res.get("diff_stat") or "").strip()
    if diff_stat:
        print("\nDiff Stat:")
        print(diff_stat)

    if not args.stat_only:
        patch = str(res.get("patch") or "").rstrip()
        if patch:
            print("\nPatch:")
            print(patch)
            if res.get("truncated"):
                print("\n... [patch truncated] ...")
        elif not commit_log and not status_files:
            print("\n(no changes detected)")
    return 0


def _cmd_logs(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool(
        "swarm",
        {"action": "logs", "name": args.name, "lines": args.lines},
    )
    if args.json_output and not args.follow:
        _print_json(res)
        return 0

    log_path = Path(str(res.get("log_path") or ""))
    content = str(res.get("content") or "")
    if content:
        sys.stdout.write(content if content.endswith("\n") else content + "\n")
        sys.stdout.flush()
    elif not args.follow:
        print(f"(no logs yet for @{args.name} at {log_path})")
        return 0

    if not args.follow:
        return 0

    offset = log_path.stat().st_size if log_path.is_file() else 0
    try:
        while True:
            if log_path.is_file():
                current_size = log_path.stat().st_size
                if current_size < offset:
                    offset = 0
                if current_size > offset:
                    with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(offset)
                        chunk = fh.read()
                        offset = fh.tell()
                    if chunk:
                        sys.stdout.write(chunk)
                        sys.stdout.flush()
            time.sleep(0.2)
    except KeyboardInterrupt:
        return 0


def _cmd_preset(args: argparse.Namespace) -> int:
    op = str(args.op or "list").strip().lower()
    target_preset: Optional[str] = args.preset_name

    if op == "list" and target_preset is None:
        _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
        res = handler.handle_tool("swarm", {"action": "preset"})
        if args.json_output:
            _print_json(res)
            return 0
        rows: list[list[str]] = []
        for p in res.get("presets", []):
            workers_desc = ", ".join(
                f"{w['name']}({w['driver']}:{w['workspace']})" for w in p.get("workers", [])
            )
            rows.append([str(p["name"]), workers_desc, str(p["description"])])
        print(_format_table(["PRESET", "TEAM", "DESCRIPTION"], rows))
        return 0

    if op in PRESETS and target_preset is None:
        target_preset = op
        op = "apply"

    if op != "apply" or not target_preset:
        raise ValueError(
            "Usage: agent-swarm preset list  OR  agent-swarm preset apply <preset_name> --task \"...\""
        )

    _, handler, _ = _build_context(args)
    tool_args: dict[str, Any] = {
        "action": "preset",
        "preset": target_preset,
        "task": args.task or "",
    }
    if args.author_driver:
        tool_args["author_driver"] = args.author_driver
    if args.verifier_driver:
        tool_args["verifier_driver"] = args.verifier_driver

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        names = ", ".join(
            f"{m['name']} ({m['driver']}:{m['workspace_mode']})" for m in res.get("added", [])
        )
        print(f"Applied preset '{res['preset']}': {res['title']}")
        print(f"Spawned {res['count']} worker(s): {names}")
        print(f"Board: {res['open_board']}")
    return 0


def _cmd_channel(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "channel",
        "op": args.op,
    }
    if args.channel_name:
        tool_args["channel"] = args.channel_name
    member = args.member or args.member_arg
    if member:
        tool_args["member"] = member
    if args.topic:
        tool_args["topic"] = args.topic

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if args.op == "list":
        rows = [
            [
                f"#{c['name']}",
                "archived" if c.get("archived") else "active",
                ",".join(c.get("subscribers") or []) or "-",
                str(c.get("topic") or ""),
            ]
            for c in res.get("channels", [])
        ]
        print(_format_table(["CHANNEL", "STATE", "SUBSCRIBERS", "TOPIC"], rows))
    elif args.op == "create":
        ch = res["channel"]
        print(f"Created channel #{ch['name']}" + (f" ({ch['topic']})" if ch.get("topic") else ""))
    elif args.op in ("subscribe", "unsubscribe"):
        verb = "Subscribed" if args.op == "subscribe" else "Unsubscribed"
        prep = "to" if args.op == "subscribe" else "from"
        print(f"{verb} @{res['member']} {prep} #{res['channel']}")
    elif args.op == "archive":
        print(f"Archived channel #{res['channel']}")
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    plan_obj: Optional[dict[str, Any]] = None
    if args.file and args.json_str:
        raise ValueError("Specify at most one of --file or --json-str")
    if args.file:
        raw = Path(args.file).expanduser().read_text(encoding="utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Plan file must contain a JSON object")
        plan_obj = parsed
    elif args.json_str:
        parsed = json.loads(args.json_str)
        if not isinstance(parsed, dict):
            raise ValueError("--json-str must decode to a JSON object")
        plan_obj = parsed

    tool_args: dict[str, Any] = {"action": "plan"}
    if plan_obj is not None and not args.show:
        tool_args["plan"] = plan_obj

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
    else:
        if res["plan"] is None:
            print("(no swarm plan configured)")
        else:
            _print_json(res["plan"])
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args)
    server = MCPServer(handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    store, _, _ = _build_context(args, auto_daemon=False, auto_web=False)
    req_auth = bool(getattr(args, "require_auth", False))
    non_loopback = str(args.host).strip().lower() not in ("127.0.0.1", "localhost", "::1")
    if (req_auth or non_loopback) and hasattr(store, "set_auth_enabled"):
        store.set_auth_enabled(True)
        store.ensure_auth_token()

    if args.foreground:
        from agent_swarm.web_server import SwarmWebServer

        try:
            server = SwarmWebServer(store, host=args.host, port=args.port, require_auth=req_auth or None)
        except TypeError:
            server = SwarmWebServer(store, host=args.host, port=args.port)
        if args.json_output:
            _print_json(
                {
                    "ok": True,
                    "url": server.url,
                    "mcp_url": f"{server.url}/mcp",
                    "auth_enabled": store.is_auth_enabled() if hasattr(store, "is_auth_enabled") else req_auth,
                    "foreground": True,
                }
            )
        else:
            print(f"Swarm Web Dashboard running at {server.url} (Ctrl-C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.stop()
        return 0

    from agent_swarm.web_server import ensure_web_daemon

    try:
        try:
            url = ensure_web_daemon(store.db_path, host=args.host, port=args.port, require_auth=req_auth)
        except TypeError:
            url = ensure_web_daemon(store.db_path, host=args.host, port=args.port)
    except OSError:
        try:
            url = ensure_web_daemon(store.db_path, host=args.host, port=0, require_auth=req_auth)
        except TypeError:
            url = ensure_web_daemon(store.db_path, host=args.host, port=0)

    if args.json_output:
        _print_json(
            {
                "ok": True,
                "url": url,
                "mcp_url": f"{url}/mcp",
                "auth_enabled": store.is_auth_enabled() if hasattr(store, "is_auth_enabled") else req_auth,
                "db_path": str(store.db_path),
            }
        )
    else:
        print(url)
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    project_root = (
        Path(args.repo).expanduser().resolve() if args.repo else Path.cwd().resolve()
    )
    plan = _plan_install(
        args.target,
        args.scope,
        project_root,
        http_url=getattr(args, "http_url", None),
    )
    written_paths: list[str] = []

    if args.write:
        for item in plan["files"]:
            path: Path = item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item["content"], encoding="utf-8")
            written_paths.append(str(path))

    payload = {
        "ok": True,
        "target": plan["target"],
        "scope": plan["scope"],
        "dry_run": not bool(args.write),
        "command": plan["command"],
        "args": plan["args"],
        "http_url": plan.get("http_url"),
        "cli_hint": plan["cli_hint"],
        "files": [
            {
                "path": str(f["path"]),
                "kind": f["kind"],
                "written": bool(args.write),
            }
            for f in plan["files"]
        ],
        "snippet": plan["snippet"],
    }
    if args.json_output:
        _print_json(payload)
        return 0

    mode_str = "INSTALLED" if args.write else "DRY-RUN PREVIEW (pass --write to apply)"
    print(f"[{mode_str}] Target: {plan['target']} (scope: {plan['scope']})")
    print()
    print("MCP Configuration Snippet:")
    print(plan["snippet"].rstrip())
    if plan["cli_hint"]:
        print(f"\nEquivalent CLI registration:\n  {plan['cli_hint']}")
    print("\nTarget files:")
    for item in plan["files"]:
        mark = "wrote" if args.write else "would write"
        print(f"  - [{mark}] {item['path']} ({item['kind']})")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool(
        "swarm",
        {
            "action": "doctor",
            "repair": bool(args.repair),
            "home_dir": str(_home_dir()),
        },
    )
    if args.json_output:
        _print_json(res)
        return 0 if res.get("ok", True) else 1

    py_ver = res.get("python_version") or "?"
    sq_ver = res.get("sqlite_version") or "?"
    overall = "HEALTHY" if res.get("ok", True) else "ISSUES DETECTED"
    print(f"Agent Swarm Doctor [{overall}] (Python {py_ver}, SQLite {sq_ver})")
    print()

    rows: list[list[str]] = []
    for chk in res.get("checks", []):
        st = str(chk.get("status") or "ok").upper()
        badge = f"[{st}]"
        rows.append(
            [
                badge,
                str(chk.get("id") or ""),
                str(chk.get("summary") or ""),
                str(chk.get("detail") or ""),
            ]
        )
    if rows:
        print(_format_table(["STATUS", "CHECK", "SUMMARY", "DETAIL"], rows))

    repaired = res.get("repaired") or []
    if repaired:
        print(f"\nRepaired ({len(repaired)}):")
        for item in repaired:
            print(f"  - {item}")
    return 0 if res.get("ok", True) else 1


def _cmd_config(args: argparse.Namespace) -> int:
    op = str(args.op).strip().lower()
    is_apply = op == "apply"
    _, handler, _ = _build_context(
        args,
        auto_daemon=None if is_apply else False,
        auto_web=None if is_apply else False,
    )
    tool_args: dict[str, Any] = {
        "action": "config",
        "op": op,
        "overwrite": bool(args.overwrite),
    }
    if args.file:
        tool_args["config_path"] = args.file
    if op == "export":
        tool_args["write"] = bool(args.file or args.overwrite)

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if op == "init":
        print(f"Initialized swarm configuration template at {res['path']}")
    elif op == "validate":
        cfg = res["config"]
        w_cnt = len(cfg.get("workers") or [])
        c_cnt = len(cfg.get("channels") or [])
        print(
            f"Valid swarm.toml ({res.get('path') or 'inline'}): "
            f"title={cfg.get('title')!r}, channels={c_cnt}, workers={w_cnt}"
        )
    elif op == "apply":
        added = res.get("added_workers") or []
        skipped = res.get("skipped_workers") or []
        print(f"Applied config ({res.get('path') or 'inline'}): {res.get('title')}")
        print(
            f"Workers: +{len(added)} added"
            + (f" ({', '.join(added)})" if added else "")
            + (f", {len(skipped)} existing skipped ({', '.join(skipped)})" if skipped else "")
        )
        print(f"Board:   {res.get('open_board')}")
    elif op == "export":
        if res.get("written") and res.get("path"):
            print(f"Exported swarm configuration to {res['path']}")
        else:
            sys.stdout.write(str(res.get("toml") or ""))
            if not str(res.get("toml") or "").endswith("\n"):
                sys.stdout.write("\n")
    return 0


def _flatten_csv_items(raw_items: Optional[list[str]]) -> list[str]:
    if not raw_items:
        return []
    out: list[str] = []
    for item in raw_items:
        for part in str(item).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in out:
                out.append(cleaned)
    return out


def _cmd_task(args: argparse.Namespace) -> int:
    raw_op = str(args.op or "list").strip().lower()
    op_map = {"add": "create", "show": "get"}
    op = op_map.get(raw_op, raw_op)

    may_dispatch = op in ("create", "update", "done", "dispatch") and not bool(args.no_dispatch)
    _, handler, _ = _build_context(
        args,
        auto_daemon=None if may_dispatch else False,
        auto_web=False,
    )

    tool_args: dict[str, Any] = {
        "action": "task",
        "op": op,
        "auto_dispatch": not bool(args.no_dispatch),
    }

    deps = _flatten_csv_items(args.depends_on)

    if op == "create":
        title = args.title if args.title is not None else args.target_arg
        if title is not None:
            tool_args["title"] = title
        if args.task_id:
            tool_args["task_id"] = args.task_id
        if args.description is not None:
            tool_args["description"] = args.description
        if args.assignee is not None:
            tool_args["assignee"] = args.assignee
        if args.verifier is not None:
            tool_args["verifier"] = args.verifier
        if args.channel is not None:
            tool_args["channel"] = args.channel
        if deps:
            tool_args["depends_on"] = deps
    elif op == "list":
        if args.status:
            tool_args["status"] = args.status
        if args.assignee:
            tool_args["assignee"] = args.assignee
    elif op in ("get", "delete", "done", "fail", "cancel", "update"):
        tid = args.task_id or args.target_arg
        if tid:
            tool_args["task_id"] = tid
        if args.summary is not None:
            tool_args["summary"] = args.summary
        if op == "update":
            if args.title is not None:
                tool_args["title"] = args.title
            if args.description is not None:
                tool_args["description"] = args.description
            if args.status is not None:
                tool_args["status"] = args.status
            if args.assignee is not None:
                tool_args["assignee"] = args.assignee
            if args.verifier is not None:
                tool_args["verifier"] = args.verifier
            if args.channel is not None:
                tool_args["channel"] = args.channel
            if args.depends_on is not None:
                tool_args["depends_on"] = deps

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if op == "create":
        t = res["task"]
        deps_str = ",".join(t.get("depends_on") or []) or "-"
        print(
            f"Created task {t['id']} [{t['status']}]: {t['title']} "
            f"(assignee={t.get('assignee') or '-'}, depends_on={deps_str})"
        )
        for dm in res.get("dispatched") or []:
            print("Dispatched: " + _format_message_line(dm))
        return 0

    if op == "list":
        tasks = res.get("tasks") or []
        if not tasks:
            print("(no tasks)")
            return 0
        rows: list[list[str]] = []
        for t in tasks:
            rows.append(
                [
                    str(t.get("id") or ""),
                    str(t.get("status") or ""),
                    f"@{t['assignee']}" if t.get("assignee") else "-",
                    f"@{t['verifier']}" if t.get("verifier") else "-",
                    ",".join(t.get("depends_on") or []) or "-",
                    f"#{t['result_seq']}" if t.get("result_seq") is not None else "-",
                    str(t.get("title") or ""),
                ]
            )
        print(_format_table(["ID", "STATUS", "ASSIGNEE", "VERIFIER", "DEPENDS_ON", "SEQ", "TITLE"], rows))
        return 0

    if op == "get":
        t = res["task"]
        print(f"Task:        {t['id']}")
        print(f"Title:       {t['title']}")
        print(f"Status:      {t['status']}")
        print(f"Assignee:    {('@' + t['assignee']) if t.get('assignee') else '-'}")
        print(f"Verifier:    {('@' + t['verifier']) if t.get('verifier') else '-'}")
        print(f"Channel:     #{t.get('channel') or 'main'}")
        print(f"Depends On:  {', '.join(t.get('depends_on') or []) or '(none)'}")
        print(f"Dispatched:  {'yes' if t.get('dispatched') else 'no'}")
        if t.get("result_seq") is not None:
            print(f"Result Seq:  #{t['result_seq']}")
        if t.get("result_summary"):
            print(f"Summary:     {t['result_summary']}")
        if t.get("description"):
            print(f"\nDescription:\n{t['description']}")
        return 0

    if op in ("update", "done", "fail", "cancel"):
        t = res["task"]
        print(f"Task {t['id']} -> [{t['status']}]: {t['title']}")
        unblocked = res.get("newly_unblocked") or []
        if unblocked:
            ub_ids = ", ".join(u["id"] for u in unblocked)
            print(f"Unblocked downstream task(s): {ub_ids}")
        for dm in res.get("dispatched") or []:
            print("Dispatched: " + _format_message_line(dm))
        return 0

    if op == "delete":
        print(f"Deleted task {res['task_id']}.")
        return 0

    if op == "dispatch":
        dispatched = res.get("dispatched") or []
        if not dispatched:
            print("No ready pending tasks to dispatch.")
        else:
            for dm in dispatched:
                print("Dispatched: " + _format_message_line(dm))
        return 0

    if op == "graph":
        tasks = res.get("tasks") or []
        layers = res.get("layers") or []
        if not tasks:
            print("(empty task graph)")
            return 0
        by_id = {str(t["id"]): t for t in tasks}
        parts: list[str] = []
        for idx, layer_ids in enumerate(layers):
            entries: list[str] = []
            for tid in layer_ids:
                t = by_id.get(str(tid), {"id": tid, "status": "?", "title": ""})
                who = f" @{t['assignee']}" if t.get("assignee") else ""
                deps_list = t.get("depends_on") or []
                dep_note = f" <- [{','.join(deps_list)}]" if deps_list else ""
                entries.append(f"{tid}[{t.get('status', '?')}{who}]{dep_note}: {t.get('title', '')}")
            prefix = "-> " if idx > 0 else "   "
            parts.append(f"{prefix}Layer {idx}: " + " | ".join(entries))
        print("\n".join(parts))
        return 0

    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "search",
        "query": args.query,
        "include_artifacts": not bool(args.no_artifacts),
        "limit": args.limit,
    }
    if args.channel:
        tool_args["channel"] = args.channel
    if args.sender:
        tool_args["sender"] = args.sender

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    hits = res.get("results") or []
    if not hits:
        print(f"(no search hits for {args.query!r})")
        return 0

    for item in hits:
        if item.get("kind") == "artifact":
            print(f"[artifact] {item.get('artifact_path')}: {item.get('snippet', '')}")
        else:
            ch = item.get("channel") or "main"
            snd = item.get("sender") or "?"
            print(f"#{item.get('seq', '?')} [{ch}] {snd}: {item.get('snippet', '')}")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "stats",
        "limit": args.recent,
    }
    if args.worker:
        tool_args["name"] = args.worker

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    total = int(res.get("total_turns") or 0)
    ok_cnt = int(res.get("ok_turns") or 0)
    fail_cnt = int(res.get("failed_turns") or 0)
    intr_cnt = int(res.get("interrupted_turns") or 0)
    quota_cnt = int(res.get("quota_events") or 0)
    avg_ms = float(res.get("avg_duration_ms") or 0.0)
    total_chars = int(res.get("total_output_chars") or 0)

    print(
        f"Turns: {total} (ok={ok_cnt}, failed={fail_cnt}, interrupted={intr_cnt}, quota={quota_cnt}) | "
        f"Avg Latency: {avg_ms:.1f} ms | Output: {total_chars} chars"
    )
    by_worker = res.get("by_worker") or {}
    if not by_worker:
        print("(no worker turn telemetry recorded yet)")
        return 0

    print()
    rows: list[list[str]] = []
    for w_name, info in sorted(by_worker.items()):
        w_turns = int(info.get("turns", info.get("total_turns", 0)) or 0)
        w_ok = int(info.get("ok", info.get("ok_turns", 0)) or 0)
        w_fail = int(info.get("failed", info.get("failed_turns", 0)) or 0)
        w_intr = int(info.get("interrupted", info.get("interrupted_turns", 0)) or 0)
        w_quota = int(info.get("quota_events", info.get("quota_exhausted", 0)) or 0)
        w_avg = float(info.get("avg_duration_ms", 0.0) or 0.0)
        w_chars = int(info.get("output_chars", info.get("total_output_chars", 0)) or 0)
        rows.append(
            [
                w_name,
                str(w_turns),
                str(w_ok),
                str(w_fail),
                str(w_intr),
                str(w_quota),
                f"{w_avg:.1f}",
                str(w_chars),
            ]
        )
    print(_format_table(["WORKER", "TURNS", "OK", "FAIL", "INTR", "QUOTA", "AVG_MS", "CHARS"], rows))
    return 0


def _cmd_compact(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "compact",
        "keep_recent": args.keep_recent,
        "summary": args.summary or "",
        "preserve_milestones": not bool(args.include_milestones),
    }
    if args.before_seq is not None:
        tool_args["before_seq"] = args.before_seq

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    archived = int(res.get("archived_count") or 0)
    cutoff = res.get("cutoff_seq", 0)
    if archived == 0:
        print(f"No messages eligible for compaction (cutoff <= #{cutoff}).")
    else:
        print(
            f"Compacted {archived} message(s) (seq <= #{cutoff}) -> {res.get('archive_path')} "
            f"(summary post #{res.get('summary_seq')})"
        )
    return 0


def _format_checkpoint_git_summary(cp: dict[str, Any]) -> str:
    git_state = cp.get("git_state")
    if not isinstance(git_state, dict) or not git_state.get("is_git_repo"):
        return "-"
    head_sha = str(git_state.get("head_commit") or "")[:8] or "HEAD"
    wb = git_state.get("worker_branches")
    wb_count = len(wb) if isinstance(wb, dict) else 0
    return f"{head_sha} (+{wb_count} br)" if wb_count else head_sha


def _cmd_checkpoint(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    op = "get" if args.op == "show" else args.op
    cp_id = args.checkpoint_id_flag or args.checkpoint_id

    tool_args: dict[str, Any] = {
        "action": "checkpoint",
        "op": op,
    }
    if cp_id:
        tool_args["checkpoint_id"] = cp_id

    if op == "create":
        tool_args["label"] = args.label or ""
        tool_args["include_git"] = not bool(args.no_git)
    elif op == "restore":
        tool_args["restore_git"] = not bool(args.no_git)
        tool_args["restore_main"] = bool(args.restore_main)
        tool_args["safety_backup"] = not bool(args.no_safety_backup)
        tool_args["post_notice"] = not bool(args.no_notice)

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if op == "create":
        cp = res.get("checkpoint") or {}
        label_suffix = f" — {cp['label']}" if cp.get("label") else ""
        print(
            f"Created checkpoint {cp.get('id')} "
            f"(head=#{cp.get('head_seq', 0)}, members={cp.get('member_count', 0)}, "
            f"tasks={cp.get('task_count', 0)}, git={_format_checkpoint_git_summary(cp)})"
            f"{label_suffix}"
        )
        return 0

    if op == "list":
        checkpoints = res.get("checkpoints") or []
        if not checkpoints:
            print("(no checkpoints saved yet)")
            return 0
        rows: list[list[str]] = []
        for cp in checkpoints:
            rows.append(
                [
                    str(cp.get("id") or ""),
                    f"#{cp.get('head_seq', 0)}",
                    str(cp.get("member_count", 0)),
                    str(cp.get("task_count", 0)),
                    _format_checkpoint_git_summary(cp),
                    str(cp.get("created_at") or ""),
                    str(cp.get("label") or ""),
                ]
            )
        print(_format_table(["ID", "HEAD", "MEMBERS", "TASKS", "GIT", "CREATED_AT", "LABEL"], rows))
        return 0

    if op == "get":
        cp = res.get("checkpoint") or {}
        print(f"Checkpoint:   {cp.get('id')}")
        print(f"Label:        {cp.get('label') or '-'}")
        print(f"Title:        {cp.get('title') or '-'}")
        print(f"Board Head:   #{cp.get('head_seq', 0)}")
        print(f"Members:      {cp.get('member_count', 0)}")
        print(f"Tasks:        {cp.get('task_count', 0)}")
        print(f"Created At:   {cp.get('created_at') or '-'}")
        print(f"Git Snapshot: {_format_checkpoint_git_summary(cp)}")
        git_state = cp.get("git_state")
        if isinstance(git_state, dict) and isinstance(git_state.get("worker_branches"), dict):
            wb = git_state["worker_branches"]
            if wb:
                print("Worker Branches:")
                for w_key, w_info in sorted(wb.items()):
                    if isinstance(w_info, dict):
                        sha = str(w_info.get("commit") or "")[:12]
                        br = w_info.get("branch_name") or "-"
                        print(f"  - @{w_key}: {br} @ {sha}")
        return 0

    if op == "restore":
        restored = res.get("restored") or {}
        safety_id = res.get("safety_checkpoint_id") or "none"
        print(
            f"Restored checkpoint {restored.get('id', cp_id)} "
            f"(head=#{res.get('head_seq', restored.get('head_seq', 0))}, "
            f"safety_backup={safety_id})"
        )
        git_res = res.get("git_restore")
        if isinstance(git_res, dict):
            restored_br = git_res.get("restored_branches") or []
            print(
                f"Git Rollback: {len(restored_br)} worker branch(es) restored, "
                f"main_restored={'yes' if git_res.get('main_restored') else 'no'}"
            )
        return 0

    if op == "delete":
        if res.get("deleted"):
            print(f"Deleted checkpoint {res.get('checkpoint_id', cp_id)}")
        else:
            print(f"Checkpoint not found: {res.get('checkpoint_id', cp_id)}")
        return 0

    return 0


def _cmd_hook(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    op_map = {"create": "add", "show": "get"}
    op = op_map.get(args.op, args.op)
    hook_id = args.hook_id_flag or args.hook_id

    tool_args: dict[str, Any] = {
        "action": "hook",
        "op": op,
    }
    if hook_id:
        tool_args["hook_id"] = hook_id

    if op == "add":
        if args.kind is not None:
            tool_args["kind"] = args.kind
        if args.target is not None:
            tool_args["target"] = args.target
        if args.events is not None:
            tool_args["events"] = args.events
        elif args.event is not None:
            tool_args["events"] = [args.event]
        if args.secret is not None:
            tool_args["secret"] = args.secret
        if args.timeout is not None:
            tool_args["timeout"] = args.timeout
        if args.disabled:
            tool_args["enabled"] = False
    elif op == "list":
        if args.event:
            tool_args["event"] = args.event
    elif op == "update":
        if args.kind is not None:
            tool_args["kind"] = args.kind
        if args.target is not None:
            tool_args["target"] = args.target
        if args.events is not None:
            tool_args["events"] = args.events
        if args.secret is not None:
            tool_args["secret"] = args.secret
        if args.timeout is not None:
            tool_args["timeout"] = args.timeout
        if args.disabled:
            tool_args["enabled"] = False
    elif op == "test":
        tool_args["event"] = args.event or "on_done"
    elif op == "deliveries":
        tool_args["limit"] = args.limit

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if op in ("add", "get", "update", "enable", "disable"):
        h = res.get("hook") or {}
        state = "enabled" if h.get("enabled") else "disabled"
        ev_str = ",".join(str(e) for e in (h.get("events") or []))
        hmac_tag = " [HMAC-SHA256]" if h.get("has_secret") else ""
        print(
            f"Hook {h.get('id')} ({h.get('kind')}, {state}{hmac_tag}): "
            f"events=[{ev_str}] -> {h.get('target')}"
        )
        return 0

    if op == "list":
        hooks = res.get("hooks") or []
        if not hooks:
            print("(no lifecycle hooks registered)")
            return 0
        rows: list[list[str]] = []
        for h in hooks:
            rows.append(
                [
                    str(h.get("id") or ""),
                    str(h.get("kind") or ""),
                    "yes" if h.get("enabled") else "no",
                    "hmac" if h.get("has_secret") else "-",
                    ",".join(str(e) for e in (h.get("events") or [])),
                    f"{float(h.get('timeout_sec') or 10.0):.1f}s",
                    str(h.get("target") or ""),
                ]
            )
        print(_format_table(["ID", "KIND", "ENABLED", "AUTH", "EVENTS", "TIMEOUT", "TARGET"], rows))
        return 0

    if op == "delete":
        if res.get("deleted"):
            print(f"Deleted hook {res.get('hook_id', hook_id)}")
        else:
            print(f"Hook not found: {res.get('hook_id', hook_id)}")
        return 0

    if op in ("test", "deliveries"):
        deliveries = res.get("deliveries") or []
        if not deliveries:
            print("(no hook deliveries recorded)")
            return 0
        rows = []
        for d in deliveries:
            verdict = "OK" if d.get("ok") else "FAIL"
            code = str(d.get("status_code")) if d.get("status_code") is not None else "-"
            err = str(d.get("error") or "")
            rows.append(
                [
                    str(d.get("hook_id") or ""),
                    str(d.get("event") or ""),
                    str(d.get("kind") or ""),
                    verdict,
                    code,
                    f"{int(d.get('duration_ms') or 0)}ms",
                    err[:60] if err else str(d.get("created_at") or ""),
                ]
            )
        print(_format_table(["HOOK_ID", "EVENT", "KIND", "STATUS", "CODE", "DURATION", "DETAIL"], rows))
        return 0

    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool(
        "swarm",
        {
            "action": "benchmark",
            "message_count": args.message_count,
            "reader_threads": args.reader_threads,
        },
    )
    if args.json_output:
        _print_json(res)
        return 0

    rows = [
        ["Messages", str(res.get("message_count", args.message_count))],
        ["Reader Threads", str(res.get("reader_threads", args.reader_threads))],
        ["FTS5 Full-Text Index", "enabled" if res.get("fts5_enabled") else "fallback"],
        ["Write Throughput", f"{res.get('write_msgs_per_sec', 0)} msgs/sec"],
        ["Write Latency (p50 / p95)", f"{res.get('write_p50_ms', 0)} ms / {res.get('write_p95_ms', 0)} ms"],
        ["Point-Read Throughput", f"{res.get('point_read_ops_per_sec', 0)} ops/sec"],
        ["FTS5 Search Throughput", f"{res.get('fts_search_ops_per_sec', 0)} ops/sec"],
        ["Online Checkpoint Backup", f"{res.get('checkpoint_ms', 0)} ms"],
        ["Total Benchmark Elapsed", f"{res.get('total_elapsed_ms', 0)} ms"],
    ]
    print(_format_table(["METRIC", "VALUE"], rows))
    return 0


def _cmd_memory(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    op_map = {"put": "set", "show": "get"}
    op = op_map.get(args.op, args.op)

    tool_args: dict[str, Any] = {
        "action": "memory",
        "op": op,
    }
    if args.namespace is not None:
        tool_args["namespace"] = args.namespace

    if op == "set":
        if not args.arg1:
            raise ValueError("Memory 'key' is required for 'agent-swarm memory set <key> <value>'")
        val = args.value_flag if args.value_flag is not None else args.arg2
        if val is None:
            raise ValueError("Memory 'value' is required for 'agent-swarm memory set <key> <value>'")
        tool_args["key"] = args.arg1
        tool_args["value"] = val
        if args.pin_flag and args.unpin_flag:
            raise ValueError("Cannot pass both --pin and --unpin")
        if args.pin_flag or args.pinned_only:
            tool_args["pinned"] = True
        elif args.unpin_flag:
            tool_args["pinned"] = False
        if args.tags is not None:
            tool_args["tags"] = args.tags
        if args.source_seq is not None:
            tool_args["source_seq"] = args.source_seq
    elif op in ("get", "delete"):
        if not args.arg1:
            raise ValueError(f"Memory 'key' is required for 'agent-swarm memory {op} <key>'")
        tool_args["key"] = args.arg1
    elif op == "list":
        if args.pinned_only or args.pin_flag:
            tool_args["pinned"] = True
        if args.tags:
            first_tag = str(args.tags[0]).split(",")[0].strip()
            if first_tag:
                tool_args["tag"] = first_tag
        tool_args["limit"] = args.limit
    elif op == "search":
        if not args.arg1:
            raise ValueError("Search 'query' is required for 'agent-swarm memory search <query>'")
        tool_args["query"] = args.arg1
        tool_args["limit"] = args.limit

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if op == "set":
        e = res.get("entry") or {}
        pin_badge = " [PINNED]" if e.get("pinned") else ""
        tags_str = f" tags=[{','.join(e.get('tags') or [])}]" if e.get("tags") else ""
        print(
            f"Saved memory {e.get('namespace', 'global')}/{e.get('key')} "
            f"(v{e.get('version', 1)}{pin_badge}){tags_str}: {e.get('value')}"
        )
        return 0

    if op == "get":
        if not res.get("found") or not res.get("entry"):
            ns_disp = args.namespace or "global"
            print(f"(memory entry not found: {ns_disp}/{args.arg1})")
            return 0
        e = res["entry"]
        pin_badge = "yes" if e.get("pinned") else "no"
        tags_str = ", ".join(e.get("tags") or []) or "-"
        print(f"Key:        {e.get('namespace', 'global')}/{e.get('key')} (v{e.get('version', 1)})")
        print(f"Pinned:     {pin_badge}")
        print(f"Author:     @{e.get('author', 'coordinator')}")
        print(f"Tags:       {tags_str}")
        if e.get("source_seq") is not None:
            print(f"Source Seq: #{e.get('source_seq')}")
        print(f"Updated At: {e.get('updated_at') or '-'}")
        print(f"Value:      {e.get('value')}")
        return 0

    if op in ("list", "search"):
        entries = res.get("entries") or []
        if not entries:
            print("(no matching memory entries)")
            return 0
        rows: list[list[str]] = []
        for e in entries:
            val_preview = str(e.get("value") or "").replace("\n", " ")
            if len(val_preview) > 64:
                val_preview = val_preview[:61] + "..."
            rows.append(
                [
                    f"{e.get('namespace', 'global')}/{e.get('key')}",
                    f"v{e.get('version', 1)}",
                    "PIN" if e.get("pinned") else "-",
                    f"@{e.get('author', 'coordinator')}",
                    ",".join(e.get("tags") or []) or "-",
                    val_preview,
                ]
            )
        print(_format_table(["NAMESPACE/KEY", "VER", "PIN", "AUTHOR", "TAGS", "VALUE"], rows))
        return 0

    if op == "delete":
        ns_disp = res.get("namespace") or "global"
        key_disp = res.get("key") or args.arg1
        if res.get("deleted"):
            print(f"Deleted memory {ns_disp}/{key_disp}")
        else:
            print(f"Memory entry not found: {ns_disp}/{key_disp}")
        return 0

    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    tool_args: dict[str, Any] = {
        "action": "export",
        "format": args.format,
    }
    if args.output:
        tool_args["output_path"] = args.output

    res = handler.handle_tool("swarm", tool_args)
    if args.json_output:
        _print_json(res)
        return 0

    if res.get("path"):
        print(f"Exported {res.get('format')} report ({res.get('bytes', 0)} bytes) to {res['path']}")
    else:
        content = str(res.get("content") or "")
        sys.stdout.write(content)
        if content and not content.endswith("\n"):
            sys.stdout.write("\n")
    return 0


def _cmd_check_merge(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool("swarm", {"action": "check_merge", "name": args.name})
    can_merge = bool(res.get("can_merge", True))
    if args.json_output:
        _print_json(res)
        return 0 if can_merge else 2

    verdict = "READY TO MERGE" if can_merge else "CONFLICTS PREDICTED"
    print(f"[{verdict}] @{res.get('worker', args.name)} ({res.get('branch_name') or res.get('mode', 'inherit')})")
    print(
        f"Commits: +{res.get('commits_ahead', 0)} ahead / -{res.get('commits_behind', 0)} behind | "
        f"fast_forward={'yes' if res.get('fast_forward') else 'no'}"
    )
    if res.get("summary"):
        print(f"Summary: {res['summary']}")

    conflicts = res.get("conflicting_files") or []
    if conflicts:
        print(f"\nConflicting Files ({len(conflicts)}):")
        for path_str in conflicts:
            print(f"  - {path_str}")
    return 0 if can_merge else 2


def _cmd_tui(args: argparse.Namespace) -> int:
    from agent_swarm.tui import render_tui_snapshot, run_curses_tui

    store, handler, repo_root = _build_context(args, auto_daemon=False, auto_web=False)
    if args.snapshot or not sys.stdin.isatty() or not sys.stdout.isatty():
        snap = render_tui_snapshot(
            store,
            channel=args.channel,
            selected_worker=args.worker,
            width=args.width,
            height=args.height,
            repo_root=repo_root,
        )
        if args.json_output:
            _print_json(
                {
                    "ok": True,
                    "width": args.width,
                    "height": args.height,
                    "channel": args.channel,
                    "snapshot": snap,
                }
            )
        else:
            print(snap)
        return 0

    return run_curses_tui(
        store,
        handler,
        initial_channel=args.channel,
        selected_worker=args.worker,
        refresh_sec=args.refresh,
    )


def _cmd_swarms(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool(
        "swarm",
        {"action": "swarms", "prune": not bool(args.no_prune)},
    )
    if args.json_output:
        _print_json(res)
        return 0

    swarms = res.get("swarms") or []
    if not swarms:
        print("(no registered local swarms found)")
        return 0

    current_db = str(res.get("current_db") or "")
    rows: list[list[str]] = []
    for item in swarms:
        db_str = str(item.get("db_path") or "")
        marker = "* " if db_str == current_db else "  "
        title = marker + str(item.get("title") or "(untitled)")
        head = f"#{item.get('head_seq', 0)}"
        mc = item.get("member_counts") or {}
        if isinstance(mc, dict) and mc:
            active_cnt = int(mc.get("working", 0) or 0) + int(mc.get("waiting", 0) or 0)
            workers_str = f"{active_cnt} active ({int(mc.get('working', 0) or 0)} run)"
        else:
            workers_str = "-"
        runner_str = (
            f"up({item.get('runner_pid')})"
            if item.get("runner_alive")
            else "down"
        )
        auth_str = "bearer" if item.get("auth_enabled") else "local"
        web_str = str(item.get("web_url") or "-")
        rows.append([title, head, workers_str, runner_str, auth_str, web_str, db_str])
    print(_format_table(["TITLE", "HEAD", "WORKERS", "RUNNER", "AUTH", "WEB_URL", "DB_PATH"], rows))
    return 0


def _cmd_auth(args: argparse.Namespace) -> int:
    _, handler, _ = _build_context(args, auto_daemon=False, auto_web=False)
    res = handler.handle_tool(
        "swarm",
        {
            "action": "auth",
            "op": args.op,
            "reveal": bool(args.reveal),
        },
    )
    if args.json_output:
        _print_json(res)
        return 0

    state = "ENABLED" if res.get("auth_enabled") else "DISABLED"
    print(f"Bearer Authentication: {state}")
    tok = res.get("token")
    if tok:
        print(f"Token:                 {tok}")
        if args.reveal or args.op in ("enable", "rotate"):
            print(f"\nExport for HTTP MCP / API clients:\n  export SWARM_AUTH_TOKEN={shlex.quote(str(tok))}")
        else:
            print("Tip: pass --reveal to print the full token.")
    else:
        print("Token:                 (not generated yet; run 'agent-swarm auth enable')")
    return 0


# ----------------------------------------------------------------------
# Entrypoint
# ----------------------------------------------------------------------


def main(argv: Optional[list[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    passthrough_cmd: list[str] = []
    if "--" in raw_argv:
        sep_idx = raw_argv.index("--")
        passthrough_cmd = raw_argv[sep_idx + 1 :]
        raw_argv = raw_argv[:sep_idx]

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    setattr(args, "_passthrough_cmd", passthrough_cmd)
    opened_stores: list[Any] = []
    setattr(args, "_opened_stores", opened_stores)

    if not args.subcommand:
        parser.print_help()
        return 0

    dispatch = {
        "init": _cmd_init,
        "up": _cmd_up,
        "down": _cmd_down,
        "status": _cmd_status,
        "models": _cmd_models,
        "watch": _cmd_watch,
        "title": _cmd_title,
        "add": _cmd_add,
        "join": _cmd_join,
        "leave": _cmd_leave,
        "post": _cmd_post,
        "read": _cmd_read,
        "wait": _cmd_wait,
        "model": _cmd_model,
        "interrupt": _cmd_interrupt,
        "timeline": _cmd_timeline,
        "supervise": _cmd_supervise,
        "kill": _cmd_kill,
        "merge": _cmd_merge,
        "check-merge": _cmd_check_merge,
        "policy": _cmd_policy,
        "verify": _cmd_verify,
        "diff": _cmd_diff,
        "logs": _cmd_logs,
        "preset": _cmd_preset,
        "channel": _cmd_channel,
        "plan": _cmd_plan,
        "mcp": _cmd_mcp,
        "web": _cmd_web,
        "install": _cmd_install,
        "doctor": _cmd_doctor,
        "config": _cmd_config,
        "task": _cmd_task,
        "search": _cmd_search,
        "stats": _cmd_stats,
        "compact": _cmd_compact,
        "checkpoint": _cmd_checkpoint,
        "hook": _cmd_hook,
        "memory": _cmd_memory,
        "benchmark": _cmd_benchmark,
        "export": _cmd_export,
        "tui": _cmd_tui,
        "swarms": _cmd_swarms,
        "auth": _cmd_auth,
    }

    fn = dispatch.get(args.subcommand)
    if fn is None:
        parser.error(f"Unknown subcommand: {args.subcommand}")
        return 2

    try:
        return fn(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if getattr(args, "json_output", False):
            _print_json(
                {
                    "ok": False,
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                }
            )
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        for st in opened_stores:
            if hasattr(st, "close"):
                try:
                    st.close()
                except Exception:
                    pass


if __name__ == "__main__":
    raise SystemExit(main())
