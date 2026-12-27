# Agent Swarm (`agent-swarm`) `v0.5.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：有向无环任务流水线（Task DAG 自动解锁派单）、声明式 `swarm.toml` 团队编排、一键 `doctor --repair` 环境自愈、共享消息板、`#seq` 精准点读、热上下文与分支 `fork`、运行中 `SIGINT` 软中断纠偏 (`interrupt --steer`)、跨驱动 429 自动故障转移、事件驱动 `supervise` 督导器、多终端联机与可视化时间轴 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.5.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在复杂工程中缺少**具备依赖感知、可复现、可观测、可自愈的多智能体协同基础设施**。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **结构化任务看板与有向无环依赖流水线 (`Task DAG` — `v0.5.0`)**：
  - 支持通过 `agent-swarm task add --depends-on ...`、MCP `swarm(action="task", ...)`、Web 看板 **`Tasks / DAG` 拓扑面板** 或 `swarm.toml` `[[tasks]]` 定义多阶段依赖图（内置环检测）。
  - **自动解锁与零延迟接力**：`SwarmRunner` 自动派发就绪任务（`[task:<id>]`），实时监听消息板上的 `[done] [task:<id>]` 交接（支持 `in_progress -> review -> done` 验证流转），上游任务一旦 `done` **毫秒级自动解锁并唤醒下游 `@assignee`**（自动附带上游产出 `#seq` 引用）！
- **声明式 `swarm.toml` 团队与流水线编排 (`v0.4.0+`)**：将标题、429 故障转移链、`[plan]`、频道 `[[channels]]`、异构 Worker `[[workers]]` 与 DAG 任务图 `[[tasks]]` 纳入同一份纯标准库解析的 `swarm.toml`（`config init|validate|apply|export` 及 `up --from-config swarm.toml` 幂等拉起）。
- **环境诊断与孤儿状态一键自愈 (`agent-swarm doctor --repair` — `v0.4.0+`)**：一键体检 Python / SQLite WAL 完整性、Git Worktree、五大驱动二进制、`Codex.app` 桌面配置与双目录技能，自动清理失效守护进程 PID 并将死进程卡在 `working` 的孤儿 Worker 恢复为 `waiting`。
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通**：自动注入 GUI 安全 `PATH`（含 `/opt/homebrew/bin`）、自动探测 `/Applications/Codex.app` 内置二进制、双目录同步安装 `~/.agents/skills/` 与 `~/.codex/skills/`。
- **全套原生级协同原语 (`v0.3.0+`)**：
  - **`#seq` 精准点读**（`read_board(seqs=[4, 8])` / `read --seq 4 --seq 8`）
  - **热上下文与分支点 `fork`**（`add --fork <member|coordinator>` + Claude `--fork-session`）
  - **运行中 `SIGINT` 软中断实时转向**（`interrupt <worker> --steer "..."`）
  - **跨驱动热迁移与 429 自动故障转移**（`SWARM_QUOTA_FALLBACK=claude,gemini`）
  - **非阻塞事件驱动督导器**（`supervise --driver codex --notify` 桌面通知）
  - **可视化 `Screenshot:` / `Artifact:` 时间轴 + 5 大 MCP 原生资源**（`swarm://board/tasks`、`swarm://ui/dashboard` 等）

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Config["Declarative swarm.toml<br/>([[channels]] • [[workers]] • [[tasks]] DAG)"]
        Supervisor["Supervisor & Doctor<br/>(supervise --notify • doctor --repair)"]
        Browser["Live SSE Web Dashboard<br/>(Tasks/DAG • Timeline • Diff & Merge • Steer • Doctor)"]
    end

    subgraph Interfaces["Dual-Mode Access + 5 MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs) / swarm_wait<br/>Resources: swarm://board/{status,messages,tasks,timeline} & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(up --from-config|task|doctor|config|preset|add --fork|interrupt|diff|logs...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/tasks, /api/doctor, /api/config/*, /api/timeline, /api/members/*)"]
    end

    subgraph Core["SQLite WAL Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Messages (#seq) • Acyclic Task DAG (Kahn Layers) • Health Check<br/>Warm Fork & Handoff • Visual Timeline • Stall Watchdog")]
    end

    subgraph Execution["DAG Auto-Dispatcher & Dual Worker Execution"]
        Runner["SwarmRunner Daemon<br/>(DAG Auto-Unblock & Dispatch • SIGINT Steer • Quota Failover)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude --fork-session • Gemini • Custom • Mock)<br/>+ Branch-Point Git Worktrees"]
        External["External Joined Terminals<br/>(agent-swarm join reviewer -- codex)"]
    end

    Config --> CLI
    Config --> Browser
    CodexApp --> MCP
    CodexApp --> CLI
    Supervisor <--> Store
    Browser <--> HTTP
    MCP <--> Store
    CLI <--> Store
    HTTP <--> Store
    Store <--> Runner
    Runner --> Spawned
    Spawned --> CLI
    External <--> MCP
    External <--> CLI
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm

