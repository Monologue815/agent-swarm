# Agent Swarm (`agent-swarm`) `v0.9.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor、容器/远程 Agent 以及任意具备 Shell 能力的编码 Agent 注入完整原生 `/swarm` 体验：Streamable HTTP `/mcp` 远程接入与 stdio 双传输、多仓库 `swarms` 全局控制中心、常量时间 Bearer-Token 鉴权防护 (`auth`)、强制文件作用域护栏 (`--own`)、合并前自动化测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、SQLite FTS5 全文检索、回合遥测 (`stats`)、单文件 HTML 战报 (`export`)、有向无环任务流水线（Task DAG）、声明式 `swarm.toml` 编排与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.9.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了企业级可控、安全、跨环境的完整 `/swarm` 引擎：

- **Streamable HTTP `/mcp` 远程传输 + 多仓库全局 Hub + Bearer 鉴权 (`v0.9.0`)**：
  - **Streamable HTTP MCP (`POST /mcp`)**：除本地 `stdio` MCP 外，内置 HTTP JSON-RPC 2.0（含批量 Batch 与 `202` Notification）传输端点，支持 Docker 容器、WSL、远程 SSH 节点（通过 `X-Swarm-Agent: <worker>` 标识身份）或 `install codex --http-url http://127.0.0.1:8765/mcp` 跨进程直连同一消息板！
  - **常量时间 Bearer-Token 鉴权与安全加固 (`auth`)**：`secrets` 256-bit 令牌生成 + `hmac.compare_digest` 常量时间校验、非回环网卡（如 `0.0.0.0`）自动强制开启鉴权、`4 MB` 请求体防 DoS 限流、路径穿越严格拦截与 Web 控制台令牌解锁弹窗。
  - **多仓库 Swarm 全局发现中心 (`agent-swarm swarms` & Web `Hub / MCP`)**：自动追踪本机所有活跃仓库的 Swarm 实例（标题、`#head_seq`、活跃成员、Runner 存活、鉴权状态与看板直达链接）。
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
        CLI["Shell CLI (agent-swarm)<br/>(swarms|auth|policy|verify|check-merge|tui|task|search|stats|export...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + Multi-Swarm Registry"]
        Store[(".swarm/swarm.db + ~/.agent-swarm/registry.json<br/>Bearer Auth (HMAC) • Guardrail Policies • Acyclic Task DAG<br/>FTS5 Search • Turn Telemetry • Warm Fork • Visual Timeline")]
    end

    subgraph Execution["Gated Worktree Merger, DAG Dispatcher & Worker Runtime"]
        Runner["SwarmRunner + WorkspaceManager<br/>(Scope & Test Gates • 3-Way Pre-Merge Check • Path-Traversal Guards)"]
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

# 1. 运行自包含 v0.9.0 全链路演示（DAG + 护栏门禁 + HTTP MCP JSON-RPC + Bearer 鉴权 + 多 Swarm 发现 + TUI）
/usr/bin/python3 examples/demo_swarm.py
# 加上 --keep-web 在浏览器中交互体验 Hub/MCP 中心、Guardrail 护栏、FTS5 搜索、Tasks/DAG 与 Telemetry：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 体检（含 Security 安全审计）
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 启动守护进程、查看全局活跃 Swarm 列表或打开终端 TUI / Web 看板
./bin/agent-swarm up
./bin/agent-swarm swarms
./bin/agent-swarm tui
```

### 方式二：通过 `pipx` 或 `uvx` 全局安装 / 即时调用

```bash
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write && agent-swarm doctor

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

### 2. Streamable HTTP `/mcp` 远程接入、Bearer 鉴权与多仓库 Hub (`v0.9.0`)

