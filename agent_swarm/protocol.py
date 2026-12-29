from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Optional, Sequence, Union

VALID_STATUSES = ("waiting", "working", "stopped", "killed")
VALID_MODES = ("spawn", "external")
VALID_DRIVERS = (
    "codex",
    "claude",
    "gemini",
    "opencode",
    "python",
    "command",
    "mock",
    "external",
)
VALID_WORKSPACE_MODES = ("inherit", "worktree", "branch")
VALID_TASK_STATUSES = (
    "pending",
    "blocked",
    "in_progress",
    "review",
    "done",
    "failed",
    "cancelled",
)
VALID_HOOK_EVENTS = (
    "on_done",
    "on_task_done",
    "on_stall",
    "on_error",
    "on_quota",
    "on_merge",
    "on_checkpoint",
    "*",
)
VALID_HOOK_KINDS = ("http", "command")
PRIVILEGED_VIEWERS = ("coordinator", "monitor", "narrator", "human")
WAKE_ALL_CHANNEL_VIEWERS = ("coordinator", "monitor", "narrator")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
_TASK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_CHECKPOINT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_HOOK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_MEMORY_NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_MEMORY_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,95}$")
_CHANNEL_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_@])@#([a-z0-9][a-z0-9_-]{0,23})(?![A-Za-z0-9_-])")
_MEMBER_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_@])@([a-z0-9][a-z0-9_-]{0,23})(?![A-Za-z0-9_-])")
_MEDIA_LINE_RE = re.compile(r"(?:^|[\s>*(\[-])(screenshot|artifact):\s*(.+)$", re.IGNORECASE)
_OFFLOADED_MARKER_RE = re.compile(r"\[offloaded\s+\d+\s+chars\s+to\s+([^\]]+)\]")


def resolve_db_path(
    db_path: Optional[Union[str, Path]] = None,
    workspace: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve the SQLite database path and ensure its parent directory exists."""
    if db_path is not None and str(db_path).strip() != "":
        resolved = Path(db_path).expanduser().resolve()
    else:
        env_db = os.environ.get("SWARM_DB", "").strip()
        if env_db:
            resolved = Path(env_db).expanduser().resolve()
        else:
            if workspace is not None and str(workspace).strip() != "":
                base = Path(workspace).expanduser().resolve()
            else:
                base = Path.cwd().resolve()
            resolved = base / ".swarm" / "swarm.db"
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def validate_member_name(name: str) -> str:
    """Validate a worker/member roster name."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid member name {name!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,23}}"
        )
    if name == "all" or name == "coordinator" or name.startswith("coordinator-"):
        raise ValueError(f"Reserved member name {name!r} cannot be used for a worker")
    return name


def validate_channel_name(name: str) -> str:
    """Normalize (strip optional single leading '#') and validate a channel name."""
    if not isinstance(name, str):
        raise ValueError(f"Invalid channel name {name!r}")
    normalized = name[1:] if name.startswith("#") else name
    if not _NAME_RE.match(normalized):
        raise ValueError(
            f"Invalid channel name {name!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,23}}"
        )
    return normalized


def validate_task_id(task_id: str) -> str:
    """Validate a DAG task identifier (lowercase [a-z0-9][a-z0-9_-]{0,31})."""
    if not isinstance(task_id, str) or not _TASK_ID_RE.match(task_id):
        raise ValueError(
            f"Invalid task_id {task_id!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,31}}"
        )
    return task_id


def validate_checkpoint_id(checkpoint_id: str) -> str:
    """Validate a checkpoint identifier (lowercase [a-z0-9][a-z0-9_-]{0,47})."""
    if not isinstance(checkpoint_id, str) or not _CHECKPOINT_ID_RE.match(checkpoint_id):
        raise ValueError(
            f"Invalid checkpoint_id {checkpoint_id!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,47}}"
        )
    return checkpoint_id


def validate_hook_id(hook_id: str) -> str:
    """Validate a lifecycle hook identifier (lowercase [a-z0-9][a-z0-9_-]{0,47})."""
    if not isinstance(hook_id, str) or not _HOOK_ID_RE.match(hook_id):
        raise ValueError(
            f"Invalid hook_id {hook_id!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,47}}"
        )
    return hook_id


def validate_memory_namespace(namespace: str = "global") -> str:
    """Validate a memory namespace (default 'global', lowercase [a-z0-9][a-z0-9_-]{0,31})."""
    if not isinstance(namespace, str) or not _MEMORY_NAMESPACE_RE.match(namespace):
        raise ValueError(
            f"Invalid memory namespace {namespace!r}: must match lowercase [a-z0-9][a-z0-9_-]{{0,31}}"
        )
    return namespace


def validate_memory_key(key: str) -> str:
    """Validate a memory key ([a-zA-Z0-9][a-zA-Z0-9._/-]{0,95}, rejecting '..', '//', or trailing '/')."""
    if (
        not isinstance(key, str)
        or not _MEMORY_KEY_RE.match(key)
        or ".." in key
        or "//" in key
        or key.endswith("/")
    ):
        raise ValueError(
            f"Invalid memory key {key!r}: must match [a-zA-Z0-9][a-zA-Z0-9._/-]{{0,95}} "
            "without '..', whitespace, or leading/trailing '/'"
        )
    return key


def parse_mentions(text: str) -> tuple[list[str], list[str], bool]:
    """Extract (member_mentions, channel_mentions, mention_all) from message text."""
    if not text or not isinstance(text, str):
        return ([], [], False)

    channel_mentions: list[str] = []
    seen_channels: set[str] = set()
    for match in _CHANNEL_MENTION_RE.finditer(text):
        ch = match.group(1)
        if ch not in seen_channels:
            seen_channels.add(ch)
            channel_mentions.append(ch)

    member_mentions: list[str] = []
    seen_members: set[str] = set()
    mention_all = False
    for match in _MEMBER_MENTION_RE.finditer(text):
        member = match.group(1)
        if member == "all":
            mention_all = True
            continue
        if member not in seen_members:
            seen_members.add(member)
            member_mentions.append(member)

    return (member_mentions, channel_mentions, mention_all)


def parse_screenshots(text: str) -> list[dict[str, str]]:
    """Extract ordered Screenshot and Artifact entries from message text without duplicates."""
    if not text or not isinstance(text, str):
        return []

    items: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for line in text.splitlines():
        for off_match in _OFFLOADED_MARKER_RE.finditer(line):
            off_path = off_match.group(1).strip().strip("`\"'").strip()
            if off_path and ("artifact", off_path) not in seen:
                seen.add(("artifact", off_path))
                items.append(
                    {
                        "kind": "artifact",
                        "path": off_path,
                        "caption": "Offloaded large message",
                    }
                )

        media_match = _MEDIA_LINE_RE.search(line)
        if media_match is not None:
            kind = media_match.group(1).lower()
            remainder = media_match.group(2)
            if "|" in remainder:
                raw_path, raw_caption = remainder.split("|", 1)
                caption = raw_caption.strip()
            else:
                raw_path = remainder
                caption = ""
            clean_path = raw_path.strip().strip("`\"'").strip()
            if clean_path and (kind, clean_path) not in seen:
                seen.add((kind, clean_path))
                items.append(
                    {
                        "kind": kind,
                        "path": clean_path,
                        "caption": caption,
                    }
                )

    return items


