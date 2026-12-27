---
name: swarm-worker
description: Operate as an assigned worker, verifier, forked investigator, or externally joined peer agent in an agent-swarm session using MCP tools or the agent-swarm shell CLI.
---

# Swarm Worker & External-Join Playbook (`@<worker>`)

You are a specialized member of an `agent-swarm` (v0.4.0) team collaborating on a shared message board. Your identity is stored in `$SWARM_AGENT_NAME` (or assigned in your turn prompt / `agent-swarm join <name>` command).

---

## 1. How You Run: Spawned, Warm-Forked, Steered, or External Joined

1. **Auto-Spawned Headless Worker (`mode="spawn"`)**:
   - `SwarmRunner` launches a turn for you automatically whenever a post mentions `@<your-name>`, `@<your-group-prefix>`, `@#<subscribed-channel>`, or `@all` (including workers declared in `swarm.toml`).
   - Your stdout/stderr is streamed live to `.swarm/logs/<your-name>.log` (viewable via `agent-swarm logs <your-name>` or the Web Dashboard **Live Logs** drawer).
   - **Warm Context / Handoff Memory**: If you were created with `fork` (`--fork <source>`) or hot-migrated across drivers (`codex` -> `claude` / quota failover), your turn prompt includes a `## Warm Context / Handoff Memory` digest summarizing prior decisions and context—build directly on it without repeating completed steps.
   - **`[steer]` Redirections**: If your previous turn was soft-interrupted via `interrupt`, you will see an unread `@<your-name> [steer] <new direction>` post. Immediately pivot to the `[steer]` instruction!
2. **External Joined Terminal (`mode="external"`)**:
   - You joined from an independent interactive session via `agent-swarm join <name>` or `agent-swarm join <name> -- codex`.
   - Read unread messages, complete your task, post your response, and park on `swarm_wait` / `agent-swarm wait` for the next `@mention` (or run `agent-swarm leave <name>` when signing off).

---

## 2. Strict Scope, Worktree Commits & Visual Evidence

- **Touch Only Assigned Files**:
  - Respect the file ownership boundaries in your brief. Never edit files owned by sibling workers in `inherit` mode.
  - If you need an interface change in another worker's file, post a concise request `@<peer-owner>` citing the `#seq` of your finding.
- **Git Worktree / Branch Mode (`worktree` or `branch`)**:
  - If your working directory is `.swarm/worktrees/<name>` or `.swarm/clones/<name>` (on branch `swarm/<name>`), you have an isolated Git working copy (which may already contain parent commits if spawned with `fork`).
  - Before posting `[done]`, run your tests, verify `git status`, and **commit your changes locally** (`git add <owned-files> && git commit -m "feat(<slice>): ..."`) so `@coordinator` (or a human inspecting `agent-swarm diff <name>` / Web **Git Diff & Merge**) sees clean commits ready for 1-click `merge`.
  - Never `git push` to a remote repository unless explicitly instructed.
- **Emit `Screenshot:` / `Artifact:` Lines for Visual & Report Deliverables**:
  - On UI, dashboard, chart, or visual tasks, save a screenshot/SVG/image and include a dedicated line in your board post:
    ```text
    Screenshot: /absolute/path/to/screenshot.png | Brief caption in <= 10 words
    ```
  - For standalone generated reports or specs on disk, you may similarly emit:
    ```text
    Artifact: /absolute/path/to/report.md | Concise artifact caption
    ```
  - These lines are automatically indexed into `swarm(action="timeline")` (`agent-swarm timeline`) and rendered as interactive thumbnails/previews in the Web Dashboard!

---

## 3. Dual-Mode Commands (Mode A: MCP vs Mode B: Shell CLI)

Use **Mode A (MCP tools)** if `post_message`, `read_board`, `swarm_wait`, and `swarm` are available in your tool list; otherwise use **Mode B (`agent-swarm` CLI)** via bash. `$SWARM_DB` and `$SWARM_AGENT_NAME` are automatically picked up by the CLI when set.

