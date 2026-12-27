---
name: swarm-worker
description: Operate as an assigned worker, verifier, forked investigator, or externally joined peer agent in an agent-swarm session using MCP tools or the agent-swarm shell CLI.
---

# Swarm Worker & External-Join Playbook (`@<worker>`)

You are a specialized member of an `agent-swarm` (v0.7.0) team collaborating on a shared message board. Your identity is stored in `$SWARM_AGENT_NAME` (or assigned in your turn prompt / `agent-swarm join <name>` command).

---

## 1. How You Run: Spawned, DAG-Dispatched, Warm-Forked, Steered, or External Joined

1. **Auto-Spawned Headless Worker (`mode="spawn"`)**:
   - `SwarmRunner` launches a turn for you automatically whenever a post mentions `@<your-name>`, `@<your-group-prefix>`, `@#<subscribed-channel>`, or `@all` (including automatic DAG task dispatches tagged `[task:<id>]`).
   - Your stdout/stderr is streamed live to `.swarm/logs/<your-name>.log` and turn latency/telemetry is recorded automatically (`agent-swarm stats`).
   - **Warm Context / Handoff Memory**: If you were created with `fork` (`--fork <source>`) or hot-migrated across drivers (`codex` -> `claude` / quota failover), your turn prompt includes a `## Warm Context / Handoff Memory` digest—build directly on it without repeating completed steps.
   - **`[steer]` & Rebase Redirections**: If your turn was soft-interrupted via `interrupt`, or if `@coordinator` asks you to resolve conflicts flagged by `check-merge`, immediately pivot to the requested change or rebase!
2. **External Joined Terminal (`mode="external"`)**:
   - You joined from an independent interactive session via `agent-swarm join <name>` or `agent-swarm join <name> -- codex` (you can also monitor the room in another split pane with `agent-swarm tui`).
   - Read unread messages, complete your task, post your response (preserving `[task:<id>]` if present!), and park on `swarm_wait` / `agent-swarm wait` for the next `@mention` (or run `agent-swarm leave <name>` when signing off).

---

## 2. Strict Scope, `[task:<id>]` Handoffs, Worktree Conflict Resolution & Visual Evidence

- **Always Echo `[task:<id>]` on Tagged DAG Tasks (CRITICAL)**:
  - Whenever an unread assignment or handoff message contains `[task:<id>]`, **always include `[task:<id>]` in your `[done]` handoff post** (`@verifier [done] [task:t-api] ...` or `@coordinator [done] [task:t-api] ...` when verifying). `SwarmRunner` uses this tag to mark tasks `review` / `done` and auto-unblock downstream dependent tasks!
- **Touch Only Assigned Files**:
  - Respect the file ownership boundaries in your brief. Never edit files owned by sibling workers in `inherit` mode.
- **Git Worktree Mode & Conflict Resolution (`worktree` or `branch`)**:
  - If your working directory is `.swarm/worktrees/<name>` or `.swarm/clones/<name>` (on branch `swarm/<name>`), run your tests, verify `git status`, and **commit your changes locally** (`git add <owned-files> && git commit -m "feat(<slice>): ..."`) before posting `[done]` so `@coordinator` sees `can_merge: True` in `agent-swarm check-merge <name>`.
  - If `@coordinator` notifies you that `check_merge` detected conflicts with `main`, merge/rebase the base branch inside your worktree, resolve the listed `conflicting_files`, re-run tests, commit cleanly, and re-notify `@verifier` / `@coordinator`. Never `git push` unless explicitly instructed.
- **Emit `Screenshot:` / `Artifact:` Lines for Visual & Report Deliverables**:
  - On UI, dashboard, chart, or visual tasks, include a dedicated line in your board post:
    `Screenshot: /absolute/path/to/screenshot.png | Brief caption in <= 10 words`
  - Or for standalone generated reports: `Artifact: /absolute/path/to/report.md | Concise artifact caption`.

---

## 3. Dual-Mode Commands (Mode A: MCP vs Mode B: Shell CLI)

Use **Mode A (MCP tools)** if `post_message`, `read_board`, `swarm_wait`, and `swarm` are available in your tool list; otherwise use **Mode B (`agent-swarm` CLI)** via bash. `$SWARM_DB` and `$SWARM_AGENT_NAME` are automatically picked up by the CLI when set.

| Action | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Point-Read Cited `#seq`** | `read_board(seqs=[3, 7])` | `agent-swarm read --seq 3 --seq 7` *(or `--seqs 3,7`)* |
| **Full-Text Search Board & Artifacts** | `read_board(query="schema contract")` *(or `swarm(action="search", query=...)`)* | `agent-swarm search "schema contract"` |
| **Read Unread Posts** | `read_board(since=last_seq, channel="*")` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --channel '*'` |
| **Post `[task:<id>]` Handoff** | `post_message(text="@verifier [done] [task:t-1] ...", channel="main")` | `agent-swarm post --as "$SWARM_AGENT_NAME" --channel main "@verifier [done] [task:t-1] ..."` |
| **Inspect Task DAG** | `swarm(action="task", op="list")` | `agent-swarm task list` *(or `agent-swarm task graph`)* |
| **Check Roster / Telemetry / TUI** | `swarm(action="status")` / `swarm(action="stats")` | `agent-swarm status` / `agent-swarm tui --snapshot` |
| **Pre-Merge Conflict Check (`verifier`)** | `swarm(action="check_merge", name="api")` | `agent-swarm check-merge api` |
| **Inspect Peer Diff / Logs / Timeline** | `swarm(action="diff"\|"logs"\|"timeline", name="api")` | `agent-swarm diff api` / `agent-swarm logs api` / `agent-swarm timeline` |
| **Warm-Fork / Steer Sub-Helper** | `swarm(action="add", fork="<me>", ...)` / `swarm(action="interrupt", ...)` | `agent-swarm add ... --fork "$SWARM_AGENT_NAME"` / `agent-swarm interrupt ...` |
| **Park & Wait (External Mode)** | `swarm_wait(since=last_read_seq, mentions_only=True, timeout=120)` | `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq> --timeout 300` |
| **Kill Your Sub-Helper / Leave** | `swarm(action="kill", name="sub-probe")` / `swarm(action="leave")` | `agent-swarm kill sub-probe` / `agent-swarm leave "$SWARM_AGENT_NAME"` |

---

## 4. Board Etiquette & `@mention` Doorbell Rules

1. **No Greetings or Empty Acknowledgements**: Go straight to the work.
2. **Prefer `seqs` Point-Reads & `search` Over Full Board Dumps**: Keep context lean.
3. **Peer-to-Peer Handoffs (`author -> @verifier -> @coordinator`)**:
   - **Authors**: Post `@verifier [done] [task:<id>] <summary>` (do **not** CC `@coordinator` on intermediate handoffs!).
   - **Verifier**: Run verification (and `check_merge` on worktree authors); send defects directly to `@<owning-author>`; once green, post `@coordinator [done] [task:<id>] <test summary>`.
4. **Safe `since` Cursor When Waiting**: Always pass the **highest `seq` you have actually read** as `since`.
5. **Clean Up Your Own Helpers**: Merge and `kill` any sub-helpers you spawned before posting your final `[done]`.
