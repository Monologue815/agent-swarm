from __future__ import annotations

import argparse
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_swarm.protocol import (
    MessageRecord,
    dump_swarm_config_toml,
    parse_swarm_config_text,
    resolve_db_path,
)
from agent_swarm.runner import (
    SwarmRunner,
    read_worker_log,
    run_environment_diagnostics,
)
from agent_swarm.store import SwarmStore
from agent_swarm.web_server import SwarmWebServer


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _latest_from(store: SwarmStore, sender: str, after_seq: int = 0) -> Optional[MessageRecord]:
    msgs = store.read_messages(since=after_seq, channel="*", limit=500)
    for msg in reversed(msgs):
        if msg.sender == sender:
            return msg
    return None


def _write_demo_svg(svg_path: Path) -> Path:
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_content = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="360" height="96" viewBox="0 0 360 96">\n'
        '  <rect width="360" height="96" rx="12" fill="#0f172a"/>\n'
        '  <circle cx="34" cy="48" r="10" fill="#10b981"/>\n'
        '  <text x="58" y="43" fill="#f8fafc" font-family="monospace" font-size="15" font-weight="bold">'
        "agent-swarm v0.4.0</text>\n"
        '  <text x="58" y="66" fill="#94a3b8" font-family="sans-serif" font-size="12">'
        "QA Verified • swarm.toml &amp; Doctor</text>\n"
        "</svg>\n"
    )
    svg_path.write_text(svg_content, encoding="utf-8")
    return svg_path


def _run_external_reviewer(
    store: SwarmStore,
    workspace: Path,
    start_seq: int,
    reply_seq_box: List[int],
    errors: List[str],
    done_event: threading.Event,
) -> None:
    """Simulate an external terminal agent joined via `agent-swarm join reviewer`."""
    try:
        woken = store.wait_for_messages(
            since=start_seq,
            viewer="reviewer",
            mentions_only=True,
            timeout=12.0,
            poll_interval=0.05,
        )
        if not woken:
            errors.append("External reviewer timed out waiting for @reviewer wakeup.")
            return

        trigger = woken[-1]
        store.update_member("reviewer", status="working", last_seen_seq=trigger.seq)

        checked_files: List[str] = []
        for rel in ("src/service.py", "RELEASE_NOTES.md"):
            if (workspace / rel).exists():
                checked_files.append(rel)

        svg_badge = _write_demo_svg(workspace / "assets" / "qa_status_badge.svg")
        artifact_note = ", ".join(checked_files) if checked_files else "board deliverables"
        reply = store.post_message(
            "reviewer",
            (
                f"@verifier [done] External terminal audit passed for #{trigger.seq} "
                f"(verified {artifact_note}). Ready for final QA sign-off.\n"
                f"Screenshot: {svg_badge} | QA verified release status badge"
            ),
            channel="core",
        )
        reply_seq_box.append(reply.seq)
        store.update_member("reviewer", status="waiting", last_seen_seq=reply.seq)
    except Exception as exc:  # pragma: no cover - defensive demo diagnostics
        errors.append(f"External reviewer error: {exc}")
    finally:
        done_event.set()


