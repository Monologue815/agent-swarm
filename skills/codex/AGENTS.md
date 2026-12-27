# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v0.3.0`)

This guide covers:
1. **Zero-configuration installation** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. What `[mcp_servers.agent_swarm.env]` and dual-directory skills (`~/.agents/skills/` + `~/.codex/skills/`) solve for macOS desktop apps.
3. All **`v0.3.0` native-parity capabilities** (exact `#seq` point-reads, warm context & worktree `fork`, live `SIGINT` soft `interrupt --steer`, cross-driver hot migration & automatic quota failover, non-blocking `supervise --notify`, and Visual Screenshot/Artifact Timeline + MCP Resources).
4. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, **Supervisor mode**, and **Multi-Terminal `join` mode**.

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
   Writes `swarm/SKILL.md` and `swarm-worker/SKILL.md` to **both** `~/.agents/skills/` and `~/.codex/skills/` (or `.agents/skills/` and `.codex/skills/` for `--scope project`).
4. **Native MCP Resources (`v0.3.0`)**:
   Exposes `swarm://board/status`, `swarm://board/messages`, `swarm://board/timeline`, and `swarm://ui/dashboard` directly over MCP `resources/list` & `resources/read` alongside the 4 core tools (`swarm`, `post_message`, `read_board`, `swarm_wait`).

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
  2. Configure automatic cross-driver quota failover if multiple CLIs are installed:
     `swarm(action="model", quota_fallback="claude,gemini")`.
  3. Either launch a heterogeneous preset in one call:
     - `swarm(action="preset", preset="codex-claude-cross", task="...")` (Codex worktree author + Claude Code verifier)
     - `swarm(action="preset", preset="parallel-fullstack", task="...")`
     - `swarm(action="preset", preset="review-council", task="...")`
     OR custom-design the swarm via `swarm(action="title", title="...")`, `swarm(action="plan", plan={...})`, and `swarm(action="add", name="...", driver="codex", workspace="inherit"|"worktree", fork="<optional-parent>", brief="...")`.
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to soft-interrupt and steer a running worker mid-turn instead of killing it, and `swarm(action="logs", name="...")` to inspect live stdout/stderr.
  6. Review UI evidence via `swarm(action="timeline")`, inspect worktree changes via `swarm(action="diff", name="...")`, and land via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable, or for unattended `supervise`)**:
  Use the `agent-swarm` CLI directly via bash commands:
  ```bash
  # Configure automatic 429 quota failover chain and launch preset (or custom init/up/add):
  agent-swarm init --title "Parallel feature build"
  agent-swarm up
  agent-swarm model --quota-fallback claude,gemini

  agent-swarm add verifier --driver claude --brief "Own tests/. Wait for @api and @ui [done], check diff & timeline, run tests, report @coordinator [done]."
  agent-swarm add api --driver codex --workspace worktree --brief "Own src/api/. Commit in worktree and post @verifier [done] summary."
  agent-swarm add api-bench --driver codex --workspace worktree --fork api --brief "Fork @api context to benchmark latency."

  # Redirect an active worker mid-turn without killing it:
  agent-swarm interrupt api --steer "Include cursor pagination on GET /items"

  # Point-read specific #seq citations, check visual timeline, review diffs, and merge:
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm read --seq 4 --seq 8
  agent-swarm timeline
  agent-swarm diff api && agent-swarm merge api && agent-swarm kill api
  agent-swarm down

  # Optional: run non-blocking event-driven supervisor with macOS desktop notifications:
  agent-swarm supervise --driver codex --notify
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  If this Codex session was launched via `agent-swarm join <name> -- codex` (or `$SWARM_AGENT_NAME` is set to a worker name):
  1. Load the `swarm-worker` skill.
  2. Read unread tasks for `$SWARM_AGENT_NAME` (`read_board` or `agent-swarm read --as "$SWARM_AGENT_NAME"`), using `seqs` (`--seq`) for cited messages.
  3. Touch ONLY your assigned files/worktree, commit cleanly if in a worktree, include `Screenshot: /abs/path.png | Short caption` on UI tasks, post `@verifier [done] <summary>`, and park on `swarm_wait` / `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq>`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `workspace="worktree"`, inspect `diff`, and always `merge` before `kill`.
2. **Steer, Don't Kill**: Redirect active workers with `interrupt` (`--steer`) or migrate quota-limited workers with `model` (`--driver`) so context is preserved.
3. **Doorbell & `#seq` Discipline**: `@name` wakes that agent and costs a turn—never CC unnecessarily. Cite `#seq` numbers and use `read_board(seqs=[...])` (`read --seq`) to inspect specific posts cleanly.
4. **Peer-to-Peer Verification**: Authors hand off to `@verifier` with `[done]`; `@verifier` reports defects directly to `@<author>` and tags `@coordinator [done]` only when verification passes.
```

---

## Part 4: Multi-Terminal & Autonomous Supervisor Workflows

```bash
# Multi-Terminal Interactive Collaboration (`join` Mode):
agent-swarm init --title "Multi-Terminal Refactor" && agent-swarm up && agent-swarm web
agent-swarm join backend --channel core -- codex      # Terminal 2
agent-swarm join verifier -- claude                   # Terminal 3

# Or Event-Driven Autonomous Coordinator Loop (no MCP tool-call timeout ceiling, macOS notifications):
agent-swarm supervise --driver codex --notify --timeout 1800
```
