/* Agent Swarm · Live Observability, Visual Timeline, Steer/Interrupt & Cross-Driver Console (v0.3) */
(function () {
  "use strict";

  const FALLBACK_PRESETS = [
    {
      name: "codex-claude-cross",
      title: "Codex + Claude Cross-Verification",
      description: "Codex implementer in isolated Git worktree paired with independent Claude Code verifier.",
      workers: ["implementer (codex · worktree)", "verifier (claude · inherit)"],
    },
    {
      name: "parallel-fullstack",
      title: "Parallel Full-Stack Worktrees",
      description: "Disjoint backend & frontend worktree authors coordinated on #dev with dedicated verifier.",
      workers: ["backend (worktree)", "frontend (worktree)", "verifier (inherit)"],
    },
    {
      name: "review-council",
      title: "Multi-Model Review Council",
      description: "Architecture reviewer (Codex) + Security reviewer (Claude) + Synthesizer on #review.",
      workers: ["arch-reviewer", "security-reviewer", "synthesizer"],
    },
  ];

  const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|svg)$/i;

  const state = {
    version: "1.5.0",
    title: "Untitled Swarm",
    dbPath: "",
    headSeq: 0,
    plan: null,
    members: [],
    channels: [],
    stall: null,
    timelineCount: 0,
    totalTurns: 0,
    telemetry: null,
    benchmarkResult: null,
    benchmarkRunning: false,
    checkpointCount: 0,
    checkpoints: [],
    confirmRestoreCp: null,
    confirmRestoreTimer: null,
    hookCount: 0,
    hooks: [],
    hookDeliveries: [],
    memoryCount: 0,
    pinnedMemoryCount: 0,
    memoryEntries: [],
    memorySearchTimer: null,
    policies: {},
    scopeCollisions: [],
    authRequired: false,
    authToken: "",
    mcpUrl: "",
    hubClient: "codex",
    discoveredSwarms: [],
    ftsTimer: null,
    taskCounts: {},
    taskGraph: { tasks: [], edges: [], layers: [], counts: {} },
    quotaFallback: "",
    timelineItems: [],
    overviewTab: "plan", // "plan" | "tasks" | "timeline" | "stats"
    messages: [],
    messagesBySeq: new Map(),
    activeChannel: "*",
    filterQuery: "",
    showKilled: true,
    drawerOpen: true,
    autoScroll: true,
    unreadByChannel: {},
    confirmKillAgent: null,
    confirmKillTimer: null,
    eventSource: null,
    sseCursor: 0,

    // Worker Inspector State
    inspectorOpen: false,
    inspectorWorker: null,
    inspectorTab: "diff",
    inspectorDiffData: null,
    inspectorMergeCheck: null,
    logPollTimer: null,
    logAutoScroll: true,

    // Media Lightbox State
    lightboxSeq: null,

    // Presets Modal State
    presets: FALLBACK_PRESETS,
    selectedPreset: "codex-claude-cross",
  };

  // DOM References
  const el = {
    html: document.documentElement,
    workspaceGrid: document.getElementById("workspaceGrid"),
    versionPill: document.getElementById("versionPill"),
    swarmTitleText: document.getElementById("swarmTitleText"),
    titleDisplayBtn: document.getElementById("titleDisplayBtn"),
    titleEditForm: document.getElementById("titleEditForm"),
    titleInput: document.getElementById("titleInput"),
    titleCancelBtn: document.getElementById("titleCancelBtn"),
    headSeqPill: document.getElementById("headSeqPill"),
    sseStatusPill: document.getElementById("sseStatusPill"),
    sseStatusText: document.getElementById("sseStatusText"),
    countWorking: document.getElementById("countWorking"),
    countWaiting: document.getElementById("countWaiting"),
    countKilled: document.getElementById("countKilled"),
    stallBadge: document.getElementById("stallBadge"),
    stallBadgeText: document.getElementById("stallBadgeText"),
    openPresetsBtn: document.getElementById("openPresetsBtn"),
    openConfigBtn: document.getElementById("openConfigBtn"),
    openHubBtn: document.getElementById("openHubBtn"),
    openDoctorBtn: document.getElementById("openDoctorBtn"),
    joinNameInput: document.getElementById("joinNameInput"),
    copyJoinBtn: document.getElementById("copyJoinBtn"),
    copyJoinLabel: document.getElementById("copyJoinLabel"),
    togglePlanBtn: document.getElementById("togglePlanBtn"),
    closeDrawerBtn: document.getElementById("closeDrawerBtn"),
    overviewTabPlan: document.getElementById("overviewTabPlan"),
    overviewTabTasks: document.getElementById("overviewTabTasks"),
    overviewTabTimeline: document.getElementById("overviewTabTimeline"),
    overviewTabStats: document.getElementById("overviewTabStats"),
    overviewTabMemory: document.getElementById("overviewTabMemory"),
    tasksCountBadge: document.getElementById("tasksCountBadge"),
    timelineCountBadge: document.getElementById("timelineCountBadge"),
    statsTurnsBadge: document.getElementById("statsTurnsBadge"),
    memoryCountBadge: document.getElementById("memoryCountBadge"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    themeIconMoon: document.getElementById("themeIconMoon"),
    themeIconSun: document.getElementById("themeIconSun"),
    toggleNewChannelBtn: document.getElementById("toggleNewChannelBtn"),
    newChannelForm: document.getElementById("newChannelForm"),
    newChannelName: document.getElementById("newChannelName"),
    newChannelTopic: document.getElementById("newChannelTopic"),
    cancelNewChannelBtn: document.getElementById("cancelNewChannelBtn"),
    channelList: document.getElementById("channelList"),
    rosterCount: document.getElementById("rosterCount"),
    showKilledToggle: document.getElementById("showKilledToggle"),
    rosterList: document.getElementById("rosterList"),
    dbPathLabel: document.getElementById("dbPathLabel"),
    activeChannelTitle: document.getElementById("activeChannelTitle"),
    activeChannelTopic: document.getElementById("activeChannelTopic"),
    ftsSearchForm: document.getElementById("ftsSearchForm"),
    ftsSearchInput: document.getElementById("ftsSearchInput"),
    searchResultsPanel: document.getElementById("searchResultsPanel"),
    searchResultsTitle: document.getElementById("searchResultsTitle"),
    closeSearchPanelBtn: document.getElementById("closeSearchPanelBtn"),
    searchResultsList: document.getElementById("searchResultsList"),
    messageFilterInput: document.getElementById("messageFilterInput"),
    messageStream: document.getElementById("messageStream"),
    emptyBoardState: document.getElementById("emptyBoardState"),
    jumpLatestBtn: document.getElementById("jumpLatestBtn"),
    mentionChips: document.getElementById("mentionChips"),
    composerForm: document.getElementById("composerForm"),
    senderSelect: document.getElementById("senderSelect"),
    targetChannelSelect: document.getElementById("targetChannelSelect"),
    composerInput: document.getElementById("composerInput"),
    sendMsgBtn: document.getElementById("sendMsgBtn"),
    planContent: document.getElementById("planContent"),
    tasksContent: document.getElementById("tasksContent"),
    dagCountsBar: document.getElementById("dagCountsBar"),
    dispatchReadyTasksBtn: document.getElementById("dispatchReadyTasksBtn"),
    toggleNewTaskBtn: document.getElementById("toggleNewTaskBtn"),
    newTaskForm: document.getElementById("newTaskForm"),
    newTaskId: document.getElementById("newTaskId"),
    newTaskChannel: document.getElementById("newTaskChannel"),
    newTaskTitle: document.getElementById("newTaskTitle"),
    newTaskAssignee: document.getElementById("newTaskAssignee"),
    newTaskVerifier: document.getElementById("newTaskVerifier"),
    newTaskDependsOn: document.getElementById("newTaskDependsOn"),
    newTaskDepPicks: document.getElementById("newTaskDepPicks"),
    newTaskDesc: document.getElementById("newTaskDesc"),
    createTaskSubmitBtn: document.getElementById("createTaskSubmitBtn"),
    cancelNewTaskBtn: document.getElementById("cancelNewTaskBtn"),
    taskDagLayers: document.getElementById("taskDagLayers"),
    timelineContent: document.getElementById("timelineContent"),
    statsContent: document.getElementById("statsContent"),
    statsKpiGrid: document.getElementById("statsKpiGrid"),
    statsWorkersList: document.getElementById("statsWorkersList"),
    benchmarkMessagesSelect: document.getElementById("benchmarkMessagesSelect"),
    benchmarkReadersSelect: document.getElementById("benchmarkReadersSelect"),
    runBenchmarkBtn: document.getElementById("runBenchmarkBtn"),
    benchmarkResultsGrid: document.getElementById("benchmarkResultsGrid"),
    exportHtmlBtn: document.getElementById("exportHtmlBtn"),
    exportMarkdownBtn: document.getElementById("exportMarkdownBtn"),
    exportJsonBtn: document.getElementById("exportJsonBtn"),
    checkpointsCountLabel: document.getElementById("checkpointsCountLabel"),
    createCheckpointForm: document.getElementById("createCheckpointForm"),
    checkpointLabelInput: document.getElementById("checkpointLabelInput"),
    checkpointIdInput: document.getElementById("checkpointIdInput"),
    createCheckpointBtn: document.getElementById("createCheckpointBtn"),
    checkpointRestoreGitToggle: document.getElementById("checkpointRestoreGitToggle"),
    checkpointSafetyToggle: document.getElementById("checkpointSafetyToggle"),
    checkpointsList: document.getElementById("checkpointsList"),
    hooksCountLabel: document.getElementById("hooksCountLabel"),
    createHookForm: document.getElementById("createHookForm"),
    hookKindSelect: document.getElementById("hookKindSelect"),
    hookIdInput: document.getElementById("hookIdInput"),
    hookTargetInput: document.getElementById("hookTargetInput"),
    hookEventsInput: document.getElementById("hookEventsInput"),
    hookSecretInput: document.getElementById("hookSecretInput"),
    createHookBtn: document.getElementById("createHookBtn"),
    hooksList: document.getElementById("hooksList"),
    hookDeliveriesList: document.getElementById("hookDeliveriesList"),
    compactBoardForm: document.getElementById("compactBoardForm"),
    compactKeepRecentInput: document.getElementById("compactKeepRecentInput"),
    compactPreserveMilestones: document.getElementById("compactPreserveMilestones"),
    compactSummaryInput: document.getElementById("compactSummaryInput"),
    compactSubmitBtn: document.getElementById("compactSubmitBtn"),
    statsRecentTurns: document.getElementById("statsRecentTurns"),
    memoryContent: document.getElementById("memoryContent"),
    memorySummaryPills: document.getElementById("memorySummaryPills"),
    toggleMemoryFormBtn: document.getElementById("toggleMemoryFormBtn"),
    memorySearchInput: document.getElementById("memorySearchInput"),
    memoryPinnedOnlyToggle: document.getElementById("memoryPinnedOnlyToggle"),
    memoryForm: document.getElementById("memoryForm"),
    memoryNamespaceInput: document.getElementById("memoryNamespaceInput"),
    memoryKeyInput: document.getElementById("memoryKeyInput"),
    memoryValueInput: document.getElementById("memoryValueInput"),
    memoryTagsInput: document.getElementById("memoryTagsInput"),
    memoryPinCheckbox: document.getElementById("memoryPinCheckbox"),
    saveMemorySubmitBtn: document.getElementById("saveMemorySubmitBtn"),
    cancelMemoryFormBtn: document.getElementById("cancelMemoryFormBtn"),
    memoryEntriesList: document.getElementById("memoryEntriesList"),

    // Inspector Drawer + v0.3 Control Deck
    inspectorBackdrop: document.getElementById("inspectorBackdrop"),
    inspectorDrawer: document.getElementById("inspectorDrawer"),
    inspectorStatusDot: document.getElementById("inspectorStatusDot"),
    inspectorAgentName: document.getElementById("inspectorAgentName"),
    inspectorStatusTag: document.getElementById("inspectorStatusTag"),
    inspectorDriverBadge: document.getElementById("inspectorDriverBadge"),
    inspectorWorkspaceBadge: document.getElementById("inspectorWorkspaceBadge"),
    closeInspectorBtn: document.getElementById("closeInspectorBtn"),
    inspectorSteerForm: document.getElementById("inspectorSteerForm"),
    inspectorSteerInput: document.getElementById("inspectorSteerInput"),
    inspectorInterruptBtn: document.getElementById("inspectorInterruptBtn"),
    inspectorModelForm: document.getElementById("inspectorModelForm"),
    inspectorDriverSelect: document.getElementById("inspectorDriverSelect"),
    inspectorModelInput: document.getElementById("inspectorModelInput"),
    inspectorQuotaFallbackInput: document.getElementById("inspectorQuotaFallbackInput"),
    applyModelSwitchBtn: document.getElementById("applyModelSwitchBtn"),
    tabBtnDiff: document.getElementById("tabBtnDiff"),
    tabBtnLogs: document.getElementById("tabBtnLogs"),
    inspectorDiffPane: document.getElementById("inspectorDiffPane"),
    inspectorLogsPane: document.getElementById("inspectorLogsPane"),
    diffSummaryPills: document.getElementById("diffSummaryPills"),
    recheckMergeBtn: document.getElementById("recheckMergeBtn"),
    refreshDiffBtn: document.getElementById("refreshDiffBtn"),
    requestRevisionBtn: document.getElementById("requestRevisionBtn"),
    forceMergeToggle: document.getElementById("forceMergeToggle"),
    mergeWorktreeBtn: document.getElementById("mergeWorktreeBtn"),
    mergeReadinessBanner: document.getElementById("mergeReadinessBanner"),
    guardrailsDeck: document.getElementById("guardrailsDeck"),
    scopeAuditBanner: document.getElementById("scopeAuditBanner"),
    guardrailsPolicyForm: document.getElementById("guardrailsPolicyForm"),
    policyOwnedPathsInput: document.getElementById("policyOwnedPathsInput"),
    policyVerifyCmdInput: document.getElementById("policyVerifyCmdInput"),
    savePolicyBtn: document.getElementById("savePolicyBtn"),
    runVerifyGateBtn: document.getElementById("runVerifyGateBtn"),
    verifyGateOutputBox: document.getElementById("verifyGateOutputBox"),
    diffInspectorBody: document.getElementById("diffInspectorBody"),
    logsMetaInfo: document.getElementById("logsMetaInfo"),
    liveLogPollToggle: document.getElementById("liveLogPollToggle"),
    logLinesSelect: document.getElementById("logLinesSelect"),
    refreshLogsBtn: document.getElementById("refreshLogsBtn"),
    terminalLogContainer: document.getElementById("terminalLogContainer"),
    workerLogPre: document.getElementById("workerLogPre"),

    // Presets Modal
    presetsModal: document.getElementById("presetsModal"),
    closePresetsModalBtn: document.getElementById("closePresetsModalBtn"),
    cancelPresetsModalBtn: document.getElementById("cancelPresetsModalBtn"),
    presetLaunchForm: document.getElementById("presetLaunchForm"),
    presetCardsGrid: document.getElementById("presetCardsGrid"),
    presetTaskInput: document.getElementById("presetTaskInput"),
    presetAuthorDriver: document.getElementById("presetAuthorDriver"),
    presetVerifierDriver: document.getElementById("presetVerifierDriver"),
    launchPresetBtn: document.getElementById("launchPresetBtn"),

    // Media Lightbox Modal
    mediaLightboxModal: document.getElementById("mediaLightboxModal"),
    mediaModalTitle: document.getElementById("mediaModalTitle"),
    mediaModalSubtitle: document.getElementById("mediaModalSubtitle"),
    mediaJumpMsgBtn: document.getElementById("mediaJumpMsgBtn"),
    closeMediaModalBtn: document.getElementById("closeMediaModalBtn"),
    mediaModalBody: document.getElementById("mediaModalBody"),

    // Doctor Modal (v0.4)
    doctorModal: document.getElementById("doctorModal"),
    refreshDoctorBtn: document.getElementById("refreshDoctorBtn"),
    doctorRepairBtn: document.getElementById("doctorRepairBtn"),
    closeDoctorModalBtn: document.getElementById("closeDoctorModalBtn"),
    doctorSummaryBar: document.getElementById("doctorSummaryBar"),
    doctorRepairedBanner: document.getElementById("doctorRepairedBanner"),
    doctorChecksList: document.getElementById("doctorChecksList"),
    doctorDriversList: document.getElementById("doctorDriversList"),

    // Config swarm.toml Modal (v0.4)
    configModal: document.getElementById("configModal"),
    closeConfigModalBtn: document.getElementById("closeConfigModalBtn"),
    reloadExportTomlBtn: document.getElementById("reloadExportTomlBtn"),
    copyConfigTomlBtn: document.getElementById("copyConfigTomlBtn"),
    downloadConfigTomlBtn: document.getElementById("downloadConfigTomlBtn"),
    validateConfigBtn: document.getElementById("validateConfigBtn"),
    applyConfigBtn: document.getElementById("applyConfigBtn"),
    configResultBanner: document.getElementById("configResultBanner"),
    configTomlTextarea: document.getElementById("configTomlTextarea"),

    // Multi-Swarm Hub & HTTP MCP Modal (v0.9)
    hubModal: document.getElementById("hubModal"),
    refreshHubBtn: document.getElementById("refreshHubBtn"),
    closeHubModalBtn: document.getElementById("closeHubModalBtn"),
    hubMcpUrlText: document.getElementById("hubMcpUrlText"),
    hubAuthStatusBadge: document.getElementById("hubAuthStatusBadge"),
    copyMcpUrlBtn: document.getElementById("copyMcpUrlBtn"),
    copyCodexHttpTomlBtn: document.getElementById("copyCodexHttpTomlBtn"),
    openAuthTokenModalBtn: document.getElementById("openAuthTokenModalBtn"),
    hubClientTabs: document.getElementById("hubClientTabs"),
    hubClientConfigPath: document.getElementById("hubClientConfigPath"),
    copyHubInstallCmdBtn: document.getElementById("copyHubInstallCmdBtn"),
    copyHubClientSnippetBtn: document.getElementById("copyHubClientSnippetBtn"),
    hubClientSnippetPre: document.getElementById("hubClientSnippetPre"),
    hubSdkSnippetPre: document.getElementById("hubSdkSnippetPre"),
    copyPythonSdkBtn: document.getElementById("copyPythonSdkBtn"),
    hubSwarmsList: document.getElementById("hubSwarmsList"),

    // Bearer Auth Unlock Modal (v0.9)
    authUnlockModal: document.getElementById("authUnlockModal"),
    closeAuthModalBtn: document.getElementById("closeAuthModalBtn"),
    authUnlockForm: document.getElementById("authUnlockForm"),
    authTokenInput: document.getElementById("authTokenInput"),
    authErrorBanner: document.getElementById("authErrorBanner"),
    clearAuthTokenBtn: document.getElementById("clearAuthTokenBtn"),
    saveAuthTokenBtn: document.getElementById("saveAuthTokenBtn"),

    toastContainer: document.getElementById("toastContainer"),
  };

  /* ---------- Utilities ---------- */

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function basenameOf(filePath) {
    const parts = String(filePath || "").split(/[\\/]/);
    return parts[parts.length - 1] || String(filePath || "");
  }

  const AGENT_PALETTE = [
    "#38bdf8",
    "#34d399",
    "#a78bfa",
    "#f472b6",
    "#fbbf24",
    "#2dd4bf",
    "#fb923c",
    "#60a5fa",
  ];

  function colorForSender(sender) {
    if (sender === "coordinator") return "var(--accent-indigo)";
    if (sender === "human") return "var(--accent-primary)";
    if (sender === "monitor") return "var(--status-working)";
    let hash = 0;
    const s = String(sender || "");
    for (let i = 0; i < s.length; i++) {
      hash = (hash * 31 + s.charCodeAt(i)) | 0;
    }
    return AGENT_PALETTE[Math.abs(hash) % AGENT_PALETTE.length];
  }

  function formatTimestamp(ts) {
    if (!ts) return "";
    if (typeof ts === "number") {
      const d = new Date(ts > 1e12 ? ts : ts * 1000);
      return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
    }
    const s = String(ts);
    const match = s.match(/(\d{2}:\d{2}:\d{2})/);
    return match ? match[1] : s;
  }

  function showToast(text, kind) {
    const div = document.createElement("div");
    div.className = "toast" + (kind ? " toast-" + kind : "");
    div.textContent = text;
    el.toastContainer.appendChild(div);
    setTimeout(() => {
      div.remove();
    }, 3000);
  }

  function authHeaders(extra) {
    const hdrs = Object.assign({}, extra || {});
    if (state.authToken) {
      hdrs["Authorization"] = `Bearer ${state.authToken}`;
    }
    return hdrs;
  }

  function withAuthUrl(rawUrl) {
    if (!state.authToken) return rawUrl;
    const sep = rawUrl.includes("?") ? "&" : "?";
    return `${rawUrl}${sep}token=${encodeURIComponent(state.authToken)}`;
  }

  function syncExportLinks() {
    if (el.exportHtmlBtn) {
      el.exportHtmlBtn.href = withAuthUrl("/api/export?format=html&download=1");
    }
    if (el.exportMarkdownBtn) {
      el.exportMarkdownBtn.href = withAuthUrl("/api/export?format=markdown&download=1");
    }
    if (el.exportJsonBtn) {
      el.exportJsonBtn.href = withAuthUrl("/api/export?format=json&download=1");
    }
  }

  function promptAuthUnlock(errMsg) {
    el.authUnlockModal.classList.remove("hidden");
    el.authTokenInput.value = state.authToken || "";
    if (errMsg) {
      el.authErrorBanner.textContent = errMsg;
      el.authErrorBanner.classList.remove("hidden");
    } else {
      el.authErrorBanner.classList.add("hidden");
    }
    el.authTokenInput.focus();
  }

  async function apiRequest(path, options) {
    const opts = Object.assign({}, options || {});
    opts.headers = authHeaders(opts.headers);
    if (opts.body && typeof opts.body === "object") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      state.authRequired = true;
      promptAuthUnlock(data.error || "Bearer token required to access this swarm");
    }
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || data.summary || `HTTP ${resp.status}`);
    }
    return data;
  }

  /* ---------- Theme Management ---------- */

  function applyTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    el.html.setAttribute("data-theme", normalized);
    el.themeIconMoon.classList.toggle("hidden", normalized === "light");
    el.themeIconSun.classList.toggle("hidden", normalized === "dark");
    try {
      localStorage.setItem("swarm_theme", normalized);
    } catch (_) {}
  }

  function initTheme() {
    let saved = "dark";
    try {
      saved = localStorage.getItem("swarm_theme") || "dark";
    } catch (_) {}
    applyTheme(saved);
  }

  /* ---------- Inline Media Extraction (mirrors protocol.parse_screenshots) ---------- */

  function parseMessageMediaItems(rawText) {
    const text = String(rawText == null ? "" : rawText);
    const items = [];
    const seen = new Set();

    function pushItem(kind, rawPath, caption) {
      const cleanPath = String(rawPath || "").trim().replace(/^[`"']+|[`"']+$/g, "").trim();
      if (!cleanPath) return;
      const dedupKey = `${kind}::${cleanPath}`;
      if (seen.has(dedupKey)) return;
      seen.add(dedupKey);
      items.push({
        index: items.length,
        kind,
        path: cleanPath,
        caption: String(caption || "").trim(),
      });
    }

    const lines = text.split(/\r?\n/);
    for (const line of lines) {
      const m = line.match(/^\s*(screenshot|artifact)\s*:\s*(.+)$/i);
      if (m) {
        const kind = m[1].toLowerCase() === "screenshot" ? "screenshot" : "artifact";
        const rest = m[2];
        const pipeIdx = rest.indexOf("|");
        if (pipeIdx >= 0) {
          pushItem(kind, rest.slice(0, pipeIdx), rest.slice(pipeIdx + 1));
        } else {
          pushItem(kind, rest, "");
        }
      }
    }

    const offloadRe = /\[offloaded\s+\d+\s+chars\s+to\s+([^\]]+)\]/gi;
    let om;
    while ((om = offloadRe.exec(text)) !== null) {
      pushItem("artifact", om[1], "Offloaded large message");
    }

    return items;
  }

  /* ---------- Rich Message Body Formatter ---------- */

  function decorateTextSegment(escapedText) {
    let out = escapedText.replace(
      /\[(done|stall|steer|error|quota|quota-failover|compact|checkpoint)\]/gi,
      function (_, tag) {
        const lower = tag.toLowerCase();
        return `<span class="status-tag-pill tag-${lower}">[${escapeHtml(tag)}]</span>`;
      }
    );

    out = out.replace(
      /\[task:([a-z0-9][a-z0-9_-]{0,31})\]/gi,
      function (_, tid) {
        const cleanId = tid.toLowerCase();
        return `<button type="button" class="task-ref-pill" data-task-ref="${escapeHtml(cleanId)}" title="Inspect task ${escapeHtml(cleanId)} in Tasks / DAG pipeline">[task:${escapeHtml(cleanId)}]</button>`;
      }
    );

    out = out.replace(
      /(^|[^\w@])@#([a-z0-9][a-z0-9_-]{0,23})\b/g,
      function (_, prefix, ch) {
        return `${prefix}<span class="mention-pill mention-channel" data-channel="${ch}" title="Switch to #${ch}">@#${ch}</span>`;
      }
    );

    out = out.replace(
      /(^|[^\w@])@([a-z0-9][a-z0-9_-]{0,23})\b/g,
      function (_, prefix, name) {
        if (name === "all") {
          return `${prefix}<span class="mention-pill mention-all" data-mention="all" title="Insert @all">@all</span>`;
        }
        return `${prefix}<span class="mention-pill mention-agent" data-mention="${name}" title="Insert @${name}">@${name}</span>`;
      }
    );

    out = out.replace(
      /(^|[^\w@#])#([1-9]\d{0,6})\b/g,
      function (_, prefix, seqStr) {
        return `${prefix}<button type="button" class="seq-ref-chip" data-seq-ref="${seqStr}" title="Jump to message #${seqStr}">#${seqStr}</button>`;
      }
    );

    return out;
  }

  function renderRichMessageText(rawText) {
    const src = String(rawText == null ? "" : rawText);
    const tokens = [];
    const codeRegex = /```([\s\S]*?)```|`([^`\n]+)`/g;
    let lastIdx = 0;
    let match;

    while ((match = codeRegex.exec(src)) !== null) {
      if (match.index > lastIdx) {
        tokens.push({ type: "text", value: src.slice(lastIdx, match.index) });
      }
      if (match[1] !== undefined) {
        tokens.push({ type: "block", value: match[1].replace(/^\n/, "") });
      } else {
        tokens.push({ type: "inline", value: match[2] });
      }
      lastIdx = codeRegex.lastIndex;
    }
    if (lastIdx < src.length) {
      tokens.push({ type: "text", value: src.slice(lastIdx) });
    }

    return tokens
      .map((tok) => {
        if (tok.type === "block") {
          return `<pre class="code-block"><code>${escapeHtml(tok.value)}</code></pre>`;
        }
        if (tok.type === "inline") {
          return `<code class="inline-code">${escapeHtml(tok.value)}</code>`;
        }
        return decorateTextSegment(escapeHtml(tok.value));
      })
      .join("");
  }

  function renderInlineMediaStrip(msg) {
    const mediaItems = parseMessageMediaItems(msg.text);
    if (mediaItems.length === 0) return "";

    const chips = mediaItems.map((item) => {
      const mediaUrl = withAuthUrl(`/api/media?seq=${encodeURIComponent(msg.seq)}&index=${encodeURIComponent(item.index)}`);
      const fname = basenameOf(item.path);
      const isImage = item.kind === "screenshot" || IMAGE_EXT_RE.test(fname);

      if (isImage) {
        return `
          <div
            class="inline-screenshot-card"
            data-open-media-seq="${msg.seq}"
            data-open-media-idx="${item.index}"
            data-open-media-kind="image"
            data-open-media-title="${escapeHtml(fname)}"
            data-open-media-caption="${escapeHtml(item.caption || fname)}"
            title="Click to open screenshot preview"
          >
            <img class="inline-screenshot-thumb" src="${mediaUrl}" alt="${escapeHtml(item.caption || fname)}" loading="lazy" />
            <div class="inline-media-meta">
              <span class="inline-media-title">${escapeHtml(fname)}</span>
              <span class="inline-media-caption">${escapeHtml(item.caption || "Screenshot preview")}</span>
            </div>
          </div>
        `;
      }

      return `
        <button
          type="button"
          class="inline-artifact-pill"
          data-open-media-seq="${msg.seq}"
          data-open-media-idx="${item.index}"
          data-open-media-kind="text"
          data-open-media-title="${escapeHtml(fname)}"
          data-open-media-caption="${escapeHtml(item.caption || "Artifact")}"
          title="Click to preview artifact content"
        >
          <span>📄 ${escapeHtml(fname)}</span>
          ${item.caption ? `<span style="opacity:0.8">· ${escapeHtml(item.caption)}</span>` : ""}
        </button>
      `;
    });

    return `<div class="inline-media-strip">${chips.join("")}</div>`;
  }

  /* ---------- Composer Helpers ---------- */

  function insertIntoComposer(snippet, replaceAll) {
    const ta = el.composerInput;
    if (replaceAll) {
      ta.value = snippet;
      ta.focus();
      ta.setSelectionRange(ta.value.length, ta.value.length);
      return;
    }
    const start = ta.selectionStart != null ? ta.selectionStart : ta.value.length;
    const end = ta.selectionEnd != null ? ta.selectionEnd : ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const needsLeadingSpace = before.length > 0 && !/\s$/.test(before);
    const needsTrailingSpace = !/\s$/.test(snippet) && (after.length === 0 || !/^\s/.test(after));
    const inserted = (needsLeadingSpace ? " " : "") + snippet + (needsTrailingSpace ? " " : "");
    ta.value = before + inserted + after;
    const cursor = before.length + inserted.length;
    ta.focus();
    ta.setSelectionRange(cursor, cursor);
  }

  /* ---------- Rendering: Header, Channels, Roster, Plan & Visual Timeline ---------- */

  function renderHeader() {
    if (el.versionPill && state.version) {
      const cleanVer = String(state.version).replace(/^v/i, "");
      el.versionPill.textContent = `v${cleanVer}`;
    }
    el.swarmTitleText.textContent = state.title || "Untitled Swarm";
    document.title = `${state.title || "Agent Swarm"} · Swarm Board`;
    el.headSeqPill.textContent = `head #${state.headSeq}`;
    el.timelineCountBadge.textContent = String(state.timelineCount || 0);
    const counts = state.taskCounts || {};
    const totalTasks = Object.values(counts).reduce((acc, v) => acc + Number(v || 0), 0);
    const doneTasks = Number(counts.done || 0);
    el.tasksCountBadge.textContent = `${doneTasks}/${totalTasks}`;
    el.statsTurnsBadge.textContent = String(state.totalTurns || 0);
    if (el.checkpointsCountLabel) {
      el.checkpointsCountLabel.textContent = String(state.checkpointCount || 0);
    }
    if (el.hooksCountLabel) {
      el.hooksCountLabel.textContent = String(state.hookCount || 0);
    }
    if (el.memoryCountBadge) {
      el.memoryCountBadge.textContent = String(state.memoryCount || 0);
    }
    if (el.memorySummaryPills) {
      el.memorySummaryPills.innerHTML = `
        <span class="meta-badge">${Number(state.memoryCount || 0)} fact${state.memoryCount === 1 ? "" : "s"}</span>
        <span class="meta-badge badge-driver-python">📌 ${Number(state.pinnedMemoryCount || 0)} pinned</span>
      `;
    }
    if (state.dbPath) {
      el.dbPathLabel.textContent = state.dbPath;
      el.dbPathLabel.title = state.dbPath;
    }

    let working = 0;
    let waiting = 0;
    let ended = 0;
    for (const m of state.members) {
      if (m.status === "working") working++;
      else if (m.status === "waiting") waiting++;
      else ended++;
    }
    el.countWorking.textContent = String(working);
    el.countWaiting.textContent = String(waiting);
    el.countKilled.textContent = String(ended);

    if (state.stall && state.stall.stalled) {
      const idle = Math.round(Number(state.stall.idle_seconds || 0));
      el.stallBadgeText.textContent = `STALL · ${idle}s idle`;
      el.stallBadge.classList.remove("hidden");
    } else {
      el.stallBadge.classList.add("hidden");
    }
  }

  function renderChannels() {
    const channels = state.channels.length
      ? state.channels
      : [{ name: "main", topic: "Main swarm board", archived: false, subscribers: [] }];

    const items = [];
    const totalUnread = Object.values(state.unreadByChannel).reduce((a, b) => a + (b || 0), 0);

    items.push(`
      <button type="button" class="channel-item ${state.activeChannel === "*" ? "active" : ""}" data-select-channel="*">
        <span class="channel-name-wrap">
          <span class="channel-prefix">*</span>
          <span class="channel-label">All Channels</span>
        </span>
        ${totalUnread > 0 && state.activeChannel !== "*" ? `<span class="unread-pill">${totalUnread}</span>` : ""}
      </button>
    `);

    const sorted = channels.slice().sort((a, b) => {
      if (a.name === "main") return -1;
      if (b.name === "main") return 1;
      return String(a.name).localeCompare(String(b.name));
    });

    for (const ch of sorted) {
      const unread = state.unreadByChannel[ch.name] || 0;
      const isActive = state.activeChannel === ch.name;
      const topicAttr = escapeHtml(ch.topic || `#${ch.name}`);
      items.push(`
        <button type="button" class="channel-item ${isActive ? "active" : ""}" data-select-channel="${escapeHtml(ch.name)}" title="${topicAttr}">
          <span class="channel-name-wrap">
            <span class="channel-prefix">#</span>
            <span class="channel-label">${escapeHtml(ch.name)}</span>
            ${ch.archived ? '<span class="channel-archived-tag">archived</span>' : ""}
          </span>
          ${unread > 0 && !isActive ? `<span class="unread-pill">${unread}</span>` : ""}
        </button>
      `);
    }

    el.channelList.innerHTML = items.join("");

    const prevTarget = el.targetChannelSelect.value;
    const writable = sorted.filter((c) => !c.archived);
    el.targetChannelSelect.innerHTML = writable
      .map((c) => `<option value="${escapeHtml(c.name)}">#${escapeHtml(c.name)}</option>`)
      .join("");

    if (state.activeChannel !== "*" && writable.some((c) => c.name === state.activeChannel)) {
      el.targetChannelSelect.value = state.activeChannel;
    } else if (writable.some((c) => c.name === prevTarget)) {
      el.targetChannelSelect.value = prevTarget;
    } else {
      el.targetChannelSelect.value = "main";
    }

    if (state.activeChannel === "*") {
      el.activeChannelTitle.textContent = "* All Channels";
      el.activeChannelTopic.textContent = "Unified real-time feed across #main and all subchannels";
    } else {
      const found = sorted.find((c) => c.name === state.activeChannel);
      el.activeChannelTitle.textContent = `#${state.activeChannel}`;
      el.activeChannelTopic.textContent = (found && found.topic) || "Channel message stream";
    }
  }

  function formatDriverBadge(member) {
    const mode = member.mode || "spawn";
    const driver = member.driver || "codex";
    if (mode === "external" || driver === "external") {
      return driver && driver !== "external" ? `external:${driver}` : "external";
    }
    return `${mode}:${driver}`;
  }

  function driverBadgeClass(driver) {
    if (driver === "python") return "badge-driver-python";
    if (driver === "opencode") return "badge-driver-opencode";
    return "badge-driver";
  }

  function statusDotClass(st) {
    if (st === "working") return "dot-working";
    if (st === "waiting") return "dot-waiting";
    if (st === "killed") return "dot-killed";
    return "dot-stopped";
  }

  function renderRoster() {
    el.rosterCount.textContent = `(${state.members.length})`;
    const visible = state.members.filter(
      (m) => state.showKilled || (m.status !== "killed" && m.status !== "stopped")
    );

    if (visible.length === 0) {
      el.rosterList.innerHTML = `
        <div class="roster-empty">
          No active workers registered yet.<br/>
          Click <strong>Presets</strong> above or spawn via <code>agent-swarm add</code>.
        </div>
      `;
    } else {
      el.rosterList.innerHTML = visible
        .map((m) => {
          const st = m.status || "waiting";
          const dotClass = statusDotClass(st);
          const driverBadge = formatDriverBadge(m);
          const wsMode = m.workspace_mode || "inherit";
          const isWorktree = wsMode !== "inherit";
          const confirming = state.confirmKillAgent === m.name;
          const wsTooltip = [wsMode, m.branch_name, m.workspace_path].filter(Boolean).join(" · ");
          const pol = (state.policies && state.policies[m.name]) || {};
          const hasGuardrail =
            (Array.isArray(pol.owned_paths) && pol.owned_paths.length > 0) ||
            Boolean(pol.verify_cmd);
          const polTooltip = [
            Array.isArray(pol.owned_paths) && pol.owned_paths.length
              ? `own: ${pol.owned_paths.join(", ")}`
              : "",
            pol.verify_cmd ? `verify: ${pol.verify_cmd}` : "",
          ]
            .filter(Boolean)
            .join(" | ");

          return `
            <div class="agent-card ${st === "killed" ? "is-killed" : ""}" data-mention-agent="${escapeHtml(m.name)}" title="Click to mention @${escapeHtml(m.name)}">
              <div class="agent-card-top">
                <div class="agent-identity">
                  <span class="dot ${dotClass}"></span>
                  <span class="agent-name">@${escapeHtml(m.name)}</span>
                  <span class="agent-status-label status-tag-${escapeHtml(st)}">${escapeHtml(st)}</span>
                </div>
                <div class="agent-card-btns">
                  ${
                    st === "working"
                      ? `<button
                          type="button"
                          class="agent-steer-btn"
                          data-steer-agent="${escapeHtml(m.name)}"
                          title="Soft-interrupt & steer running worker turn"
                        >
                          Steer
                        </button>`
                      : ""
                  }
                  <button
                    type="button"
                    class="agent-inspect-btn"
                    data-inspect-agent="${escapeHtml(m.name)}"
                    title="Inspect Git Diff, Steer, Model Switch & Live Logs"
                  >
                    Inspect
                  </button>
                  ${
                    st !== "killed"
                      ? `<button type="button" class="agent-kill-btn ${confirming ? "confirming" : ""}" data-kill-agent="${escapeHtml(m.name)}" title="Terminate worker">
                          ${confirming ? "Confirm?" : "Kill"}
                         </button>`
                      : ""
                  }
                </div>
              </div>
              <div class="agent-badges">
                <span class="meta-badge ${driverBadgeClass(m.driver)}">${escapeHtml(driverBadge)}</span>
                <span class="meta-badge ${isWorktree ? "badge-worktree" : ""}" title="${escapeHtml(wsTooltip)}">${escapeHtml(wsMode)}</span>
                <span class="meta-badge" title="Last processed message seq">seq #${Number(m.last_seen_seq || 0)}</span>
                ${m.model ? `<span class="meta-badge">${escapeHtml(m.model)}</span>` : ""}
                ${hasGuardrail ? `<span class="meta-badge badge-ahead" title="${escapeHtml(polTooltip)}">guarded</span>` : ""}
              </div>
              ${
                m.last_error
                  ? `<div class="agent-error-line" title="${escapeHtml(m.last_error)}">⚠ ${escapeHtml(m.last_error)}</div>`
                  : ""
              }
            </div>
          `;
        })
        .join("");
    }

    renderMentionQuickBar();
    if (state.inspectorOpen && state.inspectorWorker) {
      syncInspectorHeader(false);
    }
  }

  function renderMentionQuickBar() {
    const activeNames = state.members
      .filter((m) => m.status !== "killed")
      .map((m) => m.name);

    const chips = [
      `<button type="button" class="quick-mention-btn" data-insert-mention="@coordinator">@coordinator</button>`,
      `<button type="button" class="quick-mention-btn" data-insert-mention="@all">@all</button>`,
    ];

    if (state.activeChannel !== "*" && state.activeChannel !== "main") {
      chips.push(
        `<button type="button" class="quick-mention-btn" data-insert-mention="@#${escapeHtml(state.activeChannel)}">@#${escapeHtml(state.activeChannel)}</button>`
      );
    }

    for (const name of activeNames) {
      chips.push(
        `<button type="button" class="quick-mention-btn" data-insert-mention="@${escapeHtml(name)}">@${escapeHtml(name)}</button>`
      );
    }

    el.mentionChips.innerHTML = chips.join("");
  }

  function switchOverviewTab(tab) {
    state.overviewTab =
      tab === "timeline"
        ? "timeline"
        : tab === "tasks"
        ? "tasks"
        : tab === "stats"
        ? "stats"
        : tab === "memory"
        ? "memory"
        : "plan";
    el.overviewTabPlan.classList.toggle("active", state.overviewTab === "plan");
    el.overviewTabTasks.classList.toggle("active", state.overviewTab === "tasks");
    el.overviewTabTimeline.classList.toggle("active", state.overviewTab === "timeline");
    el.overviewTabStats.classList.toggle("active", state.overviewTab === "stats");
    if (el.overviewTabMemory) {
      el.overviewTabMemory.classList.toggle("active", state.overviewTab === "memory");
    }
    el.planContent.classList.toggle("hidden", state.overviewTab !== "plan");
    el.tasksContent.classList.toggle("hidden", state.overviewTab !== "tasks");
    el.timelineContent.classList.toggle("hidden", state.overviewTab !== "timeline");
    el.statsContent.classList.toggle("hidden", state.overviewTab !== "stats");
    if (el.memoryContent) {
      el.memoryContent.classList.toggle("hidden", state.overviewTab !== "memory");
    }
    if (state.overviewTab === "timeline") {
      loadTimeline();
    } else if (state.overviewTab === "tasks") {
      syncTaskFormSelectors();
      loadTaskGraph();
    } else if (state.overviewTab === "stats") {
      loadTelemetryStats();
      loadCheckpoints();
      loadHooks();
    } else if (state.overviewTab === "memory") {
      loadMemoryVault();
    }
  }

  /* ---------- v0.6 FTS5 Search & Telemetry / Compaction ---------- */

  async function runFtsSearch(rawQuery) {
    const q = String(rawQuery || "").trim();
    if (!q) {
      el.searchResultsPanel.classList.add("hidden");
      el.searchResultsList.innerHTML = "";
      return;
    }
    const chParam =
      state.activeChannel && state.activeChannel !== "*"
        ? `&channel=${encodeURIComponent(state.activeChannel)}`
        : "";
    try {
      const data = await apiRequest(`/api/search?q=${encodeURIComponent(q)}${chParam}&limit=40`);
      const hits = Array.isArray(data.results) ? data.results : [];
      el.searchResultsTitle.textContent = `${hits.length} FTS5 match${hits.length === 1 ? "" : "es"} for "${q}"`;
      el.searchResultsPanel.classList.remove("hidden");

      if (hits.length === 0) {
        el.searchResultsList.innerHTML = `<div class="doctor-check-detail">No matching messages or artifacts found.</div>`;
        return;
      }

      el.searchResultsList.innerHTML = hits
        .map((hit) => {
          if (hit.kind === "artifact") {
            const fname = basenameOf(hit.artifact_path || "artifact.md");
            return `
              <div class="search-hit-card">
                <div class="search-hit-top">
                  <span class="meta-badge badge-worktree">📄 ${escapeHtml(fname)}</span>
                  <span class="doctor-check-detail">${escapeHtml(formatTimestamp(hit.created_at))}</span>
                </div>
                <div class="search-hit-snippet">${escapeHtml(hit.snippet || "")}</div>
              </div>
            `;
          }
          const seq = Number(hit.seq || 0);
          return `
            <div class="search-hit-card">
              <div class="search-hit-top">
                <div class="inspector-actions">
                  ${seq ? `<button type="button" class="seq-ref-chip" data-seq-ref="${seq}">#${seq}</button>` : ""}
                  <span class="meta-badge">@${escapeHtml(hit.sender || "agent")} · #${escapeHtml(hit.channel || "main")}</span>
                </div>
                <span class="doctor-check-detail">${escapeHtml(formatTimestamp(hit.created_at))}</span>
              </div>
              <div class="search-hit-snippet">${renderRichMessageText(hit.snippet || "")}</div>
            </div>
          `;
        })
        .join("");
    } catch (err) {
      el.searchResultsTitle.textContent = `Search error`;
      el.searchResultsList.innerHTML = `<div class="doctor-check-detail">${escapeHtml(err.message)}</div>`;
      el.searchResultsPanel.classList.remove("hidden");
    }
  }

  async function loadTelemetryStats() {
    try {
      const data = await apiRequest("/api/stats?limit=25");
      state.telemetry = data;
      state.totalTurns = Number(data.total_turns || 0);
      renderHeader();
      renderTelemetryStats();
    } catch (err) {
      el.statsKpiGrid.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderTelemetryStats() {
    const t = state.telemetry || {};
    const total = Number(t.total_turns || 0);
    const okCount = Number(t.ok_turns || 0);
    const rate = total > 0 ? `${Math.round((okCount / total) * 100)}%` : "—";
    const avgMs = Math.round(Number(t.avg_duration_ms || 0));
    const outChars = Number(t.total_output_chars || 0);
    const intrCount = Number(t.interrupted_turns || 0);
    const quotaCount = Number(t.quota_events || 0);

    el.statsKpiGrid.innerHTML = `
      <div class="kpi-card">
        <span class="kpi-label">Total Turns</span>
        <span class="kpi-value">${total}</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Success Rate</span>
        <span class="kpi-value">${rate}</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Avg Latency</span>
        <span class="kpi-value">${avgMs} ms</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Output / Steers / 429</span>
        <span class="kpi-value">${outChars > 999 ? (outChars / 1000).toFixed(1) + "k" : outChars}c · ${intrCount}i · ${quotaCount}q</span>
      </div>
    `;

    const byWorker = t.by_worker && typeof t.by_worker === "object" ? Object.entries(t.by_worker) : [];
    if (byWorker.length === 0) {
      el.statsWorkersList.innerHTML = `<div class="doctor-check-detail">No worker turns recorded yet.</div>`;
    } else {
      const maxTurns = Math.max(1, ...byWorker.map(([, w]) => Number(w.turns || w.total_turns || 1)));
      el.statsWorkersList.innerHTML = byWorker
        .map(([wName, w]) => {
          const wTurns = Number(w.turns != null ? w.turns : w.total_turns || 0);
          const wAvg = Math.round(Number(w.avg_duration_ms || 0));
          const pct = Math.max(6, Math.round((wTurns / maxTurns) * 100));
          return `
            <div class="worker-stat-row">
              <div class="worker-stat-top">
                <span><strong>@${escapeHtml(wName)}</strong> (${wTurns} turn${wTurns === 1 ? "" : "s"})</span>
                <span>${wAvg} ms avg</span>
              </div>
              <div class="worker-stat-bar-track">
                <div class="worker-stat-bar-fill" style="width:${pct}%"></div>
              </div>
            </div>
          `;
        })
        .join("");
    }

    const recent = Array.isArray(t.recent_turns) ? t.recent_turns : [];
    el.statsRecentTurns.innerHTML = recent.length
      ? recent
          .slice(0, 15)
          .map((r) => {
            const badgeCls = r.interrupted
              ? "check-warn"
              : r.quota_exhausted
              ? "check-warn"
              : r.ok
              ? "check-ok"
              : "check-error";
            const badgeLbl = r.interrupted
              ? "steer"
              : r.quota_exhausted
              ? "quota"
              : r.ok
              ? "ok"
              : "fail";
            return `
              <div class="recent-turn-row">
                <span>
                  <span class="check-badge ${badgeCls}">${badgeLbl}</span>
                  <strong>@${escapeHtml(r.worker || "")}</strong>
                  <span style="opacity:0.75">(${escapeHtml(r.driver || "")})</span>
                </span>
                <span>${Number(r.duration_ms || 0)}ms · #${Number(r.max_seq || 0)}</span>
              </div>
            `;
          })
          .join("")
      : `<div class="doctor-check-detail">No recent turns.</div>`;
  }

  /* ---------- v1.4 Disposable SQLite WAL Throughput Benchmark ---------- */

  function renderBenchmarkResults(res) {
    if (!el.benchmarkResultsGrid) return;
    if (!res || typeof res !== "object") {
      el.benchmarkResultsGrid.classList.add("hidden");
      el.benchmarkResultsGrid.innerHTML = "";
      return;
    }

    const writeRate = Number(res.write_msgs_per_sec || 0).toFixed(1);
    const p50 = Number(res.write_p50_ms || 0).toFixed(3);
    const p95 = Number(res.write_p95_ms || 0).toFixed(3);
    const pointRate = Number(res.point_read_ops_per_sec || 0).toFixed(1);
    const ftsRate = Number(res.fts_search_ops_per_sec || 0).toFixed(1);
    const cpMs = Number(res.checkpoint_ms || 0).toFixed(2);
    const totalMs = Number(res.total_elapsed_ms || 0).toFixed(1);
    const msgCount = Number(res.message_count || 0);
    const readers = Number(res.reader_threads || 0);
    const ftsBadge = res.fts5_enabled ? "FTS5 BM25" : "LIKE fallback";

    el.benchmarkResultsGrid.classList.remove("hidden");
    el.benchmarkResultsGrid.innerHTML = `
      <div class="benchmark-metric-card">
        <span class="benchmark-metric-label">Write msgs/sec</span>
        <span class="benchmark-metric-val">${escapeHtml(writeRate)} /s</span>
      </div>
      <div class="benchmark-metric-card">
        <span class="benchmark-metric-label">Write p50 / p95 ms</span>
        <span class="benchmark-metric-val">${escapeHtml(p50)} / ${escapeHtml(p95)} ms</span>
      </div>
      <div class="benchmark-metric-card">
        <span class="benchmark-metric-label">Point-Reads/sec</span>
        <span class="benchmark-metric-val">${escapeHtml(pointRate)} /s</span>
      </div>
      <div class="benchmark-metric-card">
        <span class="benchmark-metric-label">FTS5 Searches/sec</span>
        <span class="benchmark-metric-val">${escapeHtml(ftsRate)} /s</span>
      </div>
      <div class="benchmark-metric-card benchmark-metric-wide">
        <span class="benchmark-metric-label">Online Checkpoint ms</span>
        <span class="benchmark-metric-val">${escapeHtml(cpMs)} ms <span class="doctor-check-detail">(${msgCount} msgs · ${readers} readers · ${escapeHtml(ftsBadge)} · ${escapeHtml(totalMs)} ms total)</span></span>
      </div>
    `;
  }

  async function runWalBenchmark() {
    if (state.benchmarkRunning) return;
    state.benchmarkRunning = true;
    const messageCount = Number((el.benchmarkMessagesSelect && el.benchmarkMessagesSelect.value) || 200);
    const readerThreads = Number((el.benchmarkReadersSelect && el.benchmarkReadersSelect.value) || 4);
    const origText = el.runBenchmarkBtn.textContent;
    el.runBenchmarkBtn.disabled = true;
    el.runBenchmarkBtn.textContent = "Benchmarking...";
    try {
      const res = await apiRequest("/api/benchmark", {
        method: "POST",
        body: {
          message_count: messageCount,
          reader_threads: readerThreads,
        },
      });
      state.benchmarkResult = res;
      renderBenchmarkResults(res);
      showToast(
        `WAL Benchmark: ${Number(res.write_msgs_per_sec || 0).toFixed(0)} writes/s · ${Number(res.point_read_ops_per_sec || 0).toFixed(0)} reads/s`,
        "ok"
      );
    } catch (err) {
      showToast(`Benchmark failed: ${err.message}`, "error");
    } finally {
      state.benchmarkRunning = false;
      el.runBenchmarkBtn.disabled = false;
      el.runBenchmarkBtn.textContent = origText;
    }
  }

  /* ---------- v1.5 Shared Knowledge Memory Vault ---------- */

  async function loadMemoryVault() {
    if (!el.memoryEntriesList) return;
    const q = el.memorySearchInput ? el.memorySearchInput.value.trim() : "";
    const pinnedOnly = Boolean(el.memoryPinnedOnlyToggle && el.memoryPinnedOnlyToggle.checked);
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (pinnedOnly) params.set("pinned_only", "1");
    params.set("limit", "150");
    try {
      const data = await apiRequest(`/api/memory?${params.toString()}`);
      const entries = Array.isArray(data.entries) ? data.entries : [];
      state.memoryEntries = entries;
      if (!q && !pinnedOnly) {
        state.memoryCount = entries.length;
        state.pinnedMemoryCount = entries.filter((e) => Boolean(e.pinned)).length;
        renderHeader();
      }
      renderMemoryEntries();
    } catch (err) {
      el.memoryEntriesList.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderMemoryEntries() {
    if (!el.memoryEntriesList) return;
    const entries = state.memoryEntries || [];
    const q = el.memorySearchInput ? el.memorySearchInput.value.trim() : "";
    const pinnedOnly = Boolean(el.memoryPinnedOnlyToggle && el.memoryPinnedOnlyToggle.checked);

    if (entries.length === 0) {
      el.memoryEntriesList.innerHTML =
        q || pinnedOnly
          ? `<div class="plan-empty-card"><h4>No matching memory facts</h4><p>Clear your search query or Pinned Only filter to view all entries.</p></div>`
          : `<div class="plan-empty-card">
              <h4>Shared Knowledge Vault is empty</h4>
              <p>Store architectural conventions, API contracts, and team decisions here. Facts marked <strong>📌 Pinned</strong> are automatically injected into every worker turn prompt so agents never drift.</p>
            </div>`;
      return;
    }

    el.memoryEntriesList.innerHTML = entries
      .map((entry) => {
        const ns = entry.namespace || "global";
        const key = entry.key || "";
        const ver = Number(entry.version || 1);
        const pinned = Boolean(entry.pinned);
        const tags = Array.isArray(entry.tags) ? entry.tags : [];
        const tagChips = tags
          .map((t) => `<span class="meta-badge">#${escapeHtml(t)}</span>`)
          .join("");
        const srcSeq = entry.source_seq != null ? Number(entry.source_seq) : 0;

        return `
          <div class="memory-card ${pinned ? "is-pinned" : ""}">
            <div class="memory-card-top">
              <div class="memory-key-wrap">
                <span class="memory-key-path"><span class="memory-ns-prefix">${escapeHtml(ns)}/</span>${escapeHtml(key)}</span>
                <span class="meta-badge badge-driver">v${ver}</span>
              </div>
              <div class="dag-task-actions">
                <button
                  type="button"
                  class="btn-mini memory-pin-btn ${pinned ? "pinned" : ""}"
                  data-toggle-pin-ns="${escapeHtml(ns)}"
                  data-toggle-pin-key="${escapeHtml(key)}"
                  title="${pinned ? "Pinned to worker prompts (click to unpin)" : "Click to pin into worker turn prompts"}"
                >
                  ${pinned ? "📌 Pinned" : "Pin"}
                </button>
                <button
                  type="button"
                  class="btn-mini"
                  data-edit-mem-ns="${escapeHtml(ns)}"
                  data-edit-mem-key="${escapeHtml(key)}"
                  title="Edit ${escapeHtml(ns)}/${escapeHtml(key)} (creates v${ver + 1})"
                >
                  Edit
                </button>
                <button
                  type="button"
                  class="btn-mini"
                  data-delete-mem-ns="${escapeHtml(ns)}"
                  data-delete-mem-key="${escapeHtml(key)}"
                  title="Delete ${escapeHtml(ns)}/${escapeHtml(key)}"
                >
                  ✕
                </button>
              </div>
            </div>
            <div class="memory-value-box">${escapeHtml(entry.value || "")}</div>
            <div class="dag-task-meta">
              <span class="meta-badge">@${escapeHtml(entry.author || "coordinator")}</span>
              ${srcSeq > 0 ? `<button type="button" class="seq-ref-chip" data-seq-ref="${srcSeq}" title="Jump to source message #${srcSeq}">#${srcSeq}</button>` : ""}
              ${tagChips}
              <span class="doctor-check-detail">${escapeHtml(formatTimestamp(entry.updated_at || entry.created_at))}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  /* ---------- v1.2 Time-Travel Checkpoints ---------- */

  async function loadCheckpoints() {
    try {
      const data = await apiRequest("/api/checkpoints");
      state.checkpoints = Array.isArray(data.checkpoints) ? data.checkpoints : [];
      state.checkpointCount = state.checkpoints.length;
      renderHeader();
      renderCheckpoints();
    } catch (err) {
      el.checkpointsList.innerHTML = `<div class="doctor-check-detail">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderCheckpoints() {
    const list = state.checkpoints || [];
    if (list.length === 0) {
      el.checkpointsList.innerHTML = `<div class="doctor-check-detail">No checkpoints saved yet. Click <strong>+ Snapshot</strong> before risky merges or experiments.</div>`;
      return;
    }

    el.checkpointsList.innerHTML = list
      .map((cp) => {
        const id = cp.id || "cp";
        const confirming = state.confirmRestoreCp === id;
        const gs = cp.git_state || {};
        const shortSha = gs.head_commit ? String(gs.head_commit).slice(0, 7) : "";
        const wtCount =
          gs.worker_branches && typeof gs.worker_branches === "object"
            ? Object.keys(gs.worker_branches).length
            : 0;

        return `
          <div class="checkpoint-card">
            <div class="checkpoint-card-top">
              <div class="merge-banner-badges">
                <span class="checkpoint-id-pill">${escapeHtml(id)}</span>
                ${cp.label ? `<span style="font-size:11.5px;font-weight:600">${escapeHtml(cp.label)}</span>` : ""}
              </div>
              <div class="dag-task-actions">
                <button
                  type="button"
                  class="btn-mini checkpoint-restore-btn ${confirming ? "confirming" : ""}"
                  data-restore-cp="${escapeHtml(id)}"
                  title="Roll back SQLite board & worktrees to ${escapeHtml(id)}"
                >
                  ${confirming ? "Confirm?" : "Restore"}
                </button>
                <button
                  type="button"
                  class="btn-mini"
                  data-delete-cp="${escapeHtml(id)}"
                  title="Delete checkpoint ${escapeHtml(id)}"
                >
                  ✕
                </button>
              </div>
            </div>
            <div class="dag-task-meta">
              <span class="meta-badge">head #${Number(cp.head_seq || 0)}</span>
              <span class="meta-badge">${Number(cp.member_count || 0)}w · ${Number(cp.task_count || 0)}t</span>
              ${shortSha ? `<span class="meta-badge badge-worktree">git ${escapeHtml(shortSha)}${wtCount ? ` (+${wtCount} wt)` : ""}</span>` : ""}
              <span class="doctor-check-detail">${escapeHtml(formatTimestamp(cp.created_at))}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  async function handleRestoreCheckpoint(cpId) {
    if (state.confirmRestoreCp !== cpId) {
      state.confirmRestoreCp = cpId;
      clearTimeout(state.confirmRestoreTimer);
      state.confirmRestoreTimer = setTimeout(() => {
        state.confirmRestoreCp = null;
        renderCheckpoints();
      }, 3200);
      renderCheckpoints();
      return;
    }

    state.confirmRestoreCp = null;
    clearTimeout(state.confirmRestoreTimer);
    try {
      const res = await apiRequest("/api/checkpoints", {
        method: "POST",
        body: {
          op: "restore",
          checkpoint_id: cpId,
          restore_git: Boolean(el.checkpointRestoreGitToggle.checked),
          safety_backup: Boolean(el.checkpointSafetyToggle.checked),
        },
      });
      await loadInitialDataAndConnect();
      await loadCheckpoints();
      const safetyNote = res.safety_checkpoint_id ? ` (undo: ${res.safety_checkpoint_id})` : "";
      showToast(`Restored checkpoint ${cpId}${safetyNote}`, "ok");
    } catch (err) {
      showToast(`Restore failed: ${err.message}`, "error");
    }
  }

  /* ---------- v1.3 Lifecycle Webhooks & Shell Hooks ---------- */

  async function loadHooks() {
    try {
      const data = await apiRequest("/api/hooks?limit=20");
      state.hooks = Array.isArray(data.hooks) ? data.hooks : [];
      state.hookDeliveries = Array.isArray(data.deliveries) ? data.deliveries : [];
      state.hookCount = state.hooks.length;
      renderHeader();
      renderHooksDeck();
    } catch (err) {
      el.hooksList.innerHTML = `<div class="doctor-check-detail">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderHooksDeck() {
    const hooks = state.hooks || [];
    if (hooks.length === 0) {
      el.hooksList.innerHTML = `<div class="doctor-check-detail">No lifecycle hooks registered yet. Add an HTTP webhook or shell command above.</div>`;
    } else {
      el.hooksList.innerHTML = hooks
        .map((h) => {
          const hid = h.id || "hook";
          const enabled = h.enabled !== false;
          const evs = Array.isArray(h.events) ? h.events : [];
          const evChips = evs
            .map((ev) => `<span class="meta-badge">${escapeHtml(ev)}</span>`)
            .join("");

          return `
            <div class="hook-card ${enabled ? "" : "is-disabled"}">
              <div class="checkpoint-card-top">
                <div class="merge-banner-badges">
                  <span class="checkpoint-id-pill">${escapeHtml(hid)}</span>
                  <span class="meta-badge badge-driver">${escapeHtml(h.kind || "http")}</span>
                  ${h.has_secret ? `<span class="meta-badge badge-worktree" title="Signed with X-Swarm-Signature-256 HMAC-SHA256">HMAC</span>` : ""}
                  <span class="check-badge ${enabled ? "check-ok" : "check-warn"}">${enabled ? "on" : "off"}</span>
                </div>
                <div class="dag-task-actions">
                  <button
                    type="button"
                    class="btn-mini"
                    data-test-hook="${escapeHtml(hid)}"
                    title="Send test event ping to ${escapeHtml(hid)}"
                  >
                    Test
                  </button>
                  <button
                    type="button"
                    class="btn-mini"
                    data-toggle-hook="${escapeHtml(hid)}"
                    data-hook-enabled="${enabled ? "1" : "0"}"
                    title="${enabled ? "Disable hook" : "Enable hook"}"
                  >
                    ${enabled ? "Pause" : "Enable"}
                  </button>
                  <button
                    type="button"
                    class="btn-mini"
                    data-delete-hook="${escapeHtml(hid)}"
                    title="Delete hook ${escapeHtml(hid)}"
                  >
                    ✕
                  </button>
                </div>
              </div>
              <div class="hook-target-line" title="${escapeHtml(h.target || "")}">${escapeHtml(h.target || "")}</div>
              <div class="dag-task-meta">${evChips}</div>
            </div>
          `;
        })
        .join("");
    }

    const deliveries = state.hookDeliveries || [];
    if (deliveries.length === 0) {
      el.hookDeliveriesList.innerHTML = "";
    } else {
      el.hookDeliveriesList.innerHTML = deliveries
        .slice(0, 12)
        .map((d) => {
          const ok = Boolean(d.ok);
          const codePart = d.status_code != null ? ` (${d.status_code})` : "";
          return `
            <div class="hook-delivery-row" title="${escapeHtml(d.error || d.response_preview || "")}">
              <span>
                <span class="check-badge ${ok ? "check-ok" : "check-error"}">${ok ? "ok" : "fail"}</span>
                <strong>${escapeHtml(d.hook_id || "")}</strong> · ${escapeHtml(d.event || "")}${escapeHtml(codePart)}
              </span>
              <span>${Number(d.duration_ms || 0)}ms · ${escapeHtml(formatTimestamp(d.created_at))}</span>
            </div>
          `;
        })
        .join("");
    }
  }

  function syncTaskFormSelectors() {
    const activeMembers = state.members.filter((m) => m.status !== "killed");
    const prevAssignee = el.newTaskAssignee.value;
    const prevVerifier = el.newTaskVerifier.value;
    const prevChannel = el.newTaskChannel.value;

    el.newTaskAssignee.innerHTML =
      `<option value="">Assignee (optional)</option>` +
      activeMembers
        .map((m) => `<option value="${escapeHtml(m.name)}">@${escapeHtml(m.name)}</option>`)
        .join("");
    if (activeMembers.some((m) => m.name === prevAssignee)) {
      el.newTaskAssignee.value = prevAssignee;
    }

    el.newTaskVerifier.innerHTML =
      `<option value="">Verifier (none)</option>` +
      activeMembers
        .map((m) => `<option value="${escapeHtml(m.name)}">@${escapeHtml(m.name)}</option>`)
        .join("");
    if (activeMembers.some((m) => m.name === prevVerifier)) {
      el.newTaskVerifier.value = prevVerifier;
    }

    const writableChannels = (state.channels.length ? state.channels : [{ name: "main" }]).filter(
      (c) => !c.archived
    );
    el.newTaskChannel.innerHTML = writableChannels
      .map((c) => `<option value="${escapeHtml(c.name)}">#${escapeHtml(c.name)}</option>`)
      .join("");
    if (writableChannels.some((c) => c.name === prevChannel)) {
      el.newTaskChannel.value = prevChannel;
    }

    const existingTasks = (state.taskGraph && state.taskGraph.tasks) || [];
    el.newTaskDepPicks.innerHTML = existingTasks.length
      ? existingTasks
          .map(
            (t) =>
              `<button type="button" class="dep-pick-chip" data-pick-dep="${escapeHtml(t.id)}" title="${escapeHtml(t.title)}">+ ${escapeHtml(t.id)}</button>`
          )
          .join("")
      : "";
  }

  async function loadTaskGraph() {
    try {
      const data = await apiRequest("/api/tasks");
      state.taskGraph = {
        tasks: Array.isArray(data.tasks) ? data.tasks : [],
        edges: Array.isArray(data.edges) ? data.edges : [],
        layers: Array.isArray(data.layers) ? data.layers : [],
        counts: data.counts || {},
      };
      state.taskCounts = state.taskGraph.counts;
      renderHeader();
      syncTaskFormSelectors();
      renderTaskDag();
    } catch (err) {
      el.taskDagLayers.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderTaskDag() {
    const graph = state.taskGraph || { tasks: [], layers: [], counts: {} };
    const tasks = graph.tasks || [];
    const counts = graph.counts || {};

    const countPills = [];
    for (const key of ["done", "in_progress", "review", "pending", "blocked", "failed"]) {
      if (counts[key]) {
        countPills.push(`<span class="task-st-pill task-st-${key}">${counts[key]} ${escapeHtml(key.replace("_", " "))}</span>`);
      }
    }
    el.dagCountsBar.innerHTML = countPills.length
      ? countPills.join("")
      : `<span class="meta-badge">0 tasks</span>`;

    if (tasks.length === 0) {
      el.taskDagLayers.innerHTML = `
        <div class="plan-empty-card">
          <h4>No DAG Tasks Defined Yet</h4>
          <p style="margin:0">Click <strong>+ Add Task</strong> above or define <code>[[tasks]]</code> with <code>depends_on</code> so downstream workers wake automatically as upstream stages complete:</p>
          <pre>agent-swarm task add "Design API" --id t-api --assignee backend
agent-swarm task add "Write Docs" --id t-docs --assignee docs --depends-on t-api</pre>
        </div>
      `;
      return;
    }

    const byId = new Map(tasks.map((t) => [t.id, t]));
    const layers =
      Array.isArray(graph.layers) && graph.layers.length > 0
        ? graph.layers
        : [tasks.map((t) => t.id)];

    const layerHtml = layers
      .map((layerIds, idx) => {
        const cards = layerIds
          .map((tid) => byId.get(tid))
          .filter(Boolean)
          .map((task) => {
            const st = task.status || "pending";
            const deps = Array.isArray(task.depends_on) ? task.depends_on : [];
            const depChips = deps
              .map((depId) => {
                const upstream = byId.get(depId);
                const isDone = upstream && upstream.status === "done";
                return `<button type="button" class="dag-dep-chip ${isDone ? "dep-done" : ""}" data-jump-task="${escapeHtml(depId)}" title="Upstream task ${escapeHtml(depId)} (${escapeHtml((upstream && upstream.status) || "unknown")})">${isDone ? "✓ " : "↳ "}${escapeHtml(depId)}</button>`;
              })
              .join("");

            const canFinish = st !== "done" && st !== "cancelled";
            return `
              <div class="dag-task-card" id="task-card-${escapeHtml(task.id)}" data-task-card="${escapeHtml(task.id)}">
                <div class="dag-task-top">
                  <div class="dag-task-id-wrap">
                    <span class="dag-task-id">[task:${escapeHtml(task.id)}]</span>
                    <span class="task-st-pill task-st-${escapeHtml(st)}">${escapeHtml(st.replace("_", " "))}</span>
                  </div>
                  <div class="dag-task-actions">
                    ${
                      canFinish
                        ? `<button type="button" class="btn-mini" data-task-action="done" data-task-id="${escapeHtml(task.id)}" title="Mark task done & unblock dependents">Done</button>
                           <button type="button" class="btn-mini" data-task-action="cancel" data-task-id="${escapeHtml(task.id)}" title="Cancel task">✕</button>`
                        : ""
                    }
                  </div>
                </div>
                <div class="dag-task-title">${escapeHtml(task.title)}</div>
                ${task.description ? `<div class="dag-task-desc">${escapeHtml(task.description)}</div>` : ""}
                ${
                  depChips
                    ? `<div class="dag-task-deps"><span class="meta-badge">depends on</span>${depChips}</div>`
                    : ""
                }
                <div class="dag-task-meta">
                  ${
                    task.assignee
                      ? `<span class="thread-worker-pill" data-inspect-or-mention="${escapeHtml(task.assignee)}">@${escapeHtml(task.assignee)}</span>`
                      : `<span class="meta-badge">unassigned</span>`
                  }
                  ${
                    task.verifier
                      ? `<span class="meta-badge" title="Required verifier">verify: @${escapeHtml(task.verifier)}</span>`
                      : ""
                  }
                  <span class="meta-badge">#${escapeHtml(task.channel || "main")}</span>
                  ${
                    task.result_seq
                      ? `<button type="button" class="seq-ref-chip" data-seq-ref="${task.result_seq}" title="Jump to result message #${task.result_seq}">#${task.result_seq}</button>`
                      : ""
                  }
                </div>
              </div>
            `;
          })
          .join("");

        const connector =
          idx < layers.length - 1
            ? `<div class="dag-layer-connector">↓ unblocks stage ${idx + 2}</div>`
            : "";

        return `
          <div class="dag-layer-group">
            <div class="dag-layer-header">
              <span>STAGE ${idx + 1}${idx === 0 ? " · ENTRY" : ` · DEPENDS ON STAGE ${idx}`}</span>
              <span>${layerIds.length} task${layerIds.length === 1 ? "" : "s"}</span>
            </div>
            ${cards}
          </div>
          ${connector}
        `;
      })
      .join("");

    el.taskDagLayers.innerHTML = layerHtml;
  }

  async function jumpToTaskCard(taskId) {
    toggleDrawer(true);
    if (state.overviewTab !== "tasks") {
      switchOverviewTab("tasks");
    }
    await loadTaskGraph();
    const card = document.getElementById(`task-card-${taskId}`);
    if (!card) {
      showToast(`Task '${taskId}' not found on DAG board`, "error");
      return;
    }
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("task-highlighted");
    void card.offsetWidth;
    card.classList.add("task-highlighted");
    setTimeout(() => {
      card.classList.remove("task-highlighted");
    }, 1900);
  }

  function renderPlan() {
    const plan = state.plan;
    if (!plan || (typeof plan === "object" && Object.keys(plan).length === 0)) {
      el.planContent.innerHTML = `
        <div class="plan-empty-card">
          <h4>No Swarm Plan Published Yet</h4>
          <p style="margin:0">Click <strong>Presets</strong> in the header to launch a pre-wired team &amp; plan, or publish one via CLI:</p>
          <pre>agent-swarm preset apply codex-claude-cross \\
  --task "Implement feature & verify"</pre>
        </div>
      `;
      return;
    }

    const memberMap = new Map(state.members.map((m) => [m.name, m]));
    const parts = [];

    const goal = plan.goal;
    if (goal) {
      const goalTitle = typeof goal === "string" ? goal : goal.title || "Swarm Goal";
      const goalLine =
        typeof goal === "object" ? goal.line || goal.summary || goal.description || "" : "";
      parts.push(`
        <div class="goal-card">
          <div class="goal-eyebrow">ACTIVE GOAL</div>
          <h3 class="goal-title">${escapeHtml(goalTitle)}</h3>
          ${goalLine ? `<p class="goal-line">${escapeHtml(goalLine)}</p>` : ""}
        </div>
      `);
    }

    const rawThreads = Array.isArray(plan.threads)
      ? plan.threads
      : Array.isArray(plan.workstreams)
      ? plan.workstreams
      : [];

    if (rawThreads.length > 0) {
      const cards = rawThreads.map((th, idx) => {
        const title = th.title || th.name || th.id || `Thread ${idx + 1}`;
        const summary = th.line || th.summary || th.description || "";
        const statusLabel = th.status || "";
        const workers = Array.isArray(th.workers)
          ? th.workers
          : Array.isArray(th.members)
          ? th.members
          : Array.isArray(th.agents)
          ? th.agents
          : th.owner
          ? [th.owner]
          : [];

        const workerPills = workers
          .map((wName) => {
            const clean = String(wName).replace(/^@/, "");
            const live = memberMap.get(clean);
            const st = live ? live.status : "waiting";
            return `
              <span class="thread-worker-pill" data-inspect-or-mention="${escapeHtml(clean)}" title="Click to inspect @${escapeHtml(clean)} (${escapeHtml(st)})">
                <span class="dot ${statusDotClass(st)}"></span>
                @${escapeHtml(clean)}
              </span>
            `;
          })
          .join("");

        return `
          <div class="thread-card">
            <div class="thread-card-header">
              <span class="thread-title">${escapeHtml(title)}</span>
              ${statusLabel ? `<span class="thread-status-badge">${escapeHtml(statusLabel)}</span>` : ""}
            </div>
            ${summary ? `<p class="thread-summary">${escapeHtml(summary)}</p>` : ""}
            ${workerPills ? `<div class="thread-workers">${workerPills}</div>` : ""}
          </div>
        `;
      });

      parts.push(`<div class="threads-list">${cards.join("")}</div>`);
    }

    if (Array.isArray(plan.tasks) && plan.tasks.length > 0) {
      const taskCards = plan.tasks.map((t, idx) => {
        const label = typeof t === "string" ? t : t.title || t.name || t.task || `Task ${idx + 1}`;
        const st = typeof t === "object" && t.status ? t.status : "";
        return `
          <div class="thread-card">
            <div class="thread-card-header">
              <span class="thread-title">${escapeHtml(label)}</span>
              ${st ? `<span class="thread-status-badge">${escapeHtml(st)}</span>` : ""}
            </div>
          </div>
        `;
      });
      parts.push(`<div class="threads-list">${taskCards.join("")}</div>`);
    }

    if (parts.length === 0) {
      parts.push(`<pre class="code-block">${escapeHtml(JSON.stringify(plan, null, 2))}</pre>`);
    }

    el.planContent.innerHTML = parts.join("");
  }

  async function loadTimeline() {
    const chQuery =
      state.activeChannel && state.activeChannel !== "*"
        ? `?channel=${encodeURIComponent(state.activeChannel)}`
        : "";
    try {
      const data = await apiRequest(`/api/timeline${chQuery}`);
      state.timelineItems = Array.isArray(data.items) ? data.items : [];
      if (state.activeChannel === "*") {
        state.timelineCount = state.timelineItems.length;
        el.timelineCountBadge.textContent = String(state.timelineCount);
      }
      renderTimeline();
    } catch (err) {
      el.timelineContent.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderTimeline() {
    if (!state.timelineItems || state.timelineItems.length === 0) {
      el.timelineContent.innerHTML = `
        <div class="plan-empty-card">
          <h4>No Screenshots or Artifacts Yet</h4>
          <p style="margin:0">Workers can attach visual proof or large artifacts directly in board posts:</p>
          <pre>Screenshot: /abs/path/ui.png | Dashboard dark mode
Artifact: /abs/path/report.md | Benchmark report</pre>
        </div>
      `;
      return;
    }

    const cards = state.timelineItems
      .slice()
      .reverse()
      .map((item) => {
        const seq = Number(item.seq);
        const idx = Number(item.index || 0);
        const fname = basenameOf(item.path);
        const mediaUrl = withAuthUrl(`/api/media?seq=${encodeURIComponent(seq)}&index=${encodeURIComponent(idx)}`);
        const isImage = item.kind === "screenshot" || IMAGE_EXT_RE.test(fname);
        const caption = item.caption || fname;

        if (isImage) {
          return `
            <div class="timeline-card">
              <div
                class="timeline-thumb-wrap"
                data-open-media-seq="${seq}"
                data-open-media-idx="${idx}"
                data-open-media-kind="image"
                data-open-media-title="${escapeHtml(fname)}"
                data-open-media-caption="${escapeHtml(caption)}"
                title="Click to open full preview"
              >
                <img class="timeline-thumb-img" src="${mediaUrl}" alt="${escapeHtml(caption)}" loading="lazy" />
              </div>
              <div class="timeline-card-body">
                <div class="timeline-card-meta">
                  <button type="button" class="seq-ref-chip" data-seq-ref="${seq}" title="Jump to message #${seq}">#${seq}</button>
                  <span class="meta-badge">@${escapeHtml(item.sender || "agent")} · #${escapeHtml(item.channel || "main")}</span>
                </div>
                <div class="timeline-card-caption">${escapeHtml(caption)}</div>
              </div>
            </div>
          `;
        }

        return `
          <div class="timeline-card">
            <div
              class="timeline-artifact-banner"
              data-open-media-seq="${seq}"
              data-open-media-idx="${idx}"
              data-open-media-kind="text"
              data-open-media-title="${escapeHtml(fname)}"
              data-open-media-caption="${escapeHtml(caption)}"
              title="Click to preview artifact content"
            >
              <span class="timeline-artifact-name">📄 ${escapeHtml(fname)}</span>
              <span class="meta-badge">Preview</span>
            </div>
            <div class="timeline-card-body">
              <div class="timeline-card-meta">
                <button type="button" class="seq-ref-chip" data-seq-ref="${seq}" title="Jump to message #${seq}">#${seq}</button>
                <span class="meta-badge">@${escapeHtml(item.sender || "agent")} · #${escapeHtml(item.channel || "main")}</span>
              </div>
              <div class="timeline-card-caption">${escapeHtml(caption)}</div>
            </div>
          </div>
        `;
      });

    el.timelineContent.innerHTML = cards.join("");
  }

  /* ---------- Media Lightbox & Artifact Preview Modal ---------- */

  async function openMediaPreview(seq, idx, kind, title, caption) {
    state.lightboxSeq = Number(seq);
    const mediaUrl = withAuthUrl(`/api/media?seq=${encodeURIComponent(seq)}&index=${encodeURIComponent(idx)}`);
    el.mediaModalTitle.textContent = title || `Media #${seq}`;
    el.mediaModalSubtitle.textContent = `#${seq} · ${caption || ""}`;
    el.mediaJumpMsgBtn.textContent = `Jump to #${seq}`;
    el.mediaLightboxModal.classList.remove("hidden");

    if (kind === "image") {
      el.mediaModalBody.innerHTML = `<img class="lightbox-img" src="${mediaUrl}" alt="${escapeHtml(caption || title)}" />`;
      return;
    }

    el.mediaModalBody.innerHTML = `<pre class="lightbox-artifact-pre">Loading artifact...</pre>`;
    try {
      const resp = await fetch(mediaUrl);
      const text = await resp.text();
      if (!resp.ok) {
        throw new Error(text || `HTTP ${resp.status}`);
      }
      el.mediaModalBody.innerHTML = `<pre class="lightbox-artifact-pre">${escapeHtml(text)}</pre>`;
    } catch (err) {
      el.mediaModalBody.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function closeMediaModal() {
    el.mediaLightboxModal.classList.add("hidden");
    el.mediaModalBody.innerHTML = "";
  }

  /* ---------- Worker Inspector Drawer (Steer, Model Switcher, Diff/Merge & Live Logs) ---------- */

  function syncInspectorHeader(resetInputs) {
    const member = state.members.find((m) => m.name === state.inspectorWorker);
    const name = state.inspectorWorker || "worker";
    const st = (member && member.status) || "waiting";
    const wsMode = (member && member.workspace_mode) || "inherit";

    el.inspectorAgentName.textContent = `@${name}`;
    el.inspectorStatusDot.className = `dot ${statusDotClass(st)}`;
    el.inspectorStatusTag.className = `agent-status-label status-tag-${st}`;
    el.inspectorStatusTag.textContent = st;
    el.inspectorDriverBadge.textContent = member ? formatDriverBadge(member) : "spawn";
    el.inspectorDriverBadge.className =
      "meta-badge " + driverBadgeClass(member && member.driver);
    el.inspectorWorkspaceBadge.textContent = wsMode;
    el.inspectorWorkspaceBadge.className =
      "meta-badge" + (wsMode !== "inherit" ? " badge-worktree" : "");

    if (resetInputs && member) {
      const drv = member.driver && member.driver !== "external" ? member.driver : "codex";
      if (Array.from(el.inspectorDriverSelect.options).some((o) => o.value === drv)) {
        el.inspectorDriverSelect.value = drv;
      }
      el.inspectorModelInput.value = member.model || "";
      el.inspectorQuotaFallbackInput.value = state.quotaFallback || "";
    }

    el.inspectorInterruptBtn.disabled = st === "killed";
    el.applyModelSwitchBtn.disabled = st === "killed";

    const isIsolated = wsMode === "worktree" || wsMode === "branch";
    const forceEnabled = Boolean(el.forceMergeToggle && el.forceMergeToggle.checked);
    const hasConflict =
      state.inspectorMergeCheck &&
      state.inspectorMergeCheck.worker === name &&
      state.inspectorMergeCheck.can_merge === false;
    const hasScopeViolation =
      state.inspectorDiffData &&
      state.inspectorDiffData.scope_audit &&
      state.inspectorDiffData.scope_audit.enforced &&
      state.inspectorDiffData.scope_audit.ok === false;

    el.mergeWorktreeBtn.disabled = !isIsolated || (!forceEnabled && (hasConflict || hasScopeViolation));
    el.mergeWorktreeBtn.textContent = forceEnabled ? "Force Merge" : "Merge Worktree";
    el.mergeWorktreeBtn.title = !isIsolated
      ? "Worker uses shared inherit workspace (no isolated branch to merge)"
      : hasConflict && !forceEnabled
      ? "3-way merge conflict predicted — ask worker to rebase first (or check Force)"
      : hasScopeViolation && !forceEnabled
      ? "Blocked by file-scope guardrail violation — fix out-of-scope edits or check Force"
      : `Merge ${member && member.branch_name ? member.branch_name : wsMode} into main repository`;
  }

  function openInspector(workerName, preferredTab, focusSteer) {
    state.inspectorWorker = workerName;
    state.inspectorOpen = true;
    if (preferredTab) {
      state.inspectorTab = preferredTab;
    }
    el.inspectorBackdrop.classList.remove("hidden");
    el.inspectorDrawer.classList.remove("hidden");
    if (el.forceMergeToggle) el.forceMergeToggle.checked = false;
    el.verifyGateOutputBox.classList.add("hidden");
    el.verifyGateOutputBox.innerHTML = "";
    loadWorkerPolicy();
    syncInspectorHeader(true);
    switchInspectorTab(state.inspectorTab);
    if (focusSteer) {
      el.inspectorSteerInput.focus();
    }
  }

  function closeInspector() {
    state.inspectorOpen = false;
    stopLogPolling();
    el.inspectorBackdrop.classList.add("hidden");
    el.inspectorDrawer.classList.add("hidden");
  }

  function switchInspectorTab(tabName) {
    state.inspectorTab = tabName === "logs" ? "logs" : "diff";
    const isDiff = state.inspectorTab === "diff";
    el.tabBtnDiff.classList.toggle("active", isDiff);
    el.tabBtnLogs.classList.toggle("active", !isDiff);
    el.inspectorDiffPane.classList.toggle("hidden", !isDiff);
    el.inspectorLogsPane.classList.toggle("hidden", isDiff);

    if (isDiff) {
      stopLogPolling();
      loadWorkerDiff();
      loadMergeCheck();
    } else {
      state.logAutoScroll = true;
      loadWorkerLogs();
      syncLogPolling();
    }
  }

  function renderMergeCheckBanner(mc) {
    const worker = state.inspectorWorker;
    if (!mc || typeof mc !== "object" || !worker) {
      el.mergeReadinessBanner.classList.add("hidden");
      el.mergeReadinessBanner.innerHTML = "";
      return;
    }

    const canMerge = mc.can_merge !== false;
    const ahead = Number(mc.commits_ahead || 0);
    const behind = Number(mc.commits_behind || 0);
    const conflicts = Array.isArray(mc.conflicting_files) ? mc.conflicting_files : [];

    el.mergeReadinessBanner.className =
      "merge-readiness-slot " + (canMerge ? "merge-banner-ready" : "merge-banner-conflict");
    el.mergeReadinessBanner.classList.remove("hidden");

    if (canMerge) {
      const strategy =
        mc.mode === "inherit"
          ? "Shared Inherit"
          : mc.already_up_to_date
          ? "Already Up-to-Date"
          : mc.fast_forward
          ? "Fast-Forward"
          : "Clean 3-Way Merge";
      el.mergeReadinessBanner.innerHTML = `
        <div class="merge-banner-top">
          <div class="merge-banner-badges">
            <span class="check-badge check-ok">✓ Merge Ready</span>
            <span class="meta-badge">${escapeHtml(strategy)}</span>
            ${
              mc.mode !== "inherit"
                ? `<span class="meta-badge">${ahead} ahead · ${behind} behind</span>`
                : ""
            }
            ${
              mc.dirty_worker
                ? `<span class="meta-badge badge-dirty">uncommitted worktree edits</span>`
                : ""
            }
          </div>
        </div>
        ${mc.summary ? `<div class="merge-banner-summary">${escapeHtml(mc.summary)}</div>` : ""}
      `;
    } else {
      const conflictChips = conflicts
        .map((p) => `<span class="conflict-file-chip">✗ ${escapeHtml(p)}</span>`)
        .join("");
      el.mergeReadinessBanner.innerHTML = `
        <div class="merge-banner-top">
          <div class="merge-banner-badges">
            <span class="check-badge check-error">⚠ Merge Conflict Predicted</span>
            <span class="meta-badge">${ahead} ahead · ${behind} behind</span>
          </div>
          <button
            type="button"
            class="btn btn-xs btn-steer"
            data-request-rebase="${escapeHtml(worker)}"
            title="Prefill @${escapeHtml(worker)} rebase instruction in composer"
          >
            Request Rebase (@${escapeHtml(worker)})
          </button>
        </div>
        <div class="merge-banner-summary">
          ${escapeHtml(mc.summary || `3-way merge simulation found ${conflicts.length} conflicting file(s) against main.`)}
        </div>
        ${conflictChips ? `<div class="conflict-files-list">${conflictChips}</div>` : ""}
      `;
    }
    syncInspectorHeader(false);
  }

  async function loadMergeCheck() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    try {
      const data = await apiRequest(`/api/members/check-merge?name=${encodeURIComponent(worker)}`);
      if (state.inspectorWorker !== worker) return;
      state.inspectorMergeCheck = data;
      renderMergeCheckBanner(data);
    } catch (_) {
      if (state.inspectorWorker === worker) {
        state.inspectorMergeCheck = null;
        el.mergeReadinessBanner.classList.add("hidden");
      }
    }
  }

  function renderUnifiedPatchHtml(patchText) {
    const lines = String(patchText || "").split("\n");
    return lines
      .map((line) => {
        let cls = "diff-line-ctx";
        if (
          line.startsWith("diff --git") ||
          line.startsWith("index ") ||
          line.startsWith("--- ") ||
          line.startsWith("+++ ")
        ) {
          cls = "diff-line-header";
        } else if (line.startsWith("@@")) {
          cls = "diff-line-hunk";
        } else if (line.startsWith("+")) {
          cls = "diff-line-add";
        } else if (line.startsWith("-")) {
          cls = "diff-line-del";
        }
        return `<div class="diff-line ${cls}">${escapeHtml(line) || " "}</div>`;
      })
      .join("");
  }

  async function loadWorkerDiff() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    el.diffSummaryPills.innerHTML = `<span class="meta-badge">Inspecting git workspace...</span>`;
    try {
      const data = await apiRequest(`/api/members/diff?name=${encodeURIComponent(worker)}`);
      if (state.inspectorWorker !== worker) return;
      state.inspectorDiffData = data;
      renderScopeAuditBanner(data.scope_audit, data.policy);
      syncInspectorHeader(false);

      const pills = [];
      if (data.branch_name) {
        pills.push(`<span class="meta-badge badge-worktree">branch: ${escapeHtml(data.branch_name)}</span>`);
      } else {
        pills.push(`<span class="meta-badge">mode: ${escapeHtml(data.mode || "inherit")}</span>`);
      }
      const ahead = Number(data.commits_ahead || 0);
      pills.push(
        `<span class="meta-badge ${ahead > 0 ? "badge-ahead" : ""}">${ahead} commit${ahead === 1 ? "" : "s"} ahead</span>`
      );
      pills.push(
        data.dirty
          ? `<span class="meta-badge badge-dirty">uncommitted edits</span>`
          : `<span class="meta-badge">clean tree</span>`
      );
      el.diffSummaryPills.innerHTML = pills.join("");

      const sections = [];

      if (Array.isArray(data.commit_log) && data.commit_log.length > 0) {
        const commitRows = data.commit_log
          .map((c) => `<div>• ${escapeHtml(c)}</div>`)
          .join("");
        sections.push(`
          <div class="diff-section-box">
            <div class="diff-section-title">COMMITS AHEAD OF BASE (${data.commit_log.length})</div>
            <div class="diff-commits-list">${commitRows}</div>
          </div>
        `);
      }

      if (Array.isArray(data.status_files) && data.status_files.length > 0) {
        const fileRows = data.status_files
          .map((f) => {
            const st = String(f.status || "M").trim();
            const bucket = st === "A" ? "A" : st === "D" ? "D" : st.includes("?") ? "U" : "M";
            return `
              <div class="diff-file-row">
                <span class="file-status-pill file-st-${bucket}">${escapeHtml(st)}</span>
                <span>${escapeHtml(f.path || "")}</span>
              </div>
            `;
          })
          .join("");
        sections.push(`
          <div class="diff-section-box">
            <div class="diff-section-title">UNCOMMITTED WORKING TREE FILES (${data.status_files.length})</div>
            <div class="diff-files-list">${fileRows}</div>
          </div>
        `);
      }

      if (data.patch && String(data.patch).trim()) {
        sections.push(`
          <div class="diff-viewer-box">${renderUnifiedPatchHtml(data.patch)}</div>
          ${
            data.truncated
              ? `<div class="diff-empty-banner">Patch preview truncated to max character limit. Run <code>agent-swarm diff ${escapeHtml(worker)}</code> for full output.</div>`
              : ""
          }
        `);
      } else {
        sections.push(`
          <div class="diff-empty-banner">
            No diff against base repository HEAD for <strong>@${escapeHtml(worker)}</strong>.
          </div>
        `);
      }

      el.diffInspectorBody.innerHTML = sections.join("");
    } catch (err) {
      el.diffSummaryPills.innerHTML = `<span class="meta-badge">Diff unavailable</span>`;
      el.diffInspectorBody.innerHTML = `<div class="diff-empty-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function formatLogHtml(rawContent) {
    const escaped = escapeHtml(rawContent);
    return escaped.replace(
      /^(=== Turn (?:start|end).*===)$/gm,
      '<span class="log-turn-marker">$1</span>'
    );
  }

  async function loadWorkerLogs() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    const lines = Number(el.logLinesSelect.value || 200);
    try {
      const data = await apiRequest(
        `/api/members/logs?name=${encodeURIComponent(worker)}&lines=${lines}`
      );
      if (state.inspectorWorker !== worker) return;

      const lineCount = Number(data.lines || 0);
      el.logsMetaInfo.innerHTML = `
        <span class="meta-badge">${lineCount} line${lineCount === 1 ? "" : "s"}</span>
        ${data.log_path ? `<span class="meta-badge" title="${escapeHtml(data.log_path)}">${escapeHtml(String(data.log_path).split("/").slice(-2).join("/"))}</span>` : ""}
      `;

      if (!data.exists || !data.content) {
        el.workerLogPre.textContent = `No turn logs recorded for @${worker} yet.\nLogs appear automatically as soon as the worker executes a turn.`;
      } else {
        el.workerLogPre.innerHTML = formatLogHtml(data.content);
        if (state.logAutoScroll) {
          el.terminalLogContainer.scrollTop = el.terminalLogContainer.scrollHeight;
        }
      }
    } catch (err) {
      el.workerLogPre.textContent = `Failed loading logs: ${err.message}`;
    }
  }

  function stopLogPolling() {
    if (state.logPollTimer) {
      clearInterval(state.logPollTimer);
      state.logPollTimer = null;
    }
  }

  function syncLogPolling() {
    stopLogPolling();
    if (
      state.inspectorOpen &&
      state.inspectorTab === "logs" &&
      el.liveLogPollToggle.checked
    ) {
      state.logPollTimer = setInterval(() => {
        loadWorkerLogs();
      }, 1500);
    }
  }

  async function handleMergeWorktree() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    const sender = el.senderSelect.value || "human";
    const force = Boolean(el.forceMergeToggle && el.forceMergeToggle.checked);
    const customVerifyCmd = el.policyVerifyCmdInput.value.trim();
    el.mergeWorktreeBtn.disabled = true;
    const origLabel = el.mergeWorktreeBtn.textContent;
    el.mergeWorktreeBtn.textContent = "Merging...";
    try {
      const body = { name: worker, sender, force };
      if (customVerifyCmd) body.verify_cmd = customVerifyCmd;
      const resp = await fetch("/api/members/merge", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(body),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok || res.ok === false) {
        if (res.scope_audit) renderScopeAuditBanner(res.scope_audit, null);
        if (res.verification) renderVerificationGateBox(res.verification);
        throw new Error(res.summary || res.error || `HTTP ${resp.status}`);
      }
      if (res.verification) renderVerificationGateBox(res.verification);
      if (res.audit_message) {
        ingestMessage(res.audit_message, false);
      }
      if (el.forceMergeToggle) el.forceMergeToggle.checked = false;
      showToast(res.summary || `Merged @${worker} into main repo`, "ok");
      await Promise.all([loadWorkerDiff(), loadMergeCheck()]);
    } catch (err) {
      showToast(`Merge blocked: ${err.message}`, "error");
    } finally {
      el.mergeWorktreeBtn.textContent = origLabel;
      syncInspectorHeader(false);
    }
  }

  /* ---------- v0.8 File-Scope Guardrails & Pre-Merge Verification Gate ---------- */

  function renderScopeAuditBanner(scopeAudit, policyObj) {
    const pol =
      policyObj ||
      (state.policies && state.inspectorWorker && state.policies[state.inspectorWorker]) ||
      {};
    const globs = Array.isArray(pol.owned_paths) ? pol.owned_paths : [];

    if (!scopeAudit || !scopeAudit.enforced) {
      el.scopeAuditBanner.innerHTML = `
        <span class="meta-badge">Scope Unrestricted</span>
        <span class="doctor-check-detail">Set owned file globs &amp; verify_cmd below to enforce pre-merge guardrails</span>
      `;
      return;
    }

    if (scopeAudit.ok) {
      const allowedCount = Array.isArray(scopeAudit.allowed_files)
        ? scopeAudit.allowed_files.length
        : 0;
      el.scopeAuditBanner.innerHTML = `
        <div class="merge-banner-badges">
          <span class="check-badge check-ok">✓ Scope Clean (${allowedCount} allowed)</span>
          <span class="meta-badge">${escapeHtml((scopeAudit.owned_paths || globs).join(", "))}</span>
        </div>
      `;
      return;
    }

    const violations = Array.isArray(scopeAudit.violations) ? scopeAudit.violations : [];
    const worker = state.inspectorWorker || "worker";
    el.scopeAuditBanner.innerHTML = `
      <div class="merge-banner-badges">
        <span class="check-badge check-error">⛔ Scope Violation (${violations.length})</span>
        <span class="doctor-check-detail" style="color:var(--status-killed)">${escapeHtml(violations.join(", "))}</span>
      </div>
      <button
        type="button"
        class="btn btn-xs btn-steer"
        data-revert-scope="${escapeHtml(worker)}"
        title="Ask @${escapeHtml(worker)} to revert out-of-scope files"
      >
        Ask Revert
      </button>
    `;
  }

  function renderVerificationGateBox(gate) {
    if (!gate || typeof gate !== "object") {
      el.verifyGateOutputBox.classList.add("hidden");
      return;
    }
    const ok = Boolean(gate.ok);
    const rc = gate.returncode != null ? gate.returncode : ok ? 0 : 1;
    const ms = Number(gate.duration_ms || 0);
    const out = String(gate.output || gate.stdout || gate.stderr || "(no output)").trim();

    el.verifyGateOutputBox.classList.remove("hidden");
    el.verifyGateOutputBox.innerHTML = `
      <div class="merge-banner-top">
        <span class="check-badge ${ok ? "check-ok" : "check-error"}">
          ${ok ? "✓ Verify Gate Passed" : `✗ Verify Gate Failed (rc=${rc})`}
        </span>
        <span class="doctor-check-detail">${escapeHtml(gate.command || "")} · ${ms} ms</span>
      </div>
      <pre>${escapeHtml(out || "(empty output)")}</pre>
    `;
  }

  async function loadWorkerPolicy() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    try {
      const res = await apiRequest(`/api/members/policy?name=${encodeURIComponent(worker)}`);
      if (state.inspectorWorker !== worker) return;
      const pol = res.policy || {};
      state.policies[worker] = pol;
      el.policyOwnedPathsInput.value = Array.isArray(pol.owned_paths)
        ? pol.owned_paths.join(", ")
        : "";
      el.policyVerifyCmdInput.value = pol.verify_cmd || "";
    } catch (_) {}
  }

  async function handleSavePolicySubmit(e) {
    e.preventDefault();
    const worker = state.inspectorWorker;
    if (!worker) return;
    const ownedPaths = el.policyOwnedPathsInput.value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const verifyCmd = el.policyVerifyCmdInput.value.trim();

    el.savePolicyBtn.disabled = true;
    try {
      const res = await apiRequest("/api/members/policy", {
        method: "POST",
        body: {
          name: worker,
          owned_paths: ownedPaths,
          verify_cmd: verifyCmd,
        },
      });
      if (res.policy) {
        state.policies[worker] = res.policy;
      }
      renderRoster();
      await loadWorkerDiff();
      showToast(`Saved guardrails policy for @${worker}`, "ok");
    } catch (err) {
      showToast(`Policy save failed: ${err.message}`, "error");
    } finally {
      el.savePolicyBtn.disabled = false;
    }
  }

  async function handleRunVerifyGate() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    const verifyCmd = el.policyVerifyCmdInput.value.trim();
    el.runVerifyGateBtn.disabled = true;
    const orig = el.runVerifyGateBtn.textContent;
    el.runVerifyGateBtn.textContent = "Verifying...";
    try {
      const resp = await fetch("/api/members/verify", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ name: worker, verify_cmd: verifyCmd || undefined }),
      });
      const res = await resp.json().catch(() => ({}));
      if (res.scope_audit) renderScopeAuditBanner(res.scope_audit, null);
      if (res.verification) {
        renderVerificationGateBox(res.verification);
      } else if (!verifyCmd) {
        showToast("Scope audit checked (set verify_cmd to run a shell test gate)", "ok");
      }
      if (res.ok) {
        showToast(`Verification passed for @${worker}`, "ok");
      } else {
        showToast(`Verification gate reported issues for @${worker}`, "error");
      }
    } catch (err) {
      showToast(`Verify failed: ${err.message}`, "error");
    } finally {
      el.runVerifyGateBtn.disabled = false;
      el.runVerifyGateBtn.textContent = orig;
      syncInspectorHeader(false);
    }
  }

  function handleRequestRevision() {
    const worker = state.inspectorWorker;
    if (!worker) return;
    closeInspector();
    insertIntoComposer(`@${worker} Please revise: `, true);
  }

  async function handleInterruptSteerSubmit(e) {
    e.preventDefault();
    const worker = state.inspectorWorker;
    if (!worker) return;
    const steer = el.inspectorSteerInput.value.trim();
    const sender = el.senderSelect.value || "human";

    el.inspectorInterruptBtn.disabled = true;
    try {
      await apiRequest("/api/members/interrupt", {
        method: "POST",
        body: { name: worker, steer, sender },
      });
      el.inspectorSteerInput.value = "";
      showToast(
        steer
          ? `Interrupted @${worker} & posted [steer] instruction`
          : `Sent soft SIGINT interrupt to @${worker}`,
        "ok"
      );
      const snap = await apiRequest("/api/state");
      applyStateSnapshot(snap);
    } catch (err) {
      showToast(`Interrupt failed: ${err.message}`, "error");
    } finally {
      syncInspectorHeader(false);
    }
  }

  async function handleModelSwitchSubmit(e) {
    e.preventDefault();
    const worker = state.inspectorWorker;
    if (!worker) return;
    const driver = el.inspectorDriverSelect.value;
    const model = el.inspectorModelInput.value.trim();
    const quotaFallback = el.inspectorQuotaFallbackInput.value.trim();

    const body = { name: worker, driver };
    if (model) body.model = model;
    body.quota_fallback = quotaFallback;

    el.applyModelSwitchBtn.disabled = true;
    try {
      await apiRequest("/api/members/model", {
        method: "POST",
        body,
      });
      const snap = await apiRequest("/api/state");
      applyStateSnapshot(snap);
      syncInspectorHeader(true);
      showToast(
        `Updated @${worker} -> driver:${driver}${model ? " (" + model + ")" : ""}`,
        "ok"
      );
    } catch (err) {
      showToast(`Model switch failed: ${err.message}`, "error");
    } finally {
      syncInspectorHeader(false);
    }
  }

  /* ---------- Quick Presets Modal ---------- */

  function normalizePresetsPayload(rawPresets) {
    if (Array.isArray(rawPresets) && rawPresets.length > 0) {
      return rawPresets.map((p) => {
        if (typeof p === "string") {
          return { name: p, title: p, description: "", workers: [] };
        }
        const workers = Array.isArray(p.workers)
          ? p.workers.map((w) => (typeof w === "string" ? w : w.name || ""))
          : Array.isArray(p.members)
          ? p.members.map((w) => (typeof w === "string" ? w : w.name || ""))
          : [];
        return {
          name: p.name || p.id || "preset",
          title: p.title || p.name || "Team Preset",
          description: p.description || p.summary || "",
          workers: workers.filter(Boolean),
        };
      });
    }
    if (rawPresets && typeof rawPresets === "object") {
      const entries = Object.entries(rawPresets);
      if (entries.length > 0) {
        return entries.map(([key, val]) => {
          const obj = val && typeof val === "object" ? val : {};
          const workers = Array.isArray(obj.workers)
            ? obj.workers.map((w) => (typeof w === "string" ? w : w.name || ""))
            : Array.isArray(obj.members)
            ? obj.members.map((w) => (typeof w === "string" ? w : w.name || ""))
            : [];
          return {
            name: obj.name || key,
            title: obj.title || key,
            description: obj.description || obj.summary || "",
            workers: workers.filter(Boolean),
          };
        });
      }
    }
    return FALLBACK_PRESETS;
  }

  function renderPresetCards() {
    if (!state.presets.some((p) => p.name === state.selectedPreset) && state.presets[0]) {
      state.selectedPreset = state.presets[0].name;
    }
    el.presetCardsGrid.innerHTML = state.presets
      .map((p) => {
        const selected = p.name === state.selectedPreset;
        const workerBadges = (p.workers || [])
          .map((w) => `<span class="meta-badge">${escapeHtml(w)}</span>`)
          .join("");
        return `
          <div class="preset-card ${selected ? "selected" : ""}" data-select-preset="${escapeHtml(p.name)}">
            <div class="preset-card-top">
              <span class="preset-card-name">${escapeHtml(p.name)}</span>
              ${p.title && p.title !== p.name ? `<span class="meta-badge badge-driver">${escapeHtml(p.title)}</span>` : ""}
            </div>
            ${p.description ? `<div class="preset-card-desc">${escapeHtml(p.description)}</div>` : ""}
            ${workerBadges ? `<div class="agent-badges">${workerBadges}</div>` : ""}
          </div>
        `;
      })
      .join("");
  }

  async function openPresetsModal() {
    el.presetsModal.classList.remove("hidden");
    renderPresetCards();
    el.presetTaskInput.focus();
    try {
      const data = await apiRequest("/api/presets");
      if (data.presets) {
        state.presets = normalizePresetsPayload(data.presets);
        renderPresetCards();
      }
    } catch (_) {}
  }

  function closePresetsModal() {
    el.presetsModal.classList.add("hidden");
  }

  /* ---------- v0.4 System Doctor Modal ---------- */

  function renderDoctorReport(report, wasRepairCall) {
    const checks = Array.isArray(report.checks) ? report.checks : [];
    const hasErr = checks.some((c) => c.status === "error") || report.ok === false;
    const hasWarn = checks.some((c) => c.status === "warn");

    const overallCls = hasErr ? "check-error" : hasWarn ? "check-warn" : "check-ok";
    const overallText = hasErr
      ? "ERRORS DETECTED"
      : hasWarn
      ? "HEALTHY WITH WARNINGS"
      : "ALL SYSTEMS HEALTHY";

    el.doctorSummaryBar.innerHTML = `
      <span class="check-badge ${overallCls}">${overallText}</span>
      ${report.python_version ? `<span class="meta-badge">Python ${escapeHtml(report.python_version)}</span>` : ""}
      ${report.sqlite_version ? `<span class="meta-badge">SQLite ${escapeHtml(report.sqlite_version)}</span>` : ""}
    `;

    const repaired = Array.isArray(report.repaired) ? report.repaired : [];
    if (repaired.length > 0) {
      el.doctorRepairedBanner.className = "doctor-repaired-banner banner-ok";
      el.doctorRepairedBanner.textContent = `Self-repaired (${repaired.length}): ${repaired.join(" · ")}`;
      el.doctorRepairedBanner.classList.remove("hidden");
    } else if (wasRepairCall) {
      el.doctorRepairedBanner.className = "doctor-repaired-banner banner-ok";
      el.doctorRepairedBanner.textContent = "Self-repair check complete: no stale daemon metadata or orphaned worker PIDs found.";
      el.doctorRepairedBanner.classList.remove("hidden");
    } else {
      el.doctorRepairedBanner.classList.add("hidden");
    }

    el.doctorChecksList.innerHTML = checks
      .map((c) => {
        const st = c.status === "error" ? "error" : c.status === "warn" ? "warn" : "ok";
        return `
          <div class="doctor-check-card">
            <div class="doctor-check-top">
              <span class="doctor-check-title">
                <span class="check-badge check-${st}">${escapeHtml(st)}</span>
                <span>${escapeHtml(c.id || "check")} — ${escapeHtml(c.summary || "")}</span>
              </span>
            </div>
            ${c.detail ? `<div class="doctor-check-detail">${escapeHtml(c.detail)}</div>` : ""}
          </div>
        `;
      })
      .join("");

    const drivers = Array.isArray(report.drivers) ? report.drivers : [];
    el.doctorDriversList.innerHTML = drivers.length
      ? drivers
          .map((d) => {
            const avail = Boolean(d.available);
            const name = d.driver || d.name || "driver";
            const binPath = d.binary_path || d.command || (avail ? "built-in" : "not found on PATH");
            return `
              <div class="doctor-driver-row">
                <span>
                  <span class="check-badge ${avail ? "check-ok" : "check-warn"}">${avail ? "ready" : "missing"}</span>
                  <strong>${escapeHtml(name)}</strong>
                </span>
                <span class="doctor-driver-path" title="${escapeHtml(binPath)}">${escapeHtml(binPath)}</span>
              </div>
            `;
          })
          .join("")
      : `<div class="doctor-check-detail">No driver details returned.</div>`;
  }

  async function loadDoctorDiagnostics() {
    el.doctorSummaryBar.innerHTML = `<span class="meta-badge">Running environment diagnostics...</span>`;
    try {
      const resp = await fetch("/api/doctor", { headers: authHeaders() });
      const data = await resp.json();
      if (resp.status === 401) {
        promptAuthUnlock(data.error);
        return;
      }
      renderDoctorReport(data, false);
    } catch (err) {
      el.doctorSummaryBar.innerHTML = `<span class="check-badge check-error">Doctor error: ${escapeHtml(err.message)}</span>`;
    }
  }

  async function runDoctorSelfRepair() {
    el.doctorRepairBtn.disabled = true;
    try {
      const resp = await fetch("/api/doctor/repair", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: "{}",
      });
      const data = await resp.json();
      if (resp.status === 401) {
        promptAuthUnlock(data.error);
        return;
      }
      renderDoctorReport(data, true);
      const snap = await apiRequest("/api/state");
      applyStateSnapshot(snap);
      showToast("Completed Doctor self-repair pass", "ok");
    } catch (err) {
      showToast(`Repair failed: ${err.message}`, "error");
    } finally {
      el.doctorRepairBtn.disabled = false;
    }
  }

  function openDoctorModal() {
    el.doctorModal.classList.remove("hidden");
    el.doctorRepairedBanner.classList.add("hidden");
    loadDoctorDiagnostics();
  }

  function closeDoctorModal() {
    el.doctorModal.classList.add("hidden");
  }

  /* ---------- v0.4 Declarative swarm.toml Modal ---------- */

  function setConfigBanner(text, level) {
    if (!text) {
      el.configResultBanner.classList.add("hidden");
      return;
    }
    const cls = level === "error" ? "banner-error" : level === "warn" ? "banner-warn" : "banner-ok";
    el.configResultBanner.className = `config-result-banner ${cls}`;
    el.configResultBanner.textContent = text;
    el.configResultBanner.classList.remove("hidden");
  }

  async function loadExportedConfigToml() {
    setConfigBanner("", "");
    try {
      const res = await apiRequest("/api/config/export");
      el.configTomlTextarea.value = res.toml || "";
    } catch (err) {
      setConfigBanner(`Export failed: ${err.message}`, "error");
    }
  }

  function openConfigModal() {
    el.configModal.classList.remove("hidden");
    loadExportedConfigToml();
  }

  function closeConfigModal() {
    el.configModal.classList.add("hidden");
  }

  /* ---------- v0.9 + v1.4 Multi-Swarm Workspace Hub & 6-Client HTTP MCP Switcher ---------- */

  const HUB_CLIENT_SPECS = {
    codex: {
      label: "Codex",
      configPath: "~/.codex/config.toml (or .codex/config.toml)",
      installTarget: "codex",
    },
    claude: {
      label: "Claude Code",
      configPath: "~/.claude.json (or .mcp.json)",
      installTarget: "claude",
    },
    gemini: {
      label: "Gemini CLI",
      configPath: "~/.gemini/settings.json (or .gemini/settings.json)",
      installTarget: "gemini",
    },
    cursor: {
      label: "Cursor",
      configPath: "~/.cursor/mcp.json (or .cursor/mcp.json)",
      installTarget: "cursor",
    },
    windsurf: {
      label: "Windsurf",
      configPath: "~/.codeium/windsurf/mcp_config.json (or .windsurf/mcp.json)",
      installTarget: "windsurf",
    },
    opencode: {
      label: "OpenCode",
      configPath: "~/.config/opencode/opencode.json (or opencode.json)",
      installTarget: "opencode",
    },
  };

  function buildHubClientInstallCmd(clientKey) {
    const spec = HUB_CLIENT_SPECS[clientKey] || HUB_CLIENT_SPECS.codex;
    const mcpEndpoint = state.mcpUrl || `${window.location.origin}/mcp`;
    return `agent-swarm install ${spec.installTarget} --http-url "${mcpEndpoint}" --write`;
  }

  function buildHubClientSnippet(clientKey) {
    const key = HUB_CLIENT_SPECS[clientKey] ? clientKey : "codex";
    const mcpEndpoint = state.mcpUrl || `${window.location.origin}/mcp`;

    if (key === "codex") {
      return (
        `[mcp_servers.agent_swarm]\n` +
        `url = "${mcpEndpoint}"\n` +
        (state.authRequired ? `bearer_token_env_var = "SWARM_AUTH_TOKEN"` : `# No Bearer token required on local loopback`)
      );
    }

    if (key === "opencode") {
      const entry = {
        type: "remote",
        url: mcpEndpoint,
        enabled: true,
      };
      if (state.authRequired) {
        entry.headers = { Authorization: "Bearer {env:SWARM_AUTH_TOKEN}" };
      }
      return JSON.stringify({ mcp: { "agent-swarm": entry } }, null, 2);
    }

    if (key === "gemini") {
      const entry = { httpUrl: mcpEndpoint };
      if (state.authRequired) {
        entry.headers = { Authorization: "Bearer $SWARM_AUTH_TOKEN" };
      }
      return JSON.stringify({ mcpServers: { "agent-swarm": entry } }, null, 2);
    }

    if (key === "claude") {
      const entry = { type: "http", url: mcpEndpoint };
      if (state.authRequired) {
        entry.headers = { Authorization: "Bearer ${SWARM_AUTH_TOKEN}" };
      }
      return JSON.stringify({ mcpServers: { "agent-swarm": entry } }, null, 2);
    }

    if (key === "windsurf") {
      const entry = { serverUrl: mcpEndpoint };
      if (state.authRequired) {
        entry.headers = { Authorization: "Bearer ${env:SWARM_AUTH_TOKEN}" };
      }
      return JSON.stringify({ mcpServers: { "agent-swarm": entry } }, null, 2);
    }

    // cursor
    const cursorEntry = { url: mcpEndpoint };
    if (state.authRequired) {
      cursorEntry.headers = { Authorization: "Bearer ${env:SWARM_AUTH_TOKEN}" };
    }
    return JSON.stringify({ mcpServers: { "agent-swarm": cursorEntry } }, null, 2);
  }

  function renderHubClientSnippet() {
    const key = HUB_CLIENT_SPECS[state.hubClient] ? state.hubClient : "codex";
    const spec = HUB_CLIENT_SPECS[key];
    if (el.hubClientTabs) {
      const btns = el.hubClientTabs.querySelectorAll("[data-hub-client]");
      btns.forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.hubClient === key);
      });
    }
    if (el.hubClientConfigPath) {
      el.hubClientConfigPath.textContent = spec.configPath;
    }
    if (el.hubClientSnippetPre) {
      el.hubClientSnippetPre.textContent = buildHubClientSnippet(key);
    }
    if (el.copyHubClientSnippetBtn) {
      el.copyHubClientSnippetBtn.textContent = `Copy ${spec.label} Config`;
    }
  }

  function buildPythonSdkSnippet() {
    const dbLiteral = state.dbPath || ".swarm/swarm.db";
    const mcpEndpoint = state.mcpUrl || `${window.location.origin}/mcp`;
    const authArg = state.authRequired ? `, auth_token=os.environ["SWARM_AUTH_TOKEN"]` : "";
    const osImport = state.authRequired ? "import os\n" : "";
    return (
      `${osImport}from agent_swarm import SwarmClient\n\n` +
      `# 1) Local SQLite + In-Process Python Callable Worker\n` +
      `with SwarmClient(db_path="${dbLiteral}", embedded_runner=True) as client:\n` +
      `    client.register_callable_worker("py-helper", lambda ctx: "@coordinator [done] ready")\n` +
      `    client.post("@py-helper run check")\n\n` +
      `# 2) Remote Streamable HTTP /mcp Client\n` +
      `with SwarmClient(http_url="${mcpEndpoint}", agent_name="sdk-client"${authArg}) as remote:\n` +
      `    print(remote.status())`
    );
  }

  async function loadSwarmsHub() {
    const mcpEndpoint = state.mcpUrl || `${window.location.origin}/mcp`;
    el.hubMcpUrlText.textContent = mcpEndpoint;
    el.hubAuthStatusBadge.className =
      "check-badge " + (state.authRequired ? "check-warn" : "check-ok");
    el.hubAuthStatusBadge.textContent = state.authRequired
      ? "Bearer Auth Protected"
      : "Local Loopback";
    if (el.hubSdkSnippetPre) {
      el.hubSdkSnippetPre.textContent = buildPythonSdkSnippet();
    }
    renderHubClientSnippet();

    el.hubSwarmsList.innerHTML = `<span class="meta-badge">Scanning registered local swarms...</span>`;
    try {
      const data = await apiRequest("/api/swarms");
      if (data.mcp_url) {
        state.mcpUrl = data.mcp_url;
        el.hubMcpUrlText.textContent = data.mcp_url;
        if (el.hubSdkSnippetPre) {
          el.hubSdkSnippetPre.textContent = buildPythonSdkSnippet();
        }
        renderHubClientSnippet();
      }
      const list = Array.isArray(data.swarms) ? data.swarms : [];
      state.discoveredSwarms = list;
      const currentDb = data.current_db || state.dbPath;

      if (list.length === 0) {
        el.hubSwarmsList.innerHTML = `<div class="doctor-check-detail">No registered swarms discovered yet.</div>`;
        return;
      }

      el.hubSwarmsList.innerHTML = list
        .map((sw) => {
          const isCurrent = currentDb && sw.db_path === currentDb;
          const mc = sw.member_counts || {};
          const working = Number(mc.working || 0);
          const waiting = Number(mc.waiting || 0);
          const runnerAlive = Boolean(sw.runner_alive);
          return `
            <div class="hub-swarm-card ${isCurrent ? "is-current-swarm" : ""}">
              <div class="hub-swarm-top">
                <div class="merge-banner-badges">
                  <strong>${escapeHtml(sw.title || "Untitled Swarm")}</strong>
                  ${isCurrent ? `<span class="check-badge check-ok">current</span>` : ""}
                  <span class="meta-badge">head #${Number(sw.head_seq || 0)}</span>
                  <span class="meta-badge">${working} working · ${waiting} waiting</span>
                  <span class="check-badge ${runnerAlive ? "check-ok" : "check-warn"}">${runnerAlive ? "runner up" : "runner idle"}</span>
                  ${sw.auth_enabled ? `<span class="meta-badge badge-worktree">auth</span>` : ""}
                </div>
                ${
                  sw.web_url && !isCurrent
                    ? `<a class="btn btn-xs btn-subtle export-link" href="${escapeHtml(sw.web_url)}" target="_blank" rel="noopener">Open Dashboard ↗</a>`
                    : ""
                }
              </div>
              <div class="doctor-check-detail">${escapeHtml(sw.db_path || "")}</div>
            </div>
          `;
        })
        .join("");
    } catch (err) {
      el.hubSwarmsList.innerHTML = `<div class="doctor-check-detail">${escapeHtml(err.message)}</div>`;
    }
  }

  function openHubModal() {
    el.hubModal.classList.remove("hidden");
    loadSwarmsHub();
  }

  function closeHubModal() {
    el.hubModal.classList.add("hidden");
  }

  async function handleValidateOrApplyConfig(op) {
    const toml = el.configTomlTextarea.value;
    if (!toml.trim()) {
      setConfigBanner("Enter or export a non-empty swarm.toml configuration first.", "error");
      return;
    }
    el.validateConfigBtn.disabled = true;
    el.applyConfigBtn.disabled = true;
    try {
      const res = await apiRequest("/api/config/apply", {
        method: "POST",
        body: { toml, op },
      });
      if (op === "validate") {
        const cfg = res.config || {};
        const wCount = Array.isArray(cfg.workers) ? cfg.workers.length : 0;
        const cCount = Array.isArray(cfg.channels) ? cfg.channels.length : 0;
        setConfigBanner(
          `Valid swarm.toml · title="${cfg.title || ""}" · ${wCount} worker(s) · ${cCount} channel(s)`,
          "ok"
        );
      } else {
        const added = Array.isArray(res.added_workers) ? res.added_workers.length : 0;
        const skipped = Array.isArray(res.skipped_workers) ? res.skipped_workers.length : 0;
        setConfigBanner(
          `Applied swarm.toml · added ${added} worker(s), skipped ${skipped} existing worker(s)`,
          "ok"
        );
        const [snap, msgPayload] = await Promise.all([
          apiRequest("/api/state"),
          apiRequest(`/api/messages?since=${state.sseCursor}&channel=*&limit=300`),
        ]);
        applyStateSnapshot(snap);
        for (const m of msgPayload.messages || []) {
          ingestMessage(m, false);
        }
        showToast("Applied swarm.toml configuration", "ok");
      }
    } catch (err) {
      setConfigBanner(err.message, "error");
    } finally {
      el.validateConfigBtn.disabled = false;
      el.applyConfigBtn.disabled = false;
    }
  }

  /* ---------- Rendering: Message Board ---------- */

  function messageMatchesFilter(msg) {
    if (state.activeChannel !== "*" && msg.channel !== state.activeChannel) {
      return false;
    }
    if (!state.filterQuery) return true;
    const q = state.filterQuery.toLowerCase();
    return (
      `#${msg.seq}`.includes(q) ||
      String(msg.sender || "").toLowerCase().includes(q) ||
      String(msg.channel || "").toLowerCase().includes(q) ||
      String(msg.text || "").toLowerCase().includes(q)
    );
  }

  function buildMessageElement(msg) {
    const article = document.createElement("article");
    const roleClass =
      msg.sender === "human"
        ? "msg-human"
        : msg.sender === "coordinator"
        ? "msg-coordinator"
        : "";
    article.className = `msg-card ${roleClass}`.trim();
    article.id = `msg-${msg.seq}`;
    article.dataset.seq = String(msg.seq);

    const senderColor = colorForSender(msg.sender);
    article.innerHTML = `
      <div class="msg-header">
        <div class="msg-header-left">
          <button type="button" class="seq-badge" data-insert-seq="#${msg.seq}" title="Reference #${msg.seq} in composer">#${msg.seq}</button>
          <span class="sender-pill" style="color:${senderColor}" data-insert-mention="@${escapeHtml(msg.sender)}" title="Mention @${escapeHtml(msg.sender)}">${escapeHtml(msg.sender)}</span>
          <button type="button" class="msg-channel-chip" data-select-channel="${escapeHtml(msg.channel || "main")}" title="Filter by #${escapeHtml(msg.channel || "main")}">#${escapeHtml(msg.channel || "main")}</button>
        </div>
        <time class="msg-time">${escapeHtml(formatTimestamp(msg.created_at))}</time>
      </div>
      <div class="msg-body">${renderRichMessageText(msg.text)}</div>
      ${renderInlineMediaStrip(msg)}
    `;
    return article;
  }

  function renderAllMessages() {
    const visible = state.messages.filter(messageMatchesFilter);
    el.messageStream.innerHTML = "";
    if (visible.length === 0) {
      el.messageStream.appendChild(el.emptyBoardState);
      el.emptyBoardState.classList.remove("hidden");
      return;
    }
    el.emptyBoardState.classList.add("hidden");
    const frag = document.createDocumentFragment();
    for (const m of visible) {
      frag.appendChild(buildMessageElement(m));
    }
    el.messageStream.appendChild(frag);
    if (state.autoScroll) {
      scrollToBottom();
    }
  }

  function ingestMessage(msg, isInitialLoad) {
    const seq = Number(msg.seq);
    if (!seq || state.messagesBySeq.has(seq)) return false;

    state.messagesBySeq.set(seq, msg);
    state.messages.push(msg);
    if (state.messages.length > 1 && state.messages[state.messages.length - 2].seq > seq) {
      state.messages.sort((a, b) => a.seq - b.seq);
    }
    if (seq > state.headSeq) state.headSeq = seq;
    if (seq > state.sseCursor) state.sseCursor = seq;

    const ch = msg.channel || "main";
    if (!isInitialLoad && state.activeChannel !== "*" && state.activeChannel !== ch) {
      state.unreadByChannel[ch] = (state.unreadByChannel[ch] || 0) + 1;
      renderChannels();
    }

    if (!isInitialLoad) {
      const hasMedia = parseMessageMediaItems(msg.text).length > 0;
      if (hasMedia) {
        state.timelineCount += parseMessageMediaItems(msg.text).length;
        if (state.overviewTab === "timeline") {
          loadTimeline();
        }
      }
      renderHeader();
      if (messageMatchesFilter(msg)) {
        el.emptyBoardState.classList.add("hidden");
        el.messageStream.appendChild(buildMessageElement(msg));
        if (state.autoScroll) {
          scrollToBottom();
        } else {
          el.jumpLatestBtn.classList.remove("hidden");
        }
      }
    }
    return true;
  }

  function scrollToBottom() {
    el.messageStream.scrollTop = el.messageStream.scrollHeight;
    el.jumpLatestBtn.classList.add("hidden");
  }

  function jumpToSequence(seqNum) {
    const targetId = `msg-${seqNum}`;
    let card = document.getElementById(targetId);

    if (!card && state.messagesBySeq.has(Number(seqNum))) {
      state.activeChannel = "*";
      state.filterQuery = "";
      el.messageFilterInput.value = "";
      renderChannels();
      renderAllMessages();
      card = document.getElementById(targetId);
    }

    if (!card) {
      showToast(`Message #${seqNum} is not in loaded history`, "error");
      return;
    }

    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("seq-highlighted");
    void card.offsetWidth;
    card.classList.add("seq-highlighted");
    setTimeout(() => {
      card.classList.remove("seq-highlighted");
    }, 1900);
  }

  /* ---------- State Snapshot & SSE Stream ---------- */

  function applyStateSnapshot(snap) {
    if (!snap || typeof snap !== "object") return;
    if (typeof snap.version === "string" && snap.version) state.version = snap.version;
    if (typeof snap.title === "string") state.title = snap.title;
    if (typeof snap.db_path === "string") state.dbPath = snap.db_path;
    if (typeof snap.head_seq === "number" && snap.head_seq > state.headSeq) {
      state.headSeq = snap.head_seq;
    }
    state.plan = snap.plan || null;
    if (Array.isArray(snap.members)) state.members = snap.members;
    if (Array.isArray(snap.channels)) state.channels = snap.channels;
    state.stall = snap.stall || null;
    if (typeof snap.quota_fallback === "string") {
      state.quotaFallback = snap.quota_fallback;
    }
    const prevTimelineCount = state.timelineCount;
    if (typeof snap.timeline_count === "number") {
      state.timelineCount = snap.timeline_count;
    }
    const prevTaskDigest = JSON.stringify(state.taskCounts || {});
    if (snap.task_counts && typeof snap.task_counts === "object") {
      state.taskCounts = snap.task_counts;
    }
    const prevTurns = state.totalTurns;
    if (typeof snap.total_turns === "number") {
      state.totalTurns = snap.total_turns;
    }
    const prevCpCount = state.checkpointCount;
    if (typeof snap.checkpoint_count === "number") {
      state.checkpointCount = snap.checkpoint_count;
    }
    const prevHookCount = state.hookCount;
    if (typeof snap.hook_count === "number") {
      state.hookCount = snap.hook_count;
    }
    const prevMemCount = state.memoryCount;
    const prevPinnedMemCount = state.pinnedMemoryCount;
    if (typeof snap.memory_count === "number") {
      state.memoryCount = snap.memory_count;
    }
    if (typeof snap.pinned_memory_count === "number") {
      state.pinnedMemoryCount = snap.pinned_memory_count;
    }
    if (snap.policies && typeof snap.policies === "object") {
      state.policies = snap.policies;
    }
    if (Array.isArray(snap.scope_collisions)) {
      state.scopeCollisions = snap.scope_collisions;
    }
    if (typeof snap.auth_required === "boolean") {
      state.authRequired = snap.auth_required;
    }
    if (typeof snap.mcp_url === "string" && snap.mcp_url) {
      state.mcpUrl = snap.mcp_url;
    }

    renderHeader();
    renderChannels();
    renderRoster();
    renderPlan();
    if (state.overviewTab === "timeline" && state.timelineCount !== prevTimelineCount) {
      loadTimeline();
    }
    if (state.overviewTab === "tasks" && JSON.stringify(state.taskCounts) !== prevTaskDigest) {
      loadTaskGraph();
    }
    if (state.overviewTab === "stats" && state.totalTurns !== prevTurns) {
      loadTelemetryStats();
    }
    if (state.overviewTab === "stats" && state.checkpointCount !== prevCpCount) {
      loadCheckpoints();
    }
    if (state.overviewTab === "stats" && state.hookCount !== prevHookCount) {
      loadHooks();
    }
    if (
      state.overviewTab === "memory" &&
      (state.memoryCount !== prevMemCount || state.pinnedMemoryCount !== prevPinnedMemCount)
    ) {
      loadMemoryVault();
    }
  }

  function setSseBadge(mode) {
    el.sseStatusPill.classList.remove("sse-connecting", "sse-live", "sse-reconnecting");
    if (mode === "live") {
      el.sseStatusPill.classList.add("sse-live");
      el.sseStatusText.textContent = "LIVE SSE";
    } else if (mode === "reconnecting") {
      el.sseStatusPill.classList.add("sse-reconnecting");
      el.sseStatusText.textContent = "RECONNECTING";
    } else {
      el.sseStatusPill.classList.add("sse-connecting");
      el.sseStatusText.textContent = "CONNECTING";
    }
  }

  function connectEventStream() {
    if (state.eventSource) {
      state.eventSource.close();
    }
    setSseBadge("connecting");
    const es = new EventSource(withAuthUrl(`/api/events?since=${state.sseCursor}`));
    state.eventSource = es;

    es.onopen = function () {
      setSseBadge("live");
    };

    es.addEventListener("message", function (ev) {
      try {
        const msg = JSON.parse(ev.data);
        ingestMessage(msg, false);
      } catch (_) {}
    });

    es.addEventListener("state", function (ev) {
      try {
        const snap = JSON.parse(ev.data);
        applyStateSnapshot(snap);
      } catch (_) {}
    });

    es.onerror = function () {
      setSseBadge("reconnecting");
    };
  }

  /* ---------- Interactive Event Handlers ---------- */

  function selectChannel(chName) {
    state.activeChannel = chName;
    if (chName === "*") {
      state.unreadByChannel = {};
    } else {
      state.unreadByChannel[chName] = 0;
    }
    state.autoScroll = true;
    renderChannels();
    renderMentionQuickBar();
    renderAllMessages();
    if (state.overviewTab === "timeline") {
      loadTimeline();
    }
  }

  async function handleKillClick(agentName) {
    if (state.confirmKillAgent !== agentName) {
      state.confirmKillAgent = agentName;
      clearTimeout(state.confirmKillTimer);
      state.confirmKillTimer = setTimeout(() => {
        state.confirmKillAgent = null;
        renderRoster();
      }, 3200);
      renderRoster();
      return;
    }

    state.confirmKillAgent = null;
    clearTimeout(state.confirmKillTimer);
    try {
      const res = await apiRequest("/api/members/kill", {
        method: "POST",
        body: { name: agentName },
      });
      const count = Array.isArray(res.killed) ? res.killed.length : 1;
      showToast(`Terminated ${count > 1 ? count + " members" : "@" + agentName}`, "ok");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function toggleDrawer(force) {
    state.drawerOpen = typeof force === "boolean" ? force : !state.drawerOpen;
    el.workspaceGrid.classList.toggle("drawer-closed", !state.drawerOpen);
    el.togglePlanBtn.classList.toggle("active", state.drawerOpen);
  }

  function bindEvents() {
    el.themeToggleBtn.addEventListener("click", () => {
      const next = el.html.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
    });

    el.togglePlanBtn.addEventListener("click", () => toggleDrawer());
    el.closeDrawerBtn.addEventListener("click", () => toggleDrawer(false));
    el.overviewTabPlan.addEventListener("click", () => switchOverviewTab("plan"));
    el.overviewTabTasks.addEventListener("click", () => switchOverviewTab("tasks"));
    el.overviewTabTimeline.addEventListener("click", () => switchOverviewTab("timeline"));
    el.overviewTabStats.addEventListener("click", () => switchOverviewTab("stats"));
    if (el.overviewTabMemory) {
      el.overviewTabMemory.addEventListener("click", () => switchOverviewTab("memory"));
    }

    // v1.5 Shared Knowledge Memory Vault events
    if (el.toggleMemoryFormBtn) {
      el.toggleMemoryFormBtn.addEventListener("click", () => {
        const willOpen = el.memoryForm.classList.contains("hidden");
        el.memoryForm.classList.toggle("hidden", !willOpen);
        if (willOpen) {
          if (!el.memoryNamespaceInput.value.trim()) {
            el.memoryNamespaceInput.value = "global";
          }
          el.memoryKeyInput.focus();
        }
      });
    }
    if (el.cancelMemoryFormBtn) {
      el.cancelMemoryFormBtn.addEventListener("click", () => {
        el.memoryForm.classList.add("hidden");
        el.memoryForm.reset();
        el.memoryNamespaceInput.value = "global";
        el.memoryPinCheckbox.checked = true;
      });
    }
    if (el.memorySearchInput) {
      el.memorySearchInput.addEventListener("input", () => {
        clearTimeout(state.memorySearchTimer);
        state.memorySearchTimer = setTimeout(() => {
          loadMemoryVault();
        }, 160);
      });
    }
    if (el.memoryPinnedOnlyToggle) {
      el.memoryPinnedOnlyToggle.addEventListener("change", () => {
        loadMemoryVault();
      });
    }
    if (el.memoryForm) {
      el.memoryForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const namespace = el.memoryNamespaceInput.value.trim().toLowerCase() || "global";
        const key = el.memoryKeyInput.value.trim();
        const value = el.memoryValueInput.value.trim();
        if (!key || !value) return;
        const tags = el.memoryTagsInput.value
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        const pinned = Boolean(el.memoryPinCheckbox.checked);
        const sender = el.senderSelect.value || "human";

        el.saveMemorySubmitBtn.disabled = true;
        try {
          const res = await apiRequest("/api/memory", {
            method: "POST",
            body: {
              op: "set",
              namespace,
              key,
              value,
              tags,
              pinned,
              sender,
            },
          });
          el.memoryKeyInput.value = "";
          el.memoryValueInput.value = "";
          el.memoryTagsInput.value = "";
          el.memoryForm.classList.add("hidden");
          const snap = await apiRequest("/api/state");
          applyStateSnapshot(snap);
          await loadMemoryVault();
          const ver = (res.entry && res.entry.version) || 1;
          showToast(`Saved ${namespace}/${key} (v${ver})`, "ok");
        } catch (err) {
          showToast(`Memory save failed: ${err.message}`, "error");
        } finally {
          el.saveMemorySubmitBtn.disabled = false;
        }
      });
    }
    if (el.memoryEntriesList) {
      el.memoryEntriesList.addEventListener("click", async (e) => {
        const pinBtn = e.target.closest("[data-toggle-pin-key]");
        if (pinBtn) {
          const ns = pinBtn.dataset.togglePinNs || "global";
          const key = pinBtn.dataset.togglePinKey;
          const found = (state.memoryEntries || []).find(
            (m) => (m.namespace || "global") === ns && m.key === key
          );
          if (!found) return;
          const nextPinned = !Boolean(found.pinned);
          try {
            await apiRequest("/api/memory", {
              method: "POST",
              body: {
                op: "set",
                namespace: ns,
                key,
                value: found.value,
                tags: found.tags,
                pinned: nextPinned,
                source_seq: found.source_seq,
                sender: el.senderSelect.value || "human",
              },
            });
            const snap = await apiRequest("/api/state");
            applyStateSnapshot(snap);
            await loadMemoryVault();
            showToast(`${nextPinned ? "Pinned" : "Unpinned"} ${ns}/${key}`, "ok");
          } catch (err) {
            showToast(`Pin toggle failed: ${err.message}`, "error");
          }
          return;
        }

        const editBtn = e.target.closest("[data-edit-mem-key]");
        if (editBtn) {
          const ns = editBtn.dataset.editMemNs || "global";
          const key = editBtn.dataset.editMemKey;
          const found = (state.memoryEntries || []).find(
            (m) => (m.namespace || "global") === ns && m.key === key
          );
          if (!found) return;
          el.memoryNamespaceInput.value = ns;
          el.memoryKeyInput.value = key;
          el.memoryValueInput.value = found.value || "";
          el.memoryTagsInput.value = Array.isArray(found.tags) ? found.tags.join(", ") : "";
          el.memoryPinCheckbox.checked = Boolean(found.pinned);
          el.memoryForm.classList.remove("hidden");
          el.memoryValueInput.focus();
          return;
        }

        const delBtn = e.target.closest("[data-delete-mem-key]");
        if (delBtn) {
          const ns = delBtn.dataset.deleteMemNs || "global";
          const key = delBtn.dataset.deleteMemKey;
          try {
            await apiRequest("/api/memory", {
              method: "POST",
              body: { op: "delete", namespace: ns, key },
            });
            const snap = await apiRequest("/api/state");
            applyStateSnapshot(snap);
            await loadMemoryVault();
            showToast(`Deleted ${ns}/${key}`, "ok");
          } catch (err) {
            showToast(`Delete failed: ${err.message}`, "error");
          }
          return;
        }

        const seqBtn = e.target.closest("[data-seq-ref]");
        if (seqBtn) {
          jumpToSequence(Number(seqBtn.dataset.seqRef));
        }
      });
    }

    // v0.6 FTS5 Search & Board Compaction events
    el.ftsSearchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearTimeout(state.ftsTimer);
      runFtsSearch(el.ftsSearchInput.value);
    });
    el.ftsSearchInput.addEventListener("input", () => {
      clearTimeout(state.ftsTimer);
      const val = el.ftsSearchInput.value;
      if (!val.trim()) {
        runFtsSearch("");
        return;
      }
      state.ftsTimer = setTimeout(() => {
        runFtsSearch(val);
      }, 200);
    });
    el.closeSearchPanelBtn.addEventListener("click", () => {
      el.ftsSearchInput.value = "";
      runFtsSearch("");
    });
    el.searchResultsList.addEventListener("click", async (e) => {
      const seqBtn = e.target.closest("[data-seq-ref]");
      if (seqBtn) {
        const seqNum = Number(seqBtn.dataset.seqRef);
        if (!state.messagesBySeq.has(seqNum)) {
          try {
            const fetched = await apiRequest(`/api/messages?seqs=${seqNum}`);
            for (const m of fetched.messages || []) {
              ingestMessage(m, true);
            }
            renderAllMessages();
          } catch (_) {}
        }
        jumpToSequence(seqNum);
      }
    });
    // v1.4 WAL Throughput Micro-Benchmark button
    if (el.runBenchmarkBtn) {
      el.runBenchmarkBtn.addEventListener("click", runWalBenchmark);
    }

    // v1.2 Checkpoints create / restore / delete events
    el.createCheckpointForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const label = el.checkpointLabelInput.value.trim();
      const customId = el.checkpointIdInput.value.trim().toLowerCase();
      const body = { op: "create", label, include_git: true };
      if (customId) body.checkpoint_id = customId;
      el.createCheckpointBtn.disabled = true;
      try {
        const res = await apiRequest("/api/checkpoints", { method: "POST", body });
        el.checkpointLabelInput.value = "";
        el.checkpointIdInput.value = "";
        await loadCheckpoints();
        const createdId = (res.checkpoint && res.checkpoint.id) || customId || "checkpoint";
        showToast(`Created checkpoint ${createdId}`, "ok");
      } catch (err) {
        showToast(`Checkpoint failed: ${err.message}`, "error");
      } finally {
        el.createCheckpointBtn.disabled = false;
      }
    });
    el.checkpointsList.addEventListener("click", async (e) => {
      const restoreBtn = e.target.closest("[data-restore-cp]");
      if (restoreBtn) {
        handleRestoreCheckpoint(restoreBtn.dataset.restoreCp);
        return;
      }
      const delBtn = e.target.closest("[data-delete-cp]");
      if (delBtn) {
        const cpId = delBtn.dataset.deleteCp;
        try {
          await apiRequest("/api/checkpoints", {
            method: "POST",
            body: { op: "delete", checkpoint_id: cpId },
          });
          await loadCheckpoints();
          showToast(`Deleted checkpoint ${cpId}`, "ok");
        } catch (err) {
          showToast(`Delete failed: ${err.message}`, "error");
        }
      }
    });

    // v1.3 Lifecycle Webhooks & Shell Hooks events
    el.createHookForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const kind = el.hookKindSelect.value || "http";
      const target = el.hookTargetInput.value.trim();
      const events = el.hookEventsInput.value
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const secret = el.hookSecretInput.value;
      const customId = el.hookIdInput.value.trim().toLowerCase();
      if (!target || events.length === 0) return;

      const body = { op: "add", kind, target, events };
      if (secret) body.secret = secret;
      if (customId) body.hook_id = customId;

      el.createHookBtn.disabled = true;
      try {
        const res = await apiRequest("/api/hooks", { method: "POST", body });
        el.hookTargetInput.value = "";
        el.hookSecretInput.value = "";
        el.hookIdInput.value = "";
        await loadHooks();
        const hid = (res.hook && res.hook.id) || customId || "hook";
        showToast(`Added lifecycle hook ${hid}`, "ok");
      } catch (err) {
        showToast(`Hook error: ${err.message}`, "error");
      } finally {
        el.createHookBtn.disabled = false;
      }
    });
    el.hooksList.addEventListener("click", async (e) => {
      const testBtn = e.target.closest("[data-test-hook]");
      if (testBtn) {
        const hid = testBtn.dataset.testHook;
        try {
          const res = await apiRequest("/api/hooks", {
            method: "POST",
            body: { op: "test", hook_id: hid, event: "on_done" },
          });
          await loadHooks();
          const first = Array.isArray(res.deliveries) && res.deliveries[0];
          if (first && first.ok === false) {
            showToast(`Test ping to ${hid} failed: ${first.error || "non-2xx"}`, "error");
          } else {
            showToast(`Sent test ping to ${hid}`, "ok");
          }
        } catch (err) {
          showToast(`Test ping failed: ${err.message}`, "error");
        }
        return;
      }
      const toggleBtn = e.target.closest("[data-toggle-hook]");
      if (toggleBtn) {
        const hid = toggleBtn.dataset.toggleHook;
        const currentlyOn = toggleBtn.dataset.hookEnabled === "1";
        try {
          await apiRequest("/api/hooks", {
            method: "POST",
            body: { op: currentlyOn ? "disable" : "enable", hook_id: hid },
          });
          await loadHooks();
          showToast(`${currentlyOn ? "Paused" : "Enabled"} hook ${hid}`, "ok");
        } catch (err) {
          showToast(err.message, "error");
        }
        return;
      }
      const delBtn = e.target.closest("[data-delete-hook]");
      if (delBtn) {
        const hid = delBtn.dataset.deleteHook;
        try {
          await apiRequest("/api/hooks", {
            method: "POST",
            body: { op: "delete", hook_id: hid },
          });
          await loadHooks();
          showToast(`Deleted hook ${hid}`, "ok");
        } catch (err) {
          showToast(err.message, "error");
        }
      }
    });

    el.compactBoardForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const keepRecent = Math.max(0, Number(el.compactKeepRecentInput.value || 20));
      const preserveMilestones = Boolean(el.compactPreserveMilestones.checked);
      const summary = el.compactSummaryInput.value.trim();
      el.compactSubmitBtn.disabled = true;
      try {
        const res = await apiRequest("/api/compact", {
          method: "POST",
          body: {
            keep_recent: keepRecent,
            preserve_milestones: preserveMilestones,
            summary,
          },
        });
        el.compactSummaryInput.value = "";
        const msgPayload = await apiRequest("/api/messages?since=0&channel=*&limit=500");
        state.messages = [];
        state.messagesBySeq.clear();
        for (const m of msgPayload.messages || []) {
          ingestMessage(m, true);
        }
        if (typeof msgPayload.head_seq === "number") {
          state.headSeq = msgPayload.head_seq;
          state.sseCursor = msgPayload.head_seq;
        }
        renderHeader();
        renderAllMessages();
        showToast(
          `Compacted ${Number(res.archived_count || 0)} message(s) to .swarm/artifacts/`,
          "ok"
        );
      } catch (err) {
        showToast(`Compaction failed: ${err.message}`, "error");
      } finally {
        el.compactSubmitBtn.disabled = false;
      }
    });

    // v0.5 Task DAG events
    el.toggleNewTaskBtn.addEventListener("click", () => {
      const willOpen = el.newTaskForm.classList.contains("hidden");
      el.newTaskForm.classList.toggle("hidden", !willOpen);
      if (willOpen) {
        syncTaskFormSelectors();
        el.newTaskTitle.focus();
      }
    });
    el.cancelNewTaskBtn.addEventListener("click", () => {
      el.newTaskForm.classList.add("hidden");
      el.newTaskForm.reset();
    });
    el.newTaskDepPicks.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-pick-dep]");
      if (!btn) return;
      const depId = btn.dataset.pickDep;
      const existing = el.newTaskDependsOn.value
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      if (!existing.includes(depId)) {
        existing.push(depId);
        el.newTaskDependsOn.value = existing.join(", ");
      }
    });
    el.dispatchReadyTasksBtn.addEventListener("click", async () => {
      try {
        await apiRequest("/api/tasks", { method: "POST", body: { op: "dispatch" } });
        await loadTaskGraph();
        showToast("Checked & dispatched ready DAG tasks", "ok");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    el.newTaskForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = el.newTaskTitle.value.trim();
      if (!title) return;
      const payload = {
        op: "create",
        title,
        channel: el.newTaskChannel.value || "main",
      };
      if (el.newTaskId.value.trim()) payload.task_id = el.newTaskId.value.trim().toLowerCase();
      if (el.newTaskAssignee.value) payload.assignee = el.newTaskAssignee.value;
      if (el.newTaskVerifier.value) payload.verifier = el.newTaskVerifier.value;
      if (el.newTaskDesc.value.trim()) payload.description = el.newTaskDesc.value.trim();
      const deps = el.newTaskDependsOn.value
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);
      if (deps.length > 0) payload.depends_on = deps;

      el.createTaskSubmitBtn.disabled = true;
      try {
        const res = await apiRequest("/api/tasks", { method: "POST", body: payload });
        el.newTaskForm.reset();
        el.newTaskForm.classList.add("hidden");
        await loadTaskGraph();
        const createdId = (res.task && res.task.id) || payload.task_id || "task";
        showToast(`Created DAG task ${createdId}`, "ok");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        el.createTaskSubmitBtn.disabled = false;
      }
    });
    el.taskDagLayers.addEventListener("click", async (e) => {
      const actBtn = e.target.closest("[data-task-action]");
      if (actBtn) {
        const op = actBtn.dataset.taskAction;
        const tid = actBtn.dataset.taskId;
        try {
          await apiRequest("/api/tasks", { method: "POST", body: { op, task_id: tid } });
          await loadTaskGraph();
          showToast(`Task ${tid} marked ${op}`, "ok");
        } catch (err) {
          showToast(err.message, "error");
        }
        return;
      }
      const jumpTaskBtn = e.target.closest("[data-jump-task]");
      if (jumpTaskBtn) {
        jumpToTaskCard(jumpTaskBtn.dataset.jumpTask);
        return;
      }
      const seqRef = e.target.closest("[data-seq-ref]");
      if (seqRef) {
        jumpToSequence(seqRef.dataset.seqRef);
        return;
      }
      const workerPill = e.target.closest("[data-inspect-or-mention]");
      if (workerPill) {
        const name = workerPill.dataset.inspectOrMention;
        if (state.members.some((m) => m.name === name)) {
          openInspector(name, "diff", false);
        } else {
          insertIntoComposer(`@${name}`);
        }
      }
    });

    // Global keyboard shortcuts: Escape closes topmost overlay; "/" focuses FTS5 search
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!el.mediaLightboxModal.classList.contains("hidden")) {
          closeMediaModal();
        } else if (!el.authUnlockModal.classList.contains("hidden")) {
          el.authUnlockModal.classList.add("hidden");
        } else if (!el.hubModal.classList.contains("hidden")) {
          closeHubModal();
        } else if (!el.doctorModal.classList.contains("hidden")) {
          closeDoctorModal();
        } else if (!el.configModal.classList.contains("hidden")) {
          closeConfigModal();
        } else if (!el.presetsModal.classList.contains("hidden")) {
          closePresetsModal();
        } else if (state.inspectorOpen) {
          closeInspector();
        } else if (!el.searchResultsPanel.classList.contains("hidden")) {
          el.ftsSearchInput.value = "";
          runFtsSearch("");
        }
        return;
      }

      if (
        e.key === "/" &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey &&
        !e.isComposing
      ) {
        const active = document.activeElement;
        const tag = active && active.tagName ? active.tagName.toUpperCase() : "";
        const isEditable =
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          Boolean(active && active.isContentEditable);
        if (!isEditable && el.ftsSearchInput) {
          e.preventDefault();
          el.ftsSearchInput.focus();
          el.ftsSearchInput.select();
        }
      }
    });

    // Multi-Swarm Hub & Bearer Auth Modal events (v0.9)
    el.openHubBtn.addEventListener("click", openHubModal);
    el.closeHubModalBtn.addEventListener("click", closeHubModal);
    el.refreshHubBtn.addEventListener("click", loadSwarmsHub);
    el.hubModal.addEventListener("click", (e) => {
      if (e.target === el.hubModal) closeHubModal();
    });
    el.copyMcpUrlBtn.addEventListener("click", async () => {
      const mcpUrl = state.mcpUrl || `${window.location.origin}/mcp`;
      try {
        await navigator.clipboard.writeText(mcpUrl);
      } catch (_) {}
      showToast(`Copied MCP URL: ${mcpUrl}`, "ok");
    });
    el.copyCodexHttpTomlBtn.addEventListener("click", async () => {
      const mcpUrl = state.mcpUrl || `${window.location.origin}/mcp`;
      const snippet =
        `[mcp_servers.agent_swarm]\nurl = "${mcpUrl}"\n` +
        (state.authRequired ? `bearer_token_env_var = "SWARM_AUTH_TOKEN"\n` : "");
      try {
        await navigator.clipboard.writeText(snippet);
      } catch (_) {}
      showToast("Copied Codex Streamable HTTP config.toml snippet", "ok");
    });
    if (el.hubClientTabs) {
      el.hubClientTabs.addEventListener("click", (e) => {
        const pill = e.target.closest("[data-hub-client]");
        if (pill && HUB_CLIENT_SPECS[pill.dataset.hubClient]) {
          state.hubClient = pill.dataset.hubClient;
          renderHubClientSnippet();
        }
      });
    }
    if (el.copyHubClientSnippetBtn) {
      el.copyHubClientSnippetBtn.addEventListener("click", async () => {
        const spec = HUB_CLIENT_SPECS[state.hubClient] || HUB_CLIENT_SPECS.codex;
        const snippet = buildHubClientSnippet(state.hubClient);
        try {
          await navigator.clipboard.writeText(snippet);
        } catch (_) {}
        showToast(`Copied ${spec.label} HTTP MCP config snippet`, "ok");
      });
    }
    if (el.copyHubInstallCmdBtn) {
      el.copyHubInstallCmdBtn.addEventListener("click", async () => {
        const cmd = buildHubClientInstallCmd(state.hubClient);
        try {
          await navigator.clipboard.writeText(cmd);
        } catch (_) {}
        showToast(`Copied: ${cmd}`, "ok");
      });
    }
    el.copyPythonSdkBtn.addEventListener("click", async () => {
      const snippet = buildPythonSdkSnippet();
      try {
        await navigator.clipboard.writeText(snippet);
      } catch (_) {}
      showToast("Copied Python SwarmClient SDK snippet", "ok");
    });
    el.openAuthTokenModalBtn.addEventListener("click", () => {
      closeHubModal();
      promptAuthUnlock("");
    });
    el.closeAuthModalBtn.addEventListener("click", () => {
      el.authUnlockModal.classList.add("hidden");
    });
    el.clearAuthTokenBtn.addEventListener("click", () => {
      state.authToken = "";
      try {
        sessionStorage.removeItem("swarm_auth_token");
      } catch (_) {}
      el.authTokenInput.value = "";
      syncExportLinks();
      showToast("Cleared saved Bearer token", "ok");
    });
    el.authUnlockForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const tok = el.authTokenInput.value.trim();
      state.authToken = tok;
      try {
        if (tok) sessionStorage.setItem("swarm_auth_token", tok);
        else sessionStorage.removeItem("swarm_auth_token");
      } catch (_) {}
      syncExportLinks();
      try {
        await loadInitialDataAndConnect();
        el.authUnlockModal.classList.add("hidden");
        showToast("Authenticated & connected to swarm board", "ok");
      } catch (err) {
        promptAuthUnlock(err.message);
      }
    });

    // Doctor Modal events
    el.openDoctorBtn.addEventListener("click", openDoctorModal);
    el.closeDoctorModalBtn.addEventListener("click", closeDoctorModal);
    el.refreshDoctorBtn.addEventListener("click", loadDoctorDiagnostics);
    el.doctorRepairBtn.addEventListener("click", runDoctorSelfRepair);
    el.doctorModal.addEventListener("click", (e) => {
      if (e.target === el.doctorModal) closeDoctorModal();
    });

    // swarm.toml Config Modal events
    el.openConfigBtn.addEventListener("click", openConfigModal);
    el.closeConfigModalBtn.addEventListener("click", closeConfigModal);
    el.reloadExportTomlBtn.addEventListener("click", loadExportedConfigToml);
    el.validateConfigBtn.addEventListener("click", () => handleValidateOrApplyConfig("validate"));
    el.applyConfigBtn.addEventListener("click", () => handleValidateOrApplyConfig("apply"));
    el.configModal.addEventListener("click", (e) => {
      if (e.target === el.configModal) closeConfigModal();
    });
    el.copyConfigTomlBtn.addEventListener("click", async () => {
      const txt = el.configTomlTextarea.value;
      try {
        await navigator.clipboard.writeText(txt);
      } catch (_) {
        el.configTomlTextarea.select();
        document.execCommand("copy");
      }
      showToast("Copied swarm.toml to clipboard", "ok");
    });
    el.downloadConfigTomlBtn.addEventListener("click", () => {
      const blob = new Blob([el.configTomlTextarea.value || ""], { type: "application/toml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "swarm.toml";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });

    // Media Lightbox events
    el.closeMediaModalBtn.addEventListener("click", closeMediaModal);
    el.mediaLightboxModal.addEventListener("click", (e) => {
      if (e.target === el.mediaLightboxModal) closeMediaModal();
    });
    el.mediaJumpMsgBtn.addEventListener("click", () => {
      const seq = state.lightboxSeq;
      closeMediaModal();
      if (seq) jumpToSequence(seq);
    });

    // Editable Swarm Title
    el.titleDisplayBtn.addEventListener("click", () => {
      el.titleDisplayBtn.classList.add("hidden");
      el.titleEditForm.classList.remove("hidden");
      el.titleInput.value = state.title || "";
      el.titleInput.focus();
      el.titleInput.select();
    });

    function closeTitleEditor() {
      el.titleEditForm.classList.add("hidden");
      el.titleDisplayBtn.classList.remove("hidden");
    }

    el.titleCancelBtn.addEventListener("click", closeTitleEditor);
    el.titleInput.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeTitleEditor();
    });

    el.titleEditForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nextTitle = el.titleInput.value.trim();
      closeTitleEditor();
      if (!nextTitle || nextTitle === state.title) return;
      try {
        const res = await apiRequest("/api/title", {
          method: "POST",
          body: { title: nextTitle },
        });
        state.title = res.title;
        renderHeader();
        showToast("Updated swarm title", "ok");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el.stallBadge.addEventListener("click", () => {
      insertIntoComposer("@coordinator [stall] Board appears idle — checking worker progress.");
    });

    // Copy join command
    el.copyJoinBtn.addEventListener("click", async () => {
      const rawName =
        (el.joinNameInput.value || "dev").trim().replace(/[^a-z0-9_-]/gi, "").toLowerCase() || "dev";
      el.joinNameInput.value = rawName;
      const dbFlag = state.dbPath ? ` --db "${state.dbPath}"` : "";
      const cmd = `agent-swarm join ${rawName}${dbFlag}`;
      try {
        await navigator.clipboard.writeText(cmd);
      } catch (_) {
        const tmp = document.createElement("textarea");
        tmp.value = cmd;
        document.body.appendChild(tmp);
        tmp.select();
        document.execCommand("copy");
        tmp.remove();
      }
      el.copyJoinLabel.textContent = "Copied!";
      showToast(`Copied: ${cmd}`, "ok");
      setTimeout(() => {
        el.copyJoinLabel.textContent = "Copy join cmd";
      }, 1600);
    });

    // Presets modal events
    el.openPresetsBtn.addEventListener("click", openPresetsModal);
    el.closePresetsModalBtn.addEventListener("click", closePresetsModal);
    el.cancelPresetsModalBtn.addEventListener("click", closePresetsModal);
    el.presetsModal.addEventListener("click", (e) => {
      if (e.target === el.presetsModal) closePresetsModal();
    });

    el.presetCardsGrid.addEventListener("click", (e) => {
      const card = e.target.closest("[data-select-preset]");
      if (card) {
        state.selectedPreset = card.dataset.selectPreset;
        renderPresetCards();
      }
    });

    el.presetLaunchForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const task = el.presetTaskInput.value.trim();
      if (!task) return;
      const payload = {
        preset: state.selectedPreset,
        task,
      };
      if (el.presetAuthorDriver.value) payload.author_driver = el.presetAuthorDriver.value;
      if (el.presetVerifierDriver.value) payload.verifier_driver = el.presetVerifierDriver.value;

      el.launchPresetBtn.disabled = true;
      const origText = el.launchPresetBtn.textContent;
      el.launchPresetBtn.textContent = "Launching...";
      try {
        await apiRequest("/api/presets/apply", {
          method: "POST",
          body: payload,
        });
        el.presetTaskInput.value = "";
        closePresetsModal();
        toggleDrawer(true);
        switchOverviewTab("plan");
        const [snap, msgPayload] = await Promise.all([
          apiRequest("/api/state"),
          apiRequest(`/api/messages?since=${state.sseCursor}&channel=*&limit=300`),
        ]);
        applyStateSnapshot(snap);
        for (const m of msgPayload.messages || []) {
          ingestMessage(m, false);
        }
        showToast(`Launched preset '${payload.preset}'`, "ok");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        el.launchPresetBtn.disabled = false;
        el.launchPresetBtn.textContent = origText;
      }
    });

    // Inspector Drawer + v0.3 Control Deck events
    el.closeInspectorBtn.addEventListener("click", closeInspector);
    el.inspectorBackdrop.addEventListener("click", closeInspector);
    el.inspectorSteerForm.addEventListener("submit", handleInterruptSteerSubmit);
    el.inspectorModelForm.addEventListener("submit", handleModelSwitchSubmit);
    el.tabBtnDiff.addEventListener("click", () => switchInspectorTab("diff"));
    el.tabBtnLogs.addEventListener("click", () => switchInspectorTab("logs"));
    el.recheckMergeBtn.addEventListener("click", () => {
      loadMergeCheck();
      loadWorkerDiff();
    });
    el.refreshDiffBtn.addEventListener("click", () => {
      loadWorkerDiff();
      loadMergeCheck();
    });
    el.mergeReadinessBanner.addEventListener("click", (e) => {
      const rebaseBtn = e.target.closest("[data-request-rebase]");
      if (rebaseBtn) {
        const w = rebaseBtn.dataset.requestRebase;
        const files =
          state.inspectorMergeCheck && Array.isArray(state.inspectorMergeCheck.conflicting_files)
            ? state.inspectorMergeCheck.conflicting_files.join(", ")
            : "conflicting files";
        closeInspector();
        insertIntoComposer(
          `@${w} Pre-merge check detected conflicts with main in: ${files}. Please merge/rebase main in your worktree, resolve conflicts, commit, and re-notify.`,
          true
        );
      }
    });
    el.mergeWorktreeBtn.addEventListener("click", handleMergeWorktree);
    el.forceMergeToggle.addEventListener("change", () => syncInspectorHeader(false));
    el.guardrailsPolicyForm.addEventListener("submit", handleSavePolicySubmit);
    el.runVerifyGateBtn.addEventListener("click", handleRunVerifyGate);
    el.scopeAuditBanner.addEventListener("click", (e) => {
      const revertBtn = e.target.closest("[data-revert-scope]");
      if (revertBtn) {
        const w = revertBtn.dataset.revertScope;
        const violations =
          state.inspectorDiffData &&
          state.inspectorDiffData.scope_audit &&
          Array.isArray(state.inspectorDiffData.scope_audit.violations)
            ? state.inspectorDiffData.scope_audit.violations.join(", ")
            : "out-of-scope files";
        closeInspector();
        insertIntoComposer(
          `@${w} Out-of-scope edits detected in: ${violations}. Please revert changes outside your owned_paths, commit, and re-notify.`,
          true
        );
      }
    });
    el.requestRevisionBtn.addEventListener("click", handleRequestRevision);
    el.refreshLogsBtn.addEventListener("click", loadWorkerLogs);
    el.logLinesSelect.addEventListener("change", loadWorkerLogs);
    el.liveLogPollToggle.addEventListener("change", syncLogPolling);
    el.terminalLogContainer.addEventListener("scroll", () => {
      const dist =
        el.terminalLogContainer.scrollHeight -
        el.terminalLogContainer.scrollTop -
        el.terminalLogContainer.clientHeight;
      state.logAutoScroll = dist < 36;
    });

    // New channel inline form
    el.toggleNewChannelBtn.addEventListener("click", () => {
      const willOpen = el.newChannelForm.classList.contains("hidden");
      el.newChannelForm.classList.toggle("hidden", !willOpen);
      if (willOpen) el.newChannelName.focus();
    });

    el.cancelNewChannelBtn.addEventListener("click", () => {
      el.newChannelForm.classList.add("hidden");
      el.newChannelForm.reset();
    });

    el.newChannelForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = el.newChannelName.value.trim().replace(/^#/, "").toLowerCase();
      const topic = el.newChannelTopic.value.trim();
      if (!name) return;
      try {
        const res = await apiRequest("/api/channels", {
          method: "POST",
          body: { name, topic },
        });
        el.newChannelForm.reset();
        el.newChannelForm.classList.add("hidden");
        if (res.channel && !state.channels.some((c) => c.name === res.channel.name)) {
          state.channels.push(res.channel);
        }
        selectChannel(name);
        showToast(`Created #${name}`, "ok");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el.channelList.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-select-channel]");
      if (btn) selectChannel(btn.dataset.selectChannel);
    });

    el.showKilledToggle.addEventListener("change", () => {
      state.showKilled = el.showKilledToggle.checked;
      renderRoster();
    });

    el.rosterList.addEventListener("click", (e) => {
      const steerBtn = e.target.closest("[data-steer-agent]");
      if (steerBtn) {
        e.stopPropagation();
        openInspector(steerBtn.dataset.steerAgent, "logs", true);
        return;
      }
      const inspectBtn = e.target.closest("[data-inspect-agent]");
      if (inspectBtn) {
        e.stopPropagation();
        openInspector(inspectBtn.dataset.inspectAgent, "diff", false);
        return;
      }
      const killBtn = e.target.closest("[data-kill-agent]");
      if (killBtn) {
        e.stopPropagation();
        handleKillClick(killBtn.dataset.killAgent);
        return;
      }
      const card = e.target.closest("[data-mention-agent]");
      if (card) {
        insertIntoComposer(`@${card.dataset.mentionAgent}`);
      }
    });

    el.planContent.addEventListener("click", (e) => {
      const pill = e.target.closest("[data-inspect-or-mention]");
      if (pill) {
        const name = pill.dataset.inspectOrMention;
        if (state.members.some((m) => m.name === name)) {
          openInspector(name, "diff", false);
        } else {
          insertIntoComposer(`@${name}`);
        }
      }
    });

    // Timeline drawer click delegation
    el.timelineContent.addEventListener("click", (e) => {
      const seqRef = e.target.closest("[data-seq-ref]");
      if (seqRef) {
        jumpToSequence(seqRef.dataset.seqRef);
        return;
      }
      const taskRef = e.target.closest("[data-task-ref]");
      if (taskRef) {
        jumpToTaskCard(taskRef.dataset.taskRef);
        return;
      }
      const mediaTrigger = e.target.closest("[data-open-media-seq]");
      if (mediaTrigger) {
        openMediaPreview(
          mediaTrigger.dataset.openMediaSeq,
          mediaTrigger.dataset.openMediaIdx,
          mediaTrigger.dataset.openMediaKind,
          mediaTrigger.dataset.openMediaTitle,
          mediaTrigger.dataset.openMediaCaption
        );
      }
    });

    el.mentionChips.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-insert-mention]");
      if (btn) insertIntoComposer(btn.dataset.insertMention);
    });

    // Message stream interactive chips & inline media cards
    el.messageStream.addEventListener("click", (e) => {
      const mediaTrigger = e.target.closest("[data-open-media-seq]");
      if (mediaTrigger) {
        openMediaPreview(
          mediaTrigger.dataset.openMediaSeq,
          mediaTrigger.dataset.openMediaIdx,
          mediaTrigger.dataset.openMediaKind,
          mediaTrigger.dataset.openMediaTitle,
          mediaTrigger.dataset.openMediaCaption
        );
        return;
      }
      const seqRef = e.target.closest("[data-seq-ref]");
      if (seqRef) {
        jumpToSequence(seqRef.dataset.seqRef);
        return;
      }
      const taskRef = e.target.closest("[data-task-ref]");
      if (taskRef) {
        jumpToTaskCard(taskRef.dataset.taskRef);
        return;
      }
      const insertSeq = e.target.closest("[data-insert-seq]");
      if (insertSeq) {
        insertIntoComposer(insertSeq.dataset.insertSeq);
        return;
      }
      const chChip = e.target.closest("[data-channel], [data-select-channel]");
      if (chChip) {
        selectChannel(chChip.dataset.channel || chChip.dataset.selectChannel);
        return;
      }
      const mentionEl = e.target.closest("[data-mention], [data-insert-mention]");
      if (mentionEl) {
        const val = mentionEl.dataset.insertMention || `@${mentionEl.dataset.mention}`;
        insertIntoComposer(val);
      }
    });

    el.messageStream.addEventListener("scroll", () => {
      const dist =
        el.messageStream.scrollHeight - el.messageStream.scrollTop - el.messageStream.clientHeight;
      state.autoScroll = dist < 48;
      if (state.autoScroll) {
        el.jumpLatestBtn.classList.add("hidden");
      }
    });

    el.jumpLatestBtn.addEventListener("click", () => {
      state.autoScroll = true;
      scrollToBottom();
    });

    el.messageFilterInput.addEventListener("input", () => {
      state.filterQuery = el.messageFilterInput.value.trim();
      renderAllMessages();
    });

    el.composerInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        el.composerForm.requestSubmit();
      }
    });

    el.composerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = el.composerInput.value.trim();
      if (!text) return;
      const sender = el.senderSelect.value || "human";
      const channel = el.targetChannelSelect.value || "main";

      el.sendMsgBtn.disabled = true;
      try {
        const res = await apiRequest("/api/post", {
          method: "POST",
          body: { sender, channel, text },
        });
        el.composerInput.value = "";
        state.autoScroll = true;
        if (res.message) {
          ingestMessage(res.message, false);
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        el.sendMsgBtn.disabled = false;
        el.composerInput.focus();
      }
    });
  }

  /* ---------- Bootstrap ---------- */

  async function loadInitialDataAndConnect() {
    const [snap, msgPayload] = await Promise.all([
      apiRequest("/api/state"),
      apiRequest("/api/messages?since=0&channel=*&limit=500"),
    ]);
    applyStateSnapshot(snap);
    state.messages = [];
    state.messagesBySeq.clear();
    const list = Array.isArray(msgPayload.messages) ? msgPayload.messages : [];
    for (const m of list) {
      ingestMessage(m, true);
    }
    if (typeof msgPayload.head_seq === "number" && msgPayload.head_seq > state.sseCursor) {
      state.sseCursor = msgPayload.head_seq;
    }
    renderHeader();
    renderAllMessages();
    connectEventStream();
  }

  async function bootstrap() {
    initTheme();
    try {
      const urlTok = new URLSearchParams(window.location.search).get("token");
      if (urlTok) {
        state.authToken = urlTok.trim();
        sessionStorage.setItem("swarm_auth_token", state.authToken);
      } else {
        state.authToken = sessionStorage.getItem("swarm_auth_token") || "";
      }
    } catch (_) {}

    syncExportLinks();
    bindEvents();

    try {
      const healthResp = await fetch("/api/health");
      const health = await healthResp.json().catch(() => ({}));
      state.authRequired = Boolean(health.auth_required);
      state.mcpUrl = health.mcp_url || `${window.location.origin}/mcp`;
      if (typeof health.version === "string" && health.version) state.version = health.version;
      if (typeof health.title === "string") state.title = health.title;
      if (typeof health.head_seq === "number") state.headSeq = health.head_seq;
      renderHeader();
    } catch (_) {}

    if (state.authRequired && !state.authToken) {
      promptAuthUnlock("");
      return;
    }

    try {
      await loadInitialDataAndConnect();
    } catch (err) {
      if (!state.authRequired) {
        showToast(`Failed loading initial board state: ${err.message}`, "error");
        connectEventStream();
      }
    }
  }

  bootstrap();
})();
