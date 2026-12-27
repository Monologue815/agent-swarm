# Agent Swarm (`agent-swarm`) `v0.7.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：零依赖交互式终端 `curses` TUI 控制台 (`agent-swarm tui`)、无损 Worktree 预合并冲突预测 (`check-merge`)、SQLite FTS5 全文检索、Worker 回合遥测 (`stats`)、无损消息板压缩 (`compact`)、单文件 HTML 战报导出 (`export`)、有向无环任务流水线（Task DAG 自动解锁）、声明式 `swarm.toml` 编排、一键 `doctor --repair` 环境自愈、`#seq` 精准点读、热分叉 `fork`、运行中 `SIGINT` 软中断转向 (`interrupt --steer`)、跨驱动 429 自动故障转移与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.7.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在大型跨模块工程中缺乏**具备依赖感知、合并前冲突预判、终端 TUI + Web 双界面可观测、全文检索、遥测审计与故障自愈的多智能体协同基座**。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **零依赖交互式终端 `curses` TUI 控制台 (`agent-swarm tui` — `v0.7.0`)**：无需打开浏览器！在远程 SSH、tmux 分屏或本地终端中直接启动多窗格全屏控制台（实时频道/成员名册、选中 Worker 日志尾流、消息板滚动、快捷键一键发帖 `[p]`、软中断转向 `[i]`、合并冲突预检 `[m]`），亦支持 `agent-swarm tui --snapshot` 单次输出精致字符框看板快照。
- **无损 Worktree 预合并冲突预测器 (`check-merge` — `v0.7.0`)**：在合并并行分支前，自动通过独立临时分离式 Worktree 模拟三方合并（主仓库工作区、暂存区与 `HEAD` **100% 零污染**！），精准返回是否可快进/干净合并或列出冲突文件清单；Web 看板同步提供 **Merge Readiness 横幅** 与一键 **`Request Rebase (@worker)`** 打回变基指令。
- **SQLite FTS5 全文检索、回合遥测、无损压缩与单文件 HTML 战报导出 (`v0.6.0+`)**：`search` 同时检索消息板与 `.swarm/artifacts/` 归档、`stats` 统计各 Worker 回合延迟与成功率、`compact` 归档刷屏同时保留 `[done]` 里程碑、`export --format html` 导出防 XSS 交互式单文件战报网页。
- **结构化任务看板与有向无环依赖流水线 (`Task DAG` — `v0.5.0+`)**：支持 `task add --depends-on ...` 与 `swarm.toml` `[[tasks]]`（内置环检测），上游 `[done] [task:<id>]` 达成瞬间自动解锁并唤醒下游 `@assignee`。
- **声明式 `swarm.toml` 团队编排 + `doctor --repair` 一键自愈 (`v0.4.0+`)**：版本化管理 `[[channels]]`、`[[workers]]`、`[[tasks]]`，自动修复失效守护进程 PID 与死进程孤儿 Worker。
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通 + 全套原生协同原语 (`v0.1`–`v0.3`)**：GUI 安全 `PATH`、`Codex.app` 二进制自动探测、双目录 `SKILL.md`、`#seq` 精准点读、热上下文与分支 `fork`、运行中 `SIGINT` `interrupt --steer`、跨驱动 429 自动故障转移、`supervise --notify` 与可视化 `Timeline` Web 看板。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        TUI["Terminal curses TUI<br/>(agent-swarm tui / --snapshot)"]
        Config["Declarative swarm.toml<br/>([[channels]] • [[workers]] • [[tasks]] DAG)"]
        Browser["Live SSE Web Dashboard<br/>(Merge-Check • FTS5 Search • Tasks/DAG • Telemetry • Diff & Steer)"]
    end

    subgraph Interfaces["Dual-Mode Access + 6 MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs,query) / swarm_wait<br/>Resources: swarm://board/{status,messages,tasks,timeline,stats} & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(tui|check-merge|up|task|search|stats|compact|export|doctor|config|interrupt|merge...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/members/check-merge, /api/search, /api/stats, /api/tasks, /api/export)"]
    end

    subgraph Core["SQLite WAL + FTS5 Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Board Digest • FTS5 Search • Acyclic Task DAG • Turn Telemetry<br/>Board Compaction • Warm Fork & Handoff • Visual Timeline")]
    end

    subgraph Execution["DAG Dispatcher, Pre-Merge Simulator & Worker Runtime"]
        Runner["SwarmRunner + WorkspaceManager<br/>(3-Way Pre-Merge Simulator • Turn Telemetry • DAG Auto-Unblock • Quota Failover)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude --fork-session • Gemini • Custom • Mock)<br/>+ Branch-Point Git Worktrees"]
        External["External Joined Terminals<br/>(agent-swarm join reviewer -- codex)"]
    end

    Config --> CLI
    TUI <--> Store
    CodexApp --> MCP
    CodexApp --> CLI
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

