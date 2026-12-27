# Agent Swarm (`agent-swarm`) `v0.8.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：强制文件作用域护栏 (`owned_paths` / `--own`)、自动化合并前测试门禁 (`verify_cmd` / `verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、SQLite FTS5 全文检索、回合遥测 (`stats`)、无损压缩 (`compact`)、单文件 HTML 战报 (`export`)、有向无环任务流水线（Task DAG 自动解锁）、声明式 `swarm.toml` 编排、一键 `doctor --repair` 自愈、`#seq` 点读、热分叉 `fork`、运行中 `SIGINT` 软中断转向 (`interrupt --steer`)、跨驱动 429 自动故障转移与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.8.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 核心特性总览 (Why Agent Swarm?)

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在多 Agent 并行实战中最核心的工程难题是：**如何防止 Worker 越界篡改他人文件、如何拦截未通过测试的分支合入主干、以及如何实现零冲突可观测编排？**

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了企业级可控的完整 `/swarm` 引擎：

- **强制文件作用域护栏与自动化合并前测试门禁 (`owned_paths` & `verify_cmd` — `v0.8.0`)**：
  - **Glob 作用域护栏 (`--own`)**：为每个 Worker 绑定允许/禁止修改的路径模式（如 `src/api/**`、`!tests/**`），自动注入 Worker 提示词并实时检测成员间作用域重叠告警（`check_scope_collisions`）。
  - **双门禁安全合入 (`verify` + Gated `merge`)**：执行 `merge` 时自动依次校验 **门禁 1（文件越界审计 `scope_violation`）** 与 **门禁 2（自动化测试命令 `verify_cmd` 退出码校验 `verify_failed`）**，任何越界改动或红灯测试均在污染主干前被精准拦截（支持显式 `--force` 人工放行）！
- **零依赖交互式终端 `curses` TUI (`tui`) + 无损预合并冲突预测 (`check-merge` — `v0.7.0+`)**：纯终端多窗格全屏作战台（SSH/tmux 友好），以及基于独立临时分离式 Worktree 的三方合并模拟（主仓库 100% 零污染预测冲突文件，Web 一键打回 `Request Rebase`）。
- **SQLite FTS5 全文检索、回合遥测、无损压缩与单文件 HTML 战报 (`v0.6.0+`)**：`search` 横跨消息板与 `.swarm/artifacts/` 检索、`stats` 回合延迟大盘、`compact` 保留里程碑归档刷屏、`export --format html` 生成防 XSS 单文件复盘网页。
- **有向无环任务流水线 (`Task DAG` — `v0.5.0+`) + 声明式 `swarm.toml` + `doctor --repair` 自愈 (`v0.4.0+`)**：`[[tasks]]` 上游 `[done]` 自动毫秒级解锁唤醒下游 `@assignee`，`swarm.toml` 一键复现全套拓扑与护栏策略，`doctor --repair` 自动恢复崩溃死进程 Worker。
- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通 + 原生协同原语 (`v0.1`–`v0.3`)**：GUI 安全 `PATH`、`Codex.app` 二进制探测、双目录 `SKILL.md`、`#seq` 精准点读、热分叉 `fork`、运行中 `SIGINT` `interrupt --steer`、429 跨驱动自动故障转移与 `supervise --notify`。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        TUI["Terminal curses TUI<br/>(agent-swarm tui / --snapshot)"]
        Config["Declarative swarm.toml<br/>([[workers]] owned_paths & verify_cmd • [[tasks]] DAG)"]
        Browser["Live SSE Web Dashboard<br/>(Guardrail Deck • Merge-Check • FTS5 Search • Tasks/DAG • Stats)"]
    end

    subgraph Interfaces["Dual-Mode Access + 6 MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs,query) / swarm_wait<br/>Resources: swarm://board/{status,messages,tasks,timeline,stats} & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(policy|verify|check-merge|merge|tui|task|search|stats|compact|export|doctor|config...)"]
        HTTP["HTTP + SSE Server<br/>(/api/members/{policy,verify,check-merge,merge}, /api/search, /api/stats, /api/tasks)"]
    end

    subgraph Core["SQLite WAL + FTS5 Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Guardrail Policies & Collision Audit • Board Digest • FTS5 Search<br/>Acyclic Task DAG • Turn Telemetry • Warm Fork • Visual Timeline")]
    end

    subgraph Execution["Gated Worktree Merger, DAG Dispatcher & Worker Runtime"]
        Runner["SwarmRunner + WorkspaceManager<br/>(Gate 1: owned_paths Audit • Gate 2: verify_cmd Runner • 3-Way Pre-Merge Check)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude --fork-session • Gemini • Custom • Mock)<br/>+ Isolated Git Worktrees"]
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

# 1. 运行自包含 v0.8.0 全链路演示（2 阶段 DAG + 文件作用域护栏与测试门禁 + TUI 快照 + FTS5 搜索 + HTML 战报）
/usr/bin/python3 examples/demo_swarm.py
# 加上 --keep-web 在浏览器中交互体验 Guardrail 护栏面板、Pre-Merge 预检、FTS5 搜索、Tasks/DAG 与 Telemetry：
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

### 2. 强制文件作用域护栏 (`--own`) 与自动化合并前测试门禁 (`--verify-cmd` — `v0.8.0`)

给并行 Worker 戴上机器级安全护栏——既在 Prompt 中明确告知边界，又在 `verify` 与 `merge` 时硬性拦截任何越界修改或失败单测：

