# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v0.5.0`)

This guide covers:
1. **Zero-configuration installation & `doctor` health check** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. **Structured Task DAG Pipelines (`agent-swarm task` & `[[tasks]]` in `swarm.toml`)** where upstream `[done] [task:<id>]` completions automatically unblock and wake downstream workers.
3. Full **`v0.5.0` capabilities** (Codex.app GUI-safe `PATH` & binary discovery, dual `~/.agents/skills/` + `~/.codex/skills/` install, `doctor --repair`, declarative `swarm.toml`, Task DAGs, exact `#seq` point-reads, warm `fork`, live `SIGINT` `interrupt --steer`, automatic 429 quota failover, `supervise --notify`, and Visual Timeline + 5 MCP Resources).
4. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, **Declarative `swarm.toml` + DAG mode**, and **Multi-Terminal `join` mode**.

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
agent-swarm install codex --write && agent-swarm doctor

# Option C — Run directly via uvx
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

---

## Part 2: OpenAI Codex App (`Codex.app`) Zero-Config Desktop Integration

**OpenAI Codex App (`Codex.app` on macOS)** and **`codex` CLI** share `~/.codex/config.toml` and `~/.agents/skills/`. Running `agent-swarm install codex --write` automatically configures:

1. **GUI-Safe `[mcp_servers.agent_swarm.env]` Injection**: Writes `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`, `~/.cargo/bin`, and `agent-swarm/bin` into `[mcp_servers.agent_swarm.env]` `PATH` so Dock-launched `Codex.app` always finds `codex`, `claude`, `git`, and `python3`.
2. **`/Applications/Codex.app` Binary Auto-Discovery**: Automatically finds the `codex` binary inside `Codex.app` bundles even without a global CLI symlink.
3. **Dual Skill Directory Installation**: Installs `swarm/SKILL.md` and `swarm-worker/SKILL.md` into **both** `~/.agents/skills/` and `~/.codex/skills/` (or `.agents/skills/` + `.codex/skills/` with `--scope project`).
4. **5 Native MCP Resources**: Exposes `swarm://board/status`, `swarm://board/messages`, `swarm://board/tasks`, `swarm://board/timeline`, and `swarm://ui/dashboard` alongside the 4 MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`).

---

## Part 3: Declarative `swarm.toml` + Multi-Stage Task DAG (`v0.5.0`)

Define workers AND dependent `[[tasks]]` in `swarm.toml` so `SwarmRunner` automatically schedules Layer 0 tasks and wakes Layer 1 tasks as soon as upstream dependencies finish:

```toml
title = "OAuth2 DAG Pipeline"
quota_fallback = "claude,gemini"

[[channels]]
name = "dev"
topic = "Auth implementation & QA"

[[workers]]
name = "backend"
driver = "codex"
workspace = "worktree"
channels = ["dev"]

[[workers]]
name = "docs"
driver = "codex"
workspace = "worktree"
channels = ["dev"]

[[workers]]
name = "verifier"
driver = "claude"
workspace = "inherit"
channels = ["dev"]

[[tasks]]
id = "t-api"
title = "Implement OAuth2 PKCE endpoints"
assignee = "backend"
verifier = "verifier"
channel = "dev"
description = "Implement src/auth/ in worktree, commit, and hand off [task:t-api]."

[[tasks]]
id = "t-docs"
title = "Write integration docs after t-api passes QA"
assignee = "docs"
verifier = "verifier"
channel = "dev"
depends_on = ["t-api"]
description = "Document verified endpoints from t-api, commit, and hand off [task:t-docs]."
```

```bash
agent-swarm config validate --file swarm.toml
agent-swarm up --from-config swarm.toml
agent-swarm task graph
```

---

## Part 4: Ready-to-Copy `AGENTS.md` Template

Copy the block below into your project's `AGENTS.md` (or `~/.codex/AGENTS.md`):

```markdown
# Multi-Agent Swarm Mode (`/swarm`)

Whenever the user starts a prompt with `/swarm`, asks to "run a swarm", or requests parallel/staged multi-agent execution across modules/worktrees, switch from solo execution to **Swarm Coordination** using `agent-swarm`.

## 1. Choose Your Access Mode Automatically

Check whether the `agent_swarm` MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`) are available in this session:

- **Mode A — MCP Mode (Preferred in Codex App & Codex CLI when MCP is loaded)**:
  1. Load the `swarm` skill (`~/.agents/skills/swarm/SKILL.md`, `~/.codex/skills/swarm/SKILL.md`, or `.agents/skills/swarm/SKILL.md`).
  2. Configure automatic cross-driver quota failover if multiple CLIs are installed:
     `swarm(action="model", quota_fallback="claude,gemini")`.
  3. Bootstrap the team & pipeline:
     - **Declarative `swarm.toml`** (if present): `swarm(action="config", op="apply")`
     - **Built-in preset**: `swarm(action="preset", preset="codex-claude-cross"|"parallel-fullstack"|"review-council", task="...")`
     - **Custom roster + DAG**: `swarm(action="add", ...)` for workers/verifier, plus `swarm(action="task", op="create", task_id="...", title="...", assignee="...", verifier="...", depends_on=[...])` for multi-stage dependencies (`swarm(action="task", op="graph")` to inspect layers).
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to soft-interrupt and steer a running worker mid-turn, `swarm(action="logs", name="...")` for live output, and `swarm(action="doctor", repair=True)` to self-heal stale state.
  6. Review UI evidence via `swarm(action="timeline")`, inspect worktree changes via `swarm(action="diff", name="...")`, and land via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable, or for unattended `supervise`)**:
  ```bash
  agent-swarm doctor --repair
  agent-swarm init --title "Staged Feature Pipeline" && agent-swarm up
  agent-swarm model --quota-fallback claude,gemini

  # Register workers + 2-stage automatic DAG (t-api -> t-ui):
  agent-swarm add verifier --driver claude
  agent-swarm add api --driver codex --workspace worktree
  agent-swarm add ui --driver codex --workspace worktree
  agent-swarm task add "Build REST API" --id t-api --assignee api --verifier verifier --desc "Own src/api/. Commit in worktree."
  agent-swarm task add "Build UI Client" --id t-ui --assignee ui --verifier verifier --depends-on t-api --desc "Own src/ui/. Emit Screenshot: preview."
  agent-swarm task graph

  # Wait, inspect point-reads / timeline / diffs, merge worktrees, and tear down:
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm diff api && agent-swarm merge api && agent-swarm kill api
  agent-swarm diff ui && agent-swarm merge ui && agent-swarm kill ui
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  Load `swarm-worker`, read unread tasks (`seqs` for cited posts), touch ONLY assigned files/worktree, echo `[task:<id>]` in your `[done]` handoff (`@verifier [done] [task:t-api] ...`), and park on `swarm_wait` / `agent-swarm wait`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `workspace="worktree"`, inspect `diff`, and always `merge` before `kill`.
2. **Preserve `[task:<id>]` Tags**: Always echo `[task:<id>]` in `[done]` handoffs so downstream DAG tasks auto-unblock.
3. **Steer & Repair, Don't Kill**: Redirect active workers with `interrupt` (`--steer`), migrate quota-limited workers with `model` (`--driver`), and heal crashed processes with `doctor --repair`.
4. **Doorbell & `#seq` Discipline**: `@name` wakes that agent—never CC unnecessarily. Cite `#seq` and use `read_board(seqs=[...])` (`read --seq`).
```
