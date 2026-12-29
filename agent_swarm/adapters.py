from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence, Tuple, Type, Union

if TYPE_CHECKING:
    from agent_swarm.protocol import MemberRecord, MessageRecord
    from agent_swarm.store import SwarmStore


PACKAGE_ROOT: Path = Path(__file__).resolve().parent.parent

_STANDARD_GUI_PATH_DIRS: Tuple[str, ...] = (
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    "~/.local/bin",
    "~/.cargo/bin",
    "~/.npm-global/bin",
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
)

_CODEX_APP_BUNDLE_CANDIDATES: Tuple[str, ...] = (
    "/Applications/Codex.app/Contents/Resources/codex",
    "/Applications/Codex.app/Contents/MacOS/codex",
    "/Applications/Codex.app/Contents/Resources/bin/codex",
    "~/Applications/Codex.app/Contents/Resources/codex",
)

_QUOTA_PATTERNS = (
    "quota",
    "rate_limit",
    "rate limit",
    "429",
    "insufficient_quota",
    "too many requests",
    "resource_exhausted",
    "usage limit",
)

_RESUME_ERROR_HINTS = (
    "unknown argument",
    "unrecognized argument",
    "unexpected argument",
    "invalid subcommand",
    "unknown option",
    "session not found",
    "thread not found",
    "no such session",
    "could not resume",
    "--fork-session",
)

_WRITE_DIRECTIVE_RE = re.compile(r"(?:^|\n|\s)write:([^\s:]+):([^\n]+)")
_APPEND_DIRECTIVE_RE = re.compile(r"(?:^|\n|\s)append:([^\s:]+):([^\n]+)")
_SLEEP_DIRECTIVE_RE = re.compile(r"(?:^|\n|\s)sleep:([0-9]+(?:\.[0-9]+)?)")
_QUOTA_FAIL_DIRECTIVE_RE = re.compile(r"(?:^|\n|\s)quota_fail:([^\n]*)")
_FAIL_DIRECTIVE_RE = re.compile(r"(?:^|\n|\s)fail:([^\n]*)")
_SCREENSHOT_DIRECTIVE_RE = re.compile(
    r"(?:^|\n|\s)screenshot:([^\n|]+)(?:\|([^\n]*))?",
    re.IGNORECASE,
)
_TARGET_DIRECTIVE_RE = re.compile(
    r"(?:reply|handoff|notify):@([a-z0-9][a-z0-9_-]{0,23})",
    re.IGNORECASE,
)
_NATURAL_TARGET_RE = re.compile(
    r"(?:report(?:\s+back)?\s+to|handoff\s+to|notify|post(?:\s+to)?)\s+[`\"']*@([a-z0-9][a-z0-9_-]{0,23})",
    re.IGNORECASE,
)
_TASK_TAG_RE = re.compile(r"\[task:([a-z0-9][a-z0-9_-]{0,31})\]", re.IGNORECASE)

ProcessStartCallback = Callable[[subprocess.Popen[Any]], None]


@dataclass
class AdapterResult:
    ok: bool
    output: str
    session_id: Optional[str] = None
    error: Optional[str] = None
    quota_exhausted: bool = False
    returncode: int = 0

    @property
    def output_text(self) -> str:
        return self.output


_EXEC_LOCAL = threading.local()


def build_gui_safe_path(
    existing_path: Optional[str] = None,
    extra_dirs: Optional[Sequence[Union[str, Path]]] = None,
) -> str:
    """Builds a deduplicated PATH safe for macOS GUI-launched apps (e.g. Codex.app from Dock)."""
    base_path = os.environ.get("PATH", "") if existing_path is None else existing_path
    ordered: List[str] = []
    seen = set()

    def _add(entry: str) -> None:
        cleaned = os.path.expanduser(entry.strip())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)

    if extra_dirs:
        for d in extra_dirs:
            _add(str(d))

    if base_path:
        for segment in base_path.split(os.pathsep):
            _add(segment)

    for std_dir in _STANDARD_GUI_PATH_DIRS:
        _add(std_dir)

    return os.pathsep.join(ordered)


