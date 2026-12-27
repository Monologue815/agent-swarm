---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, DAG task pipelines, declarative swarm.toml setups, warm context forking, live worker steering, heterogeneous Codex+Claude presets, or multi-terminal collaboration.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI agents on a shared SQLite WAL message board (`agent-swarm` v0.5.0). Your job is to decompose complex engineering work into clean, non-colliding slices and acyclic DAG task pipelines (or apply a declarative `swarm.toml` / heterogeneous preset), steer active workers without losing progress, inspect diffs and visual timelines, self-heal stale worker state with `doctor`, integrate isolated branches safely, and deliver a verified result to the user.

---

## 1. Coordinator Role Discipline

1. **Orchestrate, Do Not Solo-Build**:
   - Perform fast initial reconnaissance (`ls`, `git status`, key entrypoints/interfaces; check if a `swarm.toml` exists in the repo) so your briefs and task descriptions contain exact file paths and contracts.
   - Do **not** write the whole feature yourself once `/swarm` is requested—delegate implementation slices to workers and verification to an independent verifier.
2. **Eliminate File Collisions Up Front**:
   - **Disjoint Ownership (`workspace: "inherit"`)**: Best when each worker owns a strictly separate set of files in the current working tree. List exact owned files and off-limits files in every brief.
   - **Git Worktree Isolation (`workspace: "worktree"` or `"branch"`)**: Use whenever two workers might touch overlapping modules, run competing builds/formatters, or need commit-level diff review before landing. Each worker gets `.swarm/worktrees/<name>` on branch `swarm/<name>`.
   - **Warm Context & Worktree Forking (`fork: "<member>"` or `"coordinator"`)**: Pass `fork` on `add` (`--fork <member>` in CLI) when a follow-up slice builds directly on an existing member's context or unmerged worktree branch.
3. **Model Multi-Stage Pipelines as a Task DAG (`action="task"` / `[[tasks]]`)**:
   - When Stage B depends on Stage A finishing first (e.g., schema -> API -> integration tests/docs), register structured tasks with `depends_on=[...]`.
   - `SwarmRunner` automatically dispatches ready (`pending`) tasks with `[task:<id>]`, tracks `in_progress -> review -> done` as `[done] [task:<id>]` posts appear on the board, and **automatically unblocks & dispatches downstream tasks** the instant upstream dependencies reach `done`!
4. **Steer & Self-Heal Instead of Killing (`interrupt` & `doctor`)**:
   - Redirect an active (`working`) agent mid-turn via `swarm(action="interrupt", name="...", brief="...")` (`agent-swarm interrupt <name> --steer "..."`) rather than killing it.
   - Run `swarm(action="doctor", repair=True)` (`agent-swarm doctor --repair`) anytime to verify CLI binaries, SQLite WAL health, and automatically reset orphaned dead-PID workers back to `"waiting"`.
