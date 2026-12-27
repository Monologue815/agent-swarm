from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Iterator, Optional, Sequence, Union

from agent_swarm.protocol import (
    ChannelRecord,
    MemberRecord,
    MessageRecord,
    PRIVILEGED_VIEWERS,
    TaskRecord,
    VALID_DRIVERS,
    VALID_MODES,
    VALID_STATUSES,
    VALID_TASK_STATUSES,
    VALID_WORKSPACE_MODES,
    WAKE_ALL_CHANNEL_VIEWERS,
    parse_mentions,
    parse_screenshots,
    resolve_db_path,
    split_group_member_name,
    validate_channel_name,
    validate_member_name,
    validate_task_id,
)


def _now_utc() -> tuple[str, float]:
    epoch = time.time()
    iso = datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return iso, epoch


def _normalize_channels(channels: Optional[list[str]]) -> list[str]:
    if not channels:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in channels:
        ch = validate_channel_name(raw)
        if ch not in seen:
            seen.add(ch)
            result.append(ch)
    return result


class SwarmStore:
    """SQLite WAL-backed shared message board, roster, and channel store."""

    _UPDATABLE_MEMBER_COLUMNS = {
        "status",
        "mode",
        "driver",
        "model",
        "workspace_mode",
        "workspace_path",
        "branch_name",
        "brief",
        "session_id",
        "pid",
        "added_by",
        "last_seen_seq",
        "last_error",
    }

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        workspace: Optional[Union[str, Path]] = None,
    ) -> None:
        self.db_path: Path = resolve_db_path(db_path, workspace=workspace)
        self._local = threading.local()
        self._conns_lock = threading.Lock()
        self._conns: list[sqlite3.Connection] = []
        self._wakeup_cond = threading.Condition()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=5.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._local.conn = conn
            with self._conns_lock:
                self._conns.append(conn)
        return conn

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._get_conn()
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield conn
            conn.execute("COMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    def close(self) -> None:
        with self._conns_lock:
            conns = list(self._conns)
            self._conns.clear()
        self._local = threading.local()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def __enter__(self) -> SwarmStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _init_db(self) -> None:
        now_iso, now_epoch = _now_utc()
        with self._write_tx() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channels (
                    name TEXT PRIMARY KEY,
                    topic TEXT NOT NULL DEFAULT '',
                    creator TEXT NOT NULL DEFAULT 'coordinator',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    created_epoch REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_subscribers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    member TEXT NOT NULL,
                    UNIQUE(channel, member)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS members (
                    name TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    driver TEXT NOT NULL,
                    model TEXT,
                    workspace_mode TEXT NOT NULL,
                    workspace_path TEXT,
                    branch_name TEXT,
                    brief TEXT NOT NULL DEFAULT '',
                    session_id TEXT,
                    pid INTEGER,
                    added_by TEXT NOT NULL DEFAULT 'coordinator',
                    last_seen_seq INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    created_epoch REAL NOT NULL,
                    updated_epoch REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    text TEXT NOT NULL,
                    mentions_json TEXT NOT NULL,
                    channel_mentions_json TEXT NOT NULL,
                    mention_all INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    created_epoch REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_channel_seq ON messages(channel, seq)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    assignee TEXT,
                    verifier TEXT,
                    channel TEXT NOT NULL DEFAULT 'main',
                    depends_on_json TEXT NOT NULL DEFAULT '[]',
                    dispatched INTEGER NOT NULL DEFAULT 0,
                    result_seq INTEGER,
                    result_summary TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO channels (name, topic, creator, archived, created_at, created_epoch)
                VALUES ('main', 'Main swarm board', 'coordinator', 0, ?, ?)
                """,
                (now_iso, now_epoch),
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('created_epoch', ?)",
                (str(now_epoch),),
            )

    # ------------------------------------------------------------------
    # Metadata KV & Plan Overview
    # ------------------------------------------------------------------

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        conn = self._get_conn()
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        return str(row["value"])

    def set_meta(self, key: str, value: Optional[str]) -> None:
        with self._write_tx() as conn:
            if value is None:
                conn.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str(value)),
                )

    def set_title(self, title: str) -> None:
        if not isinstance(title, str):
            raise ValueError("title must be a string")
        self.set_meta("title", title)

    def get_title(self) -> str:
        val = self.get_meta("title")
        return val if val is not None else "Agent Swarm"

    def set_plan(self, plan: Optional[dict[str, Any]]) -> None:
        if plan is None:
            self.set_meta("plan_json", None)
            return
        if not isinstance(plan, dict):
            raise ValueError("plan must be a dict")
        self.set_meta("plan_json", json.dumps(plan, ensure_ascii=False))

    def get_plan(self) -> Optional[dict[str, Any]]:
        raw = self.get_meta("plan_json")
        if not raw:
            return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    # ------------------------------------------------------------------
    # Internal row hydration helpers
    # ------------------------------------------------------------------

    def _get_member_channels(self, conn: sqlite3.Connection, member: str) -> list[str]:
        rows = conn.execute(
            "SELECT channel FROM channel_subscribers WHERE member = ? ORDER BY id ASC",
            (member,),
        ).fetchall()
        return [str(r["channel"]) for r in rows]

    def _row_to_member(self, conn: sqlite3.Connection, row: sqlite3.Row) -> MemberRecord:
        name = str(row["name"])
        return MemberRecord(
            name=name,
            status=str(row["status"]),
            mode=str(row["mode"]),
            driver=str(row["driver"]),
            model=row["model"],
            workspace_mode=str(row["workspace_mode"]),
            workspace_path=row["workspace_path"],
            branch_name=row["branch_name"],
            brief=str(row["brief"] or ""),
            session_id=row["session_id"],
            pid=int(row["pid"]) if row["pid"] is not None else None,
            channels=self._get_member_channels(conn, name),
            added_by=str(row["added_by"]),
            last_seen_seq=int(row["last_seen_seq"]),
            last_error=row["last_error"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _row_to_message(self, row: sqlite3.Row) -> MessageRecord:
        return MessageRecord(
            seq=int(row["seq"]),
            sender=str(row["sender"]),
            channel=str(row["channel"]),
            text=str(row["text"]),
            mentions=list(json.loads(row["mentions_json"])),
            channel_mentions=list(json.loads(row["channel_mentions_json"])),
            mention_all=bool(row["mention_all"]),
            created_at=str(row["created_at"]),
        )

    def _row_to_channel(self, conn: sqlite3.Connection, row: sqlite3.Row) -> ChannelRecord:
        ch_name = str(row["name"])
        subs = conn.execute(
            "SELECT member FROM channel_subscribers WHERE channel = ? ORDER BY id ASC",
            (ch_name,),
        ).fetchall()
        return ChannelRecord(
            name=ch_name,
            topic=str(row["topic"] or ""),
            creator=str(row["creator"] or "coordinator"),
            archived=bool(row["archived"]),
            subscribers=[str(r["member"]) for r in subs],
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _validate_member_enums(
        *,
        status: Optional[str] = None,
        mode: Optional[str] = None,
        driver: Optional[str] = None,
        workspace_mode: Optional[str] = None,
    ) -> None:
        if status is not None and status not in VALID_STATUSES:
            raise ValueError(f"Invalid member status {status!r}; expected one of {VALID_STATUSES}")
        if mode is not None and mode not in VALID_MODES:
            raise ValueError(f"Invalid member mode {mode!r}; expected one of {VALID_MODES}")
        if driver is not None and driver not in VALID_DRIVERS:
            raise ValueError(f"Invalid driver {driver!r}; expected one of {VALID_DRIVERS}")
        if workspace_mode is not None and workspace_mode not in VALID_WORKSPACE_MODES:
            raise ValueError(
                f"Invalid workspace_mode {workspace_mode!r}; expected one of {VALID_WORKSPACE_MODES}"
            )

    def _ensure_channel_usable_in_tx(
        self,
        conn: sqlite3.Connection,
        channel: str,
        *,
        auto_create: bool = False,
        creator: str = "coordinator",
    ) -> None:
        row = conn.execute(
            "SELECT archived FROM channels WHERE name = ?",
            (channel,),
        ).fetchone()
        if row is None:
            if not auto_create:
                raise ValueError(f"Channel {channel!r} does not exist")
            now_iso, now_epoch = _now_utc()
            conn.execute(
                """
                INSERT INTO channels (name, topic, creator, archived, created_at, created_epoch)
                VALUES (?, '', ?, 0, ?, ?)
                """,
                (channel, creator, now_iso, now_epoch),
            )
            return
        if bool(row["archived"]):
            raise ValueError(f"Channel {channel!r} is archived")

    def save_artifact(self, name_hint: str, content: str) -> str:
        """Persist large content under <db_dir>/artifacts/ and return its absolute path."""
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        artifacts_dir = (self.db_path.parent / "artifacts").resolve()
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        raw_hint = name_hint if isinstance(name_hint, str) else "artifact"
        sanitized = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_hint).strip("._-")[:64]
        if not sanitized:
            sanitized = "artifact"

        ts_ms = int(time.time() * 1000)
        candidate = artifacts_dir / f"{sanitized}_{ts_ms}.md"
        while candidate.exists():
            ts_ms += 1
            candidate = artifacts_dir / f"{sanitized}_{ts_ms}.md"

        candidate.write_text(content, encoding="utf-8")
        return str(candidate.resolve())

    def _insert_message_in_tx(
        self,
        conn: sqlite3.Connection,
        sender: str,
        text: str,
        channel: str = "main",
        *,
        offload_threshold: int = 8000,
    ) -> MessageRecord:
        clean_sender = sender.strip() if isinstance(sender, str) else ""
        if not clean_sender:
            raise ValueError("sender must be a non-empty string")
        if not isinstance(text, str):
            raise ValueError("text must be a string")

        norm_channel = validate_channel_name(channel or "main")
        mentions, channel_mentions, mention_all = parse_mentions(text)
        if "main" in channel_mentions:
            raise ValueError("Mentioning @#main is not allowed; use @all instead")

        self._ensure_channel_usable_in_tx(conn, norm_channel, auto_create=False)

        stored_text = text
        if offload_threshold > 0 and len(text) > offload_threshold:
            artifact_path = self.save_artifact(f"msg_{clean_sender}", text)
            stored_text = (
                f"{text[:2500]}\n\n"
                f"... [offloaded {len(text)} chars to {artifact_path}] ...\n\n"
                f"{text[-1000:]}"
            )

        now_iso, now_epoch = _now_utc()
        cur = conn.execute(
            """
            INSERT INTO messages (
                sender, channel, text, mentions_json, channel_mentions_json,
                mention_all, created_at, created_epoch
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_sender,
                norm_channel,
                stored_text,
                json.dumps(mentions),
                json.dumps(channel_mentions),
                1 if mention_all else 0,
                now_iso,
                now_epoch,
            ),
        )
        seq = int(cur.lastrowid)
        return MessageRecord(
            seq=seq,
            sender=clean_sender,
            channel=norm_channel,
            text=stored_text,
            mentions=mentions,
            channel_mentions=channel_mentions,
            mention_all=mention_all,
            created_at=now_iso,
        )

    def _notify_waiters(self) -> None:
        with self._wakeup_cond:
            self._wakeup_cond.notify_all()

    # ------------------------------------------------------------------
    # Members
    # ------------------------------------------------------------------

    def add_member(
        self,
        name: str,
        brief: str = "",
        *,
        mode: str = "spawn",
        driver: str = "codex",
        model: Optional[str] = None,
        workspace_mode: str = "inherit",
        workspace_path: Optional[str] = None,
        branch_name: Optional[str] = None,
        channels: Optional[list[str]] = None,
        added_by: str = "coordinator",
        status: str = "waiting",
        start_at_head: bool = True,
        post_brief: bool = True,
    ) -> MemberRecord:
        validate_member_name(name)
        self._validate_member_enums(
            status=status,
            mode=mode,
            driver=driver,
            workspace_mode=workspace_mode,
        )
        norm_channels = _normalize_channels(channels)
        now_iso, now_epoch = _now_utc()
        posted = False

        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT status FROM members WHERE name = ?",
                (name,),
            ).fetchone()
            if existing is not None:
                raise ValueError(
                    f"Member {name!r} already exists (status={existing['status']!r}); "
                    "member names cannot be reused"
                )

            for ch in norm_channels:
                self._ensure_channel_usable_in_tx(conn, ch, auto_create=True, creator=added_by)

            head_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS h FROM messages").fetchone()
            initial_seq = int(head_row["h"]) if start_at_head else 0

            conn.execute(
                """
                INSERT INTO members (
                    name, status, mode, driver, model, workspace_mode, workspace_path,
                    branch_name, brief, session_id, pid, added_by, last_seen_seq,
                    last_error, created_at, updated_at, created_epoch, updated_epoch
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    name,
                    status,
                    mode,
                    driver,
                    model,
                    workspace_mode,
                    workspace_path,
                    branch_name,
                    brief or "",
                    added_by,
                    initial_seq,
                    now_iso,
                    now_iso,
                    now_epoch,
                    now_epoch,
                ),
            )

            for ch in norm_channels:
                conn.execute(
                    "INSERT OR IGNORE INTO channel_subscribers (channel, member) VALUES (?, ?)",
                    (ch, name),
                )

            if post_brief and brief and brief.strip():
                target_channel = norm_channels[0] if norm_channels else "main"
                prefix = f"@{name}"
                if brief == prefix or brief.startswith(f"{prefix} "):
                    msg_text = brief
                else:
                    msg_text = f"{prefix} {brief}"
                self._insert_message_in_tx(conn, added_by, msg_text, channel=target_channel)
                posted = True

            row = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            record = self._row_to_member(conn, row)

        if posted:
            self._notify_waiters()
        return record

    def join_member(
        self,
        name: str,
        *,
        driver: str = "external",
        model: Optional[str] = None,
        workspace_path: Optional[str] = None,
        channels: Optional[list[str]] = None,
        brief: str = "",
    ) -> MemberRecord:
        validate_member_name(name)
        self._validate_member_enums(mode="external", driver=driver)
        norm_channels = _normalize_channels(channels)
        now_iso, now_epoch = _now_utc()
        posted = False

        with self._write_tx() as conn:
            for ch in norm_channels:
                self._ensure_channel_usable_in_tx(conn, ch, auto_create=True, creator="coordinator")

            existing = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            if existing is None:
                head_row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS h FROM messages"
                ).fetchone()
                initial_seq = int(head_row["h"])
                conn.execute(
                    """
                    INSERT INTO members (
                        name, status, mode, driver, model, workspace_mode, workspace_path,
                        branch_name, brief, session_id, pid, added_by, last_seen_seq,
                        last_error, created_at, updated_at, created_epoch, updated_epoch
                    )
                    VALUES (?, 'waiting', 'external', ?, ?, 'inherit', ?, NULL, ?, NULL, NULL, 'coordinator', ?, NULL, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        driver,
                        model,
                        workspace_path,
                        brief or "",
                        initial_seq,
                        now_iso,
                        now_iso,
                        now_epoch,
                        now_epoch,
                    ),
                )
            else:
                if str(existing["status"]) == "killed":
                    raise ValueError(
                        f"Member {name!r} was killed and cannot rejoin; choose a new name"
                    )
                new_model = model if model is not None else existing["model"]
                new_ws_path = (
                    workspace_path if workspace_path is not None else existing["workspace_path"]
                )
                new_brief = brief if brief else str(existing["brief"] or "")
                conn.execute(
                    """
                    UPDATE members
                    SET status = 'waiting',
                        mode = 'external',
                        driver = ?,
                        model = ?,
                        workspace_path = ?,
                        brief = ?,
                        updated_at = ?,
                        updated_epoch = ?
                    WHERE name = ?
                    """,
                    (
                        driver,
                        new_model,
                        new_ws_path,
                        new_brief,
                        now_iso,
                        now_epoch,
                        name,
                    ),
                )

            for ch in norm_channels:
                conn.execute(
                    "INSERT OR IGNORE INTO channel_subscribers (channel, member) VALUES (?, ?)",
                    (ch, name),
                )

            member_channels = self._get_member_channels(conn, name)
            if brief and brief.strip():
                target_channel = (
                    norm_channels[0]
                    if norm_channels
                    else (member_channels[0] if member_channels else "main")
                )
                prefix = f"@{name}"
                msg_text = (
                    brief
                    if (brief == prefix or brief.startswith(f"{prefix} "))
                    else f"{prefix} {brief}"
                )
                self._insert_message_in_tx(conn, "coordinator", msg_text, channel=target_channel)
                posted = True

            row = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            record = self._row_to_member(conn, row)

        if posted:
            self._notify_waiters()
        return record

    def get_member(self, name: str) -> Optional[MemberRecord]:
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return self._row_to_member(conn, row)

    def list_members(self, include_killed: bool = True) -> list[MemberRecord]:
        conn = self._get_conn()
        if include_killed:
            rows = conn.execute("SELECT * FROM members ORDER BY rowid ASC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM members WHERE status != 'killed' ORDER BY rowid ASC"
            ).fetchall()
        return [self._row_to_member(conn, row) for row in rows]

    def update_member(self, name: str, **fields: Any) -> MemberRecord:
        unknown = set(fields.keys()) - (self._UPDATABLE_MEMBER_COLUMNS | {"channels"})
        if unknown:
            raise ValueError(f"Unknown member fields: {sorted(unknown)}")

        self._validate_member_enums(
            status=fields.get("status"),
            mode=fields.get("mode"),
            driver=fields.get("driver"),
            workspace_mode=fields.get("workspace_mode"),
        )

        has_channels = "channels" in fields
        norm_channels = _normalize_channels(fields.get("channels")) if has_channels else []
        now_iso, now_epoch = _now_utc()

        with self._write_tx() as conn:
            existing = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            if existing is None:
                raise ValueError(f"Member {name!r} does not exist")

            col_updates: list[str] = []
            params: list[Any] = []
            for col in sorted(self._UPDATABLE_MEMBER_COLUMNS):
                if col in fields:
                    col_updates.append(f"{col} = ?")
                    params.append(fields[col])

            col_updates.append("updated_at = ?")
            params.append(now_iso)
            col_updates.append("updated_epoch = ?")
            params.append(now_epoch)
            params.append(name)

            conn.execute(
                f"UPDATE members SET {', '.join(col_updates)} WHERE name = ?",
                tuple(params),
            )

            if has_channels:
                for ch in norm_channels:
                    self._ensure_channel_usable_in_tx(conn, ch, auto_create=True)
                conn.execute("DELETE FROM channel_subscribers WHERE member = ?", (name,))
                for ch in norm_channels:
                    conn.execute(
                        "INSERT OR IGNORE INTO channel_subscribers (channel, member) VALUES (?, ?)",
                        (ch, name),
                    )

            row = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            return self._row_to_member(conn, row)

    def kill_member(self, name: str) -> list[MemberRecord]:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Member name must be a non-empty string")
        now_iso, now_epoch = _now_utc()

        with self._write_tx() as conn:
            exact = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
            if exact is not None:
                if str(exact["status"]) != "killed":
                    conn.execute(
                        """
                        UPDATE members
                        SET status = 'killed', updated_at = ?, updated_epoch = ?
                        WHERE name = ?
                        """,
                        (now_iso, now_epoch, name),
                    )
                updated = conn.execute("SELECT * FROM members WHERE name = ?", (name,)).fetchone()
                return [self._row_to_member(conn, updated)]

            group_re = re.compile(rf"^{re.escape(name)}-\d+$")
            candidates = conn.execute(
                "SELECT * FROM members WHERE name LIKE ? AND status != 'killed' ORDER BY rowid ASC",
                (f"{name}-%",),
            ).fetchall()
            matched_names = [
                str(r["name"]) for r in candidates if group_re.match(str(r["name"]))
            ]
            if not matched_names:
                raise ValueError(f"No active member or numbered group found matching {name!r}")

            killed_records: list[MemberRecord] = []
            for m_name in matched_names:
                conn.execute(
                    """
                    UPDATE members
                    SET status = 'killed', updated_at = ?, updated_epoch = ?
                    WHERE name = ?
                    """,
                    (now_iso, now_epoch, m_name),
                )
                row = conn.execute("SELECT * FROM members WHERE name = ?", (m_name,)).fetchone()
                killed_records.append(self._row_to_member(conn, row))
            return killed_records

    # ------------------------------------------------------------------
    # Channels
    # ------------------------------------------------------------------

    def create_channel(
        self,
        name: str,
        topic: str = "",
        creator: str = "coordinator",
    ) -> ChannelRecord:
        norm = validate_channel_name(name)
        now_iso, now_epoch = _now_utc()
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT name FROM channels WHERE name = ?",
                (norm,),
            ).fetchone()
            if existing is not None:
                raise ValueError(f"Channel {norm!r} already exists")
            conn.execute(
                """
                INSERT INTO channels (name, topic, creator, archived, created_at, created_epoch)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                (norm, topic or "", creator or "coordinator", now_iso, now_epoch),
            )
            row = conn.execute("SELECT * FROM channels WHERE name = ?", (norm,)).fetchone()
            return self._row_to_channel(conn, row)

    def get_channel(self, name: str) -> Optional[ChannelRecord]:
        norm = validate_channel_name(name)
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM channels WHERE name = ?", (norm,)).fetchone()
        if row is None:
            return None
        return self._row_to_channel(conn, row)

    def list_channels(self, include_archived: bool = True) -> list[ChannelRecord]:
        conn = self._get_conn()
        if include_archived:
            rows = conn.execute(
                "SELECT * FROM channels ORDER BY CASE WHEN name = 'main' THEN 0 ELSE 1 END, rowid ASC"
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM channels
                WHERE archived = 0
                ORDER BY CASE WHEN name = 'main' THEN 0 ELSE 1 END, rowid ASC
                """
            ).fetchall()
        return [self._row_to_channel(conn, row) for row in rows]

    def subscribe(self, channel: str, member: str) -> None:
        norm_ch = validate_channel_name(channel)
        if not isinstance(member, str) or not member.strip():
            raise ValueError("member must be a non-empty string")
        with self._write_tx() as conn:
            self._ensure_channel_usable_in_tx(conn, norm_ch, auto_create=False)
            conn.execute(
                "INSERT OR IGNORE INTO channel_subscribers (channel, member) VALUES (?, ?)",
                (norm_ch, member.strip()),
            )

    def unsubscribe(self, channel: str, member: str) -> None:
        norm_ch = validate_channel_name(channel)
        if not isinstance(member, str) or not member.strip():
            raise ValueError("member must be a non-empty string")
        with self._write_tx() as conn:
            conn.execute(
                "DELETE FROM channel_subscribers WHERE channel = ? AND member = ?",
                (norm_ch, member.strip()),
            )

    def archive_channel(self, channel: str) -> None:
        norm_ch = validate_channel_name(channel)
        if norm_ch == "main":
            raise ValueError("Cannot archive the 'main' channel")
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT name FROM channels WHERE name = ?",
                (norm_ch,),
            ).fetchone()
            if existing is None:
                raise ValueError(f"Channel {norm_ch!r} does not exist")
            conn.execute("UPDATE channels SET archived = 1 WHERE name = ?", (norm_ch,))

    # ------------------------------------------------------------------
    # Board & Wakeups
    # ------------------------------------------------------------------

    def head_seq(self) -> int:
        conn = self._get_conn()
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS h FROM messages").fetchone()
        return int(row["h"])

    def post_message(
        self,
        sender: str,
        text: str,
        channel: str = "main",
        *,
        offload_threshold: int = 8000,
    ) -> MessageRecord:
        with self._write_tx() as conn:
            record = self._insert_message_in_tx(
                conn,
                sender,
                text,
                channel=channel,
                offload_threshold=offload_threshold,
            )
        self._notify_waiters()
        return record

    def message_wakes_member(
        self,
        msg: MessageRecord,
        viewer: str,
        member_channels: Optional[set[str]] = None,
    ) -> bool:
        if not viewer or msg.sender == viewer:
            return False
        if msg.mention_all:
            return True
        if viewer in msg.mentions:
            return True
        base = split_group_member_name(viewer)
        if base is not None and base in msg.mentions:
            return True
        if msg.channel_mentions:
            if viewer in WAKE_ALL_CHANNEL_VIEWERS:
                return True
            if member_channels is None:
                conn = self._get_conn()
                member_channels = set(self._get_member_channels(conn, viewer))
            if any(ch in member_channels for ch in msg.channel_mentions):
                return True
        return False

    def read_messages(
        self,
        since: int = 0,
        *,
        seqs: Optional[Sequence[int]] = None,
        channel: Optional[str] = None,
        viewer: Optional[str] = None,
        mentions_only: bool = False,
        limit: int = 200,
    ) -> list[MessageRecord]:
        conn = self._get_conn()

        if seqs is not None:
            clean_seqs = sorted({int(s) for s in seqs if int(s) > 0})
            if not clean_seqs:
                return []
            placeholders = ", ".join("?" for _ in clean_seqs)
            if channel is not None and channel != "*" and channel != "":
                norm_ch = validate_channel_name(channel)
                params: tuple[Any, ...] = tuple(clean_seqs) + (norm_ch,)
                rows = conn.execute(
                    f"SELECT * FROM messages WHERE seq IN ({placeholders}) AND channel = ? ORDER BY seq ASC",
                    params,
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM messages WHERE seq IN ({placeholders}) ORDER BY seq ASC",
                    tuple(clean_seqs),
                ).fetchall()
            exact_msgs = [self._row_to_message(row) for row in rows]
            if mentions_only and viewer:
                sub_ch = set(self._get_member_channels(conn, viewer))
                return [
                    m for m in exact_msgs if self.message_wakes_member(m, viewer, sub_ch)
                ]
            return exact_msgs

        if limit <= 0:
            return []
        since_seq = max(0, int(since))

        if channel is not None and channel != "*":
            norm_ch = validate_channel_name(channel)
            rows = conn.execute(
                "SELECT * FROM messages WHERE seq > ? AND channel = ? ORDER BY seq ASC",
                (since_seq, norm_ch),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM messages WHERE seq > ? ORDER BY seq ASC",
                (since_seq,),
            ).fetchall()

        sub_channels: Optional[set[str]] = None
        restrict_unsubscribed = (
            channel is None
            and viewer is not None
            and viewer not in PRIVILEGED_VIEWERS
        )
        if restrict_unsubscribed or (mentions_only and viewer):
            sub_channels = set(self._get_member_channels(conn, viewer)) if viewer else set()

        results: list[MessageRecord] = []
        for row in rows:
            msg = self._row_to_message(row)
            wakes = (
                self.message_wakes_member(msg, viewer, sub_channels)
                if viewer
                else False
            )
            if restrict_unsubscribed:
                assert sub_channels is not None
                if msg.channel != "main" and msg.channel not in sub_channels and not wakes:
                    continue
            if mentions_only and viewer and not wakes:
                continue
            results.append(msg)
            if len(results) >= limit:
                break
        return results

    def get_unread_for_worker(self, name: str) -> list[MessageRecord]:
        member = self.get_member(name)
        if member is None:
            raise ValueError(f"Member {name!r} does not exist")
        if member.status == "killed":
            return []
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT * FROM messages WHERE seq > ? ORDER BY seq ASC",
            (member.last_seen_seq,),
        ).fetchall()
        sub_channels = set(member.channels)
        unread: list[MessageRecord] = []
        for row in rows:
            msg = self._row_to_message(row)
            if self.message_wakes_member(msg, name, sub_channels):
                unread.append(msg)
        return unread

    def wait_for_messages(
        self,
        since: int = 0,
        *,
        viewer: Optional[str] = None,
        mentions_only: bool = True,
        channel: Optional[str] = None,
        timeout: float = 300.0,
        poll_interval: float = 0.15,
    ) -> list[MessageRecord]:
        deadline = time.monotonic() + max(0.0, float(timeout))
        interval = max(0.01, float(poll_interval))

        while True:
            msgs = self.read_messages(
                since=since,
                channel=channel,
                viewer=viewer,
                mentions_only=mentions_only,
            )
            if msgs:
                return msgs
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            wait_slice = min(interval, remaining)
            with self._wakeup_cond:
                self._wakeup_cond.wait(timeout=wait_slice)

    def detect_stall(self, idle_seconds: float = 120.0) -> dict[str, Any]:
        conn = self._get_conn()
        head_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS head_seq, MAX(created_epoch) AS last_epoch FROM messages"
        ).fetchone()
        head = int(head_row["head_seq"])
        last_epoch = head_row["last_epoch"]
        if last_epoch is None:
            created_raw = self.get_meta("created_epoch")
            last_epoch = float(created_raw) if created_raw else time.time()
        else:
            last_epoch = float(last_epoch)

        member_rows = conn.execute(
            "SELECT name, status FROM members WHERE status != 'killed' ORDER BY rowid ASC"
        ).fetchall()
        non_killed_count = len(member_rows)
        working_members = [str(r["name"]) for r in member_rows if str(r["status"]) == "working"]
        waiting_members = [str(r["name"]) for r in member_rows if str(r["status"]) == "waiting"]

        latest_msg = conn.execute(
            "SELECT sender, text FROM messages ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        coordinator_done = (
            latest_msg is not None
            and str(latest_msg["sender"]) == "coordinator"
            and "[done]" in str(latest_msg["text"])
        )

        elapsed = max(0.0, time.time() - last_epoch)
        stalled = (
            len(working_members) == 0
            and len(waiting_members) > 0
            and elapsed >= float(idle_seconds)
        )
        unfinished_work = (
            bool(stalled)
            and non_killed_count > 0
            and len(working_members) == 0
            and not coordinator_done
        )
        return {
            "stalled": stalled,
            "unfinished_work": unfinished_work,
            "idle_seconds": round(elapsed, 3),
            "head_seq": head,
            "working_members": working_members,
            "waiting_members": waiting_members,
        }

    def record_stall_alert(self, seq: int) -> bool:
        """Record a stall alert at head seq; return False if already alerted for this seq."""
        seq_str = str(int(seq))
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'last_stall_alert_seq'"
            ).fetchone()
            if row is not None and str(row["value"]) == seq_str:
                return False
            conn.execute(
                """
                INSERT INTO meta (key, value) VALUES ('last_stall_alert_seq', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (seq_str,),
            )
            return True

    # ------------------------------------------------------------------
    # Warm Context Fork, Cross-Driver Handoff & Visual Timeline (v0.3.0)
    # ------------------------------------------------------------------

    def build_context_digest(
        self,
        source_name: str,
        max_messages: int = 20,
        max_chars: int = 6000,
    ) -> dict[str, Any]:
        """Build a compact warm-context digest for session forking or cross-driver handoff."""
        if not isinstance(source_name, str) or not source_name.strip():
            raise ValueError("source_name must be a non-empty string")
        clean_source = source_name.strip()
        member = None if clean_source == "coordinator" else self.get_member(clean_source)
        title = self.get_title()
        plan = self.get_plan()
        conn = self._get_conn()

        cap = max(1, int(max_messages))
        if clean_source == "coordinator":
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY seq DESC LIMIT ?",
                (cap,),
            ).fetchall()
            recent_msgs = [self._row_to_message(r) for r in reversed(rows)]
        else:
            all_rows = conn.execute("SELECT * FROM messages ORDER BY seq ASC").fetchall()
            sub_ch = set(member.channels) if member is not None else set()
            matched: list[MessageRecord] = []
            for r in all_rows:
                msg = self._row_to_message(r)
                if (
                    msg.sender == clean_source
                    or clean_source in msg.mentions
                    or self.message_wakes_member(msg, clean_source, sub_ch)
                ):
                    matched.append(msg)
            recent_msgs = matched[-cap:]

        lines: list[str] = [
            f"### Swarm Context Digest (source: @{clean_source})",
            f"- Swarm Title: {title}",
        ]
        if member is not None:
            lines.append(
                f"- Source Worker: @{member.name} (driver={member.driver}, "
                f"model={member.model or 'default'}, workspace={member.workspace_mode}"
                + (f", branch={member.branch_name}" if member.branch_name else "")
                + ")"
            )
            if member.brief:
                brief_preview = (
                    member.brief[:600] + "..." if len(member.brief) > 600 else member.brief
                )
                lines.append(f"- Original Brief: {brief_preview}")
        if isinstance(plan, dict):
            goal = plan.get("goal")
            if isinstance(goal, dict) and (goal.get("title") or goal.get("line")):
                goal_str = " — ".join(
                    str(part) for part in (goal.get("title"), goal.get("line")) if part
                )
                lines.append(f"- Plan Goal: {goal_str}")
            elif isinstance(goal, str) and goal.strip():
                lines.append(f"- Plan Goal: {goal.strip()}")

        if recent_msgs:
            lines.append("- Recent Relevant Board Messages:")
            for m in recent_msgs:
                one_line = " ".join(m.text.split())
                if len(one_line) > 320:
                    one_line = one_line[:317] + "..."
                lines.append(f"  - #{m.seq} [{m.channel}] {m.sender}: {one_line}")
        else:
            lines.append("- Recent Relevant Board Messages: (none)")

        summary_text = "\n".join(lines)
        if max_chars > 0 and len(summary_text) > max_chars:
            suffix = "\n... [truncated]"
            keep = max(0, int(max_chars) - len(suffix))
            summary_text = summary_text[:keep].rstrip() + suffix

        return {
            "source": clean_source,
            "title": title,
            "plan": plan,
            "member": member.to_dict() if member is not None else None,
            "recent_messages": [m.to_dict() for m in recent_msgs],
            "summary_text": summary_text,
        }

    def record_fork(self, child_name: str, source_name: str) -> dict[str, Any]:
        """Record warm-fork metadata for child_name branching from source_name."""
        if not isinstance(child_name, str) or not child_name.strip():
            raise ValueError("child_name must be a non-empty string")
        if not isinstance(source_name, str) or not source_name.strip():
            raise ValueError("source_name must be a non-empty string")
        clean_child = child_name.strip()
        clean_source = source_name.strip()

        source_member: Optional[MemberRecord] = None
        if clean_source != "coordinator":
            source_member = self.get_member(clean_source)
            if source_member is None:
                raise ValueError(f"Fork source member {clean_source!r} does not exist")

        digest = self.build_context_digest(clean_source)
        now_iso, _ = _now_utc()
        info: dict[str, Any] = {
            "child": clean_child,
            "source": clean_source,
            "source_driver": source_member.driver if source_member is not None else None,
            "source_model": source_member.model if source_member is not None else None,
            "source_session_id": source_member.session_id if source_member is not None else None,
            "source_workspace_path": (
                source_member.workspace_path if source_member is not None else None
            ),
            "source_branch_name": (
                source_member.branch_name if source_member is not None else None
            ),
            "summary_text": digest["summary_text"],
            "consumed": False,
            "created_at": now_iso,
        }
        self.set_meta(f"fork:{clean_child}", json.dumps(info, ensure_ascii=False))
        return info

    def get_fork_info(self, child_name: str) -> Optional[dict[str, Any]]:
        raw = self.get_meta(f"fork:{child_name}")
        if not raw:
            return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    def mark_fork_consumed(self, child_name: str) -> None:
        info = self.get_fork_info(child_name)
        if info is None:
            return
        info["consumed"] = True
        info["consumed_at"] = _now_utc()[0]
        self.set_meta(f"fork:{child_name}", json.dumps(info, ensure_ascii=False))

    def record_handoff(
        self,
        member_name: str,
        old_driver: str,
        old_model: Optional[str],
        old_session_id: Optional[str],
        reason: str = "model_switch",
    ) -> dict[str, Any]:
        """Record cross-driver/model handoff memory for member_name."""
        if not isinstance(member_name, str) or not member_name.strip():
            raise ValueError("member_name must be a non-empty string")
        clean_member = member_name.strip()
        digest = self.build_context_digest(clean_member)
        now_iso, _ = _now_utc()
        info: dict[str, Any] = {
            "member": clean_member,
            "old_driver": old_driver,
            "old_model": old_model,
            "old_session_id": old_session_id,
            "reason": reason,
            "summary_text": digest["summary_text"],
            "created_at": now_iso,
        }
        self.set_meta(f"handoff:{clean_member}", json.dumps(info, ensure_ascii=False))
        return info

    def get_handoff_info(self, member_name: str) -> Optional[dict[str, Any]]:
        raw = self.get_meta(f"handoff:{member_name}")
        if not raw:
            return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    def clear_handoff_info(self, member_name: str) -> None:
        self.set_meta(f"handoff:{member_name}", None)

    def list_timeline_items(self, channel: Optional[str] = None) -> list[dict[str, Any]]:
        """Extract all Screenshot & Artifact timeline entries across board messages."""
        conn = self._get_conn()
        if channel is not None and channel != "" and channel != "*":
            norm_ch = validate_channel_name(channel)
            rows = conn.execute(
                "SELECT * FROM messages WHERE channel = ? ORDER BY seq ASC",
                (norm_ch,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM messages ORDER BY seq ASC").fetchall()

        items: list[dict[str, Any]] = []
        for row in rows:
            msg = self._row_to_message(row)
            extracted = parse_screenshots(msg.text)
            for idx, entry in enumerate(extracted):
                items.append(
                    {
                        "seq": msg.seq,
                        "index": idx,
                        "sender": msg.sender,
                        "channel": msg.channel,
                        "created_at": msg.created_at,
                        "kind": entry["kind"],
                        "path": entry["path"],
                        "caption": entry["caption"],
                    }
                )
        return items

    # ------------------------------------------------------------------
    # Database Health Check (v0.4.0)
    # ------------------------------------------------------------------

    def health_check(self) -> dict[str, Any]:
        """Inspect SQLite integrity, WAL mode, roster/channel counts, and dir writability."""
        conn = self._get_conn()
        try:
            qc_rows = conn.execute("PRAGMA quick_check;").fetchall()
            integrity = "; ".join(str(r[0]) for r in qc_rows) if qc_rows else "unknown"
        except sqlite3.Error as exc:
            integrity = f"error: {exc}"

        try:
            jm_row = conn.execute("PRAGMA journal_mode;").fetchone()
            journal_mode = str(jm_row[0]).lower() if jm_row else "unknown"
        except sqlite3.Error as exc:
            journal_mode = f"error: {exc}"

        db_exists = self.db_path.is_file()
        db_size_bytes = int(self.db_path.stat().st_size) if db_exists else 0
        head = self.head_seq()

        member_counts: dict[str, int] = {
            "waiting": 0,
            "working": 0,
            "stopped": 0,
            "killed": 0,
        }
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM members GROUP BY status"
        ).fetchall()
        for row in status_rows:
            st = str(row["status"])
            if st in member_counts:
                member_counts[st] = int(row["cnt"])

        ch_row = conn.execute("SELECT COUNT(*) AS cnt FROM channels").fetchone()
        channel_count = int(ch_row["cnt"]) if ch_row is not None else 0

        dirs_writable = True
        for sub in ("artifacts", "logs"):
            target_dir = self.db_path.parent / sub
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                if not os.access(str(target_dir), os.W_OK | os.X_OK):
                    dirs_writable = False
            except OSError:
                dirs_writable = False

        ok = bool(db_exists and integrity == "ok" and dirs_writable)
        return {
            "ok": ok,
            "integrity": integrity,
            "journal_mode": journal_mode,
            "db_path": str(self.db_path),
            "db_size_bytes": db_size_bytes,
            "head_seq": head,
            "member_counts": member_counts,
            "channel_count": channel_count,
            "dirs_writable": dirs_writable,
        }

    # ------------------------------------------------------------------
    # Structured Task Board & Acyclic DAG Dependencies (v0.5.0)
    # ------------------------------------------------------------------

    _UPDATABLE_TASK_FIELDS = {
        "title",
        "description",
        "status",
        "assignee",
        "verifier",
        "channel",
        "depends_on",
        "dispatched",
        "result_seq",
        "result_summary",
    }

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=str(row["id"]),
            title=str(row["title"]),
            description=str(row["description"] or ""),
            status=str(row["status"]),
            assignee=row["assignee"],
            verifier=row["verifier"],
            channel=str(row["channel"] or "main"),
            depends_on=list(json.loads(row["depends_on_json"])),
            dispatched=bool(row["dispatched"]),
            result_seq=int(row["result_seq"]) if row["result_seq"] is not None else None,
            result_summary=str(row["result_summary"] or ""),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _normalize_optional_actor(
        actor: Optional[str],
        *,
        allow_coordinator: bool = False,
    ) -> Optional[str]:
        if actor is None:
            return None
        if not isinstance(actor, str):
            raise ValueError(f"Expected actor name string, got {actor!r}")
        cleaned = actor.strip()
        if not cleaned:
            return None
        if allow_coordinator and cleaned == "coordinator":
            return "coordinator"
        return validate_member_name(cleaned)

    def _validate_task_dag_in_tx(
        self,
        conn: sqlite3.Connection,
        task_id: str,
        depends_on: Optional[Sequence[str]],
    ) -> list[str]:
        clean_deps: list[str] = []
        if depends_on:
            for raw_dep in depends_on:
                dep_id = validate_task_id(raw_dep.strip() if isinstance(raw_dep, str) else raw_dep)
                if dep_id == task_id:
                    raise ValueError(
                        f"Task {task_id!r} cannot depend on itself (dependency cycle)"
                    )
                if dep_id not in clean_deps:
                    clean_deps.append(dep_id)

        rows = conn.execute("SELECT id, depends_on_json FROM tasks").fetchall()
        adj: dict[str, list[str]] = {
            str(r["id"]): list(json.loads(r["depends_on_json"])) for r in rows
        }

        for dep_id in clean_deps:
            if dep_id not in adj:
                raise ValueError(f"Dependency task {dep_id!r} does not exist")

        adj[task_id] = clean_deps

        stack = list(clean_deps)
        visited: set[str] = set()
        while stack:
            curr = stack.pop()
            if curr == task_id:
                raise ValueError(f"Dependency cycle detected involving task {task_id!r}")
            if curr not in visited:
                visited.add(curr)
                stack.extend(adj.get(curr, []))

        return clean_deps

    @staticmethod
    def _deps_all_done_in_tx(conn: sqlite3.Connection, deps: Sequence[str]) -> bool:
        if not deps:
            return True
        placeholders = ", ".join("?" for _ in deps)
        rows = conn.execute(
            f"SELECT id, status FROM tasks WHERE id IN ({placeholders})",
            tuple(deps),
        ).fetchall()
        status_by_id = {str(r["id"]): str(r["status"]) for r in rows}
        return all(status_by_id.get(dep) == "done" for dep in deps)

    def create_task(
        self,
        task_id: Optional[str] = None,
        title: str = "",
        *,
        description: str = "",
        assignee: Optional[str] = None,
        verifier: Optional[str] = None,
        channel: str = "main",
        depends_on: Optional[Sequence[str]] = None,
    ) -> TaskRecord:
        clean_title = title.strip() if isinstance(title, str) else ""
        if not clean_title:
            raise ValueError("Task title must be a non-empty string")
        if description is not None and not isinstance(description, str):
            raise ValueError("Task description must be a string")

        norm_assignee = self._normalize_optional_actor(assignee, allow_coordinator=False)
        norm_verifier = self._normalize_optional_actor(verifier, allow_coordinator=True)
        norm_channel = validate_channel_name(channel or "main")

        with self._write_tx() as conn:
            self._ensure_channel_usable_in_tx(conn, norm_channel, auto_create=True)

            if task_id is None or (isinstance(task_id, str) and not task_id.strip()):
                existing_ids = {
                    str(r["id"]) for r in conn.execute("SELECT id FROM tasks").fetchall()
                }
                idx = 1
                while f"t-{idx}" in existing_ids:
                    idx += 1
                tid = f"t-{idx}"
            else:
                tid = validate_task_id(task_id.strip() if isinstance(task_id, str) else task_id)
                dup = conn.execute("SELECT id FROM tasks WHERE id = ?", (tid,)).fetchone()
                if dup is not None:
                    raise ValueError(f"Task {tid!r} already exists")

            clean_deps = self._validate_task_dag_in_tx(conn, tid, depends_on)
            initial_status = (
                "pending" if self._deps_all_done_in_tx(conn, clean_deps) else "blocked"
            )
            now_epoch = time.time()

            conn.execute(
                """
                INSERT INTO tasks (
                    id, title, description, status, assignee, verifier, channel,
                    depends_on_json, dispatched, result_seq, result_summary,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, '', ?, ?)
                """,
                (
                    tid,
                    clean_title,
                    str(description or ""),
                    initial_status,
                    norm_assignee,
                    norm_verifier,
                    norm_channel,
                    json.dumps(clean_deps),
                    now_epoch,
                    now_epoch,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            return self._row_to_task(row)

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_task(row)

    def list_tasks(
        self,
        status: Optional[str] = None,
        assignee: Optional[str] = None,
    ) -> list[TaskRecord]:
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None and status != "":
            if status not in VALID_TASK_STATUSES:
                raise ValueError(
                    f"Invalid task status {status!r}; expected one of {VALID_TASK_STATUSES}"
                )
            clauses.append("status = ?")
            params.append(status)
        if assignee is not None and assignee != "":
            clauses.append("assignee = ?")
            params.append(assignee)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM tasks {where_sql} ORDER BY rowid ASC",
            tuple(params),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def update_task(
        self,
        task_id: str,
        **fields: Any,
    ) -> tuple[TaskRecord, list[TaskRecord]]:
        unknown = set(fields.keys()) - self._UPDATABLE_TASK_FIELDS
        if unknown:
            raise ValueError(f"Unknown task fields: {sorted(unknown)}")

        if "status" in fields and fields["status"] not in VALID_TASK_STATUSES:
            raise ValueError(
                f"Invalid task status {fields['status']!r}; expected one of {VALID_TASK_STATUSES}"
            )

        with self._write_tx() as conn:
            existing = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if existing is None:
                raise ValueError(f"Task {task_id!r} does not exist")

            current = self._row_to_task(existing)

            new_title = current.title
            if "title" in fields:
                raw_title = fields["title"]
                clean_title = raw_title.strip() if isinstance(raw_title, str) else ""
                if not clean_title:
                    raise ValueError("Task title must be a non-empty string")
                new_title = clean_title

            new_desc = current.description
            if "description" in fields:
                if fields["description"] is not None and not isinstance(fields["description"], str):
                    raise ValueError("Task description must be a string")
                new_desc = str(fields["description"] or "")

            new_assignee = current.assignee
            if "assignee" in fields:
                new_assignee = self._normalize_optional_actor(
                    fields["assignee"], allow_coordinator=False
                )

            new_verifier = current.verifier
            if "verifier" in fields:
                new_verifier = self._normalize_optional_actor(
                    fields["verifier"], allow_coordinator=True
                )

            new_channel = current.channel
            if "channel" in fields:
                new_channel = validate_channel_name(fields["channel"] or "main")
                self._ensure_channel_usable_in_tx(conn, new_channel, auto_create=True)

            new_deps = current.depends_on
            deps_changed = "depends_on" in fields
            if deps_changed:
                new_deps = self._validate_task_dag_in_tx(conn, task_id, fields["depends_on"])

            new_status = str(fields["status"]) if "status" in fields else current.status
            if deps_changed and "status" not in fields and current.status in ("pending", "blocked"):
                new_status = (
                    "pending" if self._deps_all_done_in_tx(conn, new_deps) else "blocked"
                )
            elif (
                "status" in fields
                and new_status in ("pending", "blocked")
                and deps_changed
            ):
                new_status = (
                    "pending" if self._deps_all_done_in_tx(conn, new_deps) else "blocked"
                )

            if "dispatched" in fields:
                new_dispatched = 1 if bool(fields["dispatched"]) else 0
            elif new_status == "pending" and current.status != "pending":
                new_dispatched = 0
            else:
                new_dispatched = 1 if current.dispatched else 0

            new_result_seq = (
                (int(fields["result_seq"]) if fields["result_seq"] is not None else None)
                if "result_seq" in fields
                else current.result_seq
            )
            new_result_summary = (
                str(fields["result_summary"] or "")
                if "result_summary" in fields
                else current.result_summary
            )
            now_epoch = time.time()

            conn.execute(
                """
                UPDATE tasks
                SET title = ?,
                    description = ?,
                    status = ?,
                    assignee = ?,
                    verifier = ?,
                    channel = ?,
                    depends_on_json = ?,
                    dispatched = ?,
                    result_seq = ?,
                    result_summary = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_title,
                    new_desc,
                    new_status,
                    new_assignee,
                    new_verifier,
                    new_channel,
                    json.dumps(new_deps),
                    new_dispatched,
                    new_result_seq,
                    new_result_summary,
                    now_epoch,
                    task_id,
                ),
            )

            updated_row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            updated_record = self._row_to_task(updated_row)

            newly_unblocked: list[TaskRecord] = []
            if new_status == "done":
                all_rows = conn.execute("SELECT * FROM tasks ORDER BY rowid ASC").fetchall()
                status_map = {str(r["id"]): str(r["status"]) for r in all_rows}
                for row in all_rows:
                    if str(row["status"]) != "blocked":
                        continue
                    r_deps = list(json.loads(row["depends_on_json"]))
                    if all(status_map.get(dep) == "done" for dep in r_deps):
                        r_id = str(row["id"])
                        conn.execute(
                            """
                            UPDATE tasks
                            SET status = 'pending', dispatched = 0, updated_at = ?
                            WHERE id = ?
                            """,
                            (now_epoch, r_id),
                        )
                        refreshed = conn.execute(
                            "SELECT * FROM tasks WHERE id = ?",
                            (r_id,),
                        ).fetchone()
                        newly_unblocked.append(self._row_to_task(refreshed))

            return (updated_record, newly_unblocked)

    def delete_task(self, task_id: str) -> bool:
        with self._write_tx() as conn:
            existing = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if existing is None:
                return False

            others = conn.execute(
                "SELECT id, status, depends_on_json FROM tasks WHERE id != ?",
                (task_id,),
            ).fetchall()
            for row in others:
                st = str(row["status"])
                if st in ("done", "cancelled"):
                    continue
                deps = list(json.loads(row["depends_on_json"]))
                if task_id in deps:
                    raise ValueError(
                        f"Cannot delete task {task_id!r}: dependent task {row['id']!r} "
                        f"(status={st!r}) still depends on it"
                    )

            conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return True

    def claim_ready_tasks(self) -> list[TaskRecord]:
        now_epoch = time.time()
        with self._write_tx() as conn:
            ready_rows = conn.execute(
                """
                SELECT id FROM tasks
                WHERE status = 'pending'
                  AND assignee IS NOT NULL
                  AND assignee != ''
                  AND dispatched = 0
                ORDER BY rowid ASC
                """
            ).fetchall()
            if not ready_rows:
                return []

            claimed: list[TaskRecord] = []
            for r in ready_rows:
                tid = str(r["id"])
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'in_progress', dispatched = 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (now_epoch, tid),
                )
                updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                claimed.append(self._row_to_task(updated))
            return claimed

    def build_task_graph(self) -> dict[str, Any]:
        tasks = self.list_tasks()
        task_ids = [t.id for t in tasks]
        task_set = set(task_ids)
        order_idx = {tid: idx for idx, tid in enumerate(task_ids)}

        edges: list[dict[str, str]] = []
        in_degree: dict[str, int] = {tid: 0 for tid in task_ids}
        dependents: dict[str, list[str]] = {tid: [] for tid in task_ids}

        for t in tasks:
            for dep in t.depends_on:
                edges.append({"from": dep, "to": t.id})
                if dep in task_set:
                    in_degree[t.id] += 1
                    dependents[dep].append(t.id)

        layers: list[list[str]] = []
        current_layer = [tid for tid in task_ids if in_degree[tid] == 0]
        visited: set[str] = set()
        while current_layer:
            layers.append(current_layer)
            visited.update(current_layer)
            next_layer: list[str] = []
            for u in current_layer:
                for v in dependents[u]:
                    in_degree[v] -= 1
                    if in_degree[v] == 0:
                        next_layer.append(v)
            next_layer.sort(key=lambda x: order_idx[x])
            current_layer = next_layer

        remaining = [tid for tid in task_ids if tid not in visited]
        if remaining:
            layers.append(remaining)

        counts: dict[str, int] = {st: 0 for st in VALID_TASK_STATUSES}
        for t in tasks:
            counts[t.status] = counts.get(t.status, 0) + 1

        return {
            "tasks": [t.to_dict() for t in tasks],
            "edges": edges,
            "layers": layers,
            "counts": counts,
        }