def get_worker_log_path(db_path: Union[str, Path], worker_name: str) -> Path:
    if worker_name != "coordinator":
        from agent_swarm.protocol import validate_member_name

        worker_name = validate_member_name(worker_name)
    resolved_db = Path(db_path).expanduser().resolve()
    logs_dir = (resolved_db.parent / "logs").resolve()
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = (logs_dir / f"{worker_name}.log").resolve()
    if log_path.parent != logs_dir:
        raise ValueError(f"Invalid worker log path for {worker_name!r}")
    return log_path


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_quota_error(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    return any(token in lowered for token in _QUOTA_PATTERNS)


def resolve_cli_bin(repo_root: Optional[Union[str, Path]] = None) -> Path:
    if repo_root is not None:
        candidate = Path(repo_root).expanduser().resolve() / "bin" / "agent-swarm"
        if candidate.exists():
            return candidate
    pkg_bin = PACKAGE_ROOT / "bin" / "agent-swarm"
    if pkg_bin.exists():
        return pkg_bin
    which_bin = shutil.which("agent-swarm", path=build_gui_safe_path())
    if which_bin:
        return Path(which_bin)
    return pkg_bin


_MAX_PINNED_MEMORY_PROMPT_CHARS = 4000


def _format_pinned_memories_block(
    pinned_memories: Sequence[Any],
    max_chars: int = _MAX_PINNED_MEMORY_PROMPT_CHARS,
) -> List[str]:
    header = "## Pinned Team Knowledge & Architectural Decisions"
    trunc_notice = "- ...(additional pinned memories truncated to fit 4,000-char prompt budget)"
    budget = max(256, int(max_chars))
    used = len(header) + 1
    entry_lines: List[str] = []

    for item in pinned_memories:
        if isinstance(item, dict):
            ns = str(item.get("namespace") or "global").strip() or "global"
            key = str(item.get("key") or "").strip()
            raw_ver = item.get("version")
            val = str(item.get("value") if item.get("value") is not None else "").strip()
        else:
            ns = str(getattr(item, "namespace", None) or "global").strip() or "global"
            key = str(getattr(item, "key", "") or "").strip()
            raw_ver = getattr(item, "version", 1)
            raw_val = getattr(item, "value", "")
            val = str(raw_val if raw_val is not None else "").strip()

        if not key:
            continue
        try:
            ver = int(raw_ver) if raw_ver is not None else 1
        except (TypeError, ValueError):
            ver = 1

        normalized_val = " ".join(val.splitlines()).strip()
        line = f"- [{ns}/{key} v{ver}]: {normalized_val}"

        if used + len(line) + 1 <= budget:
            entry_lines.append(line)
            used += len(line) + 1
            continue

        remaining = budget - used - len(trunc_notice) - 2
        prefix = f"- [{ns}/{key} v{ver}]: "
        if remaining > len(prefix) + 12:
            allowed_val = remaining - len(prefix) - 3
            entry_lines.append(f"{prefix}{normalized_val[:allowed_val].rstrip()}...")
            used += len(entry_lines[-1]) + 1
        if used + len(trunc_notice) + 1 <= budget:
            entry_lines.append(trunc_notice)
        break

    if not entry_lines:
        return []
    return ["", header, *entry_lines]


def build_worker_prompt(
    member: MemberRecord,
    unread: List[MessageRecord],
    db_path: Optional[Union[str, Path]] = None,
    cli_bin: Optional[Union[str, Path]] = None,
    warm_context: Optional[str] = None,
    policy: Optional[Dict[str, Any]] = None,
    pinned_memories: Optional[Sequence[Any]] = None,
) -> str:
    resolved_db = (
        Path(db_path)
        if db_path is not None
        else Path(
            os.environ.get("SWARM_DB", "").strip()
            or (Path(member.workspace_path or os.getcwd()) / ".swarm" / "swarm.db")
        )
    )
    resolved_cli = Path(cli_bin) if cli_bin is not None else resolve_cli_bin()
    db_str = str(resolved_db.expanduser().resolve())
    cli_str = str(resolved_cli)
    workspace_str = member.workspace_path or os.getcwd()
    channels = list(dict.fromkeys(["main", *(member.channels or [])]))
    latest_seq = unread[-1].seq if unread else member.last_seen_seq

    lines: List[str] = [
        f"You are @{member.name}, an autonomous worker agent in an agent-swarm session.",
        "",
        "## Swarm Identity & Workspace",
        f"- Agent Name: @{member.name}",
        f"- Driver: {member.driver}" + (f" (model: {member.model})" if member.model else ""),
        f"- Workspace Mode: {member.workspace_mode}",
        f"- Assigned Workspace: {workspace_str}",
        f"- Subscribed Channels: {', '.join('#' + c for c in channels)}",
    ]
    if member.branch_name:
        lines.append(
            f"- Isolated Git Branch: {member.branch_name} "
            "(commit your edits inside your assigned workspace before reporting [done])"
        )

    if member.brief:
        lines.extend(
            [
                "",
                "## Initial Assignment Brief",
                member.brief.strip(),
            ]
        )

    lines.extend(
        [
            "",
            "## How to Communicate on the Shared Message Board",
            "You can post and read board messages using EITHER the Shell CLI OR MCP tools:",
            "1. Shell CLI:",
            f'   - Post a message: {shlex.quote(cli_str)} --db {shlex.quote(db_str)} post --as {shlex.quote(member.name)} "@peer [done] concise summary"',
            f"   - Read recent posts: {shlex.quote(cli_str)} --db {shlex.quote(db_str)} read --as {shlex.quote(member.name)} --since {member.last_seen_seq}",
            f"   - Point-read specific #seq posts: {shlex.quote(cli_str)} --db {shlex.quote(db_str)} read --seq N",
            "2. MCP Tools (if connected):",
            '   - post_message(text="@peer [done] concise summary", channel="main")',
            f"   - read_board(since={member.last_seen_seq}) or exact point-read read_board(seqs=[...])",
            "",
            "## @mention Doorbell & Visual Timeline Discipline",
            "- Every @name mention wakes that agent. Mention ONLY the next peer who needs to act (e.g. @verifier or @coordinator).",
            "- Do NOT send greetings or 'acknowledged' messages; execute the requested work and post concrete results.",
            "- Reference earlier messages by sequence number (e.g. #3) and use read_board(seqs=[3]) / `agent-swarm read --seq 3` instead of re-quoting.",
            "- When capturing UI screenshots or saved reports, include `Screenshot: <path> | <caption>` (or `Artifact: <path> | <caption>`) on its own line in your post.",
            "- When an unread message contains `[task:<id>]`, include `[task:<id>]` in your `[done]` handoff post (e.g. \"@verifier [done] [task:t-1] <summary>\").",
            f'- Start your final deliverable post with [done] right after the @mention (e.g. "@verifier [done] <summary>" or "@coordinator [done] <summary>").',
        ]
    )

    if isinstance(policy, dict) and (policy.get("owned_paths") or policy.get("verify_cmd")):
        owned_list = [str(p).strip() for p in (policy.get("owned_paths") or []) if str(p).strip()]
        v_cmd = str(policy.get("verify_cmd") or "").strip()
        lines.extend(
            [
                "",
                "## Enforced File-Scope & Verification Guardrails",
            ]
        )
        if owned_list:
            lines.append(
                f"- Allowed File Globs (`owned_paths`): {', '.join(owned_list)} "
                "(DO NOT modify any file outside your owned globs; out-of-scope edits block merge!)"
            )
        if v_cmd:
            lines.append(
                f"- Pre-Merge Verification Gate (`verify_cmd`): `{v_cmd}` "
                "(ensure this verification command exits 0 in your workspace before posting [done]!)"
            )

    if pinned_memories:
        lines.extend(_format_pinned_memories_block(pinned_memories))

    if warm_context and warm_context.strip():
        lines.extend(
            [
                "",
                "## Warm Context / Handoff Memory",
                warm_context.strip(),
            ]
        )

    lines.extend(
        [
            "",
            f"## Unread Board Messages Waking You (up to #{latest_seq})",
        ]
    )

    if unread:
        for msg in unread:
            lines.append(f"#{msg.seq} [{msg.channel}] {msg.sender}: {msg.text}")
    else:
        lines.append("(No unread messages)")

    return "\n".join(lines) + "\n"


class BaseAdapter:
    driver_name: str = "base"
    default_binary: Optional[str] = None
    env_override_var: Optional[str] = None
    default_models: Sequence[str] = ()
    app_bundle_candidates: Sequence[str] = ()
    description: str = ""

    @staticmethod
    def _is_executable_file(path_str: str) -> bool:
        try:
            return os.path.isfile(path_str) and os.access(path_str, os.X_OK)
        except OSError:
            return False

    def resolve_binary_path(self) -> Optional[str]:
        gui_path = build_gui_safe_path()
        if self.env_override_var:
            override = os.environ.get(self.env_override_var, "").strip()
            if override:
                tokens = shlex.split(override)
                if tokens:
                    first = os.path.expanduser(tokens[0])
                    if self._is_executable_file(first):
                        return first
                    found = shutil.which(first, path=gui_path)
                    if found:
                        return found

        if self.default_binary:
            found = shutil.which(self.default_binary, path=gui_path)
            if found:
                return found

        for raw_candidate in self.app_bundle_candidates:
            candidate = os.path.expanduser(raw_candidate)
            if self._is_executable_file(candidate):
                return candidate

        return None

    def resolve_command_prefix(self) -> List[str]:
        if self.env_override_var:
            override = os.environ.get(self.env_override_var, "").strip()
            if override:
                tokens = shlex.split(override)
                if tokens:
                    first = os.path.expanduser(tokens[0])
                    if not os.path.isabs(first):
                        resolved = shutil.which(first, path=build_gui_safe_path())
                        if resolved:
                            tokens[0] = resolved
                    else:
                        tokens[0] = first
                return tokens

        resolved_bin = self.resolve_binary_path()
        if resolved_bin:
            return [resolved_bin]
        if self.default_binary:
            return [self.default_binary]
        return []

    def resolve_timeout(self, timeout: Optional[float] = None) -> Optional[float]:
        if timeout is not None:
            return timeout
        raw = os.environ.get("SWARM_WORKER_TIMEOUT", "").strip()
        if raw:
            try:
                val = float(raw)
                if val > 0:
                    return val
            except ValueError:
                pass
        return 600.0

    def resolve_workspace(
        self,
        member: MemberRecord,
        repo_root: Optional[Union[str, Path]] = None,
    ) -> Path:
        if member.workspace_path:
            ws = Path(member.workspace_path).expanduser().resolve()
        elif repo_root is not None:
            ws = Path(repo_root).expanduser().resolve()
        else:
            ws = Path.cwd().resolve()
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def resolve_db_for_logs(
        self,
        ws_path: Path,
        store: Optional[SwarmStore] = None,
    ) -> Path:
        override_db = getattr(_EXEC_LOCAL, "db_path", None)
        if override_db is not None:
            return Path(override_db).expanduser().resolve()
        if store is not None:
            return Path(store.db_path).expanduser().resolve()
        env_db = os.environ.get("SWARM_DB", "").strip()
        if env_db:
            return Path(env_db).expanduser().resolve()
        return (ws_path / ".swarm" / "swarm.db").resolve()

    def resolve_pinned_memories(
        self,
        store: Optional[SwarmStore] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> List[Any]:
        if pinned_memories is not None:
            return list(pinned_memories)
        if store is not None and hasattr(store, "list_memory"):
            try:
                return list(store.list_memory(pinned_only=True, limit=50))
            except Exception:
                return []
        return []

    def execute(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        workspace_path: Optional[Union[str, Path]] = None,
        db_path: Optional[Union[str, Path]] = None,
        *,
        store: Optional[SwarmStore] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        prev_db = getattr(_EXEC_LOCAL, "db_path", None)
        try:
            if db_path is not None:
                _EXEC_LOCAL.db_path = db_path
            eff_member = (
                replace(member, workspace_path=str(workspace_path))
                if workspace_path is not None and not member.workspace_path
                else member
            )
            return self.run(
                eff_member,
                unread,
                store=store,
                repo_root=workspace_path,
                timeout=timeout,
                warm_context=warm_context,
                fork_session_id=fork_session_id,
                on_process_start=on_process_start,
                policy=policy,
                pinned_memories=pinned_memories,
            )
        finally:
            _EXEC_LOCAL.db_path = prev_db

    def build_env(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        db_path: Path,
        repo_root: Optional[Union[str, Path]] = None,
    ) -> Dict[str, str]:
        env = dict(os.environ)
        resolved_db = Path(db_path).expanduser().resolve()
        ws_path = self.resolve_workspace(member, repo_root)

        env["SWARM_DB"] = str(resolved_db)
        env["SWARM_AGENT_NAME"] = member.name
        env["SWARM_ROLE"] = "coordinator" if member.name == "coordinator" else "worker"
        env["SWARM_WORKSPACE"] = str(ws_path)
        env["SWARM_UNREAD_JSON"] = json.dumps(
            [m.to_dict() for m in unread],
            ensure_ascii=False,
        )

        path_entries: List[str] = []
        if repo_root is not None:
            repo_bin = Path(repo_root).expanduser().resolve() / "bin"
            if repo_bin.exists():
                path_entries.append(str(repo_bin))
        pkg_bin = PACKAGE_ROOT / "bin"
        if pkg_bin.exists() and str(pkg_bin) not in path_entries:
            path_entries.append(str(pkg_bin))

        env["PATH"] = build_gui_safe_path(
            existing_path=env.get("PATH", ""),
            extra_dirs=path_entries,
        )

        existing_py = env.get("PYTHONPATH", "")
        pkg_root_str = str(PACKAGE_ROOT)
        if not existing_py:
            env["PYTHONPATH"] = pkg_root_str
        elif pkg_root_str not in existing_py.split(os.pathsep):
            env["PYTHONPATH"] = f"{pkg_root_str}{os.pathsep}{existing_py}"

        return env

    def _run_subprocess_streaming(
        self,
        cmd: List[str],
        *,
        cwd: Path,
        env: Dict[str, str],
        log_path: Path,
        max_unread_seq: int,
        timeout: Optional[float],
        stdin_text: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        write_turn_header: bool = True,
        write_turn_footer: bool = True,
    ) -> Tuple[int, str, str]:
        """Executes a worker subprocess in its own process group while streaming stdout/stderr live."""
        log_lock = threading.Lock()
        stdout_chunks: List[str] = []
        stderr_chunks: List[str] = []

        with open(log_path, "a", encoding="utf-8") as log_fh:
            if write_turn_header:
                log_fh.write(f"=== Turn start {_utc_iso_now()} (seq #{max_unread_seq}) ===\n")
                log_fh.flush()

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(cwd),
                    env=env,
                    stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    start_new_session=(os.name != "nt"),
                )
            except FileNotFoundError as exc:
                msg = f"Executable not found ({cmd[0]}): {exc}\n"
                log_fh.write(f"[stderr] {msg}")
                if write_turn_footer:
                    log_fh.write("=== Turn end (rc=127) ===\n")
                log_fh.flush()
                raise
            except OSError as exc:
                msg = f"Failed to start command ({cmd[0]}): {exc}\n"
                log_fh.write(f"[stderr] {msg}")
                if write_turn_footer:
                    log_fh.write("=== Turn end (rc=127) ===\n")
                log_fh.flush()
                raise

            if on_process_start is not None:
                try:
                    on_process_start(proc)
                except Exception:
                    pass

            def _feed_stdin() -> None:
                if proc.stdin is None:
                    return
                try:
                    if stdin_text:
                        proc.stdin.write(stdin_text)
                        proc.stdin.flush()
                except OSError:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

            def _drain(pipe: Optional[IO[str]], sink: List[str], prefix: str) -> None:
                if pipe is None:
                    return
                try:
                    for line in iter(pipe.readline, ""):
                        sink.append(line)
                        with log_lock:
                            out_line = f"{prefix}{line}" if prefix else line
                            if not out_line.endswith("\n"):
                                out_line += "\n"
                            log_fh.write(out_line)
                            log_fh.flush()
                finally:
                    try:
                        pipe.close()
                    except OSError:
                        pass

            stdin_thread: Optional[threading.Thread] = None
            if stdin_text is not None:
                stdin_thread = threading.Thread(target=_feed_stdin, daemon=True)
                stdin_thread.start()

            out_thread = threading.Thread(
                target=_drain,
                args=(proc.stdout, stdout_chunks, ""),
                daemon=True,
            )
            err_thread = threading.Thread(
                target=_drain,
                args=(proc.stderr, stderr_chunks, "[stderr] "),
                daemon=True,
            )
            out_thread.start()
            err_thread.start()

            try:
                returncode = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    if os.name != "nt":
                        os.killpg(proc.pid, 9)
                    else:
                        proc.kill()
                except OSError:
                    proc.kill()
                proc.wait()
                out_thread.join(timeout=2.0)
                err_thread.join(timeout=2.0)
                if stdin_thread is not None:
                    stdin_thread.join(timeout=1.0)
                with log_lock:
                    log_fh.write(f"[stderr] Worker timed out after {timeout}s\n")
                    if write_turn_footer:
                        log_fh.write("=== Turn end (rc=124) ===\n")
                    log_fh.flush()
                raise
            finally:
                if proc.poll() is None:
                    try:
                        if os.name != "nt":
                            os.killpg(proc.pid, 9)
                        else:
                            proc.kill()
                    except OSError:
                        proc.kill()
                    proc.wait()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass

            out_thread.join(timeout=5.0)
            err_thread.join(timeout=5.0)
            if stdin_thread is not None:
                stdin_thread.join(timeout=1.0)

            if write_turn_footer:
                with log_lock:
                    log_fh.write(f"=== Turn end (rc={returncode}) ===\n")
                    log_fh.flush()

        return returncode, "".join(stdout_chunks), "".join(stderr_chunks)

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        raise NotImplementedError


class CodexAdapter(BaseAdapter):
    driver_name = "codex"
    default_binary = "codex"
    env_override_var = "SWARM_CODEX_CMD"
    default_models = ("gpt-5-codex", "gpt-5", "o3")
    app_bundle_candidates = _CODEX_APP_BUNDLE_CANDIDATES
    description = "OpenAI Codex CLI / Codex.app headless exec & resume driver"

    def build_command(
        self,
        member: MemberRecord,
        prompt: str,
        workspace_path: Union[str, Path],
        *,
        resume: bool = True,
    ) -> List[str]:
        prefix = self.resolve_command_prefix()
        if resume and member.session_id:
            cmd = [
                *prefix,
                "exec",
                "resume",
                member.session_id,
                "--full-auto",
                "--json",
            ]
            if member.model:
                cmd.extend(["-m", member.model])
            cmd.append(prompt)
            return cmd

        cmd = [
            *prefix,
            "exec",
            "--skip-git-repo-check",
            "--full-auto",
            "--json",
        ]
        if member.model:
            cmd.extend(["-m", member.model])
        cmd.extend(["-C", str(workspace_path), prompt])
        return cmd

    @staticmethod
    def _extract_text_from_item(item: Any) -> List[str]:
        texts: List[str] = []
        if isinstance(item, dict):
            item_type = str(item.get("type") or "")
            if item_type in ("", "agent_message", "assistant_message", "message", "output_text", "text"):
                if isinstance(item.get("text"), str) and item["text"].strip():
                    texts.append(item["text"].strip())
                content = item.get("content")
                if isinstance(content, str) and content.strip():
                    texts.append(content.strip())
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip():
                            texts.append(part["text"].strip())
                        elif isinstance(part, str) and part.strip():
                            texts.append(part.strip())
        return texts

    def parse_output(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        previous_session_id: Optional[str] = None,
    ) -> AdapterResult:
        session_id: Optional[str] = previous_session_id
        messages: List[str] = []
        plain_lines: List[str] = []
        errors: List[str] = []

        for raw_line in (stdout or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("{") and line.endswith("}"):
                try:
                    obj = json.loads(line)
                except ValueError:
                    plain_lines.append(raw_line)
                    continue
                if not isinstance(obj, dict):
                    plain_lines.append(raw_line)
                    continue

                for key in ("thread_id", "session_id", "conversation_id"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        session_id = val.strip()
                thread_obj = obj.get("thread")
                if isinstance(thread_obj, dict) and isinstance(thread_obj.get("id"), str):
                    session_id = thread_obj["id"].strip()

                ev_type = str(obj.get("type") or "")

                if ev_type in ("error", "turn.failed"):
                    err_val = obj.get("error") or obj.get("message")
                    if isinstance(err_val, dict):
                        msg_val = err_val.get("message") or json.dumps(err_val)
                        errors.append(str(msg_val))
                    elif err_val:
                        errors.append(str(err_val))
                    continue

                if "item" in obj:
                    messages.extend(self._extract_text_from_item(obj["item"]))
                elif ev_type in ("item.completed", "agent_message", "assistant_message", "message", "result"):
                    if isinstance(obj.get("text"), str) and obj["text"].strip():
                        messages.append(obj["text"].strip())
                    elif isinstance(obj.get("result"), str) and obj["result"].strip():
                        messages.append(obj["result"].strip())
                    elif isinstance(obj.get("output"), str) and obj["output"].strip():
                        messages.append(obj["output"].strip())
                    elif "content" in obj:
                        messages.extend(self._extract_text_from_item(obj))
                elif obj.get("role") == "assistant":
                    messages.extend(self._extract_text_from_item(obj))
                elif any(k in obj for k in ("result", "output", "text")) and "error" not in obj:
                    for key in ("result", "output", "text"):
                        val = obj.get(key)
                        if isinstance(val, str) and val.strip():
                            messages.append(val.strip())
                            break
            else:
                plain_lines.append(raw_line)

        output_text = "\n".join(messages).strip() if messages else "\n".join(plain_lines).strip()
        combined_diag = "\n".join([stderr or "", "\n".join(errors), stdout or ""])
        quota = is_quota_error(combined_diag)

        if returncode != 0:
            err_msg = (
                "; ".join(errors).strip()
                or (stderr or "").strip()
                or output_text
                or f"codex exited with status {returncode}"
            )
            return AdapterResult(
                ok=False,
                output=output_text,
                session_id=session_id,
                error=err_msg,
                quota_exhausted=quota,
                returncode=returncode,
            )

        return AdapterResult(
            ok=True,
            output=output_text,
            session_id=session_id,
            error=None,
            quota_exhausted=False,
            returncode=0,
        )

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del fork_session_id
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        cli_bin = resolve_cli_bin(repo_root)
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        prompt = build_worker_prompt(
            member,
            unread,
            db_path,
            cli_bin,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )
        env = self.build_env(member, unread, db_path, repo_root)
        eff_timeout = self.resolve_timeout(timeout)

        use_resume = bool(member.session_id)
        cmd = self.build_command(member, prompt, ws_path, resume=use_resume)
        try:
            rc, out_str, err_str = self._run_subprocess_streaming(
                cmd,
                cwd=ws_path,
                env=env,
                log_path=log_path,
                max_unread_seq=max_seq,
                timeout=eff_timeout,
                on_process_start=on_process_start,
            )
        except FileNotFoundError as exc:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Codex executable not found ({cmd[0]}): {exc}",
                returncode=127,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Codex worker timed out after {eff_timeout}s",
                returncode=124,
            )

        result = self.parse_output(out_str, err_str, rc, member.session_id)

        if not result.ok and use_resume and not result.quota_exhausted:
            diag_lower = f"{err_str}\n{out_str}\n{result.error or ''}".lower()
            if any(hint in diag_lower for hint in _RESUME_ERROR_HINTS):
                fallback_cmd = self.build_command(member, prompt, ws_path, resume=False)
                try:
                    rc2, out2, err2 = self._run_subprocess_streaming(
                        fallback_cmd,
                        cwd=ws_path,
                        env=env,
                        log_path=log_path,
                        max_unread_seq=max_seq,
                        timeout=eff_timeout,
                        on_process_start=on_process_start,
                    )
                    return self.parse_output(out2, err2, rc2, None)
                except (FileNotFoundError, subprocess.TimeoutExpired):
                    pass

        return result


class ClaudeAdapter(BaseAdapter):
    driver_name = "claude"
    default_binary = "claude"
    env_override_var = "SWARM_CLAUDE_CMD"
    default_models = ("claude-sonnet-4-5", "claude-opus-4-5")
    description = "Anthropic Claude Code CLI headless print/JSON driver"

    def build_command(
        self,
        member: MemberRecord,
        prompt: str,
        *,
        resume: bool = True,
        fork_session_id: Optional[str] = None,
        use_fork_flag: bool = True,
    ) -> List[str]:
        prefix = self.resolve_command_prefix()
        cmd = [
            *prefix,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--permission-mode",
            "acceptEdits",
        ]
        if resume and member.session_id:
            cmd.extend(["--resume", member.session_id])
        elif not member.session_id and fork_session_id and use_fork_flag:
            cmd.extend(["--resume", fork_session_id, "--fork-session"])
        if member.model:
            cmd.extend(["--model", member.model])
        return cmd

    def parse_output(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        previous_session_id: Optional[str] = None,
    ) -> AdapterResult:
        session_id = previous_session_id
        result_text = ""
        is_err_flag = False
        parsed_json = False

        stripped = (stdout or "").strip()
        candidates: List[Dict[str, Any]] = []
        if stripped:
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, dict):
                    candidates.append(loaded)
                elif isinstance(loaded, list):
                    candidates.extend([item for item in loaded if isinstance(item, dict)])
            except ValueError:
                for line in stripped.splitlines():
                    s_line = line.strip()
                    if s_line.startswith("{") and s_line.endswith("}"):
                        try:
                            obj = json.loads(s_line)
                            if isinstance(obj, dict):
                                candidates.append(obj)
                        except ValueError:
                            pass

        if candidates:
            parsed_json = True
            for obj in candidates:
                sid = obj.get("session_id")
                if isinstance(sid, str) and sid.strip():
                    session_id = sid.strip()
                if obj.get("is_error") is True:
                    is_err_flag = True
                for key in ("result", "text", "output", "completion"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        result_text = val.strip()

        if not parsed_json:
            result_text = stripped

        diag = f"{stderr or ''}\n{result_text}\n{stdout or ''}"
        quota = is_quota_error(diag)

        if returncode != 0 or is_err_flag:
            err_msg = (stderr or "").strip() or result_text or f"claude exited with status {returncode}"
            return AdapterResult(
                ok=False,
                output=result_text,
                session_id=session_id,
                error=err_msg,
                quota_exhausted=quota,
                returncode=returncode if returncode != 0 else 1,
            )

        return AdapterResult(
            ok=True,
            output=result_text,
            session_id=session_id,
            error=None,
            quota_exhausted=False,
            returncode=0,
        )

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        cli_bin = resolve_cli_bin(repo_root)
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        prompt = build_worker_prompt(
            member,
            unread,
            db_path,
            cli_bin,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )
        env = self.build_env(member, unread, db_path, repo_root)
        eff_timeout = self.resolve_timeout(timeout)

        trying_fork = bool(not member.session_id and fork_session_id)
        cmd = self.build_command(
            member,
            prompt,
            resume=bool(member.session_id),
            fork_session_id=fork_session_id,
            use_fork_flag=True,
        )
        try:
            rc, out_str, err_str = self._run_subprocess_streaming(
                cmd,
                cwd=ws_path,
                env=env,
                log_path=log_path,
                max_unread_seq=max_seq,
                timeout=eff_timeout,
                on_process_start=on_process_start,
            )
        except FileNotFoundError as exc:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Claude executable not found ({cmd[0]}): {exc}",
                returncode=127,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Claude worker timed out after {eff_timeout}s",
                returncode=124,
            )

        result = self.parse_output(out_str, err_str, rc, member.session_id)

        # Automatic retry without --fork-session if older Claude CLI rejects the flag
        if not result.ok and trying_fork and not result.quota_exhausted:
            diag_lower = f"{err_str}\n{out_str}\n{result.error or ''}".lower()
            if any(hint in diag_lower for hint in _RESUME_ERROR_HINTS):
                fallback_cmd = self.build_command(
                    member,
                    prompt,
                    resume=False,
                    fork_session_id=fork_session_id,
                    use_fork_flag=False,
                )
                try:
                    rc2, out2, err2 = self._run_subprocess_streaming(
                        fallback_cmd,
                        cwd=ws_path,
                        env=env,
                        log_path=log_path,
                        max_unread_seq=max_seq,
                        timeout=eff_timeout,
                        on_process_start=on_process_start,
                    )
                    return self.parse_output(out2, err2, rc2, None)
                except (FileNotFoundError, subprocess.TimeoutExpired):
                    pass

        return result


class GeminiAdapter(BaseAdapter):
    driver_name = "gemini"
    default_binary = "gemini"
    env_override_var = "SWARM_GEMINI_CMD"
    default_models = ("gemini-2.5-pro", "gemini-2.5-flash")
    description = "Google Gemini CLI headless --yolo driver"

    def build_command(self, member: MemberRecord, prompt: str) -> List[str]:
        prefix = self.resolve_command_prefix()
        cmd = [*prefix, "-p", prompt, "--yolo"]
        if member.model:
            cmd.extend(["-m", member.model])
        return cmd

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del fork_session_id
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        cli_bin = resolve_cli_bin(repo_root)
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        prompt = build_worker_prompt(
            member,
            unread,
            db_path,
            cli_bin,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )
        env = self.build_env(member, unread, db_path, repo_root)
        eff_timeout = self.resolve_timeout(timeout)

        cmd = self.build_command(member, prompt)
        try:
            rc, out_str, err_str = self._run_subprocess_streaming(
                cmd,
                cwd=ws_path,
                env=env,
                log_path=log_path,
                max_unread_seq=max_seq,
                timeout=eff_timeout,
                on_process_start=on_process_start,
            )
        except FileNotFoundError as exc:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Gemini executable not found ({cmd[0]}): {exc}",
                returncode=127,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Gemini worker timed out after {eff_timeout}s",
                returncode=124,
            )

        out = (out_str or "").strip()
        err = (err_str or "").strip()
        quota = is_quota_error(f"{err}\n{out}")
        if rc != 0:
            return AdapterResult(
                ok=False,
                output=out,
                session_id=member.session_id,
                error=err or out or f"gemini exited with status {rc}",
                quota_exhausted=quota,
                returncode=rc,
            )
        return AdapterResult(
            ok=True,
            output=out,
            session_id=member.session_id,
            error=None,
            quota_exhausted=False,
            returncode=0,
        )


class OpenCodeAdapter(BaseAdapter):
    driver_name = "opencode"
    default_binary = "opencode"
    env_override_var = "SWARM_OPENCODE_CMD"
    default_models = ("anthropic/claude-sonnet-4-5", "openai/gpt-5")
    description = "OpenCode CLI headless run --format json driver"

    def build_command(
        self,
        member: MemberRecord,
        prompt: str,
        workspace_path: Union[str, Path] = "",
        *,
        resume: bool = True,
        use_json_format: bool = True,
    ) -> List[str]:
        del workspace_path
        prefix = self.resolve_command_prefix()
        cmd = [*prefix, "run"]
        if use_json_format:
            cmd.extend(["--format", "json"])
        if resume and member.session_id:
            cmd.extend(["--session", member.session_id])
        if member.model:
            cmd.extend(["-m", member.model])
        cmd.append(prompt)
        return cmd

    @staticmethod
    def _extract_opencode_texts(obj: Dict[str, Any]) -> List[str]:
        texts: List[str] = []
        part = obj.get("part")
        if isinstance(part, dict):
            p_type = str(part.get("type") or "")
            if p_type in ("", "text", "assistant", "message", "output_text"):
                p_txt = part.get("text")
                if isinstance(p_txt, str) and p_txt.strip():
                    texts.append(p_txt.strip())

        parts_list = obj.get("parts")
        if isinstance(parts_list, list):
            for p_item in parts_list:
                if isinstance(p_item, dict) and isinstance(p_item.get("text"), str) and p_item["text"].strip():
                    texts.append(p_item["text"].strip())

        msg_obj = obj.get("message")
        if isinstance(msg_obj, dict):
            for m_key in ("text", "content"):
                m_val = msg_obj.get(m_key)
                if isinstance(m_val, str) and m_val.strip():
                    texts.append(m_val.strip())
                elif isinstance(m_val, list):
                    for seg in m_val:
                        if isinstance(seg, dict) and isinstance(seg.get("text"), str) and seg["text"].strip():
                            texts.append(seg["text"].strip())

        if not texts:
            for key in ("text", "result", "output", "content"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    texts.append(val.strip())
                    break
                if isinstance(val, list):
                    for seg in val:
                        if isinstance(seg, dict) and isinstance(seg.get("text"), str) and seg["text"].strip():
                            texts.append(seg["text"].strip())
                    if texts:
                        break
        return texts

    def parse_output(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        previous_session_id: Optional[str] = None,
    ) -> AdapterResult:
        session_id: Optional[str] = previous_session_id
        messages: List[str] = []
        plain_lines: List[str] = []
        errors: List[str] = []

        stripped = (stdout or "").strip()
        json_objects: List[Dict[str, Any]] = []
        parsed_whole = False
        if stripped.startswith("{") and stripped.endswith("}") and "\n" in stripped:
            try:
                whole = json.loads(stripped)
                if isinstance(whole, dict):
                    json_objects.append(whole)
                    parsed_whole = True
            except ValueError:
                parsed_whole = False

        if not parsed_whole:
            for raw_line in (stdout or "").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("{") and line.endswith("}"):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        plain_lines.append(raw_line)
                        continue
                    if isinstance(obj, dict):
                        json_objects.append(obj)
                    else:
                        plain_lines.append(raw_line)
                else:
                    plain_lines.append(raw_line)

        for obj in json_objects:
            for skey in ("sessionID", "session_id", "sessionId"):
                sval = obj.get(skey)
                if isinstance(sval, str) and sval.strip():
                    session_id = sval.strip()
            part_obj = obj.get("part")
            if isinstance(part_obj, dict):
                for skey in ("sessionID", "session_id", "sessionId"):
                    sval = part_obj.get(skey)
                    if isinstance(sval, str) and sval.strip():
                        session_id = sval.strip()

            ev_type = str(obj.get("type") or "")
            if ev_type == "error" or obj.get("is_error") is True:
                err_val = obj.get("error") or obj.get("message")
                if isinstance(err_val, dict):
                    inner_data = err_val.get("data")
                    msg_str = (
                        err_val.get("message")
                        or (inner_data.get("message") if isinstance(inner_data, dict) else None)
                        or json.dumps(err_val)
                    )
                    errors.append(str(msg_str))
                elif err_val:
                    errors.append(str(err_val))
                continue

            messages.extend(self._extract_opencode_texts(obj))

        output_text = "\n".join(messages).strip() if messages else "\n".join(plain_lines).strip()
        combined_diag = "\n".join([stderr or "", "\n".join(errors), stdout or ""])
        quota = is_quota_error(combined_diag)

        if returncode != 0 or (errors and not messages):
            err_msg = (
                "; ".join(errors).strip()
                or (stderr or "").strip()
                or output_text
                or f"opencode exited with status {returncode}"
            )
            return AdapterResult(
                ok=False,
                output=output_text,
                session_id=session_id,
                error=err_msg,
                quota_exhausted=quota,
                returncode=returncode if returncode != 0 else 1,
            )

        return AdapterResult(
            ok=True,
            output=output_text,
            session_id=session_id,
            error=None,
            quota_exhausted=False,
            returncode=0,
        )

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del fork_session_id
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        cli_bin = resolve_cli_bin(repo_root)
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        prompt = build_worker_prompt(
            member,
            unread,
            db_path,
            cli_bin,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )
        env = self.build_env(member, unread, db_path, repo_root)
        eff_timeout = self.resolve_timeout(timeout)

        use_resume = bool(member.session_id)
        cmd = self.build_command(member, prompt, ws_path, resume=use_resume, use_json_format=True)
        try:
            rc, out_str, err_str = self._run_subprocess_streaming(
                cmd,
                cwd=ws_path,
                env=env,
                log_path=log_path,
                max_unread_seq=max_seq,
                timeout=eff_timeout,
                on_process_start=on_process_start,
            )
        except FileNotFoundError as exc:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"OpenCode executable not found ({cmd[0]}): {exc}",
                returncode=127,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"OpenCode worker timed out after {eff_timeout}s",
                returncode=124,
            )

        result = self.parse_output(out_str, err_str, rc, member.session_id)

        # Smooth fallback if older `opencode` rejects --session or --format json
        if not result.ok and not result.quota_exhausted:
            diag_lower = f"{err_str}\n{out_str}\n{result.error or ''}".lower()
            opencode_hints = (*_RESUME_ERROR_HINTS, "--session", "--format", "unknown flag")
            if any(hint in diag_lower for hint in opencode_hints):
                retry_json = "--format" not in diag_lower
                if use_resume or not retry_json:
                    fallback_cmd = self.build_command(
                        member,
                        prompt,
                        ws_path,
                        resume=False,
                        use_json_format=retry_json,
                    )
                    try:
                        rc2, out2, err2 = self._run_subprocess_streaming(
                            fallback_cmd,
                            cwd=ws_path,
                            env=env,
                            log_path=log_path,
                            max_unread_seq=max_seq,
                            timeout=eff_timeout,
                            on_process_start=on_process_start,
                        )
                        return self.parse_output(out2, err2, rc2, None)
                    except (FileNotFoundError, subprocess.TimeoutExpired):
                        pass

        return result


class CommandAdapter(BaseAdapter):
    driver_name = "command"
    default_binary = None
    env_override_var = "SWARM_CUSTOM_CMD"
    default_models = ()
    description = "Custom shell/script driver reading prompt on stdin with SWARM_* env vars"

    def resolve_binary_path(self) -> Optional[str]:
        custom_cmd = os.environ.get("SWARM_CUSTOM_CMD", "").strip()
        gui_path = build_gui_safe_path()
        if custom_cmd:
            try:
                tokens = shlex.split(custom_cmd)
            except ValueError:
                tokens = custom_cmd.split()
            if tokens:
                first = os.path.expanduser(tokens[0])
                if os.path.isfile(first) and os.access(first, os.X_OK):
                    return first
                found = shutil.which(first, path=gui_path)
                if found:
                    return found
        return shutil.which("sh", path=gui_path) or "/bin/sh"

    def resolve_custom_command(self, member: MemberRecord) -> str:
        if member.model and member.model.startswith("cmd:"):
            return member.model[4:].strip()
        return os.environ.get("SWARM_CUSTOM_CMD", "").strip()

    @staticmethod
    def build_exec_argv(cmd_str: str) -> List[str]:
        if " -c " in cmd_str:
            prefix, _, rest = cmd_str.partition(" -c ")
            rest_stripped = rest.strip()
            if rest_stripped and rest_stripped[0] in ("'", '"'):
                try:
                    evaluated = ast.literal_eval(rest_stripped)
                    if isinstance(evaluated, str):
                        prefix_tokens = shlex.split(prefix)
                        if prefix_tokens:
                            return [*prefix_tokens, "-c", evaluated]
                except (ValueError, SyntaxError, TypeError):
                    pass
        return ["/bin/sh", "-c", cmd_str]

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del fork_session_id
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq

        cmd_str = self.resolve_custom_command(member)
        if not cmd_str:
            err_msg = "CommandAdapter requires SWARM_CUSTOM_CMD or model='cmd:<command>'"
            with open(log_path, "a", encoding="utf-8") as log_fh:
                log_fh.write(f"=== Turn start {_utc_iso_now()} (seq #{max_seq}) ===\n")
                log_fh.write(f"[stderr] {err_msg}\n")
                log_fh.write("=== Turn end (rc=1) ===\n")
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=err_msg,
                returncode=1,
            )

        cli_bin = resolve_cli_bin(repo_root)
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        prompt = build_worker_prompt(
            member,
            unread,
            db_path,
            cli_bin,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )
        env = self.build_env(member, unread, db_path, repo_root)
        eff_timeout = self.resolve_timeout(timeout)

        try:
            rc, out_str, err_str = self._run_subprocess_streaming(
                self.build_exec_argv(cmd_str),
                cwd=ws_path,
                env=env,
                log_path=log_path,
                max_unread_seq=max_seq,
                timeout=eff_timeout,
                stdin_text=prompt,
                on_process_start=on_process_start,
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Custom command worker timed out after {eff_timeout}s",
                returncode=124,
            )
        except OSError as exc:
            return AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=f"Failed to execute custom command: {exc}",
                returncode=127,
            )

        out = (out_str or "").strip()
        err = (err_str or "").strip()
        quota = is_quota_error(f"{err}\n{out}")
        if rc != 0:
            return AdapterResult(
                ok=False,
                output=out,
                session_id=member.session_id,
                error=err or out or f"custom command exited with status {rc}",
                quota_exhausted=quota,
                returncode=rc,
            )
        return AdapterResult(
            ok=True,
            output=out,
            session_id=member.session_id or f"cmd-{member.name}",
            error=None,
            quota_exhausted=False,
            returncode=0,
        )


