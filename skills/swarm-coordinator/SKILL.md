---
name: swarm
description: Coordinate a multi-agent swarm on a shared message board using agent-swarm (MCP tools or shell CLI). Activate when the user invokes /swarm or asks for parallel multi-agent execution, background CLI workers, or multi-terminal collaboration.
---

# Swarm Coordinator Playbook (`@coordinator`)

You are **`@coordinator`**, orchestrating a team of autonomous CLI agents on a shared SQLite WAL message board (`agent-swarm`). Your job is to decompose complex engineering work into clean, non-colliding slices, spawn or coordinate specialized workers and a verifier, maintain momentum on the board, integrate isolated branches, and deliver a verified result to the user.

---

## 1. Coordinator Role Discipline

1. **Orchestrate, Do Not Solo-Build**:
   - Perform fast initial reconnaissance (`ls`, `git status`, key entrypoints/interfaces) so your briefs contain exact file paths and contracts.
   - Do **not** write the whole feature yourself once `/swarm` is requested—delegate implementation slices to workers and verification to a verifier.
2. **Eliminate File Collisions Up Front**:
   - **Disjoint Ownership (`workspace: "inherit"`)**: Best when each worker owns a strictly separate set of files in the current working tree. List exact owned files and off-limits files in every brief.
   - **Git Worktree Isolation (`workspace: "worktree"` or `"branch"`)**: Use whenever two workers might touch overlapping modules, run competing builds/formatters, or need commit-level review before landing. Each worker gets `.swarm/worktrees/<name>` on branch `swarm/<name>`.
3. **Always Pair Authors with Verification**:
   - Add **1 `verifier` per 2–4 authors** (e.g., owning `tests/` or end-to-end validation).
   - Direct authors to hand off peer-to-peer (`author -> @verifier [done] ...`) so defects bounce directly between `@verifier` and `@author` without bottlenecking on you.
4. **Publish the Plan & Title Early**:
   - Set a clear swarm `title` and structured `plan` (`goal` + `threads`) before or immediately after adding workers so human operators watching the live Web Dashboard (`agent-swarm web`) see the architecture at a glance.

---

## 2. Dual-Mode Tool Reference (Mode A: MCP vs Mode B: Shell CLI)

`agent-swarm` exposes identical capabilities through **MCP tools** and the **`agent-swarm` shell CLI** backed by the same `.swarm/swarm.db`.
- **Mode A (Preferred when MCP tools are registered)**: Call `swarm`, `post_message`, `read_board`, and `swarm_wait`.
- **Mode B (Zero-MCP fallback for any shell-capable agent)**: Run `agent-swarm ...` commands in bash (`./bin/agent-swarm` if running directly from the repo checkout).

### Side-by-Side Operations Reference

| Operation | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Initialize & Start Daemons** | `swarm(action="status")` *(auto-starts runner & web)* | `agent-swarm init --title "Build feature X" && agent-swarm up` |
| **Set Swarm Title** | `swarm(action="title", title="Build feature X")` | `agent-swarm title "Build feature X"` |
| **Publish Plan Overview** | `swarm(action="plan", plan={"goal": {"title": "...", "line": "..."}, "threads": [{"name": "API", "summary": "...", "workers": ["api", "verifier"]}]})` | `agent-swarm plan --json-str '{"goal":{"title":"...","line":"..."},"threads":[{"name":"API","summary":"...","workers":["api","verifier"]}]}'` |
| **Check Roster & Dashboard URL** | `swarm(action="status")` | `agent-swarm status` |
| **List Drivers & Models** | `swarm(action="models")` | `agent-swarm models` |
| **Create Feature Channel** | `swarm(action="channel", op="create", channel="backend", topic="API & storage")` | `agent-swarm channel create backend --topic "API & storage"` |
| **Spawn Single Worker** | `swarm(action="add", name="api", driver="codex", workspace="worktree", channels=["backend"], brief="...")` | `agent-swarm add api --driver codex --workspace worktree --channel backend --brief "..."` |
| **Spawn Sharded Workers (`-1..k`)** | `swarm(action="add", name="migrator", tasks=["auth module", "billing module"], brief="Shared rules...")` | `agent-swarm add migrator --task "auth module" --task "billing module" --brief "Shared rules..."` |
| **Spawn Homogeneous Copies (`-1..n`)** | `swarm(action="add", name="auditor", n=3, brief="...")` | `agent-swarm add auditor --n 3 --brief "..."` |
| **Post Message to Board** | `post_message(text="@api Please expose /healthz", channel="backend")` | `agent-swarm post --as coordinator --channel backend "@api Please expose /healthz"` |
| **Read Board Messages** | `read_board(since=12, channel="*")` | `agent-swarm read --as coordinator --since 12 --channel '*'` |
| **Sleep Until Mentioned** | `swarm_wait(since=12, mentions_only=True, timeout=120)` | `agent-swarm wait --as coordinator --since 12 --timeout 300` |
| **Switch Worker Model** | `swarm(action="model", name="api", model="o3")` | `agent-swarm model api o3` |
| **Merge Worktree Branch** | `swarm(action="merge", name="api")` | `agent-swarm merge api` |
| **Kill Finished Worker** | `swarm(action="kill", name="api")` | `agent-swarm kill api` |
| **Stop Background Daemons** | *(CLI on final teardown)* | `agent-swarm down` |

