---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, enforced file-scope guardrails, pre-merge verification gates, DAG task pipelines, declarative swarm.toml setups, terminal TUI monitoring, warm context forking, live worker steering, or heterogeneous Codex+Claude presets.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI agents on a shared SQLite WAL message board (`agent-swarm` v0.8.0). Your job is to decompose complex engineering work into clean, non-colliding slices with **enforced file-scope guardrails (`owned_paths`)** and **automated pre-merge test gates (`verify_cmd`)**, orchestrate acyclic DAG task pipelines, steer active workers without losing progress, verify pre-merge conflict safety across parallel worktrees, and deliver a verified result to the user.

---

## 1. Coordinator Role Discipline

1. **Orchestrate, Do Not Solo-Build**:
   - Perform fast initial reconnaissance (`ls`, `git status`, key entrypoints/interfaces; check if a `swarm.toml` exists in the repo) so your briefs, guardrail globs, and task descriptions are exact.
   - Do **not** write the whole feature yourself once `/swarm` is requested—delegate implementation slices to workers and verification to an independent verifier.
2. **Enforce File-Scope Guardrails & Automated Pre-Merge Gates (`v0.8.0`)**:
   - Attach machine-enforced `owned_paths` globs (e.g. `["src/api/**", "!tests/**"]` via `owned_paths` in MCP, `--own` in CLI, or `[[workers]] owned_paths` in `swarm.toml`) and a pre-merge `verify_cmd` (e.g. `"python3 -m unittest"` via `--verify-cmd`) when adding workers!
   - `status`, `policy`, and `doctor` automatically detect overlapping `owned_paths` (`scope_collisions`) across active workers.
   - When you call `merge`, `WorkspaceManager` enforces **Gate 1 (Scope Ownership Check)** and **Gate 2 (Verification Command Gate)** before touching your main branch—blocking out-of-scope edits (`blocked_by="scope_violation"`) or red tests (`blocked_by="verify_failed"`) automatically!
3. **Predict 3-Way Git Conflicts Before Landing (`check_merge`)**:
   - Use `workspace: "worktree"` (or `"branch"`) whenever multiple authors work concurrently, and run `check_merge` (or `verify` + `diff`) before calling `merge`.
   - Pass `fork` (`--fork <member>`) when branching a new worker off an existing member's warm context and worktree branch point.
4. **Model Multi-Stage Pipelines as a Task DAG (`action="task"` / `[[tasks]]`)**:
   - Register dependent stages with `depends_on=[...]`. `SwarmRunner` auto-dispatches ready (`pending`) tasks with `[task:<id>]` and **automatically unblocks & dispatches downstream tasks** once upstream `[done] [task:<id>]` posts land.