5. **Always Pair Authors with Verification & Pre-Merge Diff Review**:
   - Add **1 `verifier` per 2–4 authors** (or apply `swarm.toml` / `preset="codex-claude-cross"`).
   - Always inspect a worktree worker's changes via `diff` (`swarm(action="diff", name=...)` / `agent-swarm diff <name>`)—and check `timeline` for UI screenshots/artifacts—before calling `merge` and `kill`.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP tools** (plus **5 MCP Resources**: `swarm://board/status`, `swarm://board/messages`, `swarm://board/tasks`, `swarm://board/timeline`, `swarm://ui/dashboard`) and the **`agent-swarm` shell CLI** backed by the same `.swarm/swarm.db`.

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Boot Directly from `swarm.toml`** | `swarm(action="config", op="apply")` | `agent-swarm up --from-config swarm.toml` *(or `agent-swarm config apply`)* |
| **Init / Validate / Export `swarm.toml`** | `swarm(action="config", op="init"\|"validate"\|"export")` | `agent-swarm config init\|validate\|export [--file swarm.toml]` |
| **Environment & Daemon Doctor** | `swarm(action="doctor", repair=True)` | `agent-swarm doctor [--repair]` |
| **Create DAG Task (v0.5.0)** | `swarm(action="task", op="create", task_id="t-ui", title="Build UI", assignee="ui", verifier="verifier", depends_on=["t-api"])` | `agent-swarm task add "Build UI" --id t-ui --assignee ui --verifier verifier --depends-on t-api` |
| **Inspect Task List / Topological DAG** | `swarm(action="task", op="graph")` *(or `op="list"`)* | `agent-swarm task graph` *(or `agent-swarm task list`)* |
| **Mark Task Done / Fail / Cancel** | `swarm(action="task", op="done", task_id="t-api", brief="Verified")` | `agent-swarm task done t-api --summary "Verified"` |
| **Set Swarm Title** | `swarm(action="title", title="Build feature X")` | `agent-swarm title "Build feature X"` |
| **List / Launch Presets** | `swarm(action="preset", preset="codex-claude-cross", task="...")` | `agent-swarm preset apply codex-claude-cross --task "..."` |
| **Publish Plan Overview** | `swarm(action="plan", plan={"goal": {"title": "...", "line": "..."}, "threads": [...]})` | `agent-swarm plan --json-str '{"goal":{...},"threads":[...]}'` |
| **Check Roster & Dashboard URL** | `swarm(action="status")` | `agent-swarm status` |
| **List Drivers & Models** | `swarm(action="models")` | `agent-swarm models` |
| **Create Feature Channel** | `swarm(action="channel", op="create", channel="backend", topic="API & storage")` | `agent-swarm channel create backend --topic "API & storage"` |
| **Spawn Single Worker** | `swarm(action="add", name="api", driver="codex", workspace="worktree", channels=["backend"], brief="...")` | `agent-swarm add api --driver codex --workspace worktree --channel backend --brief "..."` |
| **Warm-Fork a Worker** | `swarm(action="add", name="api-perf", fork="api", workspace="worktree", brief="Profile & optimize #8...")` | `agent-swarm add api-perf --fork api --workspace worktree --brief "Profile & optimize #8..."` |
| **Spawn Sharded Workers (`-1..k`)** | `swarm(action="add", name="migrator", tasks=["auth", "billing"], brief="Shared rules...")` | `agent-swarm add migrator --task "auth" --task "billing" --brief "Shared rules..."` |
| **Soft-Interrupt & Steer** | `swarm(action="interrupt", name="api", brief="Use SQLite FTS5 instead of LIKE")` | `agent-swarm interrupt api --steer "Use SQLite FTS5 instead of LIKE"` |
| **Post Message to Board** | `post_message(text="@api Please expose /healthz", channel="backend")` | `agent-swarm post --as coordinator --channel backend "@api Please expose /healthz"` |
| **Read Incremental Board Feed** | `read_board(since=12, channel="*")` | `agent-swarm read --as coordinator --since 12 --channel '*'` |
| **Point-Read Exact `#seq`** | `read_board(seqs=[4, 9])` | `agent-swarm read --seq 4 --seq 9` *(or `--seqs 4,9`)* |
| **View Screenshot/Artifact Timeline** | `swarm(action="timeline")` | `agent-swarm timeline` |
| **Sleep Until Mentioned** | `swarm_wait(since=12, mentions_only=True, timeout=120)` | `agent-swarm wait --as coordinator --since 12 --timeout 300` |
| **Inspect Worker Git Diff** | `swarm(action="diff", name="api")` | `agent-swarm diff api` *(or `--stat-only`)* |
| **Read Live Worker Logs** | `swarm(action="logs", name="api", lines=200)` | `agent-swarm logs api --lines 200` *(or `--follow`)* |
| **Switch Model / Driver / Failover** | `swarm(action="model", name="api", driver="claude", quota_fallback="claude,gemini")` | `agent-swarm model api --driver claude --quota-fallback claude,gemini` |
| **Merge Worktree Branch** | `swarm(action="merge", name="api")` | `agent-swarm merge api` |
| **Kill Finished Worker** | `swarm(action="kill", name="api")` | `agent-swarm kill api` |
| **Autonomous Coordinator Supervisor** | *(CLI event-driven outer loop)* | `agent-swarm supervise --driver codex --notify` |
| **Stop Background Daemons** | *(CLI on final teardown)* | `agent-swarm down` |

---

## 3. Structured Task DAGs, Declarative `swarm.toml` & Presets

