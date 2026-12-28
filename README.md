# Agent Swarm (`agent-swarm`) `v1.4.0`

> **零第三方依赖、生产级稳定的通用多智能体协同引擎与 Python SDK** —— 一键打通 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、**Claude Code**、**Google Gemini CLI**、**Cursor**、**Windsurf**、**OpenCode**、容器/远程 Agent 与 **自定义 Python 应用 (`SwarmClient` SDK)**：内置 7 大主流客户端安装器与 7 大 Worker 驱动、SQLite WAL 吞吐基准压测 (`benchmark`)、HMAC-SHA256 事件 Webhooks (`hook`)、DB + Git Worktree 时光机快照回滚 (`checkpoint`)、Streamable HTTP `/mcp` 远程接入、多仓库 `swarms` 全局中心、HMAC Bearer 鉴权 (`auth`)、强制文件作用域护栏 (`--own`)、合并前测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、FTS5 全文检索、有向无环 `Task DAG`、声明式 `swarm.toml` 与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v1.4.0-10B981)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9--3.13%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

> **快速导航**：[安装与 30s 上手](#安装与-30-秒快速上手-installation--quickstart) • [7 大客户端一键接入](#1-七大主流-agent-客户端零配置一键接入-install--v140) • [性能基准压测 (`benchmark`)](#2-sqlite-wal-与并行-dag-性能基准压测-benchmark--v140) • [系统架构深潜 (`ARCHITECTURE.md`)](ARCHITECTURE.md) • [事件 Webhooks (`hook`)](#3-事件-webhooks-hmac-sha256-签名与生命周期钩子-hook) • [时光机回滚 (`checkpoint`)](#4-无损检查点快照与-db--git-worktree-时光机回滚-checkpoint) • [Python SDK](#5-python-嵌入式-sdk-swarmclient-与进程内-python-函数-worker) • [Cookbook](examples/cookbook_codex_claude.toml) • [`CHANGELOG.md`](CHANGELOG.md) • [`CONTRIBUTING.md`](CONTRIBUTING.md)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` `v1.4.0` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+ 至 Python 3.13+，零 `pip` 第三方依赖，无需 Node/npm 构建，零 `ResourceWarning` 句柄泄漏）** 提供了开箱即用的生产级多智能体协同基座（完整底层原理请参阅 **[`ARCHITECTURE.md`](ARCHITECTURE.md)**）：

- **7 大主流客户端一键安装器 + 7 大 Worker 执行驱动 (`v1.4.0`)**：`agent-swarm install <codex|claude|cursor|gemini|windsurf|opencode|generic> [--write] [--http-url ...]` 自动写入带 macOS GUI 安全 `PATH` 的 MCP 配置与 `SKILL.md`；后台 `SwarmRunner` 原生支持 `codex`、`claude`、`gemini`、`opencode`、`python`（进程内函数）、`command`（任意自定义脚本）与 `mock` 七大驱动混合编队！
- **内置无污染 SQLite WAL + 并行 DAG 吞吐基准压测 (`benchmark` — `v1.4.0`)**：一行命令 `agent-swarm benchmark` 或运行独立套件 [`benchmarks/bench_swarm.py`](benchmarks/bench_swarm.py)，在隔离临时目录中实测本机 WAL 并发写入吞吐、p50/p95 延迟、`#seq` 点读 OPS、FTS5 全文检索 QPS、在线热备份耗时与 4-Worker 菱形 DAG 扇出/扇入延迟。
- **HMAC-SHA256 事件 Webhooks 与 Shell 生命周期钩子 (`hook` — `v1.3.0+`)**：支持订阅 `on_done`、`on_task_done`、`on_stall`、`on_error`、`on_quota`、`on_merge`、`on_checkpoint`、`*`，内置 `X-Swarm-Signature-256` 防伪签名与投递审计表。
- **无损在线检查点与 DB + Git Worktree 时光机回滚 (`checkpoint` — `v1.2.0+`)**：SQLite 在线热备份 + Worker Git 分支 SHA 快照，回滚前自动创建 `pre-restore-*` 安全备份（支持随时重做 Roll-Forward）。
- **Python 嵌入式 SDK (`SwarmClient` — `v1.1.0+`) + Streamable HTTP `/mcp` + 多仓库 Hub + Bearer 鉴权 (`v0.9`–`v1.0`)**。
- **强制文件作用域护栏 (`--own`) + 合并前测试门禁 (`verify`) + 无损三方冲突预检 (`check-merge`) + 终端 `curses` TUI (`tui`) + FTS5 全文检索 (`search`) + 单文件 HTML 战报 (`export`) + 有向无环 `Task DAG` + 声明式 `swarm.toml` + `doctor --repair` 自愈 (`v0.1`–`v0.8`)**。

---

## 系统架构 (Architecture)

> 完整的五层架构规范、SQLite WAL 两级写争用锁模型、两阶段因果波（2-Pass Causal-Wave）调度器、双门禁 Worktree 安全合并时序图以及纵深安全威胁矩阵详见 **[`ARCHITECTURE.md`](ARCHITECTURE.md)**。

```mermaid
flowchart TB
    subgraph Operators["7 MCP Client Hosts, Python SDK & Human Consoles"]
        Hosts["Codex.app / codex • Claude Code • Gemini CLI<br/>Cursor • Windsurf • OpenCode"]
        SDK["Python SwarmClient SDK & Benchmarks<br/>(Local SQLite OR Remote HTTP /mcp)"]
        Webhooks["External CI / Slack / PagerDuty<br/>(HMAC-SHA256 Webhooks & Shell Hooks)"]
        Consoles["Live SSE Web Dashboard • curses TUI • CLI"]
    end

    subgraph Interfaces["Quad-Access Layer + 8 MCP Resources"]
        MCPStdio["MCP stdio Server<br/>(NDJSON & Content-Length)"]
        MCPHTTP["Streamable HTTP /mcp + REST/SSE<br/>(Bearer Auth • 4MB DoS Guard • Batch JSON-RPC)"]
        CLI["Shell CLI (agent-swarm v1.4.0)<br/>(install|benchmark|hook|checkpoint|swarms|auth|policy|verify|check-merge|tui|task...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + Checkpoints + Hooks Audit"]
        Store[(".swarm/swarm.db + checkpoints/ + artifacts/ + logs/<br/>WAL Micro-Benchmark • Lifecycle Hooks • Time-Travel Backup/Restore<br/>Bearer Auth • Guardrails • Acyclic Task DAG • FTS5 Search • Telemetry")]
    end

    subgraph Execution["Gated Merger, Hook Dispatcher & 7 Worker Drivers"]
        Runner["SwarmRunner + WorkspaceManager<br/>(2-Pass Causal Waves • Git Snapshot/Rollback • Scope & Test Gates)"]
        Spawned["7 Pluggable Worker Drivers<br/>(Codex • Claude • Gemini • OpenCode • Python • Command • Mock)"]
    end

    Hosts --> MCPStdio
    Hosts --> MCPHTTP
    Hosts --> CLI
    SDK <--> Store
    SDK --> MCPHTTP
    Consoles <--> MCPHTTP
    Consoles <--> Store
    MCPStdio <--> Store
    MCPHTTP <--> Store
    CLI <--> Store
    Store <--> Runner
    Runner --> Spawned
    Runner --> Webhooks
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm --version

# 1. 运行内置三大演示 + WAL/DAG 吞吐基准压测套件
/usr/bin/python3 examples/demo_swarm.py
/usr/bin/python3 examples/sdk_quickstart.py
/usr/bin/python3 examples/dag_pipeline_demo.py
/usr/bin/python3 benchmarks/bench_swarm.py
# 加上 --keep-web 在浏览器中交互体验（`/` 聚焦搜索，`Esc` 关闭抽屉/弹窗）：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App / Claude / Gemini / Cursor / Windsurf / OpenCode 并运行体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 使用内置「Codex 双 Worktree 主写 + Claude 独立验收」Cookbook 配方一键发车！
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
./bin/agent-swarm up --from-config examples/cookbook_codex_claude.toml
./bin/agent-swarm tui
```

### 方式二：通过 `pipx` 或 `uvx` 全局安装 / 即时调用

```bash
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm --version && agent-swarm install codex --write && agent-swarm doctor

# 或使用 uvx 免安装直接运行：
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm benchmark
```

---

## 核心使用指南 (Detailed Guides)

### 1. 七大主流 Agent 客户端零配置一键接入 (`install` — `v1.4.0`)

不加 `--write` 默认安全预览配置差异（Dry-Run）；加 `--scope project --write` 可写入当前项目目录；加 `--http-url http://127.0.0.1:8765/mcp` 可生成远程 Streamable HTTP MCP 配置：

```bash
./bin/agent-swarm install codex --write     # OpenAI Codex.app (macOS 桌面端) & codex CLI (~/.codex/config.toml + 双目录 SKILL.md)
./bin/agent-swarm install claude --write    # Claude Code (~/.claude.json / .mcp.json + skills)
./bin/agent-swarm install gemini --write    # Google Gemini CLI (~/.gemini/settings.json + ~/.gemini/skills/)
./bin/agent-swarm install cursor --write    # Cursor IDE (~/.cursor/mcp.json + skills)
./bin/agent-swarm install windsurf --write  # Windsurf IDE (~/.codeium/windsurf/mcp_config.json + skills)
./bin/agent-swarm install opencode --write  # OpenCode CLI (~/.config/opencode/opencode.json + .agents/skills/)
./bin/agent-swarm install generic           # 打印通用 stdio / Streamable HTTP MCP 配置模板
```

- **macOS 桌面应用 GUI 安全 `PATH` 自动注入**：所有本地 stdio 配置均自动注入 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin` 等完整工具链路径，彻底解决从 Dock 启动 `Codex.app`、`Cursor`、`Windsurf` 时找不到 CLI 二进制的问题；`CodexAdapter` 还会自动探测 `/Applications/Codex.app` 应用包内置二进制。
- **七大后台 Worker 驱动自由混编**：`--driver codex|claude|gemini|opencode|python|command|mock`（`opencode` 驱动支持 `SWARM_OPENCODE_CMD` 与 `--session` 会话续接；Codex 提示词模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)）。

---

### 2. SQLite WAL 与并行 DAG 性能基准压测 (`benchmark` — `v1.4.0`)

在完全隔离的临时数据库与独立注册表中实测本机多智能体吞吐性能（100% 零污染当前仓库与全局注册表）：

```bash
# CLI 一键运行 WAL 存储微基准测试（支持 --json 输出）
./bin/agent-swarm benchmark --messages 300 --readers 4

# 或运行完整 Markdown 压测套件（WAL 读写/点读/FTS5/热备份 + 4-Worker 菱形 DAG 并发调度压测）
/usr/bin/python3 benchmarks/bench_swarm.py --messages 300
```

---

### 3. 事件 Webhooks（HMAC-SHA256 签名）与生命周期钩子 (`hook`)

```bash
./bin/agent-swarm hook add --id ci-webhook --kind http \
  --target "https://hooks.example.com/agent-swarm" \
  --events on_done,on_task_done,on_stall,on_error \
  --secret "my-webhook-signing-secret"

./bin/agent-swarm hook test ci-webhook
./bin/agent-swarm hook deliveries
```

服务端 6 行 Python 校验 `X-Swarm-Signature-256` 签名：

```python
import hashlib, hmac

def verify_swarm_webhook(raw_body: bytes, signature_header: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header or "")
```

---

### 4. 无损检查点快照与 DB + Git Worktree 时光机回滚 (`checkpoint`)

```bash
./bin/agent-swarm checkpoint create --label "before-auth-migration"
./bin/agent-swarm checkpoint list
# 一键回滚消息板、DAG 状态与各 Worker 的 Git worktree（自动先保存 pre-restore-* 安全备份，支持随时重做！）：
./bin/agent-swarm checkpoint restore cp-1
```

---

### 5. Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker

```python
from agent_swarm import PythonWorkerContext, SwarmClient

def analyzer(ctx: PythonWorkerContext) -> None:
    (ctx.workspace_path / "metrics.json").write_text('{"ok": true}\n', encoding="utf-8")
    ctx.post("@coordinator [done] [task:t-analyze] Metrics written to metrics.json")

with SwarmClient(db_path=".swarm/swarm.db", embedded_runner=True) as client:
    client.register_callable_worker("analyzer", analyzer, owned_paths=["metrics.json"])
    client.create_task("Collect repo metrics", task_id="t-analyze", assignee="analyzer")
    bench = client.benchmark(message_count=100)
```

---

### 6. HTTP `/mcp` 鉴权、文件作用域护栏 (`--own`)、终端 TUI、FTS5 搜索与 Web 看板

```bash
# 开启 256-bit Bearer 鉴权 + Streamable HTTP /mcp + 全局多仓库 Swarm 发现
./bin/agent-swarm auth enable && ./bin/agent-swarm web --port 8765 --require-auth
./bin/agent-swarm swarms

# 绑定 Glob 文件作用域护栏 (--own) + 合并前测试门禁 (--verify-cmd) + 无损三方冲突预检
./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" --verify-cmd "/usr/bin/python3 -m unittest" --brief "..."
./bin/agent-swarm verify api && ./bin/agent-swarm check-merge api && ./bin/agent-swarm merge api

# 终端 curses TUI、FTS5 全文检索、回合遥测、单文件 HTML 战报与 Doctor 一键自愈
./bin/agent-swarm tui
./bin/agent-swarm search "SERVICE_STATUS"
./bin/agent-swarm export --format html --output swarm-report.html
./bin/agent-swarm doctor --repair
```

Web 看板（`./bin/agent-swarm web`）同步内置 **6 客户端 HTTP MCP 配置切换器**、**一键 `Run WAL Throughput Benchmark`**、**Webhooks 投递审计台**、**Time-Travel 时光机**、**Guardrails 护栏门禁**、**三方冲突预检**、**FTS5 即时搜索**与 **8 大 MCP Resources**（`swarm://board/{status,messages,tasks,timeline,stats,checkpoints,hooks}` 与 `swarm://ui/dashboard`）。

---

## 项目目录结构、架构文档与测试

- 系统底层架构与安全设计规范：**[`ARCHITECTURE.md`](ARCHITECTURE.md)**
- 贡献指南与新驱动开发规范：**[`CONTRIBUTING.md`](CONTRIBUTING.md)**
- 版本演进日志 (`v0.1.0` – `v1.4.0`)：**[`CHANGELOG.md`](CHANGELOG.md)**

```bash
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
/usr/bin/python3 -W error::ResourceWarning benchmarks/bench_swarm.py --messages 200
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
/usr/bin/python3 -W error::ResourceWarning examples/sdk_quickstart.py
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
```
