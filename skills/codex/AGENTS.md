# OpenAI Codex App (macOS Desktop) & Codex CLI — Swarm Setup & `AGENTS.md` Template (`v1.5.0`)

This guide covers:
1. **Zero-configuration stdio & Streamable HTTP (`/mcp`) installation** for **both OpenAI Codex App (`Codex.app` on macOS)** and **Codex CLI (`codex`)**—plus Docker, WSL, and remote SSH agents.
2. **Bearer-Token Security (`agent-swarm auth`) & Multi-Swarm Local Workspace Hub (`agent-swarm swarms`)**.
3. **Enforced File-Scope Ownership Guardrails (`owned_paths` / `--own`) & Automated Pre-Merge Verification Gates (`verify_cmd` / `--verify-cmd`)**.
4. A ready-to-copy **`AGENTS.md`** template enabling `/swarm` across **MCP (stdio or HTTP)**, **Pure Shell CLI (zero MCP)**, **Declarative `swarm.toml` + DAG**, and **Multi-Terminal `join` + `tui`**.

---

## Part 1: Install & Verify with `doctor`

```bash
# Option A — Clone from GitHub (zero pip dependencies, runs on macOS /usr/bin/python3 3.9+)
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm --version
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# Option B — Install globally via pipx
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write && agent-swarm doctor

# Option C — Run directly via uvx
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

---

## Part 2: Stdio MCP vs Streamable HTTP MCP (`/mcp`) & Bearer Auth (`v0.9.0`)

### A. Local Desktop Stdio MCP (Default for `Codex.app` & `codex` CLI)
`agent-swarm install codex --write` automatically configures:
1. **GUI-Safe `[mcp_servers.agent_swarm.env]` `PATH`**: Ensures Dock-launched `Codex.app` finds `/opt/homebrew/bin` (`codex`, `claude`, `git`, `python3`).
2. **`/Applications/Codex.app` Binary Auto-Discovery** & **Dual Skill Directories** (`~/.agents/skills/` + `~/.codex/skills/`).
3. **4 MCP Tools + 9 MCP Resources** (`swarm://board/{status,messages,tasks,timeline,stats,checkpoints,hooks,memory}` & `swarm://ui/dashboard`).

### B. Streamable HTTP MCP (`POST /mcp`) + Bearer-Token Security (`v0.9.0`)
Want agents inside **Docker containers, WSL, remote SSH servers**, or multiple clients to share one running Swarm over HTTP?

```bash
# 1. Enable cryptographic Bearer-token auth & start Web + HTTP MCP server on port 8765:
agent-swarm auth enable
agent-swarm web --host 127.0.0.1 --port 8765 --require-auth
# (Note: binding to a non-loopback host like --host 0.0.0.0 automatically enforces Bearer auth!)

# 2. Configure Codex (or Claude / Cursor) to connect over Streamable HTTP MCP:
export SWARM_AUTH_TOKEN="$(agent-swarm auth status --reveal | awk '/token/ {print $NF}')"
agent-swarm install codex --http-url http://127.0.0.1:8765/mcp --write

# 3. Discover all active swarms across repositories on your machine:
agent-swarm swarms
```

*(Remote HTTP MCP agents can also set `X-Swarm-Agent: <worker-name>` on `POST /mcp` requests to operate under their own worker identity.)*

---

## Part 3: Enforced File-Scope Guardrails & Pre-Merge Test Gates (`v0.8.0+`)

```bash
agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" \
  --verify-cmd "python3 -m unittest discover -s tests" \
  --brief "Implement OAuth2 PKCE endpoints in src/api/ and commit in worktree."

agent-swarm policy api        # Inspect guardrails & cross-worker collision checks
agent-swarm verify api        # Standalone scope audit + test gate (exit 0/1)
agent-swarm check-merge api   # Non-destructive 3-way Git conflict prediction (exit 0/2)
agent-swarm checkpoint create --label "pre-merge-api"   # Online SQLite + Git branch snapshot!
agent-swarm merge api         # Two-gate protected merge (--force to override)
# Need to roll back board, DAG & worker git branches? Auto-saves pre-restore-* undo backup:
# agent-swarm checkpoint restore cp-1

# Register HMAC-SHA256 webhooks or shell hooks for Slack/PagerDuty/CI notifications (v1.3.0):
agent-swarm hook add --kind http --target "https://hooks.example.com/swarm" \
  --events on_done,on_task_done,on_stall,on_error --secret "$WEBHOOK_SECRET"
# Pin shared architectural conventions into every worker's prompt automatically (v1.5.0):
agent-swarm memory set api.convention "Return {ok: bool} JSON & UTC ISO-8601 timestamps" --pin --tag arch,api
agent-swarm memory list --pinned
```

