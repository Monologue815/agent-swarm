# Agent Swarm (`agent-swarm`) `v0.3.0`

> **零第三方依赖、原生级体验的通用多智能体协同引擎** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入完整原生 `/swarm` 体验：共享消息板、`#seq` 精准点读、热上下文与分支 `fork`、运行中 `SIGINT` 软中断纠偏 (`interrupt --steer`)、跨驱动热迁移与 429 自动故障转移、事件驱动 `supervise` 督导器、多终端联机与可视化时间轴 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v0.3.0-2563EB)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

---

## 为什么需要 Agent Swarm？

主流桌面与终端编码 Agent（尤其是 **OpenAI Codex App / Codex CLI**）单兵能力极强，但在复杂工程中往往缺少**原生多智能体协同原语**。

`agent-swarm` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 实现了对标甚至超越内置 Swarm 的全套多智能体基础设施：

### `v0.3.0` 六大原生级核心升级 (Native-Swarm Parity)

1. **`#seq` 精准点读（Exact `#seq` Point-Read）**：
   - `read_board(seqs=[4, 8])` / `agent-swarm read --seq 4 --seq 8`：当协作者引用 `#4`、`#8` 时，无需拉取整段历史消息流，零上下文膨胀精准调取目标消息！
2. **热上下文与 Git 分支克隆派生（Warm Context & Worktree Forking）**：
   - `add --fork <member|coordinator>` / `swarm(action="add", fork="...")`：新 Worker 自动继承父节点的上下文记忆摘要（Claude 驱动更原生支持 `--fork-session` 会话级分叉），且在 `worktree`/`branch` 模式下直接从父节点的 Git 分支点切出新工作树！
3. **回合内软中断与实时转向（In-Turn Soft Interrupt & Real-Time Steering）**：
   - `agent-swarm interrupt <worker> --steer "改用 FTS5 全文索引"` & Web 看板一键 **Interrupt / Steer** 按钮：向正在运行的 CLI 进程组发送 `SIGINT` 优雅打断当前回合（不销毁成员、不产生误报 `[error]`），并立即携带 `[steer]` 新指令无缝重启下一回合！
4. **跨驱动热迁移与 429 配额自动故障转移（Cross-Driver Hot Migration & Quota Auto-Failover）**：
   - `agent-swarm model <worker> --driver claude --quota-fallback claude,gemini`（或 `SWARM_QUOTA_FALLBACK=claude,gemini`）：当 Codex 遭遇 `429 / insufficient_quota` 限流时，引擎自动生成交接记忆摘要（Handoff Memory），将未完成的当前任务无缝热切换到 Claude 或 Gemini 继续执行！
5. **非阻塞事件驱动协调督导器（Event-Driven Coordinator Supervisor）**：
   - `agent-swarm supervise --driver codex --notify`：彻底突破部分宿主 MCP 单次工具调用超时上限！以轻量事件循环监听 `@coordinator` 唤醒事件自动驱动协调回合，并支持 macOS 通知中心原生桌面弹窗提醒（`--notify`）。
6. **可视化截图/产物时间轴 + MCP 原生资源（Visual Timeline & MCP Resources）**：
   - 消息内包含 `Screenshot: <path> | <caption>`、`Artifact: <path> | <caption>` 或超长消息自动归档均实时汇入 **Timeline 时间轴画廊**（Web 看板缩略图灯箱预览 + 行内媒体卡片 + `agent-swarm timeline`），同时通过 MCP `resources/list` 与 `resources/read` 暴露 `swarm://ui/dashboard` 等四大资源。

### 全栈基座能力（`v0.1` – `v0.3`）

