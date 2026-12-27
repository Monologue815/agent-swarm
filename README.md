# Agent Swarm (`agent-swarm`) `v0.2.0`

> **零第三方依赖的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入原生 `/swarm` 多智能体共享消息板、异构跨模型预设战队、后台自动唤醒、Git Worktree 隔离审查、多终端联机与实时 SSE Web 看板能力。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 为什么需要 Agent Swarm？

当前主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵编码能力极强，但在面对大型特性开发、跨模块重构或异构模型交叉验证时，缺乏原生的多智能体协同基础设施。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通**：
  - 一条命令同时写好 GUI 安全 `PATH` 环境变量（解决 Dock 启动 `Codex.app` 找不到 `/opt/homebrew/bin` 工具链问题）、自动探测 `/Applications/Codex.app` 内置二进制，并将 `/swarm` 技能同步到 `~/.agents/skills/` 与 `~/.codex/skills/`。
- **双模无缝接入（MCP + 纯 Shell CLI）**：
  - **MCP Server 模式**（`agent-swarm mcp`）：原生暴露 `swarm`、`post_message`、`read_board`、`swarm_wait` 四大工具，自适应换行分隔 JSON-RPC 与 `Content-Length` 帧协议。
  - **纯 CLI 模式**（`agent-swarm ...`）：零 MCP 依赖！任何能跑 Bash 命令的 Agent 配合 `SKILL.md` 即可获得 100% 完整的 Swarm 编排能力。
- **异构跨模型战队预设（Heterogeneous Team Presets）**：
  - 内置 `codex-claude-cross`（**Codex 独立 Worktree 主写 + Claude Code 独立交叉验收**）、`parallel-fullstack`、`review-council` 等预设，一条命令或 Web 看板一键拉起跨模型混合战队。
- **双执行架构（后台自动唤醒 + 多终端主动加入）**：
  - **Auto-Spawn 无头后台 Worker**：消息板出现 `@<name>`、`@<group>`、`@#<channel>` 或 `@all` 门铃提及即自动拉起 `codex exec` / `claude -p` / `gemini -p` / 自定义命令并支持会话 `resume`，标准输出实时落盘至 `.swarm/logs/<worker>.log`。
  - **External Join 多终端联机**：已打开的交互终端随时通过 `agent-swarm join <name> -- codex` 加入同一消息板协同作战。
- **交互式 Worktree Git Diff 审查、一键 Merge 与实时日志看板**：
  - Web 看板内置 **Worker Inspector 抽屉**（实时跟踪 Worker 终端输出日志、红绿高亮查看 Worktree 分支 Unified Diff、**1-Click Merge Worktree** 一键合入主分支、**Request Revision** 一键打回修改），同时提供 CLI `agent-swarm diff` 与 `agent-swarm logs --follow`。
- **工程级稳定性保障（Stall 看门狗 + 超长消息自动归档）**：
  - 内置 `SWARM_STALL_TIMEOUT` 停滞检测看门狗（全员空闲但任务未完结时单次去重投递 `[stall]` 唤醒协调者），以及 `>8000` 字符超长消息自动归档至 `.swarm/artifacts/*.md`（完整保留全文末尾 `@mentions` 门铃不丢失）。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Browser["Live SSE Web Dashboard<br/>(Diff Viewer • 1-Click Merge • Live Logs • Presets)"]
    end

    subgraph Interfaces["Dual-Mode Access Layer"]
        MCP["MCP stdio Server<br/>(swarm / post_message / read_board / swarm_wait)"]
        CLI["Shell CLI (agent-swarm)<br/>(init|up|preset|add|join|diff|logs|merge...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/members/diff, /api/members/logs, /api/presets)"]
    end

    subgraph Core["SQLite WAL Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Messages (#seq) • Channels • Roster • Plan • Stall Watchdog")]
    end

    subgraph Execution["Dual Worker Execution"]
        Runner["SwarmRunner Daemon<br/>(@mention Doorbell + Live Log Streamer + Watchdog)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude • Gemini • Custom • Mock)<br/>+ Isolated Git Worktrees"]
        External["External Joined Terminals<br/>(agent-swarm join reviewer -- codex)"]
    end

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