---

## Part 4: Ready-to-Copy `AGENTS.md` Template

Copy the block below into your project's `AGENTS.md` (or `~/.codex/AGENTS.md`):

```markdown
# Multi-Agent Swarm Mode (`/swarm`)

Whenever the user starts a prompt with `/swarm`, asks to "run a swarm", or requests parallel/staged multi-agent execution across modules/worktrees, switch from solo execution to **Swarm Coordination** using `agent-swarm`.

## 1. Choose Your Access Mode Automatically

Check whether the `agent_swarm` MCP tools (`swarm`, `post_message`, `read_board`, `swarm_wait`) are available in this session:

- **Mode A — MCP Mode (stdio or Streamable HTTP `/mcp` in Codex App & Codex CLI)**:
  1. Load the `swarm` skill (`~/.agents/skills/swarm/SKILL.md`, `~/.codex/skills/swarm/SKILL.md`, or `.agents/skills/swarm/SKILL.md`).
  2. Configure automatic cross-driver quota failover if multiple CLIs are installed:
     `swarm(action="model", quota_fallback="claude,gemini")`.
  3. Bootstrap the team & guardrailed pipeline:
     - **Declarative `swarm.toml`** (if present): `swarm(action="config", op="apply")`
     - **Built-in preset**: `swarm(action="preset", preset="codex-claude-cross"|"parallel-fullstack"|"review-council", task="...")`
     - **Custom roster + guardrails + DAG**: `swarm(action="add", name="...", workspace="worktree", owned_paths=["src/slice/**", "!tests/**"], verify_cmd="...", brief="...")` + `swarm(action="task", op="create", depends_on=[...])`.
  4. Coordinate via `post_message`, `read_board(since=...)`, exact `#seq` point-reads `read_board(seqs=[4, 8])`, full-text search `read_board(query="...")`, and `swarm_wait(since=<last_read_seq>, mentions_only=True)`.
  5. Use `swarm(action="interrupt", name="...", brief="...")` to steer active workers mid-turn, `swarm(action="stats")` & `swarm(action="logs", name="...")` for telemetry/logs, `swarm(action="compact", keep_recent=20)` to archive old chatter, `swarm(action="swarms")` to list local swarms, and `swarm(action="doctor", repair=True)` to self-heal stale state.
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

- **Mode C — External Joined or Remote HTTP MCP Worker (`$SWARM_ROLE == "worker"`)**:
  Load `swarm-worker`, touch ONLY files matching your `owned_paths`, run `agent-swarm verify "$SWARM_AGENT_NAME"`, echo `[task:<id>]` in your `[done]` handoff, and park on `swarm_wait` / `agent-swarm wait`.

## 2. Non-Negotiable Swarm Rules

1. **Enforce Guardrails & Pre-Merge Gates**: Assign `owned_paths` + `verify_cmd`, run `verify` + `check_merge` + `diff`, and always `merge` before `kill`.
2. **Preserve `[task:<id>]` Tags**: Always echo `[task:<id>]` in `[done]` handoffs so downstream DAG tasks auto-unblock.
3. **Steer & Repair, Don't Kill**: Redirect active workers with `interrupt` (`--steer`), migrate quota-limited workers with `model` (`--driver`), and heal crashed processes with `doctor --repair`.
4. **Doorbell & Lean Context Discipline**: `@name` wakes that agent—never CC unnecessarily. Cite `#seq`, use `seqs` point-reads or `search`, and `compact` long boards.
```