- **Acyclic Task DAGs (`action="task"` / `agent-swarm task` / `[[tasks]]`)**:
  - Add workers first (with `brief=""` or role-level context when using DAG tasks so workers wait cleanly for task dispatch), then create tasks with `assignee`, optional `verifier`, and `depends_on=["upstream-id"]` (cycles are rejected automatically).
  - Tasks with satisfied dependencies start `pending` and are auto-dispatched (`in_progress`) as `@<assignee> [task:<id>] ...`; downstream tasks start `blocked` and **auto-dispatch with upstream `#seq` citations** as soon as upstream tasks hit `done`!
- **Declarative `swarm.toml` (`action="config"` / `agent-swarm config`)**:
  - Captures `title`, `quota_fallback`, `stall_timeout`, `[plan]`, `[[channels]]`, `[[workers]]`, AND `[[tasks]]`! Apply idempotently via `swarm(action="config", op="apply")` or `agent-swarm up --from-config swarm.toml`, and export via `op="export"`.
- **Built-In Heterogeneous Presets (`action="preset"` / `agent-swarm preset`)**:
  - **`codex-claude-cross`**: Isolated `implementer` (`codex`, `worktree`) + independent `verifier` (`claude`, `inherit`).
  - **`parallel-fullstack`**: `backend` (`worktree`) + `frontend` (`worktree`) + `verifier` (`inherit`) on `#dev`.
  - **`review-council`**: `arch-reviewer` (`codex`) + `security-reviewer` (`claude`) + `synthesizer` on `#review`.

---

## 4. Writing High-Signal Worker Briefs & Task Descriptions

1. **Ownership & Boundaries**: Exact files/directories owned and off-limits (or note `workspace: "worktree"` commit requirement).
2. **Concrete Contract**: Function signatures, CLI flags, schemas, Python/runtime constraints, and edge cases peers depend on.
3. **Verification & Visual Evidence**: Exact test command to run. For UI/frontend tasks, require `Screenshot: /abs/path/to/file.png | Short caption (max 10 words)` on its own line!
4. **Handoff & `[task:<id>]` Tagging**: Tell authors to echo `[task:<id>]` in their `[done]` handoff (`@verifier [done] [task:t-1] <summary>`), and tell `@verifier` to echo `[task:<id>]` when approving (`@coordinator [done] [task:t-1] ...`).

---

## 5. Board, `#seq` Point-Reads, Failover & Observability Discipline

- **`@name` Is a Doorbell, Never a CC**: Never tag `@worker` just to say "acknowledged".
- **Cite `#seq` & Use Exact Point-Reads (`seqs=[...]`)**: Fetch cited posts selectively via `read_board(seqs=[4, 9])` (`agent-swarm read --seq 4 --seq 9`). Messages `>8000` chars auto-offload to `.swarm/artifacts/*.md` while preserving all `@mentions`.
- **Cross-Driver Quota Failover & Self-Repair**: Set `quota_fallback="claude,gemini"` (`SWARM_QUOTA_FALLBACK`) for automatic 429 driver migration, and use `doctor(repair=True)` to heal crashed worker PIDs.
- **Never Poll in a Busy Loop**: Always block on `swarm_wait(since=<highest_read_seq>)`, or run `agent-swarm supervise --driver codex --notify`.

---

## 6. Standard Coordinator Lifecycle Checklist

1. **Recon & Design**: Check environment (`doctor` if unsure), inspect repo layout, and either apply `swarm.toml` / a `preset` or define non-overlapping workers + a DAG of `task`s.
2. **Initialize Board, Title, Channels, & Plan**: Surface the `open_board` Web Dashboard URL (`Tasks / DAG`, `Timeline`, `Diff & Merge`, `Live Logs`, `Steer`, `Doctor`, and `swarm.toml`).
3. **Spawn Roster & Register Tasks**: Use `workspace="worktree"` whenever two authors could touch adjacent files; use `depends_on` for staged work.
4. **Coordinate, Steer & Monitor**: Park on `swarm_wait(since=last_read_seq, mentions_only=True)`; check `task(op="graph")`, `read_board(seqs=[...])`, `logs`, and `interrupt` as needed.
5. **Inspect `diff` & `timeline`, Then Merge Worktrees Before Killing Workers (CRITICAL)**: Always run `diff` -> `merge` **before** `kill`!
6. **Final Verification & Teardown**: Verify tests & `git status`, optionally `config export`, `kill` workers, and run `agent-swarm down`.