class MockAdapter(BaseAdapter):
    driver_name = "mock"
    default_binary = None
    env_override_var = None
    default_models = ("mock-v1",)
    description = "Deterministic built-in Python worker for offline E2E tests and demos"

    def resolve_binary_path(self) -> Optional[str]:
        return "builtin:mock"

    @staticmethod
    def _write_mock_turn_log(
        log_path: Path,
        max_unread_seq: int,
        body: str,
        returncode: int,
    ) -> None:
        with open(log_path, "a", encoding="utf-8") as log_fh:
            log_fh.write(f"=== Turn start {_utc_iso_now()} (seq #{max_unread_seq}) ===\n")
            if body:
                text = body if body.endswith("\n") else f"{body}\n"
                log_fh.write(text)
            log_fh.write(f"=== Turn end (rc={returncode}) ===\n")
            log_fh.flush()

    @staticmethod
    def _auto_commit_if_isolated(member: MemberRecord, ws_path: Path, written_files: List[str]) -> None:
        if not written_files or member.workspace_mode not in ("worktree", "branch"):
            return
        if not (ws_path / ".git").exists():
            return
        subprocess.run(
            ["git", "add", "--", *written_files],
            cwd=str(ws_path),
            capture_output=True,
            text=True,
            check=False,
        )
        subprocess.run(
            [
                "git",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "user.name=Agent Swarm",
                "-c",
                "user.email=swarm@local",
                "commit",
                "-m",
                f"swarm({member.name}): write {', '.join(written_files)}",
            ],
            cwd=str(ws_path),
            capture_output=True,
            text=True,
            check=False,
        )

    @staticmethod
    def _select_target(
        member: MemberRecord,
        combined_text: str,
        unread: List[MessageRecord],
        store: Optional[SwarmStore],
        task_ids: Optional[Sequence[str]] = None,
    ) -> str:
        for match in _TARGET_DIRECTIVE_RE.finditer(combined_text):
            candidate = match.group(1).lower()
            if candidate not in (member.name, "all"):
                return candidate

        if task_ids and store is not None and hasattr(store, "get_task"):
            for tid in task_ids:
                task = store.get_task(tid)
                if task is None:
                    continue
                if task.verifier == member.name:
                    return "coordinator"
                if task.assignee == member.name:
                    if task.verifier and task.verifier != member.name:
                        return task.verifier
                    return "coordinator"

        for match in _NATURAL_TARGET_RE.finditer(combined_text):
            candidate = match.group(1).lower()
            if candidate not in (member.name, "all"):
                return candidate

        is_verifier = member.name == "verifier" or member.name.startswith("verifier-")
        if is_verifier:
            return "coordinator"

        last_sender = unread[-1].sender if unread else "coordinator"
        if store is not None and last_sender != "verifier":
            active_names = {m.name for m in store.list_members(include_killed=False)}
            if "verifier" in active_names and member.name != "verifier":
                return "verifier"

        return "coordinator"

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del timeout, fork_session_id, on_process_start, policy
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        session_id = f"mock-{member.name}"

        text_chunks: List[str] = []
        if not unread and member.brief:
            text_chunks.append(member.brief)
        for msg in unread:
            text_chunks.append(msg.text)
        combined = "\n".join(text_chunks)

        # Interruptible sleep:<seconds> directive (polls interrupt meta every 0.05s)
        for sleep_match in _SLEEP_DIRECTIVE_RE.finditer(combined):
            try:
                duration = float(sleep_match.group(1))
            except ValueError:
                duration = 0.0
            if duration > 0:
                deadline = time.monotonic() + duration
                while time.monotonic() < deadline:
                    if store is not None and bool(store.get_meta(f"interrupt:{member.name}")):
                        self._write_mock_turn_log(log_path, max_seq, "[interrupted]", 130)
                        return AdapterResult(
                            ok=False,
                            output="",
                            session_id=session_id,
                            error="interrupted",
                            returncode=130,
                        )
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(0.05, remaining))

        if store is not None and bool(store.get_meta(f"interrupt:{member.name}")):
            self._write_mock_turn_log(log_path, max_seq, "[interrupted]", 130)
            return AdapterResult(
                ok=False,
                output="",
                session_id=session_id,
                error="interrupted",
                returncode=130,
            )

        qf_match = _QUOTA_FAIL_DIRECTIVE_RE.search(combined)
        if qf_match is not None:
            reason = qf_match.group(1).strip() or "429 insufficient_quota"
            self._write_mock_turn_log(log_path, max_seq, f"[stderr] {reason}", 1)
            return AdapterResult(
                ok=False,
                output="",
                session_id=session_id,
                error=reason,
                quota_exhausted=True,
                returncode=1,
            )

        f_match = _FAIL_DIRECTIVE_RE.search(combined)
        if f_match is not None:
            reason = f_match.group(1).strip() or "simulated mock failure"
            self._write_mock_turn_log(log_path, max_seq, f"[stderr] {reason}", 1)
            return AdapterResult(
                ok=False,
                output="",
                session_id=session_id,
                error=reason,
                quota_exhausted=is_quota_error(reason),
                returncode=1,
            )

        written_files: List[str] = []
        for match in _WRITE_DIRECTIVE_RE.finditer(combined):
            rel_path = match.group(1).strip().lstrip("/")
            content = match.group(2).replace("\\n", "\n")
            if not rel_path or ".." in Path(rel_path).parts:
                continue
            dest = (ws_path / rel_path).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            written_files.append(rel_path)

        for match in _APPEND_DIRECTIVE_RE.finditer(combined):
            rel_path = match.group(1).strip().lstrip("/")
            content = match.group(2).replace("\\n", "\n")
            if not rel_path or ".." in Path(rel_path).parts:
                continue
            dest = (ws_path / rel_path).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            existing = dest.read_text(encoding="utf-8") if dest.exists() else ""
            dest.write_text(existing + content, encoding="utf-8")
            if rel_path not in written_files:
                written_files.append(rel_path)

        self._auto_commit_if_isolated(member, ws_path, written_files)

        screenshot_lines: List[str] = []
        for sc_match in _SCREENSHOT_DIRECTIVE_RE.finditer(combined):
            sc_path = sc_match.group(1).strip()
            sc_caption = (sc_match.group(2) or "").strip()
            if sc_path:
                if sc_caption:
                    screenshot_lines.append(f"Screenshot: {sc_path} | {sc_caption}")
                else:
                    screenshot_lines.append(f"Screenshot: {sc_path}")

        task_ids: List[str] = []
        task_scan_texts = [m.text for m in unread] if unread else [combined]
        for chunk in task_scan_texts:
            for t_match in _TASK_TAG_RE.finditer(chunk):
                tid = t_match.group(1).lower()
                if tid not in task_ids:
                    task_ids.append(tid)
        task_prefix = (" ".join(f"[task:{tid}]" for tid in task_ids) + " ") if task_ids else ""

        seq_refs = ", ".join(f"#{m.seq}" for m in unread) if unread else "brief"
        actions: List[str] = []
        if written_files:
            actions.append(f"wrote {', '.join(written_files)}")

        if member.name == "coordinator":
            reply_text = f"[done] {task_prefix}coordinator: synthesized {seq_refs}"
        else:
            target = self._select_target(member, combined, unread, store, task_ids=task_ids)
            is_task_verifier = False
            if task_ids and store is not None and hasattr(store, "get_task"):
                is_task_verifier = any(
                    (store.get_task(tid) is not None and store.get_task(tid).verifier == member.name)
                    for tid in task_ids
                )
            is_verifier = (
                is_task_verifier
                or member.name == "verifier"
                or member.name.startswith("verifier-")
            )
            if is_verifier:
                senders = ", ".join(sorted({m.sender for m in unread if m.sender != member.name})) or "peers"
                actions.append(f"verified deliverables from {senders} ({seq_refs})")
            else:
                snippet_src = unread[-1].text if unread else (member.brief or "task")
                clean_snippet = re.sub(r"@[a-zA-Z0-9_#-]+", "", snippet_src)
                clean_snippet = _TASK_TAG_RE.sub("", clean_snippet).strip()
                clean_snippet = " ".join(clean_snippet.split())
                if len(clean_snippet) > 80:
                    clean_snippet = clean_snippet[:77] + "..."
                actions.append(f"completed {seq_refs}" + (f" ({clean_snippet})" if clean_snippet else ""))
            reply_text = f"@{target} [done] {task_prefix}{member.name}: {'; '.join(actions)}"

        if screenshot_lines:
            reply_text = reply_text + "\n" + "\n".join(screenshot_lines)

        if store is not None:
            reply_channel = "main"
            if member.name != "coordinator":
                if unread and unread[-1].channel:
                    candidate_ch = unread[-1].channel
                    active_channels = {
                        ch.name for ch in store.list_channels(include_archived=False)
                    }
                    if candidate_ch in active_channels:
                        reply_channel = candidate_ch
                elif member.channels:
                    active_channels = {
                        ch.name for ch in store.list_channels(include_archived=False)
                    }
                    if member.channels[0] in active_channels:
                        reply_channel = member.channels[0]
            store.post_message(member.name, reply_text, channel=reply_channel)

        log_lines: List[str] = []
        if eff_pinned:
            log_lines.append(f"[pinned_memories] injected ({len(eff_pinned)} entries)")
        if warm_context and warm_context.strip():
            log_lines.append(f"[warm_context] injected ({len(warm_context)} chars)\n{warm_context.strip()}")
        log_lines.append(reply_text)
        self._write_mock_turn_log(log_path, max_seq, "\n".join(log_lines), 0)

        return AdapterResult(
            ok=True,
            output=reply_text,
            session_id=session_id,
            error=None,
            quota_exhausted=False,
            returncode=0,
        )


