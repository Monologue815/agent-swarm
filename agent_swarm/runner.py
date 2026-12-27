from __future__ import annotations

import argparse
import concurrent.futures
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from agent_swarm.adapters import (
    PACKAGE_ROOT,
    AdapterResult,
    get_adapter,
    is_quota_error,
)
from agent_swarm.protocol import (
    MemberRecord,
    MessageRecord,
    parse_mentions,
    resolve_db_path,
)
from agent_swarm.store import SwarmStore


def _infer_repo_root(db_path: Path) -> Path:
    resolved = Path(db_path).expanduser().resolve()
    if resolved.parent.name == ".swarm":
        return resolved.parent.parent
    return Path.cwd().resolve()


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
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


def _resolve_stall_timeout(stall_timeout: float) -> float:
    if stall_timeout and float(stall_timeout) > 0:
        return float(stall_timeout)
    raw = os.environ.get("SWARM_STALL_TIMEOUT", "0").strip()
    if raw:
        try:
            parsed = float(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return 0.0


def read_worker_log(
    db_path: Union[str, Path],
    worker_name: str,
    tail_lines: int = 200,
) -> Dict[str, Any]:
    resolved_db = Path(db_path).expanduser().resolve()
    log_path = resolved_db.parent / "logs" / f"{worker_name}.log"
    if not log_path.exists():
        return {
            "ok": True,
            "worker": worker_name,
            "log_path": str(log_path),
            "exists": False,
            "lines": 0,
            "content": "",
        }

    raw = log_path.read_text(encoding="utf-8", errors="replace")
    all_lines = raw.splitlines()
    if tail_lines and tail_lines > 0 and len(all_lines) > tail_lines:
        selected = all_lines[-tail_lines:]
    else:
        selected = all_lines

    content = "\n".join(selected)
    if selected and raw.endswith("\n"):
        content += "\n"

    return {
        "ok": True,
        "worker": worker_name,
        "log_path": str(log_path),
        "exists": True,
        "lines": len(selected),
        "content": content,
    }


class SwarmRunner:
    """Polls SwarmStore for unread @mentions and dispatches spawned CLI worker turns."""

    def __init__(
        self,
        store: SwarmStore,
        repo_root: Optional[Union[str, Path]] = None,
        max_workers: int = 8,
        poll_interval: float = 0.25,
        stall_timeout: float = 0.0,
    ) -> None:
        self.store: SwarmStore = store
        self.repo_root: Path = (
            Path(repo_root).expanduser().resolve()
            if repo_root is not None
            else _infer_repo_root(store.db_path)
        )
        self.max_workers: int = max(1, int(max_workers))
        self.poll_interval: float = max(0.02, float(poll_interval))
        self.stall_timeout: float = _resolve_stall_timeout(stall_timeout)

        self._lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="swarm-worker",
        )
        self._active_futures: Dict[str, Future[None]] = {}
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _ensure_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.max_workers,
                    thread_name_prefix="swarm-worker",
                )
            return self._executor

    def _prune_completed_futures(self) -> None:
        with self._lock:
            done_names = [name for name, fut in self._active_futures.items() if fut.done()]
            for name in done_names:
                self._active_futures.pop(name, None)

    def _select_post_channel(self, member: MemberRecord) -> str:
        active = {ch.name for ch in self.store.list_channels(include_archived=False)}
        if member.channels:
            for ch_name in member.channels:
                if ch_name in active:
                    return ch_name
        return "main"

    def _execute_worker_turn(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
    ) -> None:
        max_unread_seq = unread[-1].seq if unread else member.last_seen_seq
        pre_head_seq = self.store.head_seq()

        try:
            adapter = get_adapter(member.driver)
            result = adapter.run(
                member,
                unread,
                store=self.store,
                repo_root=self.repo_root,
            )
        except Exception as exc:
            err_str = f"{type(exc).__name__}: {exc}"
            result = AdapterResult(
                ok=False,
                output="",
                session_id=member.session_id,
                error=err_str,
                quota_exhausted=is_quota_error(err_str),
                returncode=1,
            )

        current = self.store.get_member(member.name)
        was_killed = current is not None and current.status == "killed"
        next_status = "killed" if was_killed else "waiting"
        next_seen_seq = max(
            current.last_seen_seq if current is not None else 0,
            member.last_seen_seq,
            max_unread_seq,
        )
        next_session_id = (
            result.session_id if result.session_id is not None else (current.session_id if current else member.session_id)
        )

        if result.ok:
            recent_posts = self.store.read_messages(since=pre_head_seq, channel="*", limit=1000)
            worker_posted = any(msg.sender == member.name for msg in recent_posts)
            out_text = (result.output or "").strip()
            if not worker_posted and out_text and not was_killed:
                mentions, ch_mentions, mention_all = parse_mentions(out_text)
                if not mentions and not ch_mentions and not mention_all:
                    out_text = f"@coordinator {out_text}"
                target_channel = self._select_post_channel(member)
                try:
                    self.store.post_message(member.name, out_text, channel=target_channel)
                except ValueError:
                    self.store.post_message(member.name, out_text, channel="main")

            self.store.update_member(
                member.name,
                session_id=next_session_id,
                last_seen_seq=next_seen_seq,
                last_error=None,
                status=next_status,
            )
            return

        raw_err = result.error or result.output or f"exit status {result.returncode}"
        short_err = " ".join(raw_err.strip().split())
        if len(short_err) > 240:
            short_err = short_err[:237] + "..."

        self.store.update_member(
            member.name,
            session_id=next_session_id,
            last_seen_seq=next_seen_seq,
            last_error=short_err,
            status=next_status,
        )

        if not was_killed:
            quota_tag = " [quota]" if result.quota_exhausted else ""
            err_notice = (
                f"@coordinator [error]{quota_tag} Worker {member.name} ({member.driver}) failed: {short_err}"
            )
            self.store.post_message(member.name, err_notice, channel="main")

    def _record_stall_seq(self, seq: int) -> bool:
        if hasattr(self.store, "record_stall_alert"):
            return bool(self.store.record_stall_alert(seq))
        prev = self.store.get_meta("last_stall_alert_seq")
        if prev == str(seq):
            return False
        self.store.set_meta("last_stall_alert_seq", str(seq))
        return True

    def check_stall_once(self) -> Optional[MessageRecord]:
        if self.stall_timeout <= 0:
            return None

        info = self.store.detect_stall(self.stall_timeout)
        if "unfinished_work" in info:
            should_alert = bool(info.get("unfinished_work"))
        else:
            should_alert = bool(info.get("stalled")) and not info.get("working_members")

        if not should_alert:
            return None

        head_seq = int(info.get("head_seq") or 0)

        # Do not self-trigger a cascading stall alert on monitor's own [stall] post
        if head_seq > 0:
            tail_msgs = self.store.read_messages(since=max(0, head_seq - 1), channel="*", limit=5)
            if tail_msgs and tail_msgs[-1].sender == "monitor" and "[stall]" in tail_msgs[-1].text:
                return None

        if not self._record_stall_seq(head_seq):
            return None

        idle_s = float(info.get("idle_seconds") or self.stall_timeout)
        waiting = info.get("waiting_members") or []
        waiting_str = ", ".join(str(n) for n in waiting) if waiting else "none"
        return self.store.post_message(
            "monitor",
            f"@coordinator [stall] Board idle for {idle_s:.1f}s at #{head_seq} with unfinished work (waiting: {waiting_str}).",
            channel="main",
        )

    def tick_once(self, wait: bool = True) -> int:
        self._prune_completed_futures()
        executor = self._ensure_executor()
        dispatched = 0

        members = self.store.list_members(include_killed=False)
        for member in members:
            if member.mode == "external":
                continue
            if member.status in ("working", "killed"):
                continue

            with self._lock:
                existing = self._active_futures.get(member.name)
                if existing is not None and not existing.done():
                    continue

            unread = self.store.get_unread_for_worker(member.name)
            if not unread:
                continue

            with self._lock:
                existing = self._active_futures.get(member.name)
                if existing is not None and not existing.done():
                    continue
                updated_member = self.store.update_member(member.name, status="working")
                fut = executor.submit(self._execute_worker_turn, updated_member, unread)
                self._active_futures[member.name] = fut
                dispatched += 1

        if dispatched == 0 and self.stall_timeout > 0:
            self.check_stall_once()

        if wait:
            with self._lock:
                pending = list(self._active_futures.values())
            if pending:
                concurrent.futures.wait(pending)
            self._prune_completed_futures()

        return dispatched

    def start_in_thread(self) -> SwarmRunner:
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._ensure_executor()
        self._thread = threading.Thread(
            target=self.serve_forever,
            name="swarm-runner-daemon",
            daemon=True,
        )
        self._thread.start()
        return self

    def serve_forever(self) -> None:
        self._ensure_executor()
        while not self._stop_event.is_set():
            try:
                self.tick_once(wait=False)
            except Exception as exc:
                sys.stderr.write(f"[SwarmRunner] tick error: {exc}\n")
                sys.stderr.flush()
            self._stop_event.wait(self.poll_interval)

        with self._lock:
            pending = list(self._active_futures.values())
        if pending:
            concurrent.futures.wait(pending, timeout=5.0)
        self._prune_completed_futures()

    def stop(self, wait: bool = True) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=5.0 if wait else 0.2)
        self._thread = None

        with self._lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait)
        self._prune_completed_futures()


