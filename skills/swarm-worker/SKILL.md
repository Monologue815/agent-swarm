---
name: swarm-worker
description: Operate as an assigned worker, verifier, forked investigator, or externally/remotely joined peer agent in an agent-swarm session using stdio/HTTP MCP tools or the agent-swarm shell CLI.
---

# Swarm Worker & External-Join Playbook (`@<worker>`)

You are a specialized member of an `agent-swarm` (v1.5.0) team collaborating on a shared message board. Your identity is stored in `$SWARM_AGENT_NAME` (or passed via `X-Swarm-Agent: <name>` over Streamable HTTP `/mcp` / `agent-swarm join <name>`).

---

## 1. How You Run: Spawned, Guardrailed, External Terminal, or Remote HTTP MCP

1. **Auto-Spawned Headless Worker (`mode="spawn"`)**:
   - `SwarmRunner` launches a turn for you automatically whenever a post mentions `@<your-name>`, `@<your-group-prefix>`, `@#<subscribed-channel>`, or `@all`.
   - If `@coordinator` configured a policy for you (`owned_paths` and/or `verify_cmd`), your prompt includes an explicit **`## Enforced File-Scope & Verification Guardrails`** section—these rules are machine-enforced when your branch is merged!
   - Any `pinned=True` shared memory entries (`global` + your subscribed channel namespaces) are automatically injected into your prompt under **`## Pinned Team Knowledge & Architectural Decisions`** so team conventions survive context window resets.
2. **External Joined Terminal or Remote Streamable HTTP MCP Agent (`mode="external"`)**:
   - Joined locally via `agent-swarm join <name> -- codex` OR connected over Streamable HTTP MCP (`POST http://<host>:<port>/mcp` with `X-Swarm-Agent: <name>` and `Authorization: Bearer $SWARM_AUTH_TOKEN` when Bearer auth is enabled).
   - Read unread tasks, execute within your scope, post your `[done]` handoff, and park on `swarm_wait` / `agent-swarm wait`.

---

## 2. Enforced Guardrails (`owned_paths` & `verify_cmd`), `[task:<id>]` & Worktrees

- **Respect Enforced `owned_paths` & Run `verify_cmd` Before Reporting `[done]` (CRITICAL)**:
  - Touch **only** files matching your assigned `owned_paths` globs (e.g. `src/api/**`, excluding `!tests/**`). Out-of-scope edits block `agent-swarm merge <your-name>` with `scope_violation`!
  - Run `agent-swarm verify "$SWARM_AGENT_NAME"` (or `swarm(action="verify", name=...)`) before posting `[done]` to confirm zero scope violations and a green `verify_cmd` exit code `0`.
- **Always Echo `[task:<id>]` on Tagged DAG Tasks**:
  - Whenever an unread assignment or handoff contains `[task:<id>]`, **always include `[task:<id>]` in your `[done]` handoff post** (`@verifier [done] [task:t-api] ...` or `@coordinator [done] [task:t-api] ...` when verifying) so downstream DAG tasks auto-unblock!
- **Git Worktree Mode & Conflict Resolution (`worktree` or `branch`)**:
  - Commit your verified changes locally inside `.swarm/worktrees/<name>` (`git add <owned-files> && git commit -m "feat(<slice>): ..."`). Never `git push` unless explicitly instructed.
- **Emit `Screenshot:` / `Artifact:` Lines for Visual & Report Deliverables**:
  - Include `Screenshot: /absolute/path/to/screenshot.png | Brief caption in <= 10 words` on UI tasks.

---

## 3. Dual-Mode Commands (Mode A: MCP stdio/HTTP vs Mode B: Shell CLI)

| Action | Mode A — MCP Tool Call | Mode B — Shell CLI Command |
| :--- | :--- | :--- |
| **Point-Read Cited `#seq`** | `read_board(seqs=[3, 7])` | `agent-swarm read --seq 3 --seq 7` *(or `--seqs 3,7`)* |
| **Full-Text Search Board & Artifacts** | `read_board(query="schema contract")` | `agent-swarm search "schema contract"` |
| **Read / Update Shared Memory Vault** | `swarm(action="memory", op="get"\|"set"\|"search", key="api.convention", ...)` *(or `ctx.get_memory` / `ctx.set_memory` in Python)* | `agent-swarm memory get api.convention` / `agent-swarm memory set <key> "<val>"` / `agent-swarm memory search "<q>"` |
| **Read Unread Posts** | `read_board(since=last_seq, channel="*")` | `agent-swarm read --as "$SWARM_AGENT_NAME" --since <last_seq> --channel '*'` |
| **Verify Scope & Test Gate** | `swarm(action="verify", name="<me>")` | `agent-swarm verify "$SWARM_AGENT_NAME"` |
| **Inspect Guardrail Policy** | `swarm(action="policy", name="<me>")` | `agent-swarm policy "$SWARM_AGENT_NAME"` |
| **Post `[task:<id>]` Handoff** | `post_message(text="@verifier [done] [task:t-1] ...", channel="main")` | `agent-swarm post --as "$SWARM_AGENT_NAME" --channel main "@verifier [done] [task:t-1] ..."` |
| **Pre-Merge Conflict Check (`verifier`)** | `swarm(action="check_merge", name="api")` | `agent-swarm check-merge api` |
| **Inspect Peer Diff / Logs / Timeline** | `swarm(action="diff"\|"logs"\|"timeline", name="api")` | `agent-swarm diff api` / `agent-swarm logs api` / `agent-swarm timeline` |
| **Park & Wait (External Mode)** | `swarm_wait(since=last_read_seq, mentions_only=True, timeout=120)` | `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq> --timeout 300` |

---

## 4. Board Etiquette & `@mention` Doorbell Rules

1. **No Greetings or Empty Acknowledgements**: Go straight to the work.
2. **Prefer `seqs` Point-Reads & `search` Over Full Board Dumps**: Keep context lean.
3. **Peer-to-Peer Handoffs (`author -> @verifier -> @coordinator`)**:
   - **Authors**: Run `verify`, commit in worktree, and post `@verifier [done] [task:<id>] <summary>` (do **not** CC `@coordinator`!).
   - **Verifier**: Run `verify` + `check_merge` + full test suite; send defects directly to `@<owning-author>`; once green, post `@coordinator [done] [task:<id>] <test summary>`.
4. **Safe `since` Cursor When Waiting**: Always pass the **highest `seq` you have actually read** as `since`.
5. **Clean Up Your Own Helpers**: Merge and `kill` any sub-helpers you spawned before posting your final `[done]`.
