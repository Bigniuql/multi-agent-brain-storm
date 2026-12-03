/* global fetch, AbortController */

const MODE_LABEL = {
  moderator: "自由讨论",
  round_robin: "顺序轮询",
  mention: "点名发言",
};

// 成员没配颜色、或已被删除时用的中性色。主题紫留给产品自己，不拿来当成员色
const FALLBACK_COLOR = "#8a8996";

const state = {
  bootstrap: null,
  sessions: [],
  agents: new Map(),
  session: null,
  messages: [],
  streams: new Map(),
  scrollPositions: new Map(),
  live: null,
  reportSessionId: null,
  // 管理界面的数据（含已停用成员，不含任何 Key 的值），打开「成员与配置」时才加载
  admin: null,
  configTab: "agents",
  editingAgentId: null,
  editingProvider: null,
  draft: {
    mode: "moderator",
    maxPerAgent: 2,
    moderatorId: null,
    selected: new Set(),
  },
};

const $ = (id) => document.getElementById(id);

const els = {
  sidebar: $("sidebar"),
  scrim: $("scrim"),
  app: document.querySelector(".app"),
  sessionList: $("session-list"),
  sessionCount: $("session-count"),
  roster: $("roster"),
  chatTitle: $("chat-title"),
  chatMeta: $("chat-meta"),
  chatActions: $("chat-actions"),
  timeline: $("timeline"),
  mockBanner: $("mock-banner"),
  composer: $("composer"),
  input: $("input"),
  sendBtn: $("send-btn"),
  stopBtn: $("stop-btn"),
  hint: $("composer-hint"),
  mentionPop: $("mention-pop"),
  sessionDialog: $("session-dialog"),
  modePicker: $("mode-picker"),
  agentPicker: $("agent-picker"),
  moderatorSelect: $("moderator-select"),
  moderatorField: $("moderator-field"),
  turnsField: $("turns-field"),
  turnsSegmented: $("turns-segmented"),
  sessionError: $("session-error"),
  providerList: $("provider-list"),
  configSummary: $("config-summary"),
  configStatus: $("config-status"),
  configDialog: $("config-dialog"),
  healthDot: $("health-dot"),
  toast: $("toast"),
  reportDialog: $("report-dialog"),
  reportTitle: $("report-title"),
  reportMeta: $("report-meta"),
  reportHeadline: $("report-headline"),
  reportSummary: $("report-summary"),
  reportParticipation: $("report-participation"),
  reportLogCount: $("report-log-count"),
  reportLogBody: $("report-log-body"),
  reportExport: $("report-export"),
  reportRegenerate: $("report-regenerate"),
  membersPop: $("members-pop"),
};

const STATUS_LABEL = {
  idle: "未开始",
  discussing: "讨论中",
  done: "讨论完毕",
};

function statusMeta(status) {
  const key = STATUS_LABEL[status] ? status : "idle";
  return { key, label: STATUS_LABEL[key] };
}

const ICONS = {
  idle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l2.5 1.5"/></svg>',
  discussing:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l2-6 4 12 2-6h6"/></svg>',
  done: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8"/><path d="m8.5 12 2.5 2.5 4.5-5"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h16v10H9l-4 4V5z"/></svg>',
  at: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3.5"/><path d="M15.5 12v1.5a2.5 2.5 0 0 0 5 0V12a8.5 8.5 0 1 0-3.4 6.8"/></svg>',
  limit:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/></svg>',
  host: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10v4h3l6 4V6L7 10H4z"/><path d="M16.5 9a4 4 0 0 1 0 6"/></svg>',
  calendar:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16"/></svg>',
  users:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="9" r="3"/><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/><path d="M16 6a3 3 0 0 1 0 6"/><path d="M17 14a5 5 0 0 1 3.5 5"/></svg>',
  cycle:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 0 1 14-5M20 12a8 8 0 0 1-14 5"/><path d="M18 3v4h-4M6 21v-4h4"/></svg>',
  summary:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h7M10 17h5"/></svg>',
};

function chipIcon(name) {
  return `<span class="chip-icon" aria-hidden="true">${ICONS[name] || ""}</span>`;
}

let timelineInner = null;
let sessionRequestId = 0;

/* ---------- 基础工具 ---------- */

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function inline(text) {
  return text
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

function renderTextBlock(text) {
  const blocks = text.split(/\n{2,}/).filter((block) => block.trim());
  return blocks
    .map((block) => {
      const lines = block.split("\n");
      const heading = block.trim().match(/^(#{1,4})\s+([^\n]+)$/);
      if (heading) {
        const level = Math.min(heading[1].length + 2, 5);
        return `<h${level}>${inline(heading[2])}</h${level}>`;
      }
      if (lines.every((line) => /^\s*[-*]\s+/.test(line))) {
        return `<ul>${lines
          .map((line) => `<li>${inline(line.replace(/^\s*[-*]\s+/, ""))}</li>`)
          .join("")}</ul>`;
      }
      if (lines.every((line) => /^\s*\d+\.\s+/.test(line))) {
        return `<ol>${lines
          .map((line) => `<li>${inline(line.replace(/^\s*\d+\.\s+/, ""))}</li>`)
          .join("")}</ol>`;
      }
      return `<p>${inline(block.trim()).replace(/\n/g, "<br>")}</p>`;
    })
    .join("");
}

function renderMarkdown(raw) {
  const fence = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let result = "";
  let cursor = 0;
  let match;
  while ((match = fence.exec(raw))) {
    if (match.index > cursor) {
      result += renderTextBlock(escapeHtml(curlyQuotes(raw.slice(cursor, match.index))));
    }
    result += `<pre><code>${escapeHtml(match[2].replace(/\n$/, ""))}</code></pre>`;
    cursor = match.index + match[0].length;
  }
  if (cursor < raw.length) result += renderTextBlock(escapeHtml(curlyQuotes(raw.slice(cursor))));
  return result || "<p></p>";
}

function fmtTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const time = `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
  if (date.toDateString() === now.toDateString()) return time;
  return `${date.getMonth() + 1}/${date.getDate()} ${time}`;
}

function relTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const minutes = Math.floor((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} 天前`;
  return `${date.getMonth() + 1}/${date.getDate()}`;
}

// 多位成员名字首字相同（阿岚、阿深、阿元…）时，首字无法区分，改用第二个字
function initialOf(name) {
  const chars = [...(name || "?").trim()];
  if (chars.length < 2) return chars[0] || "?";
  const first = chars[0];
  let clash = 0;
  state.agents.forEach((agent) => {
    if ((agent.name || "").trim().startsWith(first)) clash += 1;
  });
  return clash > 1 ? chars[1] : first;
}

const VENDOR_LABEL = [
  [/qwen/i, "千问"],
  [/kimi/i, "Kimi"],
  [/glm/i, "GLM"],
  [/deepseek/i, "DeepSeek"],
  [/minimax/i, "MiniMax"],
  [/(^|-)hy\d/i, "混元"],
  [/gpt/i, "GPT"],
  [/opus|sonnet|haiku|claude-kr/i, "Claude"],
  [/mock/i, "Mock"],
];

// 有的网关会给模型名加统一的前缀和 [上下文长度] 标记，这些对用户没有区分意义，显示时去掉
function modelLabel(model) {
  const raw = String(model || "");
  if (!raw) return "";
  const vendor = (VENDOR_LABEL.find(([pattern]) => pattern.test(raw)) || [])[1];
  let rest = raw
    .replace(/\[[^\]]*\]/g, "")
    .replace(/^claude-(kr-)?/i, "")
    .replace(/^(kr-)?claude-/i, "")
    .replace(/^(qwen|kimi-|glm-|deepseek-|minimax-|hy|gpt-)/i, "")
    .replace(/-\d{8}$/, "");
  rest = rest
    .split("-")
    .filter((part) => part && (!vendor || part.toLowerCase() !== vendor.toLowerCase()))
    .map((part) => (/^[a-z]/.test(part) ? part[0].toUpperCase() + part.slice(1) : part))
    .join(" ")
    .replace(/(\d) (?=\d)/g, "$1.");
  if (!vendor) return raw.replace(/\[[^\]]*\]/g, "");
  return rest ? `${vendor} ${rest}` : vendor;
}

