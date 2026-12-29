from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_swarm.mcp_server import MCPServer
from agent_swarm.protocol import (
    MessageRecord,
    audit_owned_paths,
    dump_swarm_config_toml,
    parse_swarm_config_text,
    resolve_db_path,
)
from agent_swarm.runner import (
    SwarmRunner,
    discover_swarms,
    export_swarm_report,
    read_worker_log,
    run_environment_diagnostics,
)
from agent_swarm.store import SwarmStore
from agent_swarm.tools import SwarmToolHandler
from agent_swarm.tui import render_tui_snapshot
from agent_swarm.web_server import SwarmWebServer
from agent_swarm.workspaces import WorkspaceManager

_TASK_TAG_RE = re.compile(r"\[task:([a-z0-9][a-z0-9_-]{0,31})\]")


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _write_demo_svg(svg_path: Path) -> Path:
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_content = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="440" height="96" viewBox="0 0 440 96">\n'
        '  <rect width="440" height="96" rx="12" fill="#0f172a"/>\n'
        '  <circle cx="34" cy="48" r="10" fill="#10b981"/>\n'
        '  <text x="58" y="43" fill="#f8fafc" font-family="monospace" font-size="15" font-weight="bold">'
        "agent-swarm v1.5.0</text>\n"
        '  <text x="58" y="66" fill="#94a3b8" font-family="sans-serif" font-size="12">'
        "Memory Vault • HTTP /mcp • Guardrails • Checkpoints</text>\n"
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
        cursor = start_seq
        trigger: Optional[MessageRecord] = None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            woken = store.wait_for_messages(
                since=cursor,
                viewer="reviewer",
                mentions_only=True,
                timeout=2.0,
                poll_interval=0.05,
            )
            if not woken:
                continue
            cursor = woken[-1].seq
            for msg in woken:
                if msg.sender == "backend":
                    trigger = msg
                    break
            if trigger is not None:
                break

        if trigger is None:
            errors.append("External reviewer timed out waiting for @backend handoff.")
            return

        store.update_member("reviewer", status="working", last_seen_seq=trigger.seq)

        tag_match = _TASK_TAG_RE.search(trigger.text)
        task_tag = f"[task:{tag_match.group(1)}] " if tag_match else ""

        checked_files: List[str] = []
        if (workspace / "src/service.py").exists():
            checked_files.append("src/service.py")
        artifact_note = ", ".join(checked_files) if checked_files else "service artifact"

        svg_badge = _write_demo_svg(workspace / "assets" / "qa_status_badge.svg")
        reply = store.post_message(
            "reviewer",
            (
                f"@coordinator [done] {task_tag}External terminal audit passed for #{trigger.seq} "
                f"(verified {artifact_note}); unblocking downstream docs stage.\n"
                f"Screenshot: {svg_badge} | Stage-1 QA verified status badge"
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

    # Isolate demo registry inside demo_dir so temp runs never pollute user ~/.agent-swarm/registry.json
    prev_registry = os.environ.get("SWARM_REGISTRY")
    demo_registry = demo_dir / "registry.json"
    os.environ["SWARM_REGISTRY"] = str(demo_registry)

    db_path = resolve_db_path(workspace=demo_dir)
    store: Optional[SwarmStore] = None
    runner: Optional[SwarmRunner] = None
    web_server: Optional[SwarmWebServer] = None
    web_url = "(web server unavailable in restricted socket environment)"

    try:
        store = SwarmStore(db_path)

        # 1. Set Swarm Title & Structured Plan Overview
        store.set_title("Agent Swarm v1.5.0 Live Demo — Shared Memory Vault, Hooks & Guardrails")
        plan = {
            "goal": {
                "title": "Secure Multi-Transport Swarm, Pinned Memory Vault & Guardrailed DAG",
                "line": (
                    "Demonstrate v1.5.0 versioned shared memory & pinned prompt injection, Streamable HTTP MCP, "
                    "Multi-Swarm Hub discovery, HMAC Bearer auth, file-scope guardrails, TUI, and Task DAG."
                ),
            },
            "threads": [
                {
                    "name": "Stage 1 — Core API (#core)",
                    "summary": "Task t-api: guardrailed @backend author + external @reviewer sign-off",
                    "workers": ["backend", "reviewer"],
                },
                {
                    "name": "Stage 2 — Release Docs (#main, depends on t-api)",
                    "summary": "Task t-docs: auto-unblocks onto @docs -> @verifier once t-api is done",
                    "workers": ["docs", "verifier"],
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

        # 3. Start Live Local Web Dashboard (+ Streamable HTTP `/mcp` endpoint!)
        try:
            web_server = SwarmWebServer(store, host="127.0.0.1", port=0)
            web_url = web_server.start_in_thread()
        except OSError as exc:
            web_server = None
            web_url = f"(localhost bind skipped: {exc})"

        mcp_url = f"{web_url}/mcp" if web_server is not None else "(embedded MCP dispatcher)"
        print("=" * 76)
        print("AGENT SWARM v1.5.0 — END-TO-END LIVE DEMO")
        print("=" * 76)
        print(f"Title            : {store.get_title()}")
        print(f"Demo Workspace   : {demo_dir}")
        print(f"SQLite WAL Board : {db_path}")
        print(f"Live Web UI      : {web_url}")
        print(f"HTTP MCP Endpoint: {mcp_url}")
        print("-" * 76)

        # 4. Register Roster & Enforced File-Scope / Verification Guardrails
        store.add_member(
            "backend",
            brief="Core service author on #core",
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["core"],
            post_brief=False,
        )
        backend_verify_cmd = (
            f'"{sys.executable}" -c "import pathlib, sys; '
            "sys.exit(0 if pathlib.Path('src/service.py').is_file() else 1)\""
        )
        backend_policy = store.set_member_policy(
            "backend",
            owned_paths=["src/**", "service.py", "artifacts/**", "!tests/**"],
            verify_cmd=backend_verify_cmd,
        )
        store.add_member(
            "docs",
            brief="Documentation author on #main",
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["main"],
            post_brief=False,
        )
        store.set_member_policy("docs", owned_paths=["RELEASE_NOTES.md", "docs/**"])
        store.add_member(
            "verifier",
            brief="Independent QA verifier",
            mode="spawn",
            driver="mock",
            workspace_mode="inherit",
            workspace_path=str(demo_dir),
            channels=["main", "core"],
            post_brief=False,
        )
        store.set_member_policy("verifier", owned_paths=["tests/**"])

        store.join_member(
            "reviewer",
            driver="external",
            workspace_path=str(demo_dir),
            channels=["core", "main"],
            brief="External interactive terminal joined the board.",
        )
        reviewer_start_seq = store.head_seq()

        # 5. Seed v1.5.0 Pinned Architectural Memory (v1 -> v2) + Lifecycle Hook + 2-Stage Task DAG
        mem_v1 = store.set_memory(
            "api.convention",
            "Return JSON {ok: bool} with UTC ISO-8601 timestamps",
            namespace="global",
            author="coordinator",
            tags=["arch", "api"],
            pinned=True,
        )
        if mem_v1.version != 1 or not mem_v1.pinned:
            raise RuntimeError(f"Expected initial pinned memory v1, got: {mem_v1}")
        store.set_memory(
            "api.convention",
            "Return JSON {ok: bool, version: '1.5.0'} with UTC ISO-8601 timestamps",
            namespace="global",
            author="coordinator",
        )
        mem_got = store.get_memory("api.convention", namespace="global")
        if mem_got is None or mem_got.version != 2 or not mem_got.pinned:
            raise RuntimeError(f"Expected versioned pinned memory v2, got: {mem_got}")
        mem_hits = store.search_memory("ISO-8601", namespace="global")
        if not mem_hits or mem_hits[0].key != "api.convention":
            raise RuntimeError(f"Expected search_memory('ISO-8601') hit, got: {mem_hits}")

        dag_hook = store.add_hook(
            hook_id="dag-audit",
            events=["on_task_done"],
            kind="command",
            target="true",
            timeout_sec=5.0,
        )
        t1 = store.create_task(
            task_id="t-api",
            title="Implement core service health module",
            description="write:src/service.py:SERVICE_STATUS = 'healthy'\\n",
            assignee="backend",
            verifier="reviewer",
            channel="core",
        )
        t2 = store.create_task(
            task_id="t-docs",
            title="Generate verified release notes after t-api completes",
            description="write:RELEASE_NOTES.md:# Agent Swarm Demo v1.5.0\\n",
            assignee="docs",
            verifier="verifier",
            channel="main",
            depends_on=["t-api"],
        )
        if t1.status != "pending" or t2.status != "blocked":
            raise RuntimeError(
                f"Expected initial DAG statuses (pending, blocked), got ({t1.status}, {t2.status})"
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

        # 6. Start SwarmRunner — auto-dispatches DAG stages, injects guardrails, records telemetry
        runner = SwarmRunner(
            store,
            repo_root=demo_dir,
            max_workers=4,
            poll_interval=0.05,
        )
        runner.start_in_thread()

        reviewer_done.wait(timeout=12.0)
        if reviewer_errors:
            raise RuntimeError("; ".join(reviewer_errors))

        dag_completed = _wait_until(
            lambda: (
                store.get_task("t-api") is not None
                and store.get_task("t-api").status == "done"
                and store.get_task("t-docs") is not None
                and store.get_task("t-docs").status == "done"
                and store.get_member("backend") is not None
                and store.get_member("backend").status == "waiting"
                and store.get_member("docs") is not None
                and store.get_member("docs").status == "waiting"
                and store.get_member("verifier") is not None
                and store.get_member("verifier").status == "waiting"
            ),
            timeout=12.0,
        )
        if not dag_completed:
            raise RuntimeError(
                f"Timed out waiting for 2-stage DAG completion: {[t.to_dict() for t in store.list_tasks()]}"
            )

        for expected_rel in ("src/service.py", "RELEASE_NOTES.md", "assets/qa_status_badge.svg"):
            if not (demo_dir / expected_rel).exists():
                raise RuntimeError(f"Expected demo artifact {expected_rel} was not created.")

        # 7. Verify Guardrails, Verification Gate, Bearer Auth, Multi-Swarm Hub & JSON-RPC MCP Batch
        clean_audit = audit_owned_paths(["src/service.py", "artifacts/spec.md"], backend_policy["owned_paths"])
        blocked_audit = audit_owned_paths(["tests/rogue_edit.py"], backend_policy["owned_paths"])
        if not (clean_audit.get("enforced") and clean_audit.get("ok") and not clean_audit.get("violations")):
            raise RuntimeError(f"Expected clean scope audit for backend, got: {clean_audit}")
        if blocked_audit.get("ok") or "tests/rogue_edit.py" not in blocked_audit.get("violations", []):
            raise RuntimeError(f"Expected scope violation for !tests/** exclusion, got: {blocked_audit}")

        collisions = store.check_scope_collisions()
        if collisions:
            raise RuntimeError(f"Expected disjoint worker policies with 0 collisions, got: {collisions}")

        wm = WorkspaceManager(demo_dir)
        verify_gate = wm.run_verification_gate(demo_dir, backend_policy["verify_cmd"], timeout=15.0)
        if not verify_gate.get("ok"):
            raise RuntimeError(f"Expected backend pre-merge verify_cmd gate to pass, got: {verify_gate}")

        # v0.9.0: Constant-time Bearer Token Auth + Multi-Swarm Hub + Transport-Agnostic MCP Batch
        auth_token = store.ensure_auth_token()
        store.set_auth_enabled(True)
        if not (
            store.is_auth_enabled()
            and store.verify_auth_token(auth_token)
            and not store.verify_auth_token("invalid-token")
        ):
            raise RuntimeError("Bearer token verification self-check failed.")
        # Leave auth disabled if user passed --keep-web so interactive browsing requires zero manual paste
        if keep_web:
            store.set_auth_enabled(False)

        mcp_engine = MCPServer(
            SwarmToolHandler(
                store,
                repo_root=demo_dir,
                caller="coordinator",
                auto_daemon=False,
                auto_web=False,
            )
        )
        batch_resp = mcp_engine.dispatch_jsonrpc_payload(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}},
            ]
        )
        if not isinstance(batch_resp, list) or len(batch_resp) != 2:
            raise RuntimeError(f"Expected 2 batch JSON-RPC responses, got: {batch_resp}")
        mcp_tools_count = len(batch_resp[0].get("result", {}).get("tools", []))
        mcp_resources_count = len(batch_resp[1].get("result", {}).get("resources", []))
        if mcp_tools_count != 4 or mcp_resources_count < 9:
            raise RuntimeError(
                f"Unexpected MCP inventory: {mcp_tools_count} tools, {mcp_resources_count} resources"
            )

        discovered = discover_swarms(registry_path=demo_registry)
        if not any(Path(item["db_path"]).resolve() == db_path.resolve() for item in discovered):
            raise RuntimeError(f"Expected active demo swarm in discover_swarms(), got: {discovered}")

        t_docs_final = store.get_task("t-docs")
        assert t_docs_final is not None and t_docs_final.result_seq is not None
        store.post_message(
            "coordinator",
            f"[done] Guardrailed 2-stage DAG (t-api -> t-docs) completed through #{t_docs_final.result_seq}.",
            channel="main",
        )

        # v1.2.0: Online SQLite Backup Checkpoint Snapshot
        cp_manifest = store.create_checkpoint(label="post-dag-verified")
        checkpoints = store.list_checkpoints()
        if len(checkpoints) != 1 or checkpoints[0].get("id") != cp_manifest.get("id"):
            raise RuntimeError(f"Expected 1 checkpoint matching {cp_manifest}, got: {checkpoints}")

        # v1.3.0: Verify Lifecycle Hook Deliveries Fired on Both Completed DAG Tasks
        hook_deliveries = store.list_hook_deliveries(hook_id=dag_hook.id)
        if len(hook_deliveries) < 2 or not all(d.get("ok") for d in hook_deliveries):
            raise RuntimeError(
                f"Expected >=2 successful on_task_done hook deliveries, got: {hook_deliveries}"
            )

        # 8. Render Terminal TUI Snapshot, Task DAG, Guardrails, v0.9.0 Hub/MCP/Auth, & Observability
        tui_frame = render_tui_snapshot(
            store,
            selected_worker="backend",
            width=100,
            height=26,
            repo_root=demo_dir,
        )
        if "backend" not in tui_frame or "reviewer" not in tui_frame:
            raise RuntimeError(f"Expected roster members in TUI snapshot:\n{tui_frame}")
        print("\nTERMINAL TUI CONSOLE SNAPSHOT (render_tui_snapshot 100x26):")
        print(tui_frame)

        dag_graph = store.build_task_graph()
        print("\nTASK DAG PIPELINE (build_task_graph — auto-unblocked & completed):")
        task_map = {t["id"]: t for t in dag_graph.get("tasks", [])}
        for layer_idx, layer_ids in enumerate(dag_graph.get("layers", [])):
            parts: List[str] = []
            for tid in layer_ids:
                info = task_map[tid]
                deps = f" depends_on={info['depends_on']}" if info.get("depends_on") else ""
                parts.append(
                    f"{tid} [{info['status']}] @{info['assignee']}->@{info['verifier']} "
                    f"(result #{info['result_seq']}){deps}"
                )
            print(f"  Layer {layer_idx}: " + "; ".join(parts))

        print(
            f"\nSHARED MEMORY VAULT, GUARDRAILS, HTTP MCP & HOOKS (v0.8.0–v1.5.0):\n"
            f"  Shared Memory Vault  : {mem_got.namespace}/{mem_got.key} (v1 -> v{mem_got.version}, "
            f"pinned={mem_got.pinned}, tags={list(mem_got.tags)})\n"
            f"  Scope & Verify Gate  : ok={clean_audit['ok']} & rc={verify_gate['returncode']} "
            f"(0 collisions across {len(store.list_members(include_killed=False))} members)\n"
            f"  MCP JSON-RPC Engine  : {mcp_tools_count} tools + {mcp_resources_count} resources "
            f"(stdio & Streamable HTTP {mcp_url})\n"
            f"  HMAC Bearer Auth     : verified 256-bit token ({auth_token[:6]}...{auth_token[-4:]})\n"
            f"  Multi-Swarm Hub      : {len(discovered)} registered workspace swarm(s) discovered\n"
            f"  Online Checkpoint    : {cp_manifest['id']} (label={cp_manifest['label']!r}, "
            f"head=#{cp_manifest['head_seq']}, total={len(checkpoints)})\n"
            f"  Lifecycle Hooks      : {len(hook_deliveries)} 'on_task_done' deliveries OK (hook={dag_hook.id})"
        )

        channels = store.list_channels(include_archived=False)
        active_members = store.list_members(include_killed=False)
        all_messages = store.read_messages(since=0, channel="*", limit=500)

        t_api_final = store.get_task("t-api")
        assert t_api_final is not None and t_api_final.result_seq is not None
        target_seqs = sorted({t_api_final.result_seq, t_docs_final.result_seq})
        point_msgs = store.read_messages(seqs=target_seqs)
        if [m.seq for m in point_msgs] != target_seqs:
            raise RuntimeError(
                f"Expected exact point-read seqs {target_seqs}, got {[m.seq for m in point_msgs]}"
            )

        search_hits = store.search_messages("SERVICE_STATUS", include_artifacts=True)
        if not search_hits:
            raise RuntimeError("Expected search_messages('SERVICE_STATUS') to return hits.")

        telemetry = store.get_telemetry_summary()
        if int(telemetry.get("total_turns", 0)) < 3:
            raise RuntimeError(f"Expected >=3 recorded worker turns in telemetry, got: {telemetry}")

        report_file = demo_dir / "reports" / "swarm-report.html"
        exported = export_swarm_report(store, fmt="html", output_path=report_file)
        if not exported.get("ok") or not report_file.is_file() or "<html" not in exported.get("content", "").lower():
            raise RuntimeError(f"HTML report export failed: {exported}")

        timeline_items = store.list_timeline_items()
        if not timeline_items or not any(item.get("kind") == "screenshot" for item in timeline_items):
            raise RuntimeError(f"Expected screenshot item in timeline, got: {timeline_items}")

        backend_log = read_worker_log(db_path, "backend", tail_lines=20)
        if not backend_log.get("exists") or not str(backend_log.get("content", "")).strip():
            raise RuntimeError(f"Expected captured turn log for 'backend', got: {backend_log}")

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
                    "owned_paths": store.get_member_policy(m.name).get("owned_paths", []),
                    "verify_cmd": store.get_member_policy(m.name).get("verify_cmd", ""),
                }
                for m in active_members
                if m.mode == "spawn"
            ],
            "tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "description": t.description,
                    "assignee": t.assignee,
                    "verifier": t.verifier,
                    "channel": t.channel,
                    "depends_on": list(t.depends_on),
                }
                for t in store.list_tasks()
            ],
            "memory": [
                {
                    "namespace": m.namespace,
                    "key": m.key,
                    "value": m.value,
                    "tags": list(m.tags),
                    "pinned": m.pinned,
                }
                for m in store.list_memory()
            ],
        }
        toml_snapshot = dump_swarm_config_toml(export_cfg)
        parsed_roundtrip = parse_swarm_config_text(toml_snapshot)
        if len(parsed_roundtrip.get("tasks", [])) != 2 or len(parsed_roundtrip.get("memory", [])) != 1:
            raise RuntimeError(
                f"Expected 2 [[tasks]] and 1 [[memory]] in swarm.toml round-trip, got: {parsed_roundtrip}"
            )

        diag = run_environment_diagnostics(
            store=store,
            repo_root=demo_dir,
            repair=False,
            home_dir=demo_dir,
        )
        if not diag.get("ok") or not diag.get("store_health", {}).get("ok"):
            raise RuntimeError(f"Environment diagnostics reported error: {diag}")

        print("=" * 76)
        print(
            f"Demo completed cleanly ({len(all_messages)} messages, 2/2 DAG tasks done, "
            f"memory {mem_got.key}@v{mem_got.version}, {len(hook_deliveries)} hook deliveries, "
            f"checkpoint {cp_manifest['id']}, HTTP MCP & TUI verified, 0 errors)."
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
        if store is not None and hasattr(store, "close"):
            store.close()
        if prev_registry is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = prev_registry
        if created_temp and not keep_web:
            shutil.rmtree(demo_dir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a self-contained Agent Swarm v1.5.0 showcase (Memory Vault, HTTP MCP, Hub, Bearer auth, guardrails, TUI)."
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