def split_group_member_name(name: str) -> Optional[str]:
    """If name matches '<base>-<digits>', return '<base>'; otherwise None."""
    if not name or "-" not in name:
        return None
    base, suffix = name.rsplit("-", 1)
    if base and suffix.isdigit():
        return base
    return None


# ------------------------------------------------------------------
# File-Scope Ownership Glob Engine (v0.8.0)
# ------------------------------------------------------------------

def _normalize_rel_posix_path(path_str: str, *, is_pattern: bool = False) -> str:
    p = str(path_str).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    if is_pattern and p.endswith("/") and len(p) > 1:
        p = p + "**"
    else:
        p = p.rstrip("/")
    return p


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    pat = _normalize_rel_posix_path(pattern, is_pattern=True)
    if not pat or pat == "**":
        return re.compile(r"^.*$")

    n = len(pat)
    i = 0
    out: list[str] = ["^"]

    if pat.startswith("**/"):
        out.append("(?:.+/)?")
        i = 3

    while i < n:
        if pat[i : i + 4] == "/**/":
            out.append("(?:/|/.+/)")
            i += 4
            continue
        if pat[i : i + 3] == "/**" and i + 3 == n:
            out.append("/.+")
            i += 3
            continue
        if pat[i : i + 2] == "**":
            out.append(".*")
            i += 2
            continue
        ch = pat[i]
        if ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            end = pat.find("]", i + 1)
            if end != -1:
                inner = pat[i + 1 : end]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                elif inner.startswith("^"):
                    inner = "\\" + inner
                inner = inner.replace("\\", "\\\\")
                out.append(f"[{inner}]")
                i = end + 1
            else:
                out.append(r"\[")
                i += 1
        else:
            out.append(re.escape(ch))
            i += 1

    out.append("$")
    return re.compile("".join(out))


def match_owned_path(rel_path: str, patterns: Sequence[str]) -> bool:
    """Evaluate ordered positive and '!' negated ownership globs against rel_path."""
    if not patterns:
        return True

    rules: list[tuple[bool, str]] = []
    for raw in patterns:
        if raw is None:
            continue
        s = str(raw).strip()
        if not s:
            continue
        if s.startswith("!"):
            norm_pat = _normalize_rel_posix_path(s[1:].strip(), is_pattern=True)
            if norm_pat:
                rules.append((True, norm_pat))
        else:
            norm_pat = _normalize_rel_posix_path(s, is_pattern=True)
            if norm_pat:
                rules.append((False, norm_pat))

    if not rules:
        return True

    norm_path = _normalize_rel_posix_path(rel_path, is_pattern=False)
    has_positive = any(not is_neg for is_neg, _ in rules)
    allowed = not has_positive

    for is_neg, pat in rules:
        if _glob_to_regex(pat).match(norm_path):
            allowed = False if is_neg else True

    return allowed


def audit_owned_paths(
    changed_files: Sequence[str],
    owned_paths: Sequence[str],
) -> dict[str, Any]:
    """Audit changed_files against a worker's owned_paths policy globs."""
    patterns = [str(p).strip() for p in (owned_paths or []) if p is not None and str(p).strip()]
    files_list = [str(f) for f in (changed_files or []) if f is not None and str(f).strip()]
    if not patterns:
        return {
            "enforced": False,
            "ok": True,
            "owned_paths": [],
            "allowed_files": files_list,
            "violations": [],
        }

    allowed_files: list[str] = []
    violations: list[str] = []
    for fpath in files_list:
        if match_owned_path(fpath, patterns):
            allowed_files.append(fpath)
        else:
            violations.append(fpath)

    return {
        "enforced": True,
        "ok": len(violations) == 0,
        "owned_paths": patterns,
        "allowed_files": allowed_files,
        "violations": violations,
    }


@dataclass
class MemberRecord:
    name: str
    status: str = "waiting"
    mode: str = "spawn"
    driver: str = "codex"
    model: Optional[str] = None
    workspace_mode: str = "inherit"
    workspace_path: Optional[str] = None
    branch_name: Optional[str] = None
    brief: str = ""
    session_id: Optional[str] = None
    pid: Optional[int] = None
    channels: list[str] = field(default_factory=list)
    added_by: str = "coordinator"
    last_seen_seq: int = 0
    last_error: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "mode": self.mode,
            "driver": self.driver,
            "model": self.model,
            "workspace_mode": self.workspace_mode,
            "workspace_path": self.workspace_path,
            "branch_name": self.branch_name,
            "brief": self.brief,
            "session_id": self.session_id,
            "pid": self.pid,
            "channels": list(self.channels),
            "added_by": self.added_by,
            "last_seen_seq": self.last_seen_seq,
            "last_error": self.last_error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class MessageRecord:
    seq: int
    sender: str
    channel: str = "main"
    text: str = ""
    mentions: list[str] = field(default_factory=list)
    channel_mentions: list[str] = field(default_factory=list)
    mention_all: bool = False
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "sender": self.sender,
            "channel": self.channel,
            "text": self.text,
            "mentions": list(self.mentions),
            "channel_mentions": list(self.channel_mentions),
            "mention_all": bool(self.mention_all),
            "created_at": self.created_at,
        }


@dataclass
class ChannelRecord:
    name: str
    topic: str = ""
    creator: str = "coordinator"
    archived: bool = False
    subscribers: list[str] = field(default_factory=list)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "topic": self.topic,
            "creator": self.creator,
            "archived": bool(self.archived),
            "subscribers": list(self.subscribers),
            "created_at": self.created_at,
        }


def _epoch_to_iso(ts: Union[float, int, str]) -> str:
    if isinstance(ts, str):
        return ts
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class TaskRecord:
    id: str
    title: str
    description: str = ""
    status: str = "pending"
    assignee: Optional[str] = None
    verifier: Optional[str] = None
    channel: str = "main"
    depends_on: list[str] = field(default_factory=list)
    dispatched: bool = False
    result_seq: Optional[int] = None
    result_summary: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "status": self.status,
            "assignee": self.assignee,
            "verifier": self.verifier,
            "channel": self.channel,
            "depends_on": list(self.depends_on),
            "dispatched": bool(self.dispatched),
            "result_seq": self.result_seq,
            "result_summary": self.result_summary,
            "created_at": _epoch_to_iso(self.created_at),
            "updated_at": _epoch_to_iso(self.updated_at),
        }


@dataclass
class HookRecord:
    id: str
    events: list[str] = field(default_factory=list)
    kind: str = "http"
    target: str = ""
    secret: str = ""
    enabled: bool = True
    timeout_sec: float = 10.0
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self, *, redact_secret: bool = True) -> dict[str, Any]:
        has_secret = bool(self.secret)
        if redact_secret:
            exposed_secret = "***" if has_secret else ""
        else:
            exposed_secret = self.secret
        return {
            "id": self.id,
            "events": list(self.events),
            "kind": self.kind,
            "target": self.target,
            "has_secret": has_secret,
            "secret": exposed_secret,
            "enabled": bool(self.enabled),
            "timeout_sec": float(self.timeout_sec),
            "created_at": _epoch_to_iso(self.created_at),
            "updated_at": _epoch_to_iso(self.updated_at),
        }