def ensure_runner_daemon(
    db_path: Union[str, Path],
    repo_root: Optional[Union[str, Path]] = None,
) -> int:
    resolved_db = resolve_db_path(db_path, workspace=repo_root)
    store = SwarmStore(resolved_db)

    raw_pid = store.get_meta("runner_pid")
    if raw_pid and raw_pid.isdigit():
        existing_pid = int(raw_pid)
        if _is_pid_alive(existing_pid):
            return existing_pid

    resolved_repo = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else _infer_repo_root(resolved_db)
    )
    resolved_repo.mkdir(parents=True, exist_ok=True)
    log_dir = resolved_db.parent
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "runner.log"

    py_bin = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    env = dict(os.environ)
    pkg_str = str(PACKAGE_ROOT)
    existing_py = env.get("PYTHONPATH", "")
    if not existing_py:
        env["PYTHONPATH"] = pkg_str
    elif pkg_str not in existing_py.split(os.pathsep):
        env["PYTHONPATH"] = f"{pkg_str}{os.pathsep}{existing_py}"

    with open(log_path, "a", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            [
                py_bin,
                "-m",
                "agent_swarm.runner",
                "--db",
                str(resolved_db),
                "--repo",
                str(resolved_repo),
            ],
            cwd=str(resolved_repo),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    store.set_meta("runner_pid", str(proc.pid))
    return proc.pid


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Swarm background worker runner")
    parser.add_argument("--db", required=False, default=None, help="Path to swarm SQLite DB")
    parser.add_argument("--repo", required=False, default=None, help="Repository root path")
    parser.add_argument("--max-workers", type=int, default=8, help="Max concurrent worker threads")
    parser.add_argument("--poll-interval", type=float, default=0.25, help="Poll interval in seconds")
    parser.add_argument("--stall-timeout", type=float, default=0.0, help="Optional stall alert timeout in seconds")
    parser.add_argument("--once", action="store_true", help="Run a single tick and exit")
    args = parser.parse_args(argv)

    db_path = resolve_db_path(args.db, workspace=args.repo)
    store = SwarmStore(db_path)
    runner = SwarmRunner(
        store,
        repo_root=args.repo,
        max_workers=args.max_workers,
        poll_interval=args.poll_interval,
        stall_timeout=args.stall_timeout,
    )

    if args.once:
        runner.tick_once(wait=True)
        return 0

    my_pid = str(os.getpid())
    store.set_meta("runner_pid", my_pid)

    def _handle_signal(signum: int, _frame: object) -> None:
        del signum
        runner.stop(wait=False)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        runner.serve_forever()
    finally:
        runner.stop(wait=True)
        if store.get_meta("runner_pid") == my_pid:
            store.set_meta("runner_pid", "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