```bash
# 1. 开启 256-bit Bearer-Token 鉴权（也可 rotate 轮换令牌或 disable 关闭）
./bin/agent-swarm auth enable
./bin/agent-swarm auth status --reveal

# 2. 启动受 Bearer-Token 保护的 Web 看板 + Streamable HTTP MCP 服务端
#    （注：若 --host 绑定非回环地址如 0.0.0.0，系统将自动强制启用 Bearer 鉴权！）
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --require-auth

# 3. 远程 / Docker 容器内的 Agent 通过标准 HTTP POST /mcp 直接调用全部 4 大工具与 6 大资源：
curl -sS -X POST http://127.0.0.1:8765/mcp \
  -H "Authorization: Bearer <YOUR_TOKEN>" \
  -H "X-Swarm-Agent: container-worker" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'

# 4. 一览本机所有仓库正在运行或已注册的 Swarm 实例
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

### 5. 有向无环任务流水线 (`Task DAG`)、声明式 `swarm.toml`、热分叉与 `doctor` 自愈

```bash
# 定义 DAG 依赖链：t-docs 依赖 t-api，上游一旦验收 done 自动解锁并唤醒下游 @docs！
./bin/agent-swarm task add "实现核心接口" --id t-api --assignee backend --verifier verifier
./bin/agent-swarm task add "编写接入文档" --id t-docs --assignee docs --verifier verifier --depends-on t-api
./bin/agent-swarm task graph

# 声明式 swarm.toml 全量导入导出 + 热分叉 (--fork) + 软中断转向 (interrupt) + 429 故障转移 + Doctor 自愈
./bin/agent-swarm config export --file swarm.toml --overwrite
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm interrupt backend --steer "请补充空输入边界校验。"
./bin/agent-swarm doctor --repair
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 6 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台：
- **顶部 `Hub / MCP` 全局控制弹窗 & `Bearer Token` 安全解锁弹窗 (`v0.9.0`)**：一键复制当前实例的 Streamable HTTP `/mcp` 接入配置（Codex TOML / `curl`），实时浏览并切换本机所有活跃仓库的 Swarm 看板；开启鉴权时自动弹出令牌解锁框保护 API、SSE 流与 `/mcp`。
- **Worker Inspector -> `Guardrails & Verification Gate Deck` + `Merge Conflict Predictor`**：实时越界审计、在线编辑 `Owned Paths` 与 `Verify Command`、一键运行测试门禁、三方冲突预警与一键 `Request Rebase`。
- **顶部实时 FTS5 搜索栏** + **Overview 四合一抽屉**（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Telemetry & Maintenance` 一键下载 HTML/Markdown 战报与无损压缩） + **`Presets` / `swarm.toml` / `Doctor` 弹窗**。
- **6 大 MCP Resources**：`swarm://board/{status,messages,tasks,timeline,stats}` 与 `swarm://ui/dashboard`。

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.9.0)
│   ├── protocol.py                 # 数据模型、多 Swarm 注册表 (registry.json)、护栏引擎与 swarm.toml
│   ├── store.py                    # SQLite WAL + FTS5、HMAC Bearer 鉴权、护栏策略、遥测与 Task DAG
│   ├── workspaces.py               # Git Worktree、路径穿越防护、双门禁受控 merge 与 check_merge 预检
│   ├── adapters.py                 # Codex.app 探测、护栏 Prompt 注入、[task:<id>] 透传与五大适配器
│   ├── runner.py                   # discover_swarms 多实例发现、security 安全体检、遥测、HTML 战报与 DAG 派单
│   ├── tui.py                      # 零依赖 curses 交互式终端多窗格控制台与 render_tui_snapshot 渲染器
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 swarms / auth / policy / verify / check_merge / task)
│   ├── mcp_server.py               # 传输无关 JSON-RPC 2.0 MCP 引擎 (stdio + Streamable HTTP / Batch / 6 Resources)
│   ├── cli.py                      # 全功能 CLI (含 swarms / auth / install --http-url / policy / verify / tui)
│   ├── web_server.py               # HTTP + SSE + Streamable HTTP /mcp 服务 (Bearer 鉴权 + 4MB 防 DoS + 安全响应头)
│   └── web_static/                 # 单页实时看板 (Hub/MCP 中心、令牌解锁、护栏门禁、冲突预检、FTS5 搜索与 DAG)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 HTTP MCP / swarms / auth / policy / verify / DAG）
│   ├── swarm-worker/SKILL.md       # Worker & External/Remote Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI (stdio & HTTP MCP) 零配置指南与模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（DAG + 护栏 + HTTP MCP 引擎 + Bearer 鉴权 + Hub 发现）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