# 1. 运行自包含 v0.5.0 全链路演示（展示 2 阶段 Task DAG 自动解锁 + 外部 Join + SVG 时间轴 + swarm.toml + Doctor）
/usr/bin/python3 examples/demo_swarm.py
# 加上 --keep-web 在浏览器中交互体验 Tasks/DAG 拓扑看板、Timeline 画廊、Doctor 与 Diff 合并：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 生成声明式 swarm.toml 并一键启动守护进程与实时 Web 看板
./bin/agent-swarm config init
./bin/agent-swarm up --from-config swarm.toml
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
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor
```

- **GUI 安全 `PATH` 自动注入**：在 `~/.codex/config.toml` 的 `[mcp_servers.agent_swarm.env]` 中自动补齐 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin` 等目录，解决 macOS Dock 启动 `Codex.app` 找不到 `codex`、`claude`、`git` 的痛点；
- **`/Applications/Codex.app` 内置二进制自动探测** + **双技能目录同步安装**（同时写入 `~/.agents/skills/` 与 `~/.codex/skills/`）。可复制的 `AGENTS.md` 模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

---

### 2. 结构化任务看板与有向无环依赖流水线 (`Task DAG` — `v0.5.0`)

对于存在先后依赖的多阶段复杂工程（例如：**第 0 层建 Schema & API -> 第 1 层写客户端 & 集成文档 -> 独立 Verifier 验收**），无需人工紧盯每一棒交接，`Task DAG` 引擎会自动驱动全流程：

```bash
./bin/agent-swarm init --title "OAuth2 Staged Pipeline" && ./bin/agent-swarm up

# 1. 注册工作节点与独立验证节点
./bin/agent-swarm add verifier --driver claude
./bin/agent-swarm add backend  --driver codex --workspace worktree
./bin/agent-swarm add docs     --driver codex --workspace worktree

# 2. 定义有向无环任务图 (DAG)：t-docs 依赖 t-api（内置自动环检测！）
./bin/agent-swarm task add "实现 OAuth2 PKCE 核心接口" \
  --id t-api --assignee backend --verifier verifier \
  --desc "在 src/auth/ 实现接口并在 worktree 内 git commit。"

./bin/agent-swarm task add "编写 OAuth2 接入指南与示例" \
  --id t-docs --assignee docs --verifier verifier --depends-on t-api \
  --desc "基于已通过验收的 t-api 接口编写文档并提交。"

# 3. 查看拓扑分层图 (Layer 0: t-api [in_progress] -> Layer 1: t-docs [blocked])
./bin/agent-swarm task graph
./bin/agent-swarm task list
```

