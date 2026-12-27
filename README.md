# Agent Swarm (`agent-swarm`) `v1.3.0`

> **零第三方依赖、生产级稳定的通用多智能体协同引擎与 Python SDK** —— 为 **OpenAI Codex App (macOS 桌面端)**、**OpenAI Codex CLI**、Claude Code、Gemini CLI、Cursor、容器/远程 Agent、**自定义 Python 应用 (`SwarmClient` SDK)** 以及任意具备 Shell 能力的编码 Agent 注入完整原生 `/swarm` 体验：HMAC-SHA256 事件 Webhooks 与 Shell 生命周期钩子 (`hook`)、SQLite 在线快照与 Git Worktree 时光机回滚 (`checkpoint`)、Python 嵌入式 SDK 与进程内函数 Worker (`driver="python"`)、Streamable HTTP `/mcp` 与 stdio 双传输、多仓库 `swarms` 控制中心、HMAC Bearer 鉴权 (`auth`)、强制文件作用域护栏 (`--own`)、合并前自动化测试门禁 (`verify`)、零依赖终端 `curses` TUI (`tui`)、无损三方冲突预检 (`check-merge`)、SQLite FTS5 全文检索、回合遥测 (`stats`)、单文件 HTML 战报 (`export`)、有向无环任务流水线（Task DAG）、声明式 `swarm.toml` 编排与实时 SSE Web 看板。

