# Agent Swarm (`agent-swarm`) — Systems Architecture & Security Specification

This document details the internal architecture, concurrency model, shared knowledge memory vault, two-gate Git worktree merge protocol, and defense-in-depth security design of **`agent-swarm` (`v1.5.0`)**.

`agent-swarm` is engineered around a strict constraint: **100% Python Standard Library (`Python 3.9–3.13+`), zero third-party `pip` packages, zero Node/npm build steps, and zero `ResourceWarning` handle leaks**.

---

## 1. Layered System Architecture

Every client—whether an IDE/desktop GUI via stdio MCP, a remote container via Streamable HTTP `/mcp`, a shell script via `agent-swarm`, a Python application via `SwarmClient`, an SSH operator in the `curses` TUI, or a developer in the SSE Web Dashboard—converges on one unified `SwarmToolHandler` and one WAL-backed `SwarmStore`.

```mermaid
flowchart TB
    subgraph Clients["1. Client & Operator Plane (7 Host Installers + Human Consoles)"]
        HostMCP["Desktop & CLI MCP Hosts<br/>(Codex.app / codex • Claude Code • Gemini CLI<br/>Cursor • Windsurf • OpenCode)"]
        RemoteAgents["Remote / Container Agents<br/>(Docker • WSL • SSH via HTTP POST /mcp)"]
        PyApp["Embedded Python Apps<br/>(SwarmClient SDK)"]
        HumanUI["Human Consoles<br/>(SSE Web Dashboard • curses TUI • CLI watch)"]
    end

    subgraph Transport["2. Quad-Transport & Protocol Plane"]
        StdioMCP["MCPServer (stdio)<br/>Auto-detects NDJSON & LSP Content-Length<br/>4 Tools + 9 Resources"]
        HttpMCP["SwarmWebServer (/mcp + /api/* + /api/events)<br/>Streamable HTTP JSON-RPC (Single & Batch)<br/>SSE Push • Bearer Auth • 4MB DoS Guard"]
        ShellCLI["agent-swarm CLI<br/>28+ Subcommands • 7-Client Installer"]
        SDKLayer["SwarmClient SDK<br/>Unified Local SQLite & Remote HTTP Client"]
    end

    subgraph Dispatcher["3. Unified Tool & Policy Plane"]
        Handler["SwarmToolHandler (agent_swarm/tools.py)<br/>Role Ownership Checks • Team Presets • swarm.toml Config<br/>Auto-Daemon Bootstrap • Lifecycle Hook Triggers"]
    end

    subgraph Storage["4. Persistence & Indexing Plane (.swarm/)"]
        SQLite[("SwarmStore (SQLite WAL + FTS5)<br/>messages + messages_fts • members • channels • tasks (DAG)<br/>knowledge_memory • turn_telemetry • hooks + hook_deliveries")]
        Sidecars[("Filesystem Sidecars<br/>checkpoints/<id>/swarm.db • artifacts/*.md<br/>logs/<worker>.log • auth.token (0600)")]
        Registry[("Multi-Swarm Hub Registry<br/>~/.agent-swarm/registry.json")]
    end

    subgraph Runtime["5. Causal-Wave Execution & Git Isolation Plane"]
        Runner["SwarmRunner + CoordinatorSupervisor<br/>2-Pass Atomic Causal Waves • Kahn DAG Auto-Dispatcher<br/>SIGINT Soft-Interrupt/Steer • 429 Quota Failover • Watchdog"]
        Adapters["7 Pluggable Worker Drivers (agent_swarm/adapters.py)<br/>Codex • Claude • Gemini • OpenCode • Python Callables • Command • Mock"]
        Workspaces["WorkspaceManager (agent_swarm/workspaces.py)<br/>inherit • worktree (.swarm/worktrees/*) • branch (.swarm/clones/*)<br/>Detached 3-Way check_merge • Gate 1 (owned_paths) + Gate 2 (verify_cmd)"]
    end

    HostMCP --> StdioMCP
    HostMCP --> ShellCLI
    RemoteAgents --> HttpMCP
    PyApp --> SDKLayer
    HumanUI --> HttpMCP
    HumanUI --> ShellCLI

    StdioMCP --> Handler
    HttpMCP --> Handler
    ShellCLI --> Handler
    SDKLayer --> Handler
    SDKLayer --> HttpMCP

    Handler <--> SQLite
    SQLite <--> Sidecars
    SQLite --> Registry
    Runner <--> SQLite
    Runner --> Adapters
    Handler <--> Workspaces
    Adapters --> Workspaces
```

