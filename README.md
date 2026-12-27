# Agent Swarm (`agent-swarm`) `v0.4.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：声明式 `swarm.toml` 团队编排、一键 `doctor --repair` 环境自愈、共享消息板、`#seq` 精准点读、热上下文与分支 `fork`、运行中 `SIGINT` 软中断纠偏 (`interrupt --steer`)、跨驱动 429 自动故障转移、事件驱动 `supervise` 督导器、多终端联机与可视化时间轴 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.4.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在复杂工程中缺少**可复现、可观测、可自愈的多智能体协同基础设施**。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **声明式 `swarm.toml` 团队编排 (`v0.4.0`)**：支持将标题、429 故障转移链、全局作战图 `[plan]`、频道 `[[channels]]` 与异构 Worker 拓扑 `[[workers]]` 写入纯标准库解析的 `swarm.toml`（`config init|validate|apply|export` 及 `agent-swarm up --from-config swarm.toml` 幂等拉起，Web 看板亦支持一键导出与在线编辑应用）。
- **环境诊断与孤儿状态一键自愈 (`agent-swarm doctor --repair` — `v0.4.0`)**：自动体检 Python / SQLite WAL 完整性、Git 配置与 Worktree、五大驱动二进制路径、`Codex.app` 桌面配置与双目录技能，并一键清理失效守护进程 PID、将意外崩溃卡在 `working` 的死进程 Worker 自动恢复为 `waiting`！
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通**：自动注入 GUI 安全 `PATH`（含 `/opt/homebrew/bin`）、自动探测 `/Applications/Codex.app` 内置二进制、双目录同步安装 `~/.agents/skills/` 与 `~/.codex/skills/`。
- **原生级协同原语 (`v0.3.0+`)**：
  - **`#seq` 精准点读**：`read_board(seqs=[4, 8])` / `agent-swarm read --seq 4 --seq 8`，零上下文膨胀调取引用记录；
  - **热上下文与 Git 分支 `fork`**：`add --fork <member|coordinator>` 继承上下文摘要、Claude `--fork-session` 与父节点 Worktree 分支点；
  - **运行中 `SIGINT` 软中断实时纠偏**：`agent-swarm interrupt <worker> --steer "..."` 不杀成员、不报假错、毫秒级注入新指令；
  - **跨驱动热迁移与 429 配额自动故障转移**：`SWARM_QUOTA_FALLBACK=claude,gemini` 遇限流自动携带 Handoff Memory 切驱动续跑；
  - **非阻塞事件驱动督导器**：`agent-swarm supervise --driver codex --notify`（带 macOS 原生桌面通知）；
  - **可视化 `Screenshot:` / `Artifact:` 时间轴 + MCP 原生资源**（`swarm://ui/dashboard` 等）。
- **双模无缝接入（MCP + 纯 Shell CLI） + 双执行架构（后台 `spawn` + 多终端 `join`） + 实时 SSE Web 看板（Git Diff 审查、一键 Merge、实时日志流）**。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Config["Declarative swarm.toml<br/>(config init|validate|apply|export)"]
        Supervisor["Event-Driven Supervisor & Doctor<br/>(supervise --notify • doctor --repair)"]
        Browser["Live SSE Web Dashboard<br/>(Timeline • Diff & Merge • Steer • Doctor • swarm.toml)"]
    end

    subgraph Interfaces["Dual-Mode Access + MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs) / swarm_wait<br/>Resources: swarm://board/* & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(up --from-config|doctor|config|preset|add --fork|interrupt|diff|logs...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/doctor, /api/config/*, /api/timeline, /api/members/*)"]
    end

    subgraph Core["SQLite WAL Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Messages (#seq) • Health Check • Warm Fork & Handoff<br/>Screenshot/Artifact Timeline • Stall Watchdog")]
    end

    subgraph Execution["Dual Worker Execution & Resilience"]
        Runner["SwarmRunner Daemon<br/>(SIGINT Soft-Interrupt • Quota Auto-Failover • Live Logs)"]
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

# 1. 运行自包含 v0.4.0 全链路离线演示（含派生 + Join + #seq 点读 + SVG 时间轴 + swarm.toml 导出 + Doctor 体检）
/usr/bin/python3 examples/demo_swarm.py
# 想在浏览器中亲自体验 Timeline 画廊、Doctor 诊断、swarm.toml 在线导入导出与 Diff 合并？加上 --keep-web：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 环境体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 生成声明式 swarm.toml 并一键拉起整支队伍与实时 Web 看板
./bin/agent-swarm config init
./bin/agent-swarm up --from-config swarm.toml
```

### 方式二：通过 `pipx` 或 `uvx` 全局安装 / 即时调用

```bash
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write && agent-swarm doctor