@dataclass
class MemoryRecord:
    namespace: str
    key: str
    value: str
    author: str = "coordinator"
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    version: int = 1
    source_seq: Optional[int] = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "namespace": self.namespace,
            "key": self.key,
            "value": self.value,
            "author": self.author,
            "tags": list(self.tags),
            "pinned": bool(self.pinned),
            "version": int(self.version),
            "source_seq": self.source_seq,
            "created_at": _epoch_to_iso(self.created_at),
            "updated_at": _epoch_to_iso(self.updated_at),
        }


# ------------------------------------------------------------------
# Zero-Dependency Pure-Python 3.9 TOML Subset Parser & swarm.toml
# ------------------------------------------------------------------

_TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TOML_INT_RE = re.compile(r"^[+-]?(?:0x[0-9a-fA-F_]+|0o[0-7_]+|0b[01_]+|[0-9][0-9_]*)$")
_TOML_FLOAT_RE = re.compile(
    r"^[+-]?(?:[0-9][0-9_]*\.[0-9_]*(?:[eE][+-]?[0-9_]+)?|[0-9][0-9_]*[eE][+-]?[0-9_]+)$"
)


class _TomlParser:
    def __init__(self, text: str) -> None:
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.n = len(self.text)
        self.pos = 0
        self.line = 1

    def _err(self, msg: str, line: Optional[int] = None) -> ValueError:
        ln = line if line is not None else self.line
        return ValueError(f"TOML syntax error on line {ln}: {msg}")

    def _peek(self, count: int = 1) -> str:
        return self.text[self.pos : self.pos + count]

    def _advance(self, count: int = 1) -> str:
        chunk = self.text[self.pos : self.pos + count]
        self.line += chunk.count("\n")
        self.pos += len(chunk)
        return chunk

    def _skip_inline_ws(self) -> None:
        while self.pos < self.n and self.text[self.pos] in (" ", "\t"):
            self.pos += 1

    def _skip_ws_and_comments(self) -> None:
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch in (" ", "\t", "\n"):
                self._advance(1)
            elif ch == "#":
                while self.pos < self.n and self.text[self.pos] != "\n":
                    self.pos += 1
            else:
                break

    def _skip_rest_of_line(self) -> None:
        self._skip_inline_ws()
        if self.pos < self.n and self.text[self.pos] == "#":
            while self.pos < self.n and self.text[self.pos] != "\n":
                self.pos += 1
        if self.pos < self.n:
            if self.text[self.pos] != "\n":
                raise self._err(f"unexpected trailing characters {self.text[self.pos]!r}")
            self._advance(1)

    def parse(self) -> dict[str, Any]:
        root: dict[str, Any] = {}
        current: dict[str, Any] = root

        while True:
            self._skip_ws_and_comments()
            if self.pos >= self.n:
                break

            if self._peek(2) == "[[":
                hdr_line = self.line
                self._advance(2)
                path = self._parse_key_path()
                self._skip_inline_ws()
                if self._peek(2) != "]]":
                    raise self._err("expected closing ']]' for array of tables", hdr_line)
                self._advance(2)
                self._skip_rest_of_line()
                current = self._ensure_array_table(root, path, hdr_line)
            elif self._peek(1) == "[":
                hdr_line = self.line
                self._advance(1)
                path = self._parse_key_path()
                self._skip_inline_ws()
                if self._peek(1) != "]":
                    raise self._err("expected closing ']' for table header", hdr_line)
                self._advance(1)
                self._skip_rest_of_line()
                current = self._ensure_table(root, path, hdr_line)
            else:
                kv_line = self.line
                key_path = self._parse_key_path()
                self._skip_inline_ws()
                if self._peek(1) != "=":
                    raise self._err("expected '=' after key", kv_line)
                self._advance(1)
                self._skip_inline_ws()
                val = self._parse_value()
                self._skip_rest_of_line()
                self._assign_dotted(current, key_path, val, kv_line)

        return root

    def _ensure_table(self, root: dict[str, Any], path: list[str], line: int) -> dict[str, Any]:
        target: dict[str, Any] = root
        for part in path:
            if part not in target:
                target[part] = {}
            existing = target[part]
            if isinstance(existing, list):
                if not existing or not isinstance(existing[-1], dict):
                    raise self._err(f"cannot open subtable under non-table list {part!r}", line)
                target = existing[-1]
            elif isinstance(existing, dict):
                target = existing
            else:
                raise self._err(f"key {part!r} already defined as non-table", line)
        return target

    def _ensure_array_table(
        self, root: dict[str, Any], path: list[str], line: int
    ) -> dict[str, Any]:
        target: dict[str, Any] = root
        for part in path[:-1]:
            if part not in target:
                target[part] = {}
            existing = target[part]
            if isinstance(existing, list):
                if not existing or not isinstance(existing[-1], dict):
                    raise self._err(f"invalid array-of-tables parent {part!r}", line)
                target = existing[-1]
            elif isinstance(existing, dict):
                target = existing
            else:
                raise self._err(f"key {part!r} already defined as scalar", line)

        last = path[-1]
        if last not in target:
            target[last] = []
        arr = target[last]
        if not isinstance(arr, list):
            raise self._err(f"cannot append array table to non-list key {last!r}", line)
        new_item: dict[str, Any] = {}
        arr.append(new_item)
        return new_item

    def _assign_dotted(
        self, target: dict[str, Any], path: list[str], value: Any, line: int
    ) -> None:
        cur = target
        for part in path[:-1]:
            if part not in cur:
                cur[part] = {}
            elif not isinstance(cur[part], dict):
                raise self._err(f"key {part!r} is not a table", line)
            cur = cur[part]
        leaf = path[-1]
        if leaf in cur:
            raise self._err(f"duplicate key {leaf!r}", line)
        cur[leaf] = value

    def _parse_key_path(self) -> list[str]:
        parts: list[str] = []
        while True:
            self._skip_inline_ws()
            if self.pos >= self.n:
                raise self._err("expected key name")
            ch = self.text[self.pos]
            if ch == '"':
                key = self._parse_basic_string(multiline=False)
            elif ch == "'":
                key = self._parse_literal_string(multiline=False)
            else:
                start = self.pos
                while self.pos < self.n and (
                    self.text[self.pos].isalnum() or self.text[self.pos] in ("_", "-")
                ):
                    self.pos += 1
                key = self.text[start : self.pos]
                if not key:
                    raise self._err(f"invalid key character {ch!r}")
            parts.append(key)
            self._skip_inline_ws()
            if self._peek(1) == ".":
                self._advance(1)
                continue
            break
        return parts

    def _parse_value(self) -> Any:
        if self.pos >= self.n:
            raise self._err("expected value")
        if self._peek(3) == '"""':
            return self._parse_basic_string(multiline=True)
        if self._peek(3) == "'''":
            return self._parse_literal_string(multiline=True)
        ch = self.text[self.pos]
        if ch == '"':
            return self._parse_basic_string(multiline=False)
        if ch == "'":
            return self._parse_literal_string(multiline=False)
        if ch == "[":
            return self._parse_array()
        if ch == "{":
            return self._parse_inline_table()
        return self._parse_scalar()

    def _parse_basic_string(self, *, multiline: bool) -> str:
        start_line = self.line
        delim = '"""' if multiline else '"'
        self._advance(len(delim))
        if multiline and self._peek(1) == "\n":
            self._advance(1)

        out: list[str] = []
        escapes = {
            "b": "\b",
            "t": "\t",
            "n": "\n",
            "f": "\f",
            "r": "\r",
            '"': '"',
            "'": "'",
            "\\": "\\",
        }
        while self.pos < self.n:
            if multiline and self._peek(3) == '"""':
                self._advance(3)
                return "".join(out)
            if not multiline and self.text[self.pos] == '"':
                self._advance(1)
                return "".join(out)
            ch = self.text[self.pos]
            if not multiline and ch == "\n":
                raise self._err("unterminated string literal", start_line)
            if ch == "\\":
                self._advance(1)
                if self.pos >= self.n:
                    raise self._err("unterminated escape sequence", start_line)
                esc = self.text[self.pos]
                if multiline and esc in (" ", "\t", "\n"):
                    while self.pos < self.n and self.text[self.pos] in (" ", "\t", "\n"):
                        self._advance(1)
                    continue
                if esc in escapes:
                    out.append(escapes[esc])
                    self._advance(1)
                elif esc in ("u", "U"):
                    width = 4 if esc == "u" else 8
                    self._advance(1)
                    hex_digits = self._peek(width)
                    if len(hex_digits) < width or not all(
                        c in "0123456789abcdefABCDEF" for c in hex_digits
                    ):
                        raise self._err(f"invalid unicode escape \\{esc}{hex_digits}")
                    self._advance(width)
                    out.append(chr(int(hex_digits, 16)))
                else:
                    raise self._err(f"unsupported escape sequence '\\{esc}'")
            else:
                out.append(self._advance(1))
        raise self._err("unterminated string literal", start_line)

    def _parse_literal_string(self, *, multiline: bool) -> str:
        start_line = self.line
        delim = "'''" if multiline else "'"
        self._advance(len(delim))
        if multiline and self._peek(1) == "\n":
            self._advance(1)

        out: list[str] = []
        while self.pos < self.n:
            if multiline and self._peek(3) == "'''":
                self._advance(3)
                return "".join(out)
            if not multiline and self.text[self.pos] == "'":
                self._advance(1)
                return "".join(out)
            if not multiline and self.text[self.pos] == "\n":
                raise self._err("unterminated literal string", start_line)
            out.append(self._advance(1))
        raise self._err("unterminated literal string", start_line)

    def _parse_array(self) -> list[Any]:
        start_line = self.line
        self._advance(1)
        items: list[Any] = []
        while True:
            self._skip_ws_and_comments()
            if self.pos >= self.n:
                raise self._err("unterminated array", start_line)
            if self.text[self.pos] == "]":
                self._advance(1)
                return items
            items.append(self._parse_value())
            self._skip_ws_and_comments()
            if self.pos >= self.n:
                raise self._err("unterminated array", start_line)
            if self.text[self.pos] == ",":
                self._advance(1)
                continue
            if self.text[self.pos] == "]":
                self._advance(1)
                return items
            raise self._err("expected ',' or ']' in array")

    def _parse_inline_table(self) -> dict[str, Any]:
        start_line = self.line
        self._advance(1)
        tbl: dict[str, Any] = {}
        while True:
            self._skip_inline_ws()
            if self.pos >= self.n or self.text[self.pos] == "\n":
                raise self._err("unterminated inline table", start_line)
            if self.text[self.pos] == "}":
                self._advance(1)
                return tbl
            kv_line = self.line
            kpath = self._parse_key_path()
            self._skip_inline_ws()
            if self._peek(1) != "=":
                raise self._err("expected '=' in inline table", kv_line)
            self._advance(1)
            self._skip_inline_ws()
            val = self._parse_value()
            self._assign_dotted(tbl, kpath, val, kv_line)
            self._skip_inline_ws()
            if self._peek(1) == ",":
                self._advance(1)
                continue
            if self._peek(1) == "}":
                self._advance(1)
                return tbl
            raise self._err("expected ',' or '}' in inline table", start_line)

    def _parse_scalar(self) -> Any:
        val_line = self.line
        start = self.pos
        while self.pos < self.n and self.text[self.pos] not in (" ", "\t", "\n", "#", ",", "]", "}"):
            self.pos += 1
        token = self.text[start : self.pos]
        if not token:
            raise self._err("expected value", val_line)
        if token == "true":
            return True
        if token == "false":
            return False
        if _TOML_INT_RE.match(token):
            cleaned = token.replace("_", "")
            try:
                return int(cleaned, 0)
            except ValueError as exc:
                raise self._err(f"invalid integer {token!r}", val_line) from exc
        if _TOML_FLOAT_RE.match(token):
            cleaned = token.replace("_", "")
            try:
                return float(cleaned)
            except ValueError as exc:
                raise self._err(f"invalid float {token!r}", val_line) from exc
        raise self._err(f"invalid value {token!r}", val_line)