@dataclass
class PythonWorkerContext:
    """Turn execution context passed to in-process Python callable workers (driver='python')."""

    member: MemberRecord
    unread: List[MessageRecord]
    store: Optional[SwarmStore]
    workspace_path: Path
    warm_context: Optional[str] = None
    policy: Optional[Dict[str, Any]] = None
    pinned_memories: List[Any] = field(default_factory=list)

    def post(self, text: str, channel: Optional[str] = None) -> MessageRecord:
        if self.store is None:
            raise RuntimeError("No SwarmStore attached to PythonWorkerContext")
        target_channel = channel or (self.member.channels[0] if self.member.channels else "main")
        try:
            return self.store.post_message(self.member.name, text, channel=target_channel)
        except ValueError:
            if channel is None and target_channel != "main":
                return self.store.post_message(self.member.name, text, channel="main")
            raise

    def read(
        self,
        since: int = 0,
        *,
        seqs: Optional[Sequence[int]] = None,
        channel: Optional[str] = None,
        mentions_only: bool = False,
        limit: int = 200,
    ) -> List[MessageRecord]:
        if self.store is None:
            raise RuntimeError("No SwarmStore attached to PythonWorkerContext")
        return self.store.read_messages(
            since=since,
            seqs=seqs,
            channel=channel,
            viewer=self.member.name,
            mentions_only=mentions_only,
            limit=limit,
        )

    def get_memory(
        self,
        key: str,
        namespace: str = "global",
    ) -> Optional[Any]:
        if self.store is None:
            raise RuntimeError("No SwarmStore attached to PythonWorkerContext")
        if not hasattr(self.store, "get_memory"):
            return None
        return self.store.get_memory(key, namespace=namespace)

    def set_memory(
        self,
        key: str,
        value: str,
        *,
        namespace: str = "global",
        tags: Optional[Sequence[str]] = None,
        pinned: Optional[bool] = None,
        source_seq: Optional[int] = None,
    ) -> Any:
        if self.store is None:
            raise RuntimeError("No SwarmStore attached to PythonWorkerContext")
        if not hasattr(self.store, "set_memory"):
            raise RuntimeError("Attached SwarmStore does not support set_memory")
        return self.store.set_memory(
            key,
            value,
            namespace=namespace,
            author=self.member.name,
            tags=tags,
            pinned=pinned,
            source_seq=source_seq,
        )

    def is_interrupted(self) -> bool:
        if self.store is None:
            return False
        return bool(self.store.get_meta(f"interrupt:{self.member.name}"))


