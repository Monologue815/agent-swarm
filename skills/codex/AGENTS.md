# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v0.6.0`)

This guide covers:
1. **Zero-configuration installation & `doctor` health check** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. **Declarative `swarm.toml` + Structured Task DAG Pipelines (`[[tasks]]`)** where upstream `[done] [task:<id>]` completions automatically unblock and wake downstream workers.
3. **Full `v0.6.0` Observability & Lifecycle**: SQLite FTS5 full-text `search` across messages & `.swarm/artifacts/`, per-worker turn telemetry (`stats` & `swarm://board/stats`), non-destructive board `compact`, and shareable single-file HTML/Markdown run reports (`export`).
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
4. **6 Native MCP Resources**: Exposes `swarm://board/status`, `swarm://board/messages`, `swarm://board/tasks`, `swarm://board/timeline`, `swarm://board/stats`, and `swarm://ui/dashboard` alongside the 4 MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`).

---

## Part 3: Declarative `swarm.toml` + Task DAG + HTML Run Reports (`v0.6.0`)

```bash
# Launch from declarative swarm.toml (channels + workers + [[tasks]] DAG):
agent-swarm config validate --file swarm.toml
agent-swarm up --from-config swarm.toml
agent-swarm task graph

# Search board + offloaded artifacts via SQLite FTS5, inspect turn telemetry, compact chatter, and export HTML report:
agent-swarm search "PKCE token"
agent-swarm stats
agent-swarm compact --keep-recent 20 --summary "Stage 1 archived"
agent-swarm export --format html --output swarm-report.html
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
     - **Custom roster + DAG**: `swarm(action="add", ...)` for workers/verifier, plus `swarm(action="task", op="create", task_id="...", title="...", assignee="...", verifier="...", depends_on=[...])`.
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, full-text search `read_board(query="...")` (`swarm(action="search", query="...")`), and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to steer active workers mid-turn, `swarm(action="stats")` & `swarm(action="logs", name="...")` for telemetry/logs, `swarm(action="compact", keep_recent=20)` to archive old chatter while preserving `[done]` milestones, and `swarm(action="doctor", repair=True)` to self-heal stale state.
  6. Review UI evidence via `swarm(action="timeline")`, inspect worktree changes via `swarm(action="diff", name="...")`, land via `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`, and export a shareable report via `swarm(action="export", format="html", output_path="swarm-report.html")` when requested.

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

  # Wait, search, inspect telemetry & diffs, merge worktrees, export HTML report, and tear down:
  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm search "REST API"
  agent-swarm stats
  agent-swarm diff api && agent-swarm merge api && agent-swarm kill api
  agent-swarm diff ui && agent-swarm merge ui && agent-swarm kill ui
  agent-swarm export --format html --output swarm-report.html
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  Load `swarm-worker`, read unread tasks (`seqs` / `query` for targeted lookups), touch ONLY assigned files/worktree, echo `[task:<id>]` in your `[done]` handoff (`@verifier [done] [task:t-api] ...`), and park on `swarm_wait` / `agent-swarm wait`.

## 2. Non-Negotiable Swarm Rules

1. **Disjoint Ownership or Worktrees**: Never assign two `"inherit"` workers to edit the same file. Use `workspace="worktree"`, inspect `diff`, and always `merge` before `kill`.
2. **Preserve `[task:<id>]` Tags**: Always echo `[task:<id>]` in `[done]` handoffs so downstream DAG tasks auto-unblock.
3. **Steer & Repair, Don't Kill**: Redirect active workers with `interrupt` (`--steer`), migrate quota-limited workers with `model` (`--driver`), and heal crashed processes with `doctor --repair`.
4. **Doorbell & Lean Context Discipline**: `@name` wakes that agent—never CC unnecessarily. Cite `#seq`, use `seqs` point-reads or `search`, and `compact` long boards.
```