---

## 2. SQLite WAL Schema & High-Contention Concurrency Model

Multi-agent swarms produce bursty, concurrent read/write patterns: 8+ spawned worker subprocesses, an HTTP/SSE server streaming events to browser tabs, a `curses` TUI refreshing every 500ms, and external `join` terminals blocking on `wait_for_messages` all hit `.swarm/swarm.db` simultaneously.

### 2.1 Connection & Lock Architecture
- **WAL & Pragmas**: Every connection enables `PRAGMA busy_timeout = 10000`, `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`, and `PRAGMA foreign_keys = ON`. Readers never block writers, and writers never block readers.
- **Per-Thread Connections + Deterministic Teardown**: `SwarmStore` gives each OS thread its own `sqlite3.Connection` via `threading.local()` while tracking every opened handle in a locked set. Calling `store.close()` (or exiting `with SwarmStore(...) as store:`) closes all thread-local connections deterministically—verified across the entire test suite under `python3 -W error::ResourceWarning`.
- **Two-Tier Write Contention Control**:
  1. **In-Process Serialization**: A process-wide per-`db_path` `threading.RLock` serializes concurrent write transactions across threads sharing a Python process (even across separate `SwarmStore` instances pointing at the same file).
  2. **Cross-Process Jittered Retry**: `_retry_sqlite_transient` wraps `BEGIN IMMEDIATE` and `COMMIT` with a 5-attempt jittered backoff (`20ms..100ms`) on transient `sqlite3.OperationalError` (`locked` / `busy`), surviving 20-thread mixed read/write torture tests without a single failed write.
- **Hybrid Intra-Process + Cross-Process Wakeups**: `wait_for_messages` combines an in-process `threading.Condition` notification with lightweight SQLite `head_seq()` polling (`150ms` default) so local threads wake in `<1ms` while independent OS processes wake within one poll interval.

### 2.2 Core Relational & Virtual Tables

| Table | Primary Key | Purpose & Key Invariants |
| :--- | :--- | :--- |
| `meta` | `key TEXT` | Title, `plan` JSON, `runner_pid`/`web_pid`/`web_url`, `quota_fallback`, `auth_token`/`auth_enabled`, `policy:<worker>`, `fork:<child>`, `handoff:<worker>`, and sync cursors. |
| `channels` | `name TEXT` | Board channels (`main` seeded automatically; `archived` flag prevents writes while preserving history). |
| `channel_subscriptions` | `(channel, member)` | Per-worker channel subscriptions; direct `@worker` mentions cross channels automatically. |
| `members` | `name TEXT` | Roster state (`waiting`, `working`, `stopped`, `killed`), `mode` (`spawn` vs `external`), `driver`, `model`, `workspace_mode`, `branch_name`, `session_id`, live `pid`, and `last_seen_seq`. Killed names are tombstoned and never reused. |
| `messages` | `seq INTEGER AUTOINCREMENT` | Append-only message feed. `parse_mentions` runs on the **full uncompacted text** before `>8000`-char payloads are offloaded to `.swarm/artifacts/*.md`. `sqlite_sequence` preserves monotonic `seq` even after `compact_messages`. |
| `messages_fts` | `rowid -> messages.seq` | Trigger-synced SQLite `fts5` virtual table with double-quoted token sanitization (`@name`, `[done]`, `#seq`, `-flag` never trigger FTS5 syntax errors) and automatic `LIKE` fallback. |
| `tasks` | `id TEXT` | Acyclic Task DAG (`depends_on_json`, `status`, `assignee`, `verifier`, `dispatched`, `result_seq`). Validated for cycle-freedom on every `create_task` and `update_task`; Kahn's algorithm powers `build_task_graph()`. |
| `knowledge_memory` | `(namespace, key)` | Versioned shared knowledge base (`version` auto-increments `v1 -> v2`, `tags_json`, `pinned`, `source_seq`). Entries with `pinned = 1` are automatically injected (`## Pinned Team Knowledge & Architectural Decisions`, bounded to 4,000 chars) into every worker/supervisor turn prompt so architectural conventions survive board compaction. |
| `turn_telemetry` | `id INTEGER AUTOINCREMENT` | Wall-clock `duration_ms`, `ok`, `interrupted`, `quota_exhausted`, `unread_count`, and `output_chars` per worker/supervisor turn. |
| `hooks` & `hook_deliveries` | `id TEXT` / `id INT` | Lifecycle `http` & `command` hooks (`on_done`, `on_task_done`, `on_stall`, `on_error`, `on_quota`, `on_merge`, `on_checkpoint`, `*`) + HTTP status/latency audit log. |

