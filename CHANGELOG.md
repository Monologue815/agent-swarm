# Changelog

All notable changes to **`agent-swarm`** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.5.0] - 2026-12-28

### Added
- **Versioned Shared Knowledge Base & Agent Memory Vault (`MemoryRecord` & `knowledge_memory`)**: Persistent `(namespace, key)` fact store supporting monotonically versioned updates (`v1 -> v2`), tags, `source_seq` provenance, `pinned` flag, multi-token `search_memory`, and `[[memory]]` round-trip configuration in `swarm.toml`.
- **Automatic Pinned Team Knowledge Prompt Injection**: `SwarmRunner` and `CoordinatorSupervisor` automatically inject `pinned=True` memory facts (`## Pinned Team Knowledge & Architectural Decisions`) into every worker turn so long-running swarms never drift from architectural conventions even after board compaction, plus `PythonWorkerContext.get_memory` / `set_memory` and XSS-escaped memory sections in `export_swarm_report`.
- **CLI, MCP, TUI, SDK & Web Memory Vault**: `agent-swarm memory <set|get|list|search|delete> [--ns ...] [--pin|--unpin] [--tag ...]`, TUI `Mem:<pinned>/<total>` header counter, `SwarmClient` memory methods, 9th MCP Resource `swarm://board/memory`, and Web Dashboard **5th Overview Tab `Memory` (Shared Knowledge Vault)** (`GET/POST /api/memory`).

---

## [1.4.0] - 2026-12-28

### Added
- **7-Target Cross-Agent Installer (`agent-swarm install`)**: Added first-class `--write` and `--http-url` MCP + `SKILL.md` installers for **`gemini`** (Google Gemini CLI `~/.gemini/settings.json`), **`windsurf`** (Windsurf IDE `~/.codeium/windsurf/mcp_config.json`), and **`opencode`** (OpenCode CLI `~/.config/opencode/opencode.json`) alongside **`codex`**, **`claude`**, **`cursor`**, and **`generic`**, with GUI-safe `PATH` injection across stdio targets and `client_integrations` probes in `doctor`.
- **OpenCode Worker Driver (`driver="opencode"` / `OpenCodeAdapter`)**: Headless `opencode run --format json [--session <id>] [-m <model>]` execution, JSON/JSONL session & assistant text extraction, 429 quota auto-failover integration, and `SWARM_OPENCODE_CMD` override.
- **SQLite WAL Throughput Micro-Benchmark Suite (`benchmark`)**: Isolated, registry-safe `SwarmStore.run_micro_benchmark`, `agent-swarm benchmark`, `SwarmClient.benchmark()`, Web `Run WAL Throughput Benchmark` button (`POST /api/benchmark`), and standalone [`benchmarks/bench_swarm.py`](benchmarks/bench_swarm.py) combining WAL write/point-read/FTS5/checkpoint benchmarks with a 4-worker parallel Diamond DAG benchmark.
- **Systems Architecture & Security Specification ([`ARCHITECTURE.md`](ARCHITECTURE.md))**: Deep-dive specification covering the 5-plane architecture, 2-tier WAL write-contention & 2-pass causal-wave runner design, two-gate worktree merge protocol, and defense-in-depth security model.

---

## [1.3.0] - 2026-12-28