// 模型输出常把中文内容包在英文直引号里，渲染时统一成中文引号
function curlyQuotes(text) {
  return String(text).replace(/"([^"\n`]{1,80})"/g, (match, inner) =>
    /[\u3400-\u9fff]/.test(inner) ? `“${inner}”` : match
  );
}

function agentOf(id, fallback = {}) {
  return state.agents.get(id) || { name: "成员", color: FALLBACK_COLOR, role: "", model: "", ...fallback };
}

function sessionRole(agentId, session = state.session) {
  if (!session) return "讨论者";
  return agentId === session.moderator_id ? "主持人" : "讨论者";
}

function toast(message) {
  els.toast.textContent = message;
  els.toast.hidden = false;
  requestAnimationFrame(() => els.toast.classList.add("show"));
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    els.toast.classList.remove("show");
    setTimeout(() => (els.toast.hidden = true), 220);
  }, 2600);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    ...options,
  });
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const data = await response.json();
      detail = data.detail || detail;
    } catch (error) {
      /* 保留默认错误 */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  return type.includes("application/json") ? response.json() : response.text();
}

/* ---------- 初始化 ---------- */

async function init() {
  bindEvents();
  try {
    await loadBootstrap();
    await loadSessions();
    if (state.sessions.length) {
      await openSession(state.sessions[0].id);
    } else {
      renderEmpty();
    }
  } catch (error) {
    renderFatal(error.message);
  }
}

async function loadBootstrap() {
  state.bootstrap = await api("/api/bootstrap");
  state.agents = new Map(state.bootstrap.agents.map((agent) => [agent.id, agent]));
  renderRoster();
  renderModeCards();
  renderHealth();
  prepareSessionDialog();
}

async function loadSessions() {
  const data = await api("/api/sessions");
  state.sessions = data.sessions;
  renderSessionList();
}

function renderFatal(message) {
  els.timeline.innerHTML = `<div class="empty-state"><h2>启动失败</h2><p class="empty-sub">${escapeHtml(
    message
  )}</p></div>`;
}

/* ---------- 侧栏 ---------- */

function renderSessionList() {
  els.sessionCount.textContent = String(state.sessions.length);
  if (!state.sessions.length) {
    els.sessionList.innerHTML = `<div class="session-empty">还没有会话<br>点击上方按钮发起一场头脑风暴</div>`;
    return;
  }
  els.sessionList.innerHTML = state.sessions
    .map((item) => {
      const active = state.session && state.session.id === item.id ? " active" : "";
      // 新建只提供自由讨论，只有其他模式才值得在列表里标出来
      const mode = item.mode !== "moderator" ? MODE_LABEL[item.mode] || item.mode : "";
      const status = statusMeta(item.status);
      return `<button class="session-item${active}" data-session-id="${escapeHtml(item.id)}" title="${escapeHtml(
        item.title
      )}">
        <span class="title">${escapeHtml(item.title)}</span>
        <span class="sub"><span class="status-pill ${status.key}">${chipIcon(status.key)}${status.label}</span>${
        mode ? `<span>${escapeHtml(mode)}</span><span class="sep">·</span>` : ""
      }<span>${item.message_count} 条</span><span class="sep">·</span><time title="${escapeHtml(
        fmtTime(item.updated_at)
      )}">${relTime(item.updated_at)}</time></span>
      </button>`;
    })
    .join("");
}

function renderRoster() {
  const mocks = [...state.agents.values()].filter((agent) => agent.mock);
  if (mocks.length) {
    els.mockBanner.hidden = false;
    els.mockBanner.textContent = `当前有 ${mocks.length} 位成员使用本地 mock，回复由程序模拟、不会调用真实模型。在左下角「成员与配置」里给他们换一个 provider 即可接入真实模型。`;
  } else {
    els.mockBanner.hidden = true;
  }
  renderAdmin();
}

// 侧栏底部的入口只给一句结论，细节在“成员与配置”弹窗里
function renderHealth() {
  const agents = [...state.agents.values()];
  const offline = agents.filter((agent) => !agent.ready);
  const mocks = agents.filter((agent) => agent.mock);
  const foot = $("config-foot");
  foot.classList.toggle("warn", offline.length > 0);
  els.healthDot.classList.toggle("warn", offline.length > 0);
  els.configSummary.textContent = offline.length
    ? `${offline.length} 位成员未就绪`
    : mocks.length
    ? `${agents.length} 位成员 · ${mocks.length} 位为 mock`
    : `${agents.length} 位成员 · 配置正常`;
  els.configStatus.className = `config-status${offline.length ? " warn" : ""}`;
  els.configStatus.textContent = offline.length
    ? `${offline.map((agent) => agent.name).join("、")} 缺少 API Key，暂时无法发言。`
    : mocks.length
    ? `${agents.length} 位成员已就绪，其中 ${mocks.length} 位使用本地 mock，回复由程序模拟。`
    : `${agents.length} 位成员已就绪。`;
}

function renderModeCards() {
  // 模式卡片只存在于首页空状态；打开会话后它不在页面里，这时重新读取配置不能在这里中断
  const container = $("mode-cards");
  if (!container) return;
  container.innerHTML = state.bootstrap.modes
    .map(
      (mode) => `<div class="mode-card">
        <strong>${escapeHtml(mode.name)}</strong>
        <span>${escapeHtml(mode.hint)}</span>
      </div>`
    )
    .join("");
}

/* ---------- 会话 ---------- */

async function openSession(sessionId) {
  const requestId = ++sessionRequestId;
  if (state.session) {
    const timeline = els.timeline;
    state.scrollPositions.set(state.session.id, {
      top: timeline.scrollTop,
      atBottom: timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 80,
    });
  }
  const data = await api(`/api/sessions/${sessionId}`);
  // 快速切换会话时，忽略已经过期的响应，避免把上一个会话的主持人/消息带进来
  if (requestId !== sessionRequestId) return;
  state.live = null;
  state.session = data.session;
  state.messages = data.messages;
  data.agents.forEach((agent) => state.agents.set(agent.id, agent));
  closeSidebar();
  renderChatHeader();
  renderMessages();
  renderSessionList();

  // 这个会话在后台继续生成时，把当前的流式气泡接回来
  const stream = state.streams.get(sessionId);
  if (stream && stream.currentAgent) {
    startAgentBubble(stream.currentAgent, stream.closing);
    if (stream.raw) {
      state.live.raw = stream.raw;
      state.live.bubble.innerHTML = renderMarkdown(stream.raw);
      state.live.bubble.classList.add("streaming");
    }
    scrollToBottom(true);
  } else {
    restoreScroll(sessionId);
  }
  syncComposer();
}

function restoreScroll(sessionId) {
  const timeline = els.timeline;
  const saved = state.scrollPositions.get(sessionId);
  if (saved && !saved.atBottom) {
    timeline.scrollTop = Math.min(saved.top, timeline.scrollHeight);
  } else {
    timeline.scrollTop = timeline.scrollHeight;
  }
}

function closeSessionView() {
  state.session = null;
  state.messages = [];
  els.chatTitle.textContent = "未选择会话";
  els.chatMeta.innerHTML = "";
  els.chatActions.hidden = true;
  closeMembersPop();
  renderEmpty();
  renderSessionList();
}

function renderChatHeader() {
  const session = state.session;
  if (!session) return;
  els.chatTitle.textContent = session.title;
  els.chatActions.hidden = false;
  $("export-btn").href = `/api/sessions/${session.id}/export`;

  const modeLabel = MODE_LABEL[session.mode] || session.mode;
  const status = statusMeta(session.status);
  const hasSummary = state.messages.some((message) => message.kind === "summary");

  // 顶栏只留状态、模式和成员入口；人数、次数上限、主持人都收进成员弹层
  els.chatMeta.innerHTML = `
    <span class="status-pill ${status.key}">${chipIcon(status.key)}${status.label}</span>
    <span class="chip">${chipIcon(
      session.mode === "moderator" ? "chat" : session.mode === "mention" ? "at" : "cycle"
    )}${escapeHtml(modeLabel)}</span>
    <button type="button" class="members-btn" id="members-btn" aria-haspopup="true" aria-expanded="false" title="查看成员与发言情况"></button>
  `;
  renderParticipation();

  $("report-btn").hidden = !hasSummary;

  const placeholder = {
    moderator: "抛出一个问题，主持人会安排成员发言…",
    round_robin: "抛出问题，成员会依次给出观点…",
    mention: "输入 @ 选择成员，只有被点到的会回复…",
  }[session.mode];
  const followUp = hasSummary && session.status !== "discussing";
  els.input.placeholder = followUp ? "对总结有疑问？继续提问…" : placeholder || "说点什么…";
  els.hint.textContent = followUp
    ? "发送后开启新一轮讨论，并生成新的总结"
    : {
        moderator: "输入 @ 可指定优先发言的成员",
        round_robin: `每位参与者各发言 ${session.max_rounds} 轮`,
        mention: "可一次 @ 多位成员",
      }[session.mode] || "";
}

function renderEmpty() {
  els.timeline.innerHTML = `
    <div class="empty-state">
      <div class="empty-glow" aria-hidden="true"></div>
      <p class="eyebrow">Multi-agent brainstorm</p>
      <h2>把一个问题，交给一支队伍</h2>
      <p class="empty-sub">不同模型各抒己见：基于议题独立表达看法，被反驳要给依据，反驳别人要讲理由。主持人决定谁先接话。</p>
      <div class="mode-cards" id="mode-cards"></div>
      <button class="btn btn-primary btn-lg" id="empty-new-btn">发起第一场头脑风暴</button>
      <p class="empty-hint">${escapeHtml(readyHint())}</p>
    </div>`;
  renderModeCards();
  $("empty-new-btn").onclick = openSessionDialog;
  els.chatActions.hidden = true;
  els.chatMeta.innerHTML = "";
  closeMembersPop();
}

function renderMessages() {
  state.live = null;
  els.timeline.innerHTML = "";
  timelineInner = document.createElement("div");
  timelineInner.className = "timeline-inner";
  els.timeline.appendChild(timelineInner);

  if (!state.messages.length) {
    timelineInner.appendChild(sessionIntro());
    renderParticipation();
    return;
  }
  state.messages.forEach((message) => appendMessage(message));
  timelineInner.querySelectorAll(".msg-agent .bubble").forEach(collapseIfLong);

  const hasSummary = state.messages.some((message) => message.kind === "summary");
  const hasDiscussion = state.messages.some((message) => message.role === "agent");
  if (state.session && state.session.status === "done" && hasDiscussion && !hasSummary) {
    const el = document.createElement("div");
    el.className = "report-missing";
    el.innerHTML = `
      <div>
        <strong>这场讨论还没有总结报告</strong>
        <span>可以基于已有记录让主持人补一份。</span>
      </div>
      <button type="button" class="btn btn-primary" data-generate-report="${escapeHtml(
        state.session.id
      )}">生成总结报告</button>`;
    timelineInner.appendChild(el);
  }
  renderParticipation();
}

