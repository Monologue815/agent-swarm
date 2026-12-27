---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, DAG task pipelines, declarative swarm.toml setups, full-text board search, warm context forking, live worker steering, heterogeneous Codex+Claude presets, or multi-terminal collaboration.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI agents on a shared SQLite WAL message board (`agent-swarm` v0.6.0). Your job is to decompose complex engineering work into clean, non-colliding slices and acyclic DAG task pipelines (or apply a declarative `swarm.toml` / heterogeneous preset), steer active workers without losing progress, search messages & artifacts without context bloat, monitor turn telemetry, integrate isolated branches safely, and deliver a verified result (and optional HTML/Markdown run report) to the user.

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
   - Register dependent stages with `depends_on=[...]`. `SwarmRunner` auto-dispatches ready (`pending`) tasks with `[task:<id>]`, tracks `in_progress -> review -> done` from `[done] [task:<id>]` posts, and **automatically unblocks & dispatches downstream tasks** once upstream tasks hit `done`.
4. **Keep Context Lean (`seqs`, `search`, & `compact`)**:
   - Use `read_board(seqs=[4, 9])` (`read --seq`) for cited `#seq` lookups and `read_board(query="...")` / `swarm(action="search", query="...")` (`agent-swarm search "..."`) to search across all board messages and offloaded `.swarm/artifacts/*.md` via SQLite FTS5.
   - On long multi-wave sessions, run `swarm(action="compact", keep_recent=20)` (`agent-swarm compact --keep-recent 20`) to archive older intermediate chatter into `.swarm/artifacts/` while preserving `[done]` milestones and monotonic `#seq` numbering!
5. **Steer & Self-Heal Instead of Killing (`interrupt`, `stats`, & `doctor`)**:
   - Redirect an active (`working`) agent mid-turn via `swarm(action="interrupt", name="...", brief="...")` (`agent-swarm interrupt <name> --steer "..."`).
   - Check per-worker turn latency, failovers, and output volume via `swarm(action="stats")` (`agent-swarm stats`), and run `swarm(action="doctor", repair=True)` (`agent-swarm doctor --repair`) to heal crashed worker PIDs.
6. **Always Pair Authors with Verification & Pre-Merge Diff Review**:
   - Add **1 `verifier` per 2–4 authors** (or apply `swarm.toml` / `preset="codex-claude-cross"`).
   - Always inspect a worktree worker's changes via `diff` (`swarm(action="diff", name=...)` / `agent-swarm diff <name>`)—and check `timeline` for UI screenshots/artifacts—before calling `merge` and `kill`.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP tools** (plus **6 MCP Resources**: `swarm://board/status`, `swarm://board/messages`, `swarm://board/tasks`, `swarm://board/timeline`, `swarm://board/stats`, `swarm://ui/dashboard`) and the **`agent-swarm` shell CLI** backed by the same `.swarm/swarm.db`.

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Boot Directly from `swarm.toml`** | `swarm(action="config", op="apply")` | `agent-swarm up --from-config swarm.toml` *(or `agent-swarm config apply`)* |
| **Init / Validate / Export `swarm.toml`** | `swarm(action="config", op="init"\|"validate"\|"export")` | `agent-swarm config init\|validate\|export [--file swarm.toml]` |
| **Environment & Daemon Doctor** | `swarm(action="doctor", repair=True)` | `agent-swarm doctor [--repair]` |
| **Create DAG Task** | `swarm(action="task", op="create", task_id="t-ui", title="Build UI", assignee="ui", verifier="verifier", depends_on=["t-api"])` | `agent-swarm task add "Build UI" --id t-ui --assignee ui --verifier verifier --depends-on t-api` |
| **Inspect Task List / Topological DAG** | `swarm(action="task", op="graph")` *(or `op="list"`)* | `agent-swarm task graph` *(or `agent-swarm task list`)* |
| **Full-Text Search Messages & Artifacts** | `swarm(action="search", query="PKCE token")` *(or `read_board(query="PKCE token")`)* | `agent-swarm search "PKCE token"` *(or `agent-swarm read --query "PKCE token"`)* |
| **Per-Worker Turn Telemetry (`stats`)** | `swarm(action="stats")` *(or `name="api"`)* | `agent-swarm stats [--worker api]` |
| **Compact Old Board Chatter** | `swarm(action="compact", keep_recent=20, summary="Wave 1 archived")` | `agent-swarm compact --keep-recent 20 --summary "Wave 1 archived"` |
| **Export HTML / Markdown / JSON Report** | `swarm(action="export", format="html", output_path="swarm-report.html")` | `agent-swarm export --format html --output swarm-report.html` |
| **Set Swarm Title** | `swarm(action="title", title="Build feature X")` | `agent-swarm title "Build feature X"` |
| **List / Launch Presets** | `swarm(action="preset", preset="codex-claude-cross", task="...")` | `agent-swarm preset apply codex-claude-cross --task "..."` |
| **Publish Plan Overview** | `swarm(action="plan", plan={"goal": {"title": "...", "line": "..."}, "threads": [...]})` | `agent-swarm plan --json-str '{"goal":{...},"threads":[...]}'` |
| **Check Roster & Dashboard URL** | `swarm(action="status")` | `agent-swarm status` |
| **List Drivers & Models** | `swarm(action="models")` | `agent-swarm models` |
| **Create Feature Channel** | `swarm(action="channel", op="create", channel="backend", topic="API & storage")` | `agent-swarm channel create backend --topic "API & storage"` |
| **Spawn Single Worker** | `swarm(action="add", name="api", driver="codex", workspace="worktree", channels=["backend"], brief="...")` | `agent-swarm add api --driver codex --workspace worktree --channel backend --brief "..."` |
| **Warm-Fork a Worker** | `swarm(action="add", name="api-perf", fork="api", workspace="worktree", brief="Profile & optimize #8...")` | `agent-swarm add api-perf --fork api --workspace worktree --brief "Profile & optimize #8..."` |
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

## 3. Standard Coordinator Lifecycle Checklist

1. **Recon & Design**: Check environment (`doctor` if unsure), inspect repo layout, and either apply `swarm.toml` / a `preset` or define non-overlapping workers + a DAG of `task`s.
2. **Initialize Board, Title, Channels, & Plan**: Surface the `open_board` Web Dashboard URL (`Tasks / DAG`, `Timeline`, `Telemetry & Maintenance`, instant FTS5 search, `Diff & Merge`, `Live Logs`, `Steer`, `Doctor`, and `swarm.toml`).
3. **Spawn Roster & Register Tasks**: Use `workspace="worktree"` whenever two authors could touch adjacent files; use `depends_on` for staged work and `[task:<id>]` handoffs.
4. **Coordinate, Search, Steer & Compact**: Park on `swarm_wait(since=last_read_seq, mentions_only=True)`; use `read_board(seqs=[...])` or `search` for targeted lookups, check `stats` / `logs`, `interrupt` to steer mid-turn, and `compact` if board chatter grows large.
5. **Inspect `diff` & `timeline`, Then Merge Worktrees Before Killing Workers (CRITICAL)**: Always run `diff` -> `merge` **before** `kill`!
6. **Final Verification, Report Export & Teardown**: Verify tests & `git status`, optionally export a standalone run report (`export` in `html` or `markdown`) or `swarm.toml`, `kill` workers, and run `agent-swarm down`.
