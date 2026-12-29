from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Union

try:
    import curses
except ImportError:  # pragma: no cover
    curses = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from agent_swarm.store import SwarmStore
    from agent_swarm.tools import SwarmToolHandler


_STATUS_SHORT = {
    "working": "RUN",
    "waiting": "IDL",
    "stopped": "STP",
    "killed": "KIL",
}


def _clip_pad(text: str, width: int) -> str:
    if width <= 0:
        return ""
    clean = text.replace("\r", "").replace("\n", " ").replace("\t", " ")
    if len(clean) > width:
        if width <= 1:
            return clean[:width]
        return clean[: width - 1] + "…"
    return clean.ljust(width)


def _fetch_board_digest(
    store: SwarmStore,
    *,
    channel: str,
    message_limit: int,
) -> dict[str, Any]:
    norm_channel: Optional[str] = None if not channel else channel
    if hasattr(store, "get_board_digest"):
        return store.get_board_digest(
            channel=norm_channel,
            message_limit=max(1, int(message_limit)),
        )

    head = store.head_seq()
    lim = max(1, int(message_limit))
    since_val = max(0, head - lim)
    fallback: dict[str, Any] = {
        "title": store.get_title(),
        "db_path": str(store.db_path),
        "head_seq": head,
        "members": [m.to_dict() for m in store.list_members(include_killed=True)],
        "channels": [c.to_dict() for c in store.list_channels(include_archived=False)],
        "task_counts": store.build_task_graph().get("counts", {}),
        "telemetry": store.get_telemetry_summary(recent_limit=5),
        "stall": store.detect_stall(),
        "messages": [
            m.to_dict()
            for m in store.read_messages(
                since=since_val,
                channel=norm_channel or "*",
                limit=lim,
            )
        ],
    }
    if hasattr(store, "list_memory"):
        all_mem = store.list_memory(limit=500)
        fallback["memory_count"] = len(all_mem)
        fallback["pinned_memory_count"] = sum(1 for m in all_mem if getattr(m, "pinned", False))
    return fallback


def _read_tail_log_lines(db_path: Union[str, Path], worker_name: str, max_lines: int = 4) -> list[str]:
    try:
        from agent_swarm.runner import read_worker_log

        info = read_worker_log(db_path, worker_name, tail_lines=max_lines)
        raw = str(info.get("content") or "")
        if not raw.strip():
            return ["(no turn logs yet)"]
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return lines[-max_lines:] if lines else ["(no turn logs yet)"]
    except Exception:
        return ["(log unavailable)"]