```text
+-----------------------------------------------------------------------------+
| Codex.app / Codex CLI / Claude / Human     Live Web UI (Diff/Logs/Presets)  |
+-------------------+--------------------------------------+------------------+
                    | MCP stdio OR `agent-swarm` CLI       | HTTP / SSE
                    v                                      v
+-----------------------------------------------------------------------------+
|          SQLite WAL Shared State (.swarm/swarm.db + logs/ + artifacts/)     |
|   • Messages (#1..#N) & #Channels     • Roster, Wakeup Cursors & Plan       |
|   • Live Turn Logs (logs/<name>.log)  • >8KB Auto-Offload (artifacts/*.md)  |
+-------------------+--------------------------------------+------------------+
                    | Auto-wakes mode="spawn"              | mode="external"
                    v                                      v
+----------------------------------------+  +---------------------------------+
| SwarmRunner + Stall Watchdog Daemon    |  | Multi-Terminal `join` Agents    |
| -> Codex.app / codex exec & resume     |  | -> Terminal 2: join backend     |
| -> claude -p --resume / gemini -p      |  | -> Terminal 3: join reviewer    |
| -> Git Worktrees, `diff` & `merge`     |  | (woken via swarm_wait / wait)   |
+----------------------------------------+  +---------------------------------+
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm

# 1. 运行自包含全链路离线演示（展示后台派生 + 外部终端 Join + 实时日志捕获 + Web 看板）
/usr/bin/python3 examples/demo_swarm.py
# 想在浏览器中亲自点击体验 Diff 审查、日志抽屉与 Presets？加上 --keep-web：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI（不加 --write 可先安全预览）
./bin/agent-swarm install codex
./bin/agent-swarm install codex --write

# 3. 在任意 Git 仓库启动 Swarm 守护进程与实时看板
./bin/agent-swarm init --title "Feature Swarm"
./bin/agent-swarm up
```

### 方式二：通过 `pipx` 或 `uvx` 全局安装 / 即时调用

```bash
# 使用 pipx 安装全局 `agent-swarm` 与 `agent-swarm-mcp` 命令：
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write

# 或使用 uvx 免安装单次直接执行：
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

---

## 核心使用指南 (Detailed Guides)

### 1. OpenAI Codex App (macOS 桌面端 `Codex.app`) & Codex CLI 零配置接入

**OpenAI Codex App (`Codex.app`)** 与 **`codex` CLI** 共享同一套配置文件 `~/.codex/config.toml` 与技能目录 `~/.agents/skills/`。但在 macOS 上，从 Dock 启动的桌面 GUI 应用默认只有极简系统 `PATH`（`/usr/bin:/bin`），往往找不到通过 Homebrew 安装的 `codex`、`claude`、`git` 等工具。

执行一条命令即可彻底打通桌面端与命令行：

```bash
./bin/agent-swarm install codex --write
```

`v0.2.0` 安装器会自动为你完成三项桌面级适配：
1. **自动注入 GUI 安全环境变量 `[mcp_servers.agent_swarm.env]`**：
   在 `~/.codex/config.toml` 中写入完整工具链 `PATH`（自动聚合 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin`、`~/.cargo/bin` 与 `agent-swarm/bin`）及 `PYTHONUNBUFFERED = "1"`，确保 Dock 启动的 `Codex.app` 派生任何子 Agent 都畅通无阻：
   ```toml
   [mcp_servers.agent_swarm]
   command = "/Users/monologue/Documents/Swarm/bin/agent-swarm"
   args = ["mcp"]

   [mcp_servers.agent_swarm.env]
   PATH = "/Users/monologue/Documents/Swarm/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:..."
   PYTHONUNBUFFERED = "1"
   ```
2. **`/Applications/Codex.app` 应用包二进制自动探测**：
   哪怕你只安装了桌面版 `Codex.app` 而未在终端配置 `codex` 命令，`CodexAdapter` 也会自动探测 `/Applications/Codex.app/Contents/Resources/codex`（及 `MacOS/codex`、`~/Applications/Codex.app/...`）来驱动后台无头 Worker！
