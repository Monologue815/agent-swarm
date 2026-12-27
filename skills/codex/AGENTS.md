# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template

This guide covers:
1. **Zero-configuration installation** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. What `[mcp_servers.agent_swarm.env]` and dual-directory skills (`~/.agents/skills/` + `~/.codex/skills/`) solve for macOS desktop apps.
3. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, **Heterogeneous Team Presets**, and **Multi-Terminal `join` mode**.

---

## Part 1: Install from GitHub or Local Checkout

```bash
# Option A — Clone from GitHub (zero pip dependencies, runs on macOS /usr/bin/python3 3.9+)
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm install codex --write

# Option B — Install globally via pipx
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write

# Option C — Run directly via uvx
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

*(Omit `--write` on any `install` command to preview the exact TOML diff and target paths safely without modifying disk; pass `--scope project --write` to install skills into `<repo>/.agents/skills/` and `<repo>/.codex/skills/`.)*

---

## Part 2: OpenAI Codex App (`Codex.app`) Zero-Config Desktop Integration

**OpenAI Codex App (`Codex.app` on macOS)** and **`codex` CLI** read the exact same `~/.codex/config.toml` and user skill folders. However, macOS GUI apps launched from Finder/Dock inherit a minimal system `PATH` (`/usr/bin:/bin:/usr/sbin:/sbin`) that normally misses `/opt/homebrew/bin` (`codex`, `claude`, `git`, `node`, `python3`).

Running `agent-swarm install codex --write` solves every desktop edge case automatically:

1. **GUI-Safe `[mcp_servers.agent_swarm.env]` Injection**:
   Merges a sanitized `PATH` (including `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`, `~/.cargo/bin`, and `agent-swarm/bin`) plus `PYTHONUNBUFFERED = "1"` directly into `~/.codex/config.toml`:
   ```toml
   [mcp_servers.agent_swarm]
   command = "/Users/monologue/Documents/Swarm/bin/agent-swarm"
   args = ["mcp"]

   [mcp_servers.agent_swarm.env]
   PATH = "/Users/monologue/Documents/Swarm/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:..."
   PYTHONUNBUFFERED = "1"
   ```
2. **`/Applications/Codex.app` Binary Auto-Discovery**:
   Even if you only installed `Codex.app` and never symlinked `codex` into `/usr/local/bin`, `CodexAdapter` automatically probes `/Applications/Codex.app/Contents/Resources/codex` (and `MacOS/codex`, `Resources/bin/codex`, `~/Applications/Codex.app/...`) when spawning background headless workers!
3. **Dual Skill Directory Installation (`~/.agents/skills/` + `~/.codex/skills/`)**:
   Writes `swarm/SKILL.md` and `swarm-worker/SKILL.md` to **both** `~/.agents/skills/` and `~/.codex/skills/` (or `.agents/skills/` and `.codex/skills/` for `--scope project`), so every release of Codex App and Codex CLI discovers `/swarm` out of the box.

Restart `Codex.app` (or open a new thread) after running `install codex --write`, then type `/swarm <your goal>` in any project!

---

## Part 3: Ready-to-Copy `AGENTS.md` Template

Copy the block below into your project's `AGENTS.md` (or `~/.codex/AGENTS.md`):

```markdown
# Multi-Agent Swarm Mode (`/swarm`)

Whenever the user starts a prompt with `/swarm`, asks to "run a swarm", or requests parallel multi-agent execution across modules/worktrees, switch from solo execution to **Swarm Coordination** using `agent-swarm`.

## 1. Choose Your Access Mode Automatically

