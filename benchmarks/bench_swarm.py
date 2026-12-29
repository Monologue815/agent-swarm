from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_swarm.runner import SwarmRunner
from agent_swarm.store import SwarmStore


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.015) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _run_parallel_dag_benchmark(worker_count: int = 4) -> Dict[str, Any]:
    prev_registry = os.environ.get("SWARM_REGISTRY")
    tmpdir = tempfile.TemporaryDirectory(prefix="agent_swarm_dag_bench_")
    bench_root = Path(tmpdir.name).resolve()
    os.environ["SWARM_REGISTRY"] = str(bench_root / "registry.json")

    store: Optional[SwarmStore] = None
    runner: Optional[SwarmRunner] = None
    try:
        db_path = bench_root / ".swarm" / "swarm.db"
        store = SwarmStore(db_path)
        store.set_title("Parallel DAG Throughput Benchmark")

        branch_ids: List[str] = []
        for idx in range(1, worker_count + 1):
            w_name = f"worker-{idx}"
            store.add_member(
                w_name,
                brief=f"Benchmark worker {idx}",
                mode="spawn",
                driver="mock",
                workspace_mode="inherit",
                workspace_path=str(bench_root),
                post_brief=False,
            )
            branch_ids.append(f"t-branch-{idx}")

        # 6-task fan-out / fan-in diamond: t-root -> 4 parallel branches -> t-sink
        store.create_task(
            task_id="t-root",
            title="Seed shared benchmark state",
            assignee="worker-1",
        )
        for idx, tid in enumerate(branch_ids, start=1):
            store.create_task(
                task_id=tid,
                title=f"Parallel slice {idx}",
                assignee=f"worker-{idx}",
                depends_on=["t-root"],
            )
        store.create_task(
            task_id="t-sink",
            title="Aggregate parallel slices",
            assignee="worker-1",
            depends_on=branch_ids,
        )
        all_task_ids = ["t-root", *branch_ids, "t-sink"]

        t0 = time.perf_counter()
        runner = SwarmRunner(
            store,
            repo_root=bench_root,
            max_workers=worker_count,
            poll_interval=0.015,
        )
        runner.start_in_thread()

        finished = _wait_until(
            lambda: all(
                store.get_task(tid) is not None and store.get_task(tid).status == "done"
                for tid in all_task_ids
            )
            and all(m.status == "waiting" for m in store.list_members(include_killed=False)),
            timeout=10.0,
            interval=0.01,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if not finished:
            raise RuntimeError(
                f"Parallel DAG benchmark timed out: {[t.to_dict() for t in store.list_tasks()]}"
            )

        total_tasks = len(all_task_ids)
        tasks_per_sec = (total_tasks / (elapsed_ms / 1000.0)) if elapsed_ms > 0 else 0.0
        return {
            "dag_workers": worker_count,
            "dag_tasks": total_tasks,
            "dag_elapsed_ms": round(elapsed_ms, 2),
            "dag_tasks_per_sec": round(tasks_per_sec, 1),
        }
    finally:
        if runner is not None:
            runner.stop()
        if store is not None and hasattr(store, "close"):
            store.close()
        if prev_registry is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = prev_registry
        shutil.rmtree(bench_root, ignore_errors=True)
        tmpdir.cleanup()


def run_benchmark_suite(message_count: int = 300, reader_threads: int = 4) -> Dict[str, Any]:
    prev_registry = os.environ.get("SWARM_REGISTRY")
    tmpdir = tempfile.TemporaryDirectory(prefix="agent_swarm_micro_bench_")
    bench_root = Path(tmpdir.name).resolve()
    os.environ["SWARM_REGISTRY"] = str(bench_root / "registry.json")

    host_store: Optional[SwarmStore] = None
    try:
        t_suite = time.perf_counter()
        host_store = SwarmStore(bench_root / ".swarm" / "host.db")
        micro = host_store.run_micro_benchmark(
            message_count=message_count,
            reader_threads=reader_threads,
        )
        dag = _run_parallel_dag_benchmark(worker_count=4)
        suite_ms = round((time.perf_counter() - t_suite) * 1000.0, 2)
        return {
            "ok": True,
            "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "platform": sys.platform,
            "micro": micro,
            "dag": dag,
            "suite_elapsed_ms": suite_ms,
        }
    finally:
        if host_store is not None and hasattr(host_store, "close"):
            host_store.close()
        if prev_registry is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = prev_registry
        shutil.rmtree(bench_root, ignore_errors=True)
        tmpdir.cleanup()


def _format_markdown_report(result: Dict[str, Any]) -> str:
    m = result["micro"]
    d = result["dag"]
    lines = [
        f"# Agent Swarm v1.5.0 Benchmark Suite (Python {result['python_version']} on `{result['platform']}`)",
        "",
        "| Workload / Metric | Result | Unit / Context |",
        "| :--- | ---: | :--- |",
        f"| **WAL Message Write Throughput** | `{m['write_msgs_per_sec']}` | msgs/sec ({m['message_count']} posts, {m['reader_threads']} reader threads) |",
        f"| **WAL Write Latency (p50 / p95)** | `{m['write_p50_ms']} / {m['write_p95_ms']}` | ms per transaction |",
        f"| **Exact `#seq` Point-Read Throughput** | `{m['point_read_ops_per_sec']}` | ops/sec |",
        f"| **FTS5 Full-Text Search Throughput** | `{m['fts_search_ops_per_sec']}` | queries/sec (`fts5_enabled={m['fts5_enabled']}`) |",
        f"| **Online SQLite Backup Checkpoint** | `{m['checkpoint_ms']}` | ms (`sqlite3.Connection.backup`) |",
        f"| **4-Worker Diamond DAG Fan-Out/Fan-In** | `{d['dag_elapsed_ms']}` | ms ({d['dag_tasks']} tasks, `{d['dag_tasks_per_sec']}` tasks/sec) |",
        f"| **Total Suite Wall-Clock Time** | `{result['suite_elapsed_ms']}` | ms |",
    ]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the isolated Agent Swarm v1.5.0 SQLite WAL + parallel Task DAG throughput benchmark."
    )
    parser.add_argument(
        "--messages",
        type=int,
        default=300,
        help="Number of messages for the WAL micro-benchmark (default: 300).",
    )
    parser.add_argument(
        "--readers",
        type=int,
        default=4,
        help="Concurrent reader threads during WAL benchmark (default: 4).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit structured JSON output instead of a Markdown table.",
    )
    args = parser.parse_args(argv)
    report = run_benchmark_suite(message_count=args.messages, reader_threads=args.readers)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_markdown_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