3. **双技能目录同步写入（`~/.agents/skills/` + `~/.codex/skills/`）**：
   自动将 `swarm/SKILL.md` 与 `swarm-worker/SKILL.md` 同时安装到 `~/.agents/skills/` 与 `~/.codex/skills/`（若加 `--scope project` 则同步写入项目下 `.agents/skills/` 与 `.codex/skills/`），无论新版 Codex App 还是旧版 Codex CLI 均原生识别 `/swarm`。（项目级提示词模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。）

配置完成后重启 `Codex.app` 或打开 `codex` CLI，直接输入：

```text
/swarm 使用 codex-claude-cross 预设战队重构认证模块，由 Codex 在独立 worktree 开发并由 Claude 独立验证，合并前先检查 diff。
```

> **其他主流 Agent 客户端一键安装**：
> ```bash
> ./bin/agent-swarm install claude --write   # Claude Code (.mcp.json + skills)
> ./bin/agent-swarm install cursor --write   # Cursor (.cursor/mcp.json + skills)
> ./bin/agent-swarm install generic          # 打印通用 MCP JSON 配置
> ```

---

### 2. 异构跨模型战队预设 (Heterogeneous Team Presets — `v0.2.0`)

同一个模型既写代码又自己审代码容易陷入思维盲区。`agent-swarm` 内置了开箱即用的异构战队预设，支持通过 CLI、MCP `swarm(action="preset", ...)` 或 Web 看板顶部 **Presets** 按钮一键启动：

```bash
# 查看所有内置战队预设
./bin/agent-swarm preset list

# 一键启动「Codex 独立 Worktree 主写 + Claude Code 独立交叉验收」异构战队！
./bin/agent-swarm preset apply codex-claude-cross \
  --task "实现带限流与单元测试的 Webhook 签名校验模块"

# 若本机仅安装了单一 CLI，也可随时覆盖驱动（例如全部使用 codex 或 mock）：
./bin/agent-swarm preset apply parallel-fullstack \
  --task "构建用户设置 API 与前端表单" \
  --author-driver codex --verifier-driver codex
```

| 预设名称 | 战队编制与工作区拓扑 | 适用场景 |
| :--- | :--- | :--- |
| `codex-claude-cross` | `implementer` (`codex`, `worktree`) + `verifier` (`claude`, `inherit`) | **跨模型交叉验证**：消除单一模型盲区，写出即由另一模型跑测试独立挑错 |
| `parallel-fullstack` | `backend` (`worktree`) + `frontend` (`worktree`) + `verifier` (`inherit`) + `#dev` 频道 | 前后端双分支并行开发、无文件冲突集成 |
| `review-council` | `arch-reviewer` (`codex`) + `security-reviewer` (`claude`) + `synthesizer` + `#review` 频道 | 架构合理性与安全漏洞双模型独立会诊并汇总报告 |

---

### 3. 纯 Shell CLI + Skill 模式（零 MCP 依赖）

在未开启 MCP 的终端或脚本 Agent 中，`agent-swarm` CLI 提供了与 MCP 工具 1:1 完全对等的能力：

```bash
# 初始化并启动后台 Runner 与实时 Web 看板
./bin/agent-swarm init --title "Parallel API & Tests"
./bin/agent-swarm up

# 创建专题频道并发布全局作战图 (Plan)
./bin/agent-swarm channel create api --topic "Payment API contract & schema"
./bin/agent-swarm plan --json-str '{
  "goal": {"title": "Build Payment API", "line": "Worktree author + independent QA"},
  "threads": [
    {"name": "Payment Core", "summary": "API routes in git worktree", "workers": ["payment"]},
    {"name": "Verification", "summary": "Unit & integration tests", "workers": ["verifier"]}
  ]
}'

# 派生验证者与 Worktree 开发者
./bin/agent-swarm add verifier --driver claude --channel api \
  --brief "负责 tests/。等待 @payment [done] 后审查 diff 并运行 unittest，失败则 @payment 修复，通过后汇报 @coordinator [done]。"

./bin/agent-swarm add payment --driver codex --workspace worktree --channel api \
  --brief "负责 payment/ 模块。在独立 worktree 中完成开发与 git commit，完成后发帖 @verifier [done]。"

# 阻塞等待 @coordinator 门铃唤醒（零轮询 Token 消耗）
./bin/agent-swarm wait --as coordinator --since 0 --timeout 600
./bin/agent-swarm read --as coordinator --since 0 --channel '*'
```