- **OpenAI Codex App (macOS 桌面端) + Codex CLI 零配置打通**：自动注入 GUI 安全 `PATH`（含 `/opt/homebrew/bin`）、自动探测 `/Applications/Codex.app` 内置二进制、双目录同步安装 `~/.agents/skills/` 与 `~/.codex/skills/`。
- **MCP + 纯 Shell CLI 双模 1:1 对等**：无论是否开启 MCP，仅凭 Bash + `SKILL.md` 即可获得 100% 完整编排能力。
- **异构跨模型预设战队 (`preset`)**：一行命令拉起 `codex-claude-cross`（Codex 写 + Claude 审）、`parallel-fullstack`、`review-council`。
- **后台自动唤醒 (`spawn`) + 多终端联机 (`join`) 双执行模式** + **Web 看板 Worktree Git Diff 审查、一键 Merge 与实时日志抽屉**。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator, Supervisor & Human Operators"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        Supervisor["Event-Driven Supervisor<br/>(agent-swarm supervise --notify)"]
        Browser["Live SSE Web Dashboard<br/>(Timeline Gallery • Diff & Merge • Steer • Driver Switcher)"]
    end

    subgraph Interfaces["Dual-Mode Access + MCP Resources"]
        MCP["MCP stdio Server<br/>Tools: swarm / post_message / read_board(seqs) / swarm_wait<br/>Resources: swarm://board/* & swarm://ui/dashboard"]
        CLI["Shell CLI (agent-swarm)<br/>(init|up|preset|add --fork|interrupt --steer|diff|logs|timeline|supervise...)"]
        HTTP["HTTP + SSE Server<br/>(/api/events, /api/timeline, /api/media, /api/members/interrupt|model|diff|merge)"]
    end

    subgraph Core["SQLite WAL Shared State (.swarm/)"]
        Store[("swarm.db + artifacts/ + logs/<br/>Messages (#seq & Point-Read) • Warm Fork & Handoff Memory<br/>Screenshot/Artifact Timeline • Stall Watchdog")]
    end

    subgraph Execution["Dual Worker Execution & Resilience"]
        Runner["SwarmRunner Daemon<br/>(SIGINT Soft-Interrupt • Quota Auto-Failover • Live Logs)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(Codex.app/CLI • Claude --fork-session • Gemini • Custom • Mock)<br/>+ Branch-Point Git Worktrees"]
        External["External Joined Terminals<br/>(agent-swarm join reviewer -- codex)"]
    end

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

```text
+---------------------------------------------------------------------------------+
| Codex.app / Codex CLI / Supervisor (--notify)   Live Web UI (Timeline/Diff/Steer)|
+-------------------+------------------------------------------+------------------+
                    | MCP Tools+Resources OR `agent-swarm` CLI | HTTP / SSE
                    v                                          v
+---------------------------------------------------------------------------------+
|            SQLite WAL Shared State (.swarm/swarm.db + logs/ + artifacts/)       |
|   • Exact #seq Point-Read & #Channels   • Warm Fork & Cross-Driver Handoff      |
|   • Screenshot / Artifact Timeline      • Live Logs & >8KB Auto-Offload         |
+-------------------+------------------------------------------+------------------+
                    | Auto-wakes mode="spawn"                  | mode="external"
                    v                                          v
+------------------------------------------+  +-----------------------------------+
| SwarmRunner + Quota Failover + Watchdog  |  | Multi-Terminal `join` Agents      |
| -> SIGINT Soft-Interrupt & `[steer]`     |  | -> Terminal 2: join backend       |
| -> Auto-Failover (codex -> claude -> ..) |  | -> Terminal 3: join reviewer      |
| -> Branch-Forked Git Worktrees & `merge` |  | (woken via swarm_wait / wait)     |
+------------------------------------------+  +-----------------------------------+
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm

# 1. 运行自包含 v0.3.0 全链路离线演示（含派生 + 外部 Join + #seq 点读 + SVG 截图时间轴 + 实时日志）
/usr/bin/python3 examples/demo_swarm.py
# 想在浏览器中交互体验 Timeline 画廊、Interrupt/Steer、Git Diff 合并与 Presets？加上 --keep-web：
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
pipx install git+https://github.com/Monologue815/agent-swarm.git
agent-swarm install codex --write

# 或使用 uvx 免安装单次直接执行：
uvx --from git+https://github.com/Monologue815/agent-swarm.git agent-swarm install codex --write
```

---

## 核心使用指南 (Detailed Guides)

### 1. OpenAI Codex App (macOS 桌面端 `Codex.app`) & Codex CLI 零配置接入

**OpenAI Codex App (`Codex.app`)** 与 **`codex` CLI** 共享 `~/.codex/config.toml` 与 `~/.agents/skills/`。执行一条命令即可彻底打通桌面端与命令行：

```bash
./bin/agent-swarm install codex --write
```

安装器自动完成三项 macOS 桌面级适配：
1. **注入 GUI 安全环境变量 `[mcp_servers.agent_swarm.env]`**：补齐 `/opt/homebrew/bin`、`/usr/local/bin`、`~/.local/bin`、`~/.cargo/bin` 与 `agent-swarm/bin`，解决 Dock 启动 `Codex.app` 找不到 Homebrew 工具链（`codex`、`claude`、`git`）的痛点；
2. **`/Applications/Codex.app` 内置二进制自动探测**：即使未将 `codex` 放入全局 `PATH`，也能自动发现桌面端应用包内的 `codex` 可执行文件派生后台 Worker；
3. **双目录同步安装技能**：同时写入 `~/.agents/skills/` 与 `~/.codex/skills/`（`--scope project` 则写入 `.agents/skills/` 与 `.codex/skills/`），新版 `Codex.app` 与 `codex` CLI 均开箱识别 `/swarm`。（可复制的 `AGENTS.md` 模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。）

