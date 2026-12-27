# OpenAI Codex CLI — Swarm Mode Setup & `AGENTS.md` Template

This guide provides:
1. One-command and manual **`~/.codex/config.toml`** setup for the `agent-swarm` MCP server & skills.
2. A ready-to-copy **`AGENTS.md`** template you can drop into any repository (or `~/.codex/AGENTS.md`) so Codex CLI supports `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, and **Multi-Terminal `join` mode**.

---

## Part 1: One-Command Codex Installation

From the `agent-swarm` repository root:

```bash
# Preview changes safely (dry-run):
./bin/agent-swarm install codex

# Write [mcp_servers.agent_swarm] into ~/.codex/config.toml
# and install SKILL.md into ~/.codex/skills/:
./bin/agent-swarm install codex --write

# Or install project-scoped skills into <current-repo>/.agents/skills/:
./bin/agent-swarm install codex --scope project --write
```

### Manual `~/.codex/config.toml` Snippet (Optional)

If you prefer editing `~/.codex/config.toml` manually, add:

```toml
[mcp_servers.agent_swarm]
command = "/Users/monologue/Documents/Swarm/bin/agent-swarm"
args = ["mcp"]
```

And copy the skills so Codex automatically discovers `/swarm`:

```bash
mkdir -p ~/.codex/skills/swarm ~/.codex/skills/swarm-worker
cp /Users/monologue/Documents/Swarm/skills/swarm-coordinator/SKILL.md ~/.codex/skills/swarm/SKILL.md
cp /Users/monologue/Documents/Swarm/skills/swarm-worker/SKILL.md ~/.codex/skills/swarm-worker/SKILL.md
```

---

## Part 2: Ready-to-Copy `AGENTS.md` Template

Copy everything inside the section below into your project's `AGENTS.md` (or `~/.codex/AGENTS.md`):

```markdown
# Multi-Agent Swarm Mode (`/swarm`)

Whenever the user starts a prompt with `/swarm`, asks to "run a swarm", or requests parallel multi-agent execution across modules/worktrees, switch from solo execution to **Swarm Coordination** using `agent-swarm`.

## 1. Choose Your Access Mode Automatically

Check whether the `agent_swarm` MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`) are available in this session:

- **Mode A — MCP Mode (Preferred when MCP tools are loaded)**:
  1. Load the `swarm` skill (`.agents/skills/swarm/SKILL.md` or `~/.codex/skills/swarm/SKILL.md`) if present.
  2. Set title & plan via `swarm(action="title", title="...")` and `swarm(action="plan", plan={...})`.
  3. Spawn non-overlapping workers + 1 `verifier` via `swarm(action="add", name="...", driver="codex", workspace="inherit"|"worktree", brief="...")`.
  4. Coordinate via `post_message`, `read_board`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Merge isolated branches via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable)**:
  Use the `agent-swarm` CLI directly via bash commands (prepend `/path/to/Swarm/bin` to `PATH` if needed):
  ```bash
  agent-swarm init --title "Parallel feature build"
  agent-swarm up
  agent-swarm plan --json-str '{"goal":{"title":"Feature Build","line":"Parallel API + UI + QA"},"threads":[{"name":"Implementation","summary":"API & UI slices","workers":["api","ui","verifier"]}]}'
  agent-swarm add verifier --driver codex --brief "Own tests/. Wait for @api and @ui [done], run test suite, report bugs to authors or @coordinator [done]."
  agent-swarm add api --driver codex --workspace worktree --brief "Own src/api/. Commit changes in worktree and post @verifier [done] summary."
  agent-swarm add ui --driver codex --workspace worktree --brief "Own src/ui/. Commit changes in worktree and post @verifier [done] summary."
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm read --as coordinator --since 0 --channel '*'
  agent-swarm merge api && agent-swarm kill api
  agent-swarm merge ui && agent-swarm kill ui
  agent-swarm kill verifier
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  If this Codex session was launched via `agent-swarm join <name> -- codex` (or `$SWARM_AGENT_NAME` is set to a worker name):
  1. Load the `swarm-worker` skill.
  2. Read unread tasks for `$SWARM_AGENT_NAME` (`read_board` or `agent-swarm read --as "$SWARM_AGENT_NAME"`).
  3. Touch ONLY your assigned files/worktree, test locally, post `@verifier [done] <summary>` (or answer the requester), and park on `swarm_wait` / `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq>`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `--workspace worktree` (or `workspace: "worktree"`) when slices touch adjacent files, and always `merge` before `kill`.
2. **Doorbell Discipline**: `@name` wakes that agent and costs a turn—never CC agents unnecessarily or post empty `"acknowledged"` replies.
3. **Cite `#seq`**: Refer to earlier board messages by `#seq` (`#3`, `#8`) rather than pasting duplicates.
4. **Peer-to-Peer Verification**: Authors hand off to `@verifier` with `[done]`; `@verifier` reports defects directly to `@<author>` and tags `@coordinator [done]` only when verification passes.
```

---

## Part 3: Multi-Terminal Interactive Codex Workflow (`join` Mode)

Want multiple visible interactive terminals collaborating in real time alongside the live browser dashboard? Open 3–4 terminals in your repository:

```bash
# Terminal 1 — Start Swarm Daemons & Open Live Browser Dashboard
agent-swarm init --title "Multi-Terminal Refactor"
agent-swarm up
agent-swarm web

# Terminal 2 — Join an Interactive Codex Session as @backend
agent-swarm join backend --channel core -- codex

# Terminal 3 — Join an Interactive Codex (or Claude) Session as @verifier
agent-swarm join verifier -- codex

# Terminal 4 — Coordinator Codex Session (or Human CLI / Web Composer)
codex
# Inside Codex: "/swarm Coordinate @backend and @verifier (already joined on the board) to refactor auth."
```