function readyHint() {
  const agents = state.bootstrap ? state.bootstrap.agents : [];
  const ready = agents.filter((agent) => agent.ready).length;
  if (!agents.length) return "";
  return ready === agents.length
    ? `${agents.length} 位成员已就绪，各自使用不同的模型。`
    : `${ready}/${agents.length} 位成员已就绪，其余缺少 API Key。`;
}

const SAMPLE_QUESTIONS = [
  "AI 时代一个人最应该具备哪些能力？按重要程度排序",
  "一个项目里用多个 agent 协作，和只用一个 agent 相比，优劣分别是什么？",
  "如何降低新用户第一次使用产品时的门槛？",
];

function sessionIntro() {
  const session = state.session;
  const moderator = session && session.moderator_id ? state.agents.get(session.moderator_id) : null;
  const speakers = session
    ? session.agent_ids.filter((id) => id !== session.moderator_id).map((id) => state.agents.get(id)).filter(Boolean)
    : [];
  const el = document.createElement("div");
  el.className = "session-intro";
  el.innerHTML = `
    <h2>会话已就绪</h2>
    <p>${
      session && session.mode === "moderator"
        ? `${escapeHtml(moderator ? moderator.name : "主持人")} 主持，${speakers.length} 位成员参与。首轮每人发言一次，讨论收敛后生成总结报告。`
        : "只有被 @ 的成员会回复。"
    }</p>
    <div class="intro-members">${speakers
      .map(
        (agent) =>
          `<span class="intro-member"><span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(
            initialOf(agent.name)
          )}</span>${escapeHtml(agent.name)}<small>${escapeHtml(modelLabel(agent.model))}</small></span>`
      )
      .join("")}</div>
    <div class="intro-samples">
      <span>可以试试：</span>
      ${SAMPLE_QUESTIONS.map(
        (question) => `<button type="button" class="sample-q" data-sample="${escapeHtml(question)}">${escapeHtml(question)}</button>`
      ).join("")}
    </div>`;
  return el;
}

const COLLAPSE_HEIGHT = 420;

// 历史发言很长时默认折叠，避免一场讨论滚动十几屏；流式中的气泡不折叠
function collapseIfLong(bubble) {
  if (!bubble || bubble.classList.contains("streaming") || bubble.dataset.collapsible) return;
  if (bubble.scrollHeight <= COLLAPSE_HEIGHT + 120) return;
  bubble.dataset.collapsible = "1";
  bubble.classList.add("collapsed");
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "bubble-toggle";
  toggle.textContent = "展开全文";
  toggle.setAttribute("aria-expanded", "false");
  bubble.after(toggle);
}

function toggleBubble(toggle) {
  const bubble = toggle.previousElementSibling;
  if (!bubble) return;
  const collapsed = bubble.classList.toggle("collapsed");
  toggle.textContent = collapsed ? "展开全文" : "收起";
  toggle.setAttribute("aria-expanded", String(!collapsed));
  if (collapsed) {
    const msg = bubble.closest(".msg");
    if (msg && msg.getBoundingClientRect().top < els.timeline.getBoundingClientRect().top) {
      msg.scrollIntoView({ block: "start" });
    }
  }
}

function jumpToAgent(agentId) {
  const nodes = [...timelineInner.querySelectorAll(`.msg-agent[data-agent-id="${CSS.escape(agentId)}"]`)].filter(
    (node) => !node.classList.contains("is-summary")
  );
  if (!nodes.length) return false;
  const cursor = state.jumpCursor && state.jumpCursor.agentId === agentId ? state.jumpCursor.index + 1 : 0;
  const index = cursor % nodes.length;
  state.jumpCursor = { agentId, index };
  const target = nodes[index];
  target.scrollIntoView({ behavior: "smooth", block: "start" });
  target.classList.remove("flash");
  void target.offsetWidth;
  target.classList.add("flash");
  if (nodes.length > 1) toast(`第 ${index + 1}/${nodes.length} 次发言，再点一次跳到下一次`);
  return true;
}

/* ---------- 消息渲染 ---------- */

