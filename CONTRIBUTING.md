# Contributing to Agent Swarm (`agent-swarm`)

Thank you for contributing to **`agent-swarm`**! Our mission is to make native-grade multi-agent coordination accessible to **any** coding agent (`OpenAI Codex App`, `Codex CLI`, `Claude Code`, `Gemini CLI`, `Cursor`, `Windsurf`, `OpenCode`, and custom terminal/Python agents) with **zero third-party runtime dependencies**.

> For a deep dive into the SQLite WAL concurrency engine, 2-pass causal-wave runner, two-gate worktree merge protocol, and security model, read **[`ARCHITECTURE.md`](ARCHITECTURE.md)**.

---

## 1. Core Engineering Principles

1. **100% Python Standard Library (Python 3.9–3.13+)**:
   - `agent-swarm` must run out of the box on stock macOS `/usr/bin/python3` (**Python 3.9.6**) as well as Python 3.10, 3.11, 3.12, and 3.13 on Linux and macOS—with **zero `pip` packages** and **no Node/npm frontend build step**.
   - **Every `.py` file MUST begin with `from __future__ import annotations`**.
   - Avoid Python 3.10+ runtime-only constructs:
     - No `match` / `case` statements
     - No `@dataclass(slots=True)` or `@dataclass(kw_only=True)`
     - No `tomllib` imports (use `agent_swarm.protocol.parse_simple_toml`)
     - No runtime union checks like `isinstance(x, int | str)` (use `isinstance(x, (int, str))`)
2. **Zero `ResourceWarning` Hygiene**:
   - Always close `SwarmStore` instances (`store.close()` or `with SwarmStore(db_path) as store:`), `SwarmWebServer` (`server.stop()`), `SwarmRunner` (`runner.stop()`), and `subprocess.Popen` pipes (`stdout`/`stderr`/`stdin` + `proc.wait()`) deterministically in `finally:` blocks.
   - All tests must pass under `python3 -W error::ResourceWarning`.
3. **Dual-Mode Parity (MCP + CLI + Web/TUI)**:
   - Every new coordination primitive added to `SwarmStore` / `SwarmRunner` should be wired through `SwarmToolHandler` (`agent_swarm/tools.py`) so stdio MCP, Streamable HTTP `/mcp`, the `agent-swarm` CLI, and the Web/TUI consoles share one single source of truth.

---

## 2. Repository Module Map

| Path | Responsibility |
| :--- | :--- |
| `agent_swarm/protocol.py` | Data records (`MemberRecord`, `MessageRecord`, `ChannelRecord`, `TaskRecord`), `@mention` & `Screenshot:` parsers, `owned_paths` glob engine, `swarm.toml` parser/serializer, and multi-swarm registry helpers. |
| `agent_swarm/store.py` | Thread-safe SQLite WAL store (messages, FTS5 search, channels, roster cursors, Task DAG, guardrail policies, HMAC Bearer tokens, telemetry, compaction, warm fork/handoff digests). |
| `agent_swarm/workspaces.py` | Git `inherit` / `worktree` / `branch` isolation, non-destructive 3-way `check_merge` conflict simulator, `inspect_workspace` unified diffs, and two-gate (`owned_paths` + `verify_cmd`) `merge_workspace`. |
| `agent_swarm/adapters.py` | Pluggable CLI & in-process worker drivers (`codex`, `claude`, `gemini`, `opencode`, `python`, `command`, `mock`), GUI-safe `PATH` & `/Applications/Codex.app` discovery, prompt builder, and live stdout/stderr turn log teeing. |
| `agent_swarm/runner.py` | Atomic causal-wave `SwarmRunner`, DAG auto-dispatcher, `SIGINT` soft-interrupt/steer, automatic 429 quota failover, `CoordinatorSupervisor`, `doctor` diagnostics, and HTML/Markdown/JSON report exporter. |
| `agent_swarm/tui.py` | Zero-dependency interactive `curses` terminal dashboard and `render_tui_snapshot` box-drawn renderer. |
| `agent_swarm/sdk.py` | High-level `SwarmClient` & `SwarmRPCError` Python SDK supporting both local SQLite + embedded `SwarmRunner` and remote Streamable HTTP `/mcp`. |
| `agent_swarm/tools.py` | Unified MCP JSON Schemas (`TOOL_SCHEMAS`), heterogeneous `PRESETS`, and `SwarmToolHandler`. |
| `agent_swarm/mcp_server.py` | Transport-agnostic JSON-RPC 2.0 MCP engine (NDJSON stdio, `Content-Length` LSP framing, and HTTP single/batch dispatch + 6 MCP Resources). |
| `agent_swarm/cli.py` | `agent-swarm` CLI subcommands and `install codex|claude|cursor|generic` configurator. |
| `agent_swarm/web_server.py` & `web_static/` | ThreadingHTTPServer + SSE + Streamable HTTP `/mcp` + Bearer auth guard + vanilla JS/CSS single-page dashboard. |
| `skills/` | Operational `SKILL.md` playbooks for Coordinators and Workers plus `skills/codex/AGENTS.md`. |
| `examples/` | Self-contained runnable showcases (`demo_swarm.py`, `dag_pipeline_demo.py`, `sdk_quickstart.py`) and `cookbook_codex_claude.toml`. |
| `benchmarks/` | Isolated SQLite WAL + 4-worker parallel Task DAG throughput benchmark (`bench_swarm.py`). |
| `tests/` | Standard-library `unittest` suite (`test_store`, `test_runtime`, `test_mcp_and_cli`, `test_web`, `test_e2e_swarm`, `test_stress`, `test_sdk`). |