# 或使用 uvx 免安装单次直接执行：
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm doctor
```

---

## 核心使用指南 (Detailed Guides)

### 1. OpenAI Codex App (macOS 桌面端 `Codex.app`) & Codex CLI 零配置接入

**OpenAI Codex App (`Codex.app`)** 与 **`codex` CLI** 共享 `~/.codex/config.toml` 与 `~/.agents/skills/`。执行一条命令即可打通桌面端与命令行：

```bash
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor
```

- **GUI 安全 `PATH` 自动注入**：在 `[mcp_servers.agent_swarm.env]` 中自动补齐 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin` 等目录，确保从 macOS Dock 启动的 `Codex.app` 始终能找到 `codex`、`claude`、`git`；
- **`/Applications/Codex.app` 内置二进制自动探测**：无需手动配置软链即可发现桌面应用包内的 `codex` 二进制；
- **双技能目录同步安装**：同时写入 `~/.agents/skills/` 与 `~/.codex/skills/`（`--scope project` 则写入 `.agents/skills/` 与 `.codex/skills/`）。可复制的项目提示词模板详见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

> 其他客户端安装：`./bin/agent-swarm install claude --write`（Claude Code）、`./bin/agent-swarm install cursor --write`（Cursor）、`./bin/agent-swarm install generic`。

---

### 2. 声明式团队编排配置 (`swarm.toml` — `v0.4.0`)

除了通过自然语言 `/swarm` 动态编排外，你可以将团队的黄金多智能体拓扑保存为仓库根目录下的 **`swarm.toml`**，实现像 `docker-compose` 一样可版本化管理、幂等复现的多 Agent 编排：

```toml
title = "OAuth2 Full-Stack Release"
quota_fallback = "claude,gemini"
stall_timeout = 180

[plan.goal]
title = "Ship OAuth2 PKCE Flow"
line = "Codex isolated worktree authors + Claude Code independent verifier"

[[plan.threads]]
name = "Implementation (#dev)"
summary = "Backend & UI slices in isolated git worktrees"
workers = ["backend", "frontend"]

[[plan.threads]]
name = "Verification"
summary = "Cross-model unit & integration QA"
workers = ["verifier"]

[[channels]]
name = "dev"
topic = "OAuth endpoints, schema & UI integration"

[[workers]]
name = "verifier"
driver = "claude"
workspace = "inherit"
channels = ["dev"]
brief = """
负责 tests/。等待 @backend 与 @frontend 提交 [done] 后审查 diff 与 timeline，运行 unittest，全绿后汇报 @coordinator [done]。
"""

[[workers]]
name = "backend"
driver = "codex"
workspace = "worktree"
channels = ["dev"]
brief = """
负责 src/auth/。在独立 worktree 中完成代码与 git commit，完成后通知 @verifier [done]。
"""

[[workers]]
name = "frontend"
driver = "codex"
workspace = "worktree"
channels = ["dev"]
brief = """
负责 ui/auth/。完成后附带 Screenshot: 行展示界面预览，在 worktree 内 commit 并通知 @verifier [done]。
"""
```

常用 `config` 命令（同样支持 MCP `swarm(action="config", op=...)` 与 Web 看板顶部 **`swarm.toml`** 弹窗）：

```bash
# 生成带注释的 swarm.toml 初始模板
./bin/agent-swarm config init

# 校验 TOML 语法、成员名与频道合法性
./bin/agent-swarm config validate --file swarm.toml

# 幂等应用配置（已存在的频道与同名 Worker 会自动安全跳过，可随时增量扩容新成员！）
./bin/agent-swarm config apply --file swarm.toml

# 或在启动后台守护进程与 Web 看板的同时一键加载 swarm.toml
./bin/agent-swarm up --from-config swarm.toml

# 将当前正在运行的任意 Swarm 实时反序列化导出为可复用的 swarm.toml！
./bin/agent-swarm config export --file swarm.toml --overwrite
```

---

### 3. 环境体检与故障一键自愈 (`agent-swarm doctor --repair` — `v0.4.0`)

当切换开发机、升级 CLI 或笔记本休眠唤醒导致后台进程异常中断时，运行 `doctor` 即可一站式排查并修复：

```bash
# 运行完整环境与数据库诊断（加 --json 可输出结构化报告）
./bin/agent-swarm doctor

# 自动清理失效的 runner_pid / web_pid，并将死进程卡在 working 状态的孤儿 Worker 重置回 waiting！
./bin/agent-swarm doctor --repair
```

