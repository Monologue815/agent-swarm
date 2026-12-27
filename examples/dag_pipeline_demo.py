from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_swarm.protocol import audit_owned_paths, resolve_db_path
from agent_swarm.runner import SwarmRunner
from agent_swarm.store import SwarmStore


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.04) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def run_diamond_dag_demo(target_dir: Optional[Path] = None) -> int:
    created_temp = target_dir is None
    demo_dir = (
        Path(target_dir).resolve()
        if target_dir is not None
        else Path(f"/tmp/agent_swarm_diamond_dag_{os.getpid()}").resolve()
    )
    demo_dir.mkdir(parents=True, exist_ok=True)

    prev_registry = os.environ.get("SWARM_REGISTRY")
    os.environ["SWARM_REGISTRY"] = str(demo_dir / "registry.json")

    db_path = resolve_db_path(workspace=demo_dir)
    store: Optional[SwarmStore] = None
    runner: Optional[SwarmRunner] = None

    try:
        store = SwarmStore(db_path)
        store.set_title("Agent Swarm v1.0.0 — 4-Task Diamond DAG Pipeline")
        store.create_channel("build", topic="Parallel fan-out & fan-in DAG execution")

        # 1. Register workers with disjoint owned_paths guardrail policies
        workers = [
            ("architect", ["docs/spec/**"]),
            ("api", ["src/api/**"]),
            ("ui", ["src/ui/**"]),
            ("verifier", ["tests/**"]),
        ]
        for name, owned in workers:
            store.add_member(
                name,
                brief=f"Role {name}",
                mode="spawn",
                driver="mock",
                workspace_mode="inherit",
                workspace_path=str(demo_dir),
                channels=["build", "main"],
                post_brief=False,
            )
            store.set_member_policy(name, owned_paths=owned)

        collisions = store.check_scope_collisions()
        if collisions:
            raise RuntimeError(f"Expected 0 scope collisions across diamond workers, got: {collisions}")

        # 2. Create 4-task Diamond DAG:
        #        t-design (Layer 0)
        #         /            \
        #     t-api            t-ui   (Layer 1 — parallel fan-out)
        #         \            /
        #         t-e2e (Layer 2 — fan-in barrier)
        store.create_task(
            task_id="t-design",
            title="Publish shared OpenAPI contract",
            description="write:docs/spec/openapi.yaml:openapi: 3.1.0\\n",
            assignee="architect",
            channel="build",
        )
        store.create_task(
            task_id="t-api",
            title="Implement backend API routes from spec",
            description="write:src/api/routes.py:ROUTES = ['/v1/health']\\n",
            assignee="api",
            verifier="verifier",
            channel="build",
            depends_on=["t-design"],
        )
        store.create_task(
            task_id="t-ui",
            title="Implement frontend views from spec",
            description="write:src/ui/app.js:export const READY = true;\\n",
            assignee="ui",
            verifier="verifier",
            channel="build",
            depends_on=["t-design"],
        )
        store.create_task(
            task_id="t-e2e",
            title="Run full-stack fan-in E2E verification",
            description="write:tests/e2e_report.txt:E2E_DIAMOND_OK\\n",
            assignee="verifier",
            channel="build",
            depends_on=["t-api", "t-ui"],
        )

        initial_graph = store.build_task_graph()
        print("=" * 74)
        print("AGENT SWARM v1.0.0 — 4-TASK DIAMOND DAG FAN-OUT / FAN-IN DEMO")
        print("=" * 74)
        print("Initial Topological Layers:")
        for idx, layer in enumerate(initial_graph["layers"]):
            statuses = [f"{tid}={store.get_task(tid).status}" for tid in layer]
            print(f"  Layer {idx}: {', '.join(statuses)}")

        # 3. Run SwarmRunner in background thread until all 4 diamond tasks reach `done`
        t0 = time.monotonic()
        runner = SwarmRunner(store, repo_root=demo_dir, max_workers=4, poll_interval=0.04)
        runner.start_in_thread()

        all_done = _wait_until(
            lambda: all(
                store.get_task(tid) is not None and store.get_task(tid).status == "done"
                for tid in ("t-design", "t-api", "t-ui", "t-e2e")
            )
            and all(m.status == "waiting" for m in store.list_members(include_killed=False)),
            timeout=10.0,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if not all_done:
            raise RuntimeError(
                f"Diamond DAG did not complete in time: {[t.to_dict() for t in store.list_tasks()]}"
            )

        # 4. Prove causal fan-in barrier ordering & file-scope guardrail compliance
        t_design = store.get_task("t-design")
        t_api = store.get_task("t-api")
        t_ui = store.get_task("t-ui")
        t_e2e = store.get_task("t-e2e")
        assert (
            t_design is not None
            and t_api is not None
            and t_ui is not None
            and t_e2e is not None
            and t_design.result_seq is not None
            and t_api.result_seq is not None
            and t_ui.result_seq is not None
            and t_e2e.result_seq is not None
        )

        # Find the exact board seq where t-e2e was dispatched by coordinator
        e2e_dispatch_seqs = [
            m.seq
            for m in store.read_messages(since=0, channel="*", limit=200)
            if m.sender == "coordinator" and "[task:t-e2e]" in m.text
        ]
        if not e2e_dispatch_seqs or e2e_dispatch_seqs[0] <= max(t_api.result_seq, t_ui.result_seq):
            raise RuntimeError(
                f"Fan-in violation: t-e2e dispatched at {e2e_dispatch_seqs} before "
                f"upstream completions ({t_api.result_seq}, {t_ui.result_seq})"
            )

        expected_files = [
            ("architect", "docs/spec/openapi.yaml"),
            ("api", "src/api/routes.py"),
            ("ui", "src/ui/app.js"),
            ("verifier", "tests/e2e_report.txt"),
        ]
        for worker_name, rel_file in expected_files:
            if not (demo_dir / rel_file).is_file():
                raise RuntimeError(f"Missing expected output {rel_file} from @{worker_name}")
            policy = store.get_member_policy(worker_name)
            audit = audit_owned_paths([rel_file], policy["owned_paths"])
            if not (audit["enforced"] and audit["ok"]):
                raise RuntimeError(f"Scope audit failed for @{worker_name}: {audit}")

        print("\nCompleted Topological Layers & Causal Result Sequences:")
        final_graph = store.build_task_graph()
        task_map = {t["id"]: t for t in final_graph["tasks"]}
        for idx, layer in enumerate(final_graph["layers"]):
            items: List[str] = []
            for tid in layer:
                t_obj = task_map[tid]
                items.append(f"{tid} [{t_obj['status']}] result=#{t_obj['result_seq']}")
            print(f"  Layer {idx}: {' | '.join(items)}")

        print(
            f"\nFan-In Barrier Verified : t-e2e dispatched at #{e2e_dispatch_seqs[0]} "
            f"(strictly after t-api=#{t_api.result_seq} & t-ui=#{t_ui.result_seq})"
        )
        print("Guardrail Scope Audits  : 4/4 workers clean, 0 scope collisions")
        print("=" * 74)
        print(f"Diamond DAG completed cleanly in {elapsed_ms}ms (4/4 tasks done, 0 errors).")
        return 0
    finally:
        if runner is not None:
            runner.stop()
        if store is not None and hasattr(store, "close"):
            store.close()
        if prev_registry is None:
            os.environ.pop("SWARM_REGISTRY", None)
        else:
            os.environ["SWARM_REGISTRY"] = prev_registry
        if created_temp:
            shutil.rmtree(demo_dir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a 4-task fan-out/fan-in Diamond DAG showcase for agent-swarm v1.0.0."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Optional directory for demo workspace (defaults to temporary /tmp/agent_swarm_diamond_dag_<pid>).",
    )
    args = parser.parse_args(argv)
    return run_diamond_dag_demo(target_dir=args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