---

## 3. Local Development & Verification Commands

No virtual environment or `pip install` is required:

```bash
# 1. Run the complete test suite with ResourceWarnings promoted to hard errors
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v

# 2. Run all three end-to-end showcase scripts & the WAL/DAG benchmark suite
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
/usr/bin/python3 -W error::ResourceWarning examples/sdk_quickstart.py
/usr/bin/python3 -W error::ResourceWarning benchmarks/bench_swarm.py --messages 100

# 3. Validate the declarative heterogeneous cookbook config
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml

# 4. Check CLI version & environment doctor
./bin/agent-swarm --version
./bin/agent-swarm doctor
```

---

## 4. Adding a New CLI Agent Driver

1. **Quick Prototyping (Zero Code Changes)**:
   Use `--driver command` with `SWARM_CUSTOM_CMD="/path/to/your-cli-wrapper"` (or `--model "cmd:/path/to/wrapper"`). Your wrapper receives the full formatted turn prompt on `stdin` plus `SWARM_DB`, `SWARM_AGENT_NAME`, `SWARM_ROLE=worker`, and `SWARM_UNREAD_JSON` in `os.environ`.
2. **First-Class Built-In Driver (`agent_swarm/adapters.py`)**:
   - Subclass `BaseAdapter` (`driver_name`, `default_binary`, `env_override_var`, `default_models`, `description`).
   - Implement command construction and execution using `self.build_env(...)` (which injects `build_gui_safe_path()`) and stream turn output to `.swarm/logs/<member.name>.log`.
   - Map rate-limit / 429 outputs via `is_quota_error(...)` to `AdapterResult(ok=False, quota_exhausted=True, ...)` so `SWARM_QUOTA_FALLBACK` automatic cross-driver failover works seamlessly.
   - Register your adapter class in `_ADAPTER_CLASSES` and `VALID_DRIVERS`, and add command-construction + execution unit tests in `tests/test_runtime.py`.

---

## 5. Security & Guardrail Checklist for PRs

- Validate all member, channel, and task identifiers with `validate_member_name`, `validate_channel_name`, and `validate_task_id` before constructing filesystem paths or Git refs.
- Never serve arbitrary user-supplied filesystem paths over HTTP (`/api/media` must resolve strictly from indexed `(seq, index)` timeline records and extension allowlists with `X-Content-Type-Options: nosniff`).
- Escape all user/agent-authored strings with `html.escape(..., quote=True)` in HTML exports and use `textContent` / safe escaping in `web_static/app.js`.
- Use `hmac.compare_digest` for all token comparisons.