Check whether the `agent_swarm` MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`) are available in this session:

- **Mode A — MCP Mode (Preferred in Codex App & Codex CLI when MCP is loaded)**:
  1. Load the `swarm` skill (`~/.agents/skills/swarm/SKILL.md`, `~/.codex/skills/swarm/SKILL.md`, or `.agents/skills/swarm/SKILL.md`).
  2. Either launch a heterogeneous preset in one call:
     - `swarm(action="preset", preset="codex-claude-cross", task="...")` (Codex worktree author + Claude Code verifier)
     - `swarm(action="preset", preset="parallel-fullstack", task="...")`
     - `swarm(action="preset", preset="review-council", task="...")`
     OR custom-design the swarm via `swarm(action="title", title="...")`, `swarm(action="plan", plan={...})`, and `swarm(action="add", name="...", driver="codex", workspace="inherit"|"worktree", brief="...")`.
  3. Coordinate via `post_message`, `read_board`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  4. Use `swarm(action="logs", name="...")` to inspect live worker output if a worker is slow or reports `[error]`.
  5. Always inspect worktree changes with `swarm(action="diff", name="...")` and land via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable)**:
  Use the `agent-swarm` CLI directly via bash commands:
  ```bash
  # Quick preset launch (e.g., Codex implementer in worktree + Claude independent verifier):
  agent-swarm preset apply codex-claude-cross --task "Add JWT refresh endpoint and unit tests"

  # Or custom decomposition:
  agent-swarm init --title "Parallel feature build"
  agent-swarm up
  agent-swarm add verifier --driver codex --brief "Own tests/. Wait for @api and @ui [done], run tests, report bugs to authors or @coordinator [done]."
  agent-swarm add api --driver codex --workspace worktree --brief "Own src/api/. Commit changes in worktree and post @verifier [done] summary."
  agent-swarm add ui --driver codex --workspace worktree --brief "Own src/ui/. Commit changes in worktree and post @verifier [done] summary."

  # Wait, monitor logs, review git diffs, merge worktrees, and clean up:
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm logs api --lines 80
  agent-swarm diff api
  agent-swarm merge api && agent-swarm kill api
  agent-swarm diff ui
  agent-swarm merge ui && agent-swarm kill ui
  agent-swarm kill verifier
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  If this Codex session was launched via `agent-swarm join <name> -- codex` (or `$SWARM_AGENT_NAME` is set to a worker name):
  1. Load the `swarm-worker` skill.
  2. Read unread tasks for `$SWARM_AGENT_NAME` (`read_board` or `agent-swarm read --as "$SWARM_AGENT_NAME"`).
  3. Touch ONLY your assigned files/worktree, commit cleanly if in a worktree, post `@verifier [done] <summary>`, and park on `swarm_wait` / `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq>`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `workspace="worktree"` (`--workspace worktree`) when slices touch adjacent files, inspect `diff`, and always `merge` before `kill`.
2. **Doorbell Discipline**: `@name` wakes that agent and costs a turn—never CC agents unnecessarily or post empty `"acknowledged"` replies.
3. **Cite `#seq`**: Refer to earlier board messages by `#seq` (`#3`, `#8`) rather than pasting duplicates.
4. **Peer-to-Peer Verification**: Authors hand off to `@verifier` with `[done]`; `@verifier` reports defects directly to `@<author>` and tags `@coordinator [done]` only when verification passes.
```

---

## Part 4: Multi-Terminal Interactive Codex Workflow (`join` Mode)

Open 3–4 terminals (or combine `Codex.app` as Coordinator with interactive CLI workers and the Live Browser Dashboard):

```bash
# Terminal 1 — Start Swarm Daemons & Open Live Browser Dashboard (Diff Viewer + Live Logs + Presets)
agent-swarm init --title "Multi-Terminal Refactor"
agent-swarm up
agent-swarm web

# Terminal 2 — Join an Interactive Codex Session as @backend
agent-swarm join backend --channel core -- codex

# Terminal 3 — Join an Interactive Claude (or Codex) Session as @verifier
agent-swarm join verifier -- claude

# Codex.app (or Terminal 4) — Coordinator
# Prompt: "/swarm Coordinate @backend and @verifier (already joined on the board) to refactor auth."
```