```bash
# 1. 派生独立 worktree 节点 @api，严格限制只能改动 src/api/**（禁止触碰 !tests/**），并绑定合并前测试门禁！
./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" \
  --verify-cmd "/usr/bin/python3 -m unittest discover -s tests" \
  --brief "在 src/api/ 中实现鉴权路由并在 worktree 内提交。"

# 2. 随时查看或动态调整成员护栏策略（同时自动审计全队是否存在重叠作用域冲突！）
./bin/agent-swarm policy api

# 3. 不执行合并，单独对 @api 的工作区运行「作用域越界审计 + 自动化测试门禁」（0=全绿通过，1=违规或测试失败）
./bin/agent-swarm verify api

# 4. 合并前无损预测三方 Git 冲突 + 双门禁受控合入（若越界改动或单测失败将自动拒绝合入，除非显式传 --force！）
./bin/agent-swarm check-merge api
./bin/agent-swarm merge api
./bin/agent-swarm kill api
```

`swarm.toml` 同样原生支持顶层与成员级 `owned_paths` / `verify_cmd` 声明及无损导出：

```toml
title = "Guardrailed Full-Stack Swarm"
quota_fallback = "claude,gemini"
verify_cmd = "/usr/bin/python3 -m unittest"

[[workers]]
name = "api"
driver = "codex"
workspace = "worktree"
owned_paths = ["src/api/**", "!tests/**"]
verify_cmd = "/usr/bin/python3 -m unittest discover -s tests"
brief = "Implement src/api/ endpoints."
```

---

### 3. 零依赖交互式终端 `curses` TUI (`agent-swarm tui` — `v0.7.0+`)

```bash
# 启动全屏多窗格交互式终端 TUI（[Tab] 切频道  [w/↑↓] 选成员  [j/k] 滚消息  [p] 发帖  [i] 转向  [m] 预检合并  [q] 退出）
./bin/agent-swarm tui

# 或单次输出字符框多窗格看板快照
./bin/agent-swarm tui --snapshot --width 110 --height 30
```

---

### 4. SQLite FTS5 全文搜索、回合遥测、无损压缩与 HTML 战报导出 (`v0.6.0+`)

```bash
./bin/agent-swarm search "SERVICE_STATUS"                        # 同时检索消息板与 .swarm/artifacts/ 归档
./bin/agent-swarm stats                                          # 查看全队与各 Worker 回合耗时/成功率 KPI
./bin/agent-swarm compact --keep-recent 20 --summary "Archived"  # 归档旧讨论，保留 [done] 里程碑
./bin/agent-swarm export --format html --output swarm-report.html # 导出防 XSS 交互式单文件 HTML 战报
```

---

### 5. 有向无环任务流水线 (`Task DAG`)、热分叉 (`--fork`)、软中断转向 (`interrupt`) 与自愈 (`doctor`)

```bash
# 定义有向无环依赖图：t-docs 依赖 t-api，上游一旦验收 done 立即自动解锁唤醒下游！
./bin/agent-swarm task add "实现核心接口" --id t-api --assignee backend --verifier verifier
./bin/agent-swarm task add "编写接入文档" --id t-docs --assignee docs --verifier verifier --depends-on t-api
./bin/agent-swarm task graph

# 热分叉继承上下文与分支 + 运行中 SIGINT 软中断实时转向 + 429 自动故障转移 + Doctor 一键自愈
./bin/agent-swarm model --quota-fallback claude,gemini
./bin/agent-swarm add perf-probe --driver codex --workspace worktree --fork backend --brief "压测当前分支。"
./bin/agent-swarm interrupt backend --steer "请补充空输入边界校验。"
./bin/agent-swarm doctor --repair
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 6 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台：
- **Worker Inspector -> `Guardrails & Verification Gate Deck` (`v0.8.0`)**：直观展示绿色 **`✓ Scope Clean`** 或红色 **`⛔ Scope Violation`** 越界文件清单、在线编辑 `Owned Paths` 与 `Pre-Merge Verify Command`（一键 `Save Policy`）、一键 **`Run Verify Gate`** 实时查看测试退出码与终端输出，以及受控 **`Force Merge (Bypass Gates)`** 开关！
- **`Merge Ready / Conflict Predicted` 三方冲突预警横幅 + 一键 `Request Rebase (@worker)`**。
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
│   ├── __init__.py                 # 包导出与版本号 (0.8.0)
│   ├── protocol.py                 # 数据模型、match_owned_path/audit_owned_paths 护栏引擎与 swarm.toml
│   ├── store.py                    # SQLite WAL + FTS5、成员护栏策略与碰撞检测、遥测、压缩与 Task DAG
│   ├── workspaces.py               # Git Worktree、双门禁受控 merge (作用域+测试门禁) 与 check_merge 预检
│   ├── adapters.py                 # Codex.app 探测、护栏 Prompt 注入、[task:<id>] 透传与五大适配器
│   ├── runner.py                   # 遥测采集、HTML/MD/JSON 战报导出、DAG 派单、doctor 碰撞体检与故障转移
│   ├── tui.py                      # 零依赖 curses 交互式终端多窗格控制台与 render_tui_snapshot 渲染器
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 policy / verify / check_merge / search / stats / task)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (4 Tools + 6 Resources)
│   ├── cli.py                      # 全功能 CLI (含 policy / verify / tui / check-merge / search / stats / task)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/members/{policy,verify,check-merge,merge}, ...)
│   └── web_static/                 # 单页实时看板 (护栏与测试门禁面板、冲突预检、FTS5 搜索、Telemetry、DAG)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 policy / verify / tui / check_merge / task DAG）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能（含 owned_paths 与 verify 自检规范）
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含演示（DAG + 作用域护栏与测试门禁 + TUI + FTS5 + HTML 战报）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
