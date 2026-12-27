---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, declarative swarm.toml setups, warm context forking, live worker steering, heterogeneous Codex+Claude presets, or multi-terminal collaboration.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI agents on a shared SQLite WAL message board (`agent-swarm` v0.4.0). Your job is to decompose complex engineering work into clean, non-colliding slices (or apply a declarative `swarm.toml` / heterogeneous preset), steer active workers without losing progress, inspect diffs and visual timelines, self-heal stale worker state with `doctor`, integrate isolated branches safely, and deliver a verified result to the user.

---

## 1. Coordinator Role Discipline

1. **Orchestrate, Do Not Solo-Build**:
   - Perform fast initial reconnaissance (`ls`, `git status`, key entrypoints/interfaces; check if a `swarm.toml` exists in the repo!) so your briefs contain exact file paths and contracts.
   - Do **not** write the whole feature yourself once `/swarm` is requested—delegate implementation slices to workers and verification to an independent verifier.
2. **Eliminate File Collisions Up Front**:
   - **Disjoint Ownership (`workspace: "inherit"`)**: Best when each worker owns a strictly separate set of files in the current working tree. List exact owned files and off-limits files in every brief.
   - **Git Worktree Isolation (`workspace: "worktree"` or `"branch"`)**: Use whenever two workers might touch overlapping modules, run competing builds/formatters, or need commit-level diff review before landing. Each worker gets `.swarm/worktrees/<name>` on branch `swarm/<name>`.
   - **Warm Context & Worktree Forking (`fork: "<member>"` or `"coordinator"`)**: Pass `fork` on `add` (`--fork <member>` in CLI) when a follow-up slice builds directly on an existing member's context or unmerged worktree branch.
3. **Steer & Self-Heal Instead of Killing (`interrupt` & `doctor`)**:
   - Redirect an active (`working`) agent mid-turn via `swarm(action="interrupt", name="...", brief="...")` (`agent-swarm interrupt <name> --steer "..."`) rather than killing it.
   - If a worker or background daemon ever appears wedged after a crash or machine sleep, run `swarm(action="doctor", repair=True)` (`agent-swarm doctor --repair`) to inspect CLI binaries, SQLite WAL health, and automatically reset orphaned dead-PID workers back to `"waiting"`.
4. **Always Pair Authors with Verification & Pre-Merge Diff Review**:
   - Add **1 `verifier` per 2–4 authors** (or apply `swarm.toml` / `preset="codex-claude-cross"`).
   - Always inspect a worktree worker's changes via `diff` (`swarm(action="diff", name=...)` / `agent-swarm diff <name>`)—and check `timeline` for UI screenshots/artifacts—before calling `merge` and `kill`.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP tools** (plus **MCP Resources**: `swarm://board/status`, `swarm://board/messages`, `swarm://board/timeline`, `swarm://ui/dashboard`) and the **`agent-swarm` shell CLI** backed by the same `.swarm/swarm.db`.

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Boot Directly from `swarm.toml`** | `swarm(action="config", op="apply")` | `agent-swarm up --from-config swarm.toml` *(or `agent-swarm config apply`)* |
| **Init / Validate / Export `swarm.toml`** | `swarm(action="config", op="init"\|"validate"\|"export")` | `agent-swarm config init\|validate\|export [--file swarm.toml]` |
| **Environment & Daemon Doctor** | `swarm(action="doctor", repair=True)` | `agent-swarm doctor [--repair]` |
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

## 3. Declarative `swarm.toml` & Heterogeneous Presets

- **Declarative `swarm.toml` (`action="config"` / `agent-swarm config`)**:
  - If the project contains a `swarm.toml`, validate and apply it idempotently via `swarm(action="config", op="apply")` or `agent-swarm up --from-config swarm.toml` (existing channels and workers are safely skipped on re-apply).
  - You can also snapshot any running swarm topology into a reproducible `swarm.toml` via `swarm(action="config", op="export")` or `agent-swarm config export --file swarm.toml --overwrite`.
- **Built-In Heterogeneous Presets (`action="preset"` / `agent-swarm preset`)**:
  - **`codex-claude-cross`**: Isolated `implementer` (`codex`, `worktree`) + independent `verifier` (`claude`, `inherit`).
  - **`parallel-fullstack`**: `backend` (`worktree`) + `frontend` (`worktree`) + `verifier` (`inherit`) on `#dev`.
  - **`review-council`**: `arch-reviewer` (`codex`) + `security-reviewer` (`claude`) + `synthesizer` on `#review`.

---

## 4. Writing High-Signal Worker Briefs

Every spawned worker starts fresh unless `fork` is passed. When `add` runs, your brief is posted publicly on the board as `@<name> <brief>`, waking the worker immediately. Every brief MUST specify:

