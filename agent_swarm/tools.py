from __future__ import annotations

import os
import re
import socket
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Union

if TYPE_CHECKING:
    from agent_swarm.store import SwarmStore


class SwarmPermissionError(PermissionError, ValueError):
    """Raised when a swarm caller lacks ownership/role permission for an action."""


VALID_ACTIONS = (
    "status",
    "models",
    "add",
    "join",
    "leave",
    "merge",
    "check_merge",
    "policy",
    "verify",
    "diff",
    "logs",
    "preset",
    "interrupt",
    "timeline",
    "doctor",
    "config",
    "task",
    "search",
    "stats",
    "compact",
    "checkpoint",
    "hook",
    "memory",
    "benchmark",
    "export",
    "swarms",
    "auth",
    "model",
    "kill",
    "title",
    "channel",
    "plan",
)

VALID_DRIVERS = (
    "codex",
    "claude",
    "gemini",
    "opencode",
    "python",
    "command",
    "mock",
    "external",
)
VALID_WORKSPACES = ("inherit", "worktree", "branch")
VALID_CHANNEL_OPS = ("create", "list", "subscribe", "unsubscribe", "archive")
VALID_CONFIG_OPS = ("init", "validate", "apply", "export")
VALID_TASK_OPS = (
    "create",
    "list",
    "get",
    "update",
    "done",
    "fail",
    "cancel",
    "delete",
    "graph",
    "dispatch",
)
VALID_AUTH_OPS = ("status", "enable", "rotate", "disable")
VALID_CHECKPOINT_OPS = ("create", "list", "get", "restore", "delete")
VALID_HOOK_OPS = (
    "add",
    "list",
    "get",
    "update",
    "enable",
    "disable",
    "delete",
    "test",
    "deliveries",
)
VALID_MEMORY_OPS = ("set", "get", "list", "search", "delete")
VALID_ALL_OPS = tuple(
    dict.fromkeys(
        list(VALID_CHANNEL_OPS)
        + list(VALID_CONFIG_OPS)
        + list(VALID_TASK_OPS)
        + list(VALID_AUTH_OPS)
        + list(VALID_CHECKPOINT_OPS)
        + list(VALID_HOOK_OPS)
        + list(VALID_MEMORY_OPS)
        + ["add", "show", "put"]
    )
)


PRESETS: dict[str, dict[str, Any]] = {
    "codex-claude-cross": {
        "title": "Codex + Claude Cross-Verification",
        "description": (
            "Heterogeneous cross-model engineering: Codex implements in an isolated Git worktree "
            "while Claude Code independently verifies tests and worktree diff before merge."
        ),
        "channels": [],
        "threads": [
            {
                "name": "cross-verified-delivery",
                "channel": "main",
                "workers": ["implementer", "verifier"],
            }
        ],
        "workers": [
            {
                "name": "implementer",
                "role": "author",
                "default_driver": "codex",
                "workspace": "worktree",
                "channels": ["main"],
                "task_title": "Implement requested changes in isolated Git worktree",
                "brief_template": (
                    "You own implementation for: {task}\n\n"
                    "Work inside your isolated Git worktree, run local syntax/unit checks, "
                    "commit your changes cleanly on your swarm branch, and post "
                    "'@{verifier} [done] <concise summary of files changed and checks run>'."
                ),
            },
            {
                "name": "verifier",
                "role": "verifier",
                "default_driver": "claude",
                "workspace": "inherit",
                "channels": ["main"],
                "task_title": "Independently verify worktree diff and test suite",
                "brief_template": (
                    "You are the independent cross-model verifier for: {task}\n\n"
                    "Inspect @{implementer}'s worktree diff and run tests once @{implementer} posts [done]. "
                    "If defects exist, tag @{implementer} with exact file:line repro steps; "
                    "once verified clean, post '@coordinator [done] <verification summary, ready to merge @{implementer}>'."
                ),
            },
        ],
    },
    "parallel-fullstack": {
        "title": "Parallel Full-Stack + Verifier",
        "description": (
            "Parallel isolated Git worktrees for backend and frontend authors coordinated on #dev "
            "with an independent integration verifier."
        ),
        "channels": [
            {
                "name": "dev",
                "topic": "Full-stack implementation, API contracts, and verification",
            }
        ],
        "threads": [
            {
                "name": "backend-worktree",
                "channel": "dev",
                "workers": ["backend"],
            },
            {
                "name": "frontend-worktree",
                "channel": "dev",
                "workers": ["frontend"],
            },
            {
                "name": "fullstack-verification",
                "channel": "dev",
                "workers": ["verifier"],
            },
        ],
        "workers": [
            {
                "name": "backend",
                "role": "author",
                "default_driver": "codex",
                "workspace": "worktree",
                "channels": ["dev"],
                "task_title": "Backend / core API / storage slice",
                "brief_template": (
                    "You own the backend/API/core slice on #dev for: {task}\n\n"
                    "Coordinate interface contracts on #dev if needed, commit only backend changes "
                    "inside your isolated Git worktree, and hand off '@{verifier} [done] <backend summary>' on #dev."
                ),
            },
            {
                "name": "frontend",
                "role": "author",
                "default_driver": "codex",
                "workspace": "worktree",
                "channels": ["dev"],
                "task_title": "Frontend / UI / CLI client slice",
                "brief_template": (
                    "You own the frontend/UI/CLI slice on #dev for: {task}\n\n"
                    "Align on API contracts with @{backend} on #dev, commit only frontend/UI changes "
                    "inside your isolated Git worktree, and hand off '@{verifier} [done] <frontend summary>' on #dev."
                ),
            },
            {
                "name": "verifier",
                "role": "verifier",
                "default_driver": "claude",
                "workspace": "inherit",
                "channels": ["dev"],
                "task_title": "Cross-layer contract & test verification",
                "brief_template": (
                    "You are the integration verifier on #dev for: {task}\n\n"
                    "Review worktree diffs from @{backend} and @{frontend}, verify API/UI compatibility and tests, "
                    "route any bug back to the owning author, and post '@coordinator [done] <integration verification summary>' when both branches are ready to merge."
                ),
            },
        ],
    },
    "review-council": {
        "title": "Multi-Model Review Council",
        "description": (
            "Heterogeneous code & architecture review council pairing a Codex architecture reviewer, "
            "a Claude security/correctness reviewer, and a lead synthesizer on #review."
        ),
        "channels": [
            {
                "name": "review",
                "topic": "Multi-model architecture, security, and correctness review council",
            }
        ],
        "threads": [
            {
                "name": "review-council",
                "channel": "review",
                "workers": ["arch-reviewer", "security-reviewer", "synthesizer"],
            }
        ],
        "workers": [
            {
                "name": "arch-reviewer",
                "role": "author",
                "default_driver": "codex",
                "workspace": "inherit",
                "channels": ["review"],
                "task_title": "Architecture, design & performance review",
                "brief_template": (
                    "You are the Architecture & Performance Reviewer on #review for: {task}\n\n"
                    "Do NOT modify files. Audit module boundaries, edge cases, complexity, and performance, "
                    "citing exact file:line evidence, and post '@{synthesizer} [done] <architecture findings>' on #review."
                ),
            },
            {
                "name": "security-reviewer",
                "role": "author",
                "default_driver": "claude",
                "workspace": "inherit",
                "channels": ["review"],
                "task_title": "Security, concurrency & regression review",
                "brief_template": (
                    "You are the Security, Concurrency & Reliability Reviewer on #review for: {task}\n\n"
                    "Do NOT modify files. Audit input validation, race conditions, error handling, and regressions, "
                    "citing exact file:line evidence, and post '@{synthesizer} [done] <security & reliability findings>' on #review."
                ),
            },
            {
                "name": "synthesizer",
                "role": "verifier",
                "default_driver": "claude",
                "workspace": "inherit",
                "channels": ["review"],
                "task_title": "Cross-check findings & deliver prioritized synthesis",
                "brief_template": (
                    "You are the Review Council Synthesizer on #review for: {task}\n\n"
                    "Cross-check findings posted by @{arch-reviewer} and @{security-reviewer} against the actual source files, "
                    "filter false positives, and post '@coordinator [done] <prioritized P0/P1/P2 review report>'."
                ),
            },
        ],
    },
}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "swarm",
        "description": (
            "Manage the multi-agent swarm roster, workspaces, diffs, logs, presets, interrupts, timeline, channels, title, and plan. "
            "Actions: 'status' lists roster, channels, board head, and dashboard URL; "
            "'models' lists available CLI agent drivers and configured models; "
            "'add' spawns one or more headless CLI workers (single, homogeneous n>1, sharded tasks, or warm fork) "
            "and posts their brief as an @mention on the shared board; "
            "'join' registers an external terminal agent on the shared board; "
            "'leave' marks an external member stopped; "
            "'diff' inspects a worker's uncommitted files, commits ahead, diff stat, and unified git patch; "
            "'logs' reads the live tail of a worker's turn stdout/stderr log; "
            "'check_merge' predicts 3-way git merge readiness and conflicting files non-destructively without touching the main working tree; "
            "'policy' gets or updates enforced file-scope ownership globs ('owned_paths') and pre-merge verification command ('verify_cmd') for a worker; "
            "'verify' runs scope ownership audit and pre-merge verification gate inside a worker's workspace without merging; "
            "'merge' merges a worker's isolated git worktree/branch into the main repository (enforcing scope and verification gates unless force=true); "
            "'preset' lists or launches a heterogeneous multi-agent team preset (e.g. 'codex-claude-cross'); "
            "'interrupt' soft-interrupts an active worker turn with SIGINT and optionally posts a '[steer]' redirection; "
            "'timeline' lists Screenshot and Artifact items posted across the board; "
            "'doctor' runs environment, driver, Codex App, SQLite WAL, and stale daemon/worker health checks (with optional self-repair); "
            "'config' initializes, validates, applies, or exports declarative swarm.toml configurations; "
            "'task' creates, lists, inspects, updates, completes, graphs, and auto-dispatches structured DAG tasks; "
            "'search' performs full-text search across board messages and offloaded artifacts; "
            "'stats' summarizes per-worker and per-driver turn latency, success rates, interrupts, and quota failovers; "
            "'compact' archives older chatter messages to disk while preserving '[done]' milestones; "
            "'checkpoint' creates, lists, inspects, restores, or deletes online SQLite + Git worktree time-travel checkpoints; "
            "'hook' manages HMAC-SHA256 HTTP webhooks and shell lifecycle hooks plus delivery audit logs; "
            "'memory' stores, versions, pins, lists, searches, or deletes shared knowledge base facts (pinned entries auto-inject into worker prompts); "
            "'benchmark' runs an isolated SQLite WAL write, point-read, FTS5 search, and online checkpoint throughput micro-benchmark; "
            "'export' generates a standalone shareable Markdown, JSON, or HTML run report; "
            "'swarms' discovers all active and registered local swarm workspaces across this machine; "
            "'auth' inspects, enables, rotates, or disables constant-time Bearer token authentication; "
            "'model' switches a member's model/driver (recording handoff memory across drivers) and configures quota_fallback; "
            "'kill' permanently stops a worker (or numbered group) and cleans up its isolated workspace; "
            "'title' gets or sets the swarm title; "
            "'channel' creates, lists, subscribes, unsubscribes, or archives board channels; "
            "'plan' sets or reads the structured swarm overview plan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(VALID_ACTIONS),
                    "description": (
                        "Operation to run: status, models, add, join, leave, diff, logs, "
                        "check_merge, policy, verify, merge, preset, interrupt, timeline, doctor, config, task, search, stats, compact, checkpoint, hook, memory, benchmark, export, swarms, auth, model, kill, title, channel, or plan."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": (
                        "Roster name of the worker (lowercase [a-z0-9][a-z0-9_-]{0,23}), "
                        "base prefix when n>1 or tasks is set, or 'all' when switching models."
                    ),
                },
                "brief": {
                    "type": "string",
                    "description": (
                        "Assignment brief for 'add' (posted publicly as '@<name> <brief>'), "
                        "optional join announcement for 'join', or steering message for 'interrupt'."
                    ),
                },
                "fork": {
                    "type": "string",
                    "description": (
                        "Optional roster name of an existing member (or 'coordinator') whose warm context "
                        "and git worktree branch point the new worker forks from (for 'add')."
                    ),
                },
                "steer": {
                    "type": "string",
                    "description": (
                        "Optional steering instruction posted as '@<name> [steer] <text>' immediately "
                        "after soft-interrupting an active worker (for 'interrupt')."
                    ),
                },
                "driver": {
                    "type": "string",
                    "enum": list(VALID_DRIVERS),
                    "description": (
                        "CLI or in-process driver for 'add', 'join', or cross-driver 'model' migration: "
                        "codex, claude, gemini, opencode, python, command, mock, or external."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "Model identifier to pin or switch the worker to (for 'add', 'join', or 'model').",
                },
                "quota_fallback": {
                    "type": "string",
                    "description": (
                        "Comma-separated driver failover chain (e.g. 'claude,gemini') for automatic "
                        "429/quota failover (for 'model')."
                    ),
                },
                "workspace": {
                    "type": "string",
                    "enum": list(VALID_WORKSPACES),
                    "description": (
                        "Workspace isolation mode for 'add': 'inherit' shares the main repository, "
                        "'worktree' creates an isolated git worktree on branch swarm/<name>, "
                        "'branch' creates a local git clone on branch swarm/<name>."
                    ),
                },
                "n": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Number of homogeneous copies to spawn (<name>-1 .. <name>-<n>) for 'add'.",
                },
                "tasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Per-worker task slices for sharded 'add' (<name>-1 .. <name>-<k>), "
                        "each combined with the shared 'brief'."
                    ),
                },
                "lines": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 200,
                    "description": "Number of tail log lines to read when action='logs' (default 200).",
                },
                "preset": {
                    "type": "string",
                    "description": (
                        "Team preset name for action='preset' ('codex-claude-cross', 'parallel-fullstack', "
                        "'review-council', or 'list' to list available presets)."
                    ),
                },
                "task": {
                    "type": "string",
                    "description": "Task or objective description when applying a team preset (action='preset').",
                },
                "author_driver": {
                    "type": "string",
                    "enum": list(VALID_DRIVERS),
                    "description": "Optional driver override for author/reviewer workers when applying a preset.",
                },
                "verifier_driver": {
                    "type": "string",
                    "enum": list(VALID_DRIVERS),
                    "description": "Optional driver override for verifier/synthesizer worker when applying a preset.",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Channels to subscribe the member to on 'add' or 'join'.",
                },
                "channel": {
                    "type": "string",
                    "description": "Channel name for 'channel' or 'timeline' operations (or single channel on 'add'/'join').",
                },
                "op": {
                    "type": "string",
                    "enum": list(VALID_ALL_OPS),
                    "description": (
                        "Sub-operation for action='channel' (create, list, subscribe, unsubscribe, archive), "
                        "action='config' (init, validate, apply, export), "
                        "action='task' (create, list, get, update, done, fail, cancel, delete, graph, dispatch), "
                        "action='checkpoint' (create, list, get, restore, delete), "
                        "action='hook' (add, list, get, update, enable, disable, delete, test, deliveries), "
                        "action='memory' (set, get, list, search, delete), or "
                        "action='auth' (status, enable, rotate, disable)."
                    ),
                },
                "key": {
                    "type": "string",
                    "description": "Shared memory fact key (e.g. 'api.auth' or 'arch/db-convention') for action='memory'.",
                },
                "value": {
                    "type": "string",
                    "description": "Shared memory fact value string for action='memory' (op='set').",
                },
                "namespace": {
                    "type": "string",
                    "default": "global",
                    "description": "Memory namespace (default 'global', or '*' for all namespaces on op='list'|'search') for action='memory'.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional classification tags for action='memory' (op='set').",
                },
                "tag": {
                    "type": "string",
                    "description": "Optional single tag filter for action='memory' (op='list').",
                },
                "pinned": {
                    "type": "boolean",
                    "description": (
                        "Pin memory entry so it is automatically injected into every worker prompt "
                        "(action='memory', op='set'), or filter to pinned entries only (op='list')."
                    ),
                },
                "source_seq": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional board message sequence number backing this memory fact (action='memory', op='set').",
                },
                "hook_id": {
                    "type": "string",
                    "description": "Lifecycle hook identifier (e.g. 'hook-1' or 'slack-done') for action='hook'.",
                },
                "events": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Lifecycle events triggering the hook (on_done, on_task_done, on_stall, on_error, "
                        "on_quota, on_merge, on_checkpoint, or '*') for action='hook'."
                    ),
                },
                "kind": {
                    "type": "string",
                    "enum": ["http", "command"],
                    "description": "Hook transport kind ('http' webhook or 'command' shell command) for action='hook'.",
                },
                "target": {
                    "type": "string",
                    "description": "HTTP(S) webhook URL or shell command string for action='hook'.",
                },
                "secret": {
                    "type": "string",
                    "description": "Optional HMAC-SHA256 signing secret for HTTP webhooks (X-Swarm-Signature-256) on action='hook'.",
                },
                "enabled": {
                    "type": "boolean",
                    "description": "Enable or disable a lifecycle hook on action='hook' (op='add' or 'update').",
                },
                "event": {
                    "type": "string",
                    "description": "Event filter (op='list') or simulated event name (op='test', default 'on_done') for action='hook'.",
                },
                "message_count": {
                    "type": "integer",
                    "minimum": 20,
                    "maximum": 2000,
                    "default": 200,
                    "description": "Number of synthetic messages to write during action='benchmark' (20..2000, default 200).",
                },
                "reader_threads": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 16,
                    "default": 4,
                    "description": "Concurrent reader thread count during action='benchmark' (1..16, default 4).",
                },
                "checkpoint_id": {
                    "type": "string",
                    "description": "Checkpoint identifier (e.g. 'cp-1' or 'before-merge') for action='checkpoint'.",
                },
                "label": {
                    "type": "string",
                    "description": "Human-readable description for action='checkpoint' (op='create').",
                },
                "include_git": {
                    "type": "boolean",
                    "default": True,
                    "description": "Capture main HEAD and worker branch/worktree commit refs on checkpoint creation (default true).",
                },
                "restore_git": {
                    "type": "boolean",
                    "default": True,
                    "description": "Roll back worker git branches/worktrees to captured commits when restoring a checkpoint (default true).",
                },
                "restore_main": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also reset clean main repository HEAD when restoring a checkpoint (default false).",
                },
                "safety_backup": {
                    "type": "boolean",
                    "default": True,
                    "description": "Create an automatic 'pre-restore-*' undo safety checkpoint before restoring (default true).",
                },
                "post_notice": {
                    "type": "boolean",
                    "default": True,
                    "description": "Post a non-waking '[checkpoint]' audit message after restoring a checkpoint (default true).",
                },
                "task_id": {
                    "type": "string",
                    "description": "Task identifier (e.g. 't-1' or 'build-api') for action='task'.",
                },
                "description": {
                    "type": "string",
                    "description": "Detailed task instructions for action='task' (op='create' or 'update').",
                },
                "assignee": {
                    "type": "string",
                    "description": "Worker roster name assigned to execute or filter tasks (action='task').",
                },
                "verifier": {
                    "type": "string",
                    "description": "Optional verifier roster name required before a task marks done (action='task').",
                },
                "depends_on": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Upstream task IDs that must reach 'done' before this task unblocks (action='task').",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "blocked", "in_progress", "review", "done", "failed", "cancelled"],
                    "description": "Task status filter (op='list') or new task status (op='update') for action='task'.",
                },
                "summary": {
                    "type": "string",
                    "description": "Completion or failure summary for action='task' (op='done', 'fail', or 'cancel').",
                },
                "auto_dispatch": {
                    "type": "boolean",
                    "default": True,
                    "description": "Automatically dispatch ready pending tasks with assignees onto the board (default true).",
                },
                "repair": {
                    "type": "boolean",
                    "default": False,
                    "description": "Self-repair stale daemon PIDs and reset crashed workers on action='doctor'.",
                },
                "config_path": {
                    "type": "string",
                    "description": "Path to swarm.toml file for action='config' (defaults to <repo_root>/swarm.toml).",
                },
                "toml_text": {
                    "type": "string",
                    "description": "Inline swarm.toml content for action='config' (op='validate' or 'apply').",
                },
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "Allow overwriting config_path on action='config' (op='init' or 'export').",
                },
                "query": {
                    "type": "string",
                    "description": "Full-text search query for action='search'.",
                },
                "sender": {
                    "type": "string",
                    "description": "Optional sender filter for action='search'.",
                },
                "include_artifacts": {
                    "type": "boolean",
                    "default": True,
                    "description": "Search offloaded .swarm/artifacts/ files in addition to board messages (action='search').",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum items to return for action='search' (default 50) or recent turns for action='stats' (default 30).",
                },
                "before_seq": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Compact messages with seq <= before_seq (action='compact').",
                },
                "keep_recent": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 20,
                    "description": "Number of newest messages to keep uncompacted when before_seq is omitted (action='compact', default 20).",
                },
                "preserve_milestones": {
                    "type": "boolean",
                    "default": True,
                    "description": "Keep '[done]' and '[compact]' milestone messages visible on the board during compaction (default true).",
                },
                "format": {
                    "type": "string",
                    "enum": ["markdown", "md", "json", "html"],
                    "default": "markdown",
                    "description": "Report output format for action='export': markdown, json, or html.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Optional file path on disk to write the exported report (action='export').",
                },
                "owned_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Enforced file-scope ownership glob patterns (e.g. ['src/**', '!tests/**']) "
                        "for action='add' or action='policy'."
                    ),
                },
                "verify_cmd": {
                    "type": "string",
                    "description": (
                        "Shell verification command required to pass before merging "
                        "(for action='add', 'policy', 'verify', or 'merge')."
                    ),
                },
                "force": {
                    "type": "boolean",
                    "default": False,
                    "description": "Bypass scope ownership and pre-merge verification command gates on action='merge'.",
                },
                "timeout": {
                    "type": "number",
                    "default": 180,
                    "minimum": 1,
                    "description": "Verification command timeout in seconds for action='verify' (default 180).",
                },
                "prune": {
                    "type": "boolean",
                    "default": True,
                    "description": "Prune deleted swarm database entries when listing local swarms (action='swarms', default true).",
                },
                "reveal": {
                    "type": "boolean",
                    "default": False,
                    "description": "Reveal the full Bearer auth token instead of a redacted preview (action='auth', op='status').",
                },
                "member": {
                    "type": "string",
                    "description": "Target member name for channel subscribe/unsubscribe (defaults to caller).",
                },
                "topic": {
                    "type": "string",
                    "description": "Topic description when creating a channel (action='channel', op='create').",
                },
                "title": {
                    "type": "string",
                    "description": "Swarm title for action='title' (or task title for action='task', op='create'|'update').",
                },
                "plan": {
                    "type": "object",
                    "description": (
                        "Structured swarm plan overview object (e.g. {'goal': {...}, 'tasks': [...], 'threads': [...]}) "
                        "for action='plan'. Omit to read the current plan."
                    ),
                },
                "all": {
                    "type": "boolean",
                    "description": "Include all driver entries on action='models'.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "post_message",
        "description": (
            "Post a message to the shared swarm board. Messages are tagged with the caller's identity "
            "and wake sleeping agents explicitly named via @name, @group, @all, or @#channel. "
            "Prefix final completion reports with '[done]' after the target @mention. "
            "Include 'Screenshot: <path> | <caption>' or 'Artifact: <path> | <caption>' to populate the visual timeline."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Message text to post on the board.",
                },
                "channel": {
                    "type": "string",
                    "default": "main",
                    "description": "Target channel name (defaults to 'main').",
                },
                "sender": {
                    "type": "string",
                    "description": (
                        "Optional sender override; defaults to caller identity from SWARM_AGENT_NAME or 'coordinator'."
                    ),
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "read_board",
        "description": (
            "Read messages from the shared swarm board, oldest first. Pass the highest sequence number "
            "already seen as 'since' to fetch only newer posts, or pass 'seqs' to point-read specific "
            "referenced messages by sequence number without loading surrounding messages."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Return messages strictly after this sequence number (default 0).",
                },
                "seqs": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": (
                        "Exact message sequence numbers to point-read (ignoring 'since' and 'limit'). "
                        "Non-existent sequence numbers are omitted."
                    ),
                },
                "query": {
                    "type": "string",
                    "description": (
                        "Optional full-text search query across board messages and offloaded artifacts."
                    ),
                },
                "channel": {
                    "type": "string",
                    "description": (
                        "Optional channel filter: '*' for all channels, a channel name for one channel, "
                        "or omit for 'main' plus caller's subscribed channels and cross-channel @mentions."
                    ),
                },
                "mentions_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, return only messages that mention/wake the caller.",
                },
                "limit": {
                    "type": "integer",
                    "default": 200,
                    "minimum": 1,
                    "description": "Maximum number of messages to return (default 200).",
                },
            },
        },
    },
    {
        "name": "swarm_wait",
        "description": (
            "Sleep until a new board message arrives after sequence number 'since' (or until 'timeout' elapses). "
            "Pass the highest sequence number you have already read as 'since' so messages posted while you worked "
            "wake you immediately instead of being slept through."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Wake for messages with seq > since (default 0).",
                },
                "mentions_only": {
                    "type": "boolean",
                    "default": True,
                    "description": (
                        "Wake only for messages mentioning @caller, caller's group prefix, @all, "
                        "or a subscribed @#channel (true by default). Set false to wake on any post."
                    ),
                },
                "channel": {
                    "type": "string",
                    "description": "Optional channel filter ('*' for all channels, or a channel name).",
                },
                "timeout": {
                    "type": "number",
                    "default": 120,
                    "minimum": 0,
                    "description": "Maximum seconds to wait before returning an empty timeout result (default 120).",
                },
            },
        },
    },
]