[![GitHub Repo](https://img.shields.io/badge/GitHub-Monologue815%2Fagent--swarm-181717?logo=github)](https://github.com/Monologue815/agent-swarm)
[![Release](https://img.shields.io/badge/Release-v1.3.0-10B981)](https://github.com/Monologue815/agent-swarm/releases)
[![Python](https://img.shields.io/badge/Python-3.9--3.13%2B%20(stdlib%20only)-3776AB?logo=python&logoColor=white)](https://github.com/Monologue815/agent-swarm)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981.svg)](LICENSE)

> **快速导航**：[安装与 30s 上手](#安装与-30-秒快速上手-installation--quickstart) • [Codex.app 桌面零配置](#1-openai-codex-app-macos-桌面端-codexapp--codex-cli-零配置接入) • [事件 Webhooks 与生命周期钩子 (`hook`)](#2-事件-webhooks-hmac-sha256-签名与生命周期钩子-hook--v130) • [时光机快照与回滚 (`checkpoint`)](#3-无损检查点快照与-db--git-worktree-时光机回滚-checkpoint--v120) • [Python SDK 与进程内 Worker](#4-python-嵌入式-sdk-swarmclient-与进程内-python-函数-worker-v110) • [Cookbook 模板](examples/cookbook_codex_claude.toml) • [SDK 示例](examples/sdk_quickstart.py) • [菱形 DAG 演示](examples/dag_pipeline_demo.py) • [`CHANGELOG.md`](CHANGELOG.md) • [`CONTRIBUTING.md`](CONTRIBUTING.md)

---

## 核心特性总览 (Why Agent Swarm?)

`agent-swarm` `v1.3.0` 用 **100% Python 标准库（兼容 macOS 自带 Python 3.9+ 至 Python 3.13+，零 `pip` 第三方依赖，无需 Node/npm 构建，零 `ResourceWarning` 句柄泄漏）** 提供了开箱即用的生产级多智能体协同基座：

- **HMAC-SHA256 事件 Webhooks 与 Shell 生命周期钩子 (`hook` — `v1.3.0`)**：支持将外部 CI/CD、飞书/Slack/Discord 机器人或本地自动化脚本订阅到 `on_done`、`on_task_done`、`on_stall`、`on_error`、`on_quota`、`on_merge`、`on_checkpoint` 或 `*` 全事件；HTTP Webhook 原生携带 `X-Swarm-Signature-256: sha256=<hex>` 签名防伪，内置 SQLite 投递审计流水与 `swarm.toml` `[[hooks]]` 声明（导出时自动脱敏密钥）。
- **无损在线检查点与 DB + Git Worktree 时光机回滚 (`checkpoint` — `v1.2.0+`)**：SQLite 在线热备份 + Worker Git 分支 SHA 快照；回滚前自动创建 `pre-restore-*` 安全备份（使回滚本身也可无损重做！）。
- **Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker (`v1.1.0+`)**：同一套 Pythonic API 无缝覆盖本地 SQLite 内嵌引擎与远程 Streamable HTTP `/mcp`，支持注册纯 Python 函数为 `driver="python"` 节点与 CLI 节点混合编排。
- **高并发 WAL 重试引擎 + Streamable HTTP `/mcp` + 多仓库全局 Hub + Bearer 鉴权 (`v0.9`–`v1.0`)**：经 20 线程高争用压测验证，支持容器/WSL/SSH 跨环境 HTTP MCP 直连与 256-bit `hmac.compare_digest` 令牌鉴权。
- **强制文件作用域护栏 (`--own`) + 合并前测试门禁 (`verify`) + 三方冲突预检 (`check-merge`) + 终端 `curses` TUI (`tui` — `v0.7`–`v0.8`)**。
- **SQLite FTS5 全文搜索 (`search`)、回合遥测 (`stats`)、无损压缩 (`compact`)、单文件 HTML 战报 (`export`)、有向无环 `Task DAG`、声明式 `swarm.toml`、`doctor --repair` 自愈与 Codex.app 桌面端零配置打通 (`v0.1`–`v0.6`)**。

---

## 系统架构 (Architecture)

```mermaid
flowchart TB
    subgraph Operators["Local, Python SDK, Container & Remote Agents + Webhooks"]
        CodexApp["OpenAI Codex.app / Codex CLI<br/>Claude Code / Cursor"]
        SDK["Python SwarmClient SDK<br/>(Local SQLite OR Remote HTTP /mcp)"]
        Webhooks["External CI / Slack / PagerDuty<br/>(HMAC-SHA256 Webhooks & Shell Hooks)"]
        TUI["Terminal curses TUI & Hub<br/>(agent-swarm tui • swarms)"]
        Browser["Live SSE Web Dashboard<br/>(Hooks • Checkpoints • Hub/MCP • Guardrails • DAG)"]
    end

    subgraph Interfaces["Quad-Access Layer + 8 MCP Resources"]
        MCPStdio["MCP stdio Server<br/>(NDJSON & Content-Length)"]
        MCPHTTP["Streamable HTTP /mcp + REST/SSE<br/>(Bearer Auth • 4MB DoS Guard • Batch JSON-RPC)"]
        CLI["Shell CLI (agent-swarm v1.3.0)<br/>(hook|checkpoint|swarms|auth|policy|verify|check-merge|tui|task|search|export...)"]
    end

    subgraph Core["SQLite WAL + FTS5 + Checkpoints + Hooks Audit"]
        Store[(".swarm/swarm.db + checkpoints/ + artifacts/ + logs/<br/>Lifecycle Hooks & Deliveries • Time-Travel Backup/Restore • Bearer Auth<br/>Guardrail Policies • Acyclic Task DAG • FTS5 Search • Turn Telemetry")]
    end

    subgraph Execution["Gated Merger, Hook Dispatcher & 6 Worker Drivers"]
        Runner["SwarmRunner + WorkspaceManager<br/>(HMAC-SHA256 Hook Dispatcher • Git Snapshot/Rollback • Scope & Test Gates)"]
        Spawned["CLI & In-Process Workers<br/>(Codex.app/CLI • Claude • Gemini • Python Callables • Custom • Mock)"]
    end

    CodexApp --> MCPStdio
    CodexApp --> MCPHTTP
    SDK <--> Store
    SDK --> MCPHTTP
    TUI <--> Store
    Browser <--> MCPHTTP
    MCPStdio <--> Store
    MCPHTTP <--> Store
    CLI <--> Store
    Store <--> Runner
    Runner --> Spawned
    Runner --> Webhooks
```

---

## 安装与 30 秒快速上手 (Installation & Quickstart)

### 方式一：从 GitHub 克隆运行（零第三方依赖，推荐）

```bash
git clone https://github.com/Monologue815/agent-swarm.git
cd agent-swarm
./bin/agent-swarm --version

# 1. 运行内置三大自包含演示（全特性+钩子+检查点演示 / Python SDK 进程内 Worker / 4 节点菱形 DAG）
/usr/bin/python3 examples/demo_swarm.py
/usr/bin/python3 examples/sdk_quickstart.py
/usr/bin/python3 examples/dag_pipeline_demo.py
# 加上 --keep-web 在浏览器中交互体验（快捷键 `/` 聚焦搜索，`Esc` 关闭抽屉/弹窗）：
/usr/bin/python3 examples/demo_swarm.py --keep-web

# 2. 一键接入 OpenAI Codex App (macOS 桌面端) 与 Codex CLI，并运行 Doctor 体检
./bin/agent-swarm install codex --write
./bin/agent-swarm doctor

# 3. 使用内置「Codex 双 Worktree 主写 + Claude 独立验收」Cookbook 配方一键发车！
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
./bin/agent-swarm install codex --write
# 或远程/容器 Streamable HTTP MCP 模式：
./bin/agent-swarm install codex --http-url http://127.0.0.1:8765/mcp --write
```

自动注入 GUI 安全 `PATH`（含 `/opt/homebrew/bin`）、自动探测 `/Applications/Codex.app` 内置二进制，并双写 `~/.agents/skills/` 与 `~/.codex/skills/`。完整提示词模板见 [`skills/codex/AGENTS.md`](skills/codex/AGENTS.md)。

---

### 2. 事件 Webhooks（HMAC-SHA256 签名）与生命周期钩子 (`hook` — `v1.3.0`)

无需轮询消息板即可将 Swarm 生命周期事件（`on_done`、`on_task_done`、`on_stall`、`on_error`、`on_quota`、`on_merge`、`on_checkpoint`、`*`）推送至外部系统或触发本地脚本：

```bash
# 1. 注册带 HMAC-SHA256 签名密钥的 HTTP Webhook
./bin/agent-swarm hook add --id ci-webhook --kind http \
  --target "https://hooks.example.com/agent-swarm" \
  --events on_done,on_task_done,on_stall,on_error \
  --secret "my-webhook-signing-secret"

# 2. 或注册本地 Shell 命令钩子（JSON 事件包通过 stdin 传入，并注入 SWARM_HOOK_EVENT 等环境变量）
./bin/agent-swarm hook add --id local-audit --kind command \
  --target "python3 scripts/on_swarm_event.py" \
  --events on_merge,on_checkpoint

# 3. 列出钩子、手动触发测试 Ping 并查看投递审计记录（状态码、耗时 ms、响应摘要）
./bin/agent-swarm hook list
./bin/agent-swarm hook test ci-webhook
./bin/agent-swarm hook deliveries
```

**服务端 6 行 Python 校验 `X-Swarm-Signature-256` 签名示例**：

```python
import hashlib, hmac

def verify_swarm_webhook(raw_body: bytes, signature_header: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header or "")
```

*(提示：`swarm.toml` 同样支持 `[[hooks]]` 声明与导入导出，且在 `config export` 时自动剔除明文 `secret` 防止密钥外泄！)*

---

### 3. 无损检查点快照与 DB + Git Worktree 时光机回滚 (`checkpoint` — `v1.2.0+`)

```bash
./bin/agent-swarm checkpoint create --label "before-auth-migration"
./bin/agent-swarm checkpoint list
# 一键回滚消息板、DAG 状态与各 Worker 的 Git worktree（自动先保存 pre-restore-* 安全备份，支持随时重做！）：
./bin/agent-swarm checkpoint restore cp-1
```

---

### 4. Python 嵌入式 SDK (`SwarmClient`) 与进程内 `python` 函数 Worker (`v1.1.0+`)

```python
from agent_swarm import PythonWorkerContext, SwarmClient

def analyzer(ctx: PythonWorkerContext) -> None:
    (ctx.workspace_path / "metrics.json").write_text('{"ok": true}\n', encoding="utf-8")
    ctx.post("@coordinator [done] [task:t-analyze] Metrics written to metrics.json")

with SwarmClient(db_path=".swarm/swarm.db", embedded_runner=True) as client:
    client.register_callable_worker("analyzer", analyzer, owned_paths=["metrics.json"])
    client.add_hook(events=["on_task_done"], kind="command", target="true")
    client.create_task("Collect repo metrics", task_id="t-analyze", assignee="analyzer")
```

---

### 5. HTTP `/mcp` 鉴权、文件作用域护栏 (`--own`)、终端 TUI、FTS5 搜索与 HTML 战报

```bash
# 开启 256-bit Bearer 鉴权 + 全局多仓库 Swarm 发现
./bin/agent-swarm auth enable && ./bin/agent-swarm web --port 8765 --require-auth
./bin/agent-swarm swarms

# 绑定 Glob 文件作用域护栏 (--own) + 合并前测试门禁 (--verify-cmd) + 无损三方冲突预检
./bin/agent-swarm add api --driver codex --workspace worktree \
  --own "src/api/**" --own "!tests/**" --verify-cmd "/usr/bin/python3 -m unittest" --brief "..."
./bin/agent-swarm verify api && ./bin/agent-swarm check-merge api && ./bin/agent-swarm merge api

# 终端 curses TUI、FTS5 全文检索、回合遥测、无损压缩、HTML 战报与 Doctor 一键自愈
./bin/agent-swarm tui
./bin/agent-swarm search "SERVICE_STATUS"
./bin/agent-swarm stats
./bin/agent-swarm export --format html --output swarm-report.html
./bin/agent-swarm doctor --repair
```

---

### 6. 实时 SSE Web 看板 (`agent-swarm web`) 与 8 大 MCP 原生资源

运行 `./bin/agent-swarm web` 打开浏览器控制台（按 `/` 键聚焦搜索、按 `Escape` 键关闭弹窗/抽屉）：
- **`Lifecycle Webhooks & Shell Hooks Deck` (`v1.3.0`) + `Time-Travel Checkpoints Deck` (`v1.2.0+`)**：在线注册 HTTP/Shell 钩子、一键 **`Test Ping`**、实时查看投递审计流水（状态码与耗时 ms），以及一键打点/时光机回滚；
- **顶部版本徽章 (`v1.3.0`)、`Hub / MCP` 全局中心（含 HTTP `/mcp` 与 Python SDK 一键复制代码）与 `Bearer Token` 解锁框**；
- **Worker Inspector（护栏与测试门禁、三方冲突预检、实时日志、软中断转向、六驱动热切换）** + **实时 FTS5 搜索栏** + **Overview 四合一抽屉（`Plan & Threads` | `Tasks / DAG` | `Timeline` | `Stats`）**；
- **8 大 MCP Resources**：`swarm://board/{status,messages,tasks,timeline,stats,checkpoints,hooks}` 与 `swarm://ui/dashboard`。

---

## 项目目录结构、贡献与测试

完整的架构模块说明、自定义驱动开发规范与安全检查清单请参阅 **[`CONTRIBUTING.md`](CONTRIBUTING.md)**；从 `v0.1.0` 到 `v1.3.0` 的完整演进记录请参阅 **[`CHANGELOG.md`](CHANGELOG.md)**。

```bash
/usr/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
/usr/bin/python3 -W error::ResourceWarning examples/demo_swarm.py
/usr/bin/python3 -W error::ResourceWarning examples/dag_pipeline_demo.py
/usr/bin/python3 -W error::ResourceWarning examples/sdk_quickstart.py
./bin/agent-swarm config validate --file examples/cookbook_codex_claude.toml
```