1. **Ownership & Boundaries**: Exact files/directories it owns and what it must NOT touch (or note that it is isolated in `workspace: "worktree"` and must `git commit` its changes before finishing).
2. **Concrete Contract**: Function signatures, CLI flags, schemas, Python/runtime constraints, and edge cases peers depend on.
3. **Verification & Visual Evidence**: Exact test command to run. For UI/frontend tasks, instruct workers to capture screenshots and include `Screenshot: /abs/path/to/file.png | Short caption (max 10 words)` on its own line so it populates the visual `timeline`!
4. **Handoff Target**: Tell authors to report `@verifier [done] <summary>` (not `@coordinator`), and tell `@verifier` to report bugs directly to `@<author>` and only tag `@coordinator [done] <full test report>` once everything passes.

---

## 5. Board, `#seq` Point-Reads, Failover & Observability Discipline

- **`@name` Is a Doorbell, Never a CC**:
  - Waiting agents consume zero tokens until a post mentions `@<name>`, `@<group-prefix>`, `@#<subscribed-channel>`, or `@all`.
  - Never tag `@worker` just to say "thanks" or "acknowledged"—that triggers another background CLI execution turn!
- **Cite `#seq` & Use Exact Point-Reads (`seqs=[...]`)**:
  - Write `"Follow the schema in #3"` instead of pasting 50 lines again.
  - Fetch cited messages selectively with `read_board(seqs=[4, 9])` (`agent-swarm read --seq 4 --seq 9`) to prevent context bloat.
  - Messages over `8000` characters are automatically offloaded to `.swarm/artifacts/*.md` (and indexed in `timeline`) while preserving all `@mentions` across the full message.
- **Cross-Driver Migration, Quota Failover & Self-Repair**:
  - Configure `quota_fallback` (`swarm(action="model", quota_fallback="claude,gemini")` or `SWARM_QUOTA_FALLBACK=claude,gemini`) for automatic 429 driver failover with warm Handoff Memory (`[quota-failover]`).
  - Run `swarm(action="doctor", repair=True)` (`agent-swarm doctor --repair`) if you suspect missing CLI binaries, stale daemon PIDs, or orphaned crashed workers.
- **Never Poll in a Busy Loop**:
  - Always block on `swarm_wait(since=<highest_read_seq>)` (`agent-swarm wait --as coordinator --since <highest_read_seq>`), or run `agent-swarm supervise --driver codex --notify` for long unattended runs.

---

## 6. Mixing Spawned Workers & External Joined Terminals

Interactive human or CLI agent terminals can join the exact same board room alongside background auto-spawned workers:

```bash
agent-swarm join reviewer
# or launch an interactive agent directly bound to that swarm identity:
agent-swarm join reviewer -- codex
```

---

## 7. Standard Coordinator Lifecycle Checklist

1. **Recon & Design**: Check environment (`doctor` if unsure), inspect repo layout, and either apply `swarm.toml` / a `preset` or split work into 2–6 non-overlapping author slices + 1 `verifier`.
2. **Initialize Board, Title, Channels, & Plan**:
   - Set `title`, create topic channels, and publish `plan` (`goal` + `threads`).
   - Surface the `open_board` Web Dashboard URL (live board, Diff & 1-click Merge, Live Logs, Interrupt/Steer, Visual Timeline, Doctor, and `swarm.toml` Export/Apply) to the user.
3. **Spawn Roster (Using `worktree` & `fork` Where Appropriate)**:
   - Add `verifier` and authors (`workspace="worktree"` whenever two authors could collide on files or git index state; `fork="<member>"` when branching off an existing investigation).
4. **Coordinate, Steer & Monitor**:
   - Park on `swarm_wait(since=last_read_seq, mentions_only=True)`.
   - Use `read_board(seqs=[...])` for targeted lookups, `logs` to inspect worker output, `interrupt` (`--steer`) to redirect active workers mid-turn, and `doctor(repair=True)` if any process crashed.
5. **Inspect `diff` & `timeline`, Then Merge Worktrees Before Killing Workers (CRITICAL)**:
   - Review UI deliverables via `swarm(action="timeline")` and code via `swarm(action="diff", name=...)` / `agent-swarm diff <name>`.
   - Run `merge` (`swarm(action="merge", name=...)` / `agent-swarm merge <name>`) **before** `kill`! (`kill` permanently deletes the worktree directory, and killed names cannot be reused.)
6. **Final Verification & Teardown**:
   - Run a final sanity check (`git status`, test suite), optionally export `swarm.toml` if the user wants a reusable template, `kill` remaining active workers, run `agent-swarm down`, and summarize the result.