function reportCardMarkup(target, title, content) {
  const preview = curlyQuotes(String(content || ""))
    .replace(/^\s*[-*]\s+/gm, " ")
    .replace(/[#*`>]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 170);
  return `<button type="button" class="report-card" data-report="${escapeHtml(target)}">
      <span class="report-card-kicker">讨论总结报告</span>
      <span class="report-card-title">${escapeHtml(title || "点击查看总结报告")}</span>
      <span class="report-card-preview">${escapeHtml(preview)}…</span>
      <span class="report-card-foot"><span>共识 · 分歧 · 下一步</span><span>打开报告 →</span></span>
    </button>`;
}

// 讨论者占绝大多数，只给主持人和总结打标签；模型名用短名，完整名放在 title
function agentHeadMarkup(agent, model, isSummary, createdAt) {
  const fullModel = model || agent.model || "";
  const isHost = sessionRole(agent.id) === "主持人";
  return `<div class="msg-head">
        <span class="name">${escapeHtml(agent.name)}</span>
        ${isHost ? `<span class="role">${chipIcon("host")}主持人</span>` : ""}
        ${isSummary ? `<span class="closing-tag">${chipIcon("summary")}总结</span>` : ""}
        <span class="model" title="${escapeHtml(fullModel)}">${escapeHtml(modelLabel(fullModel))}</span>
        ${createdAt ? `<time>${fmtTime(createdAt)}</time>` : ""}
      </div>`;
}

function appendMessage(message) {
  if (message.role === "user") {
    const el = document.createElement("div");
    el.className = "msg msg-user";
    el.innerHTML = `
      <span class="avatar">你</span>
      <div class="msg-body">
        <div class="msg-head"><span class="name">你</span><time>${fmtTime(message.created_at)}</time></div>
        <div class="bubble">${renderMarkdown(message.content)}</div>
      </div>`;
    timelineInner.appendChild(el);
    return el;
  }
  const agent = agentOf(message.agent_id, { name: message.agent_name || "成员" });
  const el = document.createElement("div");
  el.className = `msg msg-agent${message.kind === "summary" ? " is-summary" : ""}`;
  el.dataset.agentId = message.agent_id || "";
  el.style.setProperty("--c", agent.color || "");
  const reportTarget = message.session_id || (state.session && state.session.id) || "";
  el.innerHTML = `
    <span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(initialOf(agent.name))}</span>
    <div class="msg-body">
      ${agentHeadMarkup(agent, message.model, message.kind === "summary", message.created_at)}
      ${
        message.kind === "summary"
          ? reportCardMarkup(reportTarget, state.session && state.session.title, message.content)
          : `<div class="bubble">${renderMarkdown(message.content)}</div>`
      }
    </div>`;
  timelineInner.appendChild(el);
  return el;
}

function appendNotice(text, isError = false) {
  const el = document.createElement("div");
  el.className = `notice${isError ? " error" : ""}`;
  el.textContent = text;
  timelineInner.appendChild(el);
  scrollToBottom();
  return el;
}

function appendRoute(moderator, next, reason) {
  const el = document.createElement("div");
  el.className = "route";
  el.innerHTML = next
    ? `<span>${escapeHtml(moderator.name)}</span><span class="arrow">→</span><b>${escapeHtml(
        next.name
      )}</b><span>·</span><span>${escapeHtml(reason || "继续讨论")}</span>`
    : `<span>${escapeHtml(moderator.name)}</span><span>·</span><span>${escapeHtml(
        reason || "认为讨论可以收束了"
      )}</span>`;
  timelineInner.appendChild(el);
  scrollToBottom();
}

function startAgentBubble(agent, closing = false) {
  const el = document.createElement("div");
  el.className = `msg msg-agent${closing ? " is-summary" : ""}`;
  el.dataset.agentId = agent.id || "";
  el.style.setProperty("--c", agent.color || "");
  el.innerHTML = `
    <span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(initialOf(agent.name))}</span>
    <div class="msg-body">
      ${agentHeadMarkup(agent, agent.model, closing, null)}
      <div class="bubble streaming"><span class="typing"><i></i><i></i><i></i></span></div>
    </div>`;
  timelineInner.appendChild(el);
  const bubble = el.querySelector(".bubble");
  state.live = { agentId: agent.id, el, bubble, raw: "", closing };
  scrollToBottom(true);
}

function pushDelta(text) {
  if (!state.live) return;
  const live = state.live;
  live.raw += text;
  live.bubble.innerHTML = `${renderMarkdown(live.raw)}`;
  live.bubble.classList.add("streaming");
  scrollToBottom();
}

function finishAgentBubble(content, createdAt, closing = false) {
  if (!state.live) return;
  const live = state.live;
  if (closing) {
    // 总结陈词结束后替换成可点击的报告卡片，保留时间线和点名提示
    const wrapper = document.createElement("div");
    wrapper.innerHTML = reportCardMarkup(
      (state.session && state.session.id) || "",
      (state.session && state.session.title) || "总结陈词",
      content
    );
    live.bubble.replaceWith(wrapper.firstElementChild);
    const head = live.el.querySelector(".msg-head");
    if (head && createdAt) {
      const time = document.createElement("time");
      time.textContent = fmtTime(createdAt);
      head.appendChild(time);
    }
    state.live = null;
    renderChatHeader();
    renderParticipation();
    scrollToBottom();
    return;
  }
  live.bubble.innerHTML = renderMarkdown(content);
  live.bubble.classList.remove("streaming");
  const head = live.el.querySelector(".msg-head");
  if (head && createdAt) {
    const time = document.createElement("time");
    time.textContent = fmtTime(createdAt);
    head.appendChild(time);
  }
  state.live = null;
  renderParticipation();
  scrollToBottom();
}

function dropLiveBubble() {
  if (state.live) {
    state.live.el.remove();
    state.live = null;
  }
}

function scrollToBottom(force = false) {
  const timeline = els.timeline;
  const distance = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
  if (force || distance < 220) {
    timeline.scrollTop = timeline.scrollHeight;
  }
}

/* ---------- 发送 ---------- */

function currentStream() {
  return state.session ? state.streams.get(state.session.id) : null;
}

function isCurrentStreaming() {
  return Boolean(state.session && state.streams.has(state.session.id));
}

function syncComposer() {
  const streaming = isCurrentStreaming();
  els.sendBtn.hidden = streaming;
  els.stopBtn.hidden = !streaming;
  els.input.disabled = streaming;
  if (streaming) els.input.blur();
  else els.input.focus();
}

function setLocalStatus(status) {
  if (!state.session) return;
  state.session.status = status;
  const item = state.sessions.find((session) => session.id === state.session.id);
  if (item) item.status = status;
  renderChatHeader();
  renderSessionList();
}

async function sendMessage() {
  const content = els.input.value.trim();
  if (!content || isCurrentStreaming() || !state.session) return;
  const sessionId = state.session.id;
  hideMention();
  const stream = {
    abort: new AbortController(),
    currentAgent: null,
    raw: "",
    closing: false,
  };
  state.streams.set(sessionId, stream);
  syncComposer();
  setLocalStatus("discussing");
  els.input.value = "";
  resizeInput();

  try {
    const response = await fetch(`/api/sessions/${sessionId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
      signal: stream.abort.signal,
    });
    if (!response.ok) {
      let detail = `发送失败（${response.status}）`;
      try {
        const data = await response.json();
        detail = data.detail || detail;
      } catch (error) {
        /* 保留默认错误 */
      }
      throw new Error(detail);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const raw = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        handleSseEvent(raw, { sessionId, stream });
      }
    }
  } catch (error) {
    const isCurrent = state.session && state.session.id === sessionId;
    if (isCurrent) {
      if (error.name === "AbortError") {
        toast("已停止本轮生成");
      } else {
        appendNotice(error.message || "发送失败", true);
      }
      dropLiveBubble();
      await refreshCurrent();
    }
  } finally {
    state.streams.delete(sessionId);
    syncComposer();
    await loadSessions();
  }
}

function handleSseEvent(raw, context) {
  let event = "message";
  const dataLines = [];
  raw.split("\n").forEach((line) => {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  });
  if (!dataLines.length) return;
  let data;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch (error) {
    return;
  }

  const isCurrent = Boolean(state.session && state.session.id === context.sessionId);

  if (event === "user_message") {
    if (isCurrent) {
      state.messages.push(data);
      appendMessage(data);
      renderParticipation();
      scrollToBottom(true);
    }
    return;
  }
  if (event === "route") {
    if (isCurrent) appendRoute(data.moderator, data.next, data.reason);
    return;
  }
  if (event === "turn_start") {
    context.stream.currentAgent = data.agent;
    context.stream.closing = Boolean(data.closing);
    context.stream.raw = "";
    if (isCurrent) startAgentBubble(data.agent, Boolean(data.closing));
    return;
  }
  if (event === "delta") {
    context.stream.raw += data.text;
    if (isCurrent) pushDelta(data.text);
    return;
  }
  if (event === "turn_end") {
    const message = data.message;
    context.stream.currentAgent = null;
    context.stream.closing = false;
    context.stream.raw = "";
    if (isCurrent) {
      state.messages.push(message);
      finishAgentBubble(data.content, message && message.created_at, Boolean(data.closing));
    }
    return;
  }
  if (event === "notice") {
    if (isCurrent) appendNotice(data.text);
    return;
  }
  if (event === "error") {
    if (isCurrent) {
      appendNotice(data.message || "生成失败", true);
      dropLiveBubble();
    }
    return;
  }
  if (event === "done") {
    if (data.session) {
      const item = state.sessions.find((session) => session.id === data.session.id);
      if (item) Object.assign(item, data.session);
      renderSessionList();
      if (isCurrent) {
        state.session = data.session;
        els.chatTitle.textContent = data.session.title;
        // 总结卡片可能在后端按首条消息自动命名之前就渲染了，这里补上最新标题
        timelineInner.querySelectorAll(".report-card-title").forEach((title) => {
          title.textContent = data.session.title;
        });
        renderChatHeader();
        renderParticipation();
      }
    }
    return;
  }
}

async function refreshCurrent() {
  if (!state.session) return;
  const targetId = state.session.id;
  const timeline = els.timeline;
  const savedTop = timeline.scrollTop;
  const atBottom = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 80;
  try {
    const data = await api(`/api/sessions/${targetId}`);
    if (!state.session || state.session.id !== targetId) return;
    state.session = data.session;
    state.messages = data.messages;
    data.agents.forEach((agent) => state.agents.set(agent.id, agent));
    renderChatHeader();
    renderMessages();
    if (atBottom) timeline.scrollTop = timeline.scrollHeight;
    else timeline.scrollTop = savedTop;
  } catch (error) {
    toast(error.message);
  }
}

/* ---------- 总结报告 ---------- */

async function openReport(sessionId) {
  if (!sessionId) return;
  try {
    const data = await api(`/api/sessions/${sessionId}/report`);
    renderReport(data);
    if (els.reportDialog.open) els.reportDialog.close();
    els.reportDialog.showModal();
  } catch (error) {
    toast(error.message);
  }
}

async function generateReport(sessionId) {
  if (!sessionId) return;
  toast("正在生成总结报告，可能需要一点时间…");
  try {
    await api(`/api/sessions/${sessionId}/summary`, { method: "POST" });
    if (state.session && state.session.id === sessionId) {
      await refreshCurrent();
      renderChatHeader();
    }
    await loadSessions();
    await openReport(sessionId);
  } catch (error) {
    toast(error.message);
  }
}

async function regenerateReport(sessionId) {
  if (!sessionId) return;
  toast("正在用新格式重新生成总结，可能需要一点时间…");
  try {
    await api(`/api/sessions/${sessionId}/summary?force=true`, { method: "POST" });
    if (state.session && state.session.id === sessionId) {
      await refreshCurrent();
      renderChatHeader();
    }
    await loadSessions();
    await openReport(sessionId);
  } catch (error) {
    toast(error.message);
  }
}

function splitSummaryHeadline(content) {
  const text = String(content || "").trim();
  if (!text) return { headline: "", rest: "" };
  const lines = text.split("\n");
  const first = (lines[0] || "").trim();
  const match = first.match(/^(?:#+\s*)?(?:\*\*)?结论(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.+)$/);
  if (match) {
    return {
      headline: match[1].replace(/\*\*/g, "").trim(),
      rest: lines.slice(1).join("\n").trim(),
    };
  }
  if (/^(?:#+\s*)?(?:\*\*)?结论(?:\*\*)?\s*[:：]?\s*$/.test(first) && lines[1]) {
    return {
      headline: lines[1].replace(/\*\*/g, "").trim(),
      rest: lines.slice(2).join("\n").trim(),
    };
  }
  return { headline: "", rest: text };
}

// 成员入口（顶栏的头像组）和它的弹层。发言统计只算最近一次提问之后的这一轮。
function renderParticipation() {
  const session = state.session;
  const button = $("members-btn");
  if (!session || !button) {
    closeMembersPop();
    return;
  }
  const stats = roundParticipation(state.messages, session);
  const started = state.messages.some((message) => message.role === "user");
  const limit = participationLimit(session);
  const spokenCount = stats.filter((member) => member.spoken > 0).length;
  const byModerator = session.mode === "moderator";
  // 只有主持人点名的模式下、还有人没轮到时才提示进度；全员说过就不再占位置
  const showProgress = byModerator && started && spokenCount < stats.length;
  const avatar = (member) =>
    `<span class="avatar" style="--c:${escapeHtml(member.color)}">${escapeHtml(initialOf(member.name))}</span>`;
  const maxShown = 5;

  button.innerHTML = `
    <span class="avatar-stack" aria-hidden="true">${stats.slice(0, maxShown).map(avatar).join("")}${
    stats.length > maxShown ? `<span class="avatar more">+${stats.length - maxShown}</span>` : ""
  }</span>
    <span>${showProgress ? `${spokenCount}/${stats.length} 已发言` : `${stats.length} 人`}</span>`;
  button.setAttribute("aria-expanded", String(!els.membersPop.hidden));

  const moderator = byModerator && session.moderator_id ? state.agents.get(session.moderator_id) : null;
  const scope =
    session.mode === "round_robin"
      ? `${session.max_rounds} 轮`
      : byModerator
      ? `每人最多 ${session.max_per_agent ?? 2} 次`
      : "只有被 @ 的成员回复";
  const rows = stats.map((member) => {
    const model = modelLabel((state.agents.get(member.id) || {}).model || "");
    const main = `${avatar(member)}<span class="member-main"><span>${escapeHtml(member.name)}</span><small>${escapeHtml(
      model
    )}</small></span>`;
    if (member.spoken > 0) {
      const count = limit ? `${member.spoken}/${limit}` : `${member.spoken} 次`;
      return `<button type="button" class="member-row" data-jump="${escapeHtml(
        member.id
      )}" title="点击跳到 TA 的发言">${main}<span class="member-side">${count}</span></button>`;
    }
    if (byModerator && started) {
      return `<button type="button" class="member-row silent" data-invite="${escapeHtml(
        member.name
      )}" title="本轮主持人没有点名 TA，不代表没有观点。点击插入 @，下一轮优先邀请">${main}<span class="member-side">未点名 · 邀请</span></button>`;
    }
    return `<div class="member-row">${main}</div>`;
  });
  els.membersPop.innerHTML = `
    <div class="members-pop-head"><span>${stats.length} 位讨论者</span><span>${escapeHtml(
      `${MODE_LABEL[session.mode] || session.mode} · ${scope}`
    )}</span></div>
    ${
      moderator
        ? `<div class="member-row">${avatar(moderator)}<span class="member-main"><span>${escapeHtml(
            moderator.name
          )}</span><small>${escapeHtml(modelLabel(moderator.model || ""))}</small></span><span class="member-side">主持人</span></div>`
        : ""
    }
    ${rows.join("")}`;
}

