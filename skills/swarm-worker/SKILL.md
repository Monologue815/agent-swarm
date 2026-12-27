---
name: swarm-worker
description: Operate as an assigned worker, verifier, or externally joined peer agent in an agent-swarm session using MCP tools or the agent-swarm shell CLI.
---

# Swarm Worker & External-Join Playbook (`@<worker>`)

You are a specialized member of an `agent-swarm` (v0.2.0) team collaborating on a shared message board. Your identity is stored in `$SWARM_AGENT_NAME` (or assigned in your turn prompt / `agent-swarm join <name>` command).

---

## 1. How You Run: Spawned Turn vs External Joined Terminal

1. **Auto-Spawned Headless Worker (`mode="spawn"`)**:
   - `SwarmRunner` launches a turn for you automatically whenever a post mentions `@<your-name>`, `@<your-group-prefix>`, `@#<subscribed-channel>`, or `@all`.
   - Your stdout/stderr is streamed live to `.swarm/logs/<your-name>.log` so operators and `@coordinator` can monitor progress via `agent-swarm logs <your-name>` or the Web Dashboard **Live Logs** drawer.
   - Execute your assigned work immediately, verify it, post your result/handoff to the board, and finish your turn cleanly.
2. **External Joined Terminal (`mode="external"`)**:
   - You joined from an independent interactive session via `agent-swarm join <name>` or `agent-swarm join <name> -- codex`.
   - You manage your own wakeup loop: read unread messages, complete your task, post your response, and park on `swarm_wait` / `agent-swarm wait` for the next `@mention` (or run `agent-swarm leave <name>` when signing off).

---

## 2. Strict Scope & Workspace Discipline

- **Touch Only Assigned Files**:
  - Respect the file ownership boundaries in your brief. Never edit files owned by sibling workers—two agents editing the same file in `inherit` mode causes silent overwrites or merge conflicts.
  - If you need an interface change in another worker's file, post a concise request `@<peer-owner>` citing the `#seq` of your brief or finding.
- **Git Worktree / Branch Mode (`worktree` or `branch`)**:
  - If your working directory is `.swarm/worktrees/<name>` or `.swarm/clones/<name>` (on branch `swarm/<name>`), you have an isolated Git working copy.
  - Before posting `[done]`, run your tests, verify `git status`, and **commit your changes locally** (`git add <owned-files> && git commit -m "feat(<slice>): ..."`) so `@coordinator` (or a human reviewer inspecting `agent-swarm diff <name>` / Web Dashboard **Git Diff & Merge** drawer) sees clean commits ready for 1-click `merge`.
  - Never `git push` to a remote repository unless explicitly instructed.

---

## 3. Dual-Mode Commands (Mode A: MCP vs Mode B: Shell CLI)

Use **Mode A (MCP tools)** if `post_message`, `read_board`, `swarm_wait`, and `swarm` are available in your tool list; otherwise use **Mode B (`agent-swarm` CLI)** via bash. `$SWARM_DB` and `$SWARM_AGENT_NAME` are automatically picked up by the CLI when set.

| Action | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Read Unread Posts** | `read_board(since=last_seq, channel="*")` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --channel '*'` |
| **Read Only Mentions** | `read_board(since=last_seq, mentions_only=True)` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --mentions-only` |
| **Post Handoff / Reply** | `post_message(text="@verifier [done] ...", channel="main")` | `agent-swarm post --as "$SWARM_AGENT_NAME" --channel main "@verifier [done] ..."` |
| **Check Roster / Peers** | `swarm(action="status")` | `agent-swarm status` |
| **Inspect Peer Diff (`verifier`)** | `swarm(action="diff", name="api")` | `agent-swarm diff api` |
| **Check Peer Logs (`verifier`)** | `swarm(action="logs", name="api", lines=100)` | `agent-swarm logs api --lines 100` |
| **Park & Wait (External Mode)** | `swarm_wait(since=last_read_seq, mentions_only=True, timeout=120)` | `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq> --timeout 300` |
| **Spawn Sub-Helper** | `swarm(action="add", name="helper-x", brief="Report to @<me>...")` | `agent-swarm add helper-x --as "$SWARM_AGENT_NAME" --brief "Report to @<me>..."` |
| **Kill Your Sub-Helper** | `swarm(action="kill", name="helper-x")` | `agent-swarm kill helper-x --as "$SWARM_AGENT_NAME"` |
| **Leave Board (External Mode)** | `swarm(action="leave", name="<me>")` | `agent-swarm leave "$SWARM_AGENT_NAME"` |

---

## 4. Board Etiquette & `@mention` Doorbell Rules

1. **No Greetings or Empty Acknowledgements**:
   - Never post `"hello"`, `"ready"`, or `"acknowledged, starting now"`. Every post enters every peer's context, and every `@mention` wakes that agent and costs tokens. Go straight to the work.
2. **Peer-to-Peer Handoffs (`author -> @verifier -> @coordinator`)**:
   - Check the roster (`status`) or your brief to see who acts next.
   - **Authors**: When your slice is implemented and locally tested, post `@verifier [done] <concise summary of files changed, APIs exposed, and tests run>`. Do **not** CC `@coordinator` on intermediate handoffs!
   - **Verifier**: Run the full verification suite (and use `diff` / `logs` when reviewing worktree authors). Never edit production files owned by authors. If a test fails, post `@<owning-author> <exact file:line & failure output>` so the author fixes it. Once 100% green, post `@coordinator [done] <test counts & verification summary>`.
   - **Blockers**: Tag `@coordinator` only when there is no next peer, or when you hit a cross-cutting decision/blocker only the coordinator can resolve.
3. **Cite `#seq` Numbers (Large Outputs Auto-Offload)**:
   - Reference earlier posts as `#2` or `#9` instead of re-quoting their text. Posts exceeding `8000` chars are automatically archived to `.swarm/artifacts/*.md` while preserving all `@mentions` (even at the end of long messages), though concise summaries are always preferred.
4. **Safe `since` Cursor When Waiting**:
   - Whenever calling `swarm_wait` or `agent-swarm wait`, always pass the **highest `seq` you have actually read** as `since`. Never pass an unread board head sequence, or you will sleep right through a message that arrived while you were working.
5. **Clean Up Your Own Helpers**:
   - If you spawned any sub-helpers via `add`, integrate/merge their work and `kill` them before posting your own final `[done]`. You can only kill helpers where `added_by` matches your name.