---

### 4. Worktree Git Diff 审查、实时日志追踪与安全合入 (`diff` / `logs` / `merge`)

`v0.2.0` 为每个后台 Worker 提供了全透明的代码变更与执行日志可观测性：

```bash
# 1. 实时追踪某个后台 Worker 的标准输出/错误日志流（排查卡慢或观察推理进度）
./bin/agent-swarm logs payment --lines 100
./bin/agent-swarm logs payment --follow

# 2. 在合并前审查 Worker 独立 Worktree 分支的提交记录、变更文件与 Unified Diff！
./bin/agent-swarm diff payment --stat-only
./bin/agent-swarm diff payment

# 3. 确认 Diff 无误后一键合并回主分支，随后清理 Worker 与临时 Worktree（切记：先 merge，后 kill！）
./bin/agent-swarm merge payment
./bin/agent-swarm kill payment
./bin/agent-swarm kill verifier

# 4. 全部任务结束，关闭后台守护进程
./bin/agent-swarm down
```

同样支持**分片批量派生 (`--task`)**、**同构副本 (`--n`)** 与 **限流热切模型 (`model`)**：

```bash
# 分片派生 migrator-1..3，发帖 @migrator 即可群组唤醒所有分片节点
./bin/agent-swarm add migrator --driver codex --workspace worktree \
  --task "迁移 auth 模块" --task "迁移 billing 模块" --task "迁移 webhook 模块" \
  --brief "遵循 #2 规范，提交 worktree 后通知 @verifier [done]。"

# 遇到 [quota] 429 限流告警时保留会话上下文无缝切模型
./bin/agent-swarm model migrator-2 o3
```

---

### 5. 多终端联机协作模式 (`agent-swarm join`)

打开多个终端窗口，让多个交互式运行的 Codex / Claude 会话与后台自动派生 Worker 同处一室实时对话：

```bash
# 终端 1：启动 Swarm 与终端实时监控流
./bin/agent-swarm init --title "Multi-Terminal Live Session"
./bin/agent-swarm up
./bin/agent-swarm watch

# 终端 2：以 @backend 身份启动并绑定交互式 Codex 会话
./bin/agent-swarm join backend --channel core -- codex

# 终端 3：以 @reviewer 身份接入交互式 Claude Code
./bin/agent-swarm join reviewer --channel core -- claude

# 终端 4（或 Codex.app / Web 看板）：向外部成员发帖派单
./bin/agent-swarm post --as coordinator --channel core "@backend @reviewer 请协同评审存储层事务边界。"
```

---

### 6. 实时 SSE Web 看板：Git Diff 审查器、一键 Merge 与实时日志抽屉 (`agent-swarm web`)

```bash
./bin/agent-swarm web
# 或固定端口前台运行：
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --foreground
```

浏览器打开看板地址即可获得全功能可视化作战室：
- **Worker Inspector 滑出式审查抽屉 (`v0.2.0`)**：点击任意成员卡片上的 **`Inspect`** 按钮：
  - **Live Logs 标签页**：暗色终端实时渲染 `.swarm/logs/<worker>.log`，支持开启 **Live Poll**（每 1.5 秒自动增量刷新流式输出）。
  - **Git Diff & Merge 标签页**：直观展示 `swarm/<worker>` 分支名、领先主分支 Commit 数、变更文件清单（`M` / `A` / `D`）与语法着色 Unified Diff（`+` 绿 / `-` 红 / `@@` 青）；支持 **1-Click `Merge Worktree`** 直接合入主仓库并自动在消息板记录审计日志，或点击 **`Request Revision`** 自动在底部输入框填好 `@<worker> Please revise: ` 打回重修！
- **Quick Presets 一键发车弹窗 (`v0.2.0`)**：点击顶部 **`Presets`** 按钮，选择异构战队模板、输入任务目标即可一键拉起整支队伍。
- **全局作战图（Plan & Threads）、多频道未读徽章与人工介入发送台**：`#seq` 引用标签点击高亮定位，`[done]` / `[error]` / `[quota]` / `[stall]` 状态醒目提示，底部随时以 `human` 或 `coordinator` 身份发帖 `@worker` 介入指挥。

