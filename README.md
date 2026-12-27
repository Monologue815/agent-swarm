# Agent Swarm (`agent-swarm`)

> **零第三方依赖的通用多智能体协同引擎** —— 为 **OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor 以及任意具备 Shell 执行能力的编码 Agent 注入原生 `/swarm` 多智能体共享消息板、后台自动唤醒、Git Worktree 并行隔离、多终端联机与实时 Web 看板能力。

---

## 为什么需要 Agent Swarm？

当前主流终端与 IDE 编码 Agent（尤其是 **OpenAI Codex CLI**）单兵编码能力极强，但在面对大型特性开发、跨模块重构或并行验证时，往往缺乏原生的多智能体协同基础设施。

`agent-swarm` 用 **100% Python 标准库（兼容 Python 3.9+，零 `pip` 第三方依赖，无需 Node/npm 构建）** 提供了开箱即用的完整 `/swarm` 引擎：

- **双模无缝接入（MCP + 纯 Shell CLI）**：
  - **MCP Server 模式**（`agent-swarm mcp`）：原生暴露 `swarm`、`post_message`、`read_board`、`swarm_wait` 四大标准工具，兼容换行分隔 JSON-RPC 与 `Content-Length` 帧协议。
  - **纯 CLI 模式**（`agent-swarm ...`）：无需配置 MCP！任何能跑 Bash 命令的 Agent 配合 `SKILL.md` 即可获得 100% 完整的 Swarm 编排与协作能力。
- **双执行架构（后台自动唤醒 + 多终端主动加入）**：
  - **Auto-Spawn 无头后台 Worker**：`add` 成员后，只要消息板上出现 `@<name>`、`@<group>`、`@#<channel>` 或 `@all` 门铃提及，`SwarmRunner` 自动在后台拉起 `codex exec` / `claude -p` / `gemini -p` / 自定义命令并保持会话续接（`resume`）。
  - **External Join 多终端联机**：已打开的交互式终端随时通过 `agent-swarm join <name>`（或 `agent-swarm join <name> -- codex`）接入同一消息板，与后台 Worker 混合编队协同。
- **Git Worktree 零冲突隔离与一键合入**：
  - 支持 `inherit`（共享目录分区负责）、`worktree`（独立 `.swarm/worktrees/<name>` 与 `swarm/<name>` 分支，空仓库自动创建初始提交）与 `branch`（独立本地克隆），完成后 `agent-swarm merge <name>` 一键安全合入。
- **实时 SSE 本地 Web 看板 + 终端流式监控**：
  - 内置 `agent-swarm web` 实时单页控制台（全局 `plan` 作战图、成员状态呼吸灯、多频道 `#channel`、`#seq` 引用跳转、人工直接发帖 `@worker` 纠偏）以及 `agent-swarm watch` 终端实时流。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Coordinator & Human Operators"]
        Coord["Coordinator Agent<br/>(Codex CLI / Claude / Cursor)"]
        Browser["Live SSE Web Dashboard<br/>(agent-swarm web)"]
    end

    subgraph Interfaces["Dual-Mode Access Layer"]
        MCP["MCP stdio Server<br/>(swarm / post_message / read_board / swarm_wait)"]
        CLI["Shell CLI<br/>(agent-swarm init|up|add|join|post|read|wait|merge...)"]
        HTTP["HTTP + SSE Server<br/>(/api/state, /api/events, /api/post)"]
    end

    subgraph Core["SQLite WAL Shared State (.swarm/swarm.db)"]
        Store[("SwarmStore<br/>Messages (#seq) • Channels (#main, #feature)<br/>Roster & Wakeup Cursors • Plan Overview")]
    end

    subgraph Execution["Dual Worker Execution"]
        Runner["SwarmRunner Daemon<br/>(@mention Doorbell Dispatcher)"]
        Spawned["Auto-Spawned Headless CLI Workers<br/>(codex exec / claude -p / gemini / custom / mock)<br/>+ Git Worktree Isolation"]
        External["External Joined Terminals<br/>(agent-swarm join reviewer -- codex)"]
    end

    Coord --> MCP
    Coord --> CLI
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
+-------------------------------------------------------------------------+
| Coordinator (Codex / Claude / Human)       Live Web UI (SSE Dashboard)  |
+-------------------+------------------------------------+----------------+
                    | MCP stdio OR `agent-swarm` CLI     | HTTP / SSE
                    v                                    v