function setMembersPopOpen(open) {
  els.membersPop.hidden = !open;
  const button = $("members-btn");
  if (button) button.setAttribute("aria-expanded", String(open));
}

function closeMembersPop() {
  setMembersPopOpen(false);
}

function roundParticipation(messages, session) {
  let lastUser = -1;
  messages.forEach((message, index) => {
    if (message.role === "user") lastUser = index;
  });
  const counts = new Map();
  messages.slice(lastUser + 1).forEach((message) => {
    if (message.role === "agent" && message.kind !== "summary") {
      counts.set(message.agent_id, (counts.get(message.agent_id) || 0) + 1);
    }
  });
  return session.agent_ids
    .filter((id) => id !== session.moderator_id)
    .map((id) => {
      const agent = state.agents.get(id) || {};
      return {
        id,
        name: agent.name || id,
        color: agent.color || FALLBACK_COLOR,
        spoken: counts.get(id) || 0,
      };
    });
}

function participationLimit(session) {
  if (session.mode === "moderator") return session.max_per_agent ?? 2;
  if (session.mode === "round_robin") return session.max_rounds;
  return null;
}

function renderReportParticipation(data) {
  const session = data.session;
  const agents = new Map(data.agents.map((agent) => [agent.id, agent]));
  let lastUser = -1;
  data.messages.forEach((message, index) => {
    if (message.role === "user") lastUser = index;
  });
  const counts = new Map();
  data.messages.slice(lastUser + 1).forEach((message) => {
    if (message.role === "agent" && message.kind !== "summary") {
      counts.set(message.agent_id, (counts.get(message.agent_id) || 0) + 1);
    }
  });
  const stats = session.agent_ids
    .filter((id) => id !== session.moderator_id)
    .map((id) => {
      const agent = agents.get(id) || {};
      return { name: agent.name || id, color: agent.color || FALLBACK_COLOR, spoken: counts.get(id) || 0 };
    });
  if (!stats.length) {
    els.reportParticipation.hidden = true;
    return;
  }
  const limit = participationLimit(session);
  els.reportParticipation.hidden = false;
  els.reportParticipation.innerHTML = `
    <h3>参与情况</h3>
    <div class="report-participation-list">
      ${stats
        .map((member) => {
          const silent = member.spoken === 0;
          const count = limit ? `${member.spoken}/${limit}` : `${member.spoken}`;
          return `<span class="rp-pill${silent ? " silent" : ""}" style="--c:${escapeHtml(
            member.color
          )}"><span class="rp-dot"></span>${escapeHtml(member.name)} <b>${count}</b>${
            silent ? '<span class="rp-silent">未发言</span>' : ""
          }</span>`;
        })
        .join("")}
    </div>
    <p>未发言表示主持人本轮没有点名，不代表该成员没有观点。回到会话里 @ 该成员，主持人会优先点名。</p>
  `;
}

