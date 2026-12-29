from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hmac
import json
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Optional, Sequence, TypeVar, Union

from agent_swarm.protocol import (
    ChannelRecord,
    HookRecord,
    MemberRecord,
    MemoryRecord,
    MessageRecord,
    PRIVILEGED_VIEWERS,
    TaskRecord,
    VALID_DRIVERS,
    VALID_HOOK_EVENTS,
    VALID_HOOK_KINDS,
    VALID_MODES,
    VALID_STATUSES,
    VALID_TASK_STATUSES,
    VALID_WORKSPACE_MODES,
    WAKE_ALL_CHANNEL_VIEWERS,
    match_owned_path,
    parse_mentions,
    parse_screenshots,
    register_swarm_instance,
    resolve_db_path,
    split_group_member_name,
    validate_channel_name,
    validate_checkpoint_id,
    validate_hook_id,
    validate_member_name,
    validate_memory_key,
    validate_memory_namespace,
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


_T = TypeVar("_T")
_DB_LOCKS_GUARD = threading.Lock()
_DB_WRITE_LOCKS: dict[str, threading.RLock] = {}


def _get_db_write_lock(db_key: str) -> threading.RLock:
    with _DB_LOCKS_GUARD:
        lock = _DB_WRITE_LOCKS.get(db_key)
        if lock is None:
            lock = threading.RLock()
            _DB_WRITE_LOCKS[db_key] = lock
        return lock


def _is_transient_sqlite_lock_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg or "protocol" in msg


def _retry_sqlite_transient(
    op: Callable[[], _T],
    *,
    max_retries: int = 5,
    min_backoff: float = 0.02,
    max_backoff: float = 0.10,
) -> _T:
    attempt = 0
    while True:
        try:
            return op()
        except sqlite3.OperationalError as exc:
            if attempt >= max_retries or not _is_transient_sqlite_lock_error(exc):
                raise
            attempt += 1
            delay = min(max_backoff, min_backoff * attempt) * (0.75 + 0.5 * random.random())
            time.sleep(delay)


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
        *,
        _register_instance: bool = True,
    ) -> None:
        self.db_path: Path = resolve_db_path(db_path, workspace=workspace)
        self._register_instance: bool = bool(_register_instance)
        self._db_write_lock: threading.RLock = _get_db_write_lock(str(self.db_path))
        self._local = threading.local()
        self._conns_lock = threading.Lock()
        self._conns: list[sqlite3.Connection] = []
        self._wakeup_cond = threading.Condition()
        self._fts5_enabled: bool = False
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=10.0,
                isolation_level=None,
                check_same_thread=False,
            )
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout=10000;")
                _retry_sqlite_transient(lambda: conn.execute("PRAGMA journal_mode=WAL;"))
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA foreign_keys=ON;")
            except BaseException:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                raise
            self._local.conn = conn
            with self._conns_lock:
                self._conns.append(conn)
        return conn

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        with self._db_write_lock:
            conn = self._get_conn()
            _retry_sqlite_transient(lambda: conn.execute("BEGIN IMMEDIATE;"))
            try:
                yield conn
                _retry_sqlite_transient(lambda: conn.execute("COMMIT;"))
            except BaseException:
                if conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK;")
                    except sqlite3.Error:
                        pass
                raise

    def close(self) -> None:
        """Deterministically close all thread-local SQLite handles tracked by this store."""
        with self._conns_lock:
            conns = list(self._conns)
            self._conns.clear()
        self._local = threading.local()
        for conn in conns:
            try:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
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
                CREATE TABLE IF NOT EXISTS turn_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    worker TEXT NOT NULL,
                    driver TEXT NOT NULL,
                    model TEXT,
                    ok INTEGER NOT NULL,
                    interrupted INTEGER NOT NULL DEFAULT 0,
                    quota_exhausted INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL,
                    unread_count INTEGER NOT NULL DEFAULT 0,
                    output_chars INTEGER NOT NULL DEFAULT 0,
                    max_seq INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_turn_telemetry_worker ON turn_telemetry(worker, id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hooks (
                    id TEXT PRIMARY KEY,
                    events_json TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL,
                    secret TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    timeout_sec REAL NOT NULL DEFAULT 10.0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hook_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    hook_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    status_code INTEGER,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    payload_preview TEXT NOT NULL DEFAULT '',
                    response_preview TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hook_deliveries_hook_id ON hook_deliveries(hook_id, id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS knowledge_memory (
                    namespace TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT 'coordinator',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    source_seq INTEGER,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (namespace, key)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_knowledge_memory_pinned ON knowledge_memory(pinned, updated_at)"
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                    USING fts5(text, sender, channel)
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_fts_ai
                    AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, text, sender, channel)
                        VALUES (new.seq, new.text, new.sender, new.channel);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_fts_ad
                    AFTER DELETE ON messages BEGIN
                        DELETE FROM messages_fts WHERE rowid = old.seq;
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_fts_au
                    AFTER UPDATE ON messages BEGIN
                        DELETE FROM messages_fts WHERE rowid = old.seq;
                        INSERT INTO messages_fts(rowid, text, sender, channel)
                        VALUES (new.seq, new.text, new.sender, new.channel);
                    END
                    """
                )
                msg_cnt = int(
                    conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
                )
                fts_cnt = int(
                    conn.execute("SELECT COUNT(*) AS c FROM messages_fts").fetchone()["c"]
                )
                if msg_cnt != fts_cnt:
                    conn.execute("DELETE FROM messages_fts")
                    conn.execute(
                        """
                        INSERT INTO messages_fts(rowid, text, sender, channel)
                        SELECT seq, text, sender, channel FROM messages
                        """
                    )
                self._fts5_enabled = True
            except sqlite3.OperationalError:
                self._fts5_enabled = False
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
        self._sync_registry()

    def _sync_registry(self) -> None:
        if not self._register_instance:
            return
        try:
            ws_root = self.get_meta("workspace_root")
            if not ws_root and self.db_path.parent.name == ".swarm":
                ws_root = str(self.db_path.parent.parent)
            register_swarm_instance(
                self.db_path,
                title=self.get_title(),
                workspace_root=ws_root,
                web_url=self.get_meta("web_url") or "",
            )
        except OSError:
            pass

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
        if key in ("title", "web_url", "workspace_root"):
            self._sync_registry()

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

    def get_message(self, seq: int) -> Optional[MessageRecord]:
        """Return the exact MessageRecord for seq across any channel, or None if missing."""
        target = int(seq)
        if target <= 0:
            return None
        found = self.read_messages(seqs=[target])
        return found[0] if found else None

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
        mem_total, mem_pinned = self._memory_counts(conn)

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
            "memory_count": mem_total,
            "pinned_memory_count": mem_pinned,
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

    # ------------------------------------------------------------------
    # Full-Text Search, Turn Telemetry & Board Compaction (v0.6.0)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_search_tokens(query: str) -> tuple[list[str], list[str]]:
        """Return (fts_word_tokens, fallback_substrings) safely extracted from arbitrary query text."""
        word_tokens: list[str] = []
        seen_words: set[str] = set()
        for tok in re.findall(r"[A-Za-z0-9_]+", query):
            low = tok.lower()
            if low not in seen_words:
                seen_words.add(low)
                word_tokens.append(tok)

        raw_parts: list[str] = []
        for part in query.split():
            stripped = part.strip("\"'`")
            if stripped:
                raw_parts.append(stripped)
        return (word_tokens, raw_parts)

    @staticmethod
    def _build_search_snippet(text: str, terms: Sequence[str], max_len: int = 200) -> str:
        clean = " ".join(text.split())
        if not clean:
            return ""
        if len(clean) <= max_len:
            return clean

        low_clean = clean.lower()
        match_pos = -1
        for term in terms:
            if not term:
                continue
            idx = low_clean.find(term.lower())
            if idx >= 0 and (match_pos < 0 or idx < match_pos):
                match_pos = idx

        if match_pos < 0:
            return clean[: max_len - 3].rstrip() + "..."

        half = max(30, (max_len - 10) // 2)
        start = max(0, match_pos - half)
        end = min(len(clean), start + max_len - 6)
        if end == len(clean):
            start = max(0, end - (max_len - 6))
        snippet = clean[start:end].strip()
        if start > 0:
            snippet = "..." + snippet
        if end < len(clean):
            snippet = snippet + "..."
        return snippet

    def search_messages(
        self,
        query: str,
        *,
        channel: Optional[str] = None,
        sender: Optional[str] = None,
        include_artifacts: bool = True,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Full-text search across board messages (FTS5 + LIKE fallback) and disk artifacts."""
        if not isinstance(query, str) or not query.strip() or limit <= 0:
            return []

        max_hits = int(limit)
        word_tokens, raw_parts = self._extract_search_tokens(query)
        match_terms = word_tokens if word_tokens else raw_parts
        if not match_terms:
            return []

        norm_channel: Optional[str] = None
        if channel is not None and channel != "" and channel != "*":
            norm_channel = validate_channel_name(channel)
        norm_sender = sender.strip() if isinstance(sender, str) and sender.strip() else None

        conn = self._get_conn()
        matched_rows: Optional[list[sqlite3.Row]] = None

        if self._fts5_enabled and word_tokens:
            fts_expr = " ".join('"' + tok.replace('"', '""') + '"' for tok in word_tokens)
            sql_parts = [
                "SELECT m.* FROM messages_fts f",
                "JOIN messages m ON m.seq = f.rowid",
                "WHERE messages_fts MATCH ?",
            ]
            params: list[Any] = [fts_expr]
            if norm_channel is not None:
                sql_parts.append("AND m.channel = ?")
                params.append(norm_channel)
            if norm_sender is not None:
                sql_parts.append("AND m.sender = ?")
                params.append(norm_sender)
            sql_parts.append("ORDER BY m.seq ASC LIMIT ?")
            params.append(max_hits)
            try:
                matched_rows = conn.execute(" ".join(sql_parts), tuple(params)).fetchall()
            except sqlite3.OperationalError:
                matched_rows = None

        if matched_rows is None:
            sql_parts = ["SELECT * FROM messages WHERE 1=1"]
            params = []
            if norm_channel is not None:
                sql_parts.append("AND channel = ?")
                params.append(norm_channel)
            if norm_sender is not None:
                sql_parts.append("AND sender = ?")
                params.append(norm_sender)
            for term in match_terms:
                escaped_like = (
                    term.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                sql_parts.append(
                    "AND (LOWER(text) LIKE ? ESCAPE '\\' OR LOWER(sender) LIKE ? ESCAPE '\\' OR LOWER(channel) LIKE ? ESCAPE '\\')"
                )
                pat = f"%{escaped_like}%"
                params.extend([pat, pat, pat])
            sql_parts.append("ORDER BY seq ASC LIMIT ?")
            params.append(max_hits)
            matched_rows = conn.execute(" ".join(sql_parts), tuple(params)).fetchall()

        results: list[dict[str, Any]] = []
        matched_msg_seqs: set[int] = set()
        for row in matched_rows:
            msg = self._row_to_message(row)
            matched_msg_seqs.add(msg.seq)
            results.append(
                {
                    "kind": "message",
                    "seq": msg.seq,
                    "sender": msg.sender,
                    "channel": msg.channel,
                    "snippet": self._build_search_snippet(msg.text, match_terms),
                    "message": msg.to_dict(),
                    "artifact_path": None,
                    "created_at": msg.created_at,
                }
            )
            if len(results) >= max_hits:
                return results

        if include_artifacts and len(results) < max_hits:
            artifacts_dir = self.db_path.parent / "artifacts"
            if artifacts_dir.is_dir():
                art_files = sorted(
                    (
                        p
                        for p in artifacts_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in (".md", ".txt", ".log")
                    ),
                    key=lambda p: p.name,
                )
                low_terms = [t.lower() for t in match_terms]
                for art_file in art_files:
                    if len(results) >= max_hits:
                        break
                    try:
                        content = art_file.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    low_content = content.lower()
                    if not all(term in low_content for term in low_terms):
                        continue

                    resolved_str = str(art_file.resolve())
                    linked_row = conn.execute(
                        "SELECT seq, sender, channel, created_at FROM messages WHERE INSTR(text, ?) > 0 ORDER BY seq ASC LIMIT 1",
                        (resolved_str,),
                    ).fetchone()

                    linked_seq: Optional[int] = None
                    linked_sender: Optional[str] = None
                    linked_channel: Optional[str] = None
                    created_iso: str
                    if linked_row is not None:
                        linked_seq = int(linked_row["seq"])
                        linked_sender = str(linked_row["sender"])
                        linked_channel = str(linked_row["channel"])
                        created_iso = str(linked_row["created_at"])
                        if norm_channel is not None and linked_channel != norm_channel:
                            continue
                        if norm_sender is not None and linked_sender != norm_sender:
                            continue
                    else:
                        if norm_channel is not None or norm_sender is not None:
                            continue
                        try:
                            mtime = art_file.stat().st_mtime
                        except OSError:
                            mtime = time.time()
                        created_iso = datetime.fromtimestamp(
                            mtime, tz=timezone.utc
                        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

                    results.append(
                        {
                            "kind": "artifact",
                            "seq": linked_seq,
                            "sender": linked_sender,
                            "channel": linked_channel,
                            "snippet": self._build_search_snippet(content, match_terms),
                            "message": None,
                            "artifact_path": resolved_str,
                            "created_at": created_iso,
                        }
                    )

        return results

    @staticmethod
    def _row_to_telemetry_dict(row: sqlite3.Row) -> dict[str, Any]:
        created_iso = datetime.fromtimestamp(
            float(row["created_at"]), tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return {
            "id": int(row["id"]),
            "worker": str(row["worker"]),
            "driver": str(row["driver"]),
            "model": row["model"],
            "ok": bool(row["ok"]),
            "interrupted": bool(row["interrupted"]),
            "quota_exhausted": bool(row["quota_exhausted"]),
            "duration_ms": int(row["duration_ms"]),
            "unread_count": int(row["unread_count"]),
            "output_chars": int(row["output_chars"]),
            "max_seq": int(row["max_seq"]),
            "error": row["error"],
            "created_at": created_iso,
        }

    def record_turn_telemetry(
        self,
        worker: str,
        driver: str,
        *,
        model: Optional[str] = None,
        ok: bool = True,
        interrupted: bool = False,
        quota_exhausted: bool = False,
        duration_ms: int = 0,
        unread_count: int = 0,
        output_chars: int = 0,
        max_seq: int = 0,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        """Record execution metrics for a completed, interrupted, or failed worker turn."""
        if not isinstance(worker, str) or not worker.strip():
            raise ValueError("worker must be a non-empty string")
        if not isinstance(driver, str) or not driver.strip():
            raise ValueError("driver must be a non-empty string")
        now_epoch = time.time()
        with self._write_tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO turn_telemetry (
                    worker, driver, model, ok, interrupted, quota_exhausted,
                    duration_ms, unread_count, output_chars, max_seq, error, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    worker.strip(),
                    driver.strip(),
                    model,
                    1 if ok else 0,
                    1 if interrupted else 0,
                    1 if quota_exhausted else 0,
                    max(0, int(duration_ms)),
                    max(0, int(unread_count)),
                    max(0, int(output_chars)),
                    max(0, int(max_seq)),
                    error,
                    now_epoch,
                ),
            )
            row = conn.execute(
                "SELECT * FROM turn_telemetry WHERE id = ?",
                (int(cur.lastrowid),),
            ).fetchone()
            return self._row_to_telemetry_dict(row)

    @staticmethod
    def _new_telemetry_bucket() -> dict[str, Any]:
        return {
            "total_turns": 0,
            "ok_turns": 0,
            "failed_turns": 0,
            "interrupted_turns": 0,
            "quota_events": 0,
            "total_duration_ms": 0,
            "avg_duration_ms": 0.0,
            "total_output_chars": 0,
        }

    @staticmethod
    def _accumulate_telemetry_bucket(bucket: dict[str, Any], row: sqlite3.Row) -> None:
        bucket["total_turns"] += 1
        if bool(row["ok"]):
            bucket["ok_turns"] += 1
        else:
            bucket["failed_turns"] += 1
        if bool(row["interrupted"]):
            bucket["interrupted_turns"] += 1
        if bool(row["quota_exhausted"]):
            bucket["quota_events"] += 1
        bucket["total_duration_ms"] += int(row["duration_ms"])
        bucket["total_output_chars"] += int(row["output_chars"])

    @staticmethod
    def _finalize_telemetry_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
        total = int(bucket["total_turns"])
        bucket["avg_duration_ms"] = (
            round(float(bucket["total_duration_ms"]) / total, 2) if total > 0 else 0.0
        )
        return bucket

    def get_telemetry_summary(
        self,
        worker: Optional[str] = None,
        recent_limit: int = 30,
    ) -> dict[str, Any]:
        """Aggregate worker & driver turn telemetry and recent turn history."""
        conn = self._get_conn()
        clean_worker = worker.strip() if isinstance(worker, str) and worker.strip() else None
        if clean_worker is not None:
            rows = conn.execute(
                "SELECT * FROM turn_telemetry WHERE worker = ? ORDER BY id ASC",
                (clean_worker,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM turn_telemetry ORDER BY id ASC").fetchall()

        overall = self._new_telemetry_bucket()
        by_worker: dict[str, dict[str, Any]] = {}
        by_driver: dict[str, dict[str, Any]] = {}

        for row in rows:
            self._accumulate_telemetry_bucket(overall, row)
            w_name = str(row["worker"])
            if w_name not in by_worker:
                by_worker[w_name] = self._new_telemetry_bucket()
            self._accumulate_telemetry_bucket(by_worker[w_name], row)

            d_name = str(row["driver"])
            if d_name not in by_driver:
                by_driver[d_name] = self._new_telemetry_bucket()
            self._accumulate_telemetry_bucket(by_driver[d_name], row)

        self._finalize_telemetry_bucket(overall)
        for b in by_worker.values():
            self._finalize_telemetry_bucket(b)
        for b in by_driver.values():
            self._finalize_telemetry_bucket(b)

        cap = int(recent_limit)
        if cap > 0 and rows:
            recent_slice = list(reversed(rows[-cap:]))
            recent_turns = [self._row_to_telemetry_dict(r) for r in recent_slice]
        else:
            recent_turns = []

        return {
            "total_turns": overall["total_turns"],
            "ok_turns": overall["ok_turns"],
            "failed_turns": overall["failed_turns"],
            "interrupted_turns": overall["interrupted_turns"],
            "quota_events": overall["quota_events"],
            "total_duration_ms": overall["total_duration_ms"],
            "avg_duration_ms": overall["avg_duration_ms"],
            "total_output_chars": overall["total_output_chars"],
            "by_worker": by_worker,
            "by_driver": by_driver,
            "recent_turns": recent_turns,
        }

    def compact_messages(
        self,
        before_seq: Optional[int] = None,
        *,
        keep_recent: int = 20,
        summary: str = "",
        preserve_milestones: bool = True,
    ) -> dict[str, Any]:
        """Archive old board chatter to .swarm/artifacts/ while preserving milestones and seq monotonicity."""
        prior_head = self.head_seq()
        if before_seq is not None:
            cutoff_seq = max(0, int(before_seq))
        else:
            cutoff_seq = max(0, prior_head - max(0, int(keep_recent)))

        if cutoff_seq <= 0:
            return {
                "ok": True,
                "archived_count": 0,
                "cutoff_seq": cutoff_seq,
                "archive_path": None,
                "summary_seq": None,
            }

        conn = self._get_conn()
        candidate_rows = conn.execute(
            "SELECT * FROM messages WHERE seq <= ? ORDER BY seq ASC",
            (cutoff_seq,),
        ).fetchall()

        to_compact: list[MessageRecord] = []
        for row in candidate_rows:
            msg = self._row_to_message(row)
            if preserve_milestones:
                low_text = msg.text.lower()
                if "[done]" in low_text or "[compact]" in low_text:
                    continue
            to_compact.append(msg)

        if not to_compact:
            return {
                "ok": True,
                "archived_count": 0,
                "cutoff_seq": cutoff_seq,
                "archive_path": None,
                "summary_seq": None,
            }

        now_iso, _ = _now_utc()
        clean_summary = summary.strip() if isinstance(summary, str) else ""
        md_lines: list[str] = [
            f"# Compacted Swarm Board Transcript (seq <= #{cutoff_seq})",
            "",
            f"- Archived at: {now_iso}",
            f"- Archived count: {len(to_compact)}",
            f"- Preserved milestones: {bool(preserve_milestones)}",
        ]
        if clean_summary:
            md_lines.append(f"- Summary: {clean_summary}")
        md_lines.append("")

        for msg in to_compact:
            md_lines.append(
                f"## #{msg.seq} [{msg.channel}] {msg.sender} ({msg.created_at})"
            )
            md_lines.append("")
            md_lines.append(msg.text)
            md_lines.append("")

        archive_path = self.save_artifact(
            f"compacted_up_to_{cutoff_seq}",
            "\n".join(md_lines),
        )
        compacted_seqs = [m.seq for m in to_compact]
        count = len(compacted_seqs)

        with self._write_tx() as tx_conn:
            current_max_row = tx_conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS h FROM messages"
            ).fetchone()
            floor_seq = max(prior_head, int(current_max_row["h"]))

            placeholders = ", ".join("?" for _ in compacted_seqs)
            tx_conn.execute(
                f"DELETE FROM messages WHERE seq IN ({placeholders})",
                tuple(compacted_seqs),
            )

            # Guarantee AUTOINCREMENT sequence never reuses compacted seq numbers
            seq_tbl = tx_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
            ).fetchone()
            if seq_tbl is not None:
                existing_seq = tx_conn.execute(
                    "SELECT seq FROM sqlite_sequence WHERE name = 'messages'"
                ).fetchone()
                if existing_seq is None:
                    tx_conn.execute(
                        "INSERT INTO sqlite_sequence (name, seq) VALUES ('messages', ?)",
                        (floor_seq,),
                    )
                elif int(existing_seq["seq"]) < floor_seq:
                    tx_conn.execute(
                        "UPDATE sqlite_sequence SET seq = ? WHERE name = 'messages'",
                        (floor_seq,),
                    )

            notice_text = (
                f"[compact] Archived {count} messages (#<= {cutoff_seq}) to {archive_path}"
                + (f" — {clean_summary}" if clean_summary else "")
            )
            summary_msg = self._insert_message_in_tx(
                tx_conn,
                "system",
                notice_text,
                channel="main",
            )

        self._notify_waiters()
        return {
            "ok": True,
            "archived_count": count,
            "cutoff_seq": cutoff_seq,
            "archive_path": archive_path,
            "summary_seq": summary_msg.seq,
        }

    # ------------------------------------------------------------------
    # Single-Call TUI & Dashboard Digest Snapshot (v0.7.0)
    # ------------------------------------------------------------------

    def get_board_digest(
        self,
        *,
        channel: Optional[str] = None,
        message_limit: int = 80,
    ) -> dict[str, Any]:
        """Return a complete render-ready board, roster, DAG, telemetry, and message digest."""
        head = self.head_seq()
        cap = max(1, int(message_limit))
        conn = self._get_conn()

        if channel is not None and channel != "" and channel != "*":
            norm_ch = validate_channel_name(channel)
            msg_rows = conn.execute(
                "SELECT * FROM messages WHERE channel = ? ORDER BY seq DESC LIMIT ?",
                (norm_ch, cap),
            ).fetchall()
        else:
            msg_rows = conn.execute(
                "SELECT * FROM messages ORDER BY seq DESC LIMIT ?",
                (cap,),
            ).fetchall()

        recent_messages = [self._row_to_message(r).to_dict() for r in reversed(msg_rows)]
        mem_total, mem_pinned = self._memory_counts(conn)

        return {
            "title": self.get_title(),
            "db_path": str(self.db_path),
            "head_seq": head,
            "members": [m.to_dict() for m in self.list_members(include_killed=True)],
            "channels": [c.to_dict() for c in self.list_channels(include_archived=False)],
            "task_counts": self.build_task_graph().get("counts", {}),
            "memory_count": mem_total,
            "pinned_memory_count": mem_pinned,
            "telemetry": self.get_telemetry_summary(recent_limit=5),
            "stall": self.detect_stall(),
            "messages": recent_messages,
        }

    # ------------------------------------------------------------------
    # Member Guardrail Policies & Scope Collision Audit (v0.8.0)
    # ------------------------------------------------------------------

    def get_member_policy(self, name: str) -> dict[str, Any]:
        """Return guardrail policy {'worker', 'owned_paths', 'verify_cmd'} for a worker."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("member name must be a non-empty string")
        clean_name = name.strip()
        raw = self.get_meta(f"policy:{clean_name}")
        if not raw:
            return {
                "worker": clean_name,
                "owned_paths": [],
                "verify_cmd": "",
            }
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
        if not isinstance(parsed, dict):
            parsed = {}
        owned = [
            str(p).strip()
            for p in (parsed.get("owned_paths") or [])
            if p is not None and str(p).strip()
        ]
        vcmd = str(parsed.get("verify_cmd") or "").strip()
        return {
            "worker": clean_name,
            "owned_paths": owned,
            "verify_cmd": vcmd,
        }

    def set_member_policy(
        self,
        name: str,
        *,
        owned_paths: Optional[Sequence[str]] = None,
        verify_cmd: Optional[str] = None,
    ) -> dict[str, Any]:
        """Update owned_paths and/or verify_cmd guardrail policy for a worker."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("member name must be a non-empty string")
        clean_name = name.strip()
        policy = self.get_member_policy(clean_name)

        if owned_paths is not None:
            if isinstance(owned_paths, str):
                raise ValueError("owned_paths must be a sequence of glob strings, not a single str")
            policy["owned_paths"] = [
                str(p).strip() for p in owned_paths if p is not None and str(p).strip()
            ]
        if verify_cmd is not None:
            if not isinstance(verify_cmd, str):
                raise ValueError("verify_cmd must be a string")
            policy["verify_cmd"] = verify_cmd.strip()

        self.set_meta(f"policy:{clean_name}", json.dumps(policy, ensure_ascii=False))
        return policy

    def list_member_policies(self) -> dict[str, dict[str, Any]]:
        """Return guardrail policies keyed by worker name."""
        names: list[str] = [m.name for m in self.list_members(include_killed=True)]
        seen = set(names)
        conn = self._get_conn()
        meta_rows = conn.execute(
            "SELECT key FROM meta WHERE key LIKE 'policy:%' ORDER BY key ASC"
        ).fetchall()
        for row in meta_rows:
            k = str(row["key"])
            w_name = k[len("policy:") :]
            if w_name and w_name not in seen:
                seen.add(w_name)
                names.append(w_name)
        return {n: self.get_member_policy(n) for n in names}

    @staticmethod
    def _positive_globs(patterns: Sequence[str]) -> list[str]:
        pos: list[str] = []
        for raw in patterns:
            s = str(raw).strip().replace("\\", "/")
            if not s or s.startswith("!"):
                continue
            while s.startswith("./"):
                s = s[2:]
            s = s.lstrip("/")
            if s.endswith("/") and len(s) > 1:
                s = s + "**"
            else:
                s = s.rstrip("/")
            if s:
                pos.append(s)
        return pos

    @staticmethod
    def _probe_paths_for_glob(pat: str) -> list[str]:
        probes: list[str] = []
        if pat == "**":
            return ["__probe__.py", "src/__probe__.py"]

        base = pat
        if base.startswith("**/"):
            tail = base[3:]
            probes.extend(SwarmStore._probe_paths_for_glob(tail))
            probes.extend([f"nested/dir/{p}" for p in SwarmStore._probe_paths_for_glob(tail)])
            return probes

        if base.endswith("/**"):
            prefix = base[:-3]
            probes.append(f"{prefix}/__probe__.py")
            probes.append(f"{prefix}/sub/__probe__.py")
            return probes

        if "/**/" in base:
            left, right = base.split("/**/", 1)
            for rp in SwarmStore._probe_paths_for_glob(right):
                probes.append(f"{left}/{rp}")
                probes.append(f"{left}/sub/{rp}")
            return probes

        concrete = re.sub(r"\[[^\]]*\]", "a", base)
        concrete = concrete.replace("**", "sub/item").replace("*", "sample").replace("?", "x")
        probes.append(concrete)
        return probes

    @classmethod
    def _find_scope_overlap(
        cls,
        patterns_a: Sequence[str],
        patterns_b: Sequence[str],
    ) -> Optional[str]:
        pos_a = cls._positive_globs(patterns_a)
        pos_b = cls._positive_globs(patterns_b)
        if not pos_a or not pos_b:
            return None

        candidates: list[tuple[str, str, str]] = []
        for pa in pos_a:
            for pb in pos_b:
                if pa == pb:
                    for probe in cls._probe_paths_for_glob(pa):
                        candidates.append((probe, pa, pb))
                else:
                    for probe in cls._probe_paths_for_glob(pa):
                        candidates.append((probe, pa, pb))
                    for probe in cls._probe_paths_for_glob(pb):
                        candidates.append((probe, pa, pb))
                    # Same-directory cross-wildcard witness (e.g. dir/foo* vs dir/*.py -> dir/foo.py)
                    dir_a = pa.rsplit("/", 1)[0] if "/" in pa else ""
                    dir_b = pb.rsplit("/", 1)[0] if "/" in pb else ""
                    if dir_a == dir_b:
                        base_a = pa.rsplit("/", 1)[-1]
                        base_b = pb.rsplit("/", 1)[-1]
                        if "*" in base_a and "*" in base_b:
                            pref = base_a.split("*", 1)[0] or base_b.split("*", 1)[0] or "x"
                            suff = base_b.rsplit("*", 1)[-1] or base_a.rsplit("*", 1)[-1] or ".py"
                            cross = f"{dir_a}/{pref}{suff}" if dir_a else f"{pref}{suff}"
                            candidates.append((cross, pa, pb))

        for witness, pa, pb in candidates:
            if match_owned_path(witness, patterns_a) and match_owned_path(witness, patterns_b):
                if pa == pb:
                    return pa
                return f"{pa} <-> {pb} (e.g. {witness})"
        return None

    def check_scope_collisions(self) -> list[dict[str, Any]]:
        """Detect overlapping owned_paths rules between active non-killed workers."""
        active = self.list_members(include_killed=False)
        scoped: list[tuple[MemberRecord, list[str]]] = []
        for member in active:
            pol = self.get_member_policy(member.name)
            owned = pol.get("owned_paths") or []
            if self._positive_globs(owned):
                scoped.append((member, owned))

        collisions: list[dict[str, Any]] = []
        for i in range(len(scoped)):
            m1, p1 = scoped[i]
            for j in range(i + 1, len(scoped)):
                m2, p2 = scoped[j]
                overlap = self._find_scope_overlap(p1, p2)
                if overlap is not None:
                    modes = [m1.workspace_mode, m2.workspace_mode]
                    severity = "error" if "inherit" in modes else "warn"
                    collisions.append(
                        {
                            "workers": [m1.name, m2.name],
                            "overlap": overlap,
                            "workspace_modes": modes,
                            "severity": severity,
                        }
                    )
        return collisions

    # ------------------------------------------------------------------
    # Cryptographic Bearer-Token Authentication (v0.9.0)
    # ------------------------------------------------------------------

    def ensure_auth_token(self, *, rotate: bool = False) -> str:
        """Return existing Bearer auth token or generate a 256-bit cryptographic token."""
        if not rotate:
            existing = self.get_auth_token()
            if existing:
                return existing

        token = secrets.token_hex(32)
        self.set_meta("auth_token", token)

        token_file = self.db_path.parent / "auth.token"
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(
                str(token_file),
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                0o600,
            )
            try:
                os.write(fd, (token + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            os.chmod(str(token_file), 0o600)
        except OSError:
            pass

        return token

    def get_auth_token(self) -> Optional[str]:
        raw = self.get_meta("auth_token")
        if not raw or not raw.strip():
            return None
        return raw.strip()

    def is_auth_enabled(self) -> bool:
        return self.get_meta("auth_enabled") == "1"

    def set_auth_enabled(self, enabled: bool) -> dict[str, Any]:
        flag = bool(enabled)
        self.set_meta("auth_enabled", "1" if flag else "0")
        if flag:
            self.ensure_auth_token()
        return {
            "auth_enabled": flag,
            "has_token": bool(self.get_auth_token()),
        }

    def verify_auth_token(self, candidate: Optional[str]) -> bool:
        """Verify candidate Bearer token in constant time via hmac.compare_digest."""
        expected = self.get_auth_token()
        if not expected or candidate is None or not isinstance(candidate, str):
            return False
        cleaned = candidate.strip()
        if not cleaned:
            return False
        return hmac.compare_digest(expected.encode("utf-8"), cleaned.encode("utf-8"))

    # ------------------------------------------------------------------
    # Online SQLite Checkpoints & Undoable Time-Travel Restore (v1.2.0)
    # ------------------------------------------------------------------

    def _checkpoints_root(self) -> Path:
        return (self.db_path.parent / "checkpoints").resolve()

    def _resolve_checkpoint_dir(self, checkpoint_id: str) -> tuple[str, Path]:
        raw = checkpoint_id.strip() if isinstance(checkpoint_id, str) else checkpoint_id
        cp_id = validate_checkpoint_id(raw)
        root = self._checkpoints_root()
        target = (root / cp_id).resolve()
        if target.parent != root:
            raise ValueError(f"Checkpoint path {cp_id!r} escapes checkpoints root")
        return cp_id, target

    def create_checkpoint(
        self,
        checkpoint_id: Optional[str] = None,
        *,
        label: str = "",
        git_state: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Create an atomic online SQLite backup checkpoint and manifest."""
        if label is not None and not isinstance(label, str):
            raise ValueError("label must be a string")
        if git_state is not None and not isinstance(git_state, dict):
            raise ValueError("git_state must be a dict or None")

        with self._db_write_lock:
            root = self._checkpoints_root()
            root.mkdir(parents=True, exist_ok=True)

            if checkpoint_id is None or (
                isinstance(checkpoint_id, str) and not checkpoint_id.strip()
            ):
                idx = 1
                while (root / f"cp-{idx}").exists():
                    idx += 1
                cp_id = f"cp-{idx}"
                cp_dir = (root / cp_id).resolve()
            else:
                cp_id, cp_dir = self._resolve_checkpoint_dir(checkpoint_id)
                if cp_dir.exists():
                    raise ValueError(f"Checkpoint {cp_id!r} already exists")

            max_prev_ts = max(
                (float(item.get("created_ts", 0.0) or 0.0) for item in self.list_checkpoints()),
                default=0.0,
            )

            cp_dir.mkdir(parents=True, exist_ok=False)
            cp_db_path = cp_dir / "swarm.db"
            manifest_path = cp_dir / "manifest.json"
            try:
                src_conn = self._get_conn()
                try:
                    src_conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                except sqlite3.Error:
                    pass

                dst_conn = sqlite3.connect(str(cp_db_path), timeout=10.0)
                try:
                    _retry_sqlite_transient(lambda: src_conn.backup(dst_conn))
                finally:
                    dst_conn.close()

                now_ts = max(time.time(), max_prev_ts + 1e-6)
                utc_iso = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%S.%fZ"
                )
                manifest: dict[str, Any] = {
                    "id": cp_id,
                    "label": str(label or ""),
                    "title": self.get_title(),
                    "head_seq": self.head_seq(),
                    "member_count": len(self.list_members(include_killed=False)),
                    "task_count": len(self.list_tasks()),
                    "git_state": git_state,
                    "created_at": utc_iso,
                    "created_ts": now_ts,
                }
                payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
                tmp_fd, tmp_name = tempfile.mkstemp(
                    dir=str(cp_dir),
                    prefix=".manifest_",
                    suffix=".tmp",
                )
                try:
                    with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                        fh.write(payload)
                        fh.flush()
                    os.replace(tmp_name, str(manifest_path))
                except BaseException:
                    try:
                        if os.path.exists(tmp_name):
                            os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
                return manifest
            except BaseException:
                shutil.rmtree(str(cp_dir), ignore_errors=True)
                raise

    def list_checkpoints(self) -> list[dict[str, Any]]:
        """Return all valid checkpoints sorted newest-first by created_ts."""
        root = self._checkpoints_root()
        if not root.is_dir():
            return []

        manifests: list[dict[str, Any]] = []
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            manifest_file = entry / "manifest.json"
            db_file = entry / "swarm.db"
            if not manifest_file.is_file() or not db_file.is_file():
                continue
            try:
                parsed = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(parsed, dict) and parsed.get("id"):
                manifests.append(parsed)

        manifests.sort(
            key=lambda m: float(m.get("created_ts", 0.0) or 0.0),
            reverse=True,
        )
        return manifests

    def get_checkpoint(self, checkpoint_id: str) -> Optional[dict[str, Any]]:
        """Validate checkpoint_id and load its manifest dict, or None if not found."""
        _, cp_dir = self._resolve_checkpoint_dir(checkpoint_id)
        manifest_file = cp_dir / "manifest.json"
        db_file = cp_dir / "swarm.db"
        if not manifest_file.is_file() or not db_file.is_file():
            return None
        try:
            parsed = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def restore_checkpoint(
        self,
        checkpoint_id: str,
        *,
        create_safety_backup: bool = True,
        post_notice: bool = True,
    ) -> dict[str, Any]:
        """Atomically restore live SQLite state from a checkpoint with optional pre-restore backup."""
        cp_id, cp_dir = self._resolve_checkpoint_dir(checkpoint_id)
        cp_db_path = cp_dir / "swarm.db"
        manifest = self.get_checkpoint(cp_id)
        if manifest is None or not cp_db_path.is_file():
            raise ValueError(f"Checkpoint {cp_id!r} does not exist")

        safety_id: Optional[str] = None
        with self._db_write_lock:
            if create_safety_backup:
                root = self._checkpoints_root()
                root.mkdir(parents=True, exist_ok=True)
                ts_ms = int(time.time() * 1000)
                while (root / f"pre-restore-{ts_ms}").exists():
                    ts_ms += 1
                safety_cp = self.create_checkpoint(
                    f"pre-restore-{ts_ms}",
                    label=f"Auto backup before restoring {cp_id}",
                )
                safety_id = str(safety_cp["id"])

            # Close any existing thread-local connections so no stale WAL reader blocks page restore
            self.close()

            dest_conn = self._get_conn()
            src_conn = sqlite3.connect(str(cp_db_path), timeout=10.0)
            try:
                _retry_sqlite_transient(lambda: src_conn.backup(dest_conn))
            finally:
                src_conn.close()

            try:
                dest_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error:
                pass

            self.close()
            self._init_db()

            if post_notice:
                label_suffix = f" ({manifest['label']})" if manifest.get("label") else ""
                self.post_message(
                    "system",
                    f"[checkpoint] Restored checkpoint {cp_id}{label_suffix} "
                    f"(snapshot head #{manifest.get('head_seq', 0)})",
                    channel="main",
                )

            restored_head = self.head_seq()

        self._notify_waiters()
        return {
            "ok": True,
            "restored": manifest,
            "safety_checkpoint_id": safety_id,
            "head_seq": restored_head,
        }

    def delete_checkpoint(self, checkpoint_id: str) -> bool:
        """Delete a checkpoint directory safely; returns False if missing."""
        _, cp_dir = self._resolve_checkpoint_dir(checkpoint_id)
        if not cp_dir.exists():
            return False
        with self._db_write_lock:
            if not cp_dir.exists():
                return False
            shutil.rmtree(str(cp_dir))
        return True

    # ------------------------------------------------------------------
    # Event Webhooks & Lifecycle Hooks + Delivery Audit (v1.3.0)
    # ------------------------------------------------------------------

    _UPDATABLE_HOOK_FIELDS = {
        "events",
        "kind",
        "target",
        "secret",
        "enabled",
        "timeout_sec",
        "timeout",
    }

    @staticmethod
    def _row_to_hook(row: sqlite3.Row) -> HookRecord:
        return HookRecord(
            id=str(row["id"]),
            events=list(json.loads(row["events_json"])),
            kind=str(row["kind"]),
            target=str(row["target"]),
            secret=str(row["secret"] or ""),
            enabled=bool(row["enabled"]),
            timeout_sec=float(row["timeout_sec"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _row_to_hook_delivery_dict(row: sqlite3.Row) -> dict[str, Any]:
        created_iso = datetime.fromtimestamp(
            float(row["created_at"]), tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return {
            "id": int(row["id"]),
            "hook_id": str(row["hook_id"]),
            "event": str(row["event"]),
            "kind": str(row["kind"]),
            "target": str(row["target"]),
            "ok": bool(row["ok"]),
            "status_code": int(row["status_code"]) if row["status_code"] is not None else None,
            "duration_ms": int(row["duration_ms"]),
            "error": row["error"],
            "payload_preview": str(row["payload_preview"] or ""),
            "response_preview": str(row["response_preview"] or ""),
            "created_at": created_iso,
        }

    @staticmethod
    def _validate_hook_spec(
        *,
        events: Union[Sequence[str], str],
        kind: str,
        target: str,
        timeout_sec: float,
    ) -> tuple[list[str], str, str, float]:
        if not isinstance(kind, str) or kind.strip() not in VALID_HOOK_KINDS:
            raise ValueError(f"Invalid hook kind {kind!r}; expected one of {VALID_HOOK_KINDS}")
        norm_kind = kind.strip()

        if isinstance(events, str):
            ev_items = [e.strip() for e in events.split(",") if e.strip()]
        elif isinstance(events, (list, tuple)):
            ev_items = [str(e).strip() for e in events if e is not None and str(e).strip()]
        else:
            raise ValueError("events must be a non-empty sequence of hook event names")

        if not ev_items:
            raise ValueError("events must contain at least one hook event")

        norm_events: list[str] = []
        for ev in ev_items:
            if ev not in VALID_HOOK_EVENTS:
                raise ValueError(
                    f"Invalid hook event {ev!r}; expected one of {VALID_HOOK_EVENTS}"
                )
            if ev not in norm_events:
                norm_events.append(ev)

        if not isinstance(target, str) or not target.strip():
            raise ValueError("Hook target must be a non-empty string")
        norm_target = target.strip()
        if norm_kind == "http" and not norm_target.startswith(("http://", "https://")):
            raise ValueError(
                f"HTTP webhook target {norm_target!r} must start with 'http://' or 'https://'"
            )

        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)):
            raise ValueError("timeout_sec must be a positive number")
        norm_timeout = float(timeout_sec)
        if norm_timeout <= 0:
            raise ValueError("timeout_sec must be > 0")

        return (norm_events, norm_kind, norm_target, norm_timeout)

    def add_hook(
        self,
        hook_id: Optional[str] = None,
        *,
        events: Sequence[str],
        kind: str,
        target: str,
        secret: str = "",
        enabled: bool = True,
        timeout_sec: float = 10.0,
    ) -> HookRecord:
        """Register a new HTTP webhook or shell command lifecycle hook."""
        if secret is not None and not isinstance(secret, str):
            raise ValueError("secret must be a string")
        norm_events, norm_kind, norm_target, norm_timeout = self._validate_hook_spec(
            events=events,
            kind=kind,
            target=target,
            timeout_sec=timeout_sec,
        )

        with self._write_tx() as conn:
            if hook_id is None or (isinstance(hook_id, str) and not hook_id.strip()):
                existing_ids = {
                    str(r["id"]) for r in conn.execute("SELECT id FROM hooks").fetchall()
                }
                idx = 1
                while f"hook-{idx}" in existing_ids:
                    idx += 1
                hid = f"hook-{idx}"
            else:
                hid = validate_hook_id(hook_id.strip() if isinstance(hook_id, str) else hook_id)
                dup = conn.execute("SELECT id FROM hooks WHERE id = ?", (hid,)).fetchone()
                if dup is not None:
                    raise ValueError(f"Hook {hid!r} already exists")

            now_epoch = time.time()
            conn.execute(
                """
                INSERT INTO hooks (
                    id, events_json, kind, target, secret, enabled, timeout_sec,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hid,
                    json.dumps(norm_events),
                    norm_kind,
                    norm_target,
                    str(secret or ""),
                    1 if bool(enabled) else 0,
                    norm_timeout,
                    now_epoch,
                    now_epoch,
                ),
            )
            row = conn.execute("SELECT * FROM hooks WHERE id = ?", (hid,)).fetchone()
            return self._row_to_hook(row)

    def get_hook(self, hook_id: str) -> Optional[HookRecord]:
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM hooks WHERE id = ?", (hook_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_hook(row)

    def list_hooks(
        self,
        *,
        event: Optional[str] = None,
        enabled_only: bool = False,
    ) -> list[HookRecord]:
        conn = self._get_conn()
        if enabled_only:
            rows = conn.execute(
                "SELECT * FROM hooks WHERE enabled = 1 ORDER BY rowid ASC"
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM hooks ORDER BY rowid ASC").fetchall()

        hooks = [self._row_to_hook(r) for r in rows]
        if event is not None and event != "":
            ev = event.strip()
            if ev not in VALID_HOOK_EVENTS:
                raise ValueError(f"Invalid hook event {ev!r}; expected one of {VALID_HOOK_EVENTS}")
            if ev != "*":
                hooks = [h for h in hooks if ev in h.events or "*" in h.events]
        return hooks

    def update_hook(self, hook_id: str, **fields: Any) -> HookRecord:
        unknown = set(fields.keys()) - self._UPDATABLE_HOOK_FIELDS
        if unknown:
            raise ValueError(f"Unknown hook fields: {sorted(unknown)}")

        with self._write_tx() as conn:
            existing = conn.execute("SELECT * FROM hooks WHERE id = ?", (hook_id,)).fetchone()
            if existing is None:
                raise ValueError(f"Hook {hook_id!r} does not exist")
            cur = self._row_to_hook(existing)

            raw_events = fields.get("events", cur.events)
            raw_kind = fields.get("kind", cur.kind)
            raw_target = fields.get("target", cur.target)
            raw_timeout = fields.get("timeout_sec", fields.get("timeout", cur.timeout_sec))

            norm_events, norm_kind, norm_target, norm_timeout = self._validate_hook_spec(
                events=raw_events,
                kind=raw_kind,
                target=raw_target,
                timeout_sec=raw_timeout,
            )

            if "secret" in fields:
                if fields["secret"] is not None and not isinstance(fields["secret"], str):
                    raise ValueError("secret must be a string")
                new_secret = str(fields["secret"] or "")
            else:
                new_secret = cur.secret

            new_enabled = bool(fields["enabled"]) if "enabled" in fields else cur.enabled
            now_epoch = time.time()

            conn.execute(
                """
                UPDATE hooks
                SET events_json = ?,
                    kind = ?,
                    target = ?,
                    secret = ?,
                    enabled = ?,
                    timeout_sec = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(norm_events),
                    norm_kind,
                    norm_target,
                    new_secret,
                    1 if new_enabled else 0,
                    norm_timeout,
                    now_epoch,
                    hook_id,
                ),
            )
            row = conn.execute("SELECT * FROM hooks WHERE id = ?", (hook_id,)).fetchone()
            return self._row_to_hook(row)

    def delete_hook(self, hook_id: str) -> bool:
        with self._write_tx() as conn:
            existing = conn.execute("SELECT id FROM hooks WHERE id = ?", (hook_id,)).fetchone()
            if existing is None:
                return False
            conn.execute("DELETE FROM hooks WHERE id = ?", (hook_id,))
            return True

    def record_hook_delivery(
        self,
        hook_id: str,
        event: str,
        kind: str,
        target: str,
        *,
        ok: bool,
        status_code: Optional[int] = None,
        duration_ms: int = 0,
        error: Optional[str] = None,
        payload_preview: str = "",
        response_preview: str = "",
    ) -> dict[str, Any]:
        """Record a lifecycle hook delivery attempt in the SQLite audit table."""
        now_epoch = time.time()
        with self._write_tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO hook_deliveries (
                    hook_id, event, kind, target, ok, status_code, duration_ms,
                    error, payload_preview, response_preview, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(hook_id),
                    str(event),
                    str(kind),
                    str(target),
                    1 if bool(ok) else 0,
                    int(status_code) if status_code is not None else None,
                    max(0, int(duration_ms)),
                    error,
                    str(payload_preview or "")[:2000],
                    str(response_preview or "")[:2000],
                    now_epoch,
                ),
            )
            row = conn.execute(
                "SELECT * FROM hook_deliveries WHERE id = ?",
                (int(cur.lastrowid),),
            ).fetchone()
            return self._row_to_hook_delivery_dict(row)

    def list_hook_deliveries(
        self,
        *,
        hook_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return recent hook delivery audit records newest-first."""
        if limit <= 0:
            return []
        conn = self._get_conn()
        cap = int(limit)
        clean_hid = hook_id.strip() if isinstance(hook_id, str) and hook_id.strip() else None
        if clean_hid is not None:
            rows = conn.execute(
                "SELECT * FROM hook_deliveries WHERE hook_id = ? ORDER BY id DESC LIMIT ?",
                (clean_hid, cap),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM hook_deliveries ORDER BY id DESC LIMIT ?",
                (cap,),
            ).fetchall()
        return [self._row_to_hook_delivery_dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Disposable Isolated SQLite WAL Micro-Benchmark Engine (v1.4.0)
    # ------------------------------------------------------------------

    def run_micro_benchmark(
        self,
        *,
        message_count: int = 200,
        reader_threads: int = 4,
    ) -> dict[str, Any]:
        """Run an isolated SQLite WAL throughput & latency micro-benchmark in a temp DB."""
        n = max(20, min(2000, int(message_count)))
        r = max(1, min(16, int(reader_threads)))
        t_total_start = time.perf_counter()

        with tempfile.TemporaryDirectory(prefix="agent_swarm_bench_") as tmp_dir:
            bench_db = (Path(tmp_dir) / ".swarm" / "swarm.db").resolve()
            bench_db_key = str(bench_db)
            bench_store = SwarmStore(bench_db, _register_instance=False)
            try:
                fts5_flag = bool(bench_store._fts5_enabled)
                bench_store.create_channel("bench", topic="Benchmark workload")
                bench_store.add_member("worker-1", post_brief=False)

                stop_readers = threading.Event()
                readers_ready = threading.Barrier(r + 1)

                def _reader_loop() -> None:
                    r_store = SwarmStore(bench_db, _register_instance=False)
                    try:
                        readers_ready.wait(timeout=5.0)
                        while not stop_readers.is_set():
                            r_store.read_messages(since=0, channel="*", limit=40)
                            time.sleep(0.0005)
                    except (threading.BrokenBarrierError, sqlite3.Error):
                        pass
                    finally:
                        r_store.close()

                threads = [
                    threading.Thread(target=_reader_loop, daemon=True) for _ in range(r)
                ]
                for th in threads:
                    th.start()

                try:
                    readers_ready.wait(timeout=5.0)
                except threading.BrokenBarrierError:
                    pass

                latencies_ms: list[float] = []
                t_write_start = time.perf_counter()
                try:
                    for i in range(n):
                        ch = "main" if (i % 2 == 0) else "bench"
                        t_op = time.perf_counter()
                        bench_store.post_message(
                            "bench-writer",
                            f"@worker-1 bench_token_{i % 17} message_{i} wal_throughput_probe",
                            channel=ch,
                        )
                        latencies_ms.append((time.perf_counter() - t_op) * 1000.0)
                finally:
                    t_write_elapsed = max(1e-9, time.perf_counter() - t_write_start)
                    stop_readers.set()
                    for th in threads:
                        th.join(timeout=5.0)

                latencies_ms.sort()
                p50_idx = min(len(latencies_ms) - 1, int(0.50 * (len(latencies_ms) - 1)))
                p95_idx = min(len(latencies_ms) - 1, int(0.95 * (len(latencies_ms) - 1)))
                write_msgs_per_sec = n / t_write_elapsed
                write_p50_ms = max(0.001, latencies_ms[p50_idx])
                write_p95_ms = max(0.001, latencies_ms[p95_idx])

                # 2. Exact seqs point-read throughput
                point_ops = min(200, max(40, n))
                t_pr_start = time.perf_counter()
                for i in range(point_ops):
                    s1 = (i % n) + 1
                    s2 = ((i * 7) % n) + 1
                    bench_store.read_messages(seqs=[s1, s2])
                t_pr_elapsed = max(1e-9, time.perf_counter() - t_pr_start)
                point_read_ops_per_sec = point_ops / t_pr_elapsed

                # 3. FTS5 / search throughput
                search_ops = min(100, max(25, n // 2))
                t_fts_start = time.perf_counter()
                for i in range(search_ops):
                    bench_store.search_messages(
                        f"bench_token_{i % 17}",
                        include_artifacts=False,
                        limit=20,
                    )
                t_fts_elapsed = max(1e-9, time.perf_counter() - t_fts_start)
                fts_search_ops_per_sec = search_ops / t_fts_elapsed

                # 4. Online SQLite backup checkpoint latency
                t_cp_start = time.perf_counter()
                bench_store.create_checkpoint("bench-cp", label="Benchmark snapshot")
                checkpoint_ms = max(0.01, (time.perf_counter() - t_cp_start) * 1000.0)
            finally:
                bench_store.close()
                with _DB_LOCKS_GUARD:
                    _DB_WRITE_LOCKS.pop(bench_db_key, None)

        total_elapsed_ms = max(0.01, (time.perf_counter() - t_total_start) * 1000.0)
        return {
            "ok": True,
            "message_count": n,
            "reader_threads": r,
            "fts5_enabled": fts5_flag,
            "write_msgs_per_sec": round(write_msgs_per_sec, 1),
            "write_p50_ms": round(write_p50_ms, 3),
            "write_p95_ms": round(write_p95_ms, 3),
            "point_read_ops_per_sec": round(point_read_ops_per_sec, 1),
            "fts_search_ops_per_sec": round(fts_search_ops_per_sec, 1),
            "checkpoint_ms": round(checkpoint_ms, 2),
            "total_elapsed_ms": round(total_elapsed_ms, 2),
        }

    # ------------------------------------------------------------------
    # Versioned Shared Knowledge Base & Agent Memory Vault (v1.5.0)
    # ------------------------------------------------------------------

    @staticmethod
    def _memory_counts(conn: sqlite3.Connection) -> tuple[int, int]:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN pinned = 1 THEN 1 ELSE 0 END), 0) AS pinned_cnt
            FROM knowledge_memory
            """
        ).fetchone()
        if row is None:
            return (0, 0)
        return (int(row["total"]), int(row["pinned_cnt"]))

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(
            namespace=str(row["namespace"]),
            key=str(row["key"]),
            value=str(row["value"]),
            author=str(row["author"] or "coordinator"),
            tags=list(json.loads(row["tags_json"])),
            pinned=bool(row["pinned"]),
            version=int(row["version"]),
            source_seq=int(row["source_seq"]) if row["source_seq"] is not None else None,
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _normalize_memory_tags(tags: Optional[Union[Sequence[str], str]]) -> list[str]:
        if tags is None:
            return []
        if isinstance(tags, str):
            raw_items = [t.strip() for t in tags.split(",") if t.strip()]
        elif isinstance(tags, (list, tuple)):
            raw_items = [str(t).strip() for t in tags if t is not None and str(t).strip()]
        else:
            raise ValueError("tags must be a sequence of strings")
        out: list[str] = []
        for item in raw_items:
            if item not in out:
                out.append(item)
        return out

    def set_memory(
        self,
        key: str,
        value: str,
        *,
        namespace: str = "global",
        author: str = "coordinator",
        tags: Optional[Sequence[str]] = None,
        pinned: Optional[bool] = None,
        source_seq: Optional[int] = None,
    ) -> MemoryRecord:
        """Create or update a versioned shared memory entry in (namespace, key)."""
        norm_ns = validate_memory_namespace("global" if namespace is None else namespace)
        norm_key = validate_memory_key(key)
        if not isinstance(value, str):
            raise ValueError("memory value must be a string")
        clean_author = (
            author.strip() if isinstance(author, str) and author.strip() else "coordinator"
        )
        norm_tags = self._normalize_memory_tags(tags) if tags is not None else None

        with self._write_tx() as conn:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(updated_at), 0.0) AS max_ts FROM knowledge_memory"
            ).fetchone()
            prev_max = float(max_row["max_ts"]) if max_row is not None else 0.0
            now_epoch = max(time.time(), prev_max + 1e-6)

            existing = conn.execute(
                "SELECT * FROM knowledge_memory WHERE namespace = ? AND key = ?",
                (norm_ns, norm_key),
            ).fetchone()

            if existing is None:
                eff_tags = norm_tags if norm_tags is not None else []
                eff_pinned = 1 if bool(pinned) else 0
                eff_seq = int(source_seq) if source_seq is not None else None
                conn.execute(
                    """
                    INSERT INTO knowledge_memory (
                        namespace, key, value, author, tags_json, pinned,
                        version, source_seq, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        norm_ns,
                        norm_key,
                        value,
                        clean_author,
                        json.dumps(eff_tags, ensure_ascii=False),
                        eff_pinned,
                        eff_seq,
                        now_epoch,
                        now_epoch,
                    ),
                )
            else:
                new_ver = int(existing["version"]) + 1
                eff_tags = (
                    norm_tags
                    if norm_tags is not None
                    else list(json.loads(existing["tags_json"]))
                )
                eff_pinned = (
                    int(existing["pinned"])
                    if pinned is None
                    else (1 if bool(pinned) else 0)
                )
                eff_seq = (
                    int(source_seq)
                    if source_seq is not None
                    else (
                        int(existing["source_seq"])
                        if existing["source_seq"] is not None
                        else None
                    )
                )
                conn.execute(
                    """
                    UPDATE knowledge_memory
                    SET value = ?,
                        author = ?,
                        tags_json = ?,
                        pinned = ?,
                        version = ?,
                        source_seq = ?,
                        updated_at = ?
                    WHERE namespace = ? AND key = ?
                    """,
                    (
                        value,
                        clean_author,
                        json.dumps(eff_tags, ensure_ascii=False),
                        eff_pinned,
                        new_ver,
                        eff_seq,
                        now_epoch,
                        norm_ns,
                        norm_key,
                    ),
                )

            row = conn.execute(
                "SELECT * FROM knowledge_memory WHERE namespace = ? AND key = ?",
                (norm_ns, norm_key),
            ).fetchone()
            return self._row_to_memory(row)

    def get_memory(
        self,
        key: str,
        *,
        namespace: str = "global",
    ) -> Optional[MemoryRecord]:
        norm_ns = validate_memory_namespace("global" if namespace is None else namespace)
        norm_key = validate_memory_key(key)
        conn = self._get_conn()
        row = conn.execute(
            "SELECT * FROM knowledge_memory WHERE namespace = ? AND key = ?",
            (norm_ns, norm_key),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_memory(row)

    def list_memory(
        self,
        *,
        namespace: Optional[str] = None,
        pinned_only: bool = False,
        tag: Optional[str] = None,
        limit: int = 200,
    ) -> list[MemoryRecord]:
        if limit <= 0:
            return []
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []

        if namespace is not None and namespace != "" and namespace != "*":
            norm_ns = validate_memory_namespace(namespace)
            clauses.append("namespace = ?")
            params.append(norm_ns)
        if pinned_only:
            clauses.append("pinned = 1")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT * FROM knowledge_memory
            {where_sql}
            ORDER BY pinned DESC, updated_at DESC, namespace ASC, key ASC
            """,
            tuple(params),
        ).fetchall()

        want_tag = str(tag).strip().lower() if (tag is not None and str(tag).strip()) else None
        cap = int(limit)
        results: list[MemoryRecord] = []
        for row in rows:
            rec = self._row_to_memory(row)
            if want_tag is not None and all(t.lower() != want_tag for t in rec.tags):
                continue
            results.append(rec)
            if len(results) >= cap:
                break
        return results

    def search_memory(
        self,
        query: str,
        *,
        namespace: Optional[str] = None,
        limit: int = 50,
    ) -> list[MemoryRecord]:
        if not isinstance(query, str) or not query.strip() or limit <= 0:
            return []
        word_tokens, raw_parts = self._extract_search_tokens(query)
        terms = [t.lower() for t in (word_tokens if word_tokens else raw_parts) if t]
        if not terms:
            return []

        conn = self._get_conn()
        if namespace is not None and namespace != "" and namespace != "*":
            norm_ns = validate_memory_namespace(namespace)
            rows = conn.execute(
                """
                SELECT * FROM knowledge_memory
                WHERE namespace = ?
                ORDER BY pinned DESC, updated_at DESC, namespace ASC, key ASC
                """,
                (norm_ns,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM knowledge_memory
                ORDER BY pinned DESC, updated_at DESC, namespace ASC, key ASC
                """
            ).fetchall()

        cap = int(limit)
        matches: list[MemoryRecord] = []
        for row in rows:
            rec = self._row_to_memory(row)
            haystack = f"{rec.namespace}\n{rec.key}\n{rec.value}\n{' '.join(rec.tags)}".lower()
            if all(term in haystack for term in terms):
                matches.append(rec)
                if len(matches) >= cap:
                    break
        return matches

    def delete_memory(
        self,
        key: str,
        *,
        namespace: str = "global",
    ) -> bool:
        norm_ns = validate_memory_namespace("global" if namespace is None else namespace)
        norm_key = validate_memory_key(key)
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT key FROM knowledge_memory WHERE namespace = ? AND key = ?",
                (norm_ns, norm_key),
            ).fetchone()
            if existing is None:
                return False
            conn.execute(
                "DELETE FROM knowledge_memory WHERE namespace = ? AND key = ?",
                (norm_ns, norm_key),
            )
            return True
