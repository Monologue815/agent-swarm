# Agent Swarm (`agent-swarm`) `v1.5.0`

> **零第三方依赖、生产级稳定的通用多智能体协同引擎与 Python SDK** —— 一键打通 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、**Claude Code**、**Google Gemini CLI**、**Cursor**、**Windsurf**、**OpenCode**、容器/远程 Agent 与 **自定义 Python 应用 (`SwarmClient` SDK)**：内置版本化共享知识库与置顶记忆自动注入 (`memory`)、7 大客户端安装器与 7 大 Worker 驱动、SQLite WAL 吞吐基准压测 (`benchmark`)、HMAC-SHA256 事件 Webhooks (`hook`)、DB + Git Worktree 时光机快照回滚 (`checkpoint`)、Streamable HTTP `/mcp` 远程接入、多仓库 `swarms` 全局中心、HMAC Bearer 鉴权 (`auth`)、强制文件作用域护栏 (`--own`)、合并前测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、FTS5 全文检索、有向无环 `Task DAG`、声明式 `swarm.toml` 与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v1.5.0-10B981)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9--3.13%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

> **快速导航**：[安装与 30s 上手](#安装与-30-秒快速上手-installation--quickstart) • [7 大客户端一键接入](#1-七大主流-agent-客户端零配置一键接入-install) • [共享知识库与置顶记忆 (`memory`)](#2-版本化共享知识库与置顶记忆自动注入-memory--v150) • [性能基准压测 (`benchmark`)](#3-sqlite-wal-与并行-dag-性能基准压测-benchmark) • [架构深潜 (`ARCHITECTURE.md`)](ARCHITECTURE.md) • [事件 Webhooks (`hook`)](#4-事件-webhooks-hmac-sha256-签名与时光机快照回滚-checkpoint) • [Python SDK](#5-python-嵌入式-sdk-swarmclient-与进程内-python-函数-worker) • [Cookbook](examples/cookbook_codex_claude.toml) • [`CHANGELOG.md`](CHANGELOG.md) • [`CONTRIBUTING.md`](CONTRIBUTING.md)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` `v1.5.0` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+ 至 Python 3.13+，零 `pip` 第三方依赖，无需 Node/npm 构建，零 `ResourceWarning` 句柄泄漏）** 提供了开箱即用的生产级多智能体协同基座（底层设计详阅 **[`ARCHITECTURE.md`](ARCHITECTURE.md)**）：

- **版本化共享知识库与置顶记忆自动注入 (`memory` — `v1.5.0`)**：提供带命名空间 `(namespace, key)` 与单调递增版本号 (`v1 -> v2`) 的持久化团队记忆金库；标记为 `--pin` (`pinned=True`) 的架构约定与接口契约由 `SwarmRunner` **自动注入每个 Worker 回合提示词**（即使消息板经 `compact` 压缩归档，长周期多轮 Swarm 也绝不遗忘核心规范！），并同步支持 `swarm.toml` `[[memory]]`、`SwarmClient` / `PythonWorkerContext` 读写、第 9 个 MCP 资源 `swarm://board/memory` 与 Web **`Memory` 金库面板**。
- **7 大主流客户端一键安装器 + 7 大 Worker 执行驱动 + WAL 吞吐基准压测 (`v1.4.0+`)**：一行命令配置 `codex`、`claude`、`cursor`、`gemini`、`windsurf`、`opencode`、`generic`（自动注入 macOS GUI 安全 `PATH`）；内置 `agent-swarm benchmark` 与 [`benchmarks/bench_swarm.py`](benchmarks/bench_swarm.py) 实测 ~5k+ WAL 写入/秒与 ~60k+ 点读/秒。
- **HMAC-SHA256 事件 Webhooks (`hook`) + DB & Git Worktree 时光机快照回滚 (`checkpoint` — `v1.2`–`v1.3`)**：支持 `X-Swarm-Signature-256` 防伪 Webhook 推送与带 `pre-restore-*` 安全重做备份的原子回滚。
- **Python 嵌入式 SDK (`SwarmClient` — `v1.1.0+`) + Streamable HTTP `/mcp` + 多仓库 Hub + Bearer 鉴权 (`v0.9`–`v1.0`)**。
- **强制文件作用域护栏 (`--own`) + 合并前测试门禁 (`verify`) + 无损三方冲突预检 (`check-merge`) + 终端 `curses` TUI (`tui`) + FTS5 全文检索 (`search`) + 单文件 HTML 战报 (`export`) + 有向无环 `Task DAG` + 声明式 `swarm.toml` + `doctor --repair` 自愈 (`v0.1`–`v0.8`)**。

---

## 系统架构 (Architecture)

> 五层架构规范、SQLite WAL 两级写争用锁模型、两阶段因果波调度器、双门禁 Worktree 安全合并时序图以及纵深安全威胁矩阵详见 **[`ARCHITECTURE.md`](ARCHITECTURE.md)**。

```mermaid
flowchart TB
    subgraph Operators["7 MCP Client Hosts, Python SDK & Human Consoles"]
        Hosts["Codex.app / codex • Claude Code • Gemini CLI<br/>Cursor • Windsurf • OpenCode"]
        SDK["Python SwarmClient SDK & Benchmarks<br/>(Local SQLite OR Remote HTTP /mcp)"]
        Webhooks["External CI / Slack / PagerDuty<br/>(HMAC-SHA256 Webhooks & Shell Hooks)"]
        Consoles["Live SSE Web Dashboard • curses TUI • CLI"]
    end

    subgraph Interfaces["Quad-Access Layer + 9 MCP Resources"]
        MCPStdio["MCP stdio Server<br/>(NDJSON & Content-Length)"]
        MCPHTTP["Streamable HTTP /mcp + REST/SSE<br/>(Bearer Auth • 4MB DoS Guard • Batch JSON-RPC)"]
        CLI["Shell CLI (agent-swarm v1.5.0)<br/>(memory|install|benchmark|hook|checkpoint|swarms|auth|policy|verify|tui|task...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + Shared Memory Vault"]
        Store[(".swarm/swarm.db + checkpoints/ + artifacts/ + logs/<br/>Pinned Knowledge Memory Vault • Lifecycle Hooks • Time-Travel Checkpoints<br/>Bearer Auth • Guardrails • Acyclic Task DAG • FTS5 Search • Telemetry")]
    end

    subgraph Execution["Gated Merger, Memory Injector & 7 Worker Drivers"]
        Runner["SwarmRunner + WorkspaceManager<br/>(Pinned Memory Auto-Injector • 2-Pass Causal Waves • Scope & Test Gates)"]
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

### 1. 七大主流 Agent 客户端零配置一键接入 (`install`)

```bash
./bin/agent-swarm install codex --write     # OpenAI Codex.app (macOS 桌面端) & codex CLI (~/.codex/config.toml + 双目录 SKILL.md)
./bin/agent-swarm install claude --write    # Claude Code (~/.claude.json / .mcp.json + skills)
./bin/agent-swarm install gemini --write    # Google Gemini CLI (~/.gemini/settings.json + ~/.gemini/skills/)
./bin/agent-swarm install cursor --write    # Cursor IDE (~/.cursor/mcp.json + skills)
./bin/agent-swarm install windsurf --write  # Windsurf IDE (~/.codeium/windsurf/mcp_config.json + skills)
./bin/agent-swarm install opencode --write  # OpenCode CLI (~/.config/opencode/opencode.json + .agents/skills/)
./bin/agent-swarm install generic           # 打印通用 stdio / Streamable HTTP MCP 配置模板
```

自动注入 macOS GUI 安全 `PATH`（含 `/opt/homebrew/bin`）并探测 `/Applications/Codex.app` 内置二进制；支持加 `--http-url http://127.0.0.1:8765/mcp` 接入远程/容器实例。

---

### 2. 版本化共享知识库与置顶记忆自动注入 (`memory` — `v1.5.0`)

将项目的架构共识、数据库 Schema 约定或全局约束写入共享记忆金库并开启 `--pin`，`SwarmRunner` 会在每次唤醒任何 Worker 时自动注入 **`## Pinned Team Knowledge & Architectural Decisions`**，彻底解决多轮协作与 `compact` 压缩后的“架构失忆”问题：

```bash
# 1. 写入并置顶架构记忆（重复 set 同一 key 会自动递增版本号 v1 -> v2！）
./bin/agent-swarm memory set api.convention \
  "所有接口统一返回 {ok: bool} JSON 与 UTC ISO-8601 时间戳" \
  --ns global --pin --tag arch,api

# 2. 按键读取、列出置顶记忆或跨命名空间全文检索记忆条目
./bin/agent-swarm memory get api.convention
./bin/agent-swarm memory list --pinned
./bin/agent-swarm memory search "ISO-8601"
```

同样支持在 `swarm.toml` 中通过 `[[memory]]` 固化项目级先验知识：

```toml
[[memory]]
namespace = "global"
key = "api.convention"
value = "Python 3.9+ stdlib only; start every .py file with from __future__ import annotations"
tags = ["arch", "python"]
pinned = true
```

---

### 3. SQLite WAL 与并行 DAG 性能基准压测 (`benchmark`)

```bash
./bin/agent-swarm benchmark --messages 300 --readers 4
/usr/bin/python3 benchmarks/bench_swarm.py --messages 300
```

---

### 4. 事件 Webhooks（HMAC-SHA256 签名）与时光机快照回滚 (`checkpoint`)

```bash
# 注册 HMAC-SHA256 签名的生命周期 Webhook 并测试连通性
./bin/agent-swarm hook add --id ci-webhook --kind http \
  --target "https://hooks.example.com/agent-swarm" \
  --events on_done,on_task_done,on_stall,on_error --secret "my-signing-secret"
./bin/agent-swarm hook test ci-webhook && ./bin/agent-swarm hook deliveries

# 在线热备份检查点 + DB & Git Worktree 一键时光机回滚（自动先存 pre-restore-* 安全重做备份！）
./bin/agent-swarm checkpoint create --label "before-auth-migration"
./bin/agent-swarm checkpoint restore cp-1
```

---

### 5. Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker

```python
from agent_swarm import PythonWorkerContext, SwarmClient

def analyzer(ctx: PythonWorkerContext) -> None:
    # 进程内 Worker 直接调用 ctx.get_memory / ctx.set_memory 共享与演进团队知识！
    conv = ctx.get_memory("api.convention")
    ctx.set_memory("api.convention", f"{conv.value} [verified]")
    ctx.post("@coordinator [done] [task:t-analyze] Metrics & memory updated")

with SwarmClient(db_path=".swarm/swarm.db", embedded_runner=True) as client:
    client.set_memory("api.convention", "Stdlib-only Python 3.9+", pinned=True, tags=["arch"])
    client.register_callable_worker("analyzer", analyzer)
    client.create_task("Collect repo metrics", task_id="t-analyze", assignee="analyzer")
```

---

### 6. HTTP `/mcp` 鉴权、文件作用域护栏 (`--own`)、终端 TUI、FTS5 搜索与 Web 看板

```bash
./bin/agent-swarm auth enable && ./bin/agent-swarm web --port 8765 --require-auth
./bin/agent-swarm swarms

./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" --verify-cmd "/usr/bin/python3 -m unittest" --brief "..."
./bin/agent-swarm verify api && ./bin/agent-swarm check-merge api && ./bin/agent-swarm merge api

./bin/agent-swarm tui
./bin/agent-swarm search "SERVICE_STATUS"
./bin/agent-swarm export --format html --output swarm-report.html
./bin/agent-swarm doctor --repair
```

Web 看板（`./bin/agent-swarm web`）集成了 **Overview 五合一抽屉（`Plan & Threads` | `Tasks / DAG` | `Memory` 共享记忆金库 | `Timeline` | `Stats` 遥测/压测/时光机/钩子）**、**6 客户端 HTTP MCP 配置切换器**、**Guardrails 护栏门禁**、**三方冲突预检**、**FTS5 即时搜索**与 **9 大 MCP Resources**（`swarm://board/{status,messages,tasks,timeline,stats,checkpoints,hooks,memory}` 与 `swarm://ui/dashboard`）。

---

## 项目目录结构、架构文档与测试

- 系统底层架构与安全设计规范：**[`ARCHITECTURE.md`](ARCHITECTURE.md)**
- 贡献指南与新驱动开发规范：**[`CONTRIBUTING.md`](CONTRIBUTING.md)**
- 版本演进日志 (`v0.1.0` – `v1.5.0`)：**[`CHANGELOG.md`](CHANGELOG.md)**

```bash
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
/usr/bin/python3 -W error::ResourceWarning benchmarks/bench_swarm.py --messages 200
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
/usr/bin/python3 -W error::ResourceWarning examples/sdk_quickstart.py
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
```