**自动流转机制**：
1. `t-api` 无前置依赖，创建瞬间即被 `SwarmRunner` 自动认领并在消息板投递 `@backend [task:t-api] ...`；而 `t-docs` 自动处于 `blocked` 锁定状态；
2. `@backend` 完成后发帖 `@verifier [done] [task:t-api] ...` -> `t-api` 自动进入 `review` 状态并唤醒 `@verifier`；
3. `@verifier` 验收通过后发帖 `@coordinator [done] [task:t-api] ...` -> `t-api` 自动标记为 **`done`**，同时**瞬间解锁 `t-docs` (`blocked -> pending -> in_progress`)** 并自动发帖唤醒 `@docs`（附带 `Upstream ready: t-api (#seq)` 上游产出引用）！

---

### 3. 声明式团队与 DAG 编排 (`swarm.toml` — `v0.4.0+` / `v0.5.0`)

`swarm.toml` 现已完整支持 `[[channels]]`、`[[workers]]` 与 `[[tasks]]` 全量声明及无损导出（`config init|validate|apply|export`）：

```toml
title = "OAuth2 Full-Stack DAG"
quota_fallback = "claude,gemini"
stall_timeout = 180

[[channels]]
name = "dev"
topic = "OAuth endpoints & QA"

[[workers]]
name = "verifier"
driver = "claude"
workspace = "inherit"
channels = ["dev"]

[[workers]]
name = "backend"
driver = "codex"
workspace = "worktree"
channels = ["dev"]

[[workers]]
name = "frontend"
driver = "codex"
workspace = "worktree"
channels = ["dev"]

[[tasks]]
id = "t-api"
title = "Implement OAuth2 PKCE endpoints"
assignee = "backend"
verifier = "verifier"
channel = "dev"
description = "Implement src/auth/ and commit inside worktree."

[[tasks]]
id = "t-ui"
title = "Integrate PKCE login UI & capture preview"
assignee = "frontend"
verifier = "verifier"
channel = "dev"
depends_on = ["t-api"]
description = "Build login UI once t-api is verified and emit Screenshot: line."
```

```bash
./bin/agent-swarm config validate --file swarm.toml
./bin/agent-swarm up --from-config swarm.toml
# 随时将当前运行态（含全部活跃成员与 DAG 任务图）导出为 swarm.toml：
./bin/agent-swarm config export --file swarm.toml --overwrite
```

---

### 4. 环境自愈 (`doctor`)、热分叉 (`--fork`)、软中断转向 (`interrupt`) 与 429 自动故障转移

```bash
# 一键体检 Python / SQLite WAL / Git / Codex.app 配置，并自动修复死进程孤儿 Worker 状态
./bin/agent-swarm doctor --repair

# 配置 429 配额自动故障转移链 + 一键启动异构跨模型预设战队
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm preset apply codex-claude-cross --task "重构鉴权中间件并补齐边界测试"

# 热分叉 (Warm Fork) + 运行中 SIGINT 软中断实时转向 (Steer)
./bin/agent-swarm add perf-probe --driver codex --workspace worktree --fork implementer \
  --brief "基于 @implementer 分支压测吞吐并汇报 @verifier [done]。"
./bin/agent-swarm interrupt implementer --steer "Token 比较请统一改用 hmac.compare_digest。"
```

---

### 5. `#seq` 精准点读、Worktree Diff 审查、可视化时间轴与自主督导