PythonWorkerCallable = Callable[[PythonWorkerContext], Optional[Union[str, AdapterResult]]]

_PYTHON_WORKER_LOCK = threading.RLock()
_PYTHON_WORKERS: Dict[str, PythonWorkerCallable] = {}


def register_python_worker(key: str, fn: PythonWorkerCallable) -> None:
    clean_key = (key or "").strip()
    if not clean_key:
        raise ValueError("Python worker registration key must be a non-empty string")
    if not callable(fn):
        raise TypeError(f"Python worker handler for {clean_key!r} must be callable")
    with _PYTHON_WORKER_LOCK:
        _PYTHON_WORKERS[clean_key] = fn


def unregister_python_worker(key: str) -> bool:
    clean_key = (key or "").strip()
    with _PYTHON_WORKER_LOCK:
        return _PYTHON_WORKERS.pop(clean_key, None) is not None


def clear_python_workers() -> None:
    with _PYTHON_WORKER_LOCK:
        _PYTHON_WORKERS.clear()


def get_python_worker(key: str) -> Optional[PythonWorkerCallable]:
    clean_key = (key or "").strip()
    if not clean_key:
        return None
    with _PYTHON_WORKER_LOCK:
        return _PYTHON_WORKERS.get(clean_key)


class PythonCallableAdapter(BaseAdapter):
    driver_name = "python"
    default_binary = None
    env_override_var = None
    default_models = ()
    description = "In-process Python callable worker driver via register_python_worker()"

    def resolve_binary_path(self) -> Optional[str]:
        return sys.executable

    @staticmethod
    def _resolve_callable(member: MemberRecord) -> Optional[PythonWorkerCallable]:
        if member.model and member.model.strip():
            by_model = get_python_worker(member.model.strip())
            if by_model is not None:
                return by_model
        by_name = get_python_worker(member.name)
        if by_name is not None:
            return by_name
        return get_python_worker("*")

    def run(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
        *,
        store: Optional[SwarmStore] = None,
        repo_root: Optional[Union[str, Path]] = None,
        timeout: Optional[float] = None,
        warm_context: Optional[str] = None,
        fork_session_id: Optional[str] = None,
        on_process_start: Optional[ProcessStartCallback] = None,
        policy: Optional[Dict[str, Any]] = None,
        pinned_memories: Optional[Sequence[Any]] = None,
    ) -> AdapterResult:
        del timeout, fork_session_id, on_process_start
        ws_path = self.resolve_workspace(member, repo_root)
        db_path = self.resolve_db_for_logs(ws_path, store)
        log_path = get_worker_log_path(db_path, member.name)
        max_seq = unread[-1].seq if unread else member.last_seen_seq
        session_id = member.session_id or f"py-{member.name}"
        eff_pinned = self.resolve_pinned_memories(store, pinned_memories)

        fn = self._resolve_callable(member)
        if fn is None:
            err_msg = f"No Python worker callable registered for {member.name!r}"
            MockAdapter._write_mock_turn_log(log_path, max_seq, f"[stderr] {err_msg}", 1)
            return AdapterResult(
                ok=False,
                output="",
                session_id=session_id,
                error=err_msg,
                returncode=1,
            )

        ctx = PythonWorkerContext(
            member=member,
            unread=list(unread),
            store=store,
            workspace_path=ws_path,
            warm_context=warm_context,
            policy=policy,
            pinned_memories=eff_pinned,
        )

        try:
            raw_res = fn(ctx)
        except Exception as exc:
            err_str = f"{type(exc).__name__}: {exc}"
            MockAdapter._write_mock_turn_log(log_path, max_seq, f"[stderr] {err_str}", 1)
            return AdapterResult(
                ok=False,
                output="",
                session_id=session_id,
                error=err_str,
                quota_exhausted=is_quota_error(err_str),
                returncode=1,
            )

        if isinstance(raw_res, AdapterResult):
            final_res = AdapterResult(
                ok=raw_res.ok,
                output=raw_res.output or "",
                session_id=raw_res.session_id or session_id,
                error=raw_res.error,
                quota_exhausted=raw_res.quota_exhausted,
                returncode=raw_res.returncode,
            )
        elif isinstance(raw_res, str):
            final_res = AdapterResult(
                ok=True,
                output=raw_res,
                session_id=session_id,
                error=None,
                quota_exhausted=False,
                returncode=0,
            )
        elif raw_res is None:
            final_res = AdapterResult(
                ok=True,
                output="",
                session_id=session_id,
                error=None,
                quota_exhausted=False,
                returncode=0,
            )
        else:
            final_res = AdapterResult(
                ok=True,
                output=str(raw_res),
                session_id=session_id,
                error=None,
                quota_exhausted=False,
                returncode=0,
            )

        log_parts: List[str] = []
        if warm_context and warm_context.strip():
            log_parts.append(f"[warm_context] injected ({len(warm_context)} chars)")
        if final_res.output:
            log_parts.append(final_res.output)
        if final_res.error:
            log_parts.append(f"[stderr] {final_res.error}")
        MockAdapter._write_mock_turn_log(
            log_path,
            max_seq,
            "\n".join(log_parts),
            final_res.returncode if not final_res.ok else 0,
        )
        return final_res


