from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any, Optional, Union

VALID_STATUSES = ("waiting", "working", "stopped", "killed")
VALID_MODES = ("spawn", "external")
VALID_DRIVERS = ("codex", "claude", "gemini", "command", "mock", "external")
VALID_WORKSPACE_MODES = ("inherit", "worktree", "branch")
PRIVILEGED_VIEWERS = ("coordinator", "monitor", "narrator", "human")
WAKE_ALL_CHANNEL_VIEWERS = ("coordinator", "monitor", "narrator")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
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
