# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v0.8.0`)

This guide covers:
1. **Zero-configuration installation & `doctor` health check** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—from GitHub (`git clone` / `pipx` / `uvx`) or a local checkout.
2. **Enforced File-Scope Ownership Guardrails (`owned_paths` / `--own`) & Automated Pre-Merge Verification Gates (`verify_cmd` / `--verify-cmd`)** so parallel agents never overwrite out-of-scope files or merge broken code.
3. **Full `v0.8.0` Capabilities**: Interactive `curses` Terminal TUI (`tui`), 3-way pre-merge conflict prediction (`check-merge`), declarative `swarm.toml` + `[[tasks]]` DAG auto-unblock, SQLite FTS5 `search`, turn telemetry (`stats`), board `compact`, single-file HTML `export`, warm `fork`, live `SIGINT` `interrupt --steer`, 429 quota auto-failover, `supervise --notify`, and 6 MCP Resources.
4. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` in **MCP mode**, **Pure CLI mode (zero MCP)**, **Declarative `swarm.toml` + Guardrailed DAG mode**, and **Multi-Terminal `join` + `tui` mode**.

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

## Part 3: Enforced File-Scope Guardrails & Pre-Merge Test Gates (`v0.8.0`)

```bash
# Spawn an isolated worktree worker restricted to src/api/** (excluding !tests/**)
# with an automated unit-test gate enforced before merge:
agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" \
  --verify-cmd "python3 -m unittest discover -s tests" \
  --brief "Implement OAuth2 PKCE endpoints in src/api/ and commit in worktree."

# Inspect or update guardrails anytime (also checks for overlapping scopes across workers!):
agent-swarm policy api

# Run scope audit + verification gate standalone (exit 0 = pass, 1 = scope violation or red tests):
agent-swarm verify api

# Predict 3-way Git conflicts, then run gated merge (blocks automatically if out-of-scope or tests fail!):
agent-swarm check-merge api
agent-swarm merge api            # pass --force only to explicitly override gates
```

You can also declare `owned_paths` and `verify_cmd` directly in `swarm.toml`:

```toml
title = "Guardrailed OAuth2 Swarm"
verify_cmd = "python3 -m unittest"

[[workers]]
name = "api"
driver = "codex"
workspace = "worktree"
owned_paths = ["src/api/**", "!tests/**"]
verify_cmd = "python3 -m unittest discover -s tests"
brief = "Implement src/api/ endpoints."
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
  3. Bootstrap the team & guardrailed pipeline:
     - **Declarative `swarm.toml`** (if present): `swarm(action="config", op="apply")`
     - **Built-in preset**: `swarm(action="preset", preset="codex-claude-cross"|"parallel-fullstack"|"review-council", task="...")`
     - **Custom roster + guardrails + DAG**: `swarm(action="add", name="...", workspace="worktree", owned_paths=["src/slice/**", "!tests/**"], verify_cmd="...", brief="...")` + `swarm(action="task", op="create", depends_on=[...])`.
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, full-text search `read_board(query="...")`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to steer active workers mid-turn, `swarm(action="stats")` & `swarm(action="logs", name="...")` for telemetry/logs, `swarm(action="compact", keep_recent=20)` to archive old chatter, and `swarm(action="doctor", repair=True)` to self-heal stale state.
  6. Always validate via `swarm(action="verify", name="...")` + `swarm(action="check_merge", name="...")` + `swarm(action="diff", name="...")`, land via gated `swarm(action="merge", name="...")` BEFORE calling `swarm(action="kill", name="...")`, and export `swarm-report.html` when requested.

- **Mode B — Pure Shell CLI Mode (Fallback when MCP is unavailable, or for unattended `supervise`)**:
  ```bash
  agent-swarm doctor --repair
  agent-swarm init --title "Guardrailed Feature Pipeline" && agent-swarm up
  agent-swarm model --quota-fallback claude,gemini

  agent-swarm add verifier --driver claude --own "tests/**"
  agent-swarm add api --driver codex --workspace worktree --own "src/api/**" --own "!tests/**" --verify-cmd "python3 -m unittest"
  agent-swarm add ui --driver codex --workspace worktree --own "src/ui/**" --own "!tests/**" --verify-cmd "python3 -m unittest"
  agent-swarm task add "Build REST API" --id t-api --assignee api --verifier verifier
  agent-swarm task add "Build UI Client" --id t-ui --assignee ui --verifier verifier --depends-on t-api

  agent-swarm wait --as coordinator --since 0 --timeout 300
  agent-swarm tui --snapshot
  agent-swarm verify api && agent-swarm check-merge api && agent-swarm merge api && agent-swarm kill api
  agent-swarm verify ui && agent-swarm check-merge ui && agent-swarm merge ui && agent-swarm kill ui
  agent-swarm export --format html --output swarm-report.html
  agent-swarm down
  ```

- **Mode C — External Joined Worker (`$SWARM_ROLE == "worker"`)**:
  Load `swarm-worker`, touch ONLY files matching your `owned_paths`, run `agent-swarm verify "$SWARM_AGENT_NAME"`, echo `[task:<id>]` in your `[done]` handoff, and park on `swarm_wait` / `agent-swarm wait`.

## 2. Non-Negotiable Swarm Rules

1. **Enforce Guardrails & Pre-Merge Gates**: Assign `owned_paths` + `verify_cmd`, run `verify` + `check_merge` + `diff`, and always `merge` before `kill`.
2. **Preserve `[task:<id>]` Tags**: Always echo `[task:<id>]` in `[done]` handoffs so downstream DAG tasks auto-unblock.
3. **Steer & Repair, Don't Kill**: Redirect active workers with `interrupt` (`--steer`), migrate quota-limited workers with `model` (`--driver`), and heal crashed processes with `doctor --repair`.
4. **Doorbell & Lean Context Discipline**: `@name` wakes that agent—never CC unnecessarily. Cite `#seq`, use `seqs` point-reads or `search`, and `compact` long boards.
```