_ADAPTER_CLASSES: Dict[str, Type[BaseAdapter]] = {
    "codex": CodexAdapter,
    "claude": ClaudeAdapter,
    "gemini": GeminiAdapter,
    "opencode": OpenCodeAdapter,
    "python": PythonCallableAdapter,
    "command": CommandAdapter,
    "mock": MockAdapter,
}


def get_adapter(driver: str) -> BaseAdapter:
    norm = (driver or "codex").strip().lower()
    cls = _ADAPTER_CLASSES.get(norm)
    if cls is None:
        supported = ", ".join(sorted(_ADAPTER_CLASSES.keys()))
        raise ValueError(f"Unknown worker driver {driver!r}. Supported drivers: {supported}")
    return cls()


class DriverInfoDict(Dict[str, Any]):
    """Driver metadata dict that also compares equal to its driver identifier string."""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return other in (self.get("driver"), self.get("name"))
        return super().__eq__(other)

    def __ne__(self, other: object) -> bool:
        if isinstance(other, str):
            return other not in (self.get("driver"), self.get("name"))
        return super().__ne__(other)


def list_available_drivers() -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for name in ("codex", "claude", "gemini", "opencode", "python", "command", "mock"):
        adapter = _ADAPTER_CLASSES[name]()
        binary_path: Optional[str] = adapter.resolve_binary_path()
        if name == "mock":
            available = True
            executable: Optional[str] = binary_path or "builtin:mock"
        elif name == "python":
            available = True
            binary_path = sys.executable
            executable = sys.executable
        elif name == "command":
            custom_cmd = os.environ.get("SWARM_CUSTOM_CMD", "").strip()
            available = True
            executable = custom_cmd or binary_path or "cmd:<custom>"
        else:
            available = binary_path is not None
            executable = binary_path

        results.append(
            DriverInfoDict(
                {
                    "driver": name,
                    "name": name,
                    "available": available,
                    "binary_path": binary_path,
                    "executable": executable,
                    "env_var": adapter.env_override_var,
                    "models": list(adapter.default_models),
                    "description": adapter.description,
                }
            )
        )
    return results