def run_demo(target_dir: Optional[Path] = None, keep_web: bool = False) -> int:
    created_temp = target_dir is None
    demo_dir = (
        Path(target_dir).resolve()
        if target_dir is not None
        else Path(f"/tmp/agent_swarm_demo_{os.getpid()}").resolve()
    )
    demo_dir.mkdir(parents=True, exist_ok=True)
    db_path = resolve_db_path(workspace=demo_dir)

    store = SwarmStore(db_path)
    runner: Optional[SwarmRunner] = None
    web_server: Optional[SwarmWebServer] = None
    web_url = "(web server unavailable in restricted socket environment)"

    try:
        # 1. Set Swarm Title & Structured Plan Overview
        store.set_title("Agent Swarm v0.4.0 Live Demo — Declarative & Self-Healing Swarm")
        plan = {
            "goal": {
                "title": "Modular Service, swarm.toml Config & Doctor Showcase",
                "line": (
                    "Demonstrate auto-spawned workers, external join, #seq point-reads, "
                    "SVG timeline, declarative swarm.toml export, and System Doctor."
                ),
            },
            "threads": [
                {
                    "name": "Core Engine (#core)",
                    "summary": "Auto-spawned backend worker handing off to external terminal reviewer",
                    "workers": ["backend", "reviewer"],
                },
                {
                    "name": "Documentation (#main)",
                    "summary": "Auto-spawned docs worker generating release notes",
                    "workers": ["docs"],
                },
                {
                    "name": "Quality Verification",
                    "summary": "Verifier cross-checking outputs before reporting [done] to coordinator",
                    "workers": ["verifier"],
                },
            ],
        }
        store.set_plan(plan)

        # 2. Create #core feature channel (main is seeded automatically)
        store.create_channel(
            "core",
            topic="Core backend module implementation & peer review",
            creator="coordinator",
        )

        # 3. Start Live Local Web Dashboard (SSE + Doctor + swarm.toml + Timeline)
        try:
            web_server = SwarmWebServer(store, host="127.0.0.1", port=0)
            web_url = web_server.start_in_thread()
        except OSError as exc:
            web_server = None
            web_url = f"(localhost bind skipped: {exc})"

        print("=" * 76)
        print("AGENT SWARM v0.4.0 — END-TO-END LIVE DEMO")
        print("=" * 76)
        print(f"Title            : {store.get_title()}")
        print(f"Demo Workspace   : {demo_dir}")
        print(f"SQLite WAL Board : {db_path}")
        print(f"Live Web UI      : {web_url}")
        print("-" * 76)

        # 4. Seed 2 parallel headless mock workers (`backend` on #core, `docs` on #main)
        before_workers_seq = store.head_seq()
        store.add_member(
            "backend",
            brief=(
                "write:src/service.py:SERVICE_STATUS = 'healthy'\\n\n"
                "handoff:@reviewer\n"
                "Implement core service health module in src/service.py."
            ),
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["core"],
        )
        store.add_member(
            "docs",
            brief=(
                "write:RELEASE_NOTES.md:# Agent Swarm Demo v0.4.0\\n\n"
                "Draft release notes in RELEASE_NOTES.md."
            ),
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["main"],
        )

        # 5. Register External Joined Terminal (`reviewer`) & Auto-Spawned QA `verifier`
        store.join_member(
            "reviewer",
            driver="external",
            workspace_path=str(demo_dir),
            channels=["core", "main"],
            brief="External interactive terminal joined the board.",
        )
        reviewer_start_seq = store.head_seq()

        store.add_member(
            "verifier",
            brief="",
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["main", "core"],
            start_at_head=True,
            post_brief=False,
        )

        reviewer_reply_seq: List[int] = []
        reviewer_errors: List[str] = []
        reviewer_done = threading.Event()
        reviewer_thread = threading.Thread(
            target=_run_external_reviewer,
            args=(
                store,
                demo_dir,
                reviewer_start_seq,
                reviewer_reply_seq,
                reviewer_errors,
                reviewer_done,
            ),
            name="demo-external-reviewer",
            daemon=True,
        )
        reviewer_thread.start()

        # Start SwarmRunner to dispatch all spawned workers in parallel
        runner = SwarmRunner(
            store,
            repo_root=demo_dir,
            max_workers=4,
            poll_interval=0.05,
        )
        runner.start_in_thread()

        # 6. Wait for external @reviewer (woken by @backend on #core) + @docs
        reviewer_done.wait(timeout=12.0)
        if reviewer_errors:
            raise RuntimeError("; ".join(reviewer_errors))
        if not reviewer_reply_seq:
            raise RuntimeError("External reviewer did not post a handoff message.")

        authors_finished = _wait_until(
            lambda: (
                _latest_from(store, "backend", before_workers_seq) is not None
                and _latest_from(store, "docs", before_workers_seq) is not None
                and (store.get_member("backend") is not None and store.get_member("backend").status == "waiting")
                and (store.get_member("docs") is not None and store.get_member("docs").status == "waiting")
            ),
            timeout=10.0,
        )
        if not authors_finished:
            raise RuntimeError("Timed out waiting for spawned mock workers (backend, docs).")

        docs_msg = _latest_from(store, "docs", before_workers_seq)
        assert docs_msg is not None
        required_verifier_seq = max(docs_msg.seq, reviewer_reply_seq[-1])

        # 7. Wait until @verifier has processed BOTH #main (@docs) and #core (@reviewer) handoffs
        verifier_finished = _wait_until(
            lambda: (
                store.get_member("verifier") is not None
                and store.get_member("verifier").status == "waiting"
                and store.get_member("verifier").last_seen_seq >= required_verifier_seq
                and _latest_from(store, "verifier", before_workers_seq) is not None
            ),
            timeout=10.0,
        )
        if not verifier_finished:
            raise RuntimeError("Timed out waiting for @verifier to verify all handoffs.")

        verifier_msg = _latest_from(store, "verifier", before_workers_seq)
        assert verifier_msg is not None

        # Verify written files exist in workspace
        for expected_rel in ("src/service.py", "RELEASE_NOTES.md", "assets/qa_status_badge.svg"):
            if not (demo_dir / expected_rel).exists():
                raise RuntimeError(f"Expected demo artifact {expected_rel} was not created.")

        store.post_message(
            "coordinator",
            f"[done] All threads verified through #{verifier_msg.seq}; release ready.",
            channel="main",
        )

        # 8. Render Plan, Channels, Roster, Transcript, #seq Point-Read, Timeline, Logs,
        #    Declarative swarm.toml Export/Round-Trip, and System Doctor Diagnostics
        channels = store.list_channels(include_archived=False)
        print("\nPLAN OVERVIEW:")
        print(f"  Goal: {plan['goal']['title']} — {plan['goal']['line']}")
        for thread in plan["threads"]:
            workers_str = ", ".join(f"@{w}" for w in thread["workers"])
            print(f"  - {thread['name']}: {thread['summary']} [{workers_str}]")

        print("\nCHANNELS:")
        for ch in channels:
            subs = ", ".join(ch.subscribers) if ch.subscribers else "(default/all)"
            print(f"  #{ch.name:<10} topic={ch.topic!r} subscribers=[{subs}]")

        print("\nROSTER STATUS:")
        print(f"  {'NAME':<12} {'STATUS':<10} {'MODE':<10} {'DRIVER':<10} {'SEEN':<6} CHANNELS")
        print(f"  {'-' * 12} {'-' * 10} {'-' * 10} {'-' * 10} {'-' * 6} {'-' * 16}")
        active_members = store.list_members(include_killed=False)
        for m in active_members:
            ch_list = ",".join(m.channels) if m.channels else "main"
            print(
                f"  {m.name:<12} {m.status:<10} {m.mode:<10} "
                f"{m.driver:<10} #{m.last_seen_seq:<5} {ch_list}"
            )

        print("\nBOARD TRANSCRIPT:")
        all_messages = store.read_messages(since=0, channel="*", limit=500)
        for msg in all_messages:
            compact_text = " ".join(msg.text.splitlines())
            print(f"  #{msg.seq:<3} [{msg.channel:<4}] {msg.sender:<12}: {compact_text}")

        target_seqs = sorted({1, reviewer_reply_seq[-1], verifier_msg.seq})
        point_msgs = store.read_messages(seqs=target_seqs)
        if [m.seq for m in point_msgs] != target_seqs:
            raise RuntimeError(
                f"Expected exact point-read seqs {target_seqs}, got {[m.seq for m in point_msgs]}"
            )
        print(f"\nEXACT #SEQ POINT-READ (read_messages(seqs={target_seqs})):")
        for msg in point_msgs:
            first_line = msg.text.splitlines()[0] if msg.text else ""
            print(f"  #{msg.seq:<3} [{msg.channel:<4}] {msg.sender:<12}: {first_line}")

        timeline_items = store.list_timeline_items()
        if not timeline_items or not any(item.get("kind") == "screenshot" for item in timeline_items):
            raise RuntimeError(f"Expected screenshot item in timeline, got: {timeline_items}")
        print("\nVISUAL SCREENSHOT & ARTIFACT TIMELINE (list_timeline_items):")
        for item in timeline_items:
            print(
                f"  #{item['seq']}[{item['index']}] ({item['kind']}) "
                f"@{item['sender']} on #{item['channel']}: {item['path']} — {item['caption']!r}"
            )

        print("\nWORKER LIVE LOG PREVIEW (read_worker_log):")
        backend_log = read_worker_log(db_path, "backend", tail_lines=20)
        if not backend_log.get("exists") or not str(backend_log.get("content", "")).strip():
            raise RuntimeError(f"Expected captured turn log for 'backend', got: {backend_log}")
        print(f"  Log File : {backend_log['log_path']} ({backend_log['lines']} line(s))")
        for log_line in str(backend_log["content"]).strip().splitlines()[:6]:
            print(f"    {log_line}")

        # v0.4.0: Declarative `swarm.toml` Export & Round-Trip Validation
        export_cfg = {
            "title": store.get_title(),
            "quota_fallback": store.get_meta("quota_fallback") or "claude,gemini",
            "stall_timeout": 120.0,
            "plan": store.get_plan(),
            "channels": [
                {"name": c.name, "topic": c.topic}
                for c in channels
                if c.name != "main"
            ],
            "workers": [
                {
                    "name": m.name,
                    "driver": m.driver,
                    "workspace": m.workspace_mode,
                    "channels": list(m.channels),
                    "brief": m.brief or f"Role {m.name}",
                }
                for m in active_members
                if m.mode == "spawn"
            ],
        }
        toml_snapshot = dump_swarm_config_toml(export_cfg)
        parsed_roundtrip = parse_swarm_config_text(toml_snapshot)
        if len(parsed_roundtrip.get("workers", [])) != 3:
            raise RuntimeError(f"Unexpected swarm.toml worker count: {parsed_roundtrip}")
        print("\nDECLARATIVE CONFIG SNAPSHOT (v0.4.0 dump_swarm_config_toml round-trip OK):")
        for toml_line in toml_snapshot.strip().splitlines()[:10]:
            print(f"    {toml_line}")

        # v0.4.0: Environment & Store Health Diagnostics (`doctor`)
        diag = run_environment_diagnostics(
            store=store,
            repo_root=demo_dir,
            repair=False,
            home_dir=demo_dir,
        )
        if not diag.get("ok") or not diag.get("store_health", {}).get("ok"):
            raise RuntimeError(f"Environment diagnostics reported error: {diag}")
        print("\nSYSTEM DOCTOR DIAGNOSTICS (v0.4.0 run_environment_diagnostics):")
        for chk in diag.get("checks", []):
            badge = str(chk.get("status", "ok")).upper()
            print(f"  [{badge:<4}] {chk.get('id', ''):<14}: {chk.get('summary', '')}")

        print("=" * 76)
        print(
            f"Demo completed cleanly ({len(all_messages)} messages, "
            f"{len(timeline_items)} timeline item(s), swarm.toml & doctor verified, 0 errors)."
        )

        if keep_web and web_server is not None:
            print(f"\nKeeping Web Dashboard alive at {web_url} (press Ctrl+C to exit)...")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                print("\nStopping Web Dashboard...")

        return 0
    finally:
        if runner is not None:
            runner.stop()
        if web_server is not None:
            web_server.stop()
        if created_temp and not keep_web:
            shutil.rmtree(demo_dir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a self-contained Agent Swarm v0.4.0 showcase (swarm.toml, doctor, timeline, web UI)."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Optional directory for demo workspace (defaults to temporary /tmp/agent_swarm_demo_<pid>).",
    )
    parser.add_argument(
        "--keep-web",
        action="store_true",
        help="Keep the live Web Dashboard server running until Ctrl+C (and preserve workspace).",
    )
    args = parser.parse_args(argv)
    return run_demo(target_dir=args.dir, keep_web=args.keep_web)


if __name__ == "__main__":
    raise SystemExit(main())