def render_tui_snapshot(
    store: SwarmStore,
    *,
    channel: str = "*",
    selected_worker: Optional[str] = None,
    width: int = 110,
    height: int = 32,
    repo_root: Optional[Union[str, Path]] = None,
    scroll_offset: int = 0,
    status_flash: str = "",
) -> str:
    """Render a deterministic multi-pane box-drawn TUI snapshot of the swarm board."""
    del repo_root  # Reserved for optional workspace metadata expansion
    w = max(64, int(width))
    h = max(16, int(height))

    ch_filter = (channel or "*").strip()
    if ch_filter != "*":
        ch_filter = ch_filter.lstrip("#") or "main"

    digest = _fetch_board_digest(
        store,
        channel=ch_filter,
        message_limit=max(30, h * 2),
    )

    title = str(digest.get("title") or "Untitled Swarm")
    head_seq = int(digest.get("head_seq") or 0)
    members: list[dict[str, Any]] = list(digest.get("members") or [])
    channels: list[dict[str, Any]] = list(digest.get("channels") or [])
    task_counts: dict[str, Any] = dict(digest.get("task_counts") or {})
    telemetry: dict[str, Any] = dict(digest.get("telemetry") or {})
    messages: list[dict[str, Any]] = list(digest.get("messages") or [])

    working_cnt = sum(1 for m in members if m.get("status") == "working")
    idle_cnt = sum(1 for m in members if m.get("status") in ("waiting", "stopped"))
    killed_cnt = sum(1 for m in members if m.get("status") == "killed")

    total_tasks = sum(int(v or 0) for v in task_counts.values())
    done_tasks = int(task_counts.get("done") or 0)
    avg_ms = float(telemetry.get("avg_duration_ms") or 0.0)

    # Resolve active selected worker
    active_worker: Optional[dict[str, Any]] = None
    if selected_worker:
        for m in members:
            if m.get("name") == selected_worker:
                active_worker = m
                break
    if active_worker is None and members:
        non_killed = [m for m in members if m.get("status") != "killed"]
        active_worker = non_killed[0] if non_killed else members[0]

    # Geometry:
    # Line 0: top border
    # Line 1: top status bar
    # Line 2: top/body split divider
    # Lines 3..(h-3): body rows (body_h = h - 5)
    # Line h-2: bottom divider
    # Line h-1: hotkey legend / flash bar + bottom border? Let's include bottom border cleanly:
    # Total lines = h -> body_h = h - 6 (top border, status, mid-top, body_h, mid-bot, footer, bot border)
    body_h = max(8, h - 6)
    inner_w = w - 2
    left_w = max(24, min(40, int(inner_w * 0.34)))
    right_w = max(24, inner_w - left_w - 1)

    ch_display = "*all" if ch_filter == "*" else f"#{ch_filter}"
    mem_part = ""
    if "memory_count" in digest:
        mem_total = int(digest.get("memory_count") or 0)
        mem_pinned = int(digest.get("pinned_memory_count") or 0)
        mem_part = f" │ Mem:{mem_pinned}/{mem_total}"
    stats_tail = (
        f"#{head_seq} │ Ch:{ch_display} │ "
        f"W:{working_cnt}/I:{idle_cnt}/K:{killed_cnt} │ "
        f"DAG:{done_tasks}/{total_tasks}{mem_part} │ {avg_ms:.0f}ms"
    )
    title_budget = max(12, inner_w - len(stats_tail) - 5)
    clipped_title = title if len(title) <= title_budget else (title[: title_budget - 1] + "…")
    header_text = f" {clipped_title} │ {stats_tail} "

    # Build Left Pane Lines (Channels + Roster + Selected Worker Inspector)
    left_lines: list[str] = []
    left_lines.append(" CHANNELS")
    all_marker = ">" if ch_filter == "*" else " "
    left_lines.append(f" {all_marker} * (all channels)")
    seen_ch: set[str] = set()
    for ch_obj in channels:
        cname = str(ch_obj.get("name") or "main")
        if cname in seen_ch:
            continue
        seen_ch.add(cname)
        mark = ">" if ch_filter == cname else " "
        left_lines.append(f" {mark} #{cname}")
        if len(left_lines) >= max(4, body_h // 4):
            break

    left_lines.append("─" * left_w)
    left_lines.append(f" ROSTER ({len(members)})")
    if not members:
        left_lines.append("   (no workers)")
    else:
        inspector_reserve = 6 if body_h >= 16 else 4
        max_roster_rows = max(2, body_h - len(left_lines) - inspector_reserve)
        for m in members[:max_roster_rows]:
            m_name = str(m.get("name") or "?")
            is_sel = active_worker is not None and active_worker.get("name") == m_name
            cur = "*" if is_sel else " "
            st_tag = _STATUS_SHORT.get(str(m.get("status") or ""), "???")
            drv = str(m.get("driver") or "?")
            ws_short = "wt" if m.get("workspace_mode") == "worktree" else (
                "br" if m.get("workspace_mode") == "branch" else "in"
            )
            left_lines.append(f"{cur}[{st_tag}] @{m_name} ({drv}:{ws_short})")

    if len(left_lines) < body_h - 2:
        left_lines.append("─" * left_w)
        if active_worker is not None:
            aw_name = str(active_worker.get("name") or "?")
            aw_branch = str(active_worker.get("branch_name") or active_worker.get("workspace_mode") or "inherit")
            aw_seen = int(active_worker.get("last_seen_seq") or 0)
            left_lines.append(f" INSPECT @{aw_name} (#{aw_seen})")
            left_lines.append(f" br: {aw_branch}")
            if hasattr(store, "get_member_policy"):
                aw_pol = store.get_member_policy(aw_name)
                if aw_pol.get("owned_paths"):
                    left_lines.append(" own: " + ",".join(aw_pol["owned_paths"]))
            rem = max(1, body_h - len(left_lines))
            for log_ln in _read_tail_log_lines(store.db_path, aw_name, max_lines=rem):
                if len(left_lines) >= body_h:
                    break
                left_lines.append(f" {log_ln}")
        else:
            left_lines.append(" INSPECT (none)")

    while len(left_lines) < body_h:
        left_lines.append("")
    left_lines = left_lines[:body_h]

    # Build Right Pane Lines (Message Board)
    right_lines: list[str] = []
    scroll_tag = f" [+{scroll_offset} older]" if scroll_offset > 0 else ""
    right_header = f" MESSAGE BOARD ({ch_display}){scroll_tag}"
    msg_area_h = max(1, body_h - 2)
    wrap_w = max(16, right_w - 2)

    wrapped_msgs: list[str] = []
    if not messages:
        wrapped_msgs.append(" (no messages on board yet)")
    else:
        for msg in messages:
            seq = msg.get("seq", "?")
            m_ch = msg.get("channel") or "main"
            sender = msg.get("sender") or "?"
            raw_txt = str(msg.get("text") or "").strip() or "(empty)"
            first_para_lines = raw_txt.splitlines()
            prefix = f"#{seq} [{m_ch}] {sender}: "
            for p_idx, raw_line in enumerate(first_para_lines):
                line_in = (prefix + raw_line) if p_idx == 0 else ("   " + raw_line)
                chunks = textwrap.wrap(
                    line_in,
                    width=wrap_w,
                    subsequent_indent="   ",
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                if not chunks:
                    wrapped_msgs.append(" ")
                else:
                    for c_line in chunks:
                        wrapped_msgs.append(" " + c_line)

    total_wrapped = len(wrapped_msgs)
    max_off = max(0, total_wrapped - msg_area_h)
    eff_off = min(max(0, int(scroll_offset)), max_off)
    end_idx = total_wrapped - eff_off
    start_idx = max(0, end_idx - msg_area_h)
    visible_msgs = wrapped_msgs[start_idx:end_idx]

    right_lines.append(right_header)
    right_lines.append("─" * right_w)
    right_lines.extend(visible_msgs)
    while len(right_lines) < body_h:
        right_lines.append("")
    right_lines = right_lines[:body_h]

    # Footer
    default_legend = (
        " [Tab] Channel  [j/k] Scroll  [w] Worker  [p] Post  [i] Steer  [m] Merge-Check  [q] Quit "
    )
    footer_text = f" {status_flash} " if status_flash else default_legend

    out: list[str] = []
    out.append("┌" + ("─" * inner_w) + "┐")
    out.append("│" + _clip_pad(header_text, inner_w) + "│")
    out.append("├" + ("─" * left_w) + "┬" + ("─" * right_w) + "┤")
    for idx in range(body_h):
        l_cell = _clip_pad(left_lines[idx], left_w)
        r_cell = _clip_pad(right_lines[idx], right_w)
        out.append("│" + l_cell + "│" + r_cell + "│")
    out.append("├" + ("─" * left_w) + "┴" + ("─" * right_w) + "┤")
    out.append("│" + _clip_pad(footer_text, inner_w) + "│")
    out.append("└" + ("─" * inner_w) + "┘")
    return "\n".join(out)


def _prompt_inline(stdscr: Any, prompt: str) -> Optional[str]:
    if curses is None:
        return None
    max_y, max_x = stdscr.getmaxyx()
    row = max(0, max_y - 2)
    avail = max(8, max_x - len(prompt) - 4)
    stdscr.timeout(-1)
    try:
        curses.echo()
        try:
            curses.curs_set(1)
        except Exception:
            pass
        stdscr.move(row, 1)
        stdscr.clrtoeol()
        stdscr.addstr(row, 1, prompt[: max_x - 3])
        stdscr.refresh()
        raw = stdscr.getstr(row, min(max_x - 2, 1 + len(prompt)), avail)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace").strip()
        return str(raw).strip()
    except KeyboardInterrupt:
        return None
    except Exception:
        return None
    finally:
        try:
            curses.noecho()
        except Exception:
            pass
        try:
            curses.curs_set(0)
        except Exception:
            pass


def run_curses_tui(
    store: SwarmStore,
    handler: SwarmToolHandler,
    *,
    initial_channel: str = "*",
    selected_worker: Optional[str] = None,
    refresh_sec: float = 0.5,
) -> int:
    """Run the interactive zero-dependency curses TUI console (or snapshot fallback if non-TTY)."""
    if curses is None or not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            render_tui_snapshot(
                store,
                channel=initial_channel,
                selected_worker=selected_worker,
                repo_root=handler.repo_root,
            )
        )
        return 0

    timeout_ms = max(100, int(float(refresh_sec) * 1000))

    def _curses_main(stdscr: Any) -> int:
        assert curses is not None
        try:
            curses.curs_set(0)
        except Exception:
            pass
        try:
            curses.start_color()
            curses.use_default_colors()
        except Exception:
            pass

        stdscr.keypad(True)
        active_ch = (initial_channel or "*").strip()
        if active_ch != "*":
            active_ch = active_ch.lstrip("#") or "main"
        cur_worker: Optional[str] = selected_worker
        scroll = 0
        flash_text = ""
        flash_deadline = 0.0

        while True:
            stdscr.timeout(timeout_ms)
            max_y, max_x = stdscr.getmaxyx()

            members = store.list_members(include_killed=True)
            member_names = [m.name for m in members]
            if cur_worker not in member_names:
                live = [m.name for m in members if m.status != "killed"]
                cur_worker = live[0] if live else (member_names[0] if member_names else None)

            active_flash = flash_text if time.monotonic() < flash_deadline else ""
            frame = render_tui_snapshot(
                store,
                channel=active_ch,
                selected_worker=cur_worker,
                width=max(64, max_x - 1),
                height=max(16, max_y),
                repo_root=handler.repo_root,
                scroll_offset=scroll,
                status_flash=active_flash,
            )

            stdscr.erase()
            for r_idx, line in enumerate(frame.splitlines()):
                if r_idx >= max_y:
                    break
                try:
                    stdscr.addstr(r_idx, 0, line[: max(1, max_x - 1)])
                except Exception:
                    pass
            stdscr.refresh()

            key = stdscr.getch()
            if key == -1:
                continue
            if key in (ord("q"), ord("Q"), 27):
                return 0
            if key == getattr(curses, "KEY_RESIZE", -999):
                try:
                    curses.update_lines_cols()
                except Exception:
                    pass
                continue

            if key in (9, ord("c"), ord("C")):
                ch_options = ["*"] + [c.name for c in store.list_channels(include_archived=False)]
                if active_ch in ch_options:
                    next_idx = (ch_options.index(active_ch) + 1) % len(ch_options)
                else:
                    next_idx = 0
                active_ch = ch_options[next_idx]
                scroll = 0
                continue

            if key in (ord("w"), ord("W"), curses.KEY_DOWN):
                if member_names:
                    idx = (
                        (member_names.index(cur_worker) + 1) % len(member_names)
                        if cur_worker in member_names
                        else 0
                    )
                    cur_worker = member_names[idx]
                continue

            if key == curses.KEY_UP:
                if member_names:
                    idx = (
                        (member_names.index(cur_worker) - 1) % len(member_names)
                        if cur_worker in member_names
                        else 0
                    )
                    cur_worker = member_names[idx]
                continue

            if key == ord("k"):
                scroll += 1
                continue
            if key == curses.KEY_PPAGE:
                scroll += 6
                continue
            if key == ord("j"):
                scroll = max(0, scroll - 1)
                continue
            if key == curses.KEY_NPAGE:
                scroll = max(0, scroll - 6)
                continue

            if key in (ord("p"), ord("P")):
                target_ch = "main" if active_ch == "*" else active_ch
                entered = _prompt_inline(stdscr, f"Post [#{target_ch}]: ")
                if entered:
                    try:
                        res = handler.handle_tool(
                            "post_message",
                            {"text": entered, "channel": target_ch},
                        )
                        flash_text = f"Posted #{res.get('seq')} to #{target_ch}"
                    except Exception as exc:
                        flash_text = f"Post error: {exc}"
                    flash_deadline = time.monotonic() + 4.0
                    scroll = 0
                continue

            if key in (ord("i"), ord("I")):
                if not cur_worker:
                    flash_text = "No worker selected to interrupt/steer."
                    flash_deadline = time.monotonic() + 3.0
                    continue
                entered = _prompt_inline(
                    stdscr,
                    f"Steer @{cur_worker} (Enter=interrupt only): ",
                )
                if entered is not None:
                    try:
                        handler.handle_tool(
                            "swarm",
                            {"action": "interrupt", "name": cur_worker, "steer": entered},
                        )
                        flash_text = (
                            f"Interrupted & steered @{cur_worker}"
                            if entered
                            else f"Interrupted @{cur_worker}"
                        )
                    except Exception as exc:
                        flash_text = f"Interrupt error: {exc}"
                    flash_deadline = time.monotonic() + 4.0
                continue

            if key in (ord("m"), ord("M")):
                if not cur_worker:
                    flash_text = "No worker selected for merge check."
                    flash_deadline = time.monotonic() + 3.0
                    continue
                try:
                    m_res = handler.handle_tool(
                        "swarm",
                        {"action": "check_merge", "name": cur_worker},
                    )
                    verdict = "READY" if m_res.get("can_merge") else "CONFLICTS"
                    flash_text = f"[{verdict}] @{cur_worker}: {m_res.get('summary', '')}"
                except Exception as exc:
                    flash_text = f"Merge check error: {exc}"
                flash_deadline = time.monotonic() + 6.0
                continue

    return int(curses.wrapper(_curses_main) or 0)
