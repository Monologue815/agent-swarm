# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v0.4.0`)

This guide covers:
1. **Zero-configuration installation & `doctor` health check** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. **Declarative `swarm.toml`** team configuration (`config init|validate|apply|export` and `up --from-config swarm.toml`).
3. Full **`v0.4.0` capabilities** (Codex.app GUI-safe `PATH` & binary discovery, dual `~/.agents/skills/` + `~/.codex/skills/` install, `doctor --repair`, exact `#seq` point-reads, warm `fork`, live `SIGINT` `interrupt --steer`, automatic 429 quota failover, `supervise --notify`, and Visual Timeline + MCP Resources).
4. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, **Declarative `swarm.toml` mode**, and **Multi-Terminal `join` mode**.

---

## Part 1: Install & Verify with `doctor`

```bash
# Option A — Clone from GitHub (zero pip dependencies, runs on macOS /usr/bin/python3 3.9+)
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# Option B — Install globally via pipx
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write
agent-swarm doctor

# Option C — Run directly via uvx
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

`agent-swarm doctor` verifies Python/SQLite WAL health, Git repo & worktrees, detected CLI driver binaries (`codex` / `Codex.app`, `claude`, `gemini`), `~/.codex/config.toml` `[mcp_servers.agent_swarm.env]`, and dual skill installation (`~/.agents/skills/` + `~/.codex/skills/`). Pass `--repair` anytime to clean stale daemon PIDs or recover crashed worker states!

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
   `CodexAdapter` automatically probes `/Applications/Codex.app/Contents/Resources/codex` (and `MacOS/codex`, `Resources/bin/codex`, `~/Applications/Codex.app/...`) when spawning headless workers.
3. **Dual Skill Directory Installation (`~/.agents/skills/` + `~/.codex/skills/`)**:
   Writes `swarm/SKILL.md` and `swarm-worker/SKILL.md` to **both** `~/.agents/skills/` and `~/.codex/skills/` (or `.agents/skills/` and `.codex/skills/` for `--scope project`).
4. **Native MCP Resources**:
   Exposes `swarm://board/status`, `swarm://board/messages`, `swarm://board/timeline`, and `swarm://ui/dashboard` alongside the 4 core tools (`swarm`, `post_message`, `read_board`, `swarm_wait`).

---

## Part 3: Declarative `swarm.toml` Workflow (`v0.4.0`)

Check a reproducible `swarm.toml` into your repo so any teammate (or Codex session) can launch the entire multi-agent topology in one command:

```bash
# Generate a starter swarm.toml, validate it, and boot daemons + workers in one shot:
agent-swarm config init
agent-swarm config validate --file swarm.toml
agent-swarm up --from-config swarm.toml

# Or export an active ad-hoc swarm session into swarm.toml for reuse:
agent-swarm config export --file swarm.toml --overwrite
```

---

## Part 4: Ready-to-Copy `AGENTS.md` Template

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
  3. Bootstrap the team using one of three paths:
     - **Declarative `swarm.toml`** (if present in repo): `swarm(action="config", op="apply")`
     - **Built-in preset**: `swarm(action="preset", preset="codex-claude-cross"|"parallel-fullstack"|"review-council", task="...")`
     - **Custom decomposition**: `swarm(action="title", title="...")`, `swarm(action="plan", plan={...})`, and `swarm(action="add", name="...", driver="codex", workspace="inherit"|"worktree", fork="<optional-parent>", brief="...")`.
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to soft-interrupt and steer a running worker mid-turn, `swarm(action="logs", name="...")` for live output, and `swarm(action="doctor", repair=True)` to self-heal stale worker/daemon state.
  6. Review UI evidence via `swarm(action="timeline")`, inspect worktree changes via `swarm(action="diff", name="...")`, and land via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable, or for unattended `supervise`)**:
  Use the `agent-swarm` CLI directly via bash commands:
  ```bash
  # Check environment health or boot directly from declarative swarm.toml:
  agent-swarm doctor --repair
  agent-swarm up --from-config swarm.toml

  # Or custom init + quota failover + worktree workers:
  agent-swarm init --title "Parallel feature build" && agent-swarm up
  agent-swarm model --quota-fallback claude,gemini
  agent-swarm add verifier --driver claude --brief "Own tests/. Wait for @api [done], check diff & timeline, run tests, report @coordinator [done]."
  agent-swarm add api --driver codex --workspace worktree --brief "Own src/api/. Commit in worktree and post @verifier [done] summary."
  agent-swarm add api-bench --driver codex --workspace worktree --fork api --brief "Fork @api context to benchmark latency."

  # Steer mid-turn, point-read #seq citations, check timeline, inspect diff, merge, and export config:
  agent-swarm interrupt api --steer "Include cursor pagination on GET /items"
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm read --seq 4 --seq 8
  agent-swarm timeline
  agent-swarm diff api && agent-swarm merge api && agent-swarm kill api
  agent-swarm config export --file swarm.toml --overwrite
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  If this Codex session was launched via `agent-swarm join <name> -- codex` (or `$SWARM_AGENT_NAME` is set to a worker name):
  1. Load the `swarm-worker` skill.
  2. Read unread tasks for `$SWARM_AGENT_NAME` (`read_board` or `agent-swarm read --as "$SWARM_AGENT_NAME"`), using `seqs` (`--seq`) for cited messages.
  3. Touch ONLY your assigned files/worktree, commit cleanly if in a worktree, include `Screenshot: /abs/path.png | Short caption` on UI tasks, post `@verifier [done] <summary>`, and park on `swarm_wait` / `agent-swarm wait --as "$SWARM_AGENT_NAME" --since <last_read_seq>`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `workspace="worktree"`, inspect `diff`, and always `merge` before `kill`.
2. **Steer & Repair, Don't Kill**: Redirect active workers with `interrupt` (`--steer`), migrate quota-limited workers with `model` (`--driver`), and heal crashed processes with `doctor --repair`.
3. **Doorbell & `#seq` Discipline**: `@name` wakes that agent and costs a turn—never CC unnecessarily. Cite `#seq` numbers and use `read_board(seqs=[...])` (`read --seq`) to inspect specific posts cleanly.
4. **Peer-to-Peer Verification**: Authors hand off to `@verifier` with `[done]`; `@verifier` reports defects directly to `@<author>` and tags `@coordinator [done]` only when verification passes.
```