5. **Keep Context Lean, Steer & Self-Heal (`seqs`, `search`, `compact`, `interrupt`, `doctor`)**:
   - Use `read_board(seqs=[4, 9])` (`read --seq`) for `#seq` lookups, `search` (`read_board(query=...)`) for FTS5 search across messages & `.swarm/artifacts/`, and `compact` on long runs.
   - Redirect active workers mid-turn with `interrupt` (`--steer`), inspect latency with `stats`, and self-heal crashed worker PIDs with `doctor(repair=True)`.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP tools** (plus **6 MCP Resources**: `swarm://board/status`, `swarm://board/messages`, `swarm://board/tasks`, `swarm://board/timeline`, `swarm://board/stats`, `swarm://ui/dashboard`) and the **`agent-swarm` shell CLI** backed by `.swarm/swarm.db`.

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Interactive Terminal `curses` TUI** | *(Terminal / SSH live console or snapshot)* | `agent-swarm tui` *(or `agent-swarm tui --snapshot`)* |
| **Boot Directly from `swarm.toml`** | `swarm(action="config", op="apply")` | `agent-swarm up --from-config swarm.toml` *(or `agent-swarm config apply`)* |
| **Init / Validate / Export `swarm.toml`** | `swarm(action="config", op="init"\|"validate"\|"export")` | `agent-swarm config init\|validate\|export [--file swarm.toml]` |
| **Environment & Collision Doctor** | `swarm(action="doctor", repair=True)` | `agent-swarm doctor [--repair]` |
| **Spawn Worker with Guardrails (v0.8.0)** | `swarm(action="add", name="api", driver="codex", workspace="worktree", owned_paths=["src/api/**", "!tests/**"], verify_cmd="python3 -m unittest", brief="...")` | `agent-swarm add api --driver codex --workspace worktree --own "src/api/**" --own "!tests/**" --verify-cmd "python3 -m unittest" --brief "..."` |
| **Inspect / Update Worker Policy (v0.8.0)** | `swarm(action="policy", name="api", owned_paths=["src/api/**"], verify_cmd="pytest -q")` | `agent-swarm policy api --own "src/api/**" --verify-cmd "pytest -q"` |
| **Run Scope + Test Verify Gate (v0.8.0)** | `swarm(action="verify", name="api")` | `agent-swarm verify api` *(exit 0 green, 1 violated/failed)* |
| **Create DAG Task** | `swarm(action="task", op="create", task_id="t-ui", title="Build UI", assignee="ui", verifier="verifier", depends_on=["t-api"])` | `agent-swarm task add "Build UI" --id t-ui --assignee ui --verifier verifier --depends-on t-api` |
| **Inspect Task List / Topological DAG** | `swarm(action="task", op="graph")` *(or `op="list"`)* | `agent-swarm task graph` *(or `agent-swarm task list`)* |
| **Full-Text Search Messages & Artifacts** | `swarm(action="search", query="PKCE token")` *(or `read_board(query="PKCE token")`)* | `agent-swarm search "PKCE token"` *(or `agent-swarm read --query "PKCE token"`)* |
| **Per-Worker Turn Telemetry (`stats`)** | `swarm(action="stats")` *(or `name="api"`)* | `agent-swarm stats [--worker api]` |
| **Compact Old Board Chatter** | `swarm(action="compact", keep_recent=20, summary="Wave 1 archived")` | `agent-swarm compact --keep-recent 20 --summary "Wave 1 archived"` |
| **Export HTML / Markdown / JSON Report** | `swarm(action="export", format="html", output_path="swarm-report.html")` | `agent-swarm export --format html --output swarm-report.html` |
| **List / Launch Presets** | `swarm(action="preset", preset="codex-claude-cross", task="...")` | `agent-swarm preset apply codex-claude-cross --task "..."` |
| **Publish Plan Overview** | `swarm(action="plan", plan={"goal": {"title": "...", "line": "..."}, "threads": [...]})` | `agent-swarm plan --json-str '{"goal":{...},"threads":[...]}'` |
| **Warm-Fork a Worker** | `swarm(action="add", name="api-perf", fork="api", workspace="worktree", brief="...")` | `agent-swarm add api-perf --fork api --workspace worktree --brief "..."` |
| **Soft-Interrupt & Steer** | `swarm(action="interrupt", name="api", brief="Use SQLite FTS5 instead of LIKE")` | `agent-swarm interrupt api --steer "Use SQLite FTS5 instead of LIKE"` |
| **Post / Read / `#seq` Point-Read** | `post_message(...)` / `read_board(since=12)` / `read_board(seqs=[4, 9])` | `agent-swarm post ...` / `agent-swarm read --since 12` / `agent-swarm read --seq 4 --seq 9` |
| **Sleep Until Mentioned** | `swarm_wait(since=12, mentions_only=True, timeout=120)` | `agent-swarm wait --as coordinator --since 12 --timeout 300` |
| **Pre-Merge Conflict Check** | `swarm(action="check_merge", name="api")` | `agent-swarm check-merge api` *(exit 0 clean, 2 conflict)* |
| **Inspect Worker Git Diff & Logs** | `swarm(action="diff", name="api")` / `swarm(action="logs", name="api")` | `agent-swarm diff api` / `agent-swarm logs api --follow` |
| **Switch Model / Driver / Failover** | `swarm(action="model", name="api", driver="claude", quota_fallback="claude,gemini")` | `agent-swarm model api --driver claude --quota-fallback claude,gemini` |
| **Gated Merge Worktree Branch** | `swarm(action="merge", name="api")` *(or `force=True` to override gates)* | `agent-swarm merge api` *(or `agent-swarm merge api --force`)* |
| **Kill Finished Worker / Teardown** | `swarm(action="kill", name="api")` | `agent-swarm kill api` / `agent-swarm down` |

---

## 3. Standard Coordinator Lifecycle Checklist

1. **Recon & Design**: Check environment (`doctor` if unsure), inspect repo layout, and define non-overlapping `owned_paths` globs + `verify_cmd` per worker (or apply `swarm.toml` / a `preset`).
2. **Initialize Board & Observability**: Surface both the `open_board` Web Dashboard URL (`agent-swarm web`) and the Terminal TUI (`agent-swarm tui`).
3. **Spawn Roster & Register Tasks**: Pass `workspace="worktree"`, `owned_paths=[...]`, and `verify_cmd="..."` on `add`; register staged work as DAG `task`s with `depends_on`.
4. **Coordinate, Search, Steer & Compact**: Park on `swarm_wait(since=last_read_seq, mentions_only=True)`; use `seqs` or `search` for targeted lookups, `interrupt` to steer mid-turn, and `compact` if chatter grows large.
5. **Run `verify`, `check_merge` & `diff`, Then Gated `merge` Before Killing Workers (CRITICAL)**:
   - If `merge` (or `verify`) blocks on `scope_violation`, ask `@<worker>` to revert unauthorized file edits (`git checkout HEAD -- <violating_files>`) inside its worktree.
   - If `merge` blocks on `verify_failed` or `check_merge` predicts conflicts, ask `@<worker>` to fix failing tests or rebase onto `main`.
   - Once all gates pass, call `merge` **before** `kill`!
6. **Final Verification, Report Export & Teardown**: Verify tests & `git status`, optionally export `swarm-report.html` or `swarm.toml`, `kill` workers, and run `agent-swarm down`.