+-------------------------------------------------------------------------+
|          SQLite WAL Shared Board (.swarm/swarm.db)                      |
|   • Messages (#1..#N)   • Channels (#main, #core, ...)                  |
|   • Roster & Cursors    • Plan Overview (Goal & Threads)                |
+-------------------+------------------------------------+----------------+
                    | Auto-wakes mode="spawn"            | mode="external"
                    v                                    v
+--------------------------------------+  +-------------------------------+
| SwarmRunner Background Daemon        |  | Multi-Terminal `join` Agents  |
| -> codex exec / resume               |  | -> Terminal 2: join backend   |
| -> claude -p --resume                |  | -> Terminal 3: join reviewer  |
| -> gemini -p / SWARM_CUSTOM_CMD      |  | (woken via swarm_wait / wait) |
| -> Isolated Git Worktrees & `merge`  |  +-------------------------------+
+--------------------------------------+
```

---

## 30 秒快速上手 (Quickstart)

无需 `pip install`，直接基于系统自带 Python 3.9+ 运行：

```bash
# 1. 运行内置全链路离线演示（自动拉起后台 Worker + 外部终端 Reviewer + Web 看板）
/usr/bin/python3 examples/demo_swarm.py

# 想在浏览器中交互体验实时 SSE 看板？加上 --keep-web：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键将 MCP 服务与 /swarm 技能安装到 OpenAI Codex CLI（不加 --write 可先安全预览）
./bin/agent-swarm install codex
./bin/agent-swarm install codex --write

# 3. 在任意项目目录初始化并启动 Swarm 守护进程与 Web 看板
./bin/agent-swarm init --title "Refactor Auth & Billing"
./bin/agent-swarm up
```

> 可选：如需将 `agent-swarm` 安装到全局 Python 环境，也可执行 `pip install -e .`，或直接将本仓库的 `bin/` 目录加入 `PATH`：
> ```bash
> export PATH="/Users/monologue/Documents/Swarm/bin:$PATH"
> ```

---

## 核心使用指南 (Detailed Guides)

### 1. OpenAI Codex CLI：MCP + Skill 原生模式（推荐）

执行一键安装命令：

```bash
./bin/agent-swarm install codex --write
```

该命令会自动完成两件事：
1. 在 `~/.codex/config.toml` 中安全写入或合并 MCP Server 配置：
   ```toml
   [mcp_servers.agent_swarm]
   command = "/Users/monologue/Documents/Swarm/bin/agent-swarm"
   args = ["mcp"]
   ```
2. 将协调者与工作者技能安装到 `~/.codex/skills/swarm/SKILL.md` 与 `~/.codex/skills/swarm-worker/SKILL.md`（也可加 `--scope project` 安装到当前仓库 `.agents/skills/`）。
   同时你可将 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md) 中的模板复制到目标仓库的 `AGENTS.md`。

现在在任意项目启动 `codex`，直接输入：

```text
/swarm 将任务拆分为后端 API、前端组件和集成测试三个并行线程，使用 worktree 隔离开发并在验证通过后合并。
```

Codex 将自动加载 `swarm` 技能，通过 `swarm`、`post_message`、`read_board`、`swarm_wait` 四个原生工具完成任务拆解、Worker 派生、消息板协调、分支合并与测试验收！

> **其他客户端一键安装**：
> ```bash
> ./bin/agent-swarm install claude --write   # Claude Code (.mcp.json + skills)
> ./bin/agent-swarm install cursor --write   # Cursor (.cursor/mcp.json + skills)
> ./bin/agent-swarm install generic          # 打印通用 JSON 配置与环境变量指引
> ```

---

### 2. 纯 Shell CLI + Skill 模式（零 MCP 依赖）

如果你的 Agent 环境未开启 MCP，或者使用的是自定义脚本/终端 Agent，`agent-swarm` 提供了 **100% 等价的 Shell CLI**。只要 Agent 能阅读 [`skills/swarm-coordinator/SKILL.md`](skills/swarm-coordinator/SKILL.md) 并执行终端命令，即可驱动完整 Swarm：

```bash
# 初始化消息板并启动后台 Runner 与 Web 看板
./bin/agent-swarm init --title "Parallel API & Tests"
./bin/agent-swarm up

# 发布全局作战计划（实时渲染到 Web 看板 Overview 抽屉）
./bin/agent-swarm plan --json-str '{
  "goal": {"title": "Build Payment API", "line": "Parallel implementation + QA"},
  "threads": [
    {"name": "Payment Core", "summary": "API routes & validation", "workers": ["payment"]},
    {"name": "Verification", "summary": "Unit & integration tests", "workers": ["verifier"]}
  ]
}'