def _env_flag_disabled(var_name: str) -> bool:
    val = os.environ.get(var_name, "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _can_bind_loopback(host: str = "127.0.0.1") -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _infer_repo_root(db_path: Union[str, Path]) -> Path:
    resolved = Path(db_path).expanduser().resolve()
    if resolved.parent.name == ".swarm":
        return resolved.parent.parent
    return Path.cwd().resolve()


def _fallback_read_worker_log(
    db_path: Union[str, Path],
    worker_name: str,
    tail_lines: int = 200,
) -> dict[str, Any]:
    log_path = Path(db_path).expanduser().resolve().parent / "logs" / f"{worker_name}.log"
    if not log_path.is_file():
        return {
            "ok": True,
            "worker": worker_name,
            "log_path": str(log_path),
            "exists": False,
            "lines": 0,
            "content": "",
        }
    all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    limit = max(1, int(tail_lines))
    selected = all_lines[-limit:]
    content = "\n".join(selected) + ("\n" if selected else "")
    return {
        "ok": True,
        "worker": worker_name,
        "log_path": str(log_path),
        "exists": True,
        "lines": len(selected),
        "content": content,
    }


class SwarmToolHandler:
    """Unified tool dispatcher backing both the MCP server and the agent-swarm CLI."""

    def __init__(
        self,
        store: SwarmStore,
        repo_root: Optional[Union[str, Path]] = None,
        caller: Optional[str] = None,
        auto_daemon: bool = True,
        auto_web: bool = True,
    ) -> None:
        self.store = store
        self.repo_root = (
            Path(repo_root).expanduser().resolve()
            if repo_root is not None
            else _infer_repo_root(store.db_path)
        )
        if repo_root is not None:
            try:
                if not self.store.get_meta("workspace_root"):
                    self.store.set_meta("workspace_root", str(self.repo_root))
            except Exception:
                pass
        resolved_caller = (caller or "").strip() or os.environ.get("SWARM_AGENT_NAME", "").strip()
        self.caller = resolved_caller or "coordinator"
        self.auto_daemon = bool(auto_daemon) and not _env_flag_disabled("SWARM_NO_DAEMON")
        self.auto_web = bool(auto_web) and not _env_flag_disabled("SWARM_NO_WEB")

    def handle_tool(
        self,
        tool_name: str,
        arguments: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        args = dict(arguments or {})
        if tool_name == "swarm":
            return self.handle_swarm(args)
        if tool_name == "post_message":
            return self.handle_post_message(args)
        if tool_name == "read_board":
            return self.handle_read_board(args)
        if tool_name == "swarm_wait":
            return self.handle_swarm_wait(args)
        raise ValueError(f"Unknown tool: {tool_name}")

    # ------------------------------------------------------------------
    # Background daemon helpers
    # ------------------------------------------------------------------

    def _has_spawn_members(self) -> bool:
        try:
            for member in self.store.list_members(include_killed=False):
                if getattr(member, "mode", "spawn") == "spawn":
                    return True
        except Exception:
            return False
        return False

    def _ensure_runner_only(self) -> Optional[int]:
        if not self.auto_daemon:
            return self._read_alive_pid("runner_pid")
        try:
            from agent_swarm.runner import ensure_runner_daemon

            return ensure_runner_daemon(self.store.db_path, self.repo_root)
        except Exception as exc:
            print(f"[agent-swarm] runner daemon unavailable: {exc}", file=sys.stderr)
            return None

    def _read_alive_pid(self, meta_key: str) -> Optional[int]:
        raw = self.store.get_meta(meta_key)
        if not raw:
            return None
        try:
            pid = int(raw)
            os.kill(pid, 0)
            return pid
        except (ValueError, OSError):
            return None

    def _ensure_services(self) -> dict[str, Any]:
        runner_pid: Optional[int] = None
        if self.auto_daemon:
            runner_pid = self._ensure_runner_only()
        else:
            runner_pid = self._read_alive_pid("runner_pid")

        web_url: Optional[str] = None
        if self.auto_web:
            existing_url = self.store.get_meta("web_url")
            if existing_url and self._read_alive_pid("web_pid") is not None:
                web_url = existing_url
            elif _can_bind_loopback():
                try:
                    from agent_swarm.web_server import ensure_web_daemon

                    web_url = ensure_web_daemon(self.store.db_path)
                except Exception as exc:
                    print(f"[agent-swarm] web dashboard unavailable: {exc}", file=sys.stderr)
                    web_url = self.store.get_meta("web_url") or None
        else:
            existing_url = self.store.get_meta("web_url")
            if existing_url and self._read_alive_pid("web_pid") is not None:
                web_url = existing_url

        if web_url == "":
            web_url = None
        open_board = web_url or f"agent-swarm watch --db {self.store.db_path}"
        return {
            "runner_pid": runner_pid,
            "web_url": web_url,
            "open_board": open_board,
        }

    # ------------------------------------------------------------------
    # Tool: swarm
    # ------------------------------------------------------------------

    def handle_swarm(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        if not action:
            raise ValueError("Missing required parameter 'action' for swarm tool")
        if action not in VALID_ACTIONS:
            raise ValueError(
                f"Invalid swarm action {action!r}; expected one of {', '.join(VALID_ACTIONS)}"
            )

        if action == "status":
            return self._action_status()
        if action == "models":
            return self._action_models()
        if action == "add":
            return self._action_add(args)
        if action == "join":
            return self._action_join(args)
        if action == "leave":
            return self._action_leave(args)
        if action == "kill":
            return self._action_kill(args)
        if action == "merge":
            return self._action_merge(args)
        if action == "check_merge":
            return self._action_check_merge(args)
        if action == "policy":
            return self._action_policy(args)
        if action == "verify":
            return self._action_verify(args)
        if action == "diff":
            return self._action_diff(args)
        if action == "logs":
            return self._action_logs(args)
        if action == "preset":
            return self._action_preset(args)
        if action == "interrupt":
            return self._action_interrupt(args)
        if action == "timeline":
            return self._action_timeline(args)
        if action == "doctor":
            return self._action_doctor(args)
        if action == "config":
            return self._action_config(args)
        if action == "task":
            return self._action_task(args)
        if action == "search":
            return self._action_search(args)
        if action == "stats":
            return self._action_stats(args)
        if action == "compact":
            return self._action_compact(args)
        if action == "checkpoint":
            return self._action_checkpoint(args)
        if action == "hook":
            return self._action_hook(args)
        if action == "memory":
            return self._action_memory(args)
        if action == "benchmark":
            return self._action_benchmark(args)
        if action == "export":
            return self._action_export(args)
        if action == "swarms":
            return self._action_swarms(args)
        if action == "auth":
            return self._action_auth(args)
        if action == "model":
            return self._action_model(args)
        if action == "title":
            return self._action_title(args)
        if action == "channel":
            return self._action_channel(args)
        if action == "plan":
            return self._action_plan(args)
        raise ValueError(f"Unsupported swarm action: {action}")

    def _action_status(self) -> dict[str, Any]:
        svc = self._ensure_services()
        members: list[dict[str, Any]] = []
        for m in self.store.list_members(include_killed=True):
            md = m.to_dict()
            if hasattr(self.store, "get_member_policy"):
                md["policy"] = self.store.get_member_policy(m.name)
            members.append(md)
        channels = [c.to_dict() for c in self.store.list_channels(include_archived=False)]
        collisions = (
            self.store.check_scope_collisions()
            if hasattr(self.store, "check_scope_collisions")
            else []
        )
        return {
            "ok": True,
            "action": "status",
            "title": self.store.get_title(),
            "db_path": str(self.store.db_path),
            "repo_root": str(self.repo_root),
            "caller": self.caller,
            "head_seq": self.store.head_seq(),
            "quota_fallback": self.store.get_meta("quota_fallback") or "",
            "members": members,
            "scope_collisions": collisions,
            "channels": channels,
            "plan": self.store.get_plan(),
            "stall": self.store.detect_stall(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }

    def _default_driver(self) -> str:
        env_driver = os.environ.get("SWARM_DEFAULT_DRIVER", "").strip().lower()
        if env_driver in VALID_DRIVERS:
            return env_driver
        return "codex"

    def _action_models(self) -> dict[str, Any]:
        default_driver = self._default_driver()
        default_model = os.environ.get("SWARM_DEFAULT_MODEL", "").strip() or None
        drivers: list[dict[str, Any]]
        try:
            from agent_swarm.adapters import list_available_drivers

            drivers = list(list_available_drivers())
        except Exception:
            drivers = [
                {"driver": d, "available": d in ("python", "mock", "command", "external")}
                for d in VALID_DRIVERS
            ]

        configured_members = [
            {
                "name": m.name,
                "driver": m.driver,
                "model": m.model,
                "mode": m.mode,
                "status": m.status,
            }
            for m in self.store.list_members(include_killed=False)
        ]
        return {
            "ok": True,
            "action": "models",
            "default_driver": default_driver,
            "default_model": default_model,
            "quota_fallback": self.store.get_meta("quota_fallback") or os.environ.get("SWARM_QUOTA_FALLBACK", ""),
            "drivers": drivers,
            "configured_members": configured_members,
        }

    def _normalize_channels(self, args: dict[str, Any]) -> list[str]:
        result: list[str] = []
        raw_channels = args.get("channels")
        if isinstance(raw_channels, str):
            parts = [p.strip().lstrip("#") for p in raw_channels.split(",") if p.strip()]
            result.extend(parts)
        elif isinstance(raw_channels, (list, tuple)):
            for item in raw_channels:
                if item is not None:
                    cleaned = str(item).strip().lstrip("#")
                    if cleaned:
                        result.append(cleaned)
        single = args.get("channel")
        if single is not None:
            cleaned_single = str(single).strip().lstrip("#")
            if cleaned_single:
                result.append(cleaned_single)

        deduped: list[str] = []
        seen: set[str] = set()
        for ch in result:
            if ch not in seen:
                seen.add(ch)
                deduped.append(ch)
        return deduped

    def _ensure_channels_exist(self, channels: list[str]) -> None:
        if not channels:
            return
        existing = {c.name: c for c in self.store.list_channels(include_archived=True)}
        for ch in channels:
            if ch == "main":
                continue
            if ch not in existing:
                created = self.store.create_channel(ch, topic="", creator=self.caller)
                existing[ch] = created
            elif existing[ch].archived:
                raise ValueError(f"Channel '#{ch}' is archived")

    @staticmethod
    def _combine_task_brief(task_item: str, shared_brief: str) -> str:
        task_clean = task_item.strip()
        brief_clean = shared_brief.strip()
        if task_clean and brief_clean:
            return f"Assigned slice: {task_clean}\n\n{brief_clean}"
        if task_clean:
            return task_clean
        return brief_clean

    @staticmethod
    def _normalize_owned_paths(raw_paths: Any) -> Optional[list[str]]:
        if raw_paths is None:
            return None
        if isinstance(raw_paths, str):
            return [p.strip() for p in re.split(r"[,\n]+", raw_paths) if p.strip()]
        if isinstance(raw_paths, (list, tuple)):
            out: list[str] = []
            for item in raw_paths:
                if item is not None:
                    cleaned = str(item).strip()
                    if cleaned:
                        out.append(cleaned)
            return out
        raise ValueError("Parameter 'owned_paths' must be a list of glob pattern strings")

    @staticmethod
    def _normalize_workspace(raw_workspace: Optional[str]) -> str:
        ws = (raw_workspace or "inherit").strip().lower()
        if ws == "share":
            ws = "worktree"
        if ws not in VALID_WORKSPACES:
            raise ValueError(
                f"Invalid workspace mode {ws!r}; expected one of {', '.join(VALID_WORKSPACES)}"
            )
        return ws

    def _action_add(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import validate_member_name

        base_name = str(args.get("name") or "").strip()
        if not base_name:
            raise ValueError("Parameter 'name' is required for swarm action='add'")

        raw_fork = args.get("fork")
        fork_source: Optional[str] = (
            str(raw_fork).strip()
            if raw_fork is not None and str(raw_fork).strip()
            else None
        )
        fork_base_ref: Optional[str] = None
        if fork_source is not None and fork_source != "coordinator":
            src_member = self.store.get_member(fork_source)
            if src_member is None:
                raise ValueError(f"Unknown fork source member: {fork_source}")
            if src_member.branch_name:
                fork_base_ref = src_member.branch_name

        brief = str(args.get("brief") or "")
        driver = str(args.get("driver") or "").strip().lower() or self._default_driver()
        if driver not in VALID_DRIVERS:
            raise ValueError(
                f"Invalid driver {driver!r}; expected one of {', '.join(VALID_DRIVERS)}"
            )
        mode = "external" if driver == "external" else "spawn"

        raw_model = args.get("model")
        model = (
            str(raw_model).strip()
            if raw_model is not None and str(raw_model).strip()
            else (os.environ.get("SWARM_DEFAULT_MODEL", "").strip() or None)
        )
        workspace = self._normalize_workspace(args.get("workspace"))
        channels = self._normalize_channels(args)

        raw_tasks = args.get("tasks")
        tasks: Optional[list[str]] = None
        if raw_tasks is not None:
            if not isinstance(raw_tasks, list) or not all(isinstance(t, str) for t in raw_tasks):
                raise ValueError("Parameter 'tasks' must be a list of strings")
            if len(raw_tasks) > 0:
                tasks = raw_tasks

        raw_n = args.get("n")
        n: Optional[int] = None
        if raw_n is not None:
            n = int(raw_n)
            if n < 1:
                raise ValueError("Parameter 'n' must be >= 1")

        if tasks is not None and n is not None and n != len(tasks):
            raise ValueError("Cannot specify both 'tasks' and a different 'n'")

        targets: list[tuple[str, str]] = []
        if tasks is not None:
            validate_member_name(base_name)
            for idx, task_slice in enumerate(tasks, start=1):
                worker_name = validate_member_name(f"{base_name}-{idx}")
                targets.append((worker_name, self._combine_task_brief(task_slice, brief)))
        elif n is not None and n > 1:
            validate_member_name(base_name)
            for idx in range(1, n + 1):
                worker_name = validate_member_name(f"{base_name}-{idx}")
                targets.append((worker_name, brief))
        else:
            worker_name = validate_member_name(base_name)
            targets.append((worker_name, brief))

        for target_name, _ in targets:
            if self.store.get_member(target_name) is not None:
                raise ValueError(
                    f"Member {target_name!r} already exists (killed names cannot be reused)"
                )

        self._ensure_channels_exist(channels)
        added_by = self.caller

        wm = None
        if workspace in ("worktree", "branch"):
            from agent_swarm.workspaces import WorkspaceManager

            wm = WorkspaceManager(self.repo_root)

        created_members = []
        for target_name, target_brief in targets:
            if wm is not None:
                if fork_base_ref is not None:
                    try:
                        workspace_path, branch_name = wm.prepare(
                            target_name,
                            mode=workspace,
                            base_ref=fork_base_ref,
                        )
                    except TypeError:
                        workspace_path, branch_name = wm.prepare(target_name, mode=workspace)
                else:
                    workspace_path, branch_name = wm.prepare(target_name, mode=workspace)
            else:
                workspace_path, branch_name = str(self.repo_root), None

            try:
                member = self.store.add_member(
                    target_name,
                    brief=target_brief,
                    mode=mode,
                    driver=driver,
                    model=model,
                    workspace_mode=workspace,
                    workspace_path=workspace_path,
                    branch_name=branch_name,
                    channels=channels or None,
                    added_by=added_by,
                )
                if fork_source is not None:
                    self.store.record_fork(member.name, fork_source)
            except Exception:
                if wm is not None:
                    try:
                        wm.cleanup(target_name, workspace, workspace_path, branch_name)
                    except Exception:
                        pass
                raise
            created_members.append(member)

        owned_paths = self._normalize_owned_paths(args.get("owned_paths"))
        raw_vcmd = args.get("verify_cmd")
        verify_cmd: Optional[str] = str(raw_vcmd).strip() if raw_vcmd is not None else None
        if (owned_paths is not None or verify_cmd is not None) and hasattr(self.store, "set_member_policy"):
            for m in created_members:
                self.store.set_member_policy(
                    m.name,
                    owned_paths=owned_paths,
                    verify_cmd=verify_cmd,
                )

        svc = self._ensure_services()
        added_dicts: list[dict[str, Any]] = []
        for m in created_members:
            md = m.to_dict()
            if hasattr(self.store, "get_member_policy"):
                md["policy"] = self.store.get_member_policy(m.name)
            added_dicts.append(md)
        resp: dict[str, Any] = {
            "ok": True,
            "action": "add",
            "added": added_dicts,
            "members": added_dicts,
            "count": len(added_dicts),
            "head_seq": self.store.head_seq(),
            "scope_collisions": (
                self.store.check_scope_collisions()
                if hasattr(self.store, "check_scope_collisions")
                else []
            ),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }
        if fork_source is not None:
            resp["forked_from"] = fork_source
        if len(added_dicts) == 1:
            resp["member"] = added_dicts[0]
        return resp

    def _action_join(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import validate_member_name

        raw_name = str(args.get("name") or "").strip()
        if not raw_name:
            raise ValueError("Parameter 'name' is required for swarm action='join'")
        name = validate_member_name(raw_name)

        driver = str(args.get("driver") or "external").strip().lower()
        if driver not in VALID_DRIVERS:
            raise ValueError(
                f"Invalid driver {driver!r}; expected one of {', '.join(VALID_DRIVERS)}"
            )
        raw_model = args.get("model")
        model = str(raw_model).strip() if raw_model is not None and str(raw_model).strip() else None
        brief = str(args.get("brief") or "")
        workspace = self._normalize_workspace(args.get("workspace"))
        channels = self._normalize_channels(args)
        self._ensure_channels_exist(channels)

        branch_name: Optional[str] = None
        if workspace in ("worktree", "branch"):
            from agent_swarm.workspaces import WorkspaceManager

            wm = WorkspaceManager(self.repo_root)
            workspace_path, branch_name = wm.prepare(name, mode=workspace)
        else:
            workspace_path = str(args.get("workspace_path") or self.repo_root)

        member = self.store.join_member(
            name,
            driver=driver,
            model=model,
            workspace_path=workspace_path,
            channels=channels or None,
            brief=brief,
        )
        if workspace in ("worktree", "branch"):
            member = self.store.update_member(
                name,
                workspace_mode=workspace,
                workspace_path=workspace_path,
                branch_name=branch_name,
            )

        svc = self._ensure_services()
        return {
            "ok": True,
            "action": "join",
            "member": member.to_dict(),
            "head_seq": self.store.head_seq(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }

    def _is_privileged_caller(self) -> bool:
        return self.caller in ("coordinator", "human")

    def _action_leave(self, args: dict[str, Any]) -> dict[str, Any]:
        default_name = "" if self._is_privileged_caller() else self.caller
        name = str(args.get("name") or default_name).strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='leave'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")
        if member.status == "killed":
            raise ValueError(f"Member {name!r} is already killed")
        if (
            not self._is_privileged_caller()
            and self.caller != member.name
            and member.added_by != self.caller
        ):
            raise SwarmPermissionError(
                f"Caller {self.caller!r} cannot stop member {name!r} (added by {member.added_by!r})"
            )

        updated = self.store.update_member(name, status="stopped")
        return {
            "ok": True,
            "action": "leave",
            "member": updated.to_dict(),
        }

    def _action_kill(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='kill'")

        exact = self.store.get_member(name)
        if exact is not None:
            if not self._is_privileged_caller() and exact.added_by != self.caller:
                raise SwarmPermissionError(
                    f"Caller {self.caller!r} can only kill helpers it added "
                    f"({exact.name!r} was added by {exact.added_by!r})"
                )
        else:
            group_pattern = re.compile(rf"^{re.escape(name)}-\d+$")
            group_matches = [
                m
                for m in self.store.list_members(include_killed=False)
                if group_pattern.match(m.name)
            ]
            if not self._is_privileged_caller():
                for m in group_matches:
                    if m.added_by != self.caller:
                        raise SwarmPermissionError(
                            f"Caller {self.caller!r} can only kill helpers it added "
                            f"({m.name!r} was added by {m.added_by!r})"
                        )

        killed_members = self.store.kill_member(name)

        cleanup_warnings: list[str] = []
        needs_cleanup = [
            m
            for m in killed_members
            if m.workspace_mode in ("worktree", "branch") and m.workspace_path
        ]
        if needs_cleanup:
            try:
                from agent_swarm.workspaces import WorkspaceManager

                wm = WorkspaceManager(self.repo_root)
                for m in needs_cleanup:
                    try:
                        wm.cleanup(m.name, m.workspace_mode, m.workspace_path or "", m.branch_name)
                    except Exception as exc:
                        cleanup_warnings.append(f"{m.name}: {exc}")
            except Exception as exc:
                cleanup_warnings.append(str(exc))

        killed_dicts = [m.to_dict() for m in killed_members]
        resp: dict[str, Any] = {
            "ok": True,
            "action": "kill",
            "killed": killed_dicts,
            "members": killed_dicts,
            "count": len(killed_dicts),
        }
        if cleanup_warnings:
            resp["cleanup_warnings"] = cleanup_warnings
        return resp

    def _action_merge(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='merge'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")
        if (
            not self._is_privileged_caller()
            and member.added_by != self.caller
            and self.caller != member.name
        ):
            raise SwarmPermissionError(
                f"Caller {self.caller!r} cannot merge workspace of {name!r}"
            )
        if member.workspace_mode == "inherit" and not member.branch_name:
            raise ValueError(
                f"Member {name!r} uses workspace='inherit' and has no isolated branch to merge"
            )

        from agent_swarm.workspaces import WorkspaceManager

        policy = (
            self.store.get_member_policy(member.name)
            if hasattr(self.store, "get_member_policy")
            else {"worker": member.name, "owned_paths": [], "verify_cmd": ""}
        )
        force = bool(args.get("force", False))
        raw_vcmd = args.get("verify_cmd")
        effective_vcmd = (
            str(raw_vcmd).strip()
            if raw_vcmd is not None
            else (policy.get("verify_cmd") or None)
        )

        wm = WorkspaceManager(self.repo_root)
        merge_result = wm.merge_workspace(
            member.name,
            member.branch_name,
            member.workspace_path,
            owned_paths=policy.get("owned_paths"),
            verify_cmd=effective_vcmd,
            force=force,
        )
        resp = dict(merge_result)
        resp["ok"] = bool(merge_result.get("ok", False))
        resp["action"] = "merge"
        resp["member"] = member.name
        resp["branch"] = member.branch_name
        resp["forced"] = force
        resp.setdefault("summary", "")
        resp.setdefault("commit", None)
        if resp["ok"]:
            self._fire_hooks_best_effort("on_merge", {"worker": member.name, **resp})
        return resp

    def _action_check_merge(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='check_merge'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")

        from agent_swarm.workspaces import WorkspaceManager

        policy = (
            self.store.get_member_policy(member.name)
            if hasattr(self.store, "get_member_policy")
            else {"worker": member.name, "owned_paths": [], "verify_cmd": ""}
        )
        wm = WorkspaceManager(self.repo_root)
        check_res = wm.check_merge(
            member.name,
            member.branch_name,
            member.workspace_path,
            mode=member.workspace_mode,
            owned_paths=policy.get("owned_paths"),
        )
        resp = dict(check_res)
        resp.setdefault("ok", True)
        resp["action"] = "check_merge"
        resp["policy"] = policy
        return resp

    def _action_policy(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='policy'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")

        has_owned = "owned_paths" in args and args.get("owned_paths") is not None
        has_vcmd = "verify_cmd" in args and args.get("verify_cmd") is not None

        if has_owned or has_vcmd:
            if not self._is_privileged_caller() and member.added_by != self.caller:
                raise SwarmPermissionError(
                    f"Caller {self.caller!r} cannot modify policy of {name!r} (added by {member.added_by!r})"
                )
            owned_paths = self._normalize_owned_paths(args.get("owned_paths")) if has_owned else None
            verify_cmd = str(args.get("verify_cmd")).strip() if has_vcmd else None
            self.store.set_member_policy(
                name,
                owned_paths=owned_paths,
                verify_cmd=verify_cmd,
            )

        return {
            "ok": True,
            "action": "policy",
            "member": name,
            "policy": self.store.get_member_policy(name),
            "scope_collisions": self.store.check_scope_collisions(),
        }

    def _action_verify(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import audit_owned_paths
        from agent_swarm.workspaces import WorkspaceManager

        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='verify'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")

        policy = self.store.get_member_policy(name)
        owned_paths = list(policy.get("owned_paths") or [])
        wm = WorkspaceManager(self.repo_root)
        ws_info = wm.inspect_workspace(
            member.name,
            member.workspace_mode,
            member.workspace_path or str(self.repo_root),
            member.branch_name,
            owned_paths=owned_paths,
        )
        scope_audit = ws_info.get("scope_audit")
        if not isinstance(scope_audit, dict):
            status_paths = [
                str(item.get("path") or "")
                for item in (ws_info.get("status_files") or [])
                if item.get("path")
            ]
            scope_audit = audit_owned_paths(status_paths, owned_paths)
        scope_ok = bool(scope_audit.get("ok", True))

        raw_vcmd = args.get("verify_cmd")
        cmd = (
            str(raw_vcmd).strip()
            if raw_vcmd is not None and str(raw_vcmd).strip()
            else str(policy.get("verify_cmd") or "").strip()
        )
        raw_timeout = args.get("timeout", 180.0)
        timeout = float(180.0 if raw_timeout is None else raw_timeout)

        verification: Optional[dict[str, Any]] = None
        gate_ok = True
        if cmd:
            verification = wm.run_verification_gate(
                member.workspace_path or self.repo_root,
                cmd,
                timeout=timeout,
            )
            gate_ok = bool(verification.get("ok", False))

        return {
            "ok": bool(scope_ok and gate_ok),
            "action": "verify",
            "member": name,
            "policy": policy,
            "scope_audit": scope_audit,
            "verification": verification,
        }

    def _action_diff(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='diff'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")

        from agent_swarm.workspaces import WorkspaceManager

        policy = (
            self.store.get_member_policy(member.name)
            if hasattr(self.store, "get_member_policy")
            else {"worker": member.name, "owned_paths": [], "verify_cmd": ""}
        )
        wm = WorkspaceManager(self.repo_root)
        info = wm.inspect_workspace(
            member.name,
            member.workspace_mode,
            member.workspace_path or str(self.repo_root),
            member.branch_name,
            owned_paths=policy.get("owned_paths"),
        )
        resp = dict(info)
        resp.setdefault("ok", True)
        resp["action"] = "diff"
        resp["policy"] = policy
        return resp

    def _action_logs(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='logs'")
        raw_lines = args.get("lines", 200)
        lines = max(1, int(200 if raw_lines is None else raw_lines))

        try:
            from agent_swarm.runner import read_worker_log

            info = read_worker_log(self.store.db_path, name, tail_lines=lines)
        except ImportError:
            info = _fallback_read_worker_log(self.store.db_path, name, tail_lines=lines)

        resp = dict(info)
        resp.setdefault("ok", True)
        resp["action"] = "logs"
        return resp

    def _action_interrupt(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Parameter 'name' is required for swarm action='interrupt'")

        member = self.store.get_member(name)
        if member is None:
            raise ValueError(f"Unknown member: {name}")
        if member.status == "killed":
            raise ValueError(f"Cannot interrupt killed member {name!r}")
        if (
            not self._is_privileged_caller()
            and self.caller != member.name
            and member.added_by != self.caller
        ):
            raise SwarmPermissionError(
                f"Caller {self.caller!r} cannot interrupt {name!r} (added by {member.added_by!r})"
            )

        from agent_swarm.runner import interrupt_member_process

        int_res = interrupt_member_process(self.store, name)

        raw_steer = args.get("steer") if args.get("steer") is not None else args.get("brief")
        steer_text = str(raw_steer).strip() if raw_steer is not None else ""
        steer_msg_dict: Optional[dict[str, Any]] = None
        if steer_text:
            target_ch = member.channels[0] if member.channels else "main"
            prefix = f"@{name}"
            if steer_text.startswith(prefix):
                rest = steer_text[len(prefix) :].strip()
                body = (
                    steer_text
                    if rest.startswith("[steer]")
                    else f"{prefix} [steer] {rest}".rstrip()
                )
            else:
                body = (
                    f"{prefix} {steer_text}"
                    if steer_text.startswith("[steer]")
                    else f"{prefix} [steer] {steer_text}"
                )
            msg = self.store.post_message(sender=self.caller, text=body, channel=target_ch)
            steer_msg_dict = msg.to_dict()

        if self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()

        return {
            "ok": True,
            "action": "interrupt",
            "worker": name,
            "interrupt": int_res,
            "steered": steer_msg_dict is not None,
            "steer_message": steer_msg_dict,
            "head_seq": self.store.head_seq(),
        }

    def _action_timeline(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        items = self.store.list_timeline_items(channel)
        return {
            "ok": True,
            "action": "timeline",
            "channel": channel or "*",
            "items": items,
            "count": len(items),
        }

    def _action_doctor(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.runner import run_environment_diagnostics

        repair = bool(args.get("repair", False))
        home_dir = args.get("home_dir")
        diag = run_environment_diagnostics(
            self.store,
            self.repo_root,
            repair=repair,
            home_dir=home_dir,
        )
        resp = dict(diag)
        resp.setdefault("ok", True)
        resp["action"] = "doctor"
        return resp

    def _resolve_config_path(self, args: dict[str, Any]) -> tuple[Path, bool]:
        raw_path = args.get("config_path") or args.get("file") or args.get("path")
        explicit = raw_path is not None and str(raw_path).strip() != ""
        if explicit:
            candidate = Path(str(raw_path).strip()).expanduser()
            if not candidate.is_absolute():
                candidate = (self.repo_root / candidate).resolve()
            else:
                candidate = candidate.resolve()
            return candidate, True
        return (self.repo_root / "swarm.toml").resolve(), False

    def _action_config(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.protocol import (
            dump_swarm_config_toml,
            load_swarm_config,
            parse_swarm_config_text,
            render_swarm_config_template,
        )

        op = str(args.get("op") or "validate").strip().lower()
        if op not in VALID_CONFIG_OPS:
            raise ValueError(
                f"Invalid config op {op!r}; expected one of {', '.join(VALID_CONFIG_OPS)}"
            )

        target_path, explicit_path = self._resolve_config_path(args)
        overwrite = bool(args.get("overwrite", False))
        raw_toml = (
            args.get("toml_text")
            if args.get("toml_text") is not None
            else args.get("toml")
        )

        if op == "init":
            if target_path.exists() and not overwrite:
                raise ValueError(
                    f"Config file already exists at {target_path}; pass overwrite=True (--overwrite) to replace it"
                )
            title = (
                str(args.get("title") or self.store.get_title() or "Project Swarm").strip()
                or "Project Swarm"
            )
            content = render_swarm_config_template(title=title)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(content, encoding="utf-8")
            return {
                "ok": True,
                "action": "config",
                "op": "init",
                "path": str(target_path),
                "toml": content,
            }

        if op == "validate":
            if raw_toml is not None:
                cfg = parse_swarm_config_text(str(raw_toml))
                src_path: Optional[str] = None
            else:
                if not target_path.is_file():
                    raise ValueError(f"Swarm config file not found: {target_path}")
                cfg = load_swarm_config(target_path)
                src_path = str(target_path)
            return {
                "ok": True,
                "action": "config",
                "op": "validate",
                "path": src_path,
                "config": cfg,
            }

        if op == "apply":
            if raw_toml is not None:
                cfg = parse_swarm_config_text(str(raw_toml))
                src_path = None
            else:
                if not target_path.is_file():
                    raise ValueError(f"Swarm config file not found: {target_path}")
                cfg = load_swarm_config(target_path)
                src_path = str(target_path)

            if cfg.get("title"):
                self.store.set_title(str(cfg["title"]))
            if cfg.get("quota_fallback"):
                self.store.set_meta("quota_fallback", str(cfg["quota_fallback"]))
            if cfg.get("stall_timeout") is not None and float(cfg.get("stall_timeout") or 0) > 0:
                self.store.set_meta("stall_timeout", str(cfg["stall_timeout"]))
            if isinstance(cfg.get("plan"), dict):
                self.store.set_plan(cfg["plan"])

            existing_ch = {c.name: c for c in self.store.list_channels(include_archived=True)}
            created_channels: list[str] = []
            skipped_channels: list[str] = []
            for ch_spec in cfg.get("channels") or []:
                if not isinstance(ch_spec, dict):
                    continue
                ch_name = str(ch_spec.get("name") or "").strip().lstrip("#")
                if not ch_name or ch_name == "main":
                    continue
                if ch_name in existing_ch:
                    skipped_channels.append(ch_name)
                else:
                    rec = self.store.create_channel(
                        ch_name,
                        topic=str(ch_spec.get("topic") or ""),
                        creator=self.caller,
                    )
                    existing_ch[ch_name] = rec
                    created_channels.append(ch_name)

            added_workers: list[str] = []
            skipped_workers: list[str] = []
            added_records: list[dict[str, Any]] = []
            top_verify_cmd = str(cfg.get("verify_cmd") or "").strip()

            for w_spec in cfg.get("workers") or []:
                if not isinstance(w_spec, dict):
                    continue
                w_name = str(w_spec.get("name") or "").strip()
                if not w_name:
                    continue
                w_tasks = w_spec.get("tasks") if isinstance(w_spec.get("tasks"), list) and w_spec.get("tasks") else None
                w_n = int(w_spec["n"]) if w_spec.get("n") is not None and int(w_spec["n"]) > 1 else None
                w_owned = (
                    [str(p).strip() for p in w_spec["owned_paths"] if str(p).strip()]
                    if isinstance(w_spec.get("owned_paths"), list)
                    else None
                )
                w_vcmd_raw = w_spec.get("verify_cmd")
                w_vcmd: Optional[str] = (
                    str(w_vcmd_raw).strip()
                    if w_vcmd_raw is not None and str(w_vcmd_raw).strip()
                    else (top_verify_cmd if top_verify_cmd else None)
                )

                common_add: dict[str, Any] = {
                    "brief": str(w_spec.get("brief") or ""),
                    "workspace": str(w_spec.get("workspace") or "inherit"),
                }
                if w_spec.get("driver"):
                    common_add["driver"] = str(w_spec["driver"])
                if w_spec.get("model"):
                    common_add["model"] = str(w_spec["model"])
                if w_spec.get("channels"):
                    common_add["channels"] = list(w_spec["channels"])
                if w_spec.get("fork"):
                    common_add["fork"] = str(w_spec["fork"])
                if w_owned is not None:
                    common_add["owned_paths"] = w_owned
                if w_vcmd is not None:
                    common_add["verify_cmd"] = w_vcmd

                if w_tasks is not None:
                    expanded = [
                        (f"{w_name}-{idx}", self._combine_task_brief(str(slice_txt), common_add["brief"]))
                        for idx, slice_txt in enumerate(w_tasks, start=1)
                    ]
                    if all(self.store.get_member(en) is None for en, _ in expanded):
                        res = self._action_add(dict(common_add, name=w_name, tasks=[str(t) for t in w_tasks]))
                        for rec_d in res.get("added", []):
                            added_workers.append(rec_d["name"])
                            added_records.append(rec_d)
                    else:
                        for en, eb in expanded:
                            if self.store.get_member(en) is not None:
                                skipped_workers.append(en)
                                if (w_owned is not None or w_vcmd is not None) and hasattr(self.store, "set_member_policy"):
                                    self.store.set_member_policy(en, owned_paths=w_owned, verify_cmd=w_vcmd)
                            else:
                                res = self._action_add(dict(common_add, name=en, brief=eb))
                                for rec_d in res.get("added", []):
                                    added_workers.append(rec_d["name"])
                                    added_records.append(rec_d)
                elif w_n is not None:
                    expanded_names = [f"{w_name}-{idx}" for idx in range(1, w_n + 1)]
                    if all(self.store.get_member(en) is None for en in expanded_names):
                        res = self._action_add(dict(common_add, name=w_name, n=w_n))
                        for rec_d in res.get("added", []):
                            added_workers.append(rec_d["name"])
                            added_records.append(rec_d)
                    else:
                        for en in expanded_names:
                            if self.store.get_member(en) is not None:
                                skipped_workers.append(en)
                                if (w_owned is not None or w_vcmd is not None) and hasattr(self.store, "set_member_policy"):
                                    self.store.set_member_policy(en, owned_paths=w_owned, verify_cmd=w_vcmd)
                            else:
                                res = self._action_add(dict(common_add, name=en))
                                for rec_d in res.get("added", []):
                                    added_workers.append(rec_d["name"])
                                    added_records.append(rec_d)
                else:
                    if self.store.get_member(w_name) is not None:
                        skipped_workers.append(w_name)
                        if (w_owned is not None or w_vcmd is not None) and hasattr(self.store, "set_member_policy"):
                            self.store.set_member_policy(w_name, owned_paths=w_owned, verify_cmd=w_vcmd)
                    else:
                        res = self._action_add(dict(common_add, name=w_name))
                        for rec_d in res.get("added", []):
                            added_workers.append(rec_d["name"])
                            added_records.append(rec_d)

            added_tasks: list[str] = []
            skipped_tasks: list[str] = []
            dispatched_tasks: list[dict[str, Any]] = []
            raw_cfg_tasks = cfg.get("tasks")
            if isinstance(raw_cfg_tasks, list) and raw_cfg_tasks:
                ordered_tasks = self._topo_order_config_tasks(raw_cfg_tasks)
                for t_spec in ordered_tasks:
                    raw_tid = t_spec.get("id")
                    tid = str(raw_tid).strip() if raw_tid is not None and str(raw_tid).strip() else None
                    if tid and self.store.get_task(tid) is not None:
                        skipped_tasks.append(tid)
                        continue
                    t_ch = str(t_spec.get("channel") or "main").strip().lstrip("#") or "main"
                    if t_ch != "main":
                        self._ensure_channels_exist([t_ch])
                    t_assignee = (
                        str(t_spec["assignee"]).strip().lstrip("@")
                        if t_spec.get("assignee") is not None and str(t_spec["assignee"]).strip()
                        else None
                    )
                    t_verifier = (
                        str(t_spec["verifier"]).strip().lstrip("@")
                        if t_spec.get("verifier") is not None and str(t_spec["verifier"]).strip()
                        else None
                    )
                    t_deps = self._normalize_depends_on(t_spec.get("depends_on")) or []
                    created_task = self.store.create_task(
                        task_id=tid,
                        title=str(t_spec.get("title") or "").strip(),
                        description=str(t_spec.get("description") or ""),
                        assignee=t_assignee,
                        verifier=t_verifier,
                        channel=t_ch,
                        depends_on=t_deps,
                    )
                    added_tasks.append(created_task.id)
                dispatched_tasks = self._dispatch_ready_tasks(auto_dispatch=True)

            added_hooks: list[str] = []
            skipped_hooks: list[str] = []
            raw_cfg_hooks = cfg.get("hooks")
            if isinstance(raw_cfg_hooks, list) and raw_cfg_hooks and hasattr(self.store, "add_hook"):
                for h_spec in raw_cfg_hooks:
                    if not isinstance(h_spec, dict):
                        continue
                    raw_hid = h_spec.get("id")
                    hid = (
                        str(raw_hid).strip()
                        if raw_hid is not None and str(raw_hid).strip()
                        else None
                    )
                    if hid and self.store.get_hook(hid) is not None:
                        skipped_hooks.append(hid)
                        continue
                    h_events = self._normalize_hook_events(h_spec.get("events")) or ["on_done"]
                    h_kind = str(h_spec.get("kind") or "command").strip().lower()
                    h_target = str(h_spec.get("target") or "").strip()
                    h_enabled = (
                        True
                        if h_spec.get("enabled") is None
                        else bool(h_spec.get("enabled"))
                    )
                    raw_htimeout = (
                        h_spec.get("timeout_sec")
                        if h_spec.get("timeout_sec") is not None
                        else h_spec.get("timeout")
                    )
                    h_timeout = float(10.0 if raw_htimeout is None else raw_htimeout)
                    created_hook = self.store.add_hook(
                        hid,
                        events=h_events,
                        kind=h_kind,
                        target=h_target,
                        secret=str(h_spec.get("secret") or ""),
                        enabled=h_enabled,
                        timeout_sec=h_timeout,
                    )
                    added_hooks.append(created_hook.id)

            seeded_memory: list[str] = []
            raw_cfg_memory = cfg.get("memory")
            if isinstance(raw_cfg_memory, list) and raw_cfg_memory and hasattr(self.store, "set_memory"):
                for m_spec in raw_cfg_memory:
                    if not isinstance(m_spec, dict):
                        continue
                    m_key = str(m_spec.get("key") or "").strip()
                    if not m_key:
                        continue
                    m_ns = str(m_spec.get("namespace") or "global").strip() or "global"
                    m_val = str(m_spec.get("value") if m_spec.get("value") is not None else "")
                    m_tags = self._normalize_memory_tags(m_spec.get("tags"))
                    m_pinned = (
                        bool(m_spec["pinned"])
                        if m_spec.get("pinned") is not None
                        else None
                    )
                    existing_mem = self.store.get_memory(m_key, namespace=m_ns)
                    if (
                        existing_mem is not None
                        and existing_mem.value == m_val
                        and (m_pinned is None or existing_mem.pinned == m_pinned)
                        and (m_tags is None or list(existing_mem.tags) == list(m_tags))
                    ):
                        continue
                    rec = self.store.set_memory(
                        m_key,
                        m_val,
                        namespace=m_ns,
                        author=self.caller,
                        tags=m_tags,
                        pinned=m_pinned,
                    )
                    seeded_memory.append(f"{rec.namespace}/{rec.key}")

            svc = self._ensure_services()
            return {
                "ok": True,
                "action": "config",
                "op": "apply",
                "path": src_path,
                "title": self.store.get_title(),
                "config": cfg,
                "created_channels": created_channels,
                "skipped_channels": skipped_channels,
                "added_workers": added_workers,
                "skipped_workers": skipped_workers,
                "added_tasks": added_tasks,
                "skipped_tasks": skipped_tasks,
                "added_hooks": added_hooks,
                "skipped_hooks": skipped_hooks,
                "seeded_memory": seeded_memory,
                "dispatched_tasks": dispatched_tasks,
                "added": added_records,
                "head_seq": self.store.head_seq(),
                "runner_pid": svc["runner_pid"],
                "web_url": svc["web_url"],
                "open_board": svc["open_board"],
            }

        # op == "export"
        raw_stall = self.store.get_meta("stall_timeout")
        try:
            stall_val = float(raw_stall) if raw_stall else 0.0
        except ValueError:
            stall_val = 0.0

        export_channels = [
            {"name": c.name, "topic": c.topic}
            for c in self.store.list_channels(include_archived=False)
            if c.name != "main"
        ]
        export_workers: list[dict[str, Any]] = []
        for m in self.store.list_members(include_killed=False):
            w_dict: dict[str, Any] = {
                "name": m.name,
                "driver": m.driver,
                "workspace": m.workspace_mode,
                "brief": m.brief,
            }
            if m.model:
                w_dict["model"] = m.model
            non_main = [ch for ch in (m.channels or []) if ch != "main"]
            if non_main:
                w_dict["channels"] = non_main
            fork_meta = self.store.get_fork_info(m.name)
            if isinstance(fork_meta, dict) and fork_meta.get("source"):
                w_dict["fork"] = str(fork_meta["source"])
            if hasattr(self.store, "get_member_policy"):
                pol = self.store.get_member_policy(m.name)
                if pol.get("owned_paths"):
                    w_dict["owned_paths"] = list(pol["owned_paths"])
                if pol.get("verify_cmd"):
                    w_dict["verify_cmd"] = str(pol["verify_cmd"])
            export_workers.append(w_dict)

        export_tasks: list[dict[str, Any]] = []
        if hasattr(self.store, "list_tasks"):
            for t in self.store.list_tasks():
                t_dict: dict[str, Any] = {
                    "id": t.id,
                    "title": t.title,
                }
                if t.description:
                    t_dict["description"] = t.description
                if t.assignee:
                    t_dict["assignee"] = t.assignee
                if t.verifier:
                    t_dict["verifier"] = t.verifier
                if t.channel and t.channel != "main":
                    t_dict["channel"] = t.channel
                if t.depends_on:
                    t_dict["depends_on"] = list(t.depends_on)
                export_tasks.append(t_dict)

        export_hooks: list[dict[str, Any]] = []
        if hasattr(self.store, "list_hooks"):
            for h in self.store.list_hooks():
                export_hooks.append(
                    {
                        "id": h.id,
                        "events": list(h.events),
                        "kind": h.kind,
                        "target": h.target,
                        "enabled": bool(h.enabled),
                        "timeout_sec": float(h.timeout_sec),
                    }
                )

        export_memory: list[dict[str, Any]] = []
        if hasattr(self.store, "list_memory"):
            for mem in self.store.list_memory(limit=500):
                mem_dict: dict[str, Any] = {
                    "namespace": mem.namespace,
                    "key": mem.key,
                    "value": mem.value,
                    "pinned": bool(mem.pinned),
                }
                if mem.tags:
                    mem_dict["tags"] = list(mem.tags)
                export_memory.append(mem_dict)

        export_cfg: dict[str, Any] = {
            "title": self.store.get_title(),
            "quota_fallback": self.store.get_meta("quota_fallback") or "",
            "stall_timeout": stall_val,
            "plan": self.store.get_plan(),
            "channels": export_channels,
            "workers": export_workers,
            "tasks": export_tasks,
            "hooks": export_hooks,
            "memory": export_memory,
        }
        toml_str = dump_swarm_config_toml(export_cfg)

        should_write = bool(args.get("write") or overwrite or explicit_path)
        written_path: Optional[str] = None
        if should_write:
            if target_path.exists() and not overwrite:
                raise ValueError(
                    f"Config file already exists at {target_path}; pass overwrite=True (--overwrite) to replace it"
                )
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(toml_str, encoding="utf-8")
            written_path = str(target_path)

        return {
            "ok": True,
            "action": "config",
            "op": "export",
            "path": written_path,
            "written": written_path is not None,
            "config": export_cfg,
            "toml": toml_str,
        }

    @staticmethod
    def _normalize_depends_on(raw_deps: Any) -> Optional[list[str]]:
        if raw_deps is None:
            return None
        if isinstance(raw_deps, str):
            return [p.strip() for p in raw_deps.split(",") if p.strip()]
        if isinstance(raw_deps, (list, tuple)):
            out: list[str] = []
            for item in raw_deps:
                if item is not None:
                    cleaned = str(item).strip()
                    if cleaned:
                        out.append(cleaned)
            return out
        raise ValueError("Parameter 'depends_on' must be a list of task ID strings")

    def _topo_order_config_tasks(self, task_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        specs = [s for s in task_specs if isinstance(s, dict)]
        by_id: dict[str, dict[str, Any]] = {}
        without_id: list[dict[str, Any]] = []
        for s in specs:
            raw_id = s.get("id")
            tid = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""
            if tid:
                by_id[tid] = s
            else:
                without_id.append(s)

        visiting: set[str] = set()
        visited: set[str] = set()
        ordered: list[dict[str, Any]] = []

        def visit(tid: str) -> None:
            if tid in visited:
                return
            if tid in visiting:
                raise ValueError(f"Dependency cycle detected in [[tasks]] involving {tid!r}")
            visiting.add(tid)
            spec = by_id[tid]
            deps = self._normalize_depends_on(spec.get("depends_on")) or []
            for dep in deps:
                if dep in by_id:
                    visit(dep)
            visiting.remove(tid)
            visited.add(tid)
            ordered.append(spec)

        for tid in by_id:
            visit(tid)
        ordered.extend(without_id)
        return ordered

    def _dispatch_ready_tasks(self, auto_dispatch: bool = True) -> list[dict[str, Any]]:
        if not auto_dispatch:
            return []
        from agent_swarm.runner import SwarmRunner

        runner = SwarmRunner(self.store, repo_root=self.repo_root)
        try:
            if not hasattr(runner, "dispatch_ready_tasks"):
                return []
            dispatched_msgs = runner.dispatch_ready_tasks()
        finally:
            runner.stop()
        if dispatched_msgs and self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()
        return [m.to_dict() for m in dispatched_msgs]

    def _action_task(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_op = str(args.get("op") or "list").strip().lower()
        op_aliases = {"add": "create", "show": "get"}
        op = op_aliases.get(raw_op, raw_op)
        if op not in VALID_TASK_OPS:
            raise ValueError(
                f"Invalid task op {raw_op!r}; expected one of {', '.join(VALID_TASK_OPS)}"
            )

        raw_tid = (
            args.get("task_id")
            if args.get("task_id") is not None
            else (args.get("id") if args.get("id") is not None else args.get("name"))
        )
        task_id: Optional[str] = (
            str(raw_tid).strip() if raw_tid is not None and str(raw_tid).strip() else None
        )
        auto_dispatch = (
            bool(args.get("auto_dispatch"))
            if "auto_dispatch" in args and args.get("auto_dispatch") is not None
            else True
        )

        if op == "create":
            title = str(args.get("title") or args.get("task") or "").strip()
            if not title:
                raise ValueError("Parameter 'title' is required for task op='create'")
            description = str(
                args.get("description")
                if args.get("description") is not None
                else (args.get("brief") or "")
            )
            raw_assignee = args.get("assignee")
            assignee = (
                str(raw_assignee).strip().lstrip("@")
                if raw_assignee is not None and str(raw_assignee).strip()
                else None
            )
            raw_verifier = args.get("verifier")
            verifier = (
                str(raw_verifier).strip().lstrip("@")
                if raw_verifier is not None and str(raw_verifier).strip()
                else None
            )
            channel = str(args.get("channel") or "main").strip().lstrip("#") or "main"
            if channel != "main":
                self._ensure_channels_exist([channel])
            depends_on = self._normalize_depends_on(args.get("depends_on")) or []

            rec = self.store.create_task(
                task_id=task_id,
                title=title,
                description=description,
                assignee=assignee,
                verifier=verifier,
                channel=channel,
                depends_on=depends_on,
            )
            dispatched: list[dict[str, Any]] = []
            if auto_dispatch and rec.status == "pending" and rec.assignee:
                dispatched = self._dispatch_ready_tasks(auto_dispatch=True)
                refreshed = self.store.get_task(rec.id)
                if refreshed is not None:
                    rec = refreshed
            return {
                "ok": True,
                "action": "task",
                "op": "create",
                "task": rec.to_dict(),
                "dispatched": dispatched,
            }

        if op == "list":
            st_filter = (
                str(args.get("status")).strip().lower()
                if args.get("status") is not None and str(args.get("status")).strip()
                else None
            )
            as_filter = (
                str(args.get("assignee")).strip().lstrip("@")
                if args.get("assignee") is not None and str(args.get("assignee")).strip()
                else None
            )
            records = self.store.list_tasks(status=st_filter, assignee=as_filter)
            counts = self.store.build_task_graph().get("counts", {})
            return {
                "ok": True,
                "action": "task",
                "op": "list",
                "tasks": [t.to_dict() for t in records],
                "count": len(records),
                "counts": counts,
            }

        if op == "get":
            if not task_id:
                raise ValueError("Parameter 'task_id' is required for task op='get'")
            rec = self.store.get_task(task_id)
            if rec is None:
                raise ValueError(f"Unknown task: {task_id}")
            return {
                "ok": True,
                "action": "task",
                "op": "get",
                "task": rec.to_dict(),
            }

        if op == "update":
            if not task_id:
                raise ValueError("Parameter 'task_id' is required for task op='update'")
            fields: dict[str, Any] = {}
            if "title" in args and args.get("title") is not None:
                fields["title"] = str(args["title"]).strip()
            if "description" in args and args.get("description") is not None:
                fields["description"] = str(args["description"])
            elif "brief" in args and args.get("brief") is not None:
                fields["description"] = str(args["brief"])
            if "status" in args and args.get("status") is not None:
                fields["status"] = str(args["status"]).strip().lower()
            if "assignee" in args:
                raw_a = args.get("assignee")
                fields["assignee"] = (
                    str(raw_a).strip().lstrip("@")
                    if raw_a is not None and str(raw_a).strip()
                    else None
                )
            if "verifier" in args:
                raw_v = args.get("verifier")
                fields["verifier"] = (
                    str(raw_v).strip().lstrip("@")
                    if raw_v is not None and str(raw_v).strip()
                    else None
                )
            if "channel" in args and args.get("channel") is not None:
                ch_val = str(args["channel"]).strip().lstrip("#") or "main"
                if ch_val != "main":
                    self._ensure_channels_exist([ch_val])
                fields["channel"] = ch_val
            if "depends_on" in args and args.get("depends_on") is not None:
                fields["depends_on"] = self._normalize_depends_on(args["depends_on"]) or []
            if "result_seq" in args and args.get("result_seq") is not None:
                fields["result_seq"] = int(args["result_seq"])
            if "result_summary" in args and args.get("result_summary") is not None:
                fields["result_summary"] = str(args["result_summary"])
            elif "summary" in args and args.get("summary") is not None:
                fields["result_summary"] = str(args["summary"])

            updated_rec, unblocked = self.store.update_task(task_id, **fields)
            dispatched = self._dispatch_ready_tasks(auto_dispatch=auto_dispatch)
            refreshed = self.store.get_task(task_id)
            if refreshed is not None:
                updated_rec = refreshed
            return {
                "ok": True,
                "action": "task",
                "op": "update",
                "task": updated_rec.to_dict(),
                "newly_unblocked": [u.to_dict() for u in unblocked],
                "dispatched": dispatched,
            }

        if op in ("done", "fail", "cancel"):
            if not task_id:
                raise ValueError(f"Parameter 'task_id' is required for task op={op!r}")
            status_map = {"done": "done", "fail": "failed", "cancel": "cancelled"}
            fields = {"status": status_map[op]}
            raw_summary = (
                args.get("summary")
                if args.get("summary") is not None
                else (
                    args.get("result_summary")
                    if args.get("result_summary") is not None
                    else args.get("brief")
                )
            )
            if raw_summary is not None:
                fields["result_summary"] = str(raw_summary)
            if args.get("result_seq") is not None:
                fields["result_seq"] = int(args["result_seq"])

            updated_rec, unblocked = self.store.update_task(task_id, **fields)
            dispatched = (
                self._dispatch_ready_tasks(auto_dispatch=True)
                if (op == "done" and auto_dispatch)
                else []
            )
            return {
                "ok": True,
                "action": "task",
                "op": op,
                "task": updated_rec.to_dict(),
                "newly_unblocked": [u.to_dict() for u in unblocked],
                "dispatched": dispatched,
            }

        if op == "delete":
            if not task_id:
                raise ValueError("Parameter 'task_id' is required for task op='delete'")
            deleted = self.store.delete_task(task_id)
            if not deleted:
                raise ValueError(f"Unknown task: {task_id}")
            return {
                "ok": True,
                "action": "task",
                "op": "delete",
                "task_id": task_id,
                "deleted": True,
            }

        if op == "graph":
            graph = self.store.build_task_graph()
            return {
                "ok": True,
                "action": "task",
                "op": "graph",
                **graph,
            }

        if op == "dispatch":
            dispatched = self._dispatch_ready_tasks(auto_dispatch=True)
            return {
                "ok": True,
                "action": "task",
                "op": "dispatch",
                "dispatched": dispatched,
                "count": len(dispatched),
            }

        raise ValueError(f"Unsupported task op: {op}")

    def _action_search(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or args.get("q") or "").strip()
        if not query:
            raise ValueError("Parameter 'query' is required for swarm action='search'")
        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        raw_sender = args.get("sender")
        sender = (
            str(raw_sender).strip().lstrip("@")
            if raw_sender is not None and str(raw_sender).strip()
            else None
        )
        include_artifacts = (
            bool(args.get("include_artifacts"))
            if "include_artifacts" in args and args.get("include_artifacts") is not None
            else True
        )
        raw_limit = args.get("limit", 50)
        limit = max(1, int(50 if raw_limit is None else raw_limit))

        results = self.store.search_messages(
            query,
            channel=channel,
            sender=sender,
            include_artifacts=include_artifacts,
            limit=limit,
        )
        return {
            "ok": True,
            "action": "search",
            "query": query,
            "results": results,
            "count": len(results),
        }

    def _action_stats(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_worker = args.get("name") or args.get("worker")
        worker = (
            str(raw_worker).strip().lstrip("@")
            if raw_worker is not None and str(raw_worker).strip()
            else None
        )
        raw_limit = args.get("limit", 30)
        limit = max(0, int(30 if raw_limit is None else raw_limit))
        summary = self.store.get_telemetry_summary(worker=worker, recent_limit=limit)
        return {
            "ok": True,
            "action": "stats",
            **summary,
        }

    def _action_compact(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_before = args.get("before_seq")
        before_seq = int(raw_before) if raw_before is not None else None
        raw_keep = args.get("keep_recent", 20)
        keep_recent = max(0, int(20 if raw_keep is None else raw_keep))
        summary = str(
            args.get("summary")
            if args.get("summary") is not None
            else (args.get("brief") or "")
        )
        preserve_milestones = (
            bool(args.get("preserve_milestones"))
            if "preserve_milestones" in args and args.get("preserve_milestones") is not None
            else True
        )
        compacted = self.store.compact_messages(
            before_seq=before_seq,
            keep_recent=keep_recent,
            summary=summary,
            preserve_milestones=preserve_milestones,
        )
        resp = dict(compacted)
        resp.setdefault("ok", True)
        resp["action"] = "compact"
        return resp

    def _action_checkpoint(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_op = str(args.get("op") or "list").strip().lower()
        op = "get" if raw_op == "show" else raw_op
        if op not in VALID_CHECKPOINT_OPS:
            raise ValueError(
                f"Invalid checkpoint op {raw_op!r}; expected one of {', '.join(VALID_CHECKPOINT_OPS)}"
            )

        raw_cp_id = (
            args.get("checkpoint_id")
            if args.get("checkpoint_id") is not None
            else (args.get("id") if args.get("id") is not None else args.get("name"))
        )
        cp_id: Optional[str] = (
            str(raw_cp_id).strip()
            if raw_cp_id is not None and str(raw_cp_id).strip()
            else None
        )

        if op == "create":
            label = str(
                args.get("label")
                if args.get("label") is not None
                else (args.get("brief") or "")
            )
            include_git = (
                bool(args.get("include_git"))
                if "include_git" in args and args.get("include_git") is not None
                else True
            )
            git_state: Optional[dict[str, Any]] = None
            if include_git:
                from agent_swarm.workspaces import WorkspaceManager

                wm = WorkspaceManager(self.repo_root)
                if hasattr(wm, "snapshot_git_state"):
                    git_state = wm.snapshot_git_state(
                        self.store.list_members(include_killed=False)
                    )

            cp = self.store.create_checkpoint(cp_id, label=label, git_state=git_state)
            self._fire_hooks_best_effort("on_checkpoint", dict(cp))
            return {
                "ok": True,
                "action": "checkpoint",
                "op": "create",
                "checkpoint": cp,
            }

        if op == "list":
            checkpoints = self.store.list_checkpoints()
            return {
                "ok": True,
                "action": "checkpoint",
                "op": "list",
                "checkpoints": checkpoints,
                "count": len(checkpoints),
            }

        if op == "get":
            if not cp_id:
                raise ValueError("Parameter 'checkpoint_id' is required for checkpoint op='get'")
            cp = self.store.get_checkpoint(cp_id)
            if cp is None:
                raise ValueError(f"Unknown checkpoint: {cp_id}")
            return {
                "ok": True,
                "action": "checkpoint",
                "op": "get",
                "checkpoint": cp,
            }

        if op == "restore":
            if not cp_id:
                raise ValueError("Parameter 'checkpoint_id' is required for checkpoint op='restore'")
            caller_member = self.store.get_member(self.caller)
            if (
                not self._is_privileged_caller()
                and caller_member is not None
                and caller_member.mode == "spawn"
            ):
                raise SwarmPermissionError(
                    "Only coordinator or human operator can restore checkpoints"
                )

            restore_git = (
                bool(args.get("restore_git"))
                if "restore_git" in args and args.get("restore_git") is not None
                else True
            )
            restore_main = bool(args.get("restore_main", False))
            if "safety_backup" in args and args.get("safety_backup") is not None:
                safety_backup = bool(args.get("safety_backup"))
            elif "create_safety_backup" in args and args.get("create_safety_backup") is not None:
                safety_backup = bool(args.get("create_safety_backup"))
            else:
                safety_backup = True
            post_notice = (
                bool(args.get("post_notice"))
                if "post_notice" in args and args.get("post_notice") is not None
                else True
            )

            res = dict(
                self.store.restore_checkpoint(
                    cp_id,
                    create_safety_backup=safety_backup,
                    post_notice=post_notice,
                )
            )
            restored_manifest = res.get("restored")
            if (
                restore_git
                and isinstance(restored_manifest, dict)
                and restored_manifest.get("git_state")
            ):
                from agent_swarm.workspaces import WorkspaceManager

                wm = WorkspaceManager(self.repo_root)
                if hasattr(wm, "restore_git_state"):
                    git_res = wm.restore_git_state(
                        restored_manifest["git_state"],
                        restore_main=restore_main,
                    )
                    res["git_restore"] = git_res
            res.setdefault("ok", True)
            res["action"] = "checkpoint"
            res["op"] = "restore"
            return res

        if op == "delete":
            if not cp_id:
                raise ValueError("Parameter 'checkpoint_id' is required for checkpoint op='delete'")
            caller_member = self.store.get_member(self.caller)
            if (
                not self._is_privileged_caller()
                and caller_member is not None
                and caller_member.mode == "spawn"
            ):
                raise SwarmPermissionError(
                    "Only coordinator or human operator can delete checkpoints"
                )
            deleted = bool(self.store.delete_checkpoint(cp_id))
            return {
                "ok": True,
                "action": "checkpoint",
                "op": "delete",
                "checkpoint_id": cp_id,
                "deleted": deleted,
            }

        raise ValueError(f"Unsupported checkpoint op: {op}")

    @staticmethod
    def _normalize_hook_events(raw_events: Any) -> Optional[list[str]]:
        if raw_events is None:
            return None
        if isinstance(raw_events, str):
            return [p.strip() for p in raw_events.split(",") if p.strip()]
        if isinstance(raw_events, (list, tuple)):
            out: list[str] = []
            for item in raw_events:
                if item is not None:
                    for part in str(item).split(","):
                        cleaned = part.strip()
                        if cleaned:
                            out.append(cleaned)
            return out
        raise ValueError("Parameter 'events' must be a list of event strings")

    def _fire_hooks_best_effort(self, event: str, payload: dict[str, Any]) -> None:
        if not hasattr(self.store, "list_hooks"):
            return
        try:
            from agent_swarm.runner import fire_lifecycle_hooks

            fire_lifecycle_hooks(
                self.store,
                event,
                payload,
                repo_root=self.repo_root,
            )
        except Exception as exc:
            print(f"[agent-swarm] lifecycle hook {event!r} error: {exc}", file=sys.stderr)

    def _action_hook(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_op = str(args.get("op") or "list").strip().lower()
        op_aliases = {"create": "add", "show": "get"}
        op = op_aliases.get(raw_op, raw_op)
        if op not in VALID_HOOK_OPS:
            raise ValueError(
                f"Invalid hook op {raw_op!r}; expected one of {', '.join(VALID_HOOK_OPS)}"
            )

        raw_hid = (
            args.get("hook_id")
            if args.get("hook_id") is not None
            else (args.get("id") if args.get("id") is not None else args.get("name"))
        )
        hook_id: Optional[str] = (
            str(raw_hid).strip()
            if raw_hid is not None and str(raw_hid).strip()
            else None
        )

        if op in ("add", "update", "enable", "disable", "delete", "test"):
            caller_member = self.store.get_member(self.caller)
            if (
                not self._is_privileged_caller()
                and caller_member is not None
                and caller_member.mode == "spawn"
            ):
                raise SwarmPermissionError(
                    "Only coordinator or human operator can manage or trigger lifecycle hooks"
                )

        if op == "add":
            events = self._normalize_hook_events(args.get("events"))
            if not events and args.get("event") is not None:
                events = self._normalize_hook_events(args.get("event"))
            if not events:
                raise ValueError("Parameter 'events' is required for hook op='add'")
            kind = str(args.get("kind") or "").strip().lower()
            if not kind:
                raise ValueError("Parameter 'kind' ('http' or 'command') is required for hook op='add'")
            target = str(args.get("target") or "").strip()
            if not target:
                raise ValueError("Parameter 'target' is required for hook op='add'")
            secret = str(args.get("secret") or "")
            enabled = True if args.get("enabled") is None else bool(args.get("enabled"))
            raw_timeout = (
                args.get("timeout_sec")
                if args.get("timeout_sec") is not None
                else args.get("timeout")
            )
            timeout_sec = float(10.0 if raw_timeout is None else raw_timeout)

            rec = self.store.add_hook(
                hook_id,
                events=events,
                kind=kind,
                target=target,
                secret=secret,
                enabled=enabled,
                timeout_sec=timeout_sec,
            )
            return {
                "ok": True,
                "action": "hook",
                "op": "add",
                "hook": rec.to_dict(),
            }

        if op == "list":
            raw_ev = args.get("event")
            ev_filter = (
                str(raw_ev).strip()
                if raw_ev is not None and str(raw_ev).strip()
                else None
            )
            enabled_only = bool(args.get("enabled_only", False))
            hooks = [
                h.to_dict()
                for h in self.store.list_hooks(event=ev_filter, enabled_only=enabled_only)
            ]
            return {
                "ok": True,
                "action": "hook",
                "op": "list",
                "hooks": hooks,
                "count": len(hooks),
            }

        if op == "get":
            if not hook_id:
                raise ValueError("Parameter 'hook_id' is required for hook op='get'")
            rec = self.store.get_hook(hook_id)
            if rec is None:
                raise ValueError(f"Unknown hook: {hook_id}")
            return {
                "ok": True,
                "action": "hook",
                "op": "get",
                "hook": rec.to_dict(),
            }

        if op in ("update", "enable", "disable"):
            if not hook_id:
                raise ValueError(f"Parameter 'hook_id' is required for hook op={op!r}")
            fields: dict[str, Any] = {}
            if op == "enable":
                fields["enabled"] = True
            elif op == "disable":
                fields["enabled"] = False
            else:
                if "events" in args and args.get("events") is not None:
                    fields["events"] = self._normalize_hook_events(args["events"]) or []
                if "kind" in args and args.get("kind") is not None:
                    fields["kind"] = str(args["kind"]).strip().lower()
                if "target" in args and args.get("target") is not None:
                    fields["target"] = str(args["target"]).strip()
                if "secret" in args and args.get("secret") is not None:
                    fields["secret"] = str(args["secret"])
                if "enabled" in args and args.get("enabled") is not None:
                    fields["enabled"] = bool(args["enabled"])
                if "timeout_sec" in args and args.get("timeout_sec") is not None:
                    fields["timeout_sec"] = float(args["timeout_sec"])
                elif "timeout" in args and args.get("timeout") is not None:
                    fields["timeout_sec"] = float(args["timeout"])
            rec = self.store.update_hook(hook_id, **fields)
            return {
                "ok": True,
                "action": "hook",
                "op": op,
                "hook": rec.to_dict(),
            }

        if op == "delete":
            if not hook_id:
                raise ValueError("Parameter 'hook_id' is required for hook op='delete'")
            deleted = bool(self.store.delete_hook(hook_id))
            return {
                "ok": True,
                "action": "hook",
                "op": "delete",
                "hook_id": hook_id,
                "deleted": deleted,
            }

        if op == "test":
            test_event = str(args.get("event") or "on_done").strip() or "on_done"
            from agent_swarm.runner import fire_lifecycle_hooks

            deliveries = fire_lifecycle_hooks(
                self.store,
                test_event,
                {"test": True, "hook_id": hook_id},
                repo_root=self.repo_root,
                hook_id=hook_id,
            )
            return {
                "ok": True,
                "action": "hook",
                "op": "test",
                "event": test_event,
                "hook_id": hook_id,
                "deliveries": deliveries,
                "count": len(deliveries),
            }

        if op == "deliveries":
            raw_limit = args.get("limit", 50)
            limit = max(1, int(50 if raw_limit is None else raw_limit))
            deliveries = self.store.list_hook_deliveries(hook_id=hook_id, limit=limit)
            return {
                "ok": True,
                "action": "hook",
                "op": "deliveries",
                "hook_id": hook_id,
                "deliveries": deliveries,
                "count": len(deliveries),
            }

        raise ValueError(f"Unsupported hook op: {op}")

    def _action_benchmark(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_msgs = (
            args.get("message_count")
            if args.get("message_count") is not None
            else args.get("messages", 200)
        )
        message_count = int(200 if raw_msgs is None else raw_msgs)
        raw_readers = (
            args.get("reader_threads")
            if args.get("reader_threads") is not None
            else args.get("readers", 4)
        )
        reader_threads = int(4 if raw_readers is None else raw_readers)
        bench = self.store.run_micro_benchmark(
            message_count=message_count,
            reader_threads=reader_threads,
        )
        resp = dict(bench)
        resp.setdefault("ok", True)
        resp["action"] = "benchmark"
        return resp

    @staticmethod
    def _normalize_memory_tags(raw_tags: Any) -> Optional[list[str]]:
        if raw_tags is None:
            return None
        if isinstance(raw_tags, str):
            return [p.strip() for p in raw_tags.split(",") if p.strip()]
        if isinstance(raw_tags, (list, tuple)):
            out: list[str] = []
            seen: set[str] = set()
            for item in raw_tags:
                if item is not None:
                    for part in str(item).split(","):
                        cleaned = part.strip()
                        if cleaned and cleaned not in seen:
                            seen.add(cleaned)
                            out.append(cleaned)
            return out
        raise ValueError("Parameter 'tags' must be a list of tag strings")

    def _action_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_op = str(args.get("op") or "list").strip().lower()
        op_aliases = {"put": "set", "show": "get"}
        op = op_aliases.get(raw_op, raw_op)
        if op not in VALID_MEMORY_OPS:
            raise ValueError(
                f"Invalid memory op {raw_op!r}; expected one of {', '.join(VALID_MEMORY_OPS)}"
            )

        raw_key = args.get("key") if args.get("key") is not None else args.get("name")
        key_str: Optional[str] = (
            str(raw_key).strip()
            if raw_key is not None and str(raw_key).strip()
            else None
        )
        raw_ns = args.get("namespace")
        ns_val: Optional[str] = (
            str(raw_ns).strip()
            if raw_ns is not None and str(raw_ns).strip()
            else None
        )

        if op == "set":
            if not key_str:
                raise ValueError("Parameter 'key' is required for memory op='set'")
            if args.get("value") is None:
                raise ValueError("Parameter 'value' is required for memory op='set'")
            val_str = str(args.get("value"))
            namespace = ns_val or "global"
            tags = self._normalize_memory_tags(args.get("tags"))
            pinned: Optional[bool] = (
                bool(args["pinned"])
                if ("pinned" in args and args.get("pinned") is not None)
                else None
            )
            raw_seq = args.get("source_seq")
            source_seq: Optional[int] = (
                int(raw_seq)
                if raw_seq is not None and str(raw_seq).strip() != ""
                else None
            )
            author = str(args.get("author") or "").strip() or self.caller
            rec = self.store.set_memory(
                key_str,
                val_str,
                namespace=namespace,
                author=author,
                tags=tags,
                pinned=pinned,
                source_seq=source_seq,
            )
            return {
                "ok": True,
                "action": "memory",
                "op": "set",
                "entry": rec.to_dict(),
            }

        if op == "get":
            if not key_str:
                raise ValueError("Parameter 'key' is required for memory op='get'")
            namespace = ns_val or "global"
            rec = self.store.get_memory(key_str, namespace=namespace)
            return {
                "ok": True,
                "action": "memory",
                "op": "get",
                "found": rec is not None,
                "entry": rec.to_dict() if rec is not None else None,
            }

        if op == "list":
            ns_filter = None if ns_val in (None, "", "*") else ns_val
            pinned_only = bool(args.get("pinned") or args.get("pinned_only"))
            raw_tag = args.get("tag")
            tag_filter = (
                str(raw_tag).strip()
                if raw_tag is not None and str(raw_tag).strip()
                else None
            )
            raw_limit = args.get("limit", 100)
            limit = max(1, int(100 if raw_limit is None else raw_limit))
            entries = [
                m.to_dict()
                for m in self.store.list_memory(
                    namespace=ns_filter,
                    pinned_only=pinned_only,
                    tag=tag_filter,
                    limit=limit,
                )
            ]
            return {
                "ok": True,
                "action": "memory",
                "op": "list",
                "entries": entries,
                "count": len(entries),
            }

        if op == "search":
            q = str(args.get("query") or args.get("q") or "").strip()
            if not q:
                raise ValueError("Parameter 'query' is required for memory op='search'")
            ns_filter = None if ns_val in (None, "", "*") else ns_val
            raw_limit = args.get("limit", 100)
            limit = max(1, int(100 if raw_limit is None else raw_limit))
            entries = [
                m.to_dict()
                for m in self.store.search_memory(
                    q,
                    namespace=ns_filter,
                    limit=limit,
                )
            ]
            return {
                "ok": True,
                "action": "memory",
                "op": "search",
                "query": q,
                "entries": entries,
                "count": len(entries),
            }

        if op == "delete":
            if not key_str:
                raise ValueError("Parameter 'key' is required for memory op='delete'")
            namespace = ns_val or "global"
            deleted = bool(self.store.delete_memory(key_str, namespace=namespace))
            return {
                "ok": True,
                "action": "memory",
                "op": "delete",
                "namespace": namespace,
                "key": key_str,
                "deleted": deleted,
            }

        raise ValueError(f"Unsupported memory op: {op}")

    def _action_export(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.runner import export_swarm_report

        fmt = str(args.get("format") or args.get("fmt") or "markdown").strip().lower()
        raw_out = args.get("output_path") or args.get("output") or args.get("path")
        output_path: Optional[Path] = None
        if raw_out is not None and str(raw_out).strip():
            cand = Path(str(raw_out).strip()).expanduser()
            output_path = cand.resolve() if cand.is_absolute() else (self.repo_root / cand).resolve()

        exported = export_swarm_report(self.store, fmt=fmt, output_path=output_path)
        resp = dict(exported)
        resp.setdefault("ok", True)
        resp["action"] = "export"
        return resp

    def _action_swarms(self, args: dict[str, Any]) -> dict[str, Any]:
        from agent_swarm.runner import discover_swarms

        prune = (
            bool(args.get("prune"))
            if "prune" in args and args.get("prune") is not None
            else True
        )
        registry_path = args.get("registry_path")
        swarms = discover_swarms(
            registry_path=registry_path,
            prune_missing=prune,
        )
        return {
            "ok": True,
            "action": "swarms",
            "current_db": str(self.store.db_path),
            "swarms": swarms,
            "count": len(swarms),
        }

    def _action_auth(self, args: dict[str, Any]) -> dict[str, Any]:
        op = str(args.get("op") or "status").strip().lower()
        if op not in VALID_AUTH_OPS:
            raise ValueError(
                f"Invalid auth op {op!r}; expected one of {', '.join(VALID_AUTH_OPS)}"
            )
        if op in ("enable", "rotate", "disable") and not self._is_privileged_caller():
            raise SwarmPermissionError(
                "Only coordinator or human operator can modify Bearer authentication settings"
            )

        reveal = bool(args.get("reveal", False))
        tok: Optional[str] = None
        if op == "enable":
            self.store.set_auth_enabled(True)
            tok = self.store.ensure_auth_token(rotate=False)
        elif op == "rotate":
            self.store.set_auth_enabled(True)
            tok = self.store.ensure_auth_token(rotate=True)
        elif op == "disable":
            self.store.set_auth_enabled(False)
            tok = self.store.get_auth_token()
        else:
            tok = self.store.get_auth_token()

        enabled = self.store.is_auth_enabled()
        if tok:
            shown_tok: Optional[str] = (
                tok
                if (reveal or op in ("enable", "rotate"))
                else (f"{tok[:6]}...{tok[-4:]}" if len(tok) > 12 else "***")
            )
        else:
            shown_tok = None

        return {
            "ok": True,
            "action": "auth",
            "op": op,
            "auth_enabled": enabled,
            "has_token": bool(tok),
            "token": shown_tok,
        }

    def _unique_member_name(self, base_name: str) -> str:
        if self.store.get_member(base_name) is None:
            return base_name
        idx = 2
        while True:
            candidate = f"{base_name}-{idx}"
            if self.store.get_member(candidate) is None:
                return candidate
            idx += 1

    def _action_preset(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_preset = str(args.get("preset") or args.get("name") or "").strip().lower()
        op_override = str(args.get("op") or "").strip().lower()

        if not raw_preset or raw_preset == "list" or op_override == "list":
            presets_list: list[dict[str, Any]] = []
            for key, spec in PRESETS.items():
                presets_list.append(
                    {
                        "name": key,
                        "id": key,
                        "title": spec["title"],
                        "description": spec["description"],
                        "channels": list(spec["channels"]),
                        "workers": [
                            {
                                "name": w["name"],
                                "role": w["role"],
                                "driver": w["default_driver"],
                                "workspace": w["workspace"],
                                "channels": list(w["channels"]),
                                "task_title": w["task_title"],
                            }
                            for w in spec["workers"]
                        ],
                    }
                )
            return {
                "ok": True,
                "action": "preset",
                "op": "list",
                "presets": presets_list,
            }

        if raw_preset not in PRESETS:
            raise ValueError(
                f"Unknown preset {raw_preset!r}; available presets: {', '.join(PRESETS.keys())}"
            )

        task = str(args.get("task") or args.get("brief") or "").strip()
        if not task:
            raise ValueError(f"Parameter 'task' is required when applying preset {raw_preset!r}")

        author_driver = str(args.get("author_driver") or "").strip().lower() or None
        verifier_driver = str(args.get("verifier_driver") or "").strip().lower() or None
        single_driver = str(args.get("driver") or "").strip().lower() or None

        for drv_label, drv_val in (
            ("author_driver", author_driver),
            ("verifier_driver", verifier_driver),
            ("driver", single_driver),
        ):
            if drv_val is not None and drv_val not in VALID_DRIVERS:
                raise ValueError(
                    f"Invalid {drv_label} {drv_val!r}; expected one of {', '.join(VALID_DRIVERS)}"
                )

        spec = PRESETS[raw_preset]

        if not self.store.get_title().strip():
            short_task = task if len(task) <= 64 else (task[:61] + "...")
            self.store.set_title(f"{spec['title']} — {short_task}")

        existing_channels = {c.name: c for c in self.store.list_channels(include_archived=True)}
        created_channels: list[dict[str, Any]] = []
        for ch_spec in spec["channels"]:
            ch_name = ch_spec["name"]
            if ch_name not in existing_channels:
                rec = self.store.create_channel(
                    ch_name,
                    topic=ch_spec.get("topic", ""),
                    creator=self.caller,
                )
                existing_channels[ch_name] = rec
                created_channels.append(rec.to_dict())
            else:
                created_channels.append(existing_channels[ch_name].to_dict())

        name_map: dict[str, str] = {}
        resolved_specs: list[tuple[dict[str, Any], str, str]] = []
        for w_spec in spec["workers"]:
            actual_name = self._unique_member_name(w_spec["name"])
            name_map[w_spec["name"]] = actual_name
            if w_spec["role"] == "verifier":
                chosen_driver = verifier_driver or single_driver or w_spec["default_driver"]
            else:
                chosen_driver = author_driver or single_driver or w_spec["default_driver"]
            resolved_specs.append((w_spec, actual_name, chosen_driver))

        plan_obj: dict[str, Any] = {
            "preset": raw_preset,
            "goal": {
                "title": spec["title"],
                "line": task,
            },
            "tasks": [
                {
                    "id": f"task-{idx}",
                    "title": w_spec["task_title"],
                    "owner": actual_name,
                    "role": w_spec["role"],
                    "driver": chosen_driver,
                    "workspace": w_spec["workspace"],
                    "status": "working",
                }
                for idx, (w_spec, actual_name, chosen_driver) in enumerate(resolved_specs, start=1)
            ],
            "threads": [
                {
                    "name": t_spec["name"],
                    "channel": t_spec["channel"],
                    "workers": [name_map.get(w, w) for w in t_spec["workers"]],
                    "status": "working",
                }
                for t_spec in spec["threads"]
            ],
        }
        self.store.set_plan(plan_obj)

        fmt_vars: dict[str, str] = {"task": task}
        fmt_vars.update(name_map)

        added_members: list[dict[str, Any]] = []
        for w_spec, actual_name, chosen_driver in resolved_specs:
            rendered_brief = w_spec["brief_template"].format(**fmt_vars)
            non_main_channels = [ch for ch in w_spec["channels"] if ch != "main"]
            add_res = self._action_add(
                {
                    "name": actual_name,
                    "driver": chosen_driver,
                    "workspace": w_spec["workspace"],
                    "channels": non_main_channels,
                    "brief": rendered_brief,
                }
            )
            added_members.extend(add_res.get("added", []))

        svc = self._ensure_services()
        return {
            "ok": True,
            "action": "preset",
            "op": "apply",
            "preset": raw_preset,
            "title": self.store.get_title(),
            "channels": created_channels,
            "plan": plan_obj,
            "added": added_members,
            "members": added_members,
            "count": len(added_members),
            "head_seq": self.store.head_seq(),
            "runner_pid": svc["runner_pid"],
            "web_url": svc["web_url"],
            "open_board": svc["open_board"],
        }

    def _action_model(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_quota_fb = args.get("quota_fallback")
        if raw_quota_fb is not None:
            fb_parts = [p.strip().lower() for p in str(raw_quota_fb).split(",") if p.strip()]
            for drv in fb_parts:
                if drv not in VALID_DRIVERS:
                    raise ValueError(
                        f"Invalid driver {drv!r} in quota_fallback; expected {', '.join(VALID_DRIVERS)}"
                    )
            self.store.set_meta("quota_fallback", ",".join(fb_parts))

        raw_driver = args.get("driver")
        new_driver: Optional[str] = (
            str(raw_driver).strip().lower()
            if raw_driver is not None and str(raw_driver).strip()
            else None
        )
        if new_driver is not None and new_driver not in VALID_DRIVERS:
            raise ValueError(
                f"Invalid driver {new_driver!r}; expected one of {', '.join(VALID_DRIVERS)}"
            )

        has_explicit_model = "model" in args and args.get("model") is not None
        raw_model = args.get("model")
        resolved_model: Optional[str] = (
            str(raw_model).strip() if raw_model is not None and str(raw_model).strip() else None
        )

        raw_name = str(args.get("name") or "").strip()
        if not raw_name and new_driver is None and not has_explicit_model and raw_quota_fb is not None:
            return {
                "ok": True,
                "action": "model",
                "driver": None,
                "model": None,
                "quota_fallback": self.store.get_meta("quota_fallback") or "",
                "updated": [],
                "count": 0,
            }

        target = raw_name or self.caller
        if (
            resolved_model is None
            and new_driver is None
            and raw_quota_fb is None
            and not self._is_privileged_caller()
        ):
            caller_rec = self.store.get_member(self.caller)
            if caller_rec is not None and caller_rec.model:
                resolved_model = caller_rec.model

        if target == "coordinator" and self.store.get_member("coordinator") is None:
            if not self._is_privileged_caller():
                raise SwarmPermissionError("Only coordinator can switch coordinator's model")
            if new_driver is not None:
                self.store.set_meta("coordinator_driver", new_driver)
            if has_explicit_model or new_driver is not None or raw_quota_fb is None:
                self.store.set_meta("coordinator_model", resolved_model or "")
            return {
                "ok": True,
                "action": "model",
                "driver": new_driver,
                "model": resolved_model,
                "quota_fallback": self.store.get_meta("quota_fallback") or "",
                "updated": [
                    {
                        "name": "coordinator",
                        "driver": new_driver or self.store.get_meta("coordinator_driver") or "codex",
                        "model": resolved_model,
                    }
                ],
                "count": 1,
            }

        candidates = []
        if target == "all":
            for m in self.store.list_members(include_killed=False):
                if self._is_privileged_caller() or m.added_by == self.caller:
                    candidates.append(m)
        else:
            exact = self.store.get_member(target)
            if exact is not None:
                if exact.status == "killed":
                    raise ValueError(f"Cannot switch model of killed member {target!r}")
                if (
                    not self._is_privileged_caller()
                    and self.caller != exact.name
                    and exact.added_by != self.caller
                ):
                    raise SwarmPermissionError(
                        f"Caller {self.caller!r} cannot switch model of {exact.name!r}"
                    )
                candidates.append(exact)
            else:
                group_pattern = re.compile(rf"^{re.escape(target)}-\d+$")
                group_matches = [
                    m
                    for m in self.store.list_members(include_killed=False)
                    if group_pattern.match(m.name)
                ]
                if not group_matches:
                    raise ValueError(f"Unknown member or group: {target}")
                for m in group_matches:
                    if not self._is_privileged_caller() and m.added_by != self.caller:
                        raise SwarmPermissionError(
                            f"Caller {self.caller!r} cannot switch model of {m.name!r}"
                        )
                candidates.extend(group_matches)

        updated: list[dict[str, Any]] = []
        for m in candidates:
            if new_driver is not None and new_driver != m.driver:
                self.store.record_handoff(
                    m.name,
                    m.driver,
                    m.model,
                    m.session_id,
                    reason="driver_switch",
                )
                next_mode = "external" if new_driver == "external" else "spawn"
                rec = self.store.update_member(
                    m.name,
                    driver=new_driver,
                    mode=next_mode,
                    session_id=None,
                    model=resolved_model,
                )
                updated.append(rec.to_dict())
            else:
                update_fields: dict[str, Any] = {}
                if new_driver is not None:
                    update_fields["driver"] = new_driver
                if has_explicit_model or (new_driver is None and raw_quota_fb is None):
                    update_fields["model"] = resolved_model
                if update_fields:
                    rec = self.store.update_member(m.name, **update_fields)
                    updated.append(rec.to_dict())
                else:
                    updated.append(m.to_dict())

        return {
            "ok": True,
            "action": "model",
            "driver": new_driver,
            "model": resolved_model,
            "quota_fallback": self.store.get_meta("quota_fallback") or "",
            "updated": updated,
            "count": len(updated),
        }

    def _action_title(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_title = args.get("title")
        if raw_title is None:
            return {
                "ok": True,
                "action": "title",
                "title": self.store.get_title(),
            }
        caller_member = self.store.get_member(self.caller)
        if (
            not self._is_privileged_caller()
            and caller_member is not None
            and caller_member.mode == "spawn"
        ):
            raise SwarmPermissionError("Only coordinator can set the swarm title")
        title_str = str(raw_title).strip()
        self.store.set_title(title_str)
        return {
            "ok": True,
            "action": "title",
            "title": self.store.get_title(),
        }

    def _action_channel(self, args: dict[str, Any]) -> dict[str, Any]:
        op = str(args.get("op") or "list").strip().lower()
        if op not in VALID_CHANNEL_OPS:
            raise ValueError(
                f"Invalid channel op {op!r}; expected one of {', '.join(VALID_CHANNEL_OPS)}"
            )

        if op == "list":
            include_archived = bool(args.get("include_archived", True))
            channels = [
                c.to_dict() for c in self.store.list_channels(include_archived=include_archived)
            ]
            return {
                "ok": True,
                "action": "channel",
                "op": "list",
                "channels": channels,
            }

        raw_channel = args.get("channel")
        raw_name = args.get("name")
        raw_member = args.get("member")

        if op in ("subscribe", "unsubscribe"):
            if raw_channel and raw_name and not raw_member:
                ch_name = str(raw_channel).strip().lstrip("#")
                target_member = str(raw_name).strip()
            else:
                ch_name = str(raw_channel or raw_name or "").strip().lstrip("#")
                target_member = str(raw_member or self.caller).strip()
            if not ch_name:
                raise ValueError(f"Channel name is required for channel op={op!r}")
            if op == "subscribe":
                self.store.subscribe(ch_name, target_member)
            else:
                self.store.unsubscribe(ch_name, target_member)
            return {
                "ok": True,
                "action": "channel",
                "op": op,
                "channel": ch_name,
                "member": target_member,
            }

        ch_name = str(raw_channel or raw_name or "").strip().lstrip("#")
        if not ch_name:
            raise ValueError(f"Channel name is required for channel op={op!r}")

        if op == "create":
            topic = str(args.get("topic") or "")
            record = self.store.create_channel(ch_name, topic=topic, creator=self.caller)
            if raw_member:
                self.store.subscribe(ch_name, str(raw_member).strip())
                for c in self.store.list_channels(include_archived=True):
                    if c.name == ch_name:
                        record = c
                        break
            return {
                "ok": True,
                "action": "channel",
                "op": "create",
                "channel": record.to_dict(),
            }

        if op == "archive":
            self.store.archive_channel(ch_name)
            return {
                "ok": True,
                "action": "channel",
                "op": "archive",
                "channel": ch_name,
            }

        raise ValueError(f"Unsupported channel op: {op}")

    def _action_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        plan_obj = args.get("plan")
        if plan_obj is not None:
            if not isinstance(plan_obj, dict):
                raise ValueError("Parameter 'plan' must be a JSON object")
            self.store.set_plan(plan_obj)
        return {
            "ok": True,
            "action": "plan",
            "plan": self.store.get_plan(),
        }

    # ------------------------------------------------------------------
    # Tool: post_message
    # ------------------------------------------------------------------

    def handle_post_message(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_text = args.get("text")
        if raw_text is None or not str(raw_text).strip():
            raise ValueError("Parameter 'text' is required and cannot be empty")
        text = str(raw_text)
        channel = str(args.get("channel") or "main").strip().lstrip("#") or "main"
        sender = str(args.get("sender") or "").strip() or self.caller

        msg = self.store.post_message(sender=sender, text=text, channel=channel)

        if sender == "coordinator" and "[done]" in re.sub(r"`[^`]*`", "", text).lower():
            for cursor_key in ("last_on_done_hook_seq", "hook_done_cursor"):
                raw_prev = self.store.get_meta(cursor_key)
                prev_seq = int(raw_prev) if raw_prev and raw_prev.isdigit() else 0
                if msg.seq > prev_seq:
                    self.store.set_meta(cursor_key, str(msg.seq))
            self._fire_hooks_best_effort("on_done", {"message": msg.to_dict()})

        if self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()

        return {
            "ok": True,
            "seq": msg.seq,
            "message": msg.to_dict(),
            "head_seq": self.store.head_seq(),
        }

    # ------------------------------------------------------------------
    # Tool: read_board
    # ------------------------------------------------------------------

    def _advance_external_cursor(self, viewer: str, max_seq: int) -> None:
        if max_seq <= 0:
            return
        member = self.store.get_member(viewer)
        if member is not None and member.mode == "external" and max_seq > member.last_seen_seq:
            self.store.update_member(viewer, last_seen_seq=max_seq)

    def handle_read_board(self, args: dict[str, Any]) -> dict[str, Any]:
        since = int(args.get("since", 0) or 0)
        raw_seqs = args.get("seqs")
        seqs: Optional[list[int]] = None
        if raw_seqs is not None:
            if isinstance(raw_seqs, (list, tuple)):
                seqs = [int(s) for s in raw_seqs]
            elif isinstance(raw_seqs, str):
                seqs = [int(p.strip()) for p in raw_seqs.split(",") if p.strip()]
            else:
                raise ValueError("Parameter 'seqs' must be a list of integers")

        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        mentions_only = bool(args.get("mentions_only", False))
        limit = int(args.get("limit", 200) or 200)
        viewer = str(args.get("viewer") or "").strip() or self.caller

        raw_query = args.get("query")
        query_str = str(raw_query).strip() if raw_query is not None and str(raw_query).strip() else None
        if query_str is not None:
            results = self.store.search_messages(
                query_str,
                channel=channel,
                limit=limit,
            )
            matched_messages = [
                r["message"] for r in results if isinstance(r, dict) and r.get("message")
            ]
            return {
                "ok": True,
                "query": query_str,
                "results": results,
                "messages": matched_messages,
                "count": len(results),
                "head_seq": self.store.head_seq(),
            }

        messages = self.store.read_messages(
            since=since,
            seqs=seqs,
            channel=channel,
            viewer=viewer,
            mentions_only=mentions_only,
            limit=limit,
        )
        if messages and seqs is None:
            self._advance_external_cursor(viewer, messages[-1].seq)
        head = self.store.head_seq()
        next_since = messages[-1].seq if (messages and seqs is None) else since
        resp: dict[str, Any] = {
            "ok": True,
            "messages": [m.to_dict() for m in messages],
            "count": len(messages),
            "since": since,
            "next_since": next_since,
            "head_seq": head,
        }
        if seqs is not None:
            resp["seqs"] = seqs
        return resp

    # ------------------------------------------------------------------
    # Tool: swarm_wait
    # ------------------------------------------------------------------

    def handle_swarm_wait(self, args: dict[str, Any]) -> dict[str, Any]:
        since = int(args.get("since", 0) or 0)
        mentions_only = (
            bool(args.get("mentions_only"))
            if "mentions_only" in args and args.get("mentions_only") is not None
            else True
        )
        raw_channel = args.get("channel")
        channel: Optional[str] = None
        if raw_channel is not None and str(raw_channel).strip():
            cleaned = str(raw_channel).strip()
            channel = "*" if cleaned == "*" else cleaned.lstrip("#")
        raw_timeout = args.get("timeout", 120.0)
        timeout = float(120.0 if raw_timeout is None else raw_timeout)
        viewer = str(args.get("viewer") or "").strip() or self.caller

        if self.auto_daemon and self._has_spawn_members():
            self._ensure_runner_only()

        messages = self.store.wait_for_messages(
            since=since,
            viewer=viewer,
            mentions_only=mentions_only,
            channel=channel,
            timeout=timeout,
        )
        if messages:
            self._advance_external_cursor(viewer, messages[-1].seq)
        head = self.store.head_seq()
        next_since = messages[-1].seq if messages else since
        return {
            "ok": True,
            "woke": len(messages) > 0,
            "timed_out": len(messages) == 0,
            "messages": [m.to_dict() for m in messages],
            "count": len(messages),
            "since": since,
            "next_since": next_since,
            "head_seq": head,
        }