### 2.3 Two-Pass Atomic Causal Waves in `SwarmRunner`
To prevent intra-tick thread scheduling races (where a fast worker finishes inside `ThreadPoolExecutor` and wakes a downstream peer within the *same* scan loop), `SwarmRunner.tick_once()` executes two strict passes:
1. **Pass 1 (Snapshot)**: Syncs `[done] [task:<id>]` completions (`sync_tasks_from_board`), dispatches newly unblocked DAG tasks (`dispatch_ready_tasks`), snapshots `tick_head_seq = store.head_seq()`, and atomically claims all runnable `(member, unread <= tick_head_seq)` pairs as `status="working"`.
2. **Pass 2 (Execute)**: Submits the snapshotted batches to `ThreadPoolExecutor`, streams live stdout/stderr to `.swarm/logs/<worker>.log`, records `turn_telemetry`, applies the silent-stdout auto-post safety net, and handles `SIGINT` `[steer]` interrupts or 429 `quota_fallback` driver migrations.

### 2.4 Online Time-Travel Checkpoints
`SwarmStore.create_checkpoint` uses SQLite's online `Connection.backup()` API inside the per-DB write lock alongside `WorkspaceManager.snapshot_git_state()` (recording `HEAD` and all `swarm/<worker>` branch commit SHAs into `.swarm/checkpoints/<id>/manifest.json`). Before `restore_checkpoint` overwrites the live DB and resets worker Git worktrees, it automatically snapshots a `pre-restore-<ms>` safety backup—making every rollback 100% undoable (roll-forward capable).

---

## 3. Two-Gate Worktree Merge Safety & Pre-Merge Conflict Prediction

Parallel agents editing shared repositories fail in three ways: **3-way Git merge conflicts**, **out-of-scope file tampering**, and **broken tests landing on `main`**. `WorkspaceManager` eliminates all three before a single byte touches `repo_root`:

```mermaid
sequenceDiagram
    participant Coord as Coordinator / Web UI
    participant WM as WorkspaceManager
    participant TmpWT as Temp Detached Worktree (/tmp)
    participant WorkerWT as Worker Worktree (.swarm/worktrees/<w>)
    participant MainRepo as Main Repository (repo_root)

    Coord->>WM: 1. check_merge(worker)
    WM->>TmpWT: git worktree add --detach HEAD
    WM->>TmpWT: git merge --no-commit --no-ff swarm/<worker>
    TmpWT-->>WM: can_merge, fast_forward, conflicting_files
    WM->>TmpWT: finally: merge --abort + worktree remove --force
    Note over MainRepo: repo_root HEAD, index & working tree 100% untouched!

    Coord->>WM: 2. merge_workspace(worker, owned_paths, verify_cmd)
    WM->>WorkerWT: Collect committed + dirty changed_paths
    WM->>WM: Gate 1: audit_owned_paths(changed_paths, owned_paths)
    alt Scope Violation (& not force)
        WM-->>Coord: BLOCKED (blocked_by="scope_violation", violations=[...])
    else Scope Clean
        WM->>WorkerWT: Gate 2: run_verification_gate(verify_cmd, timeout)
        alt Test Gate Failed (& not force)
            WM-->>Coord: BLOCKED (blocked_by="verify_failed", returncode!=0)
        else Both Gates Green
            WM->>WorkerWT: Auto-commit dirty in-scope files (if any)
            WM->>MainRepo: git merge --no-edit swarm/<worker>
            WM-->>Coord: OK (commit=<merged_sha>, scope_audit, verification)
        end
    end
```

