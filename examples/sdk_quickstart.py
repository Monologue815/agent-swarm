from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import List, Optional
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_swarm import (
    PythonWorkerContext,
    SwarmClient,
    clear_python_workers,
    resolve_db_path,
)

_TASK_TAG_RE = re.compile(r"\[task:([a-z0-9][a-z0-9_-]{0,31})\]")


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.03) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def run_sdk_quickstart(target_dir: Optional[Path] = None) -> int:
    created_temp = target_dir is None
    demo_dir = (
        Path(target_dir).resolve()
        if target_dir is not None
        else Path(f"/tmp/agent_swarm_sdk_quickstart_{os.getpid()}").resolve()
    )
    demo_dir.mkdir(parents=True, exist_ok=True)

    prev_registry = os.environ.get("SWARM_REGISTRY")
    os.environ["SWARM_REGISTRY"] = str(demo_dir / "registry.json")
    db_path = resolve_db_path(workspace=demo_dir)

    def analyzer_worker(ctx: PythonWorkerContext) -> None:
        latest_text = ctx.unread[-1].text if ctx.unread else ""
        tag_match = _TASK_TAG_RE.search(latest_text)
        task_tag = f"[task:{tag_match.group(1)}] " if tag_match else ""

        metrics = {
            "engine": "agent-swarm",
            "version": "1.1.0",
            "zero_deps": True,
            "transports": ["sqlite-local", "stdio-mcp", "streamable-http-mcp"],
        }
        report_path = ctx.workspace_path / "analysis_report.json"
        report_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        ctx.post(
            f"@coordinator [done] {task_tag}Generated analysis_report.json "
            f"(zero_deps={metrics['zero_deps']}, transports={len(metrics['transports'])})"
        )

    def reviewer_worker(ctx: PythonWorkerContext) -> str:
        latest_text = ctx.unread[-1].text if ctx.unread else ""
        tag_match = _TASK_TAG_RE.search(latest_text)
        task_tag = f"[task:{tag_match.group(1)}] " if tag_match else ""

        report_path = ctx.workspace_path / "analysis_report.json"
        payload = json.loads(report_path.read_text(encoding="utf-8"))
        assert payload["zero_deps"] is True
        # Returning a string lets SwarmRunner auto-post the reply on the worker's channel
        return (
            f"@coordinator [done] {task_tag}Verified analysis_report.json in-process: "
            f"zero_deps={payload['zero_deps']} across {len(payload['transports'])} transports."
        )

    try:
        t0 = time.monotonic()
        with SwarmClient(
            db_path=db_path,
            repo_root=demo_dir,
            embedded_runner=True,
            auto_daemon=False,
            auto_web=False,
        ) as client:
            client.set_title("Agent Swarm v1.1.0 — Python SDK & Callable Workers")
            client.create_channel("sdk", topic="In-process Python callable DAG pipeline")

            # 1. Register two in-process Python callable workers (`driver="python"`)
            client.register_callable_worker(
                "analyzer",
                analyzer_worker,
                channels=["sdk"],
                owned_paths=["analysis_report.json"],
            )
            client.register_callable_worker(
                "reviewer",
                reviewer_worker,
                channels=["sdk"],
            )

            # 2. Schedule a 2-stage Task DAG (`t-analyze` -> `t-review`)
            client.create_task(
                "Analyze architecture metrics into analysis_report.json",
                task_id="t-analyze",
                assignee="analyzer",
                channel="sdk",
            )
            client.create_task(
                "Audit analysis_report.json and sign off release",
                task_id="t-review",
                assignee="reviewer",
                channel="sdk",
                depends_on=["t-analyze"],
            )

            def _dag_done() -> bool:
                graph = client.task_graph()
                tasks = {t["id"]: t for t in graph.get("tasks", [])}
                return (
                    tasks.get("t-analyze", {}).get("status") == "done"
                    and tasks.get("t-review", {}).get("status") == "done"
                )

            if not _wait_until(_dag_done, timeout=10.0):
                raise RuntimeError(f"SDK DAG timed out: {client.task_graph()}")

            elapsed_ms = int((time.monotonic() - t0) * 1000)

            # 3. Query FTS5 full-text search & telemetry through SwarmClient
            search_res = client.search("zero_deps")
            hits = search_res.get("results", search_res) if isinstance(search_res, dict) else search_res
            if not hits:
                raise RuntimeError(f"Expected client.search('zero_deps') hits, got: {search_res}")

            stats = client.stats()
            if int(stats.get("total_turns", 0)) < 2:
                raise RuntimeError(f"Expected >=2 callable turns in stats, got: {stats}")

            graph = client.task_graph()
            messages = client.read(since=0, channel="*")
            msg_list = messages.get("messages", messages) if isinstance(messages, dict) else messages

            print("=" * 74)
            print("AGENT SWARM v1.1.0 — PYTHON SDK (`SwarmClient`) QUICKSTART")
            print("=" * 74)
            for layer_idx, layer_ids in enumerate(graph.get("layers", [])):
                print(f"  DAG Layer {layer_idx}: {', '.join(layer_ids)} -> done")
            print(f"  FTS5 Search ('zero_deps') : {len(hits)} hit(s)")
            print(f"  In-Process Python Turns   : {stats['total_turns']} turns ({stats['ok_turns']} OK)")
            print("\nBoard Transcript:")
            for m in msg_list:
                seq = m["seq"] if isinstance(m, dict) else m.seq
                ch = m["channel"] if isinstance(m, dict) else m.channel
                sender = m["sender"] if isinstance(m, dict) else m.sender
                txt = m["text"] if isinstance(m, dict) else m.text
                print(f"  #{seq:<2} [{ch}] {sender:<12}: {' '.join(str(txt).splitlines())}")
            print("=" * 74)
            print(f"SDK quickstart completed cleanly in {elapsed_ms}ms (0 errors).")

        return 0
    finally:
        clear_python_workers()
        if prev_registry is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = prev_registry
        if created_temp:
            shutil.rmtree(demo_dir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Agent Swarm v1.1.0 Python SDK & in-process callable worker quickstart."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Optional workspace directory (defaults to temporary /tmp/agent_swarm_sdk_quickstart_<pid>).",
    )
    args = parser.parse_args(argv)
    return run_sdk_quickstart(target_dir=args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
