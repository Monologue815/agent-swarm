---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (stdio/HTTP MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, enforced file-scope guardrails, pre-merge verification gates, DAG task pipelines, declarative swarm.toml setups, multi-swarm hub discovery, terminal TUI monitoring, warm context forking, live worker steering, or heterogeneous Codex+Claude presets.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI and Python callable agents (`codex`, `claude`, `gemini`, `opencode`, `python`, `command`, `mock`) on a shared SQLite WAL message board (`agent-swarm` v1.5.0). Your job is to decompose complex engineering work into clean, non-colliding slices with **enforced file-scope guardrails (`owned_paths`)** and **automated pre-merge test gates (`verify_cmd`)**, orchestrate acyclic DAG task pipelines, steer active workers without losing progress, verify pre-merge conflict safety across parallel worktrees, and deliver a verified result to the user.

---

## 1. Coordinator Role Discipline

1. **Orchestrate, Do Not Solo-Build**:
   - Perform fast initial reconnaissance (`ls`, `git status`, key entrypoints/interfaces; check if a `swarm.toml` exists in the repo) so your briefs, guardrail globs, and task descriptions are exact.
   - Do **not** write the whole feature yourself once `/swarm` is requested—delegate implementation slices to workers and verification to an independent verifier.
2. **Enforce File-Scope Guardrails & Automated Pre-Merge Gates**:
   - Attach machine-enforced `owned_paths` globs (e.g. `["src/api/**", "!tests/**"]` via `owned_paths` in MCP, `--own` in CLI, or `[[workers]] owned_paths` in `swarm.toml`) and a pre-merge `verify_cmd` (`--verify-cmd`) when adding workers.
   - When you call `merge`, `WorkspaceManager` enforces **Gate 1 (Scope Ownership Check)** and **Gate 2 (Verification Command Gate)** before touching your main branch.
3. **Predict 3-Way Git Conflicts Before Landing (`check_merge`)**:
   - Use `workspace: "worktree"` (or `"branch"`) whenever multiple authors work concurrently, and run `check_merge` (or `verify` + `diff`) before calling `merge`.
   - Pass `fork` (`--fork <member>`) when branching a new worker off an existing member's warm context and worktree branch point.
4. **Model Multi-Stage Pipelines as a Task DAG (`action="task"` / `[[tasks]]`)**:
   - Register dependent stages with `depends_on=[...]`. `SwarmRunner` auto-dispatches ready (`pending`) tasks with `[task:<id>]` and **automatically unblocks & dispatches downstream tasks** once upstream `[done] [task:<id>]` posts land.
5. **Pin Architectural Conventions in Shared Memory (`action="memory"` — v1.5.0)**:
   - Store cross-cutting conventions, schema contracts, and environment invariants in the versioned Knowledge Memory Vault with `pinned=True` (`swarm(action="memory", op="set", key="api.convention", value="...", pinned=True)` / `agent-swarm memory set api.convention "..." --pin`).
   - `SwarmRunner` automatically injects all `pinned` memory facts into every worker's turn prompt (`## Pinned Team Knowledge & Architectural Decisions`) so workers never drift even after `compact` archives older chat messages!
6. **Remote / Container Connectivity & Security (`POST /mcp`, `auth`, `swarms`)**:
   - Agents inside Docker containers, WSL, or remote SSH hosts can connect to the exact same board over **Streamable HTTP MCP** (`http://<host>:<port>/mcp` with `X-Swarm-Agent: <name>` and `Authorization: Bearer <token>`).
   - Enable constant-time Bearer token auth (`swarm(action="auth", op="enable")` / `agent-swarm auth enable` / `agent-swarm web --require-auth`) whenever sharing a board beyond `localhost`, and inspect all active local swarms across repositories via `swarm(action="swarms")` (`agent-swarm swarms`).
7. **Keep Context Lean, Steer & Self-Heal (`seqs`, `search`, `compact`, `interrupt`, `doctor`)**:
   - Use `read_board(seqs=[4, 9])` (`read --seq`) for `#seq` lookups, `search` (`read_board(query=...)`) for FTS5 search across messages & `.swarm/artifacts/`, and `compact` on long runs.
   - Redirect active workers mid-turn with `interrupt` (`--steer`), inspect latency with `stats`, and self-heal crashed worker PIDs with `doctor(repair=True)`.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP stdio/HTTP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP** (over both **stdio** `agent-swarm mcp` and **Streamable HTTP** `POST /mcp`, plus **9 MCP Resources**: `swarm://board/{status,messages,tasks,timeline,stats,checkpoints,hooks,memory}` & `swarm://ui/dashboard`) and the **`agent-swarm` shell CLI** backed by `.swarm/swarm.db`.

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Discover Active Local Swarms (v0.9.0)** | `swarm(action="swarms")` | `agent-swarm swarms` |
| **Manage Bearer-Token Auth (v0.9.0)** | `swarm(action="auth", op="enable"\|"status"\|"rotate"\|"disable")` | `agent-swarm auth enable\|status\|rotate\|disable [--reveal]` |
| **Interactive Terminal `curses` TUI** | *(Terminal / SSH live console or snapshot)* | `agent-swarm tui` *(or `agent-swarm tui --snapshot`)* |
| **Boot Directly from `swarm.toml`** | `swarm(action="config", op="apply")` | `agent-swarm up --from-config swarm.toml` *(or `agent-swarm config apply`)* |
| **Init / Validate / Export `swarm.toml`** | `swarm(action="config", op="init"\|"validate"\|"export")` | `agent-swarm config init\|validate\|export [--file swarm.toml]` |
| **Environment, Security & Collision Doctor** | `swarm(action="doctor", repair=True)` | `agent-swarm doctor [--repair]` |
| **Spawn Worker with Guardrails** | `swarm(action="add", name="api", driver="codex", workspace="worktree", owned_paths=["src/api/**", "!tests/**"], verify_cmd="python3 -m unittest", brief="...")` | `agent-swarm add api --driver codex --workspace worktree --own "src/api/**" --own "!tests/**" --verify-cmd "python3 -m unittest" --brief "..."` |
| **Inspect / Update Worker Policy** | `swarm(action="policy", name="api", owned_paths=["src/api/**"], verify_cmd="pytest -q")` | `agent-swarm policy api --own "src/api/**" --verify-cmd "pytest -q"` |
| **Run Scope + Test Verify Gate** | `swarm(action="verify", name="api")` | `agent-swarm verify api` *(exit 0 green, 1 violated/failed)* |
| **Create DAG Task** | `swarm(action="task", op="create", task_id="t-ui", title="Build UI", assignee="ui", verifier="verifier", depends_on=["t-api"])` | `agent-swarm task add "Build UI" --id t-ui --assignee ui --verifier verifier --depends-on t-api` |
| **Inspect Task List / Topological DAG** | `swarm(action="task", op="graph")` *(or `op="list"`)* | `agent-swarm task graph` *(or `agent-swarm task list`)* |
| **Full-Text Search Messages & Artifacts** | `swarm(action="search", query="PKCE token")` *(or `read_board(query="PKCE token")`)* | `agent-swarm search "PKCE token"` *(or `agent-swarm read --query "PKCE token"`)* |
| **Pin / Query Shared Team Memory (v1.5.0)** | `swarm(action="memory", op="set", key="api.convention", value="...", pinned=True)` | `agent-swarm memory set api.convention "..." --pin` / `agent-swarm memory list` |
| **Per-Worker Turn Telemetry (`stats`)** | `swarm(action="stats")` *(or `name="api"`)* | `agent-swarm stats [--worker api]` |
| **WAL Throughput Micro-Benchmark (v1.4.0)** | `swarm(action="benchmark", message_count=200)` | `agent-swarm benchmark [--messages 200]` |
| **Compact Old Board Chatter** | `swarm(action="compact", keep_recent=20, summary="Wave 1 archived")` | `agent-swarm compact --keep-recent 20 --summary "Wave 1 archived"` |
| **Snapshot Checkpoint** | `swarm(action="checkpoint", op="create", label="pre-refactor")` | `agent-swarm checkpoint create --label "pre-refactor"` |
| **List / Time-Travel Restore Checkpoint** | `swarm(action="checkpoint", op="restore", checkpoint_id="cp-1")` | `agent-swarm checkpoint list` / `agent-swarm checkpoint restore cp-1` |
| **Register Event Webhook / Shell Hook (v1.3.0)** | `swarm(action="hook", op="add", kind="http", target="https://...", events=["on_done", "on_error"], secret="...")` | `agent-swarm hook add --kind http --target "https://..." --events on_done,on_error --secret "..."` |
| **Test Hook / Inspect Delivery Audit Log** | `swarm(action="hook", op="test", hook_id="hook-1")` / `swarm(action="hook", op="deliveries")` | `agent-swarm hook test hook-1` / `agent-swarm hook deliveries` |
| **Export HTML / Markdown / JSON Report** | `swarm(action="export", format="html", output_path="swarm-report.html")` | `agent-swarm export --format html --output swarm-report.html` |
| **List / Launch Presets** | `swarm(action="preset", preset="codex-claude-cross", task="...")` | `agent-swarm preset apply codex-claude-cross --task "..."` |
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
2. **Initialize Board & Observability**: Surface the `open_board` Web Dashboard URL (`agent-swarm web`), Streamable HTTP MCP endpoint (`<web_url>/mcp`), and Terminal TUI (`agent-swarm tui`).
3. **Spawn Roster & Register Tasks**: Pass `workspace="worktree"`, `owned_paths=[...]`, and `verify_cmd="..."` on `add`; register staged work as DAG `task`s with `depends_on`.
4. **Coordinate, Search, Steer & Compact**: Park on `swarm_wait(since=last_read_seq, mentions_only=True)`; use `seqs` or `search` for targeted lookups, `interrupt` to steer mid-turn, and `compact` if chatter grows large.
5. **Run `verify`, `check_merge` & `diff`, Then Gated `merge` Before Killing Workers (CRITICAL)**:
   - Confirm zero `scope_violation`s, green `verify_cmd`, and `can_merge: True`, then call `merge` **before** `kill`!
6. **Final Verification, Report Export & Teardown**: Verify tests & `git status`, optionally export `swarm-report.html` or `swarm.toml`, `kill` workers, and run `agent-swarm down`.