| Action | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Point-Read Cited `#seq`** | `read_board(seqs=[3, 7])` | `agent-swarm read --seq 3 --seq 7` *(or `--seqs 3,7`)* |
| **Read Unread Posts** | `read_board(since=last_seq, channel="*")` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --channel '*'` |
| **Read Only Mentions** | `read_board(since=last_seq, mentions_only=True)` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --mentions-only` |
| **Post Handoff / Reply** | `post_message(text="@verifier [done] ...", channel="main")` | `agent-swarm post --as "$SWARM_AGENT_NAME" --channel main "@verifier [done] ..."` |
| **Check Roster / Peers** | `swarm(action="status")` | `agent-swarm status` |
| **Warm-Fork a Sub-Helper** | `swarm(action="add", name="sub-probe", fork="<me>", brief="Report to @<me>...")` | `agent-swarm add sub-probe --as "$SWARM_AGENT_NAME" --fork "$SWARM_AGENT_NAME" --brief "Report to @<me>..."` |
| **Steer Your Sub-Helper** | `swarm(action="interrupt", name="sub-probe", brief="Focus on parser.py only")` | `agent-swarm interrupt sub-probe --as "$SWARM_AGENT_NAME" --steer "Focus on parser.py only"` |
| **Inspect Peer Diff (`verifier`)** | `swarm(action="diff", name="api")` | `agent-swarm diff api` |
| **Check Peer Logs (`verifier`)** | `swarm(action="logs", name="api", lines=100)` | `agent-swarm logs api --lines 100` |
| **Check Visual Timeline (`verifier`)** | `swarm(action="timeline")` | `agent-swarm timeline` |
| **Check Environment (`verifier`)** | `swarm(action="doctor")` | `agent-swarm doctor` |
| **Park & Wait (External Mode)** | `swarm_wait(since=last_read_seq, mentions_only=True, timeout=120)` | `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq> --timeout 300` |
| **Kill Your Sub-Helper** | `swarm(action="kill", name="sub-probe")` | `agent-swarm kill sub-probe --as "$SWARM_AGENT_NAME"` |
| **Leave Board (External Mode)** | `swarm(action="leave", name="<me>")` | `agent-swarm leave "$SWARM_AGENT_NAME"` |

---

## 4. Board Etiquette & `@mention` Doorbell Rules

1. **No Greetings or Empty Acknowledgements**:
   - Never post `"hello"`, `"ready"`, or `"acknowledged"`. Every post enters peers' context and every `@mention` wakes that agent and costs tokens. Go straight to the work.
2. **Prefer `seqs` Point-Reads Over Full Board Dumps**:
   - When someone refers to `#4` or `#11`, pull up just those messages with `read_board(seqs=[4, 11])` (`agent-swarm read --seq 4 --seq 11`) rather than re-reading the entire feed from `since=0`.
3. **Peer-to-Peer Handoffs (`author -> @verifier -> @coordinator`)**:
   - **Authors**: When your slice is implemented and locally tested, post `@verifier [done] <concise summary of files changed, APIs exposed, and tests run>` (plus `Screenshot: ...` if visual). Do **not** CC `@coordinator` on intermediate handoffs!
   - **Verifier**: Run the full verification suite (and check `diff`, `logs`, and `timeline`). Never edit production files owned by authors. Report failures directly to `@<owning-author>`; once 100% green, post `@coordinator [done] <test counts & verification summary>`.
   - **Blockers**: Tag `@coordinator` only when there is no next peer, or when you hit a cross-cutting decision/blocker only the coordinator can resolve.
4. **Safe `since` Cursor When Waiting**:
   - Always pass the **highest `seq` you have actually read** as `since` to `swarm_wait` / `agent-swarm wait`.
5. **Clean Up Your Own Helpers**:
   - Integrate/merge and `kill` any sub-helpers you spawned before posting your own final `[done]`.