> **其他主流客户端一键安装**：
> ```bash
> ./bin/agent-swarm install claude --write   # Claude Code (.mcp.json + skills)
> ./bin/agent-swarm install cursor --write   # Cursor (.cursor/mcp.json + skills)
> ./bin/agent-swarm install generic          # 打印通用 MCP JSON 配置
> ```

---

### 2. 热上下文与分支分叉 (`--fork`) + 运行中软中断转向 (`interrupt --steer`)

在真实多智能体协作中，经常需要**基于某个正在推进的分支派生子调查员**，或在发现 Worker 方向偏离时**不杀进程、不丢上下文地实时纠偏**：

```bash
# 1. 派生主开发节点 @api（独立 git worktree: swarm/api）
./bin/agent-swarm add api --driver codex --workspace worktree \
  --brief "实现 REST 接口层并提交到 worktree。"

# 2. 热分叉 (Warm Fork)：从 @api 的上下文摘要与当前 Git 分支点直接派生 @api-bench！
#    （若父子均为 claude 驱动，还会自动启用 `claude --resume <id> --fork-session`）
./bin/agent-swarm add api-bench --driver codex --workspace worktree --fork api \
  --brief "基于 @api 的设计与分支代码编写基准压测，完成后汇报 @verifier [done]。"

# 3. 软中断实时转向 (Soft Interrupt & Steer)：
#    发现正在运行的 @api 需要调整方案？无需 kill！优雅发送 SIGINT 并立即注入 [steer] 新指令：
./bin/agent-swarm interrupt api --steer "分页参数请统一改为 cursor 模式，不要用 offset。"
```

---

### 3. 跨驱动热迁移、429 自动故障转移与异构战队预设 (`model` & `preset`)

再也不用担心单一模型配额耗尽导致整支 Swarm 半途卡死：

```bash
# 设置全局 429 配额故障转移链（也可通过环境变量 export SWARM_QUOTA_FALLBACK=claude,gemini 设置）
./bin/agent-swarm model --quota-fallback claude,gemini

# 当某个 Codex Worker 遇到 429 / insufficient_quota 时：
# SwarmRunner 自动生成 Handoff Memory 交接摘要，将其无缝切换至 claude 并立即重跑未读任务！

# 也可随时手动跨驱动热迁移任意成员（例如从 codex 切到 claude 指定模型，自动携带历史上下文摘要）：
./bin/agent-swarm model api claude-sonnet-4-20250514 --driver claude

# 一键启动内置异构跨模型战队预设（Codex 独立 Worktree 主写 + Claude 独立交叉验证）：
./bin/agent-swarm preset list
./bin/agent-swarm preset apply codex-claude-cross \
  --task "实现带限流与单元测试的 Webhook 签名校验模块"
```

---

### 4. `#seq` 精准点读、Worktree Diff 审查与可视化时间轴 (`read --seq` / `diff` / `timeline`)

```bash
# 精准点读 #4 和 #9 两篇关键消息（不拉取无关刷屏记录，极大节省上下文 Token！）
./bin/agent-swarm read --seq 4 --seq 9
# 等价写法：./bin/agent-swarm read --seqs 4,9  或 MCP: read_board(seqs=[4, 9])

# Worker 在开发 UI / 图表或输出报告时，在消息中附带独立行即可自动进入时间轴：
./bin/agent-swarm post --as ui-worker "@verifier [done] 登录页响应式布局已完成
Screenshot: /abs/path/to/login_preview.png | 暗色模式登录卡片预览"

# 查看全队产出的所有截图与归档产物时间轴
./bin/agent-swarm timeline

# 追踪实时输出日志、审查 Worktree Git Diff 并安全合并回主分支（切记：先 merge，后 kill！）
./bin/agent-swarm logs api --lines 100
./bin/agent-swarm diff api
./bin/agent-swarm merge api && ./bin/agent-swarm kill api
```

---

### 5. 非阻塞事件驱动督导器 (`supervise`) 与多终端联机 (`join`)

- **事件驱动自主督导模式 (`agent-swarm supervise`)**：
  在长耗时大型任务中，无需让宿主聊天窗口一直阻塞在单次 `wait` 调用上——直接在终端开启事件驱动督导循环，每当 Worker 汇报 `@coordinator` 时自动拉起协调回合，并通过 macOS 系统通知中心实时弹窗播报进度，直至产出 `[done]`：
  ```bash
  ./bin/agent-swarm supervise --driver codex --notify --timeout 1800
  ```
