# Agent Swarm (`agent-swarm`) `v0.6.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：SQLite FTS5 全文检索（消息 + 归档）、Worker 回合遥测统计 (`stats`)、无损消息板压缩 (`compact`)、单文件 HTML/Markdown 战报导出 (`export`)、有向无环任务流水线（Task DAG 自动解锁）、声明式 `swarm.toml` 编排、一键 `doctor --repair` 环境自愈、`#seq` 精准点读、热分叉 `fork`、运行中 `SIGINT` 软中断纠偏 (`interrupt --steer`)、跨驱动 429 自动故障转移与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.6.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在大型跨模块工程中缺乏**具备依赖感知、全文检索、遥测审计、上下文无损压缩与一键复盘导出的多智能体协同基座**。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **SQLite FTS5 全文检索 (`search` — `v0.6.0`)**：`agent-swarm search "..."` / `read_board(query="...")` / Web 实时搜索框，同时横跨消息板与 `.swarm/artifacts/` 超长归档文件检索（自动转义 `@name`、`[done]`、`#seq` 等特殊字符，无 FTS5 环境平滑回退 `LIKE`）。
- **Worker 回合级遥测统计 (`stats` & `swarm://board/stats` — `v0.6.0`)**：自动采集每一次 Worker 与督导器回合的耗时 (`avg_duration_ms`)、成功率、输出字符量、软中断次数与 429 限流切换次数，支持 CLI 报表与 Web **Telemetry & Maintenance** 可视化大盘。
- **无损消息板上下文压缩 (`compact` — `v0.6.0`)**：长周期多轮协作时，`agent-swarm compact --keep-recent 20` 自动将早期过程讨论归档至 `.swarm/artifacts/`（仍可被 `search` 全文检索！），默认保留所有 `[done]` 里程碑消息并严格维持 `#seq` 单调递增。
- **单文件交互式 HTML / Markdown / JSON 战报导出 (`export` — `v0.6.0`)**：`agent-swarm export --format html --output swarm-report.html` 一键生成零外部依赖、防 XSS 转义、支持暗黑模式与本地即时筛选的独立 HTML 复盘报告，方便直接附在 PR 或发给团队审阅。
- **结构化任务看板与有向无环依赖流水线 (`Task DAG` — `v0.5.0+`)**：支持 `task add --depends-on ...` 与 `swarm.toml` `[[tasks]]`（内置环检测），上游 `[done] [task:<id>]` 一旦达成自动毫秒级解锁并唤醒下游 `@assignee`。
- **声明式 `swarm.toml` 团队编排 + `doctor --repair` 一键自愈 (`v0.4.0+`)**：版本化管理 `[[channels]]`、`[[workers]]`、`[[tasks]]`，自动修复失效守护进程 PID 与死进程孤儿 Worker。
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通 + 全套原生协同原语 (`v0.1`–`v0.3`)**：GUI 安全 `PATH`、`Codex.app` 二进制自动探测、双目录 `SKILL.md`、`#seq` 精准点读、热上下文与分支 `fork`、运行中 `SIGINT` `interrupt --steer`、跨驱动 429 自动故障转移、`supervise --notify` 与可视化 `Timeline` Web 看板。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Config["Declarative swarm.toml<br/>([[channels]] • [[workers]] • [[tasks]] DAG)"]
        Supervisor["Supervisor & Doctor<br/>(supervise --notify • doctor --repair)"]
        Browser["Live SSE Web Dashboard<br/>(FTS5 Search • Tasks/DAG • Telemetry & HTML Export • Diff & Steer)"]
    end

    subgraph Interfaces["Dual-Mode Access + 6 MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs,query) / swarm_wait<br/>Resources: swarm://board/{status,messages,tasks,timeline,stats} & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(up|task|search|stats|compact|export|doctor|config|preset|interrupt|diff|logs...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/search, /api/stats, /api/compact, /api/export, /api/tasks, /api/members/*)"]
    end

    subgraph Core["SQLite WAL + FTS5 Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Messages & FTS5 Search • Acyclic Task DAG • Turn Telemetry<br/>Board Compaction • Warm Fork & Handoff • Visual Timeline")]
    end

    subgraph Execution["DAG Auto-Dispatcher & Instrumented Worker Runtime"]
        Runner["SwarmRunner Daemon<br/>(Turn Telemetry • DAG Auto-Unblock • SIGINT Steer • Quota Failover)"]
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