# 1. 运行自包含 v0.7.0 全链路演示（2 阶段 DAG + TUI 终端快照 + FTS5 搜索 + 遥测 + HTML 战报 + Doctor）
/usr/bin/python3 examples/demo_swarm.py
# 加上 --keep-web 在浏览器中交互体验 Pre-Merge 冲突预检、FTS5 搜索、Telemetry、Tasks/DAG 与 Diff 合并：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 启动守护进程并打开全屏终端 TUI 或浏览器 Web 看板
./bin/agent-swarm config init
./bin/agent-swarm up --from-config swarm.toml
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
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor
```

- **GUI 安全 `PATH` 自动注入**：在 `~/.codex/config.toml` 的 `[mcp_servers.agent_swarm.env]` 中自动补齐 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin` 等路径，解决 Dock 启动 `Codex.app` 找不到 `codex`、`claude`、`git` 的痛点；
- **`/Applications/Codex.app` 内置二进制自动探测** + **双技能目录同步安装**（同时写入 `~/.agents/skills/` 与 `~/.codex/skills/`）。可复制的 `AGENTS.md` 模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

---

### 2. 零依赖交互式终端 TUI (`agent-swarm tui`) 与无损预合并冲突预测 (`check-merge` — `v0.7.0`)

在 SSH 远程开发机、tmux 多窗格或无需浏览器的纯终端流中，直接开启全屏 `curses` 作战台，并在合并多个并发 Worktree 前无损预判冲突：

```bash
# 1. 启动全屏交互式 curses TUI 控制台
#    快捷键：[Tab] 切频道  [w/↑↓] 选成员  [j/k] 滚消息  [p] 发帖  [i] 软中断转向  [m] 预检合并  [q] 退出
./bin/agent-swarm tui

#    或者在脚本/管道中直接渲染单帧字符框多窗格看板快照：
./bin/agent-swarm tui --snapshot --width 110 --height 30

# 2. 合并前无损预测三方 Git 冲突（在独立临时 worktree 中模拟合并，主仓库工作区与 HEAD 100% 零改动！）
#    返回码：0 = 可干净合并 (Fast-Forward 或 Clean 3-Way)；2 = 检测到文件冲突并打印冲突路径清单
./bin/agent-swarm check-merge backend
./bin/agent-swarm diff backend
./bin/agent-swarm merge backend && ./bin/agent-swarm kill backend
```

---

### 3. SQLite FTS5 全文搜索、回合遥测、无损压缩与 HTML 战报导出 (`v0.6.0+`)

```bash
# 全文检索（同时搜索消息板与 .swarm/artifacts/ 下的超长归档文件）
./bin/agent-swarm search "SERVICE_STATUS"
./bin/agent-swarm search "@backend [done]" --channel core

# 查看全队与各 Worker 的回合遥测 KPI（回合数、成功率、平均耗时 ms、输出字符数、中断与限流次数）
./bin/agent-swarm stats

# 无损压缩历史刷屏记录（旧讨论归档至 .swarm/artifacts/，默认保留全部 [done] 里程碑且 #seq 单调递增）
./bin/agent-swarm compact --keep-recent 20 --summary "Stage 1 chatter archived"

# 一键导出零外部依赖、防 XSS、自带暗色模式与频道过滤器的单文件 HTML / Markdown / JSON 战报
./bin/agent-swarm export --format html --output swarm-report.html
```