function renderReport(data) {
  const session = data.session;
  const agents = new Map(data.agents.map((agent) => [agent.id, agent]));
  const moderator = session.moderator_id ? agents.get(session.moderator_id) : null;
  const participants = session.agent_ids.map((id) => agents.get(id)).filter(Boolean);
  const created = new Date(session.created_at);
  const dateText = Number.isNaN(created.getTime())
    ? ""
    : created.toLocaleString("zh-CN", {
        year: "numeric",
        month: "long",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });

  els.reportTitle.textContent = session.title;
  state.reportSessionId = session.id;
  const { headline, rest } = splitSummaryHeadline(data.summary.content);
  els.reportHeadline.hidden = !headline;
  els.reportHeadline.textContent = curlyQuotes(headline);
  els.reportMeta.innerHTML = `
    ${dateText ? `<span class="meta-item">${chipIcon("calendar")}${escapeHtml(dateText)}</span>` : ""}
    <span class="meta-item">${chipIcon(
      session.mode === "moderator" ? "chat" : session.mode === "mention" ? "at" : "cycle"
    )}${escapeHtml(MODE_LABEL[session.mode] || session.mode)}</span>
    ${
      moderator
        ? `<span class="meta-item" title="${escapeHtml(moderator.model)}">${chipIcon("host")}主持：${escapeHtml(
            moderator.name
          )} · ${escapeHtml(modelLabel(moderator.model))}</span>`
        : ""
    }
    <div class="report-people">
      <span class="report-people-label">${chipIcon("users")}参与者</span>
      ${participants
        .filter((agent) => !moderator || agent.id !== moderator.id)
        .map(
          (agent) =>
            `<span class="report-person" style="--c:${escapeHtml(agent.color)}" title="${escapeHtml(
              agent.model
            )}"><i></i>${escapeHtml(agent.name)}<small>${escapeHtml(modelLabel(agent.model))}</small></span>`
        )
        .join("")}
    </div>
  `;
  els.reportSummary.innerHTML = renderMarkdown(rest);
  renderReportParticipation(data);

  const discussion = data.messages.filter((message) => message.kind !== "summary");
  els.reportLogCount.textContent = `· ${discussion.length} 条`;
  els.reportLogBody.innerHTML = discussion
    .map((message) => reportLogCard(message, agents, session))
    .join("");

  els.reportExport.href = `/api/sessions/${session.id}/export`;
}

function reportLogCard(message, agents, session) {
  if (message.role === "user") {
    return `<article class="log-card log-card-user">
      <header class="log-card-head">
        <span class="log-avatar user">你</span>
        <span class="log-name">用户</span>
        <time>${fmtTime(message.created_at)}</time>
      </header>
      <div class="log-card-body">${renderMarkdown(message.content)}</div>
    </article>`;
  }
  const agent = agents.get(message.agent_id) || {};
  const name = message.agent_name || agent.name || "成员";
  const role = session && message.agent_id === session.moderator_id ? "主持人" : "讨论者";
  const model = message.model || agent.model || "";
  return `<article class="log-card" style="--c:${escapeHtml(agent.color || FALLBACK_COLOR)}">
    <header class="log-card-head">
      <span class="log-avatar">${escapeHtml(initialOf(name))}</span>
      <span class="log-name">${escapeHtml(name)}</span>
      ${role === "主持人" ? `<span class="log-role">${chipIcon("host")}主持人</span>` : ""}
      <span class="log-model" title="${escapeHtml(model)}">${escapeHtml(modelLabel(model))}</span>
      <time>${fmtTime(message.created_at)}</time>
    </header>
    <div class="log-card-body">${renderMarkdown(message.content)}</div>
  </article>`;
}

/* ---------- 新建会话 ---------- */

function prepareSessionDialog() {
  const defaults = state.bootstrap.defaults;
  const agents = [...state.agents.values()];
  state.draft.mode = defaults.mode;
  state.draft.maxPerAgent = defaults.max_per_agent || 2;
  state.draft.moderatorId = defaults.moderator_id || (agents[0] && agents[0].id);
  state.draft.selected = new Set(
    agents.filter((agent) => agent.id !== state.draft.moderatorId).map((agent) => agent.id)
  );

  els.modePicker.innerHTML = state.bootstrap.modes
    .map(
      (mode) =>
        `<button type="button" class="mode-opt" data-mode="${mode.id}">
          <strong>${escapeHtml(mode.name)}</strong><small>${escapeHtml(mode.hint)}</small>
        </button>`
    )
    .join("");

  els.moderatorSelect.innerHTML = agents
    .map(
      (agent) =>
        `<option value="${escapeHtml(agent.id)}">${escapeHtml(agent.name)} · ${escapeHtml(
          modelLabel(agent.model)
        )}</option>`
    )
    .join("");

  els.turnsSegmented.querySelectorAll("button").forEach((button) => {
    button.classList.toggle("active", Number(button.dataset.value) === state.draft.maxPerAgent);
  });

  renderDraftModes();
  renderAgentPicker();
}

function renderDraftModes() {
  const isModerator = state.draft.mode === "moderator";
  els.moderatorField.hidden = !isModerator;
  els.turnsField.hidden = !isModerator;
  els.moderatorSelect.value = state.draft.moderatorId || "";
  els.modePicker.querySelectorAll(".mode-opt").forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === state.draft.mode);
  });
}

function pickableAgents() {
  const agents = [...state.agents.values()];
  // 主持人不发言，不放进参与者列表，避免出现一张禁用卡片
  return state.draft.mode === "moderator" ? agents.filter((agent) => agent.id !== state.draft.moderatorId) : agents;
}

function renderAgentPicker() {
  const agents = pickableAgents();
  els.agentPicker.innerHTML = agents
    .map((agent) => {
      const checked = state.draft.selected.has(agent.id);
      return `<button type="button" class="agent-pick${checked ? " checked" : ""}" data-agent-id="${escapeHtml(
        agent.id
      )}" aria-pressed="${checked}" title="${escapeHtml(agent.model)}">
        <span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(initialOf(agent.name))}</span>
        <span class="agent-pick-main">
          <strong>${escapeHtml(agent.name)}</strong>
          <small>${escapeHtml(modelLabel(agent.model))}</small>
        </span>
        <span class="tick">✓</span>
      </button>`;
    })
    .join("");
  const count = agents.filter((agent) => state.draft.selected.has(agent.id)).length;
  $("picker-count").textContent = `${count}/${agents.length}`;
}

function syncCreateButton() {
  const hasQuestion = Boolean($("session-question-input").value.trim());
  $("create-session-btn").textContent = hasQuestion ? "开始讨论" : "创建会话";
}

function openSessionDialog() {
  if (!state.bootstrap) return;
  els.sessionError.hidden = true;
  $("session-question-input").value = "";
  prepareSessionDialog();
  syncCreateButton();
  closeSidebar();
  els.sessionDialog.showModal();
  $("session-question-input").focus();
}

async function createSession() {
  const question = $("session-question-input").value.trim();
  const selected = [...state.draft.selected].filter(
    (id) => state.draft.mode !== "moderator" || id !== state.draft.moderatorId
  );
  if (!selected.length) {
    showSessionError("请至少选择一位参与者");
    return;
  }
  if (state.draft.mode === "moderator") {
    const others = selected.filter((id) => id !== state.draft.moderatorId);
    if (!others.length) {
      showSessionError("主持人自己不参与发言，请再选择至少一位参与者");
      return;
    }
  }
  const button = $("create-session-btn");
  button.disabled = true;
  try {
    const payload = {
      agent_ids: selected,
      mode: state.draft.mode,
      max_per_agent: state.draft.maxPerAgent,
    };
    if (state.draft.mode === "moderator") payload.moderator_id = state.draft.moderatorId;
    const data = await api("/api/sessions", { method: "POST", body: JSON.stringify(payload) });
    els.sessionDialog.close();
    await loadSessions();
    await openSession(data.session.id);
    // 会话标题由后端按第一条消息自动生成
    if (question) {
      els.input.value = question;
      sendMessage();
    }
  } catch (error) {
    showSessionError(error.message);
  } finally {
    button.disabled = false;
  }
}

function showSessionError(message) {
  els.sessionError.textContent = message;
  els.sessionError.hidden = false;
}

/* ---------- 成员详情 ---------- */

/* ---------- 成员与 provider 管理 ---------- */

const PROVIDER_TYPE_LABEL = { openai: "OpenAI 兼容", anthropic: "Anthropic", mock: "本地 mock" };
// 新成员的候选颜色。刻意避开主题紫附近的色相，免得成员看起来像系统元素
const AGENT_COLORS = ["#f59e0b", "#14b8a6", "#f43f5e", "#3b82f6", "#ec4899", "#22c55e", "#eab308", "#84cc16", "#06b6d4", "#d97706"];

async function loadAdmin() {
  state.admin = await api("/api/admin/config");
  renderAdmin();
}

function renderAdmin() {
  const admin = state.admin;
  if (!admin) return;
  const onAgents = state.configTab === "agents";
  $("config-tabs")
    .querySelectorAll("[data-tab]")
    .forEach((tab) => {
      const active = tab.dataset.tab === state.configTab;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    });
  $("config-add").textContent = onAgents ? "添加成员" : "添加 Provider";
  els.roster.hidden = !onAgents;
  els.providerList.hidden = onAgents;
  els.configStatus.hidden = !onAgents;

  els.roster.innerHTML = admin.agents
    .map((agent) => {
      const dotClass = !agent.enabled ? "off" : agent.mock ? "mock" : agent.ready ? "" : "offline";
      const status = !agent.enabled ? "已停用" : agent.mock ? "本地 mock" : agent.ready ? "已就绪" : "缺少 API Key";
      return `<button type="button" class="roster-item${agent.enabled ? "" : " disabled"}" data-agent-id="${escapeHtml(
        agent.id
      )}" title="${escapeHtml(agent.provider)} / ${escapeHtml(agent.model)} · ${status}，点击编辑">
        <span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(initialOf(agent.name))}</span>
        <span class="roster-main">
          <span class="roster-name">${escapeHtml(agent.name)}${
        agent.default_moderator ? '<span class="roster-tag">默认主持</span>' : ""
      }${agent.enabled ? "" : '<span class="roster-tag">已停用</span>'}</span>
          <span class="roster-model">${escapeHtml(modelLabel(agent.model))}</span>
        </span>
        <span class="status-dot ${dotClass}"></span>
      </button>`;
    })
    .join("");

  els.providerList.innerHTML = admin.providers
    .map((provider) => {
      const keyText = provider.type === "mock" ? "无需 Key" : provider.key_set ? "Key 已配置" : "缺少 Key";
      const dotClass = provider.type === "mock" ? "mock" : provider.key_set ? "" : "offline";
      return `<button type="button" class="provider-row" data-provider="${escapeHtml(provider.name)}" title="点击编辑">
        <span class="provider-main">
          <strong>${escapeHtml(provider.name)}</strong>
          <small>${escapeHtml(PROVIDER_TYPE_LABEL[provider.type] || provider.type)}${
        provider.base_url ? ` · ${escapeHtml(provider.base_url)}` : ""
      }</small>
        </span>
        <span class="provider-side">
          <span><span class="status-dot ${dotClass}"></span>${keyText}</span>
          <small>${provider.used_by.length ? `${provider.used_by.length} 位成员在用` : "没有成员在用"}</small>
        </span>
      </button>`;
    })
    .join("");
}

// 配置改动后：前台数据、管理列表、当前会话的顶栏都要跟着刷新
async function afterConfigChange(message) {
  await loadBootstrap();
  await loadAdmin();
  if (state.session) renderChatHeader();
  toast(message);
}

function showFormError(id, message) {
  const el = $(id);
  el.textContent = message || "";
  el.hidden = !message;
}

function openAgentForm(agentId) {
  const admin = state.admin;
  if (!admin) return;
  const existing = agentId ? admin.agents.find((agent) => agent.id === agentId) : null;
  // 新成员默认带上现有讨论者的提示词：大家共用同一套讨论规则，从空白写起反而容易漏
  const template = admin.agents.find((agent) => !agent.default_moderator) || admin.agents[0];
  const used = new Set(admin.agents.map((agent) => agent.color.toLowerCase()));
  const agent = existing || {
    name: "",
    color: AGENT_COLORS.find((color) => !used.has(color)) || AGENT_COLORS[0],
    provider: template ? template.provider : admin.providers[0].name,
    model: "",
    temperature: 0.7,
    max_tokens: null,
    description: "",
    system_prompt: template ? template.system_prompt : "",
    enabled: true,
    default_moderator: false,
  };
  state.editingAgentId = existing ? existing.id : null;
  $("agent-form-title").textContent = existing ? `编辑成员 · ${existing.name}` : "添加成员";
  $("agent-name").value = agent.name;
  $("agent-color").value = agent.color;
  $("agent-provider").innerHTML = admin.providers
    .map((provider) => `<option value="${escapeHtml(provider.name)}">${escapeHtml(provider.name)}</option>`)
    .join("");
  $("agent-provider").value = agent.provider;
  $("agent-model").value = agent.model;
  $("agent-temperature").value = agent.temperature;
  $("agent-max-tokens").value = agent.max_tokens || "";
  $("agent-description").value = agent.description;
  $("agent-prompt").value = agent.system_prompt;
  $("agent-enabled").checked = agent.enabled;
  $("agent-moderator").checked = agent.default_moderator;
  $("agent-delete").hidden = !existing;
  showFormError("agent-error", "");
  $("agent-edit-dialog").showModal();
  $("agent-name").focus();
}

async function submitAgentForm(event) {
  event.preventDefault();
  const name = $("agent-name").value.trim();
  const model = $("agent-model").value.trim();
  if (!name || !model) return showFormError("agent-error", "名称和模型不能为空");
  const existing = state.editingAgentId ? state.admin.agents.find((agent) => agent.id === state.editingAgentId) : null;
  const maxTokens = parseInt($("agent-max-tokens").value, 10);
  const temperature = parseFloat($("agent-temperature").value);
  const body = {
    name,
    // 界面不单独编辑角色：主持人由会话决定，其余都是讨论者；已有的值原样保留
    role: existing ? existing.role : "讨论者",
    description: $("agent-description").value.trim(),
    color: $("agent-color").value,
    provider: $("agent-provider").value,
    model,
    temperature: Number.isFinite(temperature) ? temperature : 0.7,
    max_tokens: Number.isFinite(maxTokens) ? maxTokens : null,
    system_prompt: $("agent-prompt").value,
    enabled: $("agent-enabled").checked,
    default_moderator: $("agent-moderator").checked,
  };
  const save = $("agent-save");
  save.disabled = true;
  try {
    await api(existing ? `/api/admin/agents/${encodeURIComponent(existing.id)}` : "/api/admin/agents", {
      method: existing ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    $("agent-edit-dialog").close();
    await afterConfigChange(existing ? `已保存「${name}」` : `已添加成员「${name}」`);
  } catch (error) {
    showFormError("agent-error", error.message);
  } finally {
    save.disabled = false;
  }
}

async function deleteEditingAgent() {
  const agent = state.admin.agents.find((item) => item.id === state.editingAgentId);
  if (!agent) return;
  const ok = await confirmDialog({
    title: `删除成员「${agent.name}」？`,
    text: "删除后不能再参与新的讨论；已有会话里 TA 说过的话会保留。",
    okText: "删除",
  });
  if (!ok) return;
  try {
    await api(`/api/admin/agents/${encodeURIComponent(agent.id)}`, { method: "DELETE" });
    $("agent-edit-dialog").close();
    await afterConfigChange(`已删除成员「${agent.name}」`);
  } catch (error) {
    showFormError("agent-error", error.message);
  }
}

function syncProviderFormType() {
  const isMock = $("provider-type").value === "mock";
  $("provider-url-field").hidden = isMock;
  $("provider-key-row").hidden = isMock;
}

function openProviderForm(name) {
  const existing = name ? state.admin.providers.find((provider) => provider.name === name) : null;
  const provider = existing || { name: "", type: "openai", base_url: "", timeout: 60, key_set: false, key_env: null };
  state.editingProvider = existing ? existing.name : null;
  $("provider-form-title").textContent = existing ? `编辑 Provider · ${existing.name}` : "添加 Provider";
  $("provider-name").value = provider.name;
  // 成员是按名称引用 provider 的，改名会让引用失效，所以建好之后不让改
  $("provider-name").disabled = Boolean(existing);
  $("provider-type").value = provider.type;
  $("provider-base-url").value = provider.base_url;
  $("provider-timeout").value = provider.timeout;
  $("provider-key").value = "";
  $("provider-key").placeholder = provider.key_set ? "已配置，留空则不修改" : "未配置";
  $("provider-key-help").textContent = provider.key_env
    ? `保存在 .env 的 ${provider.key_env} 里，不会显示在界面上。`
    : "会保存到项目的 .env 文件里，不会写进配置文件，也不会显示在界面上。";
  const firstUser = existing && state.admin.agents.find((agent) => agent.provider === existing.name);
  $("provider-test-model").value = firstUser ? firstUser.model : "";
  $("provider-test-field").hidden = !existing;
  const result = $("provider-test-result");
  result.className = "field-help";
  result.textContent = "用已保存的配置发一次最小请求；改了地址或 Key 请先保存再测。";
  $("provider-delete").hidden = !existing;
  showFormError("provider-error", "");
  syncProviderFormType();
  $("provider-edit-dialog").showModal();
  (existing ? $("provider-base-url") : $("provider-name")).focus();
}

async function submitProviderForm(event) {
  event.preventDefault();
  const existing = state.editingProvider;
  const name = existing || $("provider-name").value.trim();
  const type = $("provider-type").value;
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(name)) return showFormError("provider-error", "名称只能包含字母、数字、- 和 _");
  const timeout = parseFloat($("provider-timeout").value);
  const body = {
    type,
    base_url: type === "mock" ? "" : $("provider-base-url").value.trim(),
    timeout: Number.isFinite(timeout) ? timeout : 60,
  };
  const key = $("provider-key").value.trim();
  if (key && type !== "mock") body.api_key = key;
  if (!existing) body.name = name;
  const save = $("provider-save");
  save.disabled = true;
  try {
    await api(existing ? `/api/admin/providers/${encodeURIComponent(existing)}` : "/api/admin/providers", {
      method: existing ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    $("provider-edit-dialog").close();
    await afterConfigChange(existing ? `已保存 Provider「${name}」` : `已添加 Provider「${name}」`);
  } catch (error) {
    showFormError("provider-error", error.message);
  } finally {
    save.disabled = false;
  }
}

async function deleteEditingProvider() {
  const name = state.editingProvider;
  if (!name) return;
  const ok = await confirmDialog({
    title: `删除 Provider「${name}」？`,
    text: "只删除这条配置；.env 里对应的 Key 不会动。",
    okText: "删除",
  });
  if (!ok) return;
  try {
    await api(`/api/admin/providers/${encodeURIComponent(name)}`, { method: "DELETE" });
    $("provider-edit-dialog").close();
    await afterConfigChange(`已删除 Provider「${name}」`);
  } catch (error) {
    showFormError("provider-error", error.message);
  }
}

async function testEditingProvider() {
  const name = state.editingProvider;
  const model = $("provider-test-model").value.trim();
  const result = $("provider-test-result");
  if (!name) return;
  if (!model) {
    result.className = "field-help test-fail";
    result.textContent = "请先填写用来测试的模型名";
    return;
  }
  const button = $("provider-test-btn");
  button.disabled = true;
  result.className = "field-help";
  result.textContent = "正在测试…";
  try {
    const data = await api(`/api/admin/providers/${encodeURIComponent(name)}/test`, {
      method: "POST",
      body: JSON.stringify({ model }),
    });
    result.className = `field-help ${data.ok ? "test-ok" : "test-fail"}`;
    result.textContent = data.ok
      ? `连接正常，用时 ${data.latency_ms} ms。模型回复：${data.reply || "（空）"}`
      : `连接失败：${data.error}`;
  } catch (error) {
    result.className = "field-help test-fail";
    result.textContent = `测试没有发出去：${error.message}`;
  } finally {
    button.disabled = false;
  }
}

/* ---------- 主题 ---------- */

// 偏好有三种：light / dark / system。实际生效的主题写在 <html data-theme>，偏好写在 data-theme-pref。
// 首屏由 index.html 头部脚本先设置一次，这里负责切换、持久化、菜单状态和跨标签页同步。
const THEME_KEY = "brainstorm-theme";
const THEME_PREFS = ["light", "dark", "system"];
const THEME_COLOR = { light: "#f7f7fa", dark: "#131217" };
const systemLight = window.matchMedia("(prefers-color-scheme: light)");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function themePref() {
  const pref = document.documentElement.dataset.themePref;
  return THEME_PREFS.includes(pref) ? pref : "system";
}

function applyTheme(pref, { animate = false } = {}) {
  const root = document.documentElement;
  const theme = pref === "system" ? (systemLight.matches ? "light" : "dark") : pref;
  const commit = () => {
    root.dataset.theme = theme;
    root.dataset.themePref = pref;
    const meta = $("theme-color-meta");
    if (meta) meta.content = THEME_COLOR[theme];
    document
      .querySelectorAll("#theme-menu [data-theme-pref]")
      .forEach((item) => item.setAttribute("aria-checked", String(item.dataset.themePref === pref)));
  };
  const canAnimate =
    animate && root.dataset.theme !== theme && document.startViewTransition && !reducedMotion.matches && !document.hidden;
  if (!canAnimate) return commit();
  root.classList.add("theme-switching");
  const transition = document.startViewTransition(commit);
  const done = () => root.classList.remove("theme-switching");
  transition.finished.then(done, done);
}

function setThemeMenuOpen(open) {
  $("theme-menu").hidden = !open;
  $("theme-btn").setAttribute("aria-expanded", String(open));
}

function bindTheme() {
  const button = $("theme-btn");
  const menu = $("theme-menu");
  // 页面结构对不上（比如浏览器拿到了旧的 index.html）时只放弃主题功能，不要拖垮其余事件绑定
  if (!button || !menu) return;
  const wrap = button.closest(".theme-menu-wrap");
  applyTheme(themePref());

  button.addEventListener("click", () => {
    const open = menu.hidden;
    setThemeMenuOpen(open);
    if (open) (menu.querySelector('[aria-checked="true"]') || menu.querySelector("button")).focus();
  });

  menu.addEventListener("click", (event) => {
    const item = event.target.closest("[data-theme-pref]");
    if (!item) return;
    const pref = item.dataset.themePref;
    applyTheme(pref, { animate: true });
    try {
      localStorage.setItem(THEME_KEY, pref);
    } catch (error) {
      // 隐私模式等场景下存不了，本次页面内仍然生效
    }
    setThemeMenuOpen(false);
    button.focus();
  });

  menu.addEventListener("keydown", (event) => {
    const items = [...menu.querySelectorAll("button")];
    const index = items.indexOf(document.activeElement);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      items[(index + step + items.length) % items.length].focus();
    } else if (event.key === "Escape") {
      setThemeMenuOpen(false);
      button.focus();
    }
  });

  document.addEventListener("click", (event) => {
    if (!menu.hidden && !wrap.contains(event.target)) setThemeMenuOpen(false);
  });

  // 用 Tab 把焦点移出菜单时也要收起，否则菜单会一直悬在页面上
  wrap.addEventListener("focusout", (event) => {
    if (!menu.hidden && event.relatedTarget && !wrap.contains(event.relatedTarget)) setThemeMenuOpen(false);
  });

  // 偏好为“跟随系统”时，系统切换深浅色要立刻跟上
  systemLight.addEventListener("change", () => {
    if (themePref() === "system") applyTheme("system", { animate: true });
  });

  // 另一个标签页改了主题，这边同步
  window.addEventListener("storage", (event) => {
    if (event.key !== THEME_KEY) return;
    applyTheme(THEME_PREFS.includes(event.newValue) ? event.newValue : "system", { animate: true });
  });
}

/* ---------- 事件绑定 ---------- */

function bindEvents() {
  bindTheme();
  $("new-session-btn").onclick = openSessionDialog;
  $("empty-new-btn") && ($("empty-new-btn").onclick = openSessionDialog);

  els.sessionList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-session-id]");
    if (button) openSession(button.dataset.sessionId).catch((error) => toast(error.message));
  });

  els.timeline.addEventListener("click", (event) => {
    const toggle = event.target.closest(".bubble-toggle");
    if (toggle) {
      toggleBubble(toggle);
      return;
    }
    const sample = event.target.closest("[data-sample]");
    if (sample) {
      els.input.value = sample.dataset.sample;
      resizeInput();
      els.input.focus();
      return;
    }
    const generate = event.target.closest("[data-generate-report]");
    if (generate) {
      generateReport(generate.dataset.generateReport);
      return;
    }
    const card = event.target.closest("[data-report]");
    if (card) openReport(card.dataset.report);
  });

  // 成员按钮随顶栏重绘，用事件委托
  els.chatMeta.addEventListener("click", (event) => {
    if (event.target.closest("#members-btn")) setMembersPopOpen(els.membersPop.hidden);
  });

  els.membersPop.addEventListener("click", (event) => {
    const jump = event.target.closest("[data-jump]");
    if (jump) {
      closeMembersPop();
      jumpToAgent(jump.dataset.jump);
      return;
    }
    const row = event.target.closest("[data-invite]");
    if (!row || isCurrentStreaming() || !state.session) return;
    closeMembersPop();
    const name = row.dataset.invite;
    const value = els.input.value;
    const prefix = value && !/\s$/.test(value) ? " " : "";
    els.input.value = `${value}${prefix}@${name} `;
    els.input.focus();
    els.input.setSelectionRange(els.input.value.length, els.input.value.length);
    toast(`已插入 @${name}，发送后会优先邀请其发言`);
  });

  document.addEventListener("click", (event) => {
    if (els.membersPop.hidden) return;
    if (!els.membersPop.contains(event.target) && !event.target.closest("#members-btn")) closeMembersPop();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || els.membersPop.hidden) return;
    closeMembersPop();
    const button = $("members-btn");
    if (button) button.focus();
  });

  $("report-btn").onclick = () => {
    if (state.session) openReport(state.session.id);
  };

  $("report-close").onclick = () => els.reportDialog.close();

  els.reportRegenerate.onclick = () => {
    if (state.reportSessionId) regenerateReport(state.reportSessionId);
  };

  els.roster.addEventListener("click", (event) => {
    const button = event.target.closest("[data-agent-id]");
    if (button) openAgentForm(button.dataset.agentId);
  });

  els.providerList.addEventListener("click", (event) => {
    const row = event.target.closest("[data-provider]");
    if (row) openProviderForm(row.dataset.provider);
  });

  $("config-tabs").addEventListener("click", (event) => {
    const tab = event.target.closest("[data-tab]");
    if (!tab) return;
    state.configTab = tab.dataset.tab;
    renderAdmin();
  });

  $("config-add").onclick = () => (state.configTab === "agents" ? openAgentForm(null) : openProviderForm(null));
  $("agent-form").addEventListener("submit", submitAgentForm);
  $("agent-delete").onclick = deleteEditingAgent;
  $("provider-form").addEventListener("submit", submitProviderForm);
  $("provider-delete").onclick = deleteEditingProvider;
  $("provider-test-btn").onclick = testEditingProvider;
  $("provider-type").onchange = syncProviderFormType;

  $("config-foot").onclick = async () => {
    if (!state.bootstrap) return;
    closeSidebar();
    try {
      await loadAdmin();
      els.configDialog.showModal();
    } catch (error) {
      toast(error.message);
    }
  };

  $("menu-btn").onclick = () => els.app.classList.toggle("sidebar-open");
  els.scrim.onclick = closeSidebar;

  els.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });

  els.stopBtn.onclick = () => {
    const stream = currentStream();
    if (stream) stream.abort.abort();
  };

  els.input.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    if (!els.mentionPop.hidden) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        moveMention(event.key === "ArrowDown" ? 1 : -1);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        const active = els.mentionPop.querySelector(".mention-item.active");
        if (active) {
          event.preventDefault();
          insertMention(active.dataset.mention);
          return;
        }
      }
      if (event.key === "Escape") {
        event.preventDefault();
        hideMention();
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });

  els.input.addEventListener("click", updateMention);

  els.input.addEventListener("input", () => {
    resizeInput();
    updateMention();
  });

  $("delete-btn").onclick = async () => {
    if (!state.session) return;
    const ok = await confirmDialog({
      title: "删除这个会话？",
      text: `「${state.session.title}」的全部讨论记录和总结报告都会被删除，无法恢复。`,
      okText: "删除",
    });
    if (!ok) return;
    try {
      await api(`/api/sessions/${state.session.id}`, { method: "DELETE" });
      closeSessionView();
      await loadSessions();
      toast("会话已删除");
    } catch (error) {
      toast(error.message);
    }
  };

  // 新建会话弹窗
  els.modePicker.addEventListener("click", (event) => {
    const button = event.target.closest("[data-mode]");
    if (!button) return;
    state.draft.mode = button.dataset.mode;
    if (state.draft.mode === "moderator") {
      state.draft.selected.delete(state.draft.moderatorId);
    }
    renderDraftModes();
    renderAgentPicker();
  });

  els.moderatorSelect.addEventListener("change", () => {
    const previous = state.draft.moderatorId;
    state.draft.moderatorId = els.moderatorSelect.value;
    state.draft.selected.delete(state.draft.moderatorId);
    // 原主持人回到参与者列表时默认选中，和初始状态一致
    if (previous && previous !== state.draft.moderatorId) state.draft.selected.add(previous);
    renderAgentPicker();
  });

  $("pick-all").onclick = () => {
    pickableAgents().forEach((agent) => state.draft.selected.add(agent.id));
    renderAgentPicker();
  };

  $("pick-none").onclick = () => {
    state.draft.selected.clear();
    renderAgentPicker();
  };

  $("session-question-input").addEventListener("input", syncCreateButton);
  $("session-question-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      createSession();
    }
  });

  els.turnsSegmented.addEventListener("click", (event) => {
    const button = event.target.closest("[data-value]");
    if (!button) return;
    state.draft.maxPerAgent = Number(button.dataset.value);
    els.turnsSegmented.querySelectorAll("button").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
  });

  els.agentPicker.addEventListener("click", (event) => {
    const button = event.target.closest("[data-agent-id]");
    if (!button || button.disabled) return;
    const id = button.dataset.agentId;
    if (state.draft.selected.has(id)) state.draft.selected.delete(id);
    else state.draft.selected.add(id);
    renderAgentPicker();
  });

  $("session-form").addEventListener("submit", (event) => {
    event.preventDefault();
    createSession();
  });

  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = button.closest("dialog");
      if (dialog) dialog.close();
    });
  });

  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  // 输入框内 @ 提及
  els.mentionPop.addEventListener("mousedown", (event) => {
    const item = event.target.closest("[data-mention]");
    if (!item) return;
    event.preventDefault();
    insertMention(item.dataset.mention);
  });

  document.addEventListener("click", (event) => {
    if (!els.composer.contains(event.target)) hideMention();
  });
}

function closeSidebar() {
  els.app.classList.remove("sidebar-open");
}

function resizeInput() {
  els.input.style.height = "auto";
  els.input.style.height = `${Math.min(els.input.scrollHeight, 190)}px`;
}

/* ---------- @ 提及 ---------- */

function currentMentionQuery() {
  const value = els.input.value;
  const caret = els.input.selectionStart || 0;
  const before = value.slice(0, caret);
  const match = before.match(/@([^\s@]{0,12})$/);
  if (!match) return null;
  return { query: match[1], start: caret - match[0].length, end: caret };
}

function agentsForMention() {
  if (state.session) {
    const session = state.session;
    return session.agent_ids
      .filter((id) => session.mode !== "moderator" || id !== session.moderator_id)
      .map((id) => state.agents.get(id))
      .filter(Boolean);
  }
  return [...state.agents.values()];
}

function updateMention() {
  const query = currentMentionQuery();
  if (!query) {
    hideMention();
    return;
  }
  const candidates = agentsForMention().filter((agent) => agent.name.includes(query.query));
  if (!candidates.length) {
    hideMention();
    return;
  }
  const previous = els.mentionPop.querySelector(".mention-item.active");
  const keep = previous && candidates.some((agent) => agent.name === previous.dataset.mention);
  els.mentionPop.hidden = false;
  els.mentionPop.innerHTML = candidates
    .map((agent, index) => {
      const active = keep ? agent.name === previous.dataset.mention : index === 0;
      return `<button type="button" role="option" tabindex="-1" class="mention-item${
        active ? " active" : ""
      }" aria-selected="${active}" data-mention="${escapeHtml(agent.name)}">
        <span class="avatar" style="--c:${escapeHtml(agent.color)}">${escapeHtml(initialOf(agent.name))}</span>
        <span class="mention-name">${escapeHtml(agent.name)}</span>
        <small>${escapeHtml(modelLabel(agent.model))}</small>
      </button>`;
    })
    .join("");
}

function moveMention(step) {
  const items = [...els.mentionPop.querySelectorAll(".mention-item")];
  if (!items.length) return;
  const current = items.findIndex((item) => item.classList.contains("active"));
  const next = (current + step + items.length) % items.length;
  items.forEach((item, index) => {
    item.classList.toggle("active", index === next);
    item.setAttribute("aria-selected", String(index === next));
  });
  items[next].scrollIntoView({ block: "nearest" });
}

function hideMention() {
  els.mentionPop.hidden = true;
}

/* ---------- 确认弹窗 ---------- */

function confirmDialog({ title, text, okText = "确定" }) {
  const dialog = $("confirm-dialog");
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okText;
  dialog.returnValue = "";
  dialog.showModal();
  dialog.querySelector('button[value="cancel"]').focus();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
  });
}

function insertMention(name) {
  const query = currentMentionQuery();
  if (!query) return;
  const value = els.input.value;
  const next = `${value.slice(0, query.start)}@${name} ${value.slice(query.end)}`;
  els.input.value = next;
  const caret = query.start + name.length + 2;
  els.input.setSelectionRange(caret, caret);
  hideMention();
  els.input.focus();
}

init();
