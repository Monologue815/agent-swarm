# Agent Swarm (`agent-swarm`) `v1.0.0`

> **零第三方依赖、生产级稳定的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor、容器/远程 Agent 以及任意具备 Shell 能力的编码 Agent 注入完整原生 `/swarm` 体验：Streamable HTTP `/mcp` 与 stdio 双传输、多仓库 `swarms` 全局控制中心、HMAC Bearer 鉴权 (`auth`)、强制文件作用域护栏 (`--own`)、合并前自动化测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、SQLite FTS5 全文检索、回合遥测 (`stats`)、单文件 HTML 战报 (`export`)、有向无环任务流水线（Task DAG 扇出/扇入自动解锁）、声明式 `swarm.toml` 编排与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v1.0.0-10B981)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9--3.13%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

> **快速导航**：[安装与 30s 上手](#安装与-30-秒快速上手-installation--quickstart) • [Codex.app 桌面零配置](#1-openai-codex-app-macos-桌面端-codexapp--codex-cli-零配置接入) • [异构 Cookbook 实战模板](examples/cookbook_codex_claude.toml) • [菱形 DAG 演示脚本](examples/dag_pipeline_demo.py) • [版本更新日志 (`CHANGELOG.md`)](CHANGELOG.md) • [贡献者指南 (`CONTRIBUTING.md`)](CONTRIBUTING.md)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` `v1.0.0` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+ 至 Python 3.13+，零 `pip` 第三方依赖，无需 Node/npm 构建，零 `ResourceWarning` 句柄泄漏）** 提供了开箱即用的生产级多智能体协同基座：

- **生产级高并发 WAL 存储与资源零泄漏 (`v1.0.0`)**：内置高争用抖动重试事务引擎（经 20 线程并发读写 + 菱形 DAG 扇出/扇入压测验证）、确定性 `SwarmStore.close()` 连接回收、全套脚本通过 `python3 -W error::ResourceWarning` 严格审计，并提供开箱即用的 [`examples/cookbook_codex_claude.toml`](examples/cookbook_codex_claude.toml) 异构配方与 [`examples/dag_pipeline_demo.py`](examples/dag_pipeline_demo.py) 菱形流水线示例。
- **Streamable HTTP `/mcp` 远程传输 + 多仓库全局 Hub + Bearer 鉴权 (`v0.9.0+`)**：支持本地 `stdio` MCP 与远程 `POST /mcp`（支持 Docker、WSL、跨机 SSH `X-Swarm-Agent` 及 `install codex --http-url`）、256-bit `hmac.compare_digest` 令牌防护（非回环网卡自动强制开启）与 `agent-swarm swarms` 本机全局实例中心。
- **强制文件作用域护栏与自动化合并前测试门禁 (`owned_paths` & `verify_cmd` — `v0.8.0+`)**：Glob 路径护栏（`--own "src/api/**" --own "!tests/**"`）+ 成员间碰撞审计 + `merge` 双门禁硬拦截越界改动与红灯测试。
- **零依赖交互式终端 `curses` TUI (`tui`) + 无损三方冲突预检 (`check-merge` — `v0.7.0+`)**：SSH/tmux 全屏多窗格操控台 + 主仓库 100% 零污染三方合并冲突预判。
- **SQLite FTS5 全文搜索 (`search`)、回合遥测 (`stats`)、无损压缩 (`compact`) 与单文件 HTML 战报 (`export` — `v0.6.0+`)**。
- **有向无环任务流水线 (`Task DAG` — `v0.5.0+`) + 声明式 `swarm.toml` + `doctor --repair` 自愈 (`v0.4.0+`)**。
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通 + 原生协同原语 (`v0.1`–`v0.3`)**：GUI 安全 `PATH`、`Codex.app` 二进制探测、双目录 `SKILL.md`、`#seq` 点读、热分叉 `fork`、运行中 `SIGINT` `interrupt --steer`、429 跨驱动故障转移与 `supervise --notify`。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Local, Container & Remote Agents + Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Remote["Docker / WSL / SSH Agents<br/>(Streamable HTTP POST /mcp + X-Swarm-Agent)"]
        TUI["Terminal curses TUI & Hub<br/>(agent-swarm tui • swarms)"]
        Browser["Live SSE Web Dashboard<br/>(Hub/MCP • Bearer Auth • Guardrails • Tasks/DAG • Search)"]
    end

    subgraph Interfaces["Tri-Transport Access Layer + 6 MCP Resources"]
        MCPStdio["MCP stdio Server<br/>(NDJSON & Content-Length)"]
        MCPHTTP["Streamable HTTP /mcp + REST/SSE<br/>(Bearer Auth • 4MB DoS Guard • Batch JSON-RPC)"]
        CLI["Shell CLI (agent-swarm v1.0.0)<br/>(--version|swarms|auth|policy|verify|check-merge|tui|task|search|stats|export...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + High-Contention Retry Store"]
        Store[(".swarm/swarm.db + ~/.agent-swarm/registry.json<br/>WAL Retry Engine • Bearer Auth (HMAC) • Guardrail Policies<br/>Acyclic Task DAG • FTS5 Search • Turn Telemetry • Visual Timeline")]
    end

    subgraph Execution["Gated Worktree Merger, DAG Dispatcher & Worker Runtime"]
        Runner["SwarmRunner + WorkspaceManager<br/>(Atomic Causal Waves • Scope & Test Gates • 3-Way Pre-Merge Check)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude --fork-session • Gemini • Custom • Mock)"]
    end

    CodexApp --> MCPStdio
    CodexApp --> MCPHTTP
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

# 1. 运行内置全特性实时演示与 4 节点菱形 DAG 扇出/扇入流水线演示
/usr/bin/python3 examples/demo_swarm.py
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

### 2. Streamable HTTP `/mcp` 远程接入、Bearer 鉴权与多仓库 Hub (`v0.9.0+`)

```bash
# 开启 256-bit Bearer-Token 鉴权并启动 Web + Streamable HTTP MCP 服务
./bin/agent-swarm auth enable
./bin/agent-swarm auth status --reveal
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --require-auth

# 远程 / Docker 容器内的 Agent 通过标准 HTTP POST /mcp 调用全部 4 大工具与 6 大资源：
curl -sS -X POST http://127.0.0.1:8765/mcp \
  -H "Authorization: Bearer <YOUR_TOKEN>" \
  -H "X-Swarm-Agent: container-worker" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'

# 一览本机所有仓库正在运行或已注册的 Swarm 实例
./bin/agent-swarm swarms
```

---

### 3. 强制文件作用域护栏 (`--own`) 与自动化合并前测试门禁 (`--verify-cmd` — `v0.8.0+`)

```bash
# 限制 @api 仅允许改动 src/api/**（禁止改动 !tests/**），并绑定合并前单测门禁
./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" \
  --verify-cmd "/usr/bin/python3 -m unittest discover -s tests" \
  --brief "在 src/api/ 实现鉴权接口并提交到 worktree。"

./bin/agent-swarm policy api        # 查看/更新策略并检测成员间作用域重叠
./bin/agent-swarm verify api        # 独立运行作用域审计 + 单测门禁 (0=通过, 1=拦截)
./bin/agent-swarm check-merge api   # 无损三方合并冲突预检 (0=无冲突, 2=存在冲突文件)
./bin/agent-swarm merge api         # 双门禁通过后安全合入主分支 (--force 可显式强制放行)
```

---

### 4. 终端 `curses` TUI、FTS5 搜索、遥测统计、无损压缩与 HTML 战报 (`v0.6`–`v0.7`)

```bash
./bin/agent-swarm tui                                             # 全屏交互式 curses 终端作战台
./bin/agent-swarm tui --snapshot --width 110 --height 30          # 单帧多窗格字符框快照
./bin/agent-swarm search "SERVICE_STATUS"                         # FTS5 全文检索（消息板 + .swarm/artifacts/）
./bin/agent-swarm stats                                           # 各 Worker 回合延迟/成功率遥测报表
./bin/agent-swarm compact --keep-recent 20 --summary "Archived"   # 归档历史刷屏，保留 [done] 里程碑
./bin/agent-swarm export --format html --output swarm-report.html # 导出防 XSS 单文件交互式 HTML 战报
```

---

### 5. 有向无环任务流水线 (`Task DAG`)、声明式 Cookbook、热分叉与 `doctor` 自愈

直接参考生产级异构模板 [`examples/cookbook_codex_claude.toml`](examples/cookbook_codex_claude.toml) 或运行菱形扇出/扇入脚本 [`examples/dag_pipeline_demo.py`](examples/dag_pipeline_demo.py)：

```bash
# 校验并应用 Codex + Claude 异构并行 Cookbook 模板
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
./bin/agent-swarm config apply --file examples/cookbook_codex_claude.toml
./bin/agent-swarm task graph

# 热分叉 (--fork) + 软中断实时转向 (interrupt --steer) + 429 故障转移 + Doctor 一键自愈
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm interrupt backend --steer "请补充空输入边界校验。"
./bin/agent-swarm doctor --repair
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 6 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台（支持按 `/` 键秒级聚焦全文搜索、按 `Escape` 键逐层关闭弹窗/抽屉）：
- **顶部版本徽章 (`v1.0.0`)、`Hub / MCP` 全局控制中心与 `Bearer Token` 解锁框**；
- **Worker Inspector -> `Guardrails & Verification Gate Deck` + `Merge Conflict Predictor` + `Live Logs` + `Interrupt / Steer`**；
- **顶部实时 FTS5 搜索栏** + **Overview 四合一抽屉**（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Telemetry & Maintenance` 一键下载 HTML/Markdown 战报与无损压缩） + **`Presets` / `swarm.toml` / `Doctor` 弹窗**；
- **6 大 MCP Resources**：`swarm://board/{status,messages,tasks,timeline,stats}` 与 `swarm://ui/dashboard`。

---

## 项目目录结构、贡献与测试

完整的架构模块说明、自定义 CLI 驱动开发规范与安全检查清单请参阅 **[`CONTRIBUTING.md`](CONTRIBUTING.md)**；从 `v0.1.0` 到 `v1.0.0` 的完整演进记录请参阅 **[`CHANGELOG.md`](CHANGELOG.md)**。

```text
Swarm/
├── .github/workflows/ci.yml            # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── CHANGELOG.md                        # Keep-a-Changelog v0.1.0 -> v1.0.0 完整版本历史
├── CONTRIBUTING.md                     # 架构导览、新驱动开发规范与安全清单
├── LICENSE                             # MIT 开源许可证
├── pyproject.toml                      # PEP 621 标准元数据 (v1.0.0)
├── bin/
│   └── agent-swarm                     # 免安装可执行 CLI 启动器
├── agent_swarm/                        # 100% 标准库核心引擎 (protocol, store, workspaces, adapters, runner, tui, tools, mcp_server, cli, web_server, web_static/)
├── skills/                             # Coordinator & Worker SKILL.md + Codex.app/CLI AGENTS.md 模板
├── examples/
│   ├── cookbook_codex_claude.toml      # Codex Worktree 主写 + Claude 独立验收 + 3 阶段 DAG 实战配方
│   ├── dag_pipeline_demo.py            # 4 节点菱形 DAG 扇出/扇入 + 作用域护栏自动化演示
│   └── demo_swarm.py                   # 全特性端到端演示（HTTP MCP + Hub + 鉴权 + 护栏 + TUI + FTS5 + HTML 战报）
└── tests/                              # 标准库 unittest 全链路与 20 线程高并发压测套件 (test_stress.py)
```

运行零警告全量测试套件与演示验证：

```bash
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
```