def parse_simple_toml(text: str) -> dict[str, Any]:
    """Parse a TOML document using the built-in zero-dependency Python 3.9 parser."""
    if not isinstance(text, str):
        raise ValueError("TOML input must be a string")
    return _TomlParser(text).parse()


def _normalize_swarm_config_dict(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Swarm config root must be a mapping/table")

    swarm_sec = raw.get("swarm")
    if swarm_sec is not None and not isinstance(swarm_sec, dict):
        raise ValueError("'swarm' section must be a table")
    sec = swarm_sec or {}

    raw_title = raw.get("title", sec.get("title", ""))
    if raw_title is not None and not isinstance(raw_title, str):
        raise ValueError("'title' must be a string")
    title = str(raw_title or "")

    raw_qf = raw.get("quota_fallback", sec.get("quota_fallback", ""))
    if isinstance(raw_qf, list):
        quota_fallback = ",".join(str(x).strip() for x in raw_qf if str(x).strip())
    elif raw_qf is None or isinstance(raw_qf, str):
        quota_fallback = str(raw_qf or "")
    else:
        raise ValueError("'quota_fallback' must be a string or list of driver names")

    raw_stall = raw.get("stall_timeout", sec.get("stall_timeout", 0.0))
    if isinstance(raw_stall, bool) or not isinstance(raw_stall, (int, float)):
        if raw_stall is None:
            raw_stall = 0.0
        else:
            raise ValueError("'stall_timeout' must be a number")
    stall_timeout = float(raw_stall)
    if stall_timeout < 0:
        raise ValueError("'stall_timeout' must be >= 0")

    raw_verify_cmd = raw.get("verify_cmd", sec.get("verify_cmd", ""))
    if raw_verify_cmd is not None and not isinstance(raw_verify_cmd, str):
        raise ValueError("'verify_cmd' must be a string")
    top_verify_cmd = str(raw_verify_cmd or "").strip()

    raw_plan = raw.get("plan", sec.get("plan"))
    if raw_plan is not None and not isinstance(raw_plan, dict):
        raise ValueError("'plan' must be a table/object")
    plan: Optional[dict[str, Any]] = json.loads(json.dumps(raw_plan)) if raw_plan is not None else None

    raw_channels = raw.get("channels", sec.get("channels", []))
    if not isinstance(raw_channels, list):
        raise ValueError("'channels' must be an array of tables")
    channels: list[dict[str, Any]] = []
    seen_channels: set[str] = set()
    for idx, ch in enumerate(raw_channels):
        if not isinstance(ch, dict) or "name" not in ch:
            raise ValueError(f"channels[{idx}] must be a table with a 'name' field")
        ch_name = validate_channel_name(ch["name"])
        if ch_name in seen_channels:
            raise ValueError(f"Duplicate channel {ch_name!r} in config")
        seen_channels.add(ch_name)
        topic = ch.get("topic", "")
        if topic is not None and not isinstance(topic, str):
            raise ValueError(f"channels[{idx}].topic must be a string")
        channels.append({"name": ch_name, "topic": str(topic or "")})

    raw_workers = raw.get("workers", sec.get("workers", []))
    if not isinstance(raw_workers, list):
        raise ValueError("'workers' must be an array of tables")
    workers: list[dict[str, Any]] = []
    seen_workers: set[str] = set()
    for idx, w in enumerate(raw_workers):
        if not isinstance(w, dict) or "name" not in w:
            raise ValueError(f"workers[{idx}] must be a table with a 'name' field")
        w_name = validate_member_name(w["name"])
        if w_name in seen_workers:
            raise ValueError(f"Duplicate worker {w_name!r} in config")
        seen_workers.add(w_name)

        brief = w.get("brief", "")
        if brief is not None and not isinstance(brief, str):
            raise ValueError(f"workers[{idx}].brief must be a string")

        driver = str(w.get("driver") or "codex")
        if driver not in VALID_DRIVERS:
            raise ValueError(
                f"workers[{idx}].driver {driver!r} invalid; expected one of {VALID_DRIVERS}"
            )

        model_raw = w.get("model")
        if model_raw is not None and not isinstance(model_raw, str):
            raise ValueError(f"workers[{idx}].model must be a string")
        model = model_raw if model_raw else None

        ws_raw = w.get("workspace", w.get("workspace_mode", "inherit")) or "inherit"
        if not isinstance(ws_raw, str) or ws_raw not in VALID_WORKSPACE_MODES:
            raise ValueError(
                f"workers[{idx}].workspace {ws_raw!r} invalid; expected one of {VALID_WORKSPACE_MODES}"
            )

        w_ch_raw = w.get("channels", [])
        if w_ch_raw is None:
            w_ch_raw = []
        if not isinstance(w_ch_raw, list):
            raise ValueError(f"workers[{idx}].channels must be a list of channel names")
        w_channels: list[str] = []
        for c_item in w_ch_raw:
            norm_c = validate_channel_name(c_item)
            if norm_c not in w_channels:
                w_channels.append(norm_c)

        n_raw = w.get("n", 1)
        if n_raw is None:
            n_raw = 1
        if isinstance(n_raw, bool) or not isinstance(n_raw, int) or n_raw < 1:
            raise ValueError(f"workers[{idx}].n must be an integer >= 1")

        tasks_raw = w.get("tasks", [])
        if tasks_raw is None:
            tasks_raw = []
        if not isinstance(tasks_raw, list) or not all(isinstance(t, str) for t in tasks_raw):
            raise ValueError(f"workers[{idx}].tasks must be a list of strings")
        tasks_list = list(tasks_raw)

        shard_count = len(tasks_list) if tasks_list else n_raw
        if shard_count > 1:
            for k in range(1, shard_count + 1):
                validate_member_name(f"{w_name}-{k}")

        fork_raw = w.get("fork")
        if fork_raw is not None and not isinstance(fork_raw, str):
            raise ValueError(f"workers[{idx}].fork must be a string")
        fork_val = fork_raw.strip() if isinstance(fork_raw, str) and fork_raw.strip() else None
        if fork_val is not None and fork_val != "coordinator":
            validate_member_name(fork_val)

        owned_raw = w.get("owned_paths", [])
        if owned_raw is None:
            owned_raw = []
        if not isinstance(owned_raw, list) or not all(isinstance(p, str) for p in owned_raw):
            raise ValueError(f"workers[{idx}].owned_paths must be a list of glob strings")
        w_owned_paths = [p.strip() for p in owned_raw if p.strip()]

        w_vcmd_raw = w.get("verify_cmd", "")
        if w_vcmd_raw is not None and not isinstance(w_vcmd_raw, str):
            raise ValueError(f"workers[{idx}].verify_cmd must be a string")
        w_verify_cmd = str(w_vcmd_raw or "").strip()

        workers.append(
            {
                "name": w_name,
                "brief": str(brief or ""),
                "driver": driver,
                "model": model,
                "workspace": ws_raw,
                "channels": w_channels,
                "n": n_raw,
                "tasks": tasks_list,
                "fork": fork_val,
                "owned_paths": w_owned_paths,
                "verify_cmd": w_verify_cmd,
            }
        )

    raw_tasks = raw.get("tasks", sec.get("tasks", []))
    if raw_tasks is None:
        raw_tasks = []
    if not isinstance(raw_tasks, list):
        raise ValueError("'tasks' must be an array of tables")
    tasks: list[dict[str, Any]] = []
    seen_task_ids: set[str] = set()
    auto_idx = 1
    for idx, t_item in enumerate(raw_tasks):
        t_obj = t_item.to_dict() if isinstance(t_item, TaskRecord) else t_item
        if not isinstance(t_obj, dict):
            raise ValueError(f"tasks[{idx}] must be a table")
        raw_tid = t_obj.get("id")
        if raw_tid is None or (isinstance(raw_tid, str) and not raw_tid.strip()):
            while f"t-{auto_idx}" in seen_task_ids:
                auto_idx += 1
            tid = f"t-{auto_idx}"
            auto_idx += 1
        else:
            tid = validate_task_id(raw_tid.strip() if isinstance(raw_tid, str) else raw_tid)
        if tid in seen_task_ids:
            raise ValueError(f"Duplicate task id {tid!r} in config")
        seen_task_ids.add(tid)

        t_title = t_obj.get("title", "")
        if not isinstance(t_title, str) or not t_title.strip():
            raise ValueError(f"tasks[{idx}].title must be a non-empty string")

        t_desc = t_obj.get("description", "")
        if t_desc is not None and not isinstance(t_desc, str):
            raise ValueError(f"tasks[{idx}].description must be a string")

        t_assignee_raw = t_obj.get("assignee")
        if t_assignee_raw is not None and not isinstance(t_assignee_raw, str):
            raise ValueError(f"tasks[{idx}].assignee must be a string")
        t_assignee = (
            validate_member_name(t_assignee_raw.strip())
            if isinstance(t_assignee_raw, str) and t_assignee_raw.strip()
            else None
        )

        t_verifier_raw = t_obj.get("verifier")
        if t_verifier_raw is not None and not isinstance(t_verifier_raw, str):
            raise ValueError(f"tasks[{idx}].verifier must be a string")
        if isinstance(t_verifier_raw, str) and t_verifier_raw.strip():
            v_clean = t_verifier_raw.strip()
            t_verifier: Optional[str] = (
                "coordinator" if v_clean == "coordinator" else validate_member_name(v_clean)
            )
        else:
            t_verifier = None

        t_ch_raw = t_obj.get("channel") or "main"
        t_channel = validate_channel_name(t_ch_raw)

        t_deps_raw = t_obj.get("depends_on", [])
        if t_deps_raw is None:
            t_deps_raw = []
        if not isinstance(t_deps_raw, list):
            raise ValueError(f"tasks[{idx}].depends_on must be a list of task IDs")
        t_deps: list[str] = []
        for dep in t_deps_raw:
            dep_id = validate_task_id(dep.strip() if isinstance(dep, str) else dep)
            if dep_id == tid:
                raise ValueError(f"Task {tid!r} cannot depend on itself (dependency cycle)")
            if dep_id not in t_deps:
                t_deps.append(dep_id)

        tasks.append(
            {
                "id": tid,
                "title": t_title.strip(),
                "description": str(t_desc or ""),
                "assignee": t_assignee,
                "verifier": t_verifier,
                "channel": t_channel,
                "depends_on": t_deps,
            }
        )

    # Check cycle freedom across tasks defined in config
    cfg_adj: dict[str, list[str]] = {t["id"]: list(t["depends_on"]) for t in tasks}
    for start_id in cfg_adj:
        stack = list(cfg_adj[start_id])
        visited: set[str] = set()
        while stack:
            curr = stack.pop()
            if curr == start_id:
                raise ValueError(f"Dependency cycle detected in config tasks involving {start_id!r}")
            if curr not in visited and curr in cfg_adj:
                visited.add(curr)
                stack.extend(cfg_adj[curr])

    raw_hooks = raw.get("hooks", sec.get("hooks", []))
    if raw_hooks is None:
        raw_hooks = []
    if not isinstance(raw_hooks, list):
        raise ValueError("'hooks' must be an array of tables")
    hooks: list[dict[str, Any]] = []
    seen_hook_ids: set[str] = set()
    auto_hook_idx = 1
    for idx, h_item in enumerate(raw_hooks):
        h_obj = h_item.to_dict(redact_secret=True) if isinstance(h_item, HookRecord) else h_item
        if not isinstance(h_obj, dict):
            raise ValueError(f"hooks[{idx}] must be a table")

        raw_hid = h_obj.get("id")
        if raw_hid is None or (isinstance(raw_hid, str) and not raw_hid.strip()):
            while f"hook-{auto_hook_idx}" in seen_hook_ids:
                auto_hook_idx += 1
            hid = f"hook-{auto_hook_idx}"
            auto_hook_idx += 1
        else:
            hid = validate_hook_id(raw_hid.strip() if isinstance(raw_hid, str) else raw_hid)
        if hid in seen_hook_ids:
            raise ValueError(f"Duplicate hook id {hid!r} in config")
        seen_hook_ids.add(hid)

        raw_events = h_obj.get("events", [])
        if isinstance(raw_events, str):
            ev_candidates = [e.strip() for e in raw_events.split(",") if e.strip()]
        elif isinstance(raw_events, list):
            ev_candidates = [str(e).strip() for e in raw_events if str(e).strip()]
        else:
            raise ValueError(f"hooks[{idx}].events must be a list of hook event names")
        if not ev_candidates:
            raise ValueError(f"hooks[{idx}].events must be non-empty")
        h_events: list[str] = []
        for ev in ev_candidates:
            if ev not in VALID_HOOK_EVENTS:
                raise ValueError(
                    f"hooks[{idx}].events contains invalid event {ev!r}; "
                    f"expected one of {VALID_HOOK_EVENTS}"
                )
            if ev not in h_events:
                h_events.append(ev)

        h_kind = str(h_obj.get("kind") or "").strip()
        if h_kind not in VALID_HOOK_KINDS:
            raise ValueError(
                f"hooks[{idx}].kind {h_kind!r} invalid; expected one of {VALID_HOOK_KINDS}"
            )

        h_target_raw = h_obj.get("target")
        if not isinstance(h_target_raw, str) or not h_target_raw.strip():
            raise ValueError(f"hooks[{idx}].target must be a non-empty string")
        h_target = h_target_raw.strip()
        if h_kind == "http" and not h_target.startswith(("http://", "https://")):
            raise ValueError(
                f"hooks[{idx}].target {h_target!r} must start with http:// or https://"
            )

        h_enabled_raw = h_obj.get("enabled", True)
        if not isinstance(h_enabled_raw, bool):
            raise ValueError(f"hooks[{idx}].enabled must be a boolean")

        h_timeout_raw = h_obj.get("timeout_sec", h_obj.get("timeout", 10.0))
        if isinstance(h_timeout_raw, bool) or not isinstance(h_timeout_raw, (int, float)):
            raise ValueError(f"hooks[{idx}].timeout_sec must be a positive number")
        h_timeout = float(h_timeout_raw)
        if h_timeout <= 0:
            raise ValueError(f"hooks[{idx}].timeout_sec must be > 0")

        # Note: secret is intentionally omitted from normalized config so secrets never leak to TOML
        hooks.append(
            {
                "id": hid,
                "events": h_events,
                "kind": h_kind,
                "target": h_target,
                "enabled": h_enabled_raw,
                "timeout_sec": h_timeout,
            }
        )

    raw_memory = raw.get("memory", sec.get("memory", []))
    if raw_memory is None:
        raw_memory = []
    if not isinstance(raw_memory, list):
        raise ValueError("'memory' must be an array of tables")
    memory_entries: list[dict[str, Any]] = []
    seen_mem_keys: set[tuple[str, str]] = set()
    for idx, m_item in enumerate(raw_memory):
        m_obj = m_item.to_dict() if isinstance(m_item, MemoryRecord) else m_item
        if not isinstance(m_obj, dict):
            raise ValueError(f"memory[{idx}] must be a table")

        raw_ns = m_obj.get("namespace")
        if raw_ns is None or (isinstance(raw_ns, str) and not raw_ns.strip()):
            m_ns = "global"
        else:
            m_ns = validate_memory_namespace(raw_ns)

        raw_mkey = m_obj.get("key")
        if not isinstance(raw_mkey, str):
            raise ValueError(f"memory[{idx}].key must be a string")
        m_key = validate_memory_key(raw_mkey)

        if (m_ns, m_key) in seen_mem_keys:
            raise ValueError(f"Duplicate memory entry ({m_ns!r}, {m_key!r}) in config")
        seen_mem_keys.add((m_ns, m_key))

        raw_mval = m_obj.get("value", "")
        if not isinstance(raw_mval, str):
            raise ValueError(f"memory[{idx}].value must be a string")

        raw_mtags = m_obj.get("tags", [])
        if raw_mtags is None:
            raw_mtags = []
        if isinstance(raw_mtags, str):
            mtag_items = [t.strip() for t in raw_mtags.split(",") if t.strip()]
        elif isinstance(raw_mtags, list) and all(isinstance(t, str) for t in raw_mtags):
            mtag_items = [t.strip() for t in raw_mtags if t.strip()]
        else:
            raise ValueError(f"memory[{idx}].tags must be a list of strings")
        m_tags: list[str] = []
        for tg in mtag_items:
            if tg not in m_tags:
                m_tags.append(tg)

        raw_mpinned = m_obj.get("pinned", False)
        if not isinstance(raw_mpinned, bool):
            raise ValueError(f"memory[{idx}].pinned must be a boolean")

        memory_entries.append(
            {
                "namespace": m_ns,
                "key": m_key,
                "value": raw_mval,
                "tags": m_tags,
                "pinned": raw_mpinned,
            }
        )

    return {
        "title": title,
        "quota_fallback": quota_fallback,
        "stall_timeout": stall_timeout,
        "verify_cmd": top_verify_cmd,
        "plan": plan,
        "channels": channels,
        "workers": workers,
        "tasks": tasks,
        "hooks": hooks,
        "memory": memory_entries,
    }


def parse_swarm_config_text(text: str, fmt: str = "toml") -> dict[str, Any]:
    """Parse TOML (or JSON) swarm config text into a validated normalized dict."""
    if not isinstance(text, str):
        raise ValueError("Config text must be a string")
    fmt_clean = (fmt or "toml").strip().lower()
    stripped = text.lstrip()
    if fmt_clean == "json" or (fmt_clean in ("toml", "auto") and stripped.startswith("{")):
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON swarm config on line {exc.lineno}: {exc.msg}") from exc
    else:
        raw = parse_simple_toml(text)
    return _normalize_swarm_config_dict(raw)


def load_swarm_config(path: Union[str, Path]) -> dict[str, Any]:
    """Load and validate a swarm.toml (or .json) file from disk."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Swarm config file not found: {p}")
    fmt = "json" if p.suffix.lower() == ".json" else "toml"
    return parse_swarm_config_text(p.read_text(encoding="utf-8"), fmt=fmt)


def _format_toml_key(key: str) -> str:
    if _TOML_BARE_KEY_RE.match(key):
        return key
    return _format_toml_basic_string(key)


def _format_toml_basic_string(val: str) -> str:
    escaped = (
        val.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\f", "\\f")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _format_toml_multiline_or_basic(val: str) -> str:
    if "\n" in val and '"""' not in val and "\r" not in val and not val.endswith('"'):
        safe = val.replace("\\", "\\\\")
        return f'"""\n{safe}"""'
    return _format_toml_basic_string(val)


def _format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        return _format_toml_basic_string(val)
    if isinstance(val, list):
        inner = ", ".join(_format_toml_value(item) for item in val if item is not None)
        return f"[{inner}]"
    if isinstance(val, dict):
        pairs = [
            f"{_format_toml_key(str(k))} = {_format_toml_value(v)}"
            for k, v in val.items()
            if v is not None
        ]
        return "{ " + ", ".join(pairs) + " }"
    raise ValueError(f"Unsupported TOML value type: {type(val).__name__}")


def _is_array_of_tables(val: Any) -> bool:
    return isinstance(val, list) and len(val) > 0 and all(isinstance(x, dict) for x in val)


def _emit_toml_table(lines: list[str], path: list[str], data: dict[str, Any]) -> None:
    scalars: list[tuple[str, Any]] = []
    subtables: list[tuple[str, dict[str, Any]]] = []
    arr_tables: list[tuple[str, list[dict[str, Any]]]] = []

    for key, val in data.items():
        if val is None:
            continue
        if isinstance(val, dict):
            subtables.append((str(key), val))
        elif _is_array_of_tables(val):
            arr_tables.append((str(key), val))
        else:
            scalars.append((str(key), val))

    header = ".".join(_format_toml_key(p) for p in path)
    if scalars or (not subtables and not arr_tables):
        lines.append(f"[{header}]")
        for key, val in scalars:
            lines.append(f"{_format_toml_key(key)} = {_format_toml_value(val)}")
        lines.append("")

    for key, sub in subtables:
        _emit_toml_table(lines, path + [key], sub)

    for key, arr in arr_tables:
        arr_header = ".".join(_format_toml_key(p) for p in (path + [key]))
        for item in arr:
            lines.append(f"[[{arr_header}]]")
            nested_subs: list[tuple[str, dict[str, Any]]] = []
            nested_arrs: list[tuple[str, list[dict[str, Any]]]] = []
            for ik, iv in item.items():
                if iv is None:
                    continue
                if isinstance(iv, dict):
                    nested_subs.append((str(ik), iv))
                elif _is_array_of_tables(iv):
                    nested_arrs.append((str(ik), iv))
                else:
                    lines.append(f"{_format_toml_key(str(ik))} = {_format_toml_value(iv)}")
            lines.append("")
            for sk, sv in nested_subs:
                _emit_toml_table(lines, path + [key, sk], sv)
            for ak, av in nested_arrs:
                sub_arr_hdr = ".".join(_format_toml_key(p) for p in (path + [key, ak]))
                for sub_item in av:
                    lines.append(f"[[{sub_arr_hdr}]]")
                    for sik, siv in sub_item.items():
                        if siv is not None:
                            lines.append(f"{_format_toml_key(str(sik))} = {_format_toml_value(siv)}")
                    lines.append("")


def dump_swarm_config_toml(config: dict[str, Any]) -> str:
    """Serialize a swarm config dict into canonical round-trippable swarm.toml text."""
    norm = _normalize_swarm_config_dict(config)
    lines: list[str] = [
        "# Declarative Agent Swarm Configuration (swarm.toml)",
        f"title = {_format_toml_basic_string(norm['title'])}",
        f"quota_fallback = {_format_toml_basic_string(norm['quota_fallback'])}",
        f"stall_timeout = {_format_toml_value(norm['stall_timeout'])}",
    ]
    if norm.get("verify_cmd"):
        lines.append(f"verify_cmd = {_format_toml_basic_string(norm['verify_cmd'])}")
    lines.append("")

    if norm["plan"] is not None:
        _emit_toml_table(lines, ["plan"], norm["plan"])

    for ch in norm["channels"]:
        lines.append("[[channels]]")
        lines.append(f"name = {_format_toml_basic_string(ch['name'])}")
        lines.append(f"topic = {_format_toml_basic_string(ch.get('topic', ''))}")
        lines.append("")

    for w in norm["workers"]:
        lines.append("[[workers]]")
        lines.append(f"name = {_format_toml_basic_string(w['name'])}")
        lines.append(f"driver = {_format_toml_basic_string(w['driver'])}")
        if w.get("model"):
            lines.append(f"model = {_format_toml_basic_string(w['model'])}")
        lines.append(f"workspace = {_format_toml_basic_string(w['workspace'])}")
        if w.get("channels"):
            lines.append(f"channels = {_format_toml_value(w['channels'])}")
        if w.get("n", 1) != 1:
            lines.append(f"n = {int(w['n'])}")
        if w.get("tasks"):
            lines.append(f"tasks = {_format_toml_value(w['tasks'])}")
        if w.get("fork"):
            lines.append(f"fork = {_format_toml_basic_string(w['fork'])}")
        if w.get("owned_paths"):
            lines.append(f"owned_paths = {_format_toml_value(w['owned_paths'])}")
        if w.get("verify_cmd"):
            lines.append(f"verify_cmd = {_format_toml_basic_string(w['verify_cmd'])}")
        lines.append(f"brief = {_format_toml_multiline_or_basic(w.get('brief', ''))}")
        lines.append("")

    for t in norm.get("tasks", []):
        lines.append("[[tasks]]")
        lines.append(f"id = {_format_toml_basic_string(t['id'])}")
        lines.append(f"title = {_format_toml_basic_string(t['title'])}")
        if t.get("assignee"):
            lines.append(f"assignee = {_format_toml_basic_string(t['assignee'])}")
        if t.get("verifier"):
            lines.append(f"verifier = {_format_toml_basic_string(t['verifier'])}")
        lines.append(f"channel = {_format_toml_basic_string(t.get('channel', 'main'))}")
        if t.get("depends_on"):
            lines.append(f"depends_on = {_format_toml_value(t['depends_on'])}")
        if t.get("description"):
            lines.append(
                f"description = {_format_toml_multiline_or_basic(t.get('description', ''))}"
            )
        lines.append("")

    for h in norm.get("hooks", []):
        lines.append("[[hooks]]")
        lines.append(f"id = {_format_toml_basic_string(h['id'])}")
        lines.append(f"kind = {_format_toml_basic_string(h['kind'])}")
        lines.append(f"events = {_format_toml_value(h['events'])}")
        lines.append(f"target = {_format_toml_basic_string(h['target'])}")
        lines.append(f"enabled = {_format_toml_value(bool(h.get('enabled', True)))}")
        lines.append(f"timeout_sec = {_format_toml_value(float(h.get('timeout_sec', 10.0)))}")
        lines.append("")

    for mem in norm.get("memory", []):
        lines.append("[[memory]]")
        lines.append(f"namespace = {_format_toml_basic_string(mem['namespace'])}")
        lines.append(f"key = {_format_toml_basic_string(mem['key'])}")
        lines.append(f"pinned = {_format_toml_value(bool(mem.get('pinned', False)))}")
        if mem.get("tags"):
            lines.append(f"tags = {_format_toml_value(mem['tags'])}")
        lines.append(f"value = {_format_toml_multiline_or_basic(mem.get('value', ''))}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_swarm_config_template(title: str = "Project Swarm") -> str:
    """Render a commented starter swarm.toml template."""
    template_cfg: dict[str, Any] = {
        "title": title or "Project Swarm",
        "quota_fallback": "claude,gemini",
        "stall_timeout": 180.0,
        "plan": {
            "goal": {
                "title": title or "Project Swarm",
                "line": "Parallel implementation with independent verification",
            },
            "threads": [
                {"name": "implementation", "workers": ["implementer"], "status": "planned"},
                {"name": "verification", "workers": ["verifier"], "status": "planned"},
            ],
        },
        "channels": [
            {"name": "dev", "topic": "Implementation and verification updates"},
        ],
        "workers": [
            {
                "name": "implementer",
                "driver": "mock",
                "workspace": "inherit",
                "channels": ["dev"],
                "brief": "Implement the assigned feature slice and hand off [done] to @verifier.",
            },
            {
                "name": "verifier",
                "driver": "mock",
                "workspace": "inherit",
                "channels": ["dev"],
                "brief": "Verify changes independently, run tests, and report [done] to @coordinator.",
            },
        ],
    }
    header_hint = (
        "# Switch worker `driver` to \"codex\", \"claude\", \"gemini\", or \"command\" for live runs.\n"
    )
    return header_hint + dump_swarm_config_toml(template_cfg)


# ------------------------------------------------------------------
# Sandbox-Safe Multi-Swarm Workspace Registry (v0.9.0)
# ------------------------------------------------------------------

_REGISTRY_LOCK = threading.Lock()


def _fallback_temp_registry_path() -> Path:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    fallback = (Path(tempfile.gettempdir()) / f"agent-swarm-{uid}" / "registry.json").resolve()
    fallback.parent.mkdir(parents=True, exist_ok=True)
    return fallback


def resolve_registry_path(registry_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve the local multi-swarm registry JSON path with sandbox-safe /tmp fallback."""
    if registry_path is not None and str(registry_path).strip() != "":
        explicit = Path(registry_path).expanduser().resolve()
        explicit.parent.mkdir(parents=True, exist_ok=True)
        return explicit

    env_reg = os.environ.get("SWARM_REGISTRY", "").strip()
    if env_reg:
        from_env = Path(env_reg).expanduser().resolve()
        try:
            from_env.parent.mkdir(parents=True, exist_ok=True)
            return from_env
        except OSError:
            return _fallback_temp_registry_path()

    try:
        default_path = (Path.home() / ".agent-swarm" / "registry.json").resolve()
        default_path.parent.mkdir(parents=True, exist_ok=True)
        # Verify actual write permission (handles macOS Seatbelt / container sandboxes)
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(default_path.parent),
            prefix=".reg_probe_",
            delete=True,
        ) as probe:
            probe.write("")
            probe.flush()
        return default_path
    except OSError:
        return _fallback_temp_registry_path()


def _read_registry_unlocked(reg_file: Path) -> dict[str, dict[str, Any]]:
    if not reg_file.is_file():
        return {}
    try:
        parsed = json.loads(reg_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    swarms = parsed.get("swarms")
    if not isinstance(swarms, dict):
        return {}
    clean: dict[str, dict[str, Any]] = {}
    for k, v in swarms.items():
        if isinstance(k, str) and isinstance(v, dict):
            clean[k] = dict(v)
    return clean


def _write_registry_atomic_unlocked(
    reg_file: Path,
    swarms: dict[str, dict[str, Any]],
) -> None:
    reg_file.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"swarms": swarms}, ensure_ascii=False, indent=2) + "\n"
    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(reg_file.parent),
        prefix=".registry_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
        os.replace(tmp_name, str(reg_file))
    except BaseException:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass
        raise


def register_swarm_instance(
    db_path: Union[str, Path],
    *,
    title: str = "",
    workspace_root: Optional[str] = None,
    web_url: Optional[str] = None,
    registry_path: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Register or update a Swarm SQLite instance in the local multi-swarm registry."""
    resolved_db = Path(db_path).expanduser().resolve()
    key = str(resolved_db)
    reg_file = resolve_registry_path(registry_path)

    with _REGISTRY_LOCK:
        swarms = _read_registry_unlocked(reg_file)
        prev = swarms.get(key, {})
        max_prev_ts = max(
            (float(item.get("updated_at", 0.0) or 0.0) for item in swarms.values()),
            default=0.0,
        )

        eff_title = title if title else str(prev.get("title") or "")
        if workspace_root is not None:
            eff_ws: Optional[str] = workspace_root or None
        elif prev.get("workspace_root"):
            eff_ws = str(prev["workspace_root"])
        elif resolved_db.parent.name == ".swarm":
            eff_ws = str(resolved_db.parent.parent)
        else:
            eff_ws = None

        if web_url is not None:
            eff_url: Optional[str] = web_url or None
        else:
            eff_url = str(prev["web_url"]) if prev.get("web_url") else None

        now_ts = max(time.time(), max_prev_ts + 1e-6)
        entry: dict[str, Any] = {
            "db_path": key,
            "title": eff_title,
            "workspace_root": eff_ws,
            "web_url": eff_url,
            "updated_at": now_ts,
        }
        swarms[key] = entry
        _write_registry_atomic_unlocked(reg_file, swarms)
        return dict(entry)


def list_registered_swarms(
    *,
    registry_path: Optional[Union[str, Path]] = None,
    prune_missing: bool = True,
) -> list[dict[str, Any]]:
    """List registered swarm instances sorted by updated_at descending."""
    reg_file = resolve_registry_path(registry_path)
    with _REGISTRY_LOCK:
        swarms = _read_registry_unlocked(reg_file)
        if not swarms:
            return []

        kept: dict[str, dict[str, Any]] = {}
        pruned = False
        for key, entry in swarms.items():
            db_str = str(entry.get("db_path") or key)
            if prune_missing and not Path(db_str).is_file():
                pruned = True
                continue
            kept[key] = dict(entry)

        if pruned:
            try:
                _write_registry_atomic_unlocked(reg_file, kept)
            except OSError:
                pass

        entries = list(kept.values())
        entries.sort(key=lambda item: float(item.get("updated_at", 0.0) or 0.0), reverse=True)
        return entries