### Added
- **HMAC-SHA256 Event Webhooks & Shell Lifecycle Hooks (`HookRecord` & `fire_lifecycle_hooks`)**: Subscribe `http` webhooks (signed with `X-Swarm-Signature-256: sha256=<hex>` HMAC-SHA256, `X-Swarm-Event`, `X-Swarm-Hook-Id`) or `command` shell hooks (`SWARM_HOOK_EVENT` + JSON envelope on `stdin`) to `on_done`, `on_task_done`, `on_stall`, `on_error`, `on_quota`, `on_merge`, `on_checkpoint`, or `*`, backed by SQLite `hooks` and `hook_deliveries` audit tables.
- **Automatic Lifecycle Event Firing**: Wired into `SwarmRunner` (`on_task_done`, `on_done`, `on_stall`, `on_error`, `on_quota`) and `SwarmToolHandler` (`on_merge`, `on_checkpoint`, `on_done`).
- **Declarative `[[hooks]]`, CLI, SDK, 8th MCP Resource & Web UI**: `[[hooks]]` in `swarm.toml` (redacting secrets on export), `agent-swarm hook <add|list|show|enable|disable|delete|test|deliveries>`, `SwarmClient` hook methods, `swarm://board/hooks` MCP resource, and Web Dashboard **Lifecycle Webhooks & Shell Hooks Deck** (`GET/POST /api/hooks`).

---

## [1.2.0] - 2026-12-28

### Added
- **Online SQLite Checkpoints & Undoable Time-Travel Restore (`SwarmStore`)**: `create_checkpoint`, `list_checkpoints`, `get_checkpoint`, `restore_checkpoint` (using SQLite online `.backup()` with automatic `pre-restore-*` safety backup so every rollback can itself be rolled forward!), `delete_checkpoint`, and `validate_checkpoint_id`.
- **Git Branch & Worktree Commit Ref Snapshots & Rollback (`WorkspaceManager`)**: `snapshot_git_state` and `restore_git_state` recording `HEAD` and `swarm/*` worker branch SHAs in checkpoint manifests and rolling back worktrees (`git reset --hard` + `git clean -fd`) safely without clobbering dirty main working trees.
- **CLI, MCP, SDK & Web Time-Travel Controls**: `agent-swarm checkpoint <create|list|show|restore|delete>`, `swarm(action="checkpoint", ...)`, `SwarmClient.create_checkpoint` / `restore_checkpoint`, 7th MCP Resource `swarm://board/checkpoints`, and Web Dashboard **Time-Travel Checkpoints Deck** (`GET/POST /api/checkpoints`).

---

## [1.1.0] - 2026-12-28

### Added
- **Python Embedding SDK (`SwarmClient` & `SwarmRPCError` in `agent_swarm/sdk.py`)**: Unified context-managed Python client supporting both **Local SQLite + Embedded `SwarmRunner`** (`SwarmClient(db_path=..., embedded_runner=True)`) and **Remote Streamable HTTP `/mcp`** (`SwarmClient(http_url="http://.../mcp", auth_token=..., agent_name=...)`) across roster, board, Task DAG, FTS5 search, guardrails, telemetry, and MCP resources.
- **In-Process Python Callable Worker Driver (`driver="python"`)**: `PythonCallableAdapter`, `PythonWorkerContext` (`ctx.post`, `ctx.read`), `register_python_worker`, and `SwarmClient.register_callable_worker` allowing pure Python functions or custom LLM SDK pipelines to execute as first-class swarm workers alongside CLI agents (`codex`, `claude`, `gemini`) with full turn logging and telemetry.
- **Store & Web SDK DX**: Added `SwarmStore.get_message(seq)`, Web `Hub / MCP` Python `SwarmClient` Quick-Connect copy snippet, `spawn:python` inspector support, [`examples/sdk_quickstart.py`](examples/sdk_quickstart.py), and `tests/test_sdk.py`.

---

## [1.0.0] - 2026-12-28