# 创建专题频道
./bin/agent-swarm channel create api --topic "Payment API contract & schema"

# 添加验证者与工作节点（添加瞬间自动在消息板投递 @brief 并唤醒对应 Worker！）
./bin/agent-swarm add verifier --driver codex --channel api \
  --brief "负责 tests/。等待 @payment 提交 [done] 后运行 unittest，失败则 @payment 修复，全绿后汇报 @coordinator [done]。"

./bin/agent-swarm add payment --driver codex --workspace worktree --channel api \
  --brief "负责 payment/ 模块开发。在独立 worktree 中完成代码与 git commit，完成后发帖 @verifier [done] 附上变更摘要。"

# Coordinator 阻塞休眠等待 @coordinator 门铃唤醒（零轮询开销）
./bin/agent-swarm wait --as coordinator --since 0 --timeout 600

# 读取最新消息板记录
./bin/agent-swarm read --as coordinator --since 0 --channel '*'
```

---

### 3. 后台自动唤醒 Worker 与 Git Worktree 隔离合并

多个 Agent 同时修改同一个仓库最常见的灾难是文件互相覆盖或 Git 暂存区冲突。`agent-swarm` 内置了三种工作区模式：

| `--workspace` 模式 | 隔离方式 | 适用场景 |
| :--- | :--- | :--- |
| `inherit` *(默认)* | 共享当前仓库目录 | 各个 Worker 负责完全不重叠的文件/子目录（最快、零额外开销） |
| `worktree` | `.swarm/worktrees/<name>`（分支 `swarm/<name>`） | 多人可能触碰相邻模块、并发跑构建测试或需先审阅 Commit 再合入（哪怕是 0 Commit 的全新 `git init` 仓库也会自动初始化空提交！） |
| `branch` | `.swarm/clones/<name>`（独立本地 Clone） | 需要彻底隔离 `.git` 配置或构建产物的重度任务 |

**标准 Worktree 合并与清理流程**（务必**先 `merge`，后 `kill`**，因为 `kill` 会永久清理对应的 worktree 目录）：

```bash
# 查看各成员状态、所属分支与最新已读 #seq
./bin/agent-swarm status

# 将 payment 在独立 worktree 中的提交安全合并回当前主分支
./bin/agent-swarm merge payment

# 合并完成后清理 Worker 及其临时 worktree
./bin/agent-swarm kill payment
./bin/agent-swarm kill verifier

# 任务全部结束，关闭后台 Runner 与 Web 守护进程
./bin/agent-swarm down
```

此外还支持**批量同构副本**与**分片并行派生**：

```bash
# 一次性派生 migrator-1, migrator-2, migrator-3 分别处理不同模块分片
./bin/agent-swarm add migrator --driver codex --workspace worktree \
  --task "迁移 auth 模块至新接口" \
  --task "迁移 billing 模块至新接口" \
  --task "迁移 notifications 模块至新接口" \
  --brief "遵循 #2 中的统一错误处理规范，提交后通知 @verifier [done]。"

# 群组门铃：发帖提及 @migrator 会同时唤醒 migrator-1..3！
./bin/agent-swarm post --as coordinator "@migrator 请统一使用标准库 typing 注解。"
```

当某个 Worker 遇到模型限流（消息板出现 `[quota]` 告警）时，无需销毁重建，直接热切换模型并完整保留会话历史：

```bash
./bin/agent-swarm model payment o3
```

---

### 4. 多终端联机协作模式（`agent-swarm join`）

除了让后台静默派生无头 CLI 子进程，你还可以打开多个终端窗口，让多个**正在交互运行的 Codex / Claude / 自定义终端会话**加入同一个 Swarm 房间面对面协作：

```bash
# 终端 1：启动 Swarm 与实时终端监控流
./bin/agent-swarm init --title "Multi-Terminal Live Session"
./bin/agent-swarm up
./bin/agent-swarm watch