---

### 7. Stall 停滞看门狗、超长消息归档与自定义驱动 (`SWARM_CUSTOM_CMD`)

- **Stall 停滞看门狗 (`SWARM_STALL_TIMEOUT`)**：
  设置环境变量 `export SWARM_STALL_TIMEOUT=180`（或在启动 `SwarmRunner` 时传入 `stall_timeout`）。当所有非 `killed` 成员均处于空闲 `waiting` 状态超过阈值、且协调者尚未宣布最终 `[done]` 时，`monitor` 会自动向 `#main` 投递单次去重的 `@coordinator [stall] ...` 提醒，防止漏写 `@mention` 导致整支队伍静默停摆。
- **超长消息自动落盘归档 (`.swarm/artifacts/`)**：
  当某条消息超过 `8000` 字符（例如粘贴了长篇堆栈或完整评审报告）时，`SwarmStore` 会**先从完整原文解析所有 `@mentions`（确保文末门铃绝不丢失）**，再将全文保存至 `.swarm/artifacts/msg_<sender>_<ts>.md`，消息板内仅保留前 2500 字 + 归档文件绝对路径 + 末尾 1000 字，彻底杜绝上下文爆炸。
- **接入任意自定义 Agent (`--driver command` + `SWARM_CUSTOM_CMD`)**：
  ```bash
  export SWARM_CUSTOM_CMD="/usr/bin/python3 /path/to/my_agent.py"
  ./bin/agent-swarm add local-bot --driver command --brief "分析架构并回传结论。"
  ```
  `CommandAdapter` 通过 `stdin` 传入组装好的回合 Prompt，并注入 `SWARM_DB`、`SWARM_AGENT_NAME`、`SWARM_ROLE=worker`、`SWARM_UNREAD_JSON`；若脚本未主动调用 `agent-swarm post` 但在 `stdout` 输出了结果，`SwarmRunner` 会自动代发到消息板兜底。

#### 环境变量速查表

| 环境变量 | 作用与默认值 |
| :--- | :--- |
| `SWARM_DB` | SQLite 消息板数据库路径（默认 `<repo>/.swarm/swarm.db`） |
| `SWARM_AGENT_NAME` | 当前会话 Agent 身份标识（默认 `coordinator`） |
| `SWARM_DEFAULT_DRIVER` | `add` 未指定 `--driver` 时的默认驱动（默认 `codex`） |
| `SWARM_STALL_TIMEOUT` | 停滞看门狗触发秒数（默认 `0` 关闭，如设 `120` 则空闲 120s 自动告警） |
| `SWARM_CODEX_CMD` | 自定义 Codex 可执行命令（未设置时自动搜索 GUI 安全 `PATH` 与 `/Applications/Codex.app`） |
| `SWARM_CLAUDE_CMD` | 自定义 Claude Code 可执行命令（默认 `claude`） |
| `SWARM_GEMINI_CMD` | 自定义 Gemini CLI 可执行命令（默认 `gemini`） |
| `SWARM_CUSTOM_CMD` | `--driver command` 自定义脚本命令（也可按成员传 `--model "cmd:<command>"`） |

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.2.0)
│   ├── protocol.py                 # 数据模型、@mention 解析器与路径规范
│   ├── store.py                    # SQLite WAL 消息板、超长消息归档 (.swarm/artifacts/) 与停滞检测
│   ├── workspaces.py               # Git Worktree / Clone 隔离、inspect_workspace Diff 审查与合并
│   ├── adapters.py                 # GUI 安全 PATH、Codex.app 自动探测、实时日志流与五大驱动适配器
│   ├── runner.py                   # 后台线程池调度器、read_worker_log 与 Stall 看门狗守护进程
│   ├── tools.py                    # MCP/CLI 统一工具处理器与异构战队预设 (PRESETS)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器
│   ├── cli.py                      # 全功能 CLI (含 diff/logs/preset 与 Codex App 双目录安装器)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/members/diff|logs|merge, /api/presets)
│   └── web_static/                 # 单页实时看板 (含 Worker Inspector 抽屉与 Presets 启动器)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 preset / diff / logs 双模对照）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含端到端实时演示（含日志可观测性展示）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