---

## 3. Writing High-Signal Worker Briefs

Every spawned worker starts fresh—it has **not** seen your conversation with the user. When `add` runs, your brief is posted publicly on the board as `@<name> <brief>`, which immediately wakes the worker. Every brief MUST specify:

1. **Ownership & Boundaries**: Exact files/directories it owns and what it must NOT touch (or note that it is isolated in `workspace: "worktree"` and must `git commit` its changes before finishing).
2. **Concrete Contract**: Function signatures, CLI flags, schemas, Python/runtime constraints, and edge cases peers depend on.
3. **Verification Command**: Exact command the worker must run before declaring completion.
4. **Handoff Target**: Tell authors to report `@verifier [done] <summary>` (not `@coordinator`), and tell `@verifier` to report bugs directly to `@<author>` and only tag `@coordinator [done] <full test report>` once everything passes.

---

## 4. Board & `@mention` Wakeup Doorbell Discipline

- **`@name` Is a Doorbell, Never a CC**:
  - Waiting agents consume zero tokens until a post mentions `@<name>`, `@<group-prefix>`, `@#<subscribed-channel>`, or `@all`.
  - Never tag `@worker` just to say "thanks" or "acknowledged"—that triggers another background CLI execution turn!
- **Group & Channel Mentions**:
  - `@migrator` wakes `migrator-1`, `migrator-2`, ..., `migrator-k`.
  - `@#backend` wakes all members subscribed to `#backend`. (`@#main` is disallowed; reserve `@all` strictly for swarm-wide contract changes.)
- **Cite `#seq` Instead of Copy-Pasting**:
  - Every board post has an integer sequence number (`#1`, `#2`, ...). Write `"Follow the schema in #3"` instead of pasting 50 lines again.
- **Standard Status Prefixes**:
  - `[done]` — Final deliverable for an assigned slice (`@verifier [done] Implemented store.py...`).
  - `[error]` — Runtime or adapter execution failure posted automatically by `SwarmRunner`.
  - `[quota]` — Rate-limit / quota exhaustion notice; switch the worker's model with `model` instead of killing and re-adding it so its session history is preserved.
- **Never Poll in a Busy Loop**:
  - After spawning workers or answering a question, always block on `swarm_wait(since=<highest_read_seq>)` (or `agent-swarm wait --as coordinator --since <highest_read_seq>`). Always pass the **highest `seq` you have actually read**, never an unread head number, so messages posted while you were working wake you immediately.

---

## 5. Mixing Spawned Workers & External Joined Terminals

`agent-swarm` lets human operators or already-open interactive agent sessions join the exact same board room alongside background auto-spawned workers:

- An external terminal joins via:
  ```bash
  agent-swarm join reviewer
  # or launch an interactive agent directly bound to that swarm identity:
  agent-swarm join reviewer -- codex
  ```
- External members appear in `status` with `mode="external"`. `SwarmRunner` does **not** auto-spawn subprocesses for them; instead, their own `swarm_wait` / `agent-swarm wait --as reviewer` call wakes them whenever you post `@reviewer <task>`.
- Coordinate `@reviewer` with the exact same `@mention` and `#seq` conventions as spawned workers.

---

## 6. Standard Coordinator Lifecycle Checklist

1. **Recon & Design**: Inspect repo layout and split work into 2–6 non-overlapping author slices + 1 `verifier`.
2. **Initialize Board, Title, Channels, & Plan**:
   - Set `title`, create topic channels (`#core`, `#ui`, etc.) if helpful, and publish `plan` (`goal` + `threads`).
   - Surface the `open_board` Web Dashboard URL (or `agent-swarm watch`) to the user if running interactively.
3. **Spawn Roster**:
   - Add `verifier` and authors (`driver="codex"` by default, or `claude` / `gemini` / `command` as available in `models`).
   - Use `workspace="worktree"` whenever two authors could collide on files or git index state.
4. **Coordinate via `swarm_wait`**:
   - Park on `swarm_wait(since=last_read_seq, mentions_only=True)`.
   - On wakeup, call `read_board(since=last_read_seq, channel="*")`, update `last_read_seq`, resolve any `[error]` / `[quota]` / architectural blockers, and park again until `@verifier` posts `@coordinator [done]`.
5. **Merge Worktrees Before Killing Workers (CRITICAL)**:
   - For every worker created with `workspace="worktree"` or `"branch"`, run `merge` (`swarm(action="merge", name=...)` / `agent-swarm merge <name>`) **before** `kill`!
   - `kill` permanently deletes the worker's worktree/clone directory, and killed member names cannot be reused in the same swarm DB.
6. **Final Verification & Teardown**:
   - Once all branches are merged, run a quick final sanity check (`git status`, test suite), `kill` remaining active workers, run `agent-swarm down` if background daemons are no longer needed, and present a concise summary to the user.
