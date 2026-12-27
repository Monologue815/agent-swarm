# Agent Swarm (`agent-swarm`) `v1.2.0`

> **零第三方依赖、生产级稳定的通用多智能体协同引擎与 Python SDK** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor、容器/远程 Agent、**自定义 Python 应用 (`SwarmClient` SDK)** 以及任意具备 Shell 能力的编码 Agent 注入完整原生 `/swarm` 体验：SQLite 在线快照与 Git Worktree 时光机回滚 (`checkpoint`)、Python 嵌入式 SDK 与进程内函数 Worker (`driver="python"`)、Streamable HTTP `/mcp` 与 stdio 双传输、多仓库 `swarms` 控制中心、HMAC Bearer 鉴权 (`auth`)、强制文件作用域护栏 (`--own`)、合并前自动化测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、SQLite FTS5 全文检索、回合遥测 (`stats`)、单文件 HTML 战报 (`export`)、有向无环任务流水线（Task DAG 扇出/扇入自动解锁）、声明式 `swarm.toml` 编排与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v1.2.0-10B981)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9--3.13%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

> **快速导航**：[安装与 30s 上手](#安装与-30-秒快速上手-installation--quickstart) • [Codex.app 桌面零配置](#1-openai-codex-app-macos-桌面端-codexapp--codex-cli-零配置接入) • [时光机快照与回滚 (`checkpoint`)](#2-无损检查点快照与-db--git-worktree-时光机回滚-checkpoint--v120) • [Python SDK 与进程内 Worker](#3-python-嵌入式-sdk-swarmclient-与进程内-python-函数-worker-v110) • [异构 Cookbook](examples/cookbook_codex_claude.toml) • [SDK 示例](examples/sdk_quickstart.py) • [菱形 DAG 演示](examples/dag_pipeline_demo.py) • [`CHANGELOG.md`](CHANGELOG.md) • [`CONTRIBUTING.md`](CONTRIBUTING.md)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` `v1.2.0` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+ 至 Python 3.13+，零 `pip` 第三方依赖，无需 Node/npm 构建，零 `ResourceWarning` 句柄泄漏）** 提供了开箱即用的生产级多智能体协同基座：

- **无损在线检查点与 DB + Git Worktree 时光机回滚 (`checkpoint` — `v1.2.0`)**：基于 SQLite Online Backup API 一键打点记录消息板、成员游标、Task DAG 及全部 Worker 的 Git 分支提交引用（`snapshot_git_state`）；执行 `restore` 时**自动先创建 `pre-restore-*` 安全备份（使回滚本身也可随时撤销重做！）**，并同步将各 Worker 的独立 Worktree 回滚到快照时刻的 Commit！
- **Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker (`v1.1.0+`)**：同一套 Pythonic API 无缝支持 **本地 SQLite 内嵌引擎** 与 **远程 Streamable HTTP `/mcp` 客户端**；支持将普通 Python 函数注册为 `driver="python"` 节点与 `codex` / `claude` CLI 节点混合编排。
- **生产级高并发 WAL 存储与资源零泄漏 (`v1.0.0+`)**：高争用抖动重试事务引擎（通过 20 线程并发读写 + 菱形 DAG 压测）、确定性 `SwarmStore.close()` 回收、全量测试通过 `python3 -W error::ResourceWarning` 严格门禁。
- **Streamable HTTP `/mcp` 远程传输 + 多仓库全局 Hub + Bearer 鉴权 (`v0.9.0+`)**：支持本地 `stdio` MCP 与远程 `POST /mcp`（支持 Docker、WSL、跨机 SSH `X-Swarm-Agent` 及 `install codex --http-url`）、256-bit `hmac.compare_digest` 令牌防护与 `agent-swarm swarms` 全局实例中心。
- **强制文件作用域护栏 (`--own`) + 自动化合并前测试门禁 (`verify`) + 无损三方冲突预检 (`check-merge`) + 终端 `curses` TUI (`tui` — `v0.7`–`v0.8`)**。
- **SQLite FTS5 全文搜索 (`search`)、回合遥测 (`stats`)、无损压缩 (`compact`)、单文件 HTML 战报 (`export`)、有向无环 `Task DAG`、声明式 `swarm.toml`、`doctor --repair` 自愈与 Codex.app 桌面端零配置打通 (`v0.1`–`v0.6`)**。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Local, Python SDK, Container & Remote Agents"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        SDK["Python SwarmClient SDK<br/>(Local SQLite OR Remote HTTP /mcp)"]
        Remote["Docker / WSL / SSH Agents<br/>(Streamable HTTP POST /mcp + X-Swarm-Agent)"]
        TUI["Terminal curses TUI & Hub<br/>(agent-swarm tui • swarms)"]
        Browser["Live SSE Web Dashboard<br/>(Time-Travel Checkpoints • Hub/MCP • Guardrails • DAG • Search)"]
    end

    subgraph Interfaces["Quad-Access Layer + 7 MCP Resources"]
        MCPStdio["MCP stdio Server<br/>(NDJSON & Content-Length)"]
        MCPHTTP["Streamable HTTP /mcp + REST/SSE<br/>(Bearer Auth • 4MB DoS Guard • Batch JSON-RPC)"]
        CLI["Shell CLI (agent-swarm v1.2.0)<br/>(checkpoint|swarms|auth|policy|verify|check-merge|tui|task|search|stats|export...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + Online Backup Checkpoints"]
        Store[(".swarm/swarm.db + checkpoints/ + ~/.agent-swarm/registry.json<br/>Time-Travel Backup/Restore • WAL Retry Engine • Bearer Auth (HMAC)<br/>Guardrail Policies • Acyclic Task DAG • FTS5 Search • Turn Telemetry")]
    end

    subgraph Execution["Gated Worktree Merger, Git Snapshotter & 6 Worker Drivers"]
        Runner["SwarmRunner + WorkspaceManager<br/>(Git Ref Snapshot/Rollback • Scope & Test Gates • 3-Way Pre-Merge Check)"]
        Spawned["CLI & In-Process Workers<br/>(Codex.app/CLI • Claude • Gemini • Python Callables • Custom • Mock)"]
    end

    CodexApp --> MCPStdio
    CodexApp --> MCPHTTP
    SDK <--> Store
    SDK --> MCPHTTP
    Remote --> MCPHTTP
    CodexApp --> CLI
    TUI <--> Store
    Browser <--> MCPHTTP
    MCPStdio <--> Store
    MCPHTTP <--> Store
    CLI <--> Store
    Store <--> Runner
    Runner --> Spawned
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm --version

# 1. 运行内置三大自包含演示（全特性+检查点演示 / Python SDK 进程内 Worker / 4 节点菱形 DAG 扇出扇入）
/usr/bin/python3 examples/demo_swarm.py
/usr/bin/python3 examples/sdk_quickstart.py
/usr/bin/python3 examples/dag_pipeline_demo.py
# 加上 --keep-web 在浏览器中交互体验（快捷键 `/` 聚焦搜索，`Esc` 关闭抽屉/弹窗）：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 直接使用内置的「Codex 双 Worktree 主写 + Claude 独立验收」Cookbook 配方一键发车！
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
./bin/agent-swarm up --from-config examples/cookbook_codex_claude.toml
./bin/agent-swarm tui
```

### 方式二：通过 `pipx` 或 `uvx` 全局安装 / 即时调用

```bash
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm --version && agent-swarm install codex --write && agent-swarm doctor

# 或使用 uvx 免安装直接运行：
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm doctor
```

---

## 核心使用指南 (Detailed Guides)

### 1. OpenAI Codex App (macOS 桌面端 `Codex.app`) & Codex CLI 零配置接入

```bash
# 本地 stdio MCP 模式（推荐本机桌面端 Codex.app 与 codex CLI）：
./bin/agent-swarm install codex --write

# 或 Streamable HTTP MCP 模式（适合容器、WSL、跨机或共享常驻 HTTP 服务端）：
./bin/agent-swarm install codex --http-url http://127.0.0.1:8765/mcp --write
```

- **GUI 安全 `PATH` 自动注入**：在 `~/.codex/config.toml` 中自动补齐 `/opt/homebrew/bin` 等目录，确保从 Dock 启动的 `Codex.app` 始终能找到 `codex`、`claude`、`git`；
- **`/Applications/Codex.app` 二进制自动探测** + **双技能目录同步安装**（`~/.agents/skills/` 与 `~/.codex/skills/`）。完整模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

---

### 2. 无损检查点快照与 DB + Git Worktree 时光机回滚 (`checkpoint` — `v1.2.0`)

在发起高风险跨模块重构、实验性分支派生或批量合入前，随时打一个在线检查点（同时记录 SQLite 消息板/DAG 状态与全部 Worker 的 Git 分支 Commit SHA）：

```bash
# 1. 创建检查点快照（不传 ID 则自动分配 cp-1, cp-2...）
./bin/agent-swarm checkpoint create --label "before-auth-migration"

# 2. 查看所有历史检查点清单或单个快照详情（含当时的 #head_seq、成员/任务数与 Git 分支 SHA）
./bin/agent-swarm checkpoint list
./bin/agent-swarm checkpoint show cp-1

# 3. 一键时光机回滚（自动先创建 `pre-restore-<timestamp>` 安全备份，并将各 Worker 的 Git worktree 同步回退到快照 Commit！）
./bin/agent-swarm checkpoint restore cp-1

# 4. 如果回滚后又想恢复刚才的最新状态？直接还原自动生成的 safety backup 即可无损重做（Roll-Forward）！
./bin/agent-swarm checkpoint restore pre-restore-1798438243000
```

---

### 3. Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker (`v1.1.0+`)

直接在 Python 应用中通过 **`SwarmClient`** 嵌入整个引擎（完整示例见 [`examples/sdk_quickstart.py`](examples/sdk_quickstart.py)）：

```python
from agent_swarm import PythonWorkerContext, SwarmClient

def analyzer(ctx: PythonWorkerContext) -> None:
    (ctx.workspace_path / "metrics.json").write_text('{"ok": true}\n', encoding="utf-8")
    ctx.post("@coordinator [done] [task:t-analyze] Metrics written to metrics.json")

with SwarmClient(db_path=".swarm/swarm.db", embedded_runner=True) as client:
    client.set_title("Hybrid Python + CLI Swarm")
    client.register_callable_worker("analyzer", analyzer, owned_paths=["metrics.json"])
    client.create_task("Collect repo metrics", task_id="t-analyze", assignee="analyzer")
    cp = client.create_checkpoint(label="sdk-milestone")
```

---

### 4. Streamable HTTP `/mcp` 远程接入、Bearer 鉴权、作用域护栏与测试门禁

```bash
# 开启 256-bit Bearer-Token 鉴权并启动 Web + Streamable HTTP MCP 服务
./bin/agent-swarm auth enable
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --require-auth
./bin/agent-swarm swarms

# 绑定 Glob 文件作用域护栏 (--own) 与合并前测试门禁 (--verify-cmd)
./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" \
  --verify-cmd "/usr/bin/python3 -m unittest discover -s tests" \
  --brief "在 src/api/ 实现鉴权接口并提交到 worktree。"

./bin/agent-swarm verify api && ./bin/agent-swarm check-merge api && ./bin/agent-swarm merge api
```

---

### 5. 终端 `curses` TUI、Task DAG 流水线、FTS5 搜索、遥测与 HTML 战报

```bash
./bin/agent-swarm tui                                             # 全屏交互式 curses 终端作战台
./bin/agent-swarm tui --snapshot --width 110 --height 30          # 单帧多窗格字符框快照
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
./bin/agent-swarm task graph                                      # 查看 Kahn 拓扑依赖层与自动解锁状态
./bin/agent-swarm search "SERVICE_STATUS"                         # FTS5 全文检索（消息板 + .swarm/artifacts/）
./bin/agent-swarm stats                                           # 各 Worker 回合延迟/成功率遥测报表
./bin/agent-swarm compact --keep-recent 20 --summary "Archived"   # 归档历史刷屏，保留 [done] 里程碑
./bin/agent-swarm export --format html --output swarm-report.html # 导出防 XSS 单文件交互式 HTML 战报
./bin/agent-swarm doctor --repair                                 # 一键体检环境与修复死进程孤儿状态
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 7 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台（按 `/` 键聚焦全文搜索、按 `Escape` 键逐层关闭弹窗/抽屉）：
- **`Time-Travel Checkpoints Deck` (`v1.2.0`)**：位于 `Stats` (`Telemetry & Maintenance`) 面板内，支持一键打点快照、查看每次快照捕获的 `#head_seq` 与 Git 分支状态、勾选同步还原 Worker Git 分支并一键时光机回滚（自动附带 `pre-restore-*` 安全备份）！
- **顶部版本徽章 (`v1.2.0`)、`Hub / MCP` 全局中心（含 Python `SwarmClient` SDK 一键复制代码）与 `Bearer Token` 解锁框**；
- **Worker Inspector（护栏与测试门禁、三方冲突预检、实时日志、软中断转向、六驱动热切换）** + **顶部实时 FTS5 搜索栏** + **Overview 四合一抽屉（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Stats`）**；
- **7 大 MCP Resources**：`swarm://board/{status,messages,tasks,timeline,stats,checkpoints}` 与 `swarm://ui/dashboard`。

---

## 项目目录结构、贡献与测试

完整的架构模块说明、自定义驱动开发规范与安全检查清单请参阅 **[`CONTRIBUTING.md`](CONTRIBUTING.md)**；从 `v0.1.0` 到 `v1.2.0` 的完整演进记录请参阅 **[`CHANGELOG.md`](CHANGELOG.md)**。

```text
Swarm/
├── .github/workflows/ci.yml            # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── CHANGELOG.md                        # Keep-a-Changelog v0.1.0 -> v1.2.0 完整版本历史
├── CONTRIBUTING.md                     # 架构导览、新驱动开发规范与安全清单
├── LICENSE                             # MIT 开源许可证
├── pyproject.toml                      # PEP 621 标准元数据 (v1.2.0)
├── bin/
│   └── agent-swarm                     # 免安装可执行 CLI 启动器
├── agent_swarm/                        # 100% 标准库核心引擎 (protocol, store, workspaces, adapters, runner, tui, sdk, tools, mcp_server, cli, web_server, web_static/)
├── skills/                             # Coordinator & Worker SKILL.md + Codex.app/CLI AGENTS.md 模板
├── examples/
│   ├── cookbook_codex_claude.toml      # Codex Worktree 主写 + Claude 独立验收 + 3 阶段 DAG 实战配方
│   ├── dag_pipeline_demo.py            # 4 节点菱形 DAG 扇出/扇入 + 作用域护栏自动化演示
│   ├── demo_swarm.py                   # 全特性端到端演示（Checkpoints + HTTP MCP + Hub + 鉴权 + 护栏 + TUI + FTS5）
│   └── sdk_quickstart.py               # Python SwarmClient SDK + 进程内 python 函数 Worker 演示
└── tests/                              # 标准库 unittest 全链路、Checkpoints、SDK 与 20 线程压测套件
```

运行零警告全量测试套件与演示验证：

```bash
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
/usr/bin/python3 -W error::ResourceWarning examples/sdk_quickstart.py
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
```