检查范围涵盖：`python`（版本与 SQLite 版本）、`git`（仓库状态、`user.name`/`email`、活跃 Worktree 数量）、`drivers`（`codex`/`Codex.app`、`claude`、`gemini`、`command`、`mock` 解析路径）、`codex_desktop`（`config.toml` GUI `PATH` 与双目录 `SKILL.md`）、`store`（SQLite WAL 模式、`PRAGMA quick_check` 完整性、日志与归档目录可写性）以及 `daemons`（守护进程存活与孤儿 Worker PID 自愈）。Web 看板顶部点击 **`Doctor`** 按钮同样支持可视化体检与一键 **`Self-Repair Stale State`**。

---

### 4. 热分叉 (`--fork`)、软中断转向 (`interrupt --steer`) 与 429 自动故障转移

```bash
# 1. 设置 429 配额耗尽自动故障转移链（codex 限流时自动带 Handoff Memory 切到 claude -> gemini 续跑！）
./bin/agent-swarm model --quota-fallback claude,gemini

# 2. 一键拉起内置异构战队预设（codex-claude-cross / parallel-fullstack / review-council）
./bin/agent-swarm preset list
./bin/agent-swarm preset apply codex-claude-cross --task "重构鉴权中间件并补齐边界测试"

# 3. 热分叉 (Warm Fork)：继承 @implementer 的上下文记忆摘要与当前 Worktree 分支点派生子任务
./bin/agent-swarm add perf-probe --driver codex --workspace worktree --fork implementer \
  --brief "基于 @implementer 当前分支压测并发吞吐并汇报 @verifier [done]。"

# 4. 运行中软中断实时纠偏 (Soft Interrupt & Steer)：优雅 SIGINT 打断并立即注入新方向
./bin/agent-swarm interrupt implementer --steer "Token 校验请统一使用常量时间比较 hmac.compare_digest。"
```

---

### 5. `#seq` 精准点读、Worktree Diff 审查、可视化时间轴与自主督导

```bash
# 精准点读 #4 和 #9（零上下文浪费）
./bin/agent-swarm read --seq 4 --seq 9

# 查看所有 Screenshot: / Artifact: / 超长归档构成的可视化时间轴
./bin/agent-swarm timeline

# 查看 Worker 实时输出日志、审查 Worktree Unified Diff 并安全合入（切记：先 merge，后 kill！）
./bin/agent-swarm logs implementer --lines 100
./bin/agent-swarm diff implementer
./bin/agent-swarm merge implementer && ./bin/agent-swarm kill implementer

# 长耗时任务开启非阻塞事件驱动协调督导（带 macOS 原生通知中心提醒）
./bin/agent-swarm supervise --driver codex --notify --timeout 1800

# 或多终端交互式联机接入同一消息板
./bin/agent-swarm join reviewer --channel dev -- claude
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台，集成了：
- **`Doctor` 自愈体检弹窗 & `swarm.toml` 在线导入/导出弹窗 (`v0.4.0`)**：一键复制/下载当前 Swarm 的 `swarm.toml`，或在线粘贴校验并一键 `Apply to Swarm`；一键体检并修复孤儿状态。
- **Overview & Visual Timeline 双标签抽屉**：**Plan & Threads** 全局作战图 + **Timeline** 截图缩略图灯箱与归档预览（基于严格白名单校验的 `/api/media?seq=...&index=...` 安全接口）。
- **Worker Inspector 抽屉**：实时 **`Interrupt / Steer`** 转向控制、跨驱动模型热切换器、语法着色 **Git Diff & 1-Click Merge**、**`Request Revision`** 打回修改，以及 1.5s 自动刷新的 **Live Logs** 终端流。
- **MCP Resources**：原生暴露 `swarm://board/status`、`swarm://board/messages`、`swarm://board/timeline` 与 `swarm://ui/dashboard`。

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
│   ├── __init__.py                 # 包导出与版本号 (0.4.0)
│   ├── protocol.py                 # 数据模型、@mention/Screenshot 解析与纯标准库 swarm.toml 解析/生成器
│   ├── store.py                    # SQLite WAL 消息板、health_check、seqs 点读、Fork/Handoff 与 Timeline
│   ├── workspaces.py               # Git Worktree (含 base_ref 分支派生)、Diff 审查与自动合并
│   ├── adapters.py                 # Codex.app 探测、Claude --fork-session、可中断进程组与五大适配器
│   ├── runner.py                   # 调度器、run_environment_diagnostics (doctor --repair)、故障转移与督导器
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 doctor / config / fork / interrupt / timeline / preset)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (Tools + Resources)
│   ├── cli.py                      # 全功能 CLI (含 doctor / config / up --from-config / supervise / install)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/doctor/*, /api/config/*, /api/timeline, /api/media)
│   └── web_static/                 # 单页实时看板 (Doctor 弹窗、swarm.toml 导入导出、Timeline、Diff 与 Steer)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 config / doctor / seqs / fork / interrupt）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（含 swarm.toml 导出 + Doctor 诊断 + Timeline + 点读）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