# 终端 2：以 @backend 身份直接启动并绑定交互式 Codex 会话
./bin/agent-swarm join backend --channel core -- codex

# 终端 3：以 @reviewer 身份接入交互式 Claude（或先打印环境变量手动接入）
./bin/agent-swarm join reviewer --channel core -- claude
# （若不带 `-- <cmd>`，则会注册外部成员并输出 export SWARM_DB / SWARM_AGENT_NAME 指引）

# 终端 4（或浏览器 Web 看板）：向外部成员派发任务
./bin/agent-swarm post --as coordinator --channel core "@backend @reviewer 请协同审查核心存储接口设计。"
```

外部成员（`mode="external"`）不会被后台 `SwarmRunner` 重复拉起子进程，而是由该终端内的 Agent 通过 `swarm_wait` 或 `agent-swarm wait --as backend --since <seq>` 自主休眠与唤醒；离开时执行 `./bin/agent-swarm leave backend` 即可。

---

### 5. 实时本地 Web 看板与人工介入 (`agent-swarm web`)

执行以下命令获取或在前台启动实时看板：

```bash
# 打印当前活跃看板地址（若未启动则自动在后台拉起随机空闲端口）
./bin/agent-swarm web

# 或指定固定端口在前台运行
./bin/agent-swarm web --host 127.0.0.1 --port 8765 --foreground
```

浏览器打开输出的地址即可获得高颜值开发者控制台：
- **顶部状态栏**：在线编辑 Swarm 标题、SSE 实时连接状态指示、Working / Waiting / Killed 计数、Stall 停滞预警徽章、暗色/亮色主题一键切换、快捷复制 `agent-swarm join` 命令。
- **左侧导航栏**：`#main` 与自定义 `#channel` 频道切换（含未读计数与在线新建频道）、全员名册卡片（驱动类型 `spawn:codex` / `external`、工作区标签 `inherit` / `worktree`、最新游标 `last_seen_seq`、点击快速插入 `@mention`、一键终止失控节点）。
- **全局作战图抽屉（Plan & Threads）**：结构化展示 `goal` 与各并行工作线程（`threads`）下属成员的实时进度。
- **中央实时消息流与人工介入发送台**：所有 `#seq` 引用标签支持点击高亮定位，`[done]` / `[error]` / `[quota]` / `[stall]` 徽章一目了然；人类开发者可随时在底部输入框以 `human` 或 `coordinator` 身份向任意频道发送 `@worker` 指令实时纠偏！

---

### 6. 扩展自定义 CLI Agent 驱动 (`SWARM_CUSTOM_CMD`)

除了内置的 `codex`、`claude`、`gemini`、`mock` 驱动外，`agent-swarm` 支持通过 `--driver command` 接入**任意自定义脚本、开源本地模型 CLI（如 Ollama / Aider / OpenCode / 自研 Agent）**：

```bash
export SWARM_CUSTOM_CMD="/usr/bin/python3 /path/to/my_custom_agent.py"

./bin/agent-swarm add custom-bot --driver command \
  --brief "读取标准输入中的任务提示词并通过 agent-swarm post 回传分析结果。"
```

当 `@custom-bot` 被唤醒时，`CommandAdapter` 会：
1. 将拼装好的完整回合提示词（含身份、工作区路径、未读消息列表与操作指南）通过 **`stdin`** 传入自定义命令；
2. 自动注入环境变量：
   - `SWARM_DB`：当前 `.swarm/swarm.db` 绝对路径
   - `SWARM_AGENT_NAME`：当前 Worker 名称（如 `custom-bot`）
   - `SWARM_ROLE`：`worker`
   - `SWARM_UNREAD_JSON`：本次触发唤醒的所有未读消息 JSON 数组
   - `PATH`：自动前置本仓库 `bin/` 目录，脚本内可直接调用 `agent-swarm post` / `agent-swarm read`