### Added
- **High-Contention SQLite WAL Retry & Deterministic Connection Lifecycle**: Automatic jittered write-lock retry helper in `SwarmStore` supporting 20+ concurrent writer/reader threads without `sqlite3.OperationalError`, plus `SwarmStore.close()` and context-manager (`with SwarmStore(...)`) cleanup.
- **CLI `--version` (`-V`) & Web Release Badge**: `agent-swarm --version` (`agent-swarm 1.0.0`), `version` field in `GET /api/health` and `GET /api/state`, live header version pill, and keyboard shortcuts (`/` to focus FTS5 search, `Escape` to close topmost drawer/modal).
- **Cookbook & Diamond DAG Showcase**: Added ready-to-apply [`examples/cookbook_codex_claude.toml`](examples/cookbook_codex_claude.toml) heterogeneous `swarm.toml` recipe, [`examples/dag_pipeline_demo.py`](examples/dag_pipeline_demo.py) 4-task fan-out/fan-in diamond DAG showcase, [`CHANGELOG.md`](CHANGELOG.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), and 20-thread concurrency torture suite (`tests/test_stress.py`).
- **PEP 621 Production Packaging Metadata**: Complete `pyproject.toml` classifiers, keywords, project URLs, and zero-`ResourceWarning` hygiene verified under `python3 -W error::ResourceWarning`.

---

## [0.9.0] - 2026-12-28

### Added
- **Streamable HTTP MCP Transport (`POST /mcp` & `GET /mcp`)**: Transport-agnostic `MCPServer.dispatch_jsonrpc_payload` supporting single requests, `202 Accepted` notifications, JSON-RPC 2.0 batch arrays, `X-Swarm-Agent` caller headers, and `agent-swarm install <target> --http-url <url>`.
- **Constant-Time Bearer-Token Auth & HTTP Hardening**: 256-bit token generation (`secrets.token_hex(32)`), `hmac.compare_digest` verification (`agent-swarm auth enable|status|rotate|disable`), automatic auth enforcement on `--require-auth` and non-loopback binds, 4 MB `413 Payload Too Large` DoS guard, strict path-traversal rejection, security headers, and Web `Unlock Swarm Console` modal.
- **Multi-Swarm Local Workspace Hub**: Automatic `~/.agent-swarm/registry.json` registration (with sandbox-safe temp fallback), `discover_swarms()`, `agent-swarm swarms`, `GET /api/swarms`, `doctor` `security` check, and Web `Hub / MCP` switcher modal.

---

## [0.8.0] - 2026-12-28

### Added
- **Enforced File-Scope Ownership Guardrails (`owned_paths`)**: Ordered positive and `!` negated glob engine (`match_owned_path`, `audit_owned_paths`), `add --own`, `agent-swarm policy`, `[[workers]] owned_paths` in `swarm.toml`, prompt guardrail injection, and cross-worker overlap collision detection (`check_scope_collisions`).
- **Two-Gate Protected Worktree Merges (`verify_cmd`)**: `WorkspaceManager.run_verification_gate`, `agent-swarm verify`, and pre-merge Gate 1 (`scope_violation`) + Gate 2 (`verify_failed`) enforcement on `merge` (with `--force` override and Web Inspector Guardrails Deck).

---

## [0.7.0] - 2026-12-28

### Added
- **Zero-Dependency Interactive Terminal `curses` TUI (`agent-swarm tui`)**: Full-screen multi-pane terminal dashboard (channels, roster cursor, live worker log inspector, wrapped board stream, hotkeys for post/steer/merge-check) plus `agent-swarm tui --snapshot` (`render_tui_snapshot`) and `SwarmStore.get_board_digest`.
- **Non-Destructive Worktree Pre-Merge Conflict Predictor (`check-merge`)**: Simulates 3-way Git merges in an external temporary detached worktree leaving `repo_root` 100% untouched (`agent-swarm check-merge` exit `0`/`2`, `GET /api/members/check-merge`, and Web `Merge Ready` / `Request Rebase` banner).

---

## [0.6.0] - 2026-12-28

### Added
- **SQLite FTS5 Full-Text Search**: Trigger-synced `messages_fts` + `.swarm/artifacts/` full-text search with special-character token sanitization and `LIKE` fallback (`agent-swarm search`, `read_board(query=...)`, and Web instant search bar).
- **Per-Worker Turn Telemetry (`stats`)**: Automatic turn latency, success/interrupt/429 counters, `agent-swarm stats`, 6th MCP resource `swarm://board/stats`, and Web `Telemetry & Maintenance` tab.
- **Non-Destructive Board Compaction & Single-File HTML Run Reports**: `agent-swarm compact` preserving `[done]` milestones and monotonic `#seq`, plus XSS-escaped standalone `agent-swarm export --format html|markdown|json`.

