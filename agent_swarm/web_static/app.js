/* Agent Swarm · Live Observability & Human Interjection Dashboard */
(function () {
  "use strict";

  const state = {
    title: "Untitled Swarm",
    dbPath: "",
    headSeq: 0,
    plan: null,
    members: [],
    channels: [],
    stall: null,
    messages: [],
    messagesBySeq: new Map(),
    activeChannel: "*", // "*" = all channels, or channel name e.g. "main"
    filterQuery: "",
    showKilled: true,
    drawerOpen: true,
    autoScroll: true,
    lastReadByChannel: {},
    unreadByChannel: {},
    confirmKillAgent: null,
    confirmKillTimer: null,
    eventSource: null,
    sseCursor: 0,
  };

  // DOM References
  const el = {
    html: document.documentElement,
    workspaceGrid: document.getElementById("workspaceGrid"),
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
    joinNameInput: document.getElementById("joinNameInput"),
    copyJoinBtn: document.getElementById("copyJoinBtn"),
    copyJoinLabel: document.getElementById("copyJoinLabel"),
    togglePlanBtn: document.getElementById("togglePlanBtn"),
    closeDrawerBtn: document.getElementById("closeDrawerBtn"),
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
    }, 2800);
  }

  async function apiRequest(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    if (opts.body && typeof opts.body === "object") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${resp.status}`);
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

  /* ---------- Rich Message Body Formatter ---------- */

  function decorateTextSegment(escapedText) {
    // 1. Status tags: [done], [stall], [error], [quota]
    let out = escapedText.replace(
      /\[(done|stall|error|quota)\]/gi,
      function (_, tag) {
        const lower = tag.toLowerCase();
        return `<span class="status-tag-pill tag-${lower}">[${escapeHtml(tag)}]</span>`;
      }
    );

    // 2. @#channel mentions (not preceded by word char or @)
    out = out.replace(
      /(^|[^\w@])@#([a-z0-9][a-z0-9_-]{0,23})\b/g,
      function (_, prefix, ch) {
        return `${prefix}<span class="mention-pill mention-channel" data-channel="${ch}" title="Switch to #${ch}">@#${ch}</span>`;
      }
    );

    // 3. @name and @all mentions (ignoring emails like user@example.com)
    out = out.replace(
      /(^|[^\w@])@([a-z0-9][a-z0-9_-]{0,23})\b/g,
      function (_, prefix, name) {
        if (name === "all") {
          return `${prefix}<span class="mention-pill mention-all" data-mention="all" title="Insert @all">@all</span>`;
        }
        return `${prefix}<span class="mention-pill mention-agent" data-mention="${name}" title="Insert @${name}">@${name}</span>`;
      }
    );

    // 4. Clickable #seq references (e.g., #1, #14; not preceded by @ or word char)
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
    // Tokenize fenced code blocks and inline backticks first so code isn't mangled.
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

  /* ---------- Composer Helpers ---------- */

  function insertIntoComposer(snippet) {
    const ta = el.composerInput;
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

  /* ---------- Rendering: Header, Channels, Roster, Plan ---------- */

  function renderHeader() {
    el.swarmTitleText.textContent = state.title || "Untitled Swarm";
    document.title = `${state.title || "Agent Swarm"} · Swarm Board`;
    el.headSeqPill.textContent = `head #${state.headSeq}`;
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

    // Sync composer target channel dropdown (only non-archived channels)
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

    // Update center channel subheader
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

  function renderRoster() {
    el.rosterCount.textContent = `(${state.members.length})`;
    const visible = state.members.filter(
      (m) => state.showKilled || (m.status !== "killed" && m.status !== "stopped")
    );

    if (visible.length === 0) {
      el.rosterList.innerHTML = `
        <div class="roster-empty">
          No active workers registered yet.<br/>
          Spawn via <code>agent-swarm add</code> or join from a terminal.
        </div>
      `;
    } else {
      el.rosterList.innerHTML = visible
        .map((m) => {
          const st = m.status || "waiting";
          const dotClass =
            st === "working"
              ? "dot-working"
              : st === "waiting"
              ? "dot-waiting"
              : st === "killed"
              ? "dot-killed"
              : "dot-stopped";
          const driverBadge = formatDriverBadge(m);
          const wsMode = m.workspace_mode || "inherit";
          const isWorktree = wsMode !== "inherit";
          const confirming = state.confirmKillAgent === m.name;
          const wsTooltip = [wsMode, m.branch_name, m.workspace_path].filter(Boolean).join(" · ");

          return `
            <div class="agent-card ${st === "killed" ? "is-killed" : ""}" data-mention-agent="${escapeHtml(m.name)}" title="Click to mention @${escapeHtml(m.name)}">
              <div class="agent-card-top">
                <div class="agent-identity">
                  <span class="dot ${dotClass}"></span>
                  <span class="agent-name">@${escapeHtml(m.name)}</span>
                  <span class="agent-status-label status-tag-${escapeHtml(st)}">${escapeHtml(st)}</span>
                </div>
                ${
                  st !== "killed"
                    ? `<button type="button" class="agent-kill-btn ${confirming ? "confirming" : ""}" data-kill-agent="${escapeHtml(m.name)}" title="Terminate worker">
                        ${confirming ? "Confirm?" : "Kill"}
                       </button>`
                    : ""
                }
              </div>
              <div class="agent-badges">
                <span class="meta-badge badge-driver">${escapeHtml(driverBadge)}</span>
                <span class="meta-badge ${isWorktree ? "badge-worktree" : ""}" title="${escapeHtml(wsTooltip)}">${escapeHtml(wsMode)}</span>
                <span class="meta-badge" title="Last processed message seq">seq #${Number(m.last_seen_seq || 0)}</span>
                ${m.model ? `<span class="meta-badge">${escapeHtml(m.model)}</span>` : ""}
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

  function renderPlan() {
    const plan = state.plan;
    if (!plan || (typeof plan === "object" && Object.keys(plan).length === 0)) {
      el.planContent.innerHTML = `
        <div class="plan-empty-card">
          <h4>No Swarm Plan Published Yet</h4>
          <p style="margin:0">Coordinators can publish a structured goal and parallel workstream threads so everyone sees live progress:</p>
          <pre>agent-swarm plan --json-str '{
  "goal": {
    "title": "Ship Multi-Agent Swarm",
    "line": "Core store, runtime, CLI & web UI"
  },
  "threads": [
    {"title": "Storage", "workers": ["core"]},
    {"title": "Dashboard", "workers": ["web"]}
  ]
}'</pre>
        </div>
      `;
      return;
    }

    const memberMap = new Map(state.members.map((m) => [m.name, m]));
    const parts = [];

    // Goal card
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

    // Threads / workstreams / tasks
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
            const dotCls =
              st === "working"
                ? "dot-working"
                : st === "waiting"
                ? "dot-waiting"
                : st === "killed"
                ? "dot-killed"
                : "dot-stopped";
            return `
              <span class="thread-worker-pill" data-insert-mention="@${escapeHtml(clean)}" title="@${escapeHtml(clean)} (${escapeHtml(st)})">
                <span class="dot ${dotCls}"></span>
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

    // Optional tasks list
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

    // If filtered out by active channel or query, clear filter / switch to All Channels so #seq can be revealed!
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
    if (typeof snap.title === "string") state.title = snap.title;
    if (typeof snap.db_path === "string") state.dbPath = snap.db_path;
    if (typeof snap.head_seq === "number" && snap.head_seq > state.headSeq) {
      state.headSeq = snap.head_seq;
    }
    state.plan = snap.plan || null;
    if (Array.isArray(snap.members)) state.members = snap.members;
    if (Array.isArray(snap.channels)) state.channels = snap.channels;
    state.stall = snap.stall || null;

    renderHeader();
    renderChannels();
    renderRoster();
    renderPlan();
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
    const es = new EventSource(`/api/events?since=${state.sseCursor}`);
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

  function bindEvents() {
    // Theme toggle
    el.themeToggleBtn.addEventListener("click", () => {
      const next = el.html.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
    });

    // Overview drawer toggle
    function toggleDrawer(force) {
      state.drawerOpen = typeof force === "boolean" ? force : !state.drawerOpen;
      el.workspaceGrid.classList.toggle("drawer-closed", !state.drawerOpen);
      el.togglePlanBtn.classList.toggle("active", state.drawerOpen);
    }
    el.togglePlanBtn.addEventListener("click", () => toggleDrawer());
    el.closeDrawerBtn.addEventListener("click", () => toggleDrawer(false));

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

    // Stall badge prefill
    el.stallBadge.addEventListener("click", () => {
      insertIntoComposer("@coordinator [stall] Board appears idle — checking worker progress.");
    });

    // Copy join command
    el.copyJoinBtn.addEventListener("click", async () => {
      const rawName = (el.joinNameInput.value || "dev").trim().replace(/[^a-z0-9_-]/gi, "").toLowerCase() || "dev";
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

    // Channel click delegation
    el.channelList.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-select-channel]");
      if (btn) selectChannel(btn.dataset.selectChannel);
    });

    // Roster filter & click delegation
    el.showKilledToggle.addEventListener("change", () => {
      state.showKilled = el.showKilledToggle.checked;
      renderRoster();
    });

    el.rosterList.addEventListener("click", (e) => {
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

    // Plan drawer worker mention clicks
    el.planContent.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-insert-mention]");
      if (chip) insertIntoComposer(chip.dataset.insertMention);
    });

    // Quick mention bar
    el.mentionChips.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-insert-mention]");
      if (btn) insertIntoComposer(btn.dataset.insertMention);
    });

    // Message stream interactive chips (#seq jump, @mention insert, #channel switch)
    el.messageStream.addEventListener("click", (e) => {
      const seqRef = e.target.closest("[data-seq-ref]");
      if (seqRef) {
        jumpToSequence(seqRef.dataset.seqRef);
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

    // Auto-scroll detection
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

    // Filter search box
    el.messageFilterInput.addEventListener("input", () => {
      state.filterQuery = el.messageFilterInput.value.trim();
      renderAllMessages();
    });

    // Composer Enter-to-send (Shift+Enter newline)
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

  async function bootstrap() {
    initTheme();
    bindEvents();

    try {
      const [snap, msgPayload] = await Promise.all([
        apiRequest("/api/state"),
        apiRequest("/api/messages?since=0&channel=*&limit=500"),
      ]);
      applyStateSnapshot(snap);
      const list = Array.isArray(msgPayload.messages) ? msgPayload.messages : [];
      for (const m of list) {
        ingestMessage(m, true);
      }
      if (typeof msgPayload.head_seq === "number" && msgPayload.head_seq > state.sseCursor) {
        state.sseCursor = msgPayload.head_seq;
      }
      renderHeader();
      renderAllMessages();
    } catch (err) {
      showToast(`Failed loading initial board state: ${err.message}`, "error");
    }

    connectEventStream();
  }

  bootstrap();
})();