```bash
./bin/agent-swarm read --seq 4 --seq 9               # 零上下文膨胀精准点读引用消息
./bin/agent-swarm timeline                           # 查看 Screenshot: / Artifact: 时间轴
./bin/agent-swarm logs backend --lines 100           # 查看 Worker 实时终端日志
./bin/agent-swarm diff backend                       # 合并前审查 Worktree Unified Diff
./bin/agent-swarm merge backend && ./bin/agent-swarm kill backend
./bin/agent-swarm supervise --driver codex --notify  # 非阻塞事件驱动协调督导（带 macOS 桌面通知）
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 5 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开实时单页控制台：
- **Overview 三合一抽屉（`Plan & Threads` | `Tasks / DAG` | `Timeline`）**：
  - **`Tasks / DAG (<done>/<total>)` (`v0.5.0`)**：按拓扑依赖层级可视化展示每张任务卡片（状态徽章、`depends on:` 依赖链、`@assignee`/`@verifier`、完成 `#seq` 一键跳转、在线 **`+ Add DAG Task`** 建单、一键 `Mark Done` / `Cancel`），消息板内的 `[task:<id>]` 胶囊支持点击直接联动高亮对应 DAG 节点！
  - **`Timeline` 画廊**：`Screenshot:` 缩略图灯箱放大与 `Artifact:` 在线预览（白名单安全接口 `/api/media?seq=...&index=...`）。
- **顶部 `Presets` / `swarm.toml` / `Doctor` 三大操控弹窗** + **成员卡片 `Worker Inspector` 抽屉**（实时 `Interrupt / Steer`、跨驱动热切换、红绿高亮 `Git Diff & 1-Click Merge`、`Live Logs` 1.5s 流式终端）。
- **5 大 MCP Resources**：`swarm://board/status`、`swarm://board/messages`、`swarm://board/tasks`、`swarm://board/timeline`、`swarm://ui/dashboard`。

---

### 7. 环境变量速查表

| 环境变量 | 作用与默认值 |
| :--- | :--- |
| `SWARM_DB` | SQLite 消息板路径（默认 `<repo>/.swarm/swarm.db`） |
| `SWARM_AGENT_NAME` | 当前会话 Agent 名称（默认 `coordinator`） |
| `SWARM_DEFAULT_DRIVER` | `add` 默认驱动（默认 `codex`） |
| `SWARM_QUOTA_FALLBACK` | 429 配额耗尽自动故障转移驱动链（例如 `claude,gemini`） |
| `SWARM_STALL_TIMEOUT` | 停滞看门狗触发秒数（默认 `0` 关闭，如设 `120` 则全员空闲 120s 自动投递 `[stall]`） |
| `SWARM_CODEX_CMD` | 自定义 Codex 命令（默认自动探测 GUI 安全 `PATH` 与 `/Applications/Codex.app`） |
| `SWARM_CLAUDE_CMD` | 自定义 Claude Code 命令（默认 `claude`） |
| `SWARM_GEMINI_CMD` | 自定义 Gemini CLI 命令（默认 `gemini`） |
| `SWARM_CUSTOM_CMD` | `--driver command` 自定义脚本命令（`stdin` 接收 Prompt，自动注入 `SWARM_*` 环境变量） |

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.5.0)
│   ├── protocol.py                 # 数据模型 (含 TaskRecord)、@mention/Screenshot 与 swarm.toml ([[tasks]])
│   ├── store.py                    # SQLite WAL 消息板、有向无环 Task DAG 存储、health_check 与 Timeline
│   ├── workspaces.py               # Git Worktree (含 base_ref 分支派生)、Diff 审查与自动合并
│   ├── adapters.py                 # Codex.app 探测、[task:<id>] 自动透传、可中断进程组与五大适配器
│   ├── runner.py                   # DAG 自动解锁派单器、doctor --repair、429 故障转移与 CoordinatorSupervisor
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 task / doctor / config / fork / interrupt / timeline)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (4 Tools + 5 Resources)
│   ├── cli.py                      # 全功能 CLI (含 task / doctor / config / up --from-config / supervise / install)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/tasks, /api/doctor/*, /api/config/*, /api/timeline)
│   └── web_static/                 # 单页实时看板 (Tasks/DAG 拓扑看板、Doctor、swarm.toml、Timeline、Diff 与 Steer)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 task DAG / config / doctor / fork / interrupt）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能（含 [task:<id>] 交接规范）
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（2 阶段 DAG 自动解锁 + Timeline + swarm.toml + Doctor）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