# 1. 运行自包含 v0.6.0 全链路演示（2 阶段 DAG + FTS5 全文搜索 + 回合遥测 + 单文件 HTML 战报导出 + Doctor）
/usr/bin/python3 examples/demo_swarm.py
# 加上 --keep-web 在浏览器中交互体验实时 FTS5 搜索、Telemetry 遥测大盘、HTML 导出、Tasks/DAG 与 Diff 合并：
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

- **GUI 安全 `PATH` 自动注入**：在 `~/.codex/config.toml` 的 `[mcp_servers.agent_swarm.env]` 中自动补齐 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin` 等路径，解决 Dock 启动 `Codex.app` 找不到 `codex`、`claude`、`git` 的痛点；
- **`/Applications/Codex.app` 内置二进制自动探测** + **双技能目录同步安装**（同时写入 `~/.agents/skills/` 与 `~/.codex/skills/`）。可复制的 `AGENTS.md` 模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

---

### 2. SQLite FTS5 全文搜索、回合遥测、无损压缩与 HTML 战报导出 (`v0.6.0`)

当多智能体跑完数十个回合后，如何秒级找回某处接口约定、分析谁耗时最久、压缩上下文并导出一份漂亮的独立复盘网页？

```bash
# 1. 全文检索（同时搜索消息板与 .swarm/artifacts/ 下的超长归档文件，支持按频道/发送者过滤）
./bin/agent-swarm search "SERVICE_STATUS"
./bin/agent-swarm search "@backend [done]" --channel core

# 2. 查看全队与各 Worker 的回合遥测 KPI（回合数、成功率、平均耗时 ms、输出字符数、中断与限流次数）
./bin/agent-swarm stats
./bin/agent-swarm stats --worker backend

# 3. 无损压缩历史刷屏记录（将旧讨论归档至 .swarm/artifacts/，默认保留全部 [done] 里程碑且 #seq 单调递增！）
./bin/agent-swarm compact --keep-recent 20 --summary "Stage 1 implementation chatter archived"

# 4. 一键导出零外部依赖的单文件 HTML / Markdown / JSON 战报（内置暗色切换与频道/关键字即时过滤！）
./bin/agent-swarm export --format html --output swarm-report.html
./bin/agent-swarm export --format markdown --output swarm-report.md
```

---

### 3. 结构化任务看板与有向无环依赖流水线 (`Task DAG` — `v0.5.0+`)

```bash
./bin/agent-swarm init --title "OAuth2 Staged Pipeline" && ./bin/agent-swarm up
./bin/agent-swarm add verifier --driver claude
./bin/agent-swarm add backend  --driver codex --workspace worktree
./bin/agent-swarm add docs     --driver codex --workspace worktree

# 定义 DAG 依赖链：t-docs 依赖 t-api（自动环检测；t-api 一旦验收 done 自动唤醒 @docs！）
./bin/agent-swarm task add "实现 OAuth2 PKCE 核心接口" \
  --id t-api --assignee backend --verifier verifier \
  --desc "在 src/auth/ 实现接口并在 worktree 内 git commit。"

./bin/agent-swarm task add "编写 OAuth2 接入指南与示例" \
  --id t-docs --assignee docs --verifier verifier --depends-on t-api \
  --desc "基于已通过验收的 t-api 接口编写文档并提交。"

./bin/agent-swarm task graph
./bin/agent-swarm task list
```

---

### 4. 声明式团队与 DAG 编排 (`swarm.toml`) + 环境自愈 (`doctor --repair`)

```bash
# 生成、校验、幂等加载或从运行态反向导出 swarm.toml（完整包含 [[channels]]、[[workers]] 与 [[tasks]]）
./bin/agent-swarm config init
./bin/agent-swarm config validate --file swarm.toml
./bin/agent-swarm up --from-config swarm.toml
./bin/agent-swarm config export --file swarm.toml --overwrite