---

## [0.5.0] - 2026-12-28

### Added
- **Structured Task Board & Acyclic DAG Pipelines**: SQLite `tasks` store with cycle detection, Kahn topological `build_task_graph()`, `[[tasks]]` in `swarm.toml`, `agent-swarm task` CLI, 5th MCP resource `swarm://board/tasks`, Web `Tasks / DAG` drawer, and automatic `[done] [task:<id>]` upstream unblock & downstream dispatch in `SwarmRunner`.

---

## [0.4.0] - 2026-12-28

### Added
- **Declarative `swarm.toml` Configuration**: Pure-stdlib TOML parser & serializer (`parse_simple_toml`, `load_swarm_config`, `dump_swarm_config_toml`), `agent-swarm config init|validate|apply|export`, `agent-swarm up --from-config swarm.toml`, and Web `swarm.toml` import/export modal.
- **Self-Repairing `doctor` Diagnostics**: `agent-swarm doctor [--repair]` and `SwarmStore.health_check()` checking Python/SQLite WAL, Git worktrees, CLI binaries, `Codex.app` config, and automatically recovering orphaned crashed worker PIDs.

---

## [0.3.0] - 2026-12-28

### Added
- **Full Native-Swarm Parity**: Exact `#seq` point-reads (`read_board(seqs=[...])` / `read --seq`), warm context & branch-point `add --fork` (including Claude `--fork-session`), live `SIGINT` soft `interrupt --steer`, cross-driver hot migration & `SWARM_QUOTA_FALLBACK` auto-failover, `agent-swarm supervise --notify`, and `Screenshot:` / `Artifact:` Visual Timeline + MCP Resources (`swarm://board/*`, `swarm://ui/dashboard`).

---

## [0.2.0] - 2026-12-27

### Added
- **OpenAI Codex App (macOS Desktop) Zero-Config Integration**: GUI-safe `[mcp_servers.agent_swarm.env]` `PATH` injection, `/Applications/Codex.app` binary auto-discovery, and dual `~/.agents/skills/` + `~/.codex/skills/` skill installation.
- **Observability, Presets & Resilience**: Web Worktree Git Diff Viewer + 1-Click Merge + Live Worker Logs drawer (`agent-swarm diff`, `agent-swarm logs --follow`), heterogeneous presets (`codex-claude-cross`, `parallel-fullstack`, `review-council`), Stall Watchdog (`SWARM_STALL_TIMEOUT`), and `>8000`-char `.swarm/artifacts/` offloading.

---

## [0.1.0] - 2026-12-27

### Added
- **Initial Release**: Zero-dependency SQLite WAL shared message board, `@mention` wakeup doorbell protocol, channels, dual-mode MCP stdio server (NDJSON + `Content-Length` framing) & `agent-swarm` CLI, headless worker spawning (`codex`, `claude`, `gemini`, `command`, `mock`), Git worktree/clone isolation, external multi-terminal `join` mode, real-time SSE Web Dashboard, and Coordinator/Worker `SKILL.md` playbooks.

[1.5.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.5.0
[1.4.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.4.0
[1.3.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.3.0
[1.2.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.2.0
[1.1.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.1.0
[1.0.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v1.0.0
[0.9.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.9.0
[0.8.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.8.0
[0.7.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.7.0
[0.6.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.6.0
[0.5.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.5.0
[0.4.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.4.0
[0.3.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.3.0
[0.2.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.2.0
[0.1.0]: https://github.com/Monologue815/agent-swarm/releases/tag/v0.1.0