---

### 4. 结构化任务看板与有向无环依赖流水线 (`Task DAG`) + 声明式 `swarm.toml`

```bash
./bin/agent-swarm init --title "OAuth2 Staged Pipeline" && ./bin/agent-swarm up
./bin/agent-swarm add verifier --driver claude
./bin/agent-swarm add backend  --driver codex --workspace worktree
./bin/agent-swarm add docs     --driver codex --workspace worktree

# t-docs 依赖 t-api：上游一旦验收 done 立即自动解锁并唤醒 @docs（附带上游 #seq 引用）！
./bin/agent-swarm task add "实现 OAuth2 PKCE 核心接口" --id t-api --assignee backend --verifier verifier
./bin/agent-swarm task add "编写 OAuth2 接入指南" --id t-docs --assignee docs --verifier verifier --depends-on t-api
./bin/agent-swarm task graph

# 随时将完整拓扑（[[channels]] + [[workers]] + [[tasks]]）导出为可复现的 swarm.toml，或一键体检修复
./bin/agent-swarm config export --file swarm.toml --overwrite
./bin/agent-swarm doctor --repair
```

---

### 5. 热分叉 (`--fork`)、软中断转向 (`interrupt`)、429 自动故障转移与自主督导

```bash
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm preset apply codex-claude-cross --task "重构鉴权中间件并补齐边界测试"

./bin/agent-swarm add perf-probe --driver codex --workspace worktree --fork implementer \
  --brief "基于 @implementer 分支压测吞吐并汇报 @verifier [done]。"
./bin/agent-swarm interrupt implementer --steer "Token 比较请统一改用 hmac.compare_digest。"

./bin/agent-swarm read --seq 4 --seq 7
./bin/agent-swarm supervise --driver codex --notify --timeout 1800
./bin/agent-swarm join reviewer --channel dev -- claude
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 6 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台：
- **Worker Inspector -> `Git Diff & Merge` 预合并冲突横幅 (`v0.7.0`)**：自动展示绿色 **`Merge Ready`**（快进/三方干净合并、领先/落后提交数）或红色 **`Merge Conflict Predicted`** 预警横幅（列出冲突文件清单、防止盲目合入，并提供一键 **`Request Rebase (@worker)`** 自动生成变基消冲指令！）。
- **顶部实时 FTS5 搜索栏** + **Overview 四合一抽屉**（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Telemetry & Maintenance` 一键下载 HTML/Markdown 战报与无损压缩）。
- **顶部 `Presets` / `swarm.toml` / `Doctor` 弹窗** + **6 大 MCP Resources**（`swarm://board/{status,messages,tasks,timeline,stats}` 与 `swarm://ui/dashboard`）。

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.7.0)
│   ├── protocol.py                 # 数据模型 (含 TaskRecord)、@mention/Screenshot 与 swarm.toml ([[tasks]])
│   ├── store.py                    # SQLite WAL + FTS5 检索、get_board_digest、遥测、无损压缩与 Task DAG
│   ├── workspaces.py               # Git Worktree、check_merge 无损三方冲突预测器、Diff 审查与自动合并
│   ├── adapters.py                 # Codex.app 探测、[task:<id>] 自动透传、可中断进程组与五大适配器
│   ├── runner.py                   # 遥测采集、HTML/MD/JSON 战报导出、DAG 派单、doctor --repair 与故障转移
│   ├── tui.py                      # 零依赖 curses 交互式终端多窗格控制台与 render_tui_snapshot 渲染器
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 check_merge / search / stats / compact / export / task)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (4 Tools + 6 Resources)
│   ├── cli.py                      # 全功能 CLI (含 tui / check-merge / search / stats / compact / export / task)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/members/check-merge, /api/search, /api/stats, ...)
│   └── web_static/                 # 单页实时看板 (冲突预检与一键 Rebase、FTS5 搜索、Telemetry、Tasks/DAG)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 tui / check_merge / search / stats / task DAG）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（2 阶段 DAG + TUI 快照 + FTS5 搜索 + HTML 战报）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