# 一键体检 Python / SQLite WAL / Git / Codex.app 配置，并自动修复死进程孤儿 Worker 状态
./bin/agent-swarm doctor --repair
```

---

### 5. 热分叉 (`--fork`)、软中断转向 (`interrupt`)、429 自动故障转移与 Diff 合入

```bash
# 429 配额耗尽自动故障转移链 + 异构跨模型预设战队 (Codex 主写 + Claude 独立验收)
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm preset apply codex-claude-cross --task "重构鉴权中间件并补齐边界测试"

# 热分叉 (Warm Fork) + 运行中 SIGINT 软中断实时转向 (Steer)
./bin/agent-swarm add perf-probe --driver codex --workspace worktree --fork implementer \
  --brief "基于 @implementer 分支压测吞吐并汇报 @verifier [done]。"
./bin/agent-swarm interrupt implementer --steer "Token 比较请统一改用 hmac.compare_digest。"

# #seq 精准点读、时间轴、实时日志、合并前 Worktree Diff 审查与一键合入（切记：先 merge，后 kill！）
./bin/agent-swarm read --seq 4 --seq 7
./bin/agent-swarm timeline
./bin/agent-swarm logs implementer --lines 100
./bin/agent-swarm diff implementer && ./bin/agent-swarm merge implementer && ./bin/agent-swarm kill implementer

# 长耗时非阻塞事件驱动督导器（带 macOS 桌面通知）或多终端联机加入
./bin/agent-swarm supervise --driver codex --notify --timeout 1800
./bin/agent-swarm join reviewer --channel dev -- claude
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 6 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开实时单页控制台：
- **顶部实时 FTS5 搜索栏 (`v0.6.0`)**：即时检索消息板全文与 `.swarm/artifacts/` 归档产物，支持高亮摘要、`#seq` 一键定位与归档弹窗预览。
- **Overview 四合一抽屉（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Telemetry & Maintenance`）**：
  - **`Telemetry & Maintenance` (`v0.6.0`)**：总回合数、成功率、平均延迟 ms、输出体量与中断/限流 KPI 卡片、各成员耗时拆解条形图，以及一键 **`Download HTML Report`**、**`Download Markdown`** 与 **`Compact Old Chatter`** 无损压缩操控栏！
  - **`Tasks / DAG`**：拓扑依赖层级图、在线 **`+ Add DAG Task`** 与 `[task:<id>]` 双向高亮联动。
  - **`Timeline`**：`Screenshot:` 缩略图灯箱与 `Artifact:` 白名单安全预览。
- **顶部 `Presets` / `swarm.toml` / `Doctor` 弹窗** + **成员卡片 `Worker Inspector` 抽屉**（`Interrupt / Steer`、跨驱动切换、`Git Diff & 1-Click Merge`、`Live Logs`）。
- **6 大 MCP Resources**：`swarm://board/status`、`swarm://board/messages`、`swarm://board/tasks`、`swarm://board/timeline`、`swarm://board/stats`、`swarm://ui/dashboard`。

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.6.0)
│   ├── protocol.py                 # 数据模型 (含 TaskRecord)、@mention/Screenshot 与 swarm.toml ([[tasks]])
│   ├── store.py                    # SQLite WAL + FTS5 全文检索、回合遥测、无损压缩、Task DAG 与 Timeline
│   ├── workspaces.py               # Git Worktree (含 base_ref 分支派生)、Diff 审查与自动合并
│   ├── adapters.py                 # Codex.app 探测、[task:<id>] 自动透传、可中断进程组与五大适配器
│   ├── runner.py                   # 遥测采集、HTML/MD/JSON 战报导出、DAG 派单、doctor --repair 与故障转移
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 search / stats / compact / export / task / doctor / config)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (4 Tools + 6 Resources)
│   ├── cli.py                      # 全功能 CLI (含 search / stats / compact / export / task / doctor / config)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/search, /api/stats, /api/compact, /api/export, ...)
│   └── web_static/                 # 单页实时看板 (FTS5 搜索、Telemetry & HTML 导出、Tasks/DAG、Doctor、Diff)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 search / stats / compact / export / task DAG）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（2 阶段 DAG + FTS5 搜索 + 遥测 + HTML 战报导出）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