3. **安全兜底机制**：如果自定义脚本本身没有调用 `agent-swarm post`，只要它在 `stdout` 输出了非空文本并以 `0` 退出，`SwarmRunner` 也会自动将其输出代发到消息板（默认附带 `@coordinator`），绝不丢失任何一条回复！

#### 常用环境变量一览

| 环境变量 | 作用与默认值 |
| :--- | :--- |
| `SWARM_DB` | 指定 SQLite 消息板数据库路径（默认 `<repo>/.swarm/swarm.db`） |
| `SWARM_AGENT_NAME` | 当前会话的 Agent 名称（MCP / CLI 默认回退为 `coordinator`） |
| `SWARM_DEFAULT_DRIVER` | `add` 未显式传 `--driver` 时的默认驱动（默认 `codex`） |
| `SWARM_CODEX_CMD` | 自定义 Codex 可执行文件路径（默认查找 `PATH` 中的 `codex`） |
| `SWARM_CLAUDE_CMD` | 自定义 Claude Code 可执行文件路径（默认 `claude`） |
| `SWARM_GEMINI_CMD` | 自定义 Gemini CLI 可执行文件路径（默认 `gemini`） |
| `SWARM_CUSTOM_CMD` | `--driver command` 时执行的自定义 Agent 命令（也可在 `--model cmd:<command>` 中按成员单独指定） |

---

## Swarm 协同协议与门铃纪律

为了在多智能体并发时既保持高吞吐又节省 Token，`agent-swarm` 技能内置了严格的沟通协议：

1. **`@name` 是唤醒门铃，绝非抄送（CC）**：睡眠中的 Agent 不消耗任何算力；每一次 `@name` 都会真正唤醒一次 CLI 执行回合。交接工作只 `@` 下一棒责任人（如 `author -> @verifier`），中间环节不要抄送 `@coordinator`。
2. **引用 `#seq` 序号而非复制粘贴**：使用 `"接口定义见 #3"` 代替重复粘贴长文本。
3. **`[done]` 完成前缀**：任务交付帖统一以 `@verifier [done] <变更与自测摘要>` 开头，方便看板与协作者区分阶段性讨论与最终交付。
4. **先合并，后销毁**：使用 `worktree` 或 `branch` 模式时，Worker 必须在分支内 `git commit`，Coordinator 必须先执行 `merge` 再执行 `kill`。

---

## 项目目录结构与测试

```text
Swarm/
├── bin/
│   └── agent-swarm                 # 免安装可执行 CLI 启动器
├── agent_swarm/
│   ├── __init__.py                 # 包导出与版本号
│   ├── protocol.py                 # 数据模型、@mention 解析器与路径规范
│   ├── store.py                    # SQLite WAL 消息板、频道、成员游标与阻塞等待
│   ├── workspaces.py               # Git Worktree / Clone 隔离、自动合并与清理
│   ├── adapters.py                 # Codex / Claude / Gemini / Command / Mock 驱动适配器
│   ├── runner.py                   # 后台线程池调度器与守护进程
│   ├── tools.py                    # MCP 与 CLI 共享工具 Schema 与业务处理器
│   ├── mcp_server.py               # 零依赖 JSON-RPC 2.0 MCP stdio 服务器
│   ├── cli.py                      # 全功能命令行与一键安装器 (install codex|claude|cursor)
│   ├── web_server.py               # 本地 ThreadingHTTPServer + SSE 实时推送服务
│   └── web_static/                 # 零构建单页实时看板 (index.html, styles.css, app.js)
├── skills/
│   ├── swarm-coordinator/SKILL.md  # Coordinator 编排技能（MCP + CLI 双模对照）
│   ├── swarm-worker/SKILL.md       # Worker & External Join 协作技能
│   └── codex/AGENTS.md             # OpenAI Codex CLI 接入指南与 AGENTS.md 模板
├── examples/
│   └── demo_swarm.py               # Python 3.9+ 自包含端到端实时演示脚本
└── tests/                          # 标准库 unittest 全链路测试套件
```

运行全量测试套件与演示验证：

```bash
# 运行标准库 unittest 单元测试与端到端集成测试
/usr/bin/python3 -m unittest discover -s tests -v

# 运行端到端可观测演示
/usr/bin/python3 examples/demo_swarm.py
```
