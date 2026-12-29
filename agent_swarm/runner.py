from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import html
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Union

from agent_swarm.adapters import (
    PACKAGE_ROOT,
    AdapterResult,
    CommandAdapter,
    build_gui_safe_path,
    get_adapter,
    is_quota_error,
    list_available_drivers,
)
from agent_swarm.protocol import (
    MemberRecord,
    MessageRecord,
    parse_mentions,
    resolve_db_path,
    validate_member_name,
)
from agent_swarm.store import SwarmStore

if TYPE_CHECKING:
    from agent_swarm.protocol import TaskRecord

_TASK_TAG_RE = re.compile(r"\[task:([a-z0-9][a-z0-9_-]{0,31})\]", re.IGNORECASE)
_DONE_TAG_RE = re.compile(r"\[done\]", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"`[^`]*`")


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


def _signal_pid_or_group(pid: int, sig: int) -> bool:
    if pid <= 1 or pid == os.getpid():
        return False
    if os.name != "nt":
        try:
            os.killpg(pid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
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
    if worker_name != "coordinator":
        worker_name = validate_member_name(worker_name)
    resolved_db = Path(db_path).expanduser().resolve()
    logs_dir = (resolved_db.parent / "logs").resolve()
    log_path = (logs_dir / f"{worker_name}.log").resolve()
    if log_path.parent != logs_dir:
        raise ValueError(f"Invalid worker name {worker_name!r}")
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


def interrupt_member_process(
    store: SwarmStore,
    name: str,
    grace_seconds: float = 1.5,
) -> Dict[str, Any]:
    """Soft-interrupts an active worker turn with SIGINT (escalating to SIGTERM) without killing the member."""
    member = store.get_member(name)
    if member is None:
        raise ValueError(f"Member {name!r} does not exist")

    previous_status = member.status
    pid = member.pid
    has_live_pid = bool(pid is not None and pid > 1 and pid != os.getpid() and _is_pid_alive(pid))

    # Set interrupt marker only when a turn is in-flight so idle workers don't abort future turns
    if previous_status == "working" or has_live_pid:
        store.set_meta(f"interrupt:{name}", str(time.time()))
    else:
        store.set_meta(f"interrupt:{name}", None)

    signaled = False
    if has_live_pid and pid is not None:
        signaled = _signal_pid_or_group(pid, signal.SIGINT)
        if signaled:
            deadline = time.monotonic() + max(0.05, float(grace_seconds))
            while time.monotonic() < deadline:
                if not _is_pid_alive(pid):
                    break
                time.sleep(0.05)

            if _is_pid_alive(pid):
                _signal_pid_or_group(pid, signal.SIGTERM)
                term_deadline = time.monotonic() + 0.3
                while time.monotonic() < term_deadline:
                    if not _is_pid_alive(pid):
                        break
                    time.sleep(0.05)

    return {
        "ok": True,
        "worker": name,
        "pid": pid,
        "signaled": signaled,
        "previous_status": previous_status,
    }


def send_desktop_notification(
    title: str,
    message: str,
    subtitle: str = "",
) -> bool:
    """Sends a macOS Notification Center alert via osascript (returns False cleanly if unavailable)."""
    if sys.platform != "darwin":
        return False
    osascript = shutil.which("osascript") or (
        "/usr/bin/osascript" if os.path.exists("/usr/bin/osascript") else None
    )
    if not osascript:
        return False

    def _esc(val: str) -> str:
        return (
            (val or "")
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r", " ")
            .replace("\n", " ")
        )

    script = f'display notification "{_esc(message)}" with title "{_esc(title)}"'
    if subtitle:
        script += f' subtitle "{_esc(subtitle)}"'

    try:
        proc = subprocess.run(
            [osascript, "-e", script],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


HttpHookSender = Callable[[str, bytes, Dict[str, str], float], Tuple[int, str]]


def fire_lifecycle_hooks(
    store: SwarmStore,
    event: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    hook_id: Optional[str] = None,
    http_sender: Optional[HttpHookSender] = None,
) -> List[Dict[str, Any]]:
    """Dispatches subscribed HTTP (HMAC-SHA256 signed) and shell command lifecycle hooks and records deliveries."""
    if not hasattr(store, "list_hooks") or not hasattr(store, "record_hook_delivery"):
        return []

    if hook_id is not None and str(hook_id).strip():
        clean_id = str(hook_id).strip()
        single = store.get_hook(clean_id)
        if single is None:
            raise ValueError(f"Hook {clean_id!r} does not exist")
        hooks = [single]
    else:
        hooks = store.list_hooks(event=event, enabled_only=True)

    # Track coordinator [done] message seq so tools.py and SwarmRunner never double-fire on_done
    if (
        event == "on_done"
        and hook_id is None
        and isinstance(payload, dict)
        and isinstance(payload.get("message"), dict)
        and payload["message"].get("seq") is not None
    ):
        store.set_meta("last_on_done_hook_seq", str(payload["message"]["seq"]))

    if not hooks:
        return []

    utc_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    envelope: Dict[str, Any] = {
        "event": event,
        "swarm_title": store.get_title(),
        "db_path": str(store.db_path),
        "head_seq": store.head_seq(),
        "timestamp": utc_iso,
        "data": payload if payload is not None else {},
    }
    body_str = json.dumps(envelope, ensure_ascii=False)
    body_bytes = body_str.encode("utf-8")
    payload_preview = body_str[:500]

    target_cwd = (
        Path(repo_root).expanduser().resolve()
        if repo_root is not None
        else _infer_repo_root(store.db_path)
    )
    if not target_cwd.exists():
        target_cwd = Path.cwd().resolve()

    pkg_bin = PACKAGE_ROOT / "bin"
    extra_dirs = [str(pkg_bin)] if pkg_bin.exists() else []
    gui_path = build_gui_safe_path(existing_path=os.environ.get("PATH", ""), extra_dirs=extra_dirs)

    deliveries: List[Dict[str, Any]] = []
    for hook in hooks:
        eff_timeout = max(0.1, float(getattr(hook, "timeout_sec", 10.0) or 10.0))
        t0 = time.monotonic()
        ok = False
        status_code: Optional[int] = None
        err_msg: Optional[str] = None
        resp_preview = ""

        if hook.kind == "http":
            headers: Dict[str, str] = {
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "agent-swarm-hook/1.3",
                "X-Swarm-Event": event,
                "X-Swarm-Hook-Id": hook.id,
            }
            if hook.secret:
                sig = hmac.new(
                    hook.secret.encode("utf-8"),
                    body_bytes,
                    hashlib.sha256,
                ).hexdigest()
                headers["X-Swarm-Signature-256"] = f"sha256={sig}"

            try:
                if http_sender is not None:
                    sc, resp_body = http_sender(hook.target, body_bytes, dict(headers), eff_timeout)
                    status_code = int(sc)
                    resp_preview = str(resp_body or "")[:500]
                    ok = 200 <= status_code < 300
                    if not ok:
                        err_msg = f"HTTP {status_code}: {resp_preview[:160]}"
                else:
                    req = urllib.request.Request(
                        hook.target,
                        data=body_bytes,
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                        status_code = int(getattr(resp, "status", None) or resp.getcode() or 200)
                        resp_preview = resp.read(512).decode("utf-8", errors="replace")[:500]
                        ok = 200 <= status_code < 300
                        if not ok:
                            err_msg = f"HTTP {status_code}"
            except urllib.error.HTTPError as http_exc:
                status_code = int(http_exc.code)
                try:
                    err_body = http_exc.read(512).decode("utf-8", errors="replace")
                except Exception:
                    err_body = ""
                finally:
                    try:
                        http_exc.close()
                    except Exception:
                        pass
                resp_preview = err_body[:500]
                ok = False
                err_msg = f"HTTP {status_code}: {resp_preview[:160] or http_exc.reason}"
            except Exception as exc:
                ok = False
                err_msg = f"{type(exc).__name__}: {exc}"[:240]

        elif hook.kind == "command":
            cmd_env = dict(os.environ)
            cmd_env["PATH"] = gui_path
            cmd_env["SWARM_DB"] = str(store.db_path)
            cmd_env["SWARM_HOOK_ID"] = hook.id
            cmd_env["SWARM_HOOK_EVENT"] = event
            cmd_env["SWARM_HOOK_PAYLOAD"] = body_str
            pkg_str = str(PACKAGE_ROOT)
            existing_py = cmd_env.get("PYTHONPATH", "")
            if not existing_py:
                cmd_env["PYTHONPATH"] = pkg_str
            elif pkg_str not in existing_py.split(os.pathsep):
                cmd_env["PYTHONPATH"] = f"{pkg_str}{os.pathsep}{existing_py}"

            proc: Optional[subprocess.Popen[str]] = None
            try:
                proc = subprocess.Popen(
                    CommandAdapter.build_exec_argv(hook.target),
                    shell=False,
                    cwd=str(target_cwd),
                    env=cmd_env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=(os.name != "nt"),
                )
                out_s, err_s = proc.communicate(input=body_str, timeout=eff_timeout)
                rc = proc.returncode if proc.returncode is not None else 0
                status_code = rc
                combined = "\n".join(
                    part for part in [(out_s or "").strip(), (err_s or "").strip()] if part
                )
                resp_preview = combined[:500]
                ok = rc == 0
                if not ok:
                    err_msg = ((err_s or out_s or f"exit status {rc}").strip())[:240]
            except subprocess.TimeoutExpired:
                status_code = 124
                ok = False
                err_msg = f"Command hook timed out after {eff_timeout}s"
                if proc is not None:
                    try:
                        if os.name != "nt":
                            os.killpg(proc.pid, 9)
                        else:
                            proc.kill()
                    except OSError:
                        proc.kill()
                    proc.communicate()
            except Exception as exc:
                ok = False
                err_msg = f"{type(exc).__name__}: {exc}"[:240]
            finally:
                if proc is not None:
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        if stream is not None:
                            try:
                                stream.close()
                            except OSError:
                                pass
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        proc.wait()

        duration_ms = max(0, int((time.monotonic() - t0) * 1000))
        rec = store.record_hook_delivery(
            hook.id,
            event,
            hook.kind,
            hook.target,
            ok=ok,
            status_code=status_code,
            duration_ms=duration_ms,
            error=err_msg,
            payload_preview=payload_preview,
            response_preview=resp_preview,
        )
        deliveries.append(rec)

    return deliveries


def _is_non_loopback_url(web_url: str) -> bool:
    if not web_url:
        return False
    try:
        parsed = urllib.parse.urlparse(web_url)
        host = (parsed.hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("127.0.0.1", "localhost", "::1") or host.startswith("127."):
        return False
    return True


def discover_swarms(
    *,
    registry_path: Optional[Union[str, Path]] = None,
    prune_missing: bool = True,
) -> List[Dict[str, Any]]:
    """Discovers registered local swarm instances and enriches them with live SQLite & daemon status."""
    from agent_swarm.protocol import list_registered_swarms

    entries = list_registered_swarms(
        registry_path=registry_path,
        prune_missing=prune_missing,
    )
    results: List[Dict[str, Any]] = []
    for entry in entries:
        db_str = str(entry.get("db_path") or "").strip()
        if not db_str:
            continue
        db_p = Path(db_str)
        try:
            exists = db_p.is_file()
        except OSError:
            exists = False

        if not exists:
            if prune_missing:
                continue
            results.append(
                {
                    **entry,
                    "exists": False,
                    "head_seq": 0,
                    "member_counts": {"waiting": 0, "working": 0, "stopped": 0, "killed": 0},
                    "runner_pid": None,
                    "runner_alive": False,
                    "web_pid": None,
                    "web_alive": False,
                    "auth_enabled": False,
                }
            )
            continue

        st: Optional[SwarmStore] = None
        try:
            st = SwarmStore(db_p)
            live_title = st.get_title() or str(entry.get("title") or "")
            head_seq = st.head_seq()
            hc = st.health_check() if hasattr(st, "health_check") else {}
            member_counts = hc.get("member_counts") or {}
            raw_rpid = st.get_meta("runner_pid")
            runner_pid = int(raw_rpid) if (raw_rpid and raw_rpid.isdigit()) else None
            runner_alive = bool(runner_pid is not None and _is_pid_alive(runner_pid))
            raw_wpid = st.get_meta("web_pid")
            web_pid = int(raw_wpid) if (raw_wpid and raw_wpid.isdigit()) else None
            web_alive = bool(web_pid is not None and _is_pid_alive(web_pid))
            web_url = st.get_meta("web_url") or entry.get("web_url") or None
            auth_enabled = (
                bool(st.is_auth_enabled())
                if hasattr(st, "is_auth_enabled")
                else (st.get_meta("auth_enabled") == "1")
            )
            workspace_root = (
                st.get_meta("workspace_root")
                or entry.get("workspace_root")
                or str(_infer_repo_root(db_p))
            )
            results.append(
                {
                    **entry,
                    "db_path": str(db_p.resolve()),
                    "exists": True,
                    "title": live_title,
                    "head_seq": head_seq,
                    "member_counts": member_counts,
                    "runner_pid": runner_pid,
                    "runner_alive": runner_alive,
                    "web_pid": web_pid,
                    "web_alive": web_alive,
                    "web_url": web_url,
                    "auth_enabled": auth_enabled,
                    "workspace_root": workspace_root,
                }
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            results.append(
                {
                    **entry,
                    "exists": exists,
                    "error": str(exc),
                }
            )
        finally:
            if st is not None:
                try:
                    st.close()
                except Exception:
                    pass

    return results


def _probe_web_health(web_url: str, timeout: float = 0.4) -> bool:
    target = f"{web_url.rstrip('/')}/api/health"
    try:
        with urllib.request.urlopen(target, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)) == 200
    except Exception:
        return False


def _probe_json_mcp_client(candidates: List[Path]) -> bool:
    for cfg_path in candidates:
        try:
            if not cfg_path.is_file():
                continue
            raw = cfg_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not raw.strip():
            continue
        try:
            parsed = json.loads(raw)
        except ValueError:
            if "agent-swarm" in raw or "agent_swarm" in raw:
                return True
            continue
        if isinstance(parsed, dict):
            for top_key in ("mcpServers", "mcp", "mcp_servers"):
                section = parsed.get(top_key)
                if isinstance(section, dict) and (
                    "agent-swarm" in section or "agent_swarm" in section
                ):
                    return True
    return False


def run_environment_diagnostics(
    store: Optional[SwarmStore] = None,
    repo_root: Optional[Union[str, Path]] = None,
    *,
    repair: bool = False,
    home_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Runs comprehensive environment, driver, Codex desktop, SQLite, and daemon diagnostics with optional self-repair."""
    resolved_home = (
        Path(home_dir).expanduser().resolve()
        if home_dir is not None
        else Path.home().resolve()
    )
    if repo_root is not None:
        resolved_repo = Path(repo_root).expanduser().resolve()
    elif store is not None:
        resolved_repo = _infer_repo_root(store.db_path)
    else:
        resolved_repo = Path.cwd().resolve()

    checks: List[Dict[str, Any]] = []
    repaired: List[str] = []

    # 1. Python & SQLite check
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    sq_ver = sqlite3.sqlite_version
    py_ok = (sys.version_info.major, sys.version_info.minor) >= (3, 9)
    checks.append(
        {
            "id": "python",
            "status": "ok" if py_ok else "error",
            "summary": f"Python {py_ver} (SQLite {sq_ver})",
            "detail": f"executable={sys.executable}",
        }
    )

    # 2. Git & worktrees check
    git_env = dict(os.environ)
    git_env["PATH"] = build_gui_safe_path(existing_path=git_env.get("PATH", ""))
    git_bin = shutil.which("git", path=git_env["PATH"])
    if not git_bin:
        checks.append(
            {
                "id": "git",
                "status": "error",
                "summary": "git executable not found on PATH",
                "detail": f"PATH={git_env['PATH']}",
            }
        )
    else:
        ver_proc = subprocess.run(
            [git_bin, "--version"],
            env=git_env,
            capture_output=True,
            text=True,
            check=False,
        )
        git_ver = (ver_proc.stdout or ver_proc.stderr or "git").strip().splitlines()[0]
        inside_repo = False
        has_name = False
        has_email = False
        if resolved_repo.exists():
            in_res = subprocess.run(
                [git_bin, "rev-parse", "--is-inside-work-tree"],
                cwd=str(resolved_repo),
                env=git_env,
                capture_output=True,
                text=True,
                check=False,
            )
            inside_repo = in_res.returncode == 0 and in_res.stdout.strip() == "true"
            name_res = subprocess.run(
                [git_bin, "config", "--get", "user.name"],
                cwd=str(resolved_repo),
                env=git_env,
                capture_output=True,
                text=True,
                check=False,
            )
            email_res = subprocess.run(
                [git_bin, "config", "--get", "user.email"],
                cwd=str(resolved_repo),
                env=git_env,
                capture_output=True,
                text=True,
                check=False,
            )
            has_name = name_res.returncode == 0 and bool(name_res.stdout.strip())
            has_email = email_res.returncode == 0 and bool(email_res.stdout.strip())

        wt_root = resolved_repo / ".swarm" / "worktrees"
        wt_count = (
            len([p for p in wt_root.iterdir() if p.is_dir()])
            if wt_root.is_dir()
            else 0
        )
        checks.append(
            {
                "id": "git",
                "status": "ok" if inside_repo else "warn",
                "summary": f"{git_ver}; git_repo={'yes' if inside_repo else 'no'}, active_worktrees={wt_count}",
                "detail": (
                    f"repo_root={resolved_repo}, "
                    f"identity={'configured' if (has_name and has_email) else 'fallback'}"
                ),
            }
        )

    # 3. CLI Agent Drivers check
    drivers = list_available_drivers()
    avail_drivers = [d for d in drivers if d.get("available")]
    checks.append(
        {
            "id": "drivers",
            "status": "ok" if avail_drivers else "error",
            "summary": (
                f"{len(avail_drivers)}/{len(drivers)} drivers available "
                f"({', '.join(str(d['driver']) for d in avail_drivers)})"
            ),
            "detail": "; ".join(
                f"{d['driver']}={d.get('binary_path') or 'missing'}" for d in drivers
            ),
        }
    )

    # 4. Codex Desktop / CLI MCP & dual-skills integration check (sandbox PermissionError-safe)
    codex_cfg = resolved_home / ".codex" / "config.toml"
    has_mcp = False
    has_env_path = False
    has_codex_skill = False
    has_agents_skill = False
    codex_probe_err: Optional[str] = None
    try:
        if codex_cfg.is_file():
            cfg_text = codex_cfg.read_text(encoding="utf-8", errors="replace")
            has_mcp = "[mcp_servers.agent_swarm]" in cfg_text
            has_env_path = "[mcp_servers.agent_swarm.env]" in cfg_text and "PATH" in cfg_text
    except OSError as exc:
        codex_probe_err = str(exc)

    try:
        has_codex_skill = (resolved_home / ".codex" / "skills" / "swarm" / "SKILL.md").is_file()
    except OSError as exc:
        codex_probe_err = codex_probe_err or str(exc)

    try:
        has_agents_skill = (resolved_home / ".agents" / "skills" / "swarm" / "SKILL.md").is_file()
    except OSError as exc:
        codex_probe_err = codex_probe_err or str(exc)

    codex_ready = has_mcp and has_env_path and has_codex_skill and has_agents_skill
    codex_detail = (
        f"home={resolved_home}, mcp_section={has_mcp}, gui_env_path={has_env_path}, "
        f"codex_skill={has_codex_skill}, agents_skill={has_agents_skill}"
    )
    if codex_probe_err:
        codex_detail += f", probe_note={codex_probe_err}"
    checks.append(
        {
            "id": "codex_desktop",
            "status": "ok" if codex_ready else "warn",
            "summary": (
                "Codex MCP + GUI PATH + dual skills configured"
                if codex_ready
                else "Codex desktop config incomplete (run: agent-swarm install codex --write)"
            ),
            "detail": codex_detail,
        }
    )

    # 5. Store SQLite health check
    store_health: Optional[Dict[str, Any]] = None
    if store is not None:
        if hasattr(store, "health_check"):
            store_health = store.health_check()
        else:
            store_health = {
                "ok": True,
                "integrity": "ok",
                "journal_mode": "wal",
                "db_path": str(store.db_path),
                "db_size_bytes": store.db_path.stat().st_size if store.db_path.exists() else 0,
                "head_seq": store.head_seq(),
                "member_counts": {},
                "channel_count": len(store.list_channels()),
                "dirs_writable": True,
            }
        store_ok = bool(store_health.get("ok", False))
        checks.append(
            {
                "id": "store",
                "status": "ok" if store_ok else "error",
                "summary": (
                    f"SQLite {store_health.get('journal_mode', 'wal')} "
                    f"integrity={store_health.get('integrity', 'unknown')} "
                    f"(head #{store_health.get('head_seq', 0)})"
                ),
                "detail": (
                    f"db_path={store_health.get('db_path', store.db_path)}, "
                    f"dirs_writable={store_health.get('dirs_writable', True)}"
                ),
            }
        )
    else:
        checks.append(
            {
                "id": "store",
                "status": "warn",
                "summary": "No SwarmStore attached",
                "detail": "Pass a SwarmStore or --db to verify SQLite WAL integrity.",
            }
        )

    # 6. Daemons & Orphaned Working Members check (+ self-repair when repair=True)
    if store is None:
        checks.append(
            {
                "id": "daemons",
                "status": "warn",
                "summary": "No SwarmStore attached for daemon inspection",
                "detail": "",
            }
        )
    else:
        stale_issues: List[str] = []

        raw_runner_pid = store.get_meta("runner_pid")
        runner_alive = bool(
            raw_runner_pid and raw_runner_pid.isdigit() and _is_pid_alive(int(raw_runner_pid))
        )
        if raw_runner_pid and not runner_alive:
            if repair:
                store.set_meta("runner_pid", None)
                repaired.append(f"cleared dead runner_pid ({raw_runner_pid})")
                raw_runner_pid = None
            else:
                stale_issues.append(f"dead runner_pid={raw_runner_pid}")

        raw_web_pid = store.get_meta("web_pid")
        raw_web_url = store.get_meta("web_url")
        web_alive = bool(
            raw_web_pid and raw_web_pid.isdigit() and _is_pid_alive(int(raw_web_pid))
        )
        if raw_web_pid and not web_alive:
            if repair:
                store.set_meta("web_pid", None)
                repaired.append(f"cleared dead web_pid ({raw_web_pid})")
                raw_web_pid = None
                if raw_web_url and not _probe_web_health(raw_web_url):
                    store.set_meta("web_url", None)
                    repaired.append(f"cleared unreachable web_url ({raw_web_url})")
                    raw_web_url = None
            else:
                stale_issues.append(f"dead web_pid={raw_web_pid}")
        elif raw_web_url and not web_alive and not _probe_web_health(raw_web_url):
            if repair:
                store.set_meta("web_url", None)
                repaired.append(f"cleared unreachable web_url ({raw_web_url})")
                raw_web_url = None
            else:
                stale_issues.append(f"unreachable web_url={raw_web_url}")

        for m in store.list_members(include_killed=False):
            if m.mode == "spawn" and m.status == "working" and m.pid is not None:
                if not _is_pid_alive(int(m.pid)):
                    if repair:
                        store.update_member(m.name, status="waiting", pid=None)
                        repaired.append(
                            f"reset orphaned working member {m.name} (dead pid={m.pid}) to waiting"
                        )
                    else:
                        stale_issues.append(
                            f"orphaned working member {m.name} (dead pid={m.pid})"
                        )

        if stale_issues:
            checks.append(
                {
                    "id": "daemons",
                    "status": "warn",
                    "summary": f"{len(stale_issues)} stale daemon/worker entry(ies) detected (run doctor --repair)",
                    "detail": "; ".join(stale_issues),
                }
            )
        elif repaired:
            checks.append(
                {
                    "id": "daemons",
                    "status": "ok",
                    "summary": f"Self-repaired {len(repaired)} stale daemon/worker entry(ies)",
                    "detail": "; ".join(repaired),
                }
            )
        else:
            r_label = f"alive({raw_runner_pid})" if runner_alive else "idle"
            w_label = f"alive({raw_web_pid})" if web_alive else "idle"
            checks.append(
                {
                    "id": "daemons",
                    "status": "ok",
                    "summary": f"runner={r_label}, web={w_label}, orphaned_workers=0",
                    "detail": f"web_url={raw_web_url or 'none'}",
                }
            )

    # 7. File-scope ownership collision check across active workers
    scope_collisions: List[Dict[str, Any]] = []
    if store is not None and hasattr(store, "check_scope_collisions"):
        scope_collisions = list(store.check_scope_collisions() or [])
        inherit_collisions = [
            c
            for c in scope_collisions
            if "inherit" in (c.get("workspace_modes") or []) or c.get("severity") == "error"
        ]
        if inherit_collisions:
            desc_parts = [
                f"{'/'.join(c.get('workers') or [])} ({c.get('overlap', 'overlap')})"
                for c in inherit_collisions
            ]
            checks.append(
                {
                    "id": "scope_guardrails",
                    "status": "warn",
                    "summary": f"{len(inherit_collisions)} overlapping file-scope rule(s) on shared inherit workspace",
                    "detail": "; ".join(desc_parts),
                }
            )
        else:
            checks.append(
                {
                    "id": "scope_guardrails",
                    "status": "ok",
                    "summary": f"No shared-workspace file-scope collisions ({len(scope_collisions)} isolated overlap(s))",
                    "detail": "",
                }
            )

    # 8. Security check (Bearer auth posture, non-loopback bind safety, and .swarm/ permissions)
    sec_auth_enabled = False
    sec_web_url = ""
    sec_dir = resolved_repo / ".swarm"
    if store is not None:
        sec_auth_enabled = (
            bool(store.is_auth_enabled())
            if hasattr(store, "is_auth_enabled")
            else (store.get_meta("auth_enabled") == "1")
        )
        sec_web_url = (store.get_meta("web_url") or "").strip()
        sec_dir = store.db_path.parent

    non_loopback = _is_non_loopback_url(sec_web_url)
    dir_mode_str = "absent"
    world_writable = False
    try:
        if sec_dir.exists():
            mode_bits = sec_dir.stat().st_mode & 0o777
            dir_mode_str = oct(mode_bits)
            world_writable = bool(mode_bits & 0o002)
            if world_writable and repair and os.name != "nt":
                tightened = mode_bits & ~0o022
                os.chmod(sec_dir, tightened)
                dir_mode_str = oct(tightened)
                world_writable = False
                repaired.append(f"tightened world-writable permissions on {sec_dir}")
    except OSError:
        pass

    if non_loopback and not sec_auth_enabled:
        checks.append(
            {
                "id": "security",
                "status": "error",
                "summary": f"Unauthenticated non-loopback web bind detected ({sec_web_url}); enable Bearer auth!",
                "detail": f"auth_enabled={sec_auth_enabled}, web_url={sec_web_url}, swarm_dir={sec_dir} ({dir_mode_str})",
            }
        )
    elif world_writable:
        checks.append(
            {
                "id": "security",
                "status": "warn",
                "summary": f"Swarm state directory {sec_dir} is world-writable ({dir_mode_str})",
                "detail": f"auth_enabled={sec_auth_enabled}, web_url={sec_web_url or 'none'}",
            }
        )
    else:
        checks.append(
            {
                "id": "security",
                "status": "ok",
                "summary": (
                    f"Bearer auth {'enabled' if sec_auth_enabled else 'optional on loopback'}; "
                    f"state_dir_mode={dir_mode_str}"
                ),
                "detail": f"auth_enabled={sec_auth_enabled}, web_url={sec_web_url or 'none'}, swarm_dir={sec_dir}",
            }
        )

    client_integrations: Dict[str, bool] = {
        "codex": bool(has_mcp),
        "claude": _probe_json_mcp_client(
            [resolved_home / ".claude.json", resolved_repo / ".mcp.json"]
        ),
        "gemini": _probe_json_mcp_client(
            [
                resolved_home / ".gemini" / "settings.json",
                resolved_repo / ".gemini" / "settings.json",
            ]
        ),
        "cursor": _probe_json_mcp_client(
            [
                resolved_home / ".cursor" / "mcp.json",
                resolved_repo / ".cursor" / "mcp.json",
            ]
        ),
        "windsurf": _probe_json_mcp_client(
            [
                resolved_home / ".codeium" / "windsurf" / "mcp_config.json",
                resolved_repo / ".windsurf" / "mcp.json",
            ]
        ),
        "opencode": _probe_json_mcp_client(
            [
                resolved_home / ".config" / "opencode" / "opencode.json",
                resolved_repo / "opencode.json",
            ]
        ),
    }

    overall_ok = all(c["status"] != "error" for c in checks)
    return {
        "ok": overall_ok,
        "checks": checks,
        "repaired": repaired,
        "drivers": drivers,
        "client_integrations": client_integrations,
        "store_health": store_health,
        "scope_collisions": scope_collisions,
        "python_version": py_ver,
        "sqlite_version": sq_ver,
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
        self._task_lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = None
        self._active_futures: Dict[str, Future[None]] = {}
        self._active_procs: Dict[str, subprocess.Popen[Any]] = {}
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def __enter__(self) -> SwarmRunner:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop(wait=True)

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

    def _pick_quota_fallback_driver(self, current_driver: str) -> Optional[str]:
        raw_chain = (
            self.store.get_meta("quota_fallback")
            or os.environ.get("SWARM_QUOTA_FALLBACK", "")
            or ""
        ).strip()
        if not raw_chain:
            return None

        candidates = [item.strip().lower() for item in raw_chain.split(",") if item.strip()]
        if not candidates:
            return None

        avail_map = {
            str(entry.get("driver")): bool(entry.get("available"))
            for entry in list_available_drivers()
        }
        cur_norm = (current_driver or "").strip().lower()
        for cand in candidates:
            if cand == cur_norm:
                continue
            if cand == "mock" or avail_map.get(cand, False):
                return cand
        return None

    def _prepare_warm_context(
        self,
        member: MemberRecord,
    ) -> tuple[Optional[str], Optional[str], bool]:
        warm_parts: List[str] = []
        fork_session_id: Optional[str] = None
        has_handoff = False

        if hasattr(self.store, "get_fork_info"):
            fork_info = self.store.get_fork_info(member.name)
            if isinstance(fork_info, dict) and not fork_info.get("consumed"):
                summary = str(fork_info.get("summary_text") or "").strip()
                if summary:
                    warm_parts.append(summary)
                src_driver = fork_info.get("source_driver")
                src_sid = fork_info.get("source_session_id")
                if src_driver == member.driver and isinstance(src_sid, str) and src_sid.strip():
                    fork_session_id = src_sid.strip()
                if hasattr(self.store, "mark_fork_consumed"):
                    self.store.mark_fork_consumed(member.name)

        if hasattr(self.store, "get_handoff_info"):
            handoff_info = self.store.get_handoff_info(member.name)
            if isinstance(handoff_info, dict):
                has_handoff = True
                h_summary = str(handoff_info.get("summary_text") or "").strip()
                if h_summary:
                    warm_parts.append(h_summary)

        warm_context = "\n\n".join(warm_parts) if warm_parts else None
        return warm_context, fork_session_id, has_handoff

    def _execute_worker_turn(
        self,
        member: MemberRecord,
        unread: List[MessageRecord],
    ) -> None:
        max_unread_seq = unread[-1].seq if unread else member.last_seen_seq
        pre_head_seq = self.store.head_seq()
        active_driver = member.driver
        active_model = member.model
        warm_context, fork_session_id, has_handoff = self._prepare_warm_context(member)
        member_policy = (
            self.store.get_member_policy(member.name)
            if hasattr(self.store, "get_member_policy")
            else None
        )
        pinned_memories = (
            self.store.list_memory(pinned_only=True, limit=50)
            if hasattr(self.store, "list_memory")
            else []
        )

        def _on_proc_start(proc: subprocess.Popen[Any]) -> None:
            with self._lock:
                self._active_procs[member.name] = proc
            try:
                self.store.update_member(member.name, pid=proc.pid)
            except Exception:
                pass

        t0 = time.monotonic()
        try:
            if bool(self.store.get_meta(f"interrupt:{member.name}")):
                result = AdapterResult(
                    ok=False,
                    output="",
                    session_id=member.session_id,
                    error="interrupted",
                    returncode=130,
                )
            else:
                adapter = get_adapter(active_driver)
                result = adapter.run(
                    member,
                    unread,
                    store=self.store,
                    repo_root=self.repo_root,
                    warm_context=warm_context,
                    fork_session_id=fork_session_id,
                    on_process_start=_on_proc_start,
                    policy=member_policy,
                    pinned_memories=pinned_memories,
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
        finally:
            with self._lock:
                self._active_procs.pop(member.name, None)

        duration_ms = max(0, int((time.monotonic() - t0) * 1000))
        was_interrupted = bool(self.store.get_meta(f"interrupt:{member.name}"))

        if hasattr(self.store, "record_turn_telemetry"):
            self.store.record_turn_telemetry(
                worker=member.name,
                driver=active_driver,
                model=active_model,
                ok=bool(result.ok and not was_interrupted),
                interrupted=was_interrupted,
                quota_exhausted=bool(result.quota_exhausted),
                duration_ms=duration_ms,
                unread_count=len(unread),
                output_chars=len(result.output or ""),
                max_seq=max_unread_seq,
                error="interrupted" if was_interrupted else result.error,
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
            result.session_id
            if result.session_id is not None
            else (current.session_id if current else member.session_id)
        )

        # 1. Soft-interrupted turn: clear interrupt marker, advance past interrupted batch without posting [error]
        if was_interrupted:
            self.store.set_meta(f"interrupt:{member.name}", None)
            self.store.update_member(
                member.name,
                session_id=next_session_id,
                last_seen_seq=next_seen_seq,
                status=next_status,
                pid=None,
            )
            return

        # 2. Successful turn
        if result.ok:
            if has_handoff and hasattr(self.store, "clear_handoff_info"):
                self.store.clear_handoff_info(member.name)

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
                pid=None,
            )
            return

        # 3. Automatic Quota Failover across drivers (+ on_quota lifecycle hook)
        if result.quota_exhausted and not was_killed:
            fire_lifecycle_hooks(
                self.store,
                "on_quota",
                {
                    "worker": member.name,
                    "driver": active_driver,
                    "model": active_model,
                    "error": result.error,
                },
                repo_root=self.repo_root,
            )
            next_driver = self._pick_quota_fallback_driver(member.driver)
            if next_driver is not None:
                if hasattr(self.store, "record_handoff"):
                    self.store.record_handoff(
                        member.name,
                        member.driver,
                        member.model,
                        member.session_id,
                        reason="quota_exhausted",
                    )
                # Keep last_seen_seq unadvanced so the pending unread turn re-runs immediately on next_driver
                self.store.update_member(
                    member.name,
                    driver=next_driver,
                    model=None,
                    session_id=None,
                    status="waiting",
                    pid=None,
                    last_error=None,
                )
                self.store.post_message(
                    "monitor",
                    f"@coordinator [quota-failover] Worker {member.name} hit quota on {member.driver}; "
                    f"failing over automatically to {next_driver}.",
                    channel="main",
                )
                return

        # 4. Standard failure reporting (+ on_error lifecycle hook)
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
            pid=None,
        )

        if not was_killed:
            quota_tag = " [quota]" if result.quota_exhausted else ""
            err_notice = (
                f"@coordinator [error]{quota_tag} Worker {member.name} ({member.driver}) failed: {short_err}"
            )
            err_msg_rec = self.store.post_message(member.name, err_notice, channel="main")
            fire_lifecycle_hooks(
                self.store,
                "on_error",
                {
                    "worker": member.name,
                    "driver": active_driver,
                    "model": active_model,
                    "error": short_err,
                    "returncode": result.returncode,
                    "quota_exhausted": bool(result.quota_exhausted),
                    "message": err_msg_rec.to_dict(),
                },
                repo_root=self.repo_root,
            )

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

        if head_seq > 0:
            tail_msgs = self.store.read_messages(since=max(0, head_seq - 1), channel="*", limit=5)
            if tail_msgs and tail_msgs[-1].sender == "monitor" and "[stall]" in tail_msgs[-1].text:
                return None

        if not self._record_stall_seq(head_seq):
            return None

        idle_s = float(info.get("idle_seconds") or self.stall_timeout)
        waiting = info.get("waiting_members") or []
        waiting_str = ", ".join(str(n) for n in waiting) if waiting else "none"
        stall_msg = self.store.post_message(
            "monitor",
            f"@coordinator [stall] Board idle for {idle_s:.1f}s at #{head_seq} with unfinished work (waiting: {waiting_str}).",
            channel="main",
        )
        fire_lifecycle_hooks(
            self.store,
            "on_stall",
            {"message": stall_msg.to_dict(), "stall": info},
            repo_root=self.repo_root,
        )
        return stall_msg

    def sync_tasks_from_board(self) -> List[TaskRecord]:
        """Synchronizes structured DAG task completion/review states and coordinator [done] events from board posts."""
        if not hasattr(self.store, "get_task") or not hasattr(self.store, "update_task"):
            return []

        completed_task_events: List[Dict[str, Any]] = []
        coord_done_msgs: List[MessageRecord] = []

        with self._task_lock:
            raw_cursor = self.store.get_meta("task_sync_cursor") or "0"
            cursor = int(raw_cursor) if raw_cursor.isdigit() else 0
            msgs = self.store.read_messages(since=cursor, channel="*", limit=500)
            if not msgs:
                return []

            max_seen = cursor
            progressed: List[TaskRecord] = []
            seen_ids: set[str] = set()

            for msg in msgs:
                if msg.seq > max_seen:
                    max_seen = msg.seq
                unquoted_text = _INLINE_CODE_RE.sub("", msg.text)
                if not _DONE_TAG_RE.search(unquoted_text):
                    continue

                if msg.sender == "coordinator":
                    coord_done_msgs.append(msg)

                tids = list(
                    dict.fromkeys(m.group(1).lower() for m in _TASK_TAG_RE.finditer(unquoted_text))
                )
                if not tids:
                    continue

                summary = " ".join(msg.text.strip().split())[:240]
                for tid in tids:
                    task = self.store.get_task(tid)
                    if task is None or task.status in ("done", "cancelled"):
                        continue

                    if task.verifier and msg.sender == task.assignee and task.verifier != task.assignee:
                        if task.status != "review" or task.result_seq != msg.seq:
                            self.store.update_task(
                                tid,
                                status="review",
                                result_seq=msg.seq,
                                result_summary=summary,
                            )
                        continue

                    if (not task.verifier and msg.sender in (task.assignee, "coordinator")) or (
                        task.verifier and msg.sender in (task.verifier, "coordinator")
                    ):
                        updated, unblocked = self.store.update_task(
                            tid,
                            status="done",
                            result_seq=msg.seq,
                            result_summary=summary,
                        )
                        completed_task_events.append(
                            {
                                "task": updated.to_dict(),
                                "newly_unblocked": [u.id for u in unblocked],
                                "result_seq": msg.seq,
                            }
                        )
                        for item in [updated, *unblocked]:
                            if item.id not in seen_ids:
                                seen_ids.add(item.id)
                                progressed.append(item)

            self.store.set_meta("task_sync_cursor", str(max_seen))

        for ev_payload in completed_task_events:
            fire_lifecycle_hooks(
                self.store,
                "on_task_done",
                ev_payload,
                repo_root=self.repo_root,
            )

        for c_msg in coord_done_msgs:
            if self.store.get_meta("last_on_done_hook_seq") != str(c_msg.seq):
                self.store.set_meta("last_on_done_hook_seq", str(c_msg.seq))
                fire_lifecycle_hooks(
                    self.store,
                    "on_done",
                    {"message": c_msg.to_dict()},
                    repo_root=self.repo_root,
                )

        return progressed

    def dispatch_ready_tasks(self) -> List[MessageRecord]:
        """Atomically claims pending assigned DAG tasks and posts their @assignee wakeup briefs."""
        if not hasattr(self.store, "claim_ready_tasks"):
            return []

        with self._task_lock:
            claimed = self.store.claim_ready_tasks()
            posted: List[MessageRecord] = []
            for task in claimed:
                dep_parts: List[str] = []
                for dep_id in (task.depends_on or []):
                    dep_task = self.store.get_task(dep_id)
                    if dep_task is not None and dep_task.result_seq is not None:
                        dep_parts.append(f"{dep_id} (#{dep_task.result_seq})")
                    else:
                        dep_parts.append(dep_id)
                upstream_line = f"Upstream ready: {', '.join(dep_parts)}" if dep_parts else ""
                handoff_peer = task.verifier if task.verifier else "coordinator"

                lines = [f"@{task.assignee} [task:{task.id}] {task.title}"]
                if task.description:
                    lines.append(task.description)
                if upstream_line:
                    lines.append(upstream_line)
                lines.append(
                    f"When complete, tag `{handoff_peer}` (prefix with `@`) and start with `[done] [task:{task.id}] <summary>`."
                )
                dispatch_text = "\n".join(lines)
                target_channel = task.channel or "main"
                try:
                    msg = self.store.post_message("coordinator", dispatch_text, channel=target_channel)
                except ValueError:
                    msg = self.store.post_message("coordinator", dispatch_text, channel="main")
                posted.append(msg)
            return posted

    def tick_once(self, wait: bool = True) -> int:
        self._prune_completed_futures()
        self.sync_tasks_from_board()
        self.dispatch_ready_tasks()
        tick_head_seq = self.store.head_seq()

        # Pass 1: Snapshot all runnable members and their unread batches up to tick_head_seq
        # BEFORE submitting any worker threads so newly posted handoffs belong to the next tick wave.
        to_dispatch: List[tuple[MemberRecord, List[MessageRecord]]] = []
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

            unread = [
                msg
                for msg in self.store.get_unread_for_worker(member.name)
                if msg.seq <= tick_head_seq
            ]
            if not unread:
                continue

            with self._lock:
                existing = self._active_futures.get(member.name)
                if existing is not None and not existing.done():
                    continue
                updated_member = self.store.update_member(member.name, status="working")
                to_dispatch.append((updated_member, unread))

        # Pass 2: Submit all snapshotted worker turns concurrently
        dispatched = 0
        if to_dispatch:
            executor = self._ensure_executor()
            for updated_member, unread in to_dispatch:
                with self._lock:
                    fut = executor.submit(self._execute_worker_turn, updated_member, unread)
                    self._active_futures[updated_member.name] = fut
                    dispatched += 1

        if dispatched == 0 and self.stall_timeout > 0:
            self.check_stall_once()

        if wait:
            with self._lock:
                pending = list(self._active_futures.values())
            if pending:
                concurrent.futures.wait(pending)
            self._prune_completed_futures()
            self.sync_tasks_from_board()
            self.dispatch_ready_tasks()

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


class CoordinatorSupervisor:
    """Non-blocking event-driven supervisor waking a headless Coordinator driver or desktop alerts."""

    def __init__(
        self,
        store: SwarmStore,
        repo_root: Optional[Union[str, Path]] = None,
        *,
        driver: Optional[str] = None,
        model: Optional[str] = None,
        notify: bool = False,
        poll_interval: float = 0.2,
    ) -> None:
        self.store: SwarmStore = store
        self.repo_root: Path = (
            Path(repo_root).expanduser().resolve()
            if repo_root is not None
            else _infer_repo_root(store.db_path)
        )
        self.driver: Optional[str] = driver.strip().lower() if driver and driver.strip() else None
        self.model: Optional[str] = model.strip() if model and model.strip() else None
        self.notify: bool = bool(notify)
        self.poll_interval: float = max(0.02, float(poll_interval))

    def _get_cursor(self) -> int:
        raw = self.store.get_meta("supervisor_cursor")
        if raw and raw.isdigit():
            return int(raw)
        return 0

    def _set_cursor(self, seq: int) -> None:
        self.store.set_meta("supervisor_cursor", str(max(0, int(seq))))

    def _is_swarm_done(self) -> bool:
        msgs = self.store.read_messages(since=0, channel="*", limit=1000)
        for msg in reversed(msgs):
            if msg.sender == "coordinator" and "[done]" in msg.text.lower():
                return True
        return False

    def _build_coordinator_context(self) -> str:
        title = self.store.get_title() or "Agent Swarm"
        members = self.store.list_members(include_killed=True)
        roster_lines = [f"Swarm Title: {title}", "Roster:"]
        for m in members:
            roster_lines.append(
                f"- @{m.name}: status={m.status}, driver={m.driver}, workspace={m.workspace_mode}, last_seen_seq={m.last_seen_seq}"
            )
        plan = self.store.get_plan()
        if plan:
            roster_lines.append(f"Plan Goal: {plan.get('goal', '')}")
        roster_lines.append(
            "As coordinator, inspect verified deliverables, merge worktrees if needed, "
            "or post `[done] <final summary>` when the entire swarm goal is complete."
        )
        return "\n".join(roster_lines)

    def step_once(self) -> Dict[str, Any]:
        cursor = self._get_cursor()
        unread = self.store.read_messages(
            since=cursor,
            channel="*",
            viewer="coordinator",
            mentions_only=True,
            limit=200,
        )
        if not unread:
            done = self._is_swarm_done()
            return {
                "ok": True,
                "triggered": False,
                "done": done,
                "cursor": cursor,
                "unread_count": 0,
                "output": "",
            }

        max_seq = unread[-1].seq
        notified = False
        if self.notify:
            title = self.store.get_title() or "Agent Swarm"
            latest = unread[-1]
            notified = send_desktop_notification(
                title=title,
                subtitle=f"@{latest.sender} (#{latest.seq})",
                message=latest.text[:180],
            )

        ok = True
        output = ""
        error: Optional[str] = None

        if self.driver:
            pre_head = self.store.head_seq()
            session_id = self.store.get_meta("supervisor_session_id") or None
            coord_member = MemberRecord(
                name="coordinator",
                status="working",
                mode="spawn",
                driver=self.driver,
                model=self.model,
                workspace_mode="inherit",
                workspace_path=str(self.repo_root),
                branch_name=None,
                brief="Coordinate swarm workers and post `[done] <summary>` when all deliverables are complete.",
                session_id=session_id,
                pid=None,
                channels=["main"],
                added_by="system",
                last_seen_seq=cursor,
                last_error=None,
                created_at="",
                updated_at="",
            )
            adapter = get_adapter(self.driver)
            pinned_memories = (
                self.store.list_memory(pinned_only=True, limit=50)
                if hasattr(self.store, "list_memory")
                else []
            )
            t0 = time.monotonic()
            res = adapter.run(
                coord_member,
                unread,
                store=self.store,
                repo_root=self.repo_root,
                warm_context=self._build_coordinator_context(),
                pinned_memories=pinned_memories,
            )
            duration_ms = max(0, int((time.monotonic() - t0) * 1000))
            if hasattr(self.store, "record_turn_telemetry"):
                self.store.record_turn_telemetry(
                    worker="coordinator",
                    driver=self.driver,
                    model=self.model,
                    ok=bool(res.ok),
                    interrupted=False,
                    quota_exhausted=bool(res.quota_exhausted),
                    duration_ms=duration_ms,
                    unread_count=len(unread),
                    output_chars=len(res.output or ""),
                    max_seq=max_seq,
                    error=res.error,
                )
            ok = res.ok
            output = res.output
            error = res.error
            if res.session_id:
                self.store.set_meta("supervisor_session_id", res.session_id)
            if res.ok:
                recent = self.store.read_messages(since=pre_head, channel="*", limit=500)
                coord_posted = any(m.sender == "coordinator" for m in recent)
                if not coord_posted and (res.output or "").strip():
                    self.store.post_message("coordinator", res.output.strip(), channel="main")

        self._set_cursor(max_seq)
        done = self._is_swarm_done()
        return {
            "ok": ok,
            "triggered": True,
            "done": done,
            "cursor": max_seq,
            "unread_count": len(unread),
            "notified": notified,
            "output": output,
            "error": error,
        }

    def run_until_done(
        self,
        timeout: float = 600.0,
        max_turns: int = 20,
    ) -> Dict[str, Any]:
        deadline = time.monotonic() + max(0.1, float(timeout))
        limit_turns = max(1, int(max_turns))
        turns = 0

        while True:
            step = self.step_once()
            if step.get("triggered"):
                turns += 1
            if step.get("done"):
                return {
                    "ok": bool(step.get("ok", True)),
                    "done": True,
                    "turns": turns,
                    "cursor": step.get("cursor", self._get_cursor()),
                    "reason": "completed",
                }
            if turns >= limit_turns:
                return {
                    "ok": True,
                    "done": False,
                    "turns": turns,
                    "cursor": step.get("cursor", self._get_cursor()),
                    "reason": "max_turns",
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {
                    "ok": True,
                    "done": False,
                    "turns": turns,
                    "cursor": step.get("cursor", self._get_cursor()),
                    "reason": "timeout",
                }
            wait_window = min(self.poll_interval, remaining)
            self.store.wait_for_messages(
                since=int(step.get("cursor", 0)),
                viewer="coordinator",
                mentions_only=True,
                timeout=wait_window,
                poll_interval=min(0.05, self.poll_interval),
            )


def _format_escaped_html_message(raw_text: str) -> str:
    """Strictly HTML-escapes message text first, then decorates safe alphanumeric swarm badges."""
    escaped = html.escape(raw_text or "", quote=True)
    escaped = re.sub(r"\[done\]", '<span class="badge badge-done">[done]</span>', escaped, flags=re.IGNORECASE)
    escaped = re.sub(r"\[error\]", '<span class="badge badge-err">[error]</span>', escaped, flags=re.IGNORECASE)
    escaped = re.sub(r"\[stall\]", '<span class="badge badge-warn">[stall]</span>', escaped, flags=re.IGNORECASE)
    escaped = re.sub(r"\[steer\]", '<span class="badge badge-steer">[steer]</span>', escaped, flags=re.IGNORECASE)
    escaped = re.sub(r"\[compact\]", '<span class="badge badge-neutral">[compact]</span>', escaped, flags=re.IGNORECASE)
    escaped = re.sub(
        r"\[quota(?:-failover)?\]",
        r'<span class="badge badge-warn">\g<0></span>',
        escaped,
        flags=re.IGNORECASE,
    )
    escaped = re.sub(
        r"\[task:([a-z0-9][a-z0-9_-]{0,31})\]",
        r'<span class="badge badge-task">[task:\1]</span>',
        escaped,
        flags=re.IGNORECASE,
    )
    escaped = re.sub(
        r"(?<![A-Za-z0-9_@])@([a-z0-9][a-z0-9_-]{0,23})(?![A-Za-z0-9_-])",
        r'<span class="mention">@\1</span>',
        escaped,
    )
    escaped = re.sub(
        r"(?<![A-Za-z0-9_#])#(\d+)\b",
        r'<a class="seq-link" href="#msg-\1">#\1</a>',
        escaped,
    )
    return escaped


def _render_markdown_report(snapshot: Dict[str, Any]) -> str:
    title = str(snapshot.get("title") or "Agent Swarm")
    telemetry = snapshot.get("telemetry") or {}
    members = snapshot.get("members") or []
    tasks_graph = snapshot.get("tasks") or {}
    tasks_list = tasks_graph.get("tasks") or []
    memory_list = snapshot.get("memory") or []
    timeline = snapshot.get("timeline") or []
    messages = snapshot.get("messages") or []
    plan = snapshot.get("plan")

    lines: List[str] = [
        f"# Swarm Run Report: {title}",
        "",
        f"- **Generated At**: `{snapshot.get('generated_at', '')}`",
        f"- **Head Seq**: `#{snapshot.get('head_seq', 0)}`",
        f"- **Messages**: `{len(messages)}`",
        f"- **Workers**: `{len(members)}`",
        f"- **Total Turns**: `{telemetry.get('total_turns', 0)}` "
        f"(ok: `{telemetry.get('ok_turns', 0)}`, failed: `{telemetry.get('failed_turns', 0)}`, "
        f"interrupted: `{telemetry.get('interrupted_turns', 0)}`, quota: `{telemetry.get('quota_events', 0)}`)",
        f"- **Avg Turn Latency**: `{float(telemetry.get('avg_duration_ms', 0.0)):.1f} ms`",
        "",
        "## Goal & Plan",
    ]
    if isinstance(plan, dict) and plan:
        if plan.get("goal"):
            lines.append(f"**Goal**: {plan['goal']}")
        threads = plan.get("threads") or []
        if threads:
            lines.append("")
            for th in threads:
                if isinstance(th, dict):
                    lines.append(f"- **{th.get('name') or th.get('id') or 'thread'}**: {th.get('goal') or th.get('summary') or ''}")
                else:
                    lines.append(f"- {th}")
    else:
        lines.append("_No structured plan recorded._")

    lines.extend(
        [
            "",
            "## Turn Telemetry by Worker",
            "| Worker | Turns | OK | Failed | Interrupted | Quota | Avg (ms) | Output Chars |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    by_worker = telemetry.get("by_worker") or {}
    if by_worker:
        for w_name, stats in sorted(by_worker.items()):
            lines.append(
                f"| `@{w_name}` | {stats.get('turns', stats.get('total_turns', 0))} | "
                f"{stats.get('ok_turns', 0)} | {stats.get('failed_turns', 0)} | "
                f"{stats.get('interrupted_turns', 0)} | {stats.get('quota_events', 0)} | "
                f"{float(stats.get('avg_duration_ms', 0.0)):.1f} | {stats.get('total_output_chars', stats.get('output_chars', 0))} |"
            )
    else:
        lines.append("| _(none)_ | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 |")

    lines.extend(
        [
            "",
            "## Swarm Roster",
            "| Name | Status | Mode | Driver | Model | Workspace | Last Seen Seq |",
            "| --- | --- | --- | --- | --- | --- | ---: |",
        ]
    )
    if members:
        for m in members:
            lines.append(
                f"| `@{m.get('name', '')}` | `{m.get('status', '')}` | `{m.get('mode', '')}` | "
                f"`{m.get('driver', '')}` | `{m.get('model') or '-'}` | `{m.get('workspace_mode', '')}` | "
                f"#{m.get('last_seen_seq', 0)} |"
            )
    else:
        lines.append("| _(empty)_ | - | - | - | - | - | #0 |")

    if tasks_list:
        lines.extend(
            [
                "",
                "## Task DAG Pipeline",
                "| Task ID | Status | Assignee | Verifier | Depends On | Result Seq | Title |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for t in tasks_list:
            deps = ", ".join(t.get("depends_on") or []) or "-"
            r_seq = f"#{t['result_seq']}" if t.get("result_seq") is not None else "-"
            lines.append(
                f"| `{t.get('id', '')}` | `{t.get('status', '')}` | `{t.get('assignee') or '-'}` | "
                f"`{t.get('verifier') or '-'}` | `{deps}` | {r_seq} | {t.get('title', '')} |"
            )

    lines.extend(
        [
            "",
            "## Shared Knowledge Memory",
            "| Namespace / Key | Version | Pinned | Author | Tags | Value |",
            "| --- | ---: | --- | --- | --- | --- |",
        ]
    )
    if memory_list:
        for mem in memory_list:
            ns_key = f"{mem.get('namespace', 'global')}/{mem.get('key', '')}".replace("|", "\\|")
            ver_i = int(mem.get("version") or 1)
            pin_label = "pinned" if mem.get("pinned") else "-"
            author_s = str(mem.get("author") or "coordinator").replace("|", "\\|")
            tags_s = ", ".join(str(tag) for tag in (mem.get("tags") or [])).replace("|", "\\|") or "-"
            val_s = " ".join(str(mem.get("value") or "").splitlines()).replace("|", "\\|")
            lines.append(
                f"| `{ns_key}` | v{ver_i} | {pin_label} | `@{author_s}` | {tags_s} | {val_s} |"
            )
    else:
        lines.append("| _(empty)_ | - | - | - | - | - |")

    if timeline:
        lines.extend(["", "## Visual & Artifact Timeline"])
        for item in timeline:
            cap = f" — {item['caption']}" if item.get("caption") else ""
            lines.append(
                f"- **#{item.get('seq')}** (`@{item.get('sender')}`, `{item.get('kind')}`): `{item.get('path')}`{cap}"
            )

    lines.extend(["", "## Chronological Board Transcript"])
    if messages:
        for msg in messages:
            lines.extend(
                [
                    "",
                    f"### #{msg.get('seq')} [#{msg.get('channel')}] @{msg.get('sender')} ({msg.get('created_at', '')})",
                    "",
                    str(msg.get("text") or ""),
                ]
            )
    else:
        lines.append("\n_No messages recorded._")

    return "\n".join(lines) + "\n"


def _render_html_report(snapshot: Dict[str, Any]) -> str:
    esc = lambda v: html.escape(str(v if v is not None else ""), quote=True)
    title_e = esc(snapshot.get("title") or "Agent Swarm")
    gen_e = esc(snapshot.get("generated_at") or "")
    head_seq = int(snapshot.get("head_seq") or 0)
    telemetry = snapshot.get("telemetry") or {}
    members = snapshot.get("members") or []
    channels = snapshot.get("channels") or []
    tasks_list = (snapshot.get("tasks") or {}).get("tasks") or []
    memory_list = snapshot.get("memory") or []
    timeline = snapshot.get("timeline") or []
    messages = snapshot.get("messages") or []
    plan = snapshot.get("plan")

    total_turns = int(telemetry.get("total_turns") or 0)
    ok_turns = int(telemetry.get("ok_turns") or 0)
    success_rate = f"{(100.0 * ok_turns / total_turns):.0f}%" if total_turns > 0 else "N/A"
    avg_ms = f"{float(telemetry.get('avg_duration_ms') or 0.0):.1f} ms"
    total_chars = int(telemetry.get("total_output_chars") or 0)
    intr_quota = f"{int(telemetry.get('interrupted_turns') or 0)} / {int(telemetry.get('quota_events') or 0)}"

    channel_buttons = ['<button class="ch-btn active" data-ch="*">All Channels</button>']
    seen_ch = set()
    for ch in channels:
        ch_name = str(ch.get("name") or "")
        if ch_name and ch_name not in seen_ch:
            seen_ch.add(ch_name)
            ch_e = esc(ch_name)
            channel_buttons.append(f'<button class="ch-btn" data-ch="{ch_e}">#{ch_e}</button>')

    roster_rows: List[str] = []
    for m in members:
        roster_rows.append(
            "<tr>"
            f"<td><code>@{esc(m.get('name'))}</code></td>"
            f"<td><span class=\"pill\">{esc(m.get('status'))}</span></td>"
            f"<td>{esc(m.get('mode'))}</td>"
            f"<td><code>{esc(m.get('driver'))}</code></td>"
            f"<td><code>{esc(m.get('model') or '-')}</code></td>"
            f"<td>{esc(m.get('workspace_mode'))}</td>"
            f"<td>#{int(m.get('last_seen_seq') or 0)}</td>"
            "</tr>"
        )
    roster_html = "".join(roster_rows) or '<tr><td colspan="7" class="muted">No members registered.</td></tr>'

    task_rows: List[str] = []
    for t in tasks_list:
        deps_e = esc(", ".join(t.get("depends_on") or []) or "-")
        rseq = f'<a class="seq-link" href="#msg-{int(t["result_seq"])}">#{int(t["result_seq"])}</a>' if t.get("result_seq") is not None else "-"
        task_rows.append(
            "<tr>"
            f"<td><code>{esc(t.get('id'))}</code></td>"
            f"<td><span class=\"pill\">{esc(t.get('status'))}</span></td>"
            f"<td><code>{esc(t.get('assignee') or '-')}</code></td>"
            f"<td><code>{esc(t.get('verifier') or '-')}</code></td>"
            f"<td><code>{deps_e}</code></td>"
            f"<td>{rseq}</td>"
            f"<td>{esc(t.get('title'))}</td>"
            "</tr>"
        )
    tasks_section = ""
    if task_rows:
        tasks_section = (
            '<section class="card"><h2>Task DAG Pipeline</h2>'
            '<div class="table-wrap"><table><thead><tr>'
            "<th>ID</th><th>Status</th><th>Assignee</th><th>Verifier</th><th>Depends On</th><th>Result</th><th>Title</th>"
            f"</tr></thead><tbody>{''.join(task_rows)}</tbody></table></div></section>"
        )

    memory_rows: List[str] = []
    for mem in memory_list:
        ns_e = esc(mem.get("namespace") or "global")
        key_e = esc(mem.get("key") or "")
        ver_i = int(mem.get("version") or 1)
        pin_html = (
            '<span class="badge badge-done">pinned</span>'
            if mem.get("pinned")
            else '<span class="muted">no</span>'
        )
        author_e = esc(mem.get("author") or "coordinator")
        tags_e = esc(", ".join(str(tag) for tag in (mem.get("tags") or [])) or "-")
        val_e = esc(mem.get("value") or "")
        memory_rows.append(
            "<tr>"
            f"<td><code>{ns_e}/{key_e}</code></td>"
            f"<td><span class=\"pill\">v{ver_i}</span></td>"
            f"<td>{pin_html}</td>"
            f"<td><code>@{author_e}</code></td>"
            f"<td>{tags_e}</td>"
            f"<td>{val_e}</td>"
            "</tr>"
        )
    memory_html = (
        "".join(memory_rows)
        or '<tr><td colspan="6" class="muted">No shared knowledge memory entries recorded.</td></tr>'
    )
    memory_section = (
        f'<section class="card"><h2>Shared Knowledge Memory ({len(memory_list)})</h2>'
        '<div class="table-wrap"><table><thead><tr>'
        "<th>Namespace / Key</th><th>Version</th><th>Pinned</th><th>Author</th><th>Tags</th><th>Value</th>"
        f"</tr></thead><tbody>{memory_html}</tbody></table></div></section>"
    )

    timeline_rows: List[str] = []
    for item in timeline:
        seq_i = int(item.get("seq") or 0)
        timeline_rows.append(
            "<li>"
            f'<a class="seq-link" href="#msg-{seq_i}">#{seq_i}</a> '
            f'<span class="pill">{esc(item.get("kind"))}</span> '
            f"<code>@{esc(item.get('sender'))}</code> — "
            f"<code>{esc(item.get('path'))}</code>"
            + (f" ({esc(item.get('caption'))})" if item.get("caption") else "")
            + "</li>"
        )
    timeline_section = (
        f'<section class="card"><h2>Visual &amp; Artifact Timeline</h2><ul>{"".join(timeline_rows)}</ul></section>'
        if timeline_rows
        else ""
    )

    plan_html = ""
    if isinstance(plan, dict) and plan.get("goal"):
        plan_html = f'<section class="card"><h2>Plan &amp; Goal</h2><p>{esc(plan.get("goal"))}</p></section>'

    msg_cards: List[str] = []
    for msg in messages:
        seq_i = int(msg.get("seq") or 0)
        ch_e = esc(msg.get("channel") or "main")
        sender_e = esc(msg.get("sender") or "unknown")
        ts_e = esc(msg.get("created_at") or "")
        body_html = _format_escaped_html_message(str(msg.get("text") or ""))
        msg_cards.append(
            f'<article class="msg-card" id="msg-{seq_i}" data-channel="{ch_e}">'
            '<header class="msg-head">'
            f'<a class="seq-chip" href="#msg-{seq_i}">#{seq_i}</a>'
            f'<span class="ch-chip">#{ch_e}</span>'
            f'<strong class="sender">@{sender_e}</strong>'
            f'<time class="ts">{ts_e}</time>'
            "</header>"
            f'<pre class="msg-body">{body_html}</pre>'
            "</article>"
        )
    messages_html = "".join(msg_cards) or '<p class="muted">No messages recorded.</p>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_e} — Agent Swarm Report</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f8fafc; --surface: #ffffff; --border: #e2e8f0; --text: #0f172a; --muted: #64748b;
  --accent: #2563eb; --accent-bg: #eff6ff; --done-bg: #dcfce7; --done-fg: #166534;
  --err-bg: #fee2e2; --err-fg: #991b1b; --warn-bg: #fef3c7; --warn-fg: #92400e;
  --task-bg: #ede9fe; --task-fg: #5b21b6;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0b1120; --surface: #111827; --border: #1f2937; --text: #f1f5f9; --muted: #94a3b8;
    --accent: #60a5fa; --accent-bg: #1e293b; --done-bg: #064e3b; --done-fg: #6ee7b7;
    --err-bg: #7f1d1d; --err-fg: #fca5a5; --warn-bg: #78350f; --warn-fg: #fcd34d;
    --task-bg: #3b0764; --task-fg: #d8b4fe;
  }}
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
.container {{ max-width: 1120px; margin: 0 auto; padding: 24px 16px 64px; }}
.hero {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 12px; margin-bottom: 20px; }}
.hero h1 {{ margin: 0; font-size: 1.55rem; }}
.muted {{ color: var(--muted); font-size: 0.88rem; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 20px; }}
.kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }}
.kpi .label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
.kpi .val {{ font-size: 1.35rem; font-weight: 700; margin-top: 4px; }}
.card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 18px; }}
.card h2 {{ margin: 0 0 12px; font-size: 1.08rem; }}
.table-wrap {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
th {{ color: var(--muted); font-weight: 600; }}
.pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; background: var(--accent-bg); color: var(--accent); font-size: 0.78rem; font-weight: 600; }}
.toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 14px; }}
.search-input {{ flex: 1 1 240px; padding: 8px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--text); font-size: 0.9rem; }}
.ch-btn {{ padding: 6px 12px; border: 1px solid var(--border); border-radius: 999px; background: var(--bg); color: var(--text); cursor: pointer; font-size: 0.82rem; }}
.ch-btn.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
.msg-card {{ border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; background: var(--bg); }}
.msg-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 0.84rem; margin-bottom: 6px; }}
.seq-chip, .seq-link {{ color: var(--accent); font-weight: 700; text-decoration: none; }}
.ch-chip {{ color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
.ts {{ color: var(--muted); margin-left: auto; font-size: 0.78rem; }}
.msg-body {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85rem; }}
.mention {{ background: var(--accent-bg); color: var(--accent); padding: 1px 5px; border-radius: 4px; font-weight: 600; }}
.badge {{ padding: 1px 6px; border-radius: 4px; font-weight: 700; font-size: 0.78rem; }}
.badge-done {{ background: var(--done-bg); color: var(--done-fg); }}
.badge-err {{ background: var(--err-bg); color: var(--err-fg); }}
.badge-warn, .badge-steer, .badge-neutral {{ background: var(--warn-bg); color: var(--warn-fg); }}
.badge-task {{ background: var(--task-bg); color: var(--task-fg); }}
</style>
</head>
<body>
<div class="container">
  <div class="hero">
    <h1>{title_e}</h1>
    <div class="muted">Generated {gen_e} &bull; Head #{head_seq} &bull; {len(messages)} messages</div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="label">Total Turns</div><div class="val">{total_turns}</div></div>
    <div class="kpi"><div class="label">Success Rate</div><div class="val">{success_rate}</div></div>
    <div class="kpi"><div class="label">Avg Turn Latency</div><div class="val">{avg_ms}</div></div>
    <div class="kpi"><div class="label">Output Volume</div><div class="val">{total_chars} chars</div></div>
    <div class="kpi"><div class="label">Interrupt / Quota</div><div class="val">{intr_quota}</div></div>
  </div>
  {plan_html}
  <section class="card">
    <h2>Swarm Roster ({len(members)})</h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Agent</th><th>Status</th><th>Mode</th><th>Driver</th><th>Model</th><th>Workspace</th><th>Last Seq</th></tr></thead>
        <tbody>{roster_html}</tbody>
      </table>
    </div>
  </section>
  {tasks_section}
  {memory_section}
  {timeline_section}
  <section class="card">
    <h2>Board Transcript ({len(messages)})</h2>
    <div class="toolbar">
      <input id="filterInput" class="search-input" type="search" placeholder="Filter messages by text, @agent, or [task:id]...">
      {"".join(channel_buttons)}
    </div>
    <div id="msgList">{messages_html}</div>
  </section>
</div>
<script>
(function() {{
  var activeCh = "*";
  var input = document.getElementById("filterInput");
  var btns = document.querySelectorAll(".ch-btn");
  var cards = document.querySelectorAll(".msg-card");
  function applyFilter() {{
    var q = (input && input.value ? input.value : "").toLowerCase();
    for (var i = 0; i < cards.length; i++) {{
      var c = cards[i];
      var chOk = (activeCh === "*" || c.getAttribute("data-channel") === activeCh);
      var txtOk = (!q || (c.textContent || "").toLowerCase().indexOf(q) !== -1);
      c.style.display = (chOk && txtOk) ? "" : "none";
    }}
  }}
  if (input) input.addEventListener("input", applyFilter);
  for (var j = 0; j < btns.length; j++) {{
    btns[j].addEventListener("click", function() {{
      for (var k = 0; k < btns.length; k++) btns[k].classList.remove("active");
      this.classList.add("active");
      activeCh = this.getAttribute("data-ch") || "*";
      applyFilter();
    }});
  }}
}})();
</script>
</body>
</html>
"""


def export_swarm_report(
    store: SwarmStore,
    fmt: str = "markdown",
    *,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Exports a self-contained Swarm run snapshot in 'markdown', 'json', or 'html' format."""
    raw_fmt = (fmt or "markdown").strip().lower()
    if raw_fmt == "md":
        normalized_fmt = "markdown"
    elif raw_fmt in ("markdown", "json", "html"):
        normalized_fmt = raw_fmt
    else:
        raise ValueError(
            f"Unsupported export format {fmt!r}; expected 'markdown', 'json', or 'html'."
        )

    tasks_graph = (
        store.build_task_graph()
        if hasattr(store, "build_task_graph")
        else {"tasks": [], "edges": [], "layers": [], "counts": {}}
    )
    timeline = (
        store.list_timeline_items()
        if hasattr(store, "list_timeline_items")
        else []
    )
    telemetry = (
        store.get_telemetry_summary(recent_limit=100)
        if hasattr(store, "get_telemetry_summary")
        else {
            "total_turns": 0,
            "ok_turns": 0,
            "failed_turns": 0,
            "interrupted_turns": 0,
            "quota_events": 0,
            "total_duration_ms": 0,
            "avg_duration_ms": 0.0,
            "total_output_chars": 0,
            "by_worker": {},
            "by_driver": {},
            "recent_turns": [],
        }
    )

    memory_entries = (
        [m.to_dict() for m in store.list_memory(limit=500)]
        if hasattr(store, "list_memory")
        else []
    )

    snapshot: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "title": store.get_title() or "Agent Swarm",
        "db_path": str(store.db_path),
        "head_seq": store.head_seq(),
        "plan": store.get_plan(),
        "members": [m.to_dict() for m in store.list_members(include_killed=True)],
        "channels": [c.to_dict() for c in store.list_channels(include_archived=True)],
        "tasks": tasks_graph,
        "memory": memory_entries,
        "timeline": timeline,
        "telemetry": telemetry,
        "messages": [m.to_dict() for m in store.read_messages(since=0, channel="*", limit=10000)],
    }

    if normalized_fmt == "json":
        content = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
    elif normalized_fmt == "markdown":
        content = _render_markdown_report(snapshot)
    else:
        content = _render_html_report(snapshot)

    resolved_path: Optional[str] = None
    if output_path is not None and str(output_path).strip():
        out_p = Path(output_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(content, encoding="utf-8")
        resolved_path = str(out_p)

    return {
        "ok": True,
        "format": normalized_fmt,
        "path": resolved_path,
        "bytes": len(content.encode("utf-8")),
        "content": content,
    }


def ensure_runner_daemon(
    db_path: Union[str, Path],
    repo_root: Optional[Union[str, Path]] = None,
) -> int:
    resolved_db = resolve_db_path(db_path, workspace=repo_root)
    store = SwarmStore(resolved_db)
    try:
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
            daemon_pid = proc.pid
            # Transfer ownership of detached daemon PID so Popen.__del__ does not emit ResourceWarning
            proc.returncode = 0

        store.set_meta("runner_pid", str(daemon_pid))
        return daemon_pid
    finally:
        if hasattr(store, "close"):
            store.close()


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

    try:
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
            if store.get_meta("runner_pid") == my_pid:
                store.set_meta("runner_pid", "")
        return 0
    finally:
        runner.stop(wait=True)
        if hasattr(store, "close"):
            store.close()


if __name__ == "__main__":
    raise SystemExit(main())