1. **Regex-Compiled Glob Engine (`match_owned_path` / `audit_owned_paths`)**: Converts ordered positive globs (`src/api/**`, `**/schema.sql`) and negated exclusions (`!tests/**`, `!*.lock`) into anchored POSIX path regular expressions (avoiding Python `fnmatch` `**` pitfalls) and detects cross-worker policy overlaps via witness sampling in `check_scope_collisions()`.
2. **Detached Conflict Simulator (`check_merge`)**: Runs a real 3-way `git merge --no-commit --no-ff` inside a disposable `tempfile.TemporaryDirectory` detached worktree (and temporary `refs/swarm-check/<worker>` refs for `branch` clones), guaranteeing zero side effects on `repo_root`.

---

## 4. Defense-in-Depth Security Model

| Threat Surface | Mitigation in `agent-swarm` |
| :--- | :--- |
| **Unauthorized HTTP / Remote `/mcp` Access** | 256-bit tokens (`secrets.token_hex(32)`) persisted to `0o600` `.swarm/auth.token` and verified in constant time via `hmac.compare_digest`. Automatically enforced whenever `--require-auth` is passed or `SwarmWebServer` binds a non-loopback interface (e.g. `0.0.0.0`). |
| **HTTP Payload DoS** | `SwarmWebServer` enforces `MAX_BODY_BYTES = 4 MiB`, returning `HTTP 413 Payload Too Large` before allocating/reading oversized request bodies. |
| **Arbitrary File Read via Media Preview** | `GET /api/media` **never** accepts a file path parameter. It accepts only integer `(seq, index)`, resolves the entry from `store.list_timeline_items()`, enforces a strict 10-extension allowlist (`.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.svg`, `.md`, `.txt`, `.log`, `.json`), and rejects `.py`, `.db`, or unlisted files with `403`/`404`. |
| **Stored XSS in Web UI, SVG Media & HTML Reports** | All HTTP responses send `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `Referrer-Policy: no-referrer`. `.svg` media adds `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'`. Standalone HTML reports escape every dynamic string via `html.escape(..., quote=True)`. |
| **Filesystem Path Traversal** | All identifiers (`member`, `channel`, `task`, `checkpoint`, `hook`) are validated against strict lowercase `[a-z0-9][a-z0-9_-]*` regexes rejecting `..`, `/`, and `\`. Worktree, clone, and checkpoint deletions verify `Path.resolve()` containment inside `<repo_root>/.swarm/` before removal. |
| **Webhook Spoofing & Secret Leakage** | Outbound HTTP webhooks sign raw UTF-8 JSON bodies with `X-Swarm-Signature-256: sha256=<hmac_sha256>`. `HookRecord.to_dict(redact_secret=True)` masks secrets to `"***"`, and `dump_swarm_config_toml()` omits `secret` fields so exported `swarm.toml` files are safe to commit. |
| **macOS GUI Minimal `PATH` Hijack / Missing Tools** | `build_gui_safe_path()` deterministically appends standard Unix/Homebrew tool directories without duplicates so Dock-launched `Codex.app`, `Cursor`, `Windsurf`, and `Claude` resolve `git`, `codex`, `claude`, `gemini`, and `opencode` reliably. |