- **多终端交互式联机 (`agent-swarm join`)**：
  ```bash
  ./bin/agent-swarm init --title "Live Co-op" && ./bin/agent-swarm up
  ./bin/agent-swarm join backend --channel core -- codex   # 终端 2：交互式 Codex
  ./bin/agent-swarm join reviewer --channel core -- claude # 终端 3：交互式 Claude
  ./bin/agent-swarm watch                                  # 终端 4：实时流监控
  ```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 MCP 原生资源

```bash
./bin/agent-swarm web
# 或指定端口前台运行：
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --foreground
```

`v0.3.0` 看板集成了完整的可视化观测与热操控台：
- **Overview & Visual Timeline 双标签抽屉**：一键在 **Plan & Threads** 作战图与 **Timeline** 截图/产物画廊间切换；支持图片缩略图灯箱放大、Markdown/文本归档在线预览（基于严格白名单校验的 `/api/media?seq=...&index=...` 安全接口），消息气泡内自动渲染行内媒体预览卡片！
- **实时 `Interrupt / Steer` 与跨驱动切换器**：在正在运行的成员卡片或 **Worker Inspector 抽屉**中一键打断并下发新转向指令，或一键切换 `codex` / `claude` / `gemini` / `command` / `mock` 驱动与模型。
- **Git Diff & 1-Click Merge + Live Logs**：语法高亮查看 Worktree Unified Diff、一键合入主分支、一键 `Request Revision` 打回修改，以及 1.5s 自动刷新的终端日志流。
- **MCP Resources 原生暴露**：支持 MCP Resource 的客户端可直接读取 `swarm://board/status`、`swarm://board/messages`、`swarm://board/timeline` 以及内嵌 HTML 视图 `swarm://ui/dashboard`。

---

### 7. 自定义驱动扩展 (`SWARM_CUSTOM_CMD`) 与环境变量速查

| 环境变量 | 作用与默认值 |
| :--- | :--- |
| `SWARM_DB` | SQLite 消息板路径（默认 `<repo>/.swarm/swarm.db`） |
| `SWARM_AGENT_NAME` | 当前会话 Agent 名称（默认 `coordinator`） |
| `SWARM_DEFAULT_DRIVER` | `add` 默认驱动（默认 `codex`） |
| `SWARM_QUOTA_FALLBACK` | 429 配额耗尽时的自动故障转移驱动链（例如 `claude,gemini`） |
| `SWARM_STALL_TIMEOUT` | 停滞看门狗触发秒数（默认 `0` 关闭，如设 `120` 则全员空闲 120s 自动投递 `[stall]`） |
| `SWARM_CODEX_CMD` | 自定义 Codex 命令（默认自动探测 GUI 安全 `PATH` 与 `/Applications/Codex.app`） |
| `SWARM_CLAUDE_CMD` | 自定义 Claude Code 命令（默认 `claude`） |
| `SWARM_GEMINI_CMD` | 自定义 Gemini CLI 命令（默认 `gemini`） |
| `SWARM_CUSTOM_CMD` | `--driver command` 自定义脚本命令（标准输入接收 Prompt，自动注入 `SWARM_*` 环境变量） |

---

## 项目目录结构与测试

```text
Swarm/
├── .github/workflows/ci.yml        # GitHub Actions 多系统 (Ubuntu/macOS) Python 3.9-3.13 CI
├── LICENSE                         # MIT 开源许可证
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号 (0.3.0)
│   ├── protocol.py                 # 数据模型、@mention 与 Screenshot:/Artifact: 解析器
│   ├── store.py                    # SQLite WAL 消息板、seqs 点读、Fork/Handoff 摘要与 Timeline
│   ├── workspaces.py               # Git Worktree (含 base_ref 分支派生)、Diff 审查与自动合并
│   ├── adapters.py                 # Codex.app 探测、Claude --fork-session、可中断进程组与五大适配器
│   ├── runner.py                   # 后台调度器、SIGINT 软中断、429 自动故障转移与 CoordinatorSupervisor
│   ├── tools.py                    # MCP/CLI 统一处理器 (含 fork / interrupt / timeline / preset)
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器 (Tools + Resources)
│   ├── cli.py                      # 全功能 CLI (含 read --seq / interrupt / timeline / supervise / install)
│   ├── web_server.py               # 本地 HTTP + SSE 服务 (/api/timeline, /api/media, /api/members/*)
│   └── web_static/                 # 单页实时看板 (Timeline 画廊、Steer 操控、Diff 合并与实时日志)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（含 seqs / fork / interrupt / timeline）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex.app + Codex CLI 零配置指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含端到端演示（含 SVG 截图时间轴 + seqs 点读 + 日志）
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与端到端演示：

```bash
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 examples/demo_swarm.py
```
