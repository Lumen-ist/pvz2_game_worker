/* 花园事务台 · 本地控制台前端（无构建、无外网依赖） */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const icon = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

const STATUS = {
  available: { label: "可开始", full: "可开始探险", icon: "play", color: "#6ee0ad" },
  exploring: { label: "探险中", full: "探险中", icon: "hourglass", color: "#77c7ff" },
  completed: { label: "待领取", full: "探险完成 · 待领取", icon: "gift", color: "#ffd363" },
  exhausted: { label: "次数耗尽", full: "今日次数耗尽", icon: "hourglass", color: "#ffaa8d" },
  locked: { label: "未解锁", full: "尚未解锁", icon: "lock", color: "#a5b5b6" },
  unknown: { label: "待确认", full: "状态待确认", icon: "alert", color: "#c2a9ff" },
};

const STAT_DEFS = [
  { key: "all", label: "全部位置", en: "ALL SLOTS", icon: "grid", color: "#f3dfaa" },
  { key: "available", label: "可开始", en: "READY", icon: "play", color: "#64dfaa" },
  { key: "exploring", label: "探险中", en: "ON THE MOVE", icon: "hourglass", color: "#73c5ff" },
  { key: "completed", label: "探险完成", en: "TO CLAIM", icon: "gift", color: "#ffd166" },
  { key: "exhausted", label: "次数耗尽", en: "EMPTY TODAY", icon: "hourglass", color: "#ffad8e" },
  { key: "locked", label: "未解锁", en: "LOCKED", icon: "lock", color: "#a9bab9" },
];

const THEME = {
  sand: ["#efbc61", "#8f6534"], sea: ["#58d8cc", "#1e7b88"],
  desert: ["#f4ae60", "#934e38"], jade: ["#72d59b", "#287f70"],
  tech: ["#70bdff", "#335fb2"], violet: ["#b49aff", "#5e3c9c"],
  ocean: ["#52d6dd", "#1a7c96"], ice: ["#9ce5ff", "#3e8eb9"],
  sky: ["#8dd4ff", "#4385c3"], jungle: ["#a6d56e", "#46855d"],
  neon: ["#d397ff", "#7955c8"], lava: ["#ff9d6e", "#ad4c3e"],
  lime: ["#bfdc6f", "#5a9046"], brass: ["#edbd77", "#9b6f3d"],
  terracotta: ["#f3ab88", "#a75d4e"], sage: ["#98d4a9", "#3f8975"],
  abyss: ["#5ab6ff", "#2c5bad"], lunar: ["#c2c5ff", "#6164ae"],
};

let overview = null;
const selected = new Set();
let currentFilter = "all";
let currentWorld = "all";
let searchTerm = "";
let refreshing = false;
let online = null;
let trackedTaskId = null;
let finalizedTaskId = null;
let lastTaskView = null;
let worldSig = "";
let worldOptionsBuilt = false;
let plantPage = 1;
let plantPageSize = 6;
let plantPageCount = 1;
let plantPageDirection = null;
let plantFilterSig = "";
let plantResizeQueued = false;
let plantSwipe = null;
let suppressPlantClick = false;
let currentView = "coinfarm";
let adventureTab = "board";
let selectedRounds = 0;
let customRoundsActive = false;
const CF_MAX_ROUNDS = 500;
let loginChoice = null;
let loginSubmitBusy = false;
let updateChecking = false;
let timingDirty = false;
let timingBusy = false;

const dom = {
  worlds: $("#worlds"), stats: $("#stats"), filters: $("#statusFilters"),
  worldFilter: $("#worldFilter"), search: $("#searchInput"), empty: $("#emptyState"),
  listSummary: $("#filterSummary"), clearFilter: $("#btnClearFilter"),
  plantsPager: $("#plantsPager"), plantsPrev: $("#plantsPrev"), plantsNext: $("#plantsNext"), plantsPageNumbers: $("#plantsPageNumbers"),
  selectionList: $("#selectedList"), selectionCount: $("#selectionCount"),
  selectionHint: $("#selectionHint"), btnStart: $("#btnStart"), btnStartText: $("#btnStartText"),
  capacityText: $("#capacityText"), capacityDots: $("#capacityDots"), btnClearSelection: $("#btnClearSelection"),
  squadIdle: $("#squadIdle"), squadTotal: $("#squadTotal"), squadDots: $("#squadDots"),
  lastSync: $("#lastSyncText"), onlineDot: $("#onlineDot"), onlineText: $("#onlineText"),
  btnRefresh: $("#btnRefresh"), btnOpenGame: $("#btnOpenGame"), toastRoot: $("#toastRoot"),
  btnUpdate: $("#btnUpdate"), btnDiag: $("#btnDiag"), sideVersion: $("#sideVersion"),
  navActivityPulse: $("#navActivityPulse"),
  loginPicker: $("#loginPicker"), loginMethods: $("#loginPickerMethods"), loginHint: $("#loginPickerHint"),
  loginError: $("#loginPickerError"), loginConfirm: $("#loginPickerConfirm"), loginConfirmText: $("#loginPickerConfirmText"),
  loginCancel: $("#loginPickerCancel"), loginClose: $("#loginPickerClose"),
};

const cfDom = {
  view: $("#coinfarmView"), nav: $("#navCoinfarm"), navAdventure: $("#navAdventure"), crumb: $("#crumbCurrent"),
  heroState: $("#cfHeroState"), rounds: $("#cfRounds"), start: $("#cfStart"), startLabel: $("#cfStartLabel"),
  customRounds: $("#cfCustomRounds"), customRound: $("#cfCustomRound"),
  manualLineup: $("#cfManualLineup"), shutdownAfter: $("#cfShutdownAfter"),
  tapGap: $("#cfTapGap"), saveTiming: $("#cfSaveTiming"), trialTiming: $("#cfTrialTiming"), timingVerdict: $("#cfTimingVerdict"),
  stop: $("#cfStop"), balance: $("#cfBalance"), balanceNote: $("#cfBalanceNote"), topBalance: $("#coinTopBalance"),
  lastGain: $("#cfLastGain"), lastGainNote: $("#cfLastGainNote"), totalRounds: $("#cfTotalRounds"),
  lastRunNote: $("#cfLastRunNote"), history: $("#cfHistory"),
  badge: $("#cfTaskBadge"), summary: $("#cfTaskSummary"), bar: $("#cfProgressBar"), step: $("#cfTaskStep"),
  percent: $("#cfTaskPercent"), log: $("#cfEventLog"), cancel: $("#cfCancel"),
  eventCount: $("#cfEventCount"), openActivity: $("#cfOpenActivity"),
};

const claimDom = {
  badge: $("#claimBadge"), candidates: $("#claimCandidates"),
  button: $("#btnClaim"), label: $("#btnClaimText"),
};
const plannerDom = {
  status: $("#plannerStatus"), itemButton: $("#plannerItemButton"), itemText: $("#plannerItemButtonText"), count: $("#plannerCount"), priority: $("#plannerPriority"),
  fallback: $("#plannerFallback"), add: $("#plannerAdd"), recommend: $("#plannerRecommend"),
  autoShutdown: $("#plannerAutoShutdown"), preempt: $("#plannerPreempt"), resume: $("#plannerResume"),
  allowFallback: $("#plannerAllowFallback"), power: $("#plannerPower"), next: $("#plannerNext"),
  dataNote: $("#plannerDataNote"), applyNotice: $("#plannerApplyNotice"),
  steps: $("#plannerSteps"), runs: $("#plannerRuns"), scheduler: $("#plannerScheduler"),
  start: $("#plannerStart"), pause: $("#plannerPause"), resumePlan: $("#plannerResumePlan"), cancel: $("#plannerCancel"),
  modeToday: $("#plannerModeToday"), modeTemplate: $("#plannerModeTemplate"), modeNote: $("#plannerModeNote"),
  templateCount: $("#plannerTemplateCount"), templatePane: $("#plannerTemplatePane"),
  templateSelect: $("#plannerTemplateSelect"), templateName: $("#plannerTemplateName"), templateState: $("#plannerTemplateState"),
  templateNew: $("#plannerTemplateNew"), templateCopy: $("#plannerTemplateCopy"), templateDelete: $("#plannerTemplateDelete"),
  templateSave: $("#plannerTemplateSave"), templateSaveAs: $("#plannerTemplateSaveAs"), templateDiscard: $("#plannerTemplateDiscard"),
  templateApplyStart: $("#plannerTemplateApplyStart"), templateApplyDraft: $("#plannerTemplateApplyDraft"),
  picker: $("#plannerPicker"), pickerClose: $("#plannerPickerClose"), pickerSearch: $("#plannerPickerSearch"),
  pickerFilters: $("#plannerPickerFilters"), pickerSummary: $("#plannerPickerSummary"), pickerGrid: $("#plannerPickerGrid"),
  pickerEmpty: $("#plannerPickerEmpty"), pickerPageInfo: $("#plannerPickerPageInfo"), pickerPages: $("#plannerPickerPages"),
  pickerPrev: $("#plannerPickerPrev"), pickerNext: $("#plannerPickerNext"), pickerDone: $("#plannerPickerDone"),
  pickerContext: $("#plannerPickerContext"),
};
let plannerItemsSignature = "";
let plannerMode = "today";
let plannerSelectedItemId = null;
let plannerTemplateDraft = null;
let plannerTemplateDirty = false;
let plannerTemplateDeleteArmed = false;
let plannerTemplatesRenderedKey = "";
let plannerApplyNotice = "";
const PLANNER_PAGE_SIZE = 8;
const plannerPicker = { page: 1, status: "all", query: "" };
const plannerTemplateDefaults = () => ({ auto_shutdown: true, preempt_coinfarm: true, resume_interrupted: true, allow_fallback: true });
const plannerTemplateCopyOf = (x) => JSON.parse(JSON.stringify(x));
const signinDom = {
  view: $("#signinView"), state: $("#signinState"), title: $("#signinTitle"), hint: $("#signinHint"),
  button: $("#btnSignin"), buttonText: $("#btnSigninText"), history: $("#signinHistoryList"), date: $("#dailyDate"),
};
const friendLikeDom = {
  view: $("#friendLikeView"), state: $("#friendLikeState"), title: $("#friendLikeTitle"), hint: $("#friendLikeHint"),
  button: $("#btnFriendLike"), buttonText: $("#btnFriendLikeText"), history: $("#friendLikeHistoryList"), seal: $("#friendLikeSeal"),
};
const dailyDom = { view: $("#dailyView") };
const courtyardDom = {
  view: $("#courtyardView"), state: $("#courtyardState"), hint: $("#courtyardHint"),
  play: $("#courtyardPlay"), create: $("#courtyardCreate"),
  playDelta: $("#courtyardPlayDelta"), createDelta: $("#courtyardCreateDelta"),
  button: $("#btnCourtyard"), buttonText: $("#btnCourtyardText"), history: $("#courtyardHistoryList"),
};
const activityDom = {
  view: $("#activityView"), list: $("#activityTaskList"), listCount: $("#activityTaskListCount"),
  totalTasks: $("#activityTotalTasks"), runningTasks: $("#activityRunningTasks"), filters: $("#activityFeatureFilters"),
  reload: $("#activityReload"), empty: $("#activityEmpty"), body: $("#activityDetailBody"),
  title: $("#activityTaskTitle"), kicker: $("#activityTaskKicker"), id: $("#activityTaskId"),
  badge: $("#activityTaskBadge"), error: $("#activityTaskError"), stats: $("#activityTaskStats"),
  log: $("#activityLog"), logCount: $("#activityLogCount"), logEmpty: $("#activityLogEmpty"),
  search: $("#activityLogSearch"), onlyProblems: $("#activityOnlyProblems"), copyLog: $("#activityCopyLog"),
  followLatest: $("#activityFollowLatest"), cancel: $("#activityCancelTask"),
};
let adventureTabBoard = null;
let adventureTabPlanner = null;
let activityTasks = [];
let activityTaskId = null;
let activityDetail = null;
let activityTasksLoading = false;
let activityDetailLoading = false;
let activityFeature = "all";
let activityLogQuery = "";
let activityOnlyProblems = false;
let activityAutoFollow = true;
let activityPollTick = 0;
let activityListSignature = "";
let activityLastActiveId = null;
let pendingActivityTaskId = null;
const ACTIVITY_LEVELS = {
  info: ["记录", "is-info"], success: ["完成", "is-success"],
  warning: ["注意", "is-warning"], warn: ["注意", "is-warning"],
  error: ["错误", "is-error"], critical: ["严重", "is-error"],
};

function toast(message, type = "info") {
  const el = document.createElement("div");
  el.className = `toast is-${type}`;
  const iconName = type === "error" ? "alert" : type === "success" ? "check" : "spark";
  el.innerHTML = `${icon(iconName)}<div>${esc(message)}</div>`;
  dom.toastRoot.appendChild(el);
  setTimeout(() => { el.classList.add("is-leaving"); setTimeout(() => el.remove(), 240); }, type === "error" ? 5200 : 3600);
}

function setOnline(value) {
  if (value === online) return;
  online = value;
  dom.onlineDot.classList.toggle("is-offline", !value);
  dom.onlineText.textContent = value ? "本地服务在线" : "本地服务离线";
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch (err) {
    setOnline(false);
    throw new Error("无法连接本地服务，请确认 run_web.bat 的窗口仍在运行。");
  }
  let data;
  try { data = await response.json(); } catch (err) { throw new Error(`本地服务返回了无法解析的内容（HTTP ${response.status}）`); }
  if (!response.ok || data.ok === false) throw new Error(data.error || `请求失败（HTTP ${response.status}）`);
  setOnline(true);
  return data;
}

function formatTime(iso, withSeconds = false) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const p = (n) => String(n).padStart(2, "0");
  const base = `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  return withSeconds ? `${base}:${p(d.getSeconds())}` : base;
}
function timeOnly(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}
function formatDuration(seconds, raw) {
  if (!seconds) return "时长待补";
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`;
  return raw || `${Math.round(seconds / 60)} 分钟`;
}
const pad2 = (n) => String(n).padStart(2, "0");

function itemIcon(item, cls = "") {
  if (item.icon_url) return `<img src="${esc(item.icon_url)}" alt="${esc(item.title)} 的奖励碎片图标" loading="lazy" class="${cls}">`;
  return `<div class="plant-art is-placeholder ${cls}" aria-label="图标待补充"><span class="placeholder-mark"><strong>?</strong><small>待补图</small></span></div>`;
}

function cardIcon(item) {
  if (item.icon_url) return `<div class="plant-art"><img src="${esc(item.icon_url)}" alt="${esc(item.title)} 的奖励碎片图标" loading="lazy"></div>`;
  return `<div class="plant-art is-placeholder"><span class="placeholder-mark"><strong>?</strong><small>序号占位</small></span></div>`;
}

function statusInfo(status) {
  return STATUS[status] || { label: status, full: status, icon: "alert", color: "#c2a9ff" };
}

function renderHeader() {
  const adv = overview.adventure;
  const s = adv.summary;
  dom.squadIdle.textContent = adv.idle_squads;
  dom.squadTotal.textContent = adv.total_squads;
  dom.squadDots.innerHTML = Array.from({ length: adv.total_squads }, (_, i) => `<i class="${i < adv.idle_squads ? "is-full" : ""}"></i>`).join("");
  const sync = adv.last_sync || {};
  dom.lastSync.textContent = formatTime(sync.at);
  dom.lastSync.title = sync.at ? `${sync.at} · ${sync.source || ""}` : "尚未同步";
  const busy = Boolean(overview.active_task);
  const openActive = busy && overview.active_task.feature === "game" && overview.active_task.action === "open_game";
  dom.btnRefresh.disabled = busy;
  dom.btnOpenGame.disabled = busy;
  dom.btnOpenGame.classList.toggle("is-busy", openActive);
  dom.btnOpenGame.setAttribute("aria-busy", openActive ? "true" : "false");
  dom.btnOpenGame.title = openActive ? "正在启动或接管游戏，进度会实时写入执行流水" : "先选择登录方式，再启动或接管游戏到稳定主界面";
  const openLabel = dom.btnOpenGame.querySelector("span");
  if (openLabel) openLabel.textContent = openActive ? (overview.active_task.status === "cancel_requested" ? "正在收尾…" : "接管中…") : "启动 / 接管游戏";
  dom.btnRefresh.title = busy ? "当前有任务在执行，完成后再同步" : "逐页扫描 9 个页签并更新 40 项真实状态（只读，不点开始）";
  if (dom.navActivityPulse) {
    dom.navActivityPulse.hidden = !busy;
    dom.navActivityPulse.title = busy ? `正在执行：${taskTitle(overview.active_task)}` : "";
  }
}

function renderUpdateButton() {
  if (!dom.btnUpdate) return;
  const u = (overview && overview.update) || {};
  const label = dom.btnUpdate.querySelector("span");
  if (dom.sideVersion) dom.sideVersion.textContent = `v${overview.version || u.current_version || ""}`;
  dom.btnUpdate.disabled = updateChecking;
  dom.btnUpdate.classList.toggle("is-busy", updateChecking || Boolean(u.restart_required));
  if (updateChecking) {
    if (label) label.textContent = "检查中…";
    dom.btnUpdate.title = "正在查询更新清单";
  } else if (u.restart_required) {
    if (label) label.textContent = `重启更新 v${u.downloaded_version || u.latest_version || ""}`;
    dom.btnUpdate.title = `新版本 v${u.downloaded_version || u.latest_version} 已下载并通过校验；点击安装并重启本地服务`;
  } else if (u.error) {
    if (label) label.textContent = "更新检查失败";
    dom.btnUpdate.title = `${u.error}（点击重试）`;
  } else if (u.latest_version && u.latest_version === overview.version) {
    if (label) label.textContent = `v${overview.version} · 最新`;
    dom.btnUpdate.title = "当前已是最新版本";
  } else {
    if (label) label.textContent = "检查更新";
    dom.btnUpdate.title = "检查 GitHub 最新版本；下载校验后在重启时生效";
  }
}

async function waitForUpdatedServer(oldVersion) {
  for (let i = 0; i < 40; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1200));
    try {
      const r = await fetch("/api/health", { cache: "no-store" });
      if (r.ok) { const h = await r.json(); if (h.version && h.version !== oldVersion) { location.reload(); return; } }
    } catch (err) { /* 服务正在重启 */ }
  }
  toast("本地服务已请求重启，请稍后手动刷新页面。", "info");
}

async function checkForUpdates() {
  if (updateChecking) return;
  let u = (overview && overview.update) || {};
  if (u.restart_required) {
    if (!window.confirm(`新版本 v${u.downloaded_version || u.latest_version} 已下载并通过校验。\n现在安装并重启本地控制台吗？请确保没有正在执行的任务。`)) return;
    const oldVersion = overview.version;
    try {
      const res = await api("/api/update/install-restart", { method: "POST", body: "{}" });
      toast(res.message || "正在重启更新…", "success");
      await waitForUpdatedServer(oldVersion);
    } catch (err) { toast(err.message, "error"); await refreshData(true); }
    return;
  }
  updateChecking = true; renderUpdateButton();
  try {
    u = await api("/api/update/check", { method: "POST", body: "{}" });
    if (u.restart_required) {
      toast(`新版本 v${u.downloaded_version || u.latest_version} 已下载，点击“重启更新”后生效。`, "success");
    } else if (u.update_available) {
      toast(`发现 v${u.latest_version}，但下载尚未完成：${u.error || "请稍后重试"}`, "error");
    } else if (u.error) {
      toast(u.error, "error");
    } else {
      toast(`当前 v${u.current_version} 已是最新版本。`, "success");
    }
  } catch (err) { toast(err.message, "error"); }
  finally { updateChecking = false; await refreshData(true); }
}

async function exportDiagnostics() {
  const note = window.prompt("导出诊断日志（默认只含文字日志，不含截图）\n可以简单描述遇到的问题，留空也可以：", "");
  if (note === null) return;
  const includeShots = window.confirm("是否包含最近12张失败现场截图？\n截图可能包含游戏昵称，确认后再发送给开发者。\n\n确定=包含截图    取消=只导出文字日志");
  dom.btnDiag.disabled = true;
  try {
    const data = await api("/api/diagnostics/export", {
      method: "POST", body: JSON.stringify({ note, include_shots: includeShots }),
    });
    const a = document.createElement("a");
    a.href = data.download_url;
    a.download = data.filename;
    document.body.appendChild(a); a.click(); a.remove();
    toast(`诊断包已导出：${data.filename}（${Math.max(1, Math.round(data.size / 1024))} KB）`, "success");
  } catch (err) { toast(err.message, "error"); }
  finally { dom.btnDiag.disabled = false; }
}

/* ───────────── 启动前选择登录方式 ───────────── */
function loginMethodList() {
  const env = overview && overview.environment || {};
  return Array.isArray(env.login_methods) ? env.login_methods : [];
}

function selectedLoginMethod() {
  return loginMethodList().find((m) => m.id === loginChoice) || null;
}

function renderLoginPicker() {
  if (!overview || !dom.loginPicker || dom.loginPicker.hidden) return;
  const env = overview.environment || {};
  const methods = loginMethodList();
  if (!methods.some((m) => m.id === loginChoice && m.available)) {
    const preferred = methods.find((m) => m.id === env.login_mode && m.available)
      || methods.find((m) => m.recommended && m.available)
      || methods.find((m) => m.available);
    loginChoice = preferred ? preferred.id : null;
  }
  dom.loginMethods.innerHTML = methods.length ? methods.map((m) => {
    const chosen = m.id === loginChoice;
    const iconName = m.id === "official" ? "shield" : "gamepad";
    return `<button type="button" class="login-method ${chosen ? "is-selected" : ""}" role="radio" aria-checked="${chosen}" data-login-method="${esc(m.id)}" ${m.available ? "" : "disabled"}>
      <span class="login-method-radio" aria-hidden="true"></span>
      <span class="login-method-icon" aria-hidden="true">${icon(iconName)}</span>
      <span class="login-method-copy">
        <span class="login-method-title"><strong>${esc(m.label)}</strong>${m.recommended ? `<em class="login-badge is-recommended">默认</em>` : ""}<em class="login-badge ${m.verified ? "is-verified" : "is-unverified"}">${m.verified ? "已实机验证" : "未完成全链路验证"}</em></span>
        <span class="login-method-desc">${esc(m.note || "")}</span>
        ${m.available ? "" : `<span class="login-method-missing">暂不可用：${esc(m.unavailable_reason || "缺少配置")}</span>`}
      </span>
      <span class="login-method-check" aria-hidden="true">${icon("check")}</span>
    </button>`;
  }).join("") : `<p class="login-picker-empty">${icon("alert")}<span>本地服务没有返回可用的登录方式，请重启服务后刷新页面。</span></p>`;
  const chosen = selectedLoginMethod();
  const busy = !!overview.active_task || loginSubmitBusy;
  dom.loginConfirm.disabled = busy || !chosen || !chosen.available;
  dom.loginConfirmText.textContent = loginSubmitBusy
    ? "正在提交…"
    : chosen && chosen.available ? `用${chosen.label}启动游戏` : "请选择登录方式";
  dom.loginCancel.disabled = loginSubmitBusy;
  dom.loginClose.disabled = loginSubmitBusy;
  dom.loginError.textContent = env.login_error || "";
  dom.loginError.hidden = !env.login_error;
  let hint = "";
  let warn = false;
  if (!methods.length) {
    hint = "没有可显示的登录方式。";
    warn = true;
  } else if (!chosen) {
    hint = "当前没有可用的登录方式，请检查 config.json 的 coords 与 templates。";
    warn = true;
  } else if (!chosen.verified) {
    hint = `注意：${chosen.label}尚未完成全链路验证；后续授权、实名认证等页面可能需要你在 MuMu 中手动完成。程序不会代填或绕过。`;
    warn = true;
  } else {
    hint = `${chosen.label}已在当前版本实机验证：登录页将只点击这个按钮。`;
  }
  dom.loginHint.textContent = hint;
  dom.loginHint.className = `login-picker-hint ${warn ? "is-warn" : ""}`;
}

function openLoginPicker() {
  if (!overview || !dom.loginPicker) return;
  if (overview.active_task) {
    toast("当前已有任务在执行，请完成后再启动游戏。", "info");
    return;
  }
  if (!loginMethodList().length) {
    toast("本地服务尚未提供登录方式列表，请重启服务并刷新页面。", "error");
    return;
  }
  loginChoice = null;
  loginSubmitBusy = false;
  dom.loginPicker.hidden = false;
  document.body.classList.add("login-picker-open");
  renderLoginPicker();
  const target = dom.loginMethods.querySelector(".login-method.is-selected:not(:disabled)")
    || dom.loginMethods.querySelector(".login-method:not(:disabled)");
  if (target) target.focus();
}

function closeLoginPicker(restoreFocus = true) {
  if (!dom.loginPicker || dom.loginPicker.hidden) return;
  dom.loginPicker.hidden = true;
  document.body.classList.remove("login-picker-open");
  try { sessionStorage.setItem("pvz-login-prompt-dismissed", "1"); } catch (err) { /* 无本地存储也能用 */ }
  if (restoreFocus) dom.btnOpenGame.focus();
}

async function confirmLoginPicker() {
  if (!overview || overview.active_task || loginSubmitBusy) return;
  const method = selectedLoginMethod();
  if (!method || !method.available) return;
  loginSubmitBusy = true;
  renderLoginPicker();
  try {
    // 先保存本次服务运行期间的默认方式，让后续自动任务需要启动游戏时也沿用；
    // 不会写回 config.json，下次启动服务仍会重新询问并默认官方登录。
    await api("/api/system/login-mode", { method: "POST", body: JSON.stringify({ login_mode: method.id }) });
    await api("/api/system/open-game", { method: "POST", body: JSON.stringify({ login_mode: method.id }) });
    loginSubmitBusy = false;
    closeLoginPicker(false);
    trackedTaskId = null;
    finalizedTaskId = null;
    toast(`已按【${method.label}】提交启动 / 接管游戏：只点击这个登录按钮，进度见执行流水。`, "success");
    await refreshData(false);
  } catch (err) {
    loginSubmitBusy = false;
    toast(err.message, "error");
    await refreshData(true);
    if (!dom.loginPicker.hidden) renderLoginPicker();
  }
}

function renderStats() {
  const adv = overview.adventure;
  const s = adv.summary;
  dom.stats.innerHTML = STAT_DEFS.map((def) => {
    const value = def.key === "all" ? s.total : (s[def.key] || 0);
    return `<button class="stat-card ${currentFilter === def.key ? "is-active" : ""}" type="button" style="--accent:${def.color}" data-stat="${def.key}" aria-pressed="${currentFilter === def.key}">
      <span class="stat-icon">${icon(def.icon)}</span>
      <span class="stat-copy"><span class="stat-value">${value}</span><span class="stat-label">${def.label}</span><span class="stat-en">${def.en}</span></span>
    </button>`;
  }).join("");
}

function filterDefs() {
  const s = overview.adventure.summary;
  const defs = [
    { key: "all", label: "全部" }, { key: "available", label: "可开始" },
    { key: "exploring", label: "探险中" }, { key: "completed", label: "待领取" },
    { key: "exhausted", label: "耗尽" }, { key: "locked", label: "未解锁" },
  ];
  if (s.unknown) defs.push({ key: "unknown", label: "待确认" });
  return defs;
}

function renderFilters() {
  const s = overview.adventure.summary;
  dom.filters.innerHTML = filterDefs().map((def) => {
    const count = def.key === "all" ? s.total : (s[def.key] || 0);
    return `<button class="filter-pill ${currentFilter === def.key ? "is-active" : ""}" type="button" data-filter="${def.key}" aria-pressed="${currentFilter === def.key}">${def.label}<span class="pill-count">${count}</span></button>`;
  }).join("");
}

function buildWorldOptions() {
  if (worldOptionsBuilt) return;
  dom.worldFilter.innerHTML = `<option value="all">全部世界</option>` + overview.adventure.worlds.map((w) => `<option value="${w.id}">${esc(w.name)} · ${w.items.length}项</option>`).join("");
  worldOptionsBuilt = true;
}

function cardAttempts(item, meta) {
  const s = item.status;
  const n = item.remaining_attempts;
  if (s === "available") return n === null ? "次数待同步" : `剩余 <b>${n}</b> 次`;
  if (s === "exploring") return n === null ? "探险进行中" : `剩余 <b>${n}</b> 次 · 进行中`;
  if (s === "completed") return n === null ? "奖励等待领取" : `剩余 <b>${n}</b> 次 · 待领取`;
  if (s === "exhausted") return "今日次数耗尽";
  if (s === "locked") return "尚未解锁";
  return "状态待确认";
}

function renderCard(item) {
  const info = statusInfo(item.status);
  const chosen = selected.has(item.id);
  const avail = item.selectable;
  const title = item.confirmed_title ? `${esc(item.world_name)}<span class="stage-sep">·</span>${esc(item.stage)}` : `${esc(item.title)}`;
  let name = item.name_confirmed && item.name ? item.name : `植物 #${pad2(item.ordinal)}`;
  let meta = "";
  if (item.duration_seconds) meta += `<span class="meta-pill">${icon("clock")}${esc(formatDuration(item.duration_seconds, item.duration))}</span>`;
  meta += `<span class="meta-pill is-num">${icon("hourglass")}${cardAttempts(item, meta)}</span>`;
  let note = "";
  if (item.status === "locked") note = item.requirement || "尚未解锁";
  else if (item.status === "completed") note = "奖励可领取";
  else if (item.status === "exhausted") note = item.note || "今日次数已用完";
  else if (item.status === "unknown") note = "请先同步状态";
  let buttonLabel = chosen ? `${icon("check")}已选择` : "选择";
  if (!avail) buttonLabel = item.status === "completed" ? "待领取" : item.status === "unknown" ? "待确认" : item.status === "locked" ? "未解锁" : "不可选";
  return `<article class="plant-card status-${item.status} ${avail ? "selectable" : "is-unavailable"} ${chosen ? "is-selected" : ""}" data-card-id="${item.id}" style="--wc:${colorForTheme(item.world_theme, 0)};--mc:${info.color};--mc2:${info.color}">
    <div class="card-top">
      ${cardIcon(item)}
      <div class="card-heading">
        <h3>${esc(name)}</h3>
        <span class="status-chip status-${item.status}">${icon(info.icon)}${esc(info.label)}</span>
      </div>
    </div>
    <div class="plant-title ${item.confirmed_title ? "" : "is-placeholder-title"}" title="${esc(item.title)}">${title}</div>
    <div class="card-meta">${meta}</div>
    <div class="card-bottom ${note ? "" : "is-action-only"}">
      ${note ? `<span class="lock-note" title="${esc(note)}">${esc(note)}</span>` : ""}
      <button class="select-btn" type="button" data-select-id="${item.id}" ${avail ? "" : "disabled"} aria-pressed="${chosen}" aria-label="${avail ? (chosen ? `取消选择 ${name} ${item.title}` : `选择 ${name} ${item.title}`) : `${name} ${info.label}`}">${buttonLabel}</button>
    </div>
  </article>`;
}

function colorForTheme(theme, idx = 0) {
  const pair = THEME[theme] || ["#8bd9af", "#357460"];
  return pair[idx] || pair[0];
}

function filteredItems() {
  return overview.adventure.items.filter((item) => {
    if (currentFilter !== "all" && item.status !== currentFilter) return false;
    if (currentWorld !== "all" && item.world_id !== currentWorld) return false;
    if (searchTerm) {
      const hay = `${item.ordinal} ${pad2(item.ordinal)} #${pad2(item.ordinal)} ${item.title} ${item.world_name} ${item.id} ${item.name || ""} ${item.tab_label}`.toLowerCase();
      if (!hay.includes(searchTerm)) return false;
    }
    return true;
  });
}

function measurePlantPageSize() {
  const el = dom.worlds;
  if (!el || !el.clientWidth || !el.clientHeight) return 0;
  const style = getComputedStyle(el);
  const colGap = parseFloat(style.columnGap) || 8;
  const rowGap = parseFloat(style.rowGap) || 8;
  let cols = (style.gridTemplateColumns || "").trim().split(/\s+/).filter((x) => x && x !== "none").length;
  if (!cols) cols = Math.max(1, Math.floor((el.clientWidth + colGap) / (205 + colGap)));
  const sample = el.querySelector(".plant-card");
  if (!sample) return 0;
  const rowHeight = sample.getBoundingClientRect().height;
  if (!rowHeight) return 0;
  const rows = Math.max(1, Math.floor((el.clientHeight + rowGap) / (rowHeight + rowGap)));
  return Math.max(1, Math.min(24, cols * rows));
}

function goPlantsPage(target) {
  const next = Math.max(1, Math.min(plantPageCount, Number(target) || 1));
  if (next === plantPage) return;
  plantPageDirection = next > plantPage ? "next" : "prev";
  plantPage = next;
  renderWorlds(true);
}

function schedulePlantFit() {
  if (plantResizeQueued || !overview || currentView !== "adventure" || adventureTab !== "board") return;
  plantResizeQueued = true;
  requestAnimationFrame(() => {
    plantResizeQueued = false;
    if (!overview || currentView !== "adventure" || adventureTab !== "board") return;
    const fit = measurePlantPageSize();
    if (fit > 0 && fit !== plantPageSize) {
      plantPageSize = fit;
      worldSig = "";
      renderWorlds(true);
    }
  });
}

function renderWorlds(force = false) {
  if (!overview) return;
  const adv = overview.adventure;
  const filterSig = JSON.stringify([currentFilter, currentWorld, searchTerm]);
  if (filterSig !== plantFilterSig) {
    plantFilterSig = filterSig;
    plantPage = 1;
    plantPageDirection = null;
    worldSig = "";
  }
  const sig = JSON.stringify([
    currentFilter, currentWorld, searchTerm, plantPage, plantPageSize, [...selected].sort(),
    adv.items.map((i) => [i.id, i.status, i.remaining_attempts, i.icon_url, i.title, i.name])
  ]);
  if (!force && sig === worldSig) return;
  worldSig = sig;
  const shown = filteredItems();
  plantPageCount = Math.max(1, Math.ceil(shown.length / plantPageSize));
  plantPage = Math.max(1, Math.min(plantPageCount, plantPage));
  const start = (plantPage - 1) * plantPageSize;
  const pageItems = shown.slice(start, start + plantPageSize);
  dom.worlds.innerHTML = pageItems.map(renderCard).join("");
  dom.empty.hidden = shown.length > 0;
  const filteredActive = currentFilter !== "all" || currentWorld !== "all" || Boolean(searchTerm);
  dom.clearFilter.hidden = !filteredActive;
  let summary = `共 <b>${shown.length}</b> 项`;
  if (currentFilter !== "all") summary += ` · ${statusInfo(currentFilter).label}`;
  if (currentWorld !== "all") {
    const w = adv.worlds.find((x) => x.id === currentWorld);
    if (w) summary += ` · ${esc(w.name)}`;
  }
  if (searchTerm) summary += ` · “${esc(searchTerm)}”`;
  dom.listSummary.innerHTML = summary;
  dom.plantsPager.hidden = shown.length === 0 || plantPageCount <= 1;
  if (!dom.plantsPager.hidden) {
    dom.plantsPrev.disabled = plantPage <= 1;
    dom.plantsNext.disabled = plantPage >= plantPageCount;
    const pages = new Set([1, plantPageCount]);
    for (let p = Math.max(1, plantPage - 1); p <= Math.min(plantPageCount, plantPage + 1); p++) pages.add(p);
    if (plantPageCount <= 7) for (let p = 1; p <= plantPageCount; p++) pages.add(p);
    const ordered = [...pages].sort((a, b) => a - b);
    let previous = 0;
    dom.plantsPageNumbers.innerHTML = ordered.map((p) => {
      const gap = previous && p - previous > 1 ? `<span class="plants-page-gap" aria-hidden="true">…</span>` : "";
      previous = p;
      return `${gap}<button class="plants-page-btn ${plantPage === p ? "is-active" : ""}" type="button" data-plant-page="${p}" aria-label="第 ${p} 页" aria-current="${plantPage === p ? "page" : "false"}">${p}</button>`;
    }).join("");
  }
  if (pageItems.length && currentView === "adventure" && adventureTab === "board") {
    const fit = measurePlantPageSize();
    if (fit > 0 && fit !== plantPageSize) {
      plantPageSize = fit;
      worldSig = "";
      renderWorlds(true);
      return;
    }
  }
  dom.worlds.classList.remove("slide-next", "slide-prev");
  if (plantPageDirection) {
    void dom.worlds.offsetWidth;
    dom.worlds.classList.add(`slide-${plantPageDirection}`);
  }
  plantPageDirection = null;
}

function renderSelection() {
  const adv = overview.adventure;
  const byId = new Map(adv.items.map((x) => [x.id, x]));
  const chosen = [...selected].map((id) => byId.get(id)).filter(Boolean).sort((a, b) => a.ordinal - b.ordinal);
  const busy = Boolean(overview.active_task);
  dom.selectionCount.textContent = `${chosen.length} 项`;
  dom.capacityText.textContent = `${chosen.length} / ${adv.idle_squads}`;
  dom.capacityDots.innerHTML = Array.from({ length: adv.total_squads }, (_, i) => `<i class="${i < chosen.length ? "is-used" : ""}"></i>`).join("");
  if (!chosen.length) {
    dom.selectionList.innerHTML = `<div class="selected-empty">${icon("sprout")}<strong>未选择</strong></div>`;
  } else {
    dom.selectionList.innerHTML = chosen.map((it) => `<div class="selected-row">
      ${it.icon_url ? `<img src="${esc(it.icon_url)}" alt="">` : `<div class="mini-placeholder">?</div>`}
      <div class="selected-copy"><strong>植物 #${pad2(it.ordinal)} · ${esc(it.confirmed_title ? it.world_name + " " + it.stage : it.title)}</strong><small>剩余 ${it.remaining_attempts ?? "—"} 次 · ${esc(formatDuration(it.duration_seconds, it.duration))}</small></div>
      <button class="remove-pick" type="button" data-remove-id="${it.id}" aria-label="移除植物 #${pad2(it.ordinal)}" ${busy ? "disabled" : ""}>${icon("x")}</button>
    </div>`).join("");
  }
  let hint = "";
  let hintClass = "";
  if (busy) { hint = "任务执行中"; }
  else if (chosen.length > adv.idle_squads) { hint = `超出空闲小队 ${chosen.length - adv.idle_squads} 项`; hintClass = "is-warning"; }
  else if (adv.idle_squads === 0) { hint = "暂无空闲小队"; hintClass = "is-warning"; }
  dom.selectionHint.textContent = hint;
  dom.selectionHint.className = `selection-hint ${hintClass}`;
  const valid = !busy && chosen.length > 0 && chosen.length <= adv.idle_squads;
  dom.btnStart.disabled = !valid;
  dom.btnStartText.textContent = busy ? "任务进行中…" : chosen.length ? `开始所选探险（${chosen.length}）` : "开始所选探险";
  dom.btnClearSelection.hidden = chosen.length === 0;
  dom.btnClearSelection.disabled = busy;
}

function taskTitle(t) {
  const names = { adventure: "植物探险", game: "设备与游戏", coinfarm: "金币工坊", signin: "每日签到", friend_like: "好友点赞", courtyard: "创意庭院签到" };
  const actions = t.feature === "signin"
    ? { run: "自适应月历签到" }
    : t.feature === "friend_like" ? { run: "好友一键点赞并回主页" }
    : t.feature === "courtyard" ? { run: "读取游玩币/创作币并回主页" }
    : { scan: "同步探险状态", explore: "开始所选探险", claim: "快速领取已完成奖励", plan_cycle: "执行到期探险周期", open_game: "打开游戏到主界面", run: "开始刷金币" };
  return `${names[t.feature] || t.feature} · ${actions[t.action] || t.action}`;
}

const TASK_STATUS = {
  queued: ["排队中", "badge-queued"], running: ["执行中", "badge-running"],
  cancel_requested: ["正在停止", "badge-running"], succeeded: ["已完成", "badge-success"],
  stopped: ["已停止", "badge-success"], failed: ["失败", "badge-failed"], cancelled: ["已取消", "badge-cancelled"],
};

/* ───────────── 执行流水：独立任务中心，完整读取与实时增量 ───────────── */
function featureIconName(feature) {
  return { coinfarm: "coins", adventure: "compass", signin: "calendar", friend_like: "heart", courtyard: "sprout", game: "gamepad" }[feature] || "list";
}
function featureDisplayName(feature) {
  return { coinfarm: "金币工坊", adventure: "植物探险", signin: "每日签到", friend_like: "好友点赞", courtyard: "创意庭院签到", game: "设备与游戏" }[feature] || feature || "任务";
}
function taskIsLive(task) {
  return !!task && ["queued", "running", "cancel_requested"].includes(task.status);
}
function taskElapsedSeconds(task) {
  const result = task && task.result || {};
  for (const v of [result.elapsed_seconds, result.elapsed]) {
    if (v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v))) return Number(v);
  }
  if (task && task.started_at && task.finished_at) {
    const diff = (Date.parse(task.finished_at) - Date.parse(task.started_at)) / 1000;
    if (Number.isFinite(diff) && diff >= 0) return diff;
  }
  return null;
}
function taskStatusLabel(task) {
  if (task.feature === "coinfarm" && task.result && task.result.stopped_by_user && ["stopped", "cancelled"].includes(task.status)) return "已停止";
  return TASK_STATUS[task.status] ? TASK_STATUS[task.status][0] : task.status;
}
function taskTone(task) {
  if (task.status === "succeeded" || task.status === "stopped") return "badge-success";
  if (task.status === "failed") return "badge-failed";
  if (task.status === "cancelled") return "badge-cancelled";
  if (task.status === "queued") return "badge-queued";
  return "badge-running";
}
function activityFeatureCounts() {
  const counts = { all: activityTasks.length, coinfarm: 0, adventure: 0, signin: 0, friend_like: 0, courtyard: 0, game: 0 };
  for (const t of activityTasks) if (counts[t.feature] !== undefined) counts[t.feature] += 1;
  counts.running = activityTasks.filter(taskIsLive).length;
  return counts;
}
function filteredActivityTasks() {
  return activityFeature === "all" ? activityTasks : activityTasks.filter((t) => t.feature === activityFeature);
}
function renderActivityList() {
  if (!activityDom.list) return;
  const counts = activityFeatureCounts();
  const filtered = filteredActivityTasks();
  if (activityDom.totalTasks) activityDom.totalTasks.textContent = counts.all.toLocaleString("en-US");
  if (activityDom.runningTasks) activityDom.runningTasks.textContent = String(counts.running || 0);
  if (activityDom.listCount) activityDom.listCount.textContent = activityFeature === "all" ? `共 ${counts.all} 条` : `显示 ${filtered.length} / 共 ${counts.all} 条`;
  const countIds = { all: "activityCountAll", coinfarm: "activityCountCoinfarm", adventure: "activityCountAdventure", signin: "activityCountSignin", friend_like: "activityCountFriend", courtyard: "activityCountCourtyard", game: "activityCountGame" };
  for (const [key, id] of Object.entries(countIds)) {
    const el = document.getElementById(id);
    if (el) el.textContent = String(counts[key] || 0).padStart(2, "0");
  }
  $$(".task-filter-chip", activityDom.filters).forEach((btn) => {
    const active = btn.dataset.activityFeature === activityFeature;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  const sig = JSON.stringify([activityFeature, activityTaskId, filtered.map((t) => [t.id, t.status, t.event_count, t.current_step])]);
  if (sig === activityListSignature) return;
  activityListSignature = sig;
  activityDom.list.innerHTML = filtered.length ? filtered.map((t) => {
    const evCount = Number(t.event_count) || 0;
    return `<button class="task-list-item ${t.id === activityTaskId ? "is-active" : ""}" type="button" role="option" aria-selected="${t.id === activityTaskId}" data-activity-task="${esc(t.id)}">
      <span class="task-list-icon feature-${esc(t.feature)}">${icon(featureIconName(t.feature))}</span>
      <span class="task-list-copy">
        <span class="task-list-top"><strong>${esc(taskTitle(t))}</strong><em class="task-state ${taskTone(t)}"><i></i>${esc(taskStatusLabel(t))}</em></span>
        <span class="task-list-meta"><span>${esc(formatTime(t.created_at, true))}</span><i></i><span>${evCount.toLocaleString("en-US")} 条记录</span></span>
      </span>
    </button>`;
  }).join("") : `<div class="task-list-loading">这个筛选下没有任务记录。</div>`;
  const current = activityDom.list.querySelector(".is-active");
  if (current) current.scrollIntoView({ block: "nearest" });
}
function showActivityEmpty(title, text) {
  if (!activityDom.empty) return;
  activityDom.body.hidden = true;
  activityDom.empty.hidden = false;
  activityDom.empty.querySelector("h2").textContent = title;
  activityDom.empty.querySelector("p").textContent = text;
}
function activityStatItems(task) {
  const result = task.result || {};
  const elapsed = taskElapsedSeconds(task);
  const total = Number(activityDetail && activityDetail.total || task.event_count || 0);
  const items = [];
  if (task.feature === "coinfarm" && result.requested_rounds !== undefined) {
    const completed = Number(result.completed_rounds) || 0;
    const requested = Number(result.requested_rounds) || 0;
    items.push({ label: "完成轮数", value: `${completed} / ${requested || "连续"}`, note: result.stopped_by_user ? "用户停止" : (completed < requested ? "提前结束" : "") });
    items.push({ label: "金币收益", value: signedCoins(result.coins_gained), note: result.coin_balance_before != null && result.coin_balance_after != null ? `${formatCoins(result.coin_balance_before)} → ${formatCoins(result.coin_balance_after)}` : "游戏内实读", tone: "is-gold" });
    items.push({ label: "平均每轮", value: elapsed && completed ? `${(elapsed / completed).toFixed(1)} 秒` : "—", note: "" });
    items.push({ label: "总用时", value: formatElapsed(elapsed), note: `开始 ${formatTime(task.started_at || task.created_at, true)}` });
    items.push({ label: "事件记录", value: `${total.toLocaleString("en-US")} 条`, note: "" });
    items.push({ label: "执行结果", value: taskStatusLabel(task), note: result.stopped_by_user ? "已安全收尾" : "" });
    return items;
  }
  items.push({ label: "当前状态", value: taskStatusLabel(task), note: task.current_step || "" });
  items.push({ label: "开始时间", value: task.started_at || task.created_at ? formatTime(task.started_at || task.created_at, true) : "—", note: `创建于 ${formatTime(task.created_at, true)}` });
  items.push({ label: "结束时间", value: task.finished_at ? formatTime(task.finished_at, true) : "进行中", note: "" });
  items.push({ label: "总用时", value: formatElapsed(elapsed), note: "" });
  items.push({ label: "事件记录", value: `${total.toLocaleString("en-US")} 条`, note: "" });
  items.push({ label: "功能模块", value: featureDisplayName(task.feature), note: "" });
  return items;
}
function renderActivityDetail(stickBottom = true, rewriteLog = true) {
  if (!activityDom.body) return;
  if (!activityDetail) {
    showActivityEmpty("选择一条任务查看流水", "选择左侧任务查看事件记录。");
    return;
  }
  const task = activityDetail.task;
  activityDom.empty.hidden = true;
  activityDom.body.hidden = false;
  activityDom.kicker.textContent = `${featureDisplayName(task.feature)} · 任务编号`;
  activityDom.title.textContent = taskTitle(task);
  activityDom.id.textContent = `#${task.id}`;
  activityDom.badge.className = `task-badge ${taskTone(task)}`;
  activityDom.badge.textContent = taskStatusLabel(task);
  if (task.error) {
    activityDom.error.hidden = false;
    activityDom.error.className = `task-error ${task.status === "failed" ? "is-failure" : "is-warning"}`;
    activityDom.error.innerHTML = `${icon(task.status === "failed" ? "alert" : "shield")}<span>${esc(task.error)}</span>`;
  } else {
    activityDom.error.hidden = true;
    activityDom.error.innerHTML = "";
  }
  activityDom.stats.innerHTML = activityStatItems(task).map((x) => `<article class="task-stat ${x.tone || ""}"><span>${esc(x.label)}</span><strong>${esc(x.value)}</strong>${x.note ? `<small>${esc(x.note)}</small>` : ""}</article>`).join("");
  const live = taskIsLive(task);
  activityDom.cancel.hidden = !live;
  activityDom.cancel.disabled = task.status === "cancel_requested";
  activityDom.cancel.textContent = task.status === "queued" ? "取消排队" : task.status === "cancel_requested" ? "正在等待安全停止点…" : "停止任务";
  activityDom.followLatest.hidden = !live;
  if (rewriteLog) renderActivityLog(stickBottom);
}
function filteredActivityEvents() {
  const events = activityDetail && activityDetail.events || [];
  const q = activityLogQuery.trim().toLowerCase();
  if (!q && !activityOnlyProblems) return events;
  return events.filter((e) => {
    const level = String(e.level || "info").toLowerCase();
    if (activityOnlyProblems && !["warning", "warn", "error", "critical"].includes(level)) return false;
    if (q && !`${e.message || ""} ${e.ts || ""} ${level}`.toLowerCase().includes(q)) return false;
    return true;
  });
}
function activityEventRow(e) {
  const level = String(e.level || "info").toLowerCase();
  const [label, cls] = ACTIVITY_LEVELS[level] || [level || "记录", "is-info"];
  return `<div class="activity-log-row level-${esc(level)}" data-event-id="${esc(e.id)}">
    <time class="activity-log-time" datetime="${esc(e.ts)}">${esc(formatTime(e.ts, true))}</time>
    <span class="activity-log-level ${cls}"><i></i>${esc(label)}</span>
    <span class="activity-log-message">${esc(e.message)}</span>
  </div>`;
}
function activityLogFooter() {
  if (!activityDetail) return;
  const total = Number(activityDetail.total) || 0;
  const showing = filteredActivityEvents().length;
  activityDom.logCount.textContent = showing === total ? `共 ${total.toLocaleString("en-US")} 条 · 已全部显示` : `显示 ${showing.toLocaleString("en-US")} / 共 ${total.toLocaleString("en-US")} 条`;
  activityDom.copyLog.disabled = showing === 0;
}
function renderActivityLog(stickBottom = false) {
  if (!activityDetail || !activityDom.log) return;
  const events = filteredActivityEvents();
  activityDom.log.innerHTML = events.map(activityEventRow).join("");
  activityDom.logEmpty.hidden = events.length > 0;
  activityLogFooter();
  activityDom.followLatest.classList.toggle("is-active", activityAutoFollow);
  activityDom.followLatest.setAttribute("aria-pressed", String(activityAutoFollow));
  activityDom.followLatest.textContent = activityAutoFollow ? "正在跟随最新" : "跟随最新";
  const target = stickBottom && activityAutoFollow ? activityDom.log.scrollHeight : 0;
  activityDom.log.scrollTop = target;
}
function appendActivityRows(events) {
  if (!events.length || !activityDetail) return;
  activityDom.log.insertAdjacentHTML("beforeend", events.map(activityEventRow).join(""));
  activityDom.logEmpty.hidden = true;
  activityLogFooter();
  if (activityAutoFollow) activityDom.log.scrollTop = activityDom.log.scrollHeight;
}
async function openActivityTask(id) {
  if (!id || !/^[a-f0-9]+$/.test(id)) return;
  activityTaskId = id;
  activityDetail = null;
  activityDetailLoading = true;
  activityAutoFollow = true;
  renderActivityList();
  showActivityEmpty("正在读取流水…", "正在载入事件记录。");
  try {
    const data = await api(`/api/tasks/${id}`);
    if (activityTaskId !== id) return;
    const events = data.task.events || [];
    const task = { ...data.task };
    delete task.events;
    delete task.event_page;
    activityDetail = { task, events, total: Number(data.task.event_count ?? events.length) };
    activityDom.search.value = "";
    activityDom.onlyProblems.checked = false;
    activityLogQuery = "";
    activityOnlyProblems = false;
    renderActivityDetail(true, true);
    activityListSignature = "";
    renderActivityList();
  } catch (err) {
    if (activityTaskId === id) showActivityEmpty("流水读取失败", err.message || "请稍后重试。");
    toast(err.message || "任务流水读取失败", "error");
  } finally {
    if (activityTaskId === id) activityDetailLoading = false;
  }
}
async function loadActivityTasks() {
  if (activityTasksLoading || !activityDom.view) return;
  activityTasksLoading = true;
  try {
    const data = await api("/api/tasks?limit=500");
    activityTasks = data.tasks || [];
    const activeId = overview && overview.active_task ? overview.active_task.id : null;
    if (activeId !== activityLastActiveId) {
      if (activeId && activityTasks.some((t) => t.id === activeId)) pendingActivityTaskId = activeId;
      activityLastActiveId = activeId;
    }
    let nextId = null;
    if (pendingActivityTaskId && activityTasks.some((t) => t.id === pendingActivityTaskId)) nextId = pendingActivityTaskId;
    if (!nextId && activityTaskId && activityTasks.some((t) => t.id === activityTaskId)) nextId = activityTaskId;
    if (!nextId) nextId = activeId && activityTasks.some((t) => t.id === activeId) ? activeId : (activityTasks[0] && activityTasks[0].id || null);
    pendingActivityTaskId = null;
    activityTaskId = nextId;
    renderActivityList();
    if (nextId && (!activityDetail || activityDetail.task.id !== nextId)) await openActivityTask(nextId);
  } catch (err) {
    activityDom.list.innerHTML = `<div class="task-list-loading">任务记录读取失败：${esc(err.message || "请刷新重试")}</div>`;
  } finally {
    activityTasksLoading = false;
  }
}
async function ensureActivityLoaded() {
  if (!activityDom.view || currentView !== "activity") return;
  if (pendingActivityTaskId && activityTasks.some((t) => t.id === pendingActivityTaskId)) {
    const id = pendingActivityTaskId;
    pendingActivityTaskId = null;
    await openActivityTask(id);
    return;
  }
  if (!activityTasks.length && !activityTasksLoading) { await loadActivityTasks(); return; }
  if (!activityDetail && !activityDetailLoading) await loadActivityTasks();
}
async function openActivityById(id) {
  if (id) pendingActivityTaskId = id;
  if (currentView !== "activity") setView("activity");
  await ensureActivityLoaded();
}
async function pollActivityDetail() {
  if (activityDetailLoading || !activityDetail || !taskIsLive(activityDetail.task)) return;
  const id = activityDetail.task.id;
  let lastId = activityDetail.events.length ? activityDetail.events[activityDetail.events.length - 1].id : 0;
  const appended = [];
  let latest = null;
  for (let guard = 0; guard < 30; guard++) {
    const data = await api(`/api/tasks/${id}?after_id=${lastId}&limit=1000`);
    if (activityTaskId !== id || !activityDetail || activityDetail.task.id !== id) return;
    latest = data.task;
    const fresh = data.task.events || [];
    if (fresh.length) {
      appended.push(...fresh);
      activityDetail.events.push(...fresh);
      lastId = fresh[fresh.length - 1].id;
    }
    if (!data.task.event_page || !data.task.event_page.has_more) break;
  }
  if (!latest) return;
  const wasLive = taskIsLive(activityDetail.task);
  const task = { ...latest };
  delete task.events;
  delete task.event_page;
  activityDetail.task = task;
  activityDetail.total = Number(latest.event_count ?? activityDetail.events.length);
  renderActivityDetail(true, false);
  if (appended.length) {
    if (!activityLogQuery.trim() && !activityOnlyProblems) appendActivityRows(appended);
    else renderActivityLog(true);
  }
  if (wasLive && !taskIsLive(task)) {
    activityListSignature = "";
    await loadActivityTasks();
  }
}
async function syncActivityLive() {
  if (currentView !== "activity" || !activityDom.view) return;
  if (!activityTasks.length) {
    if (!activityTasksLoading) await loadActivityTasks();
    return;
  }
  activityPollTick += 1;
  if (activityPollTick % 3 === 0 && !activityTasksLoading) await loadActivityTasks();
  else if (activityDetail && taskIsLive(activityDetail.task) && !activityDetailLoading) await pollActivityDetail();
}
function activityClipboardText() {
  return filteredActivityEvents().map((e) => `[${formatTime(e.ts, true)}] [${(e.level || "info").toUpperCase()}] ${e.message}`).join("\r\n");
}
async function copyActivityLog() {
  const text = activityClipboardText();
  if (!text) { toast("当前筛选下没有可复制的日志。", "info"); return; }
  try {
    await navigator.clipboard.writeText(text);
    toast(`已复制 ${filteredActivityEvents().length.toLocaleString("en-US")} 条日志。`, "success");
  } catch (err) {
    const area = document.createElement("textarea");
    area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area); area.select();
    try { document.execCommand("copy"); toast("日志已复制到剪贴板。", "success"); }
    catch (e) { toast("浏览器未允许写入剪贴板，请手动选择日志复制。", "error"); }
    area.remove();
  }
}

/* ───────────── 金币工坊：视图切换、运行读数和实况流水 ───────────── */
const RUN_STATUS = {
  running: ["运行中", "is-running"], completed: ["已完成", "is-completed"],
  stopped: ["已安全停止", "is-stopped"], paused_for_adventure: ["探险到期 · 待续跑", "is-paused"], failed: ["失败", "is-failed"],
};

function formatCoins(value) {
  if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US");
}
function signedCoins(value) {
  if (value === null || value === undefined) return "—";
  const n = Number(value);
  return `${n > 0 ? "+" : ""}${formatCoins(n)}`;
}

// 金币工坊历史账本：总用时直接取任务落库的 elapsed_seconds，不用开始/结束墙钟差代替。
function formatElapsed(seconds) {
  if (seconds === null || seconds === undefined || seconds === "" || !Number.isFinite(Number(seconds)) || Number(seconds) < 0) return "—";
  const n = Number(seconds);
  if (n < 60) return `${n.toFixed(1)}秒`;
  if (n < 3600) return `${Math.floor(n / 60)}分${(n % 60).toFixed(1)}秒`;
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  return `${h}时${String(m).padStart(2, "0")}分`;
}

function setView(view, persist = true) {
  // 每日签到 / 好友点赞 / 创意庭院合并为「每日事务」；保留旧 hash 的兼容入口。
  const requested = ({ signin: "daily", friend_like: "daily", courtyard: "daily", daily: "daily" })[view] || view;
  const target = ["adventure", "daily", "activity"].includes(requested) ? requested : "coinfarm";
  currentView = target;
  cfDom.view.hidden = target !== "coinfarm";
  if (dailyDom.view) dailyDom.view.hidden = target !== "daily";
  if (activityDom.view) activityDom.view.hidden = target !== "activity";
  const adventureView = $("#adventureView");
  if (adventureView) adventureView.hidden = target !== "adventure";
  dom.btnRefresh.hidden = target !== "adventure";
  $("#coinTopChip").hidden = target !== "coinfarm";
  $$(".side-nav .nav-item[data-view]").forEach((btn) => {
    const active = btn.dataset.view === target;
    btn.classList.toggle("is-active", active);
    if (active && window.matchMedia("(max-width: 1040px)").matches) {
      try { btn.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch (err) { /* 旧浏览器忽略平滑滚动参数 */ }
    }
  });
  cfDom.crumb.textContent = { coinfarm: "金币工坊", daily: "每日事务", adventure: "植物探险", activity: "执行流水" }[target];
  if (persist) {
    try { localStorage.setItem("pvz-console-view", target); } catch (err) { /* 本地存储不可用不影响功能 */ }
    try { history.replaceState(null, "", `#${target}`); } catch (err) { /* file URL 等场景忽略 */ }
  }
  applyAdventureTab();
  if (overview) renderAll();
  if (overview && target === "adventure") schedulePlantFit();
  if (target === "activity") ensureActivityLoaded();
}

function applyAdventureTab() {
  const onBoard = adventureTab !== "planner";
  $$("[data-adv-board]").forEach((el) => { el.hidden = !onBoard; });
  $$("[data-adv-planner]").forEach((el) => { el.hidden = onBoard; });
  if (adventureTabBoard) {
    adventureTabBoard.classList.toggle("is-active", onBoard);
    adventureTabBoard.setAttribute("aria-selected", String(onBoard));
  }
  if (adventureTabPlanner) {
    adventureTabPlanner.classList.toggle("is-active", !onBoard);
    adventureTabPlanner.setAttribute("aria-selected", String(!onBoard));
  }
}

function setAdventureTab(tab) {
  adventureTab = tab === "planner" ? "planner" : "board";
  applyAdventureTab();
  if (adventureTab === "board") schedulePlantFit();
}

function renderSignin() {
  if (!overview || !signinDom.view) return;
  const info = overview.signin || {};
  const active = overview.active_task || null;
  const running = !!active && active.feature === "signin";
  const busy = !!active;
  const latest = info.latest_run || null;
  const today = info.today || "";
  if (signinDom.date) signinDom.date.textContent = today ? today.slice(5).replace("-", "/") : "今日";
  let hint = "今日尚未签到，可领取一次。", state = "待执行", cls = "is-idle";
  let failedToday = false;
  if (running) {
    hint = "正在识别签到入口与今日绿勾…";
    state = active.status === "cancel_requested" ? "正在收尾" : "执行中"; cls = "is-run";
  } else if (info.today_done) {
    const st = latest && latest.local_date === today ? latest.status : "verified";
    if (st === "uncertain") {
      hint = "已发出签到动作，未确认结果；今日不再重复点击。";
      state = "待确认"; cls = "is-warn";
    } else if (st === "already_verified") {
      hint = "今日此前已签到，无需重复领取。"; state = "已确认"; cls = "is-done";
    } else {
      hint = latest && latest.claimed ? "今日签到已领取，已完成。" : "今日签到已完成。";
      state = "已完成"; cls = "is-done";
    }
  } else {
    failedToday = !!(latest && latest.local_date === today && latest.status === "failed");
    if (failedToday) {
      hint = `上次未完成：${latest.error || latest.verification || "画面条件不满足"}。可重试。`;
      state = "上次失败 · 可重试"; cls = "is-warn";
    }
  }
  if (busy && !running) { state = "设备任务占用中"; cls = "is-idle"; hint = "当前有其它任务执行，完成后再签到。"; }
  signinDom.hint.textContent = hint;
  signinDom.state.textContent = state;
  signinDom.state.className = `signin-state ${cls}`;
  signinDom.button.disabled = busy || !!info.today_done;
  signinDom.buttonText.textContent = running ? "签到执行中…" : info.today_done ? "今日已处理 · 不重复点" : busy ? "设备任务占用中…" : failedToday ? "重试每日签到" : "执行每日签到";
  const records = info.history || [];
  const labels = { verified: "已确认领取", already_verified: "已确认此前已签", uncertain: "动作已发 · 待确认", failed: "失败 · 未确认领取", running: "执行中" };
  signinDom.history.innerHTML = records.length ? records.map((r) => {
    const claimed = r.claimed ? "本次实际领取" : (r.status === "already_verified" ? "未重复领取" : "未记为已领取");
    return `<div class="signin-run"><div class="signin-run-top"><b>${esc(r.local_date || "—")} · ${esc(labels[r.status] || r.status)}</b><span>${esc(claimed)}</span></div><small>#${esc(r.task_id)} · ${esc(formatTime(r.finished_at || r.started_at, true))} · ${esc(r.verification || "pending")}${(r.data && r.data.evidence && r.data.evidence.length) ? ` · 留证 ${r.data.evidence.length} 张` : ""}</small></div>`;
  }).join("") : `<p class="signin-empty">暂无记录</p>`;
}

function renderFriendLike() {
  if (!overview || !friendLikeDom.view) return;
  const info = overview.friend_like || {};
  const active = overview.active_task || null;
  const running = !!active && active.feature === "friend_like";
  const busy = !!active;
  const latest = info.latest_run || null;
  const today = info.today || "";
  if (friendLikeDom.seal) friendLikeDom.seal.textContent = today ? today.slice(5).replace("-", "/") : "今日";
  let hint = "可点时点赞一次，已点赞则跳过。";
  let state = "待执行", cls = "is-idle", failedToday = false;
  if (running) {
    hint = "正在识别一键点赞按钮…";
    state = active.status === "cancel_requested" ? "等待安全收尾" : "执行中"; cls = "is-run";
  } else if (info.today_done) {
    const todayRun = (info.history || []).find((r) => r.local_date === today && ["verified_liked", "already_liked", "uncertain"].includes(r.status));
    if (todayRun && todayRun.status === "uncertain") {
      hint = `已发出点击但未确认变灰：${todayRun.error || "画面证据不足"}。今日不再重复点击。`;
      state = "待确认"; cls = "is-warn";
    } else if (todayRun && todayRun.status === "already_liked") {
      hint = "今日此前已点赞：按钮已灰，未重复点击。";
      state = "已处理"; cls = "is-done";
    } else if (todayRun && todayRun.status === "verified_liked") {
      const checkedHome = todayRun.data && todayRun.data.home_verified;
      hint = checkedHome === false ? "已确认按钮变灰，但未确认回到主页。" : "今日好友点赞已完成：已点赞并返回主页。";
      state = checkedHome === false ? "已点赞 · 收尾待确认" : "已完成"; cls = checkedHome === false ? "is-warn" : "is-done";
    } else {
      hint = "今日好友点赞已处理。"; state = "已完成"; cls = "is-done";
    }
  } else {
    failedToday = !!(latest && latest.local_date === today && latest.status === "failed");
    if (failedToday) {
      hint = `上次未完成：${latest.error || latest.verification || "画面条件不满足"}。可重试。`;
      state = "上次失败 · 可重试"; cls = "is-warn";
    }
  }
  if (busy && !running) { state = "设备任务占用中"; cls = "is-idle"; hint = "当前有其它任务执行，完成后再点赞。"; }
  friendLikeDom.hint.textContent = hint;
  friendLikeDom.state.textContent = state;
  friendLikeDom.state.className = `signin-state ${cls}`;
  friendLikeDom.button.disabled = busy || !!info.today_done;
  friendLikeDom.buttonText.textContent = running ? "好友点赞执行中…" : info.today_done ? "今日已处理 · 不重复点" : busy ? "设备任务占用中…" : failedToday ? "重试好友点赞" : "执行好友点赞";
  const records = info.history || [];
  const labels = { running: "执行中", verified_liked: "已确认点赞", already_liked: "此前已点赞", uncertain: "点击已发 · 待确认", failed: "失败 · 未确认点赞" };
  friendLikeDom.history.innerHTML = records.length ? records.map((r) => {
    const result = r.status === "verified_liked" ? "本次实际点赞" : r.status === "already_liked" ? "按钮已灰 · 未重复点" : r.status === "uncertain" ? "已发点击 · 待确认" : "未记为完成";
    const ev = r.data && r.data.evidence ? r.data.evidence.length : 0;
    const home = r.data && r.data.home_verified ? " · 已确认回主页" : (["verified_liked", "already_liked"].includes(r.status) ? " · 回主页未确认" : "");
    return `<div class="signin-run"><div class="signin-run-top"><b>${esc(r.local_date || "—")} · ${esc(labels[r.status] || r.status)}</b><span>${esc(result)}</span></div><small>#${esc(r.task_id)} · ${esc(formatTime(r.finished_at || r.started_at, true))} · ${esc(r.verification || "pending")}${ev ? ` · 留证 ${ev} 张` : ""}${home}</small></div>`;
  }).join("") : `<p class="signin-empty">暂无记录</p>`;
}

function renderCourtyard() {
  if (!overview || !courtyardDom.view) return;
  const info = overview.courtyard || {};
  const records = info.history || [];
  const active = overview.active_task || null;
  const running = !!active && active.feature === "courtyard";
  const busy = !!active;
  const latest = info.latest_run || records[0] || null;
  const valueRun = records.find((r) => r.play_coin !== null && r.play_coin !== undefined && r.create_coin !== null && r.create_coin !== undefined) || null;
  let state = "待执行", cls = "is-idle";
  let hint = "进入创作关卡，只核对游玩币与创作币后返回。";
  if (running) {
    hint = "正在竞技矩形框内定位创意庭院并进入创作关卡…";
    state = active.status === "cancel_requested" ? "等待安全收尾" : "执行中"; cls = "is-run";
  } else if (busy) {
    hint = "当前有其它任务执行，完成后再核对。";
    state = "设备任务占用中"; cls = "is-idle";
  } else if (latest && latest.status === "verified") {
    hint = `最近读取 ${formatTime(latest.finished_at || latest.started_at, true)} · 已确认回到稳定主页。`;
    state = "已核对"; cls = "is-done";
  } else if (latest && latest.status === "read_ok_home_unverified") {
    hint = "已读到游玩币与创作币，但未确认回到稳定主页；可重试。";
    state = "已读取 · 回主页待确认"; cls = "is-warn";
  } else if (latest && latest.status === "failed") {
    hint = `上次未读到：${latest.error || latest.verification || "画面条件不满足"}。可重试。`;
    state = "上次失败 · 可重试"; cls = "is-warn";
  } else if (latest && latest.status === "running") {
    hint = "上次读取未正常结束，可重新核对。";
    state = "上次中断 · 可重试"; cls = "is-warn";
  }
  courtyardDom.state.textContent = state;
  courtyardDom.state.className = `signin-state ${cls}`;
  courtyardDom.hint.textContent = hint;
  courtyardDom.button.disabled = busy;
  courtyardDom.buttonText.textContent = running ? "正在读取两种货币…" : busy ? "设备任务占用中…" : valueRun ? "重新核对货币" : "执行创意庭院签到";
  courtyardDom.play.textContent = valueRun ? formatCoins(valueRun.play_coin) : "—";
  courtyardDom.create.textContent = valueRun ? formatCoins(valueRun.create_coin) : "—";
  const delta = valueRun && valueRun.delta;
  courtyardDom.playDelta.textContent = valueRun ? (delta ? `较上次 ${signedCoins(delta.play)}` : "首次记录") : "尚未读取";
  courtyardDom.createDelta.textContent = valueRun ? (delta ? `较上次 ${signedCoins(delta.create)}` : "首次记录") : "尚未读取";
  const labels = { running: "执行中", verified: "已读取 · 已回主页", read_ok_home_unverified: "已读取 · 回主页待确认", failed: "失败 · 未确认读数" };
  courtyardDom.history.innerHTML = records.length ? records.map((r) => {
    const has = r.play_coin !== null && r.play_coin !== undefined && r.create_coin !== null && r.create_coin !== undefined;
    const summary = has ? `游玩币 ${esc(formatCoins(r.play_coin))} · 创作币 ${esc(formatCoins(r.create_coin))}` : "未记为有效读数";
    const d = r.delta;
    const deltaText = has ? (d ? `较上次 游玩币 ${esc(signedCoins(d.play))} / 创作币 ${esc(signedCoins(d.create))}` : "首次记录") : "未确认";
    const ev = r.data && r.data.evidence ? r.data.evidence.length : 0;
    const home = r.data && r.data.home_verified === true ? " · 已确认回主页" : (r.status === "read_ok_home_unverified" ? " · 回主页未确认" : "");
    return `<div class="signin-run courtyard-run"><div class="signin-run-top"><b>${esc(r.local_date || "—")} · ${esc(labels[r.status] || r.status)}</b><span>${summary}</span></div><small>#${esc(r.task_id)} · ${esc(formatTime(r.finished_at || r.started_at, true))} · ${deltaText}${ev ? ` · 留证 ${ev} 张` : ""}${home}</small></div>`;
  }).join("") : `<p class="signin-empty">暂无记录</p>`;
}

function waitingForManualLineup(task) {
  return task?.feature === "coinfarm" && task.status === "running" &&
    task.payload?.manual_lineup === true && (task.current_step || "").startsWith("等待人工选卡");
}

function renderCoinfarm() {
  if (!overview || !cfDom.view) return;
  const info = overview.coinfarm || {};
  const latest = info.latest_run || null;
  const active = overview.active_task || null;
  const activeCoin = !!active && active.feature === "coinfarm";
  const waiting = waitingForManualLineup(active);
  const busy = !!active;
  const finished = [latest, ...(info.history || [])].find((r) => r && r.status !== "running") || null;
  const shown = finished || latest;

  let stateText = "等待启动", stateClass = "is-idle";
  if (activeCoin) {
    stateText = active.status === "cancel_requested" ? "正在安全收尾…" : waiting ? "等待人工选卡" : "自动化循环中";
    stateClass = "is-running";
  } else if (busy) {
    stateText = "设备任务占用中";
    stateClass = "is-idle";
  } else if (latest) {
    const st = RUN_STATUS[latest.status] || [latest.status, "is-idle"];
    stateText = latest.status === "completed" ? "已安全结束" : latest.status === "stopped" ? "已停止" : st[0];
    stateClass = latest.status === "failed" ? "is-error" : latest.status === "running" ? "is-error" : "is-done";
  }
  cfDom.heroState.className = `cf-state-pill ${stateClass}`;
  cfDom.heroState.innerHTML = `<i></i> ${esc(stateText)}`;

  const balance = shown && shown.coin_balance_after != null ? shown.coin_balance_after : null;
  cfDom.balance.textContent = formatCoins(balance);
  cfDom.topBalance.textContent = formatCoins(balance);
  cfDom.balanceNote.textContent = balance == null ? "暂无读数" : (activeCoin ? "上一轮余额" : "游戏内实读");
  const gain = shown && shown.coins_gained != null ? shown.coins_gained : null;
  cfDom.lastGain.textContent = signedCoins(gain);
  cfDom.lastGainNote.textContent = shown && shown.rounds_completed ? `最近 ${shown.rounds_completed} 轮` : "暂无记录";
  cfDom.totalRounds.innerHTML = `${shown ? Number(shown.rounds_completed) || 0 : 0} <em>轮</em>`;
  if (shown) {
    const st = RUN_STATUS[shown.status] || [shown.status];
    cfDom.lastRunNote.textContent = `${st[0]} · ${formatTime(shown.finished_at || shown.started_at, true)}`;
  } else {
    cfDom.lastRunNote.textContent = "暂无记录";
  }

  $$(".cf-round[data-rounds]", cfDom.rounds).forEach((btn) => {
    btn.classList.toggle("is-active", !customRoundsActive && Number(btn.dataset.rounds) === selectedRounds);
    btn.disabled = busy;
  });
  const customInvalid = customRoundsActive && selectedRounds === null;
  cfDom.customRound.classList.toggle("is-active", customRoundsActive && selectedRounds !== null);
  cfDom.customRound.classList.toggle("is-invalid", customInvalid);
  cfDom.customRound.classList.toggle("is-disabled", busy);
  cfDom.customRounds.disabled = busy;
  if (activeCoin) cfDom.manualLineup.checked = active.payload?.manual_lineup === true;
  cfDom.manualLineup.disabled = busy;
  cfDom.manualLineup.closest("label").classList.toggle("is-waiting", waiting);
  if (activeCoin && active.payload && typeof active.payload.shutdown_after === "boolean") {
    cfDom.shutdownAfter.checked = active.payload.shutdown_after;
  }
  cfDom.shutdownAfter.disabled = busy;
  cfDom.start.disabled = busy || selectedRounds === null;
  cfDom.startLabel.textContent = waiting ? "请在模拟器选卡"
    : activeCoin ? "金币工坊执行中…" : busy ? "设备任务占用中…"
    : customInvalid ? "请输入 1–500 的整数轮数" : "开始刷金币";
  const stopping = activeCoin && active.status === "cancel_requested";
  cfDom.stop.hidden = !activeCoin;
  cfDom.stop.disabled = stopping;
  const stopLabel = stopping ? "正在安全收尾…" : waiting ? "停止选卡并返回地图" : "完成本轮后安全停止";
  cfDom.stop.querySelector("span").textContent = stopLabel;
  cfDom.cancel.textContent = stopLabel;

  const timing = info.timing || {};
  if (cfDom.tapGap && timing.tap_gap_ms != null) {
    if (!timingDirty && document.activeElement !== cfDom.tapGap) cfDom.tapGap.value = timing.tap_gap_ms;
    cfDom.tapGap.disabled = busy || timingBusy;
    cfDom.saveTiming.disabled = busy || timingBusy;
    cfDom.trialTiming.disabled = busy || timingBusy;
    let verdict = `当前 ${timing.tap_gap_ms}ms · 合格参考：种植≥${timing.target_plants_min}/15 且本轮金币≥${timing.target_coins_min}`;
    const trial = timing.last_trial;
    if (trial) verdict += ` · 最近试跑（${trial.tap_gap_ms}ms）：${trial.verdict}`;
    cfDom.timingVerdict.textContent = verdict;
    cfDom.timingVerdict.style.color = trial && trial.passed ? "#23734d" : trial && trial.status !== "running" && trial.status !== "queued" ? "#9a5d22" : "";
  }

  const history = info.history || [];
  cfDom.history.innerHTML = history.length ? history.map((r) => {
    const st = RUN_STATUS[r.status] || [r.status, ""];
    const planned = Number(r.rounds_requested) === 0 ? "连续" : `${r.rounds_requested} 轮`;
    const done = `${Number(r.rounds_completed) || 0} / ${planned}`;
    const elapsed = r.elapsed_seconds ?? (r.data && r.data.elapsed_seconds);
    return `<tr title="${esc(r.error || "")}">
      <td class="cf-num">${esc(formatTime(r.started_at, true))}</td>
      <td><span class="cf-run-tag ${esc(st[1])}">${esc(st[0])}</span></td>
      <td class="cf-num">${esc(done)}</td>
      <td class="cf-duration">${esc(formatElapsed(elapsed))}</td>
      <td class="cf-gain">${esc(signedCoins(r.coins_gained))}</td>
      <td class="cf-balance">${esc(formatCoins(r.coin_balance_after))}</td>
    </tr>`;
  }).join("") : `<tr><td colspan="6" class="cf-empty-row">暂无运行记录</td></tr>`;
}

function paintCoinfarmLog(task, events) {
  // 实时面板只渲染最近 300 条，避免长任务把页面拖慢；完整记录在独立执行流水里。
  const tail = (events || []).slice(-300);
  cfDom.log.innerHTML = tail.map((e) => `<div class="event-item level-${esc(e.level || "info")}"><span class="event-time">${timeOnly(e.ts)}</span><span class="event-dot"></span><span>${esc(e.message)}</span></div>`).join("");
  if (tail.length) cfDom.log.scrollTop = cfDom.log.scrollHeight;
  const total = Number(task && task.event_count != null ? task.event_count : (events || []).length);
  if (cfDom.eventCount) {
    cfDom.eventCount.textContent = total > tail.length
      ? `最近 ${tail.length} 条 / 共 ${total.toLocaleString("en-US")} 条`
      : (total ? `共 ${total.toLocaleString("en-US")} 条 · 已完整显示` : "暂无日志");
  }
}

function renderCoinfarmTask() {
  if (!overview || !cfDom.badge) return;
  const active = overview.active_task || null;
  const activeCoin = !!active && active.feature === "coinfarm";
  const waiting = waitingForManualLineup(active);
  cfDom.step.classList.toggle("is-waiting", waiting);
  const monitorTitle = $("#cfMonitorTitle");
  const renderOpenGameTask = (t, isActive) => {
    const [lab, cls] = TASK_STATUS[t.status] || [t.status, "badge-idle"];
    const succeeded = t.status === "succeeded";
    const failed = t.status === "failed";
    const pct = succeeded ? 100 : Math.max(0, Math.min(100, Number(t.progress) || 0));
    cfDom.badge.className = `task-badge ${cls}`;
    cfDom.badge.textContent = isActive ? (t.status === "cancel_requested" ? "正在收尾" : "接管中") : (succeeded ? "接管完成" : lab);
    cfDom.summary.innerHTML = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(t))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(t.id)}</span>`;
    cfDom.bar.style.width = `${pct}%`;
    cfDom.bar.className = `progress-fill ${failed ? "is-failed" : succeeded ? "is-success" : ""}`;
    cfDom.step.textContent = isActive ? (t.current_step || lab) : succeeded ? "已到主界面" : failed ? "启动失败" : (t.current_step || lab);
    cfDom.percent.textContent = `${Math.round(pct)}%`;
    const events = t.events || [];
    paintCoinfarmLog(t, events);
    if (failed && t.error) cfDom.summary.innerHTML += `<div style="margin-top:6px;color:#ffa59a;line-height:1.65">${esc(t.error)}</div>`;
    cfDom.cancel.hidden = true;
  };
  if (active && active.feature === "game" && active.action === "open_game") {
    monitorTitle.textContent = "实况 · 启动接管";
    renderOpenGameTask(active, true);
    return;
  }
  if (!active && lastTaskView && lastTaskView.feature === "game" && lastTaskView.action === "open_game") {
    monitorTitle.textContent = "实况 · 启动接管";
    renderOpenGameTask(lastTaskView, false);
    return;
  }
  monitorTitle.textContent = "实况 · 金币流水";
  const idleRest = () => {
    const latest = overview.coinfarm && overview.coinfarm.latest_run;
    cfDom.badge.className = "task-badge badge-idle";
    cfDom.badge.textContent = "待命中";
    cfDom.bar.style.width = "0%";
    cfDom.bar.className = "progress-fill";
    cfDom.step.textContent = "等待任务";
    cfDom.percent.textContent = "0%";
    cfDom.cancel.hidden = true;
    cfDom.summary.textContent = latest
      ? `上一轮 ${(RUN_STATUS[latest.status] || [latest.status])[0]} · ${Number(latest.rounds_completed) || 0} 轮`
      : "暂无运行记录";
    paintCoinfarmLog(null, []);
  };
  if (!activeCoin) {
    // 刚结束时保留最后一次金币任务的完整日志；其他任务运行时也不混入探险流水。
    if (!active && lastTaskView && lastTaskView.feature === "coinfarm") {
      const t = lastTaskView;
      const safeStopped = ["stopped", "cancelled"].includes(t.status) && t.result && t.result.stopped_by_user;
      const [lab, cls] = safeStopped ? ["已停止", "badge-success"] : (TASK_STATUS[t.status] || [t.status, "badge-idle"]);
      cfDom.badge.className = `task-badge ${cls}`;
      cfDom.badge.textContent = lab;
      cfDom.summary.innerHTML = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(t))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(t.id)}</span>`;
      const pct = safeStopped ? 100 : Math.max(0, Math.min(100, Number(t.progress) || 0));
      cfDom.bar.style.width = `${pct}%`;
      cfDom.bar.className = `progress-fill ${(t.status === "failed" || (t.status === "cancelled" && !safeStopped)) ? "is-failed" : (t.status === "succeeded" || safeStopped) ? "is-success" : ""}`;
      const stoppedRounds = Number(t.result && t.result.completed_rounds) || 0;
      const stoppedGain = t.result ? signedCoins(t.result.coins_gained) : "—";
      cfDom.step.textContent = safeStopped ? `已停止 · 已完成 ${stoppedRounds} 轮 · ${stoppedGain} 金币` : (t.current_step || lab);
      cfDom.percent.textContent = `${Math.round(pct)}%`;
      const events = t.events || [];
      paintCoinfarmLog(t, events);
      if (t.status === "failed" && t.error) cfDom.summary.innerHTML += `<div style="margin-top:6px;color:#ffa59a;line-height:1.65">${esc(t.error)}</div>`;
      if (safeStopped) cfDom.summary.innerHTML += `<div style="margin-top:6px;color:#bfe8d1;line-height:1.65">已停止 · 已完成 ${stoppedRounds} 轮 · ${stoppedGain} 金币</div>`;
      cfDom.cancel.hidden = true;
      return;
    }
    idleRest();
    return;
  }
  const t = active;
  const [lab, cls] = TASK_STATUS[t.status] || [t.status, "badge-running"];
  cfDom.badge.className = `task-badge ${cls}`;
  cfDom.badge.textContent = waiting ? "等待人工选卡" : lab;
  cfDom.summary.innerHTML = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(t))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(t.id)}</span>`;
  const pct = Math.max(0, Math.min(100, Number(t.progress) || 0));
  cfDom.bar.style.width = `${pct}%`;
  cfDom.bar.className = `progress-fill ${t.status === "failed" || t.status === "cancelled" ? "is-failed" : t.status === "succeeded" ? "is-success" : ""}`;
  cfDom.step.textContent = t.current_step || lab;
  cfDom.percent.textContent = `${Math.round(pct)}%`;
  const events = t.events || [];
  paintCoinfarmLog(t, events);
  cfDom.cancel.hidden = false;
  cfDom.cancel.disabled = t.status === "cancel_requested";
}

function formatWait(seconds) {
  const n = Math.max(0, Math.round(Number(seconds) || 0));
  if (n <= 0) return "即将可领";
  if (n < 60) return `约${n}秒`;
  if (n < 3600) return `约${Math.ceil(n / 60)}分钟`;
  const h = Math.floor(n / 3600);
  const m = Math.ceil((n % 3600) / 60);
  return m ? `约${h}小时${m}分钟` : `约${h}小时`;
}

function renderClaim() {
  if (!overview || !claimDom.button) return;
  const info = (overview.adventure && overview.adventure.reward_claim) || {};
  const active = overview.active_task || null;
  const busy = !!active;
  const running = busy && active.feature === "adventure" && active.action === "claim";
  const due = info.due_candidates || [];
  const upcoming = info.upcoming || [];
  const fallback = !!info.fallback_required;
  let badge = "暂无到期", cls = "is-wait";
  if (running) {
    badge = active.status === "cancel_requested" ? "收尾中" : "领取中";
    cls = "is-scan";
  } else if (fallback) {
    badge = "需先扫描"; cls = "is-scan";
  } else if (due.length) {
    badge = `${due.length} 项可领取`; cls = "is-due";
  } else if (upcoming.length) {
    badge = `下一项 ${formatWait(upcoming[0].seconds_remaining)}`;
  }
  const latest = info.latest_run;
  claimDom.badge.className = `claim-badge ${cls}`;
  claimDom.badge.textContent = badge;
  const chips = [];
  for (const r of due) {
    const when = r.status === "completed" ? "待领取" : "已到期";
    chips.push(`<span class="claim-chip is-due">${icon("gift")}<b>${esc(r.item_id)} ${esc(r.title)}</b><em>${when}</em></span>`);
  }
  for (const r of upcoming.slice(0, 2)) {
    chips.push(`<span class="claim-chip is-wait"><b>${esc(r.item_id)} ${esc(r.title)}</b><em>${esc(formatWait(r.seconds_remaining))}</em></span>`);
  }
  if (latest && !running && Number(latest.reconciled_count)) {
    const recIds = (latest.data && latest.data.reconciled_ids) || [];
    for (const id of recIds) chips.push(`<span class="claim-chip is-recon"><b>${esc(id)}</b><em>已对账</em></span>`);
  }
  claimDom.candidates.innerHTML = chips.join("");
  claimDom.button.disabled = busy;
  claimDom.button.classList.toggle("is-busy", running);
  claimDom.button.title = fallback ? "先全量扫描复核，再直接领取，不看广告" : "直接领取已完成奖励，不看广告";
  claimDom.label.textContent = running ? "领取中…" : busy ? "任务占用中…" : fallback ? "扫描并领取" : "一键领取已完成";
}

function plannerItemMeta(id) {
  const adv = overview && overview.adventure;
  return (adv && adv.items || []).find((x) => x.id === id) || { name: id, duration: "?" };
}

function plannerPlanned(info) {
  const plan = info && info.plan;
  return (plan && plan.steps || []).filter((s) => s.state === "planned")
    .map((s) => ({ item_id: s.item_id, priority: Number(s.priority) || 0, is_fallback: !!s.is_fallback }));
}

function plannerSettings() {
  return {
    auto_shutdown: plannerDom.autoShutdown.checked, preempt_coinfarm: plannerDom.preempt.checked,
    resume_interrupted: plannerDom.resume.checked, allow_fallback: plannerDom.allowFallback.checked,
  };
}

function plannerOptionsSignature(items) {
  return (items || []).map((it) => [it.id, it.name, it.duration, it.status, it.remaining_attempts ?? "", it.observed_at || ""].join(":")).join("|");
}

function plannerStatusText(status) {
  return { available: "可开始", exploring: "探险中", completed: "待领取", exhausted: "次数耗尽", locked: "未解锁", unknown: "待确认" }[status] || status || "待同步";
}

function plannerOptionLabel(it) {
  if (it.status === "available") return `可开始 · 余${it.remaining_attempts ?? "?"}次`;
  const status = { exploring: "探险中", completed: "待领取", exhausted: "今日次数耗尽", locked: "未解锁", unknown: "待确认" }[it.status] || it.status;
  return it.remaining_attempts == null ? status : `${status} · 余${it.remaining_attempts}次`;
}

function plannerMiniArt(it) {
  return it && it.icon_url ? `<span class="planner-mini-art"><img src="${esc(it.icon_url)}" alt=""></span>` : `<span class="planner-mini-placeholder">?</span>`;
}

function updatePlannerItemButton() {
  if (!plannerDom.itemText) return;
  const it = plannerSelectedItemId ? plannerItemMeta(plannerSelectedItemId) : null;
  if (!it || !plannerSelectedItemId) {
    plannerDom.itemText.innerHTML = `<span class="planner-mini-placeholder">?</span><span class="planner-plant-copy"><b>没有可用植物</b><small>等待探险状态同步</small></span>`;
    return;
  }
  const world = `${it.world_name || ""} · ${it.stage || it.title || ""}`;
  plannerDom.itemText.innerHTML = `${plannerMiniArt(it)}<span class="planner-plant-copy"><b>#${pad2(it.ordinal)} ${esc(it.name)}</b><small>${esc(world)} · ${esc(it.duration)} · ${esc(plannerOptionLabel(it))}</small></span>`;
  plannerDom.itemButton.title = `当前选择：#${pad2(it.ordinal)} ${it.name} · 点击打开分页植物选择器`;
}

function plannerPickerItems() {
  const items = overview && overview.adventure && overview.adventure.items || [];
  const q = plannerPicker.query.trim().toLowerCase();
  return items.slice().sort((a, b) => a.ordinal - b.ordinal).filter((it) => {
    if (plannerPicker.status !== "all" && it.status !== plannerPicker.status) return false;
    if (!q) return true;
    return [it.id, `#${it.ordinal}`, pad2(it.ordinal), it.name, it.display_name, it.title, it.world_name, it.stage, it.tab_label, it.status_label, plannerStatusText(it.status)].filter(Boolean).join(" ").toLowerCase().includes(q);
  });
}

function plannerPickCardHtml(it, selected) {
  const art = it.icon_url ? `<img src="${esc(it.icon_url)}" alt="${esc(it.name)}图标" loading="lazy">` : `<span class="planner-pick-placeholder">?</span>`;
  const attempts = it.remaining_attempts == null ? "次数待同步" : `剩余 ${it.remaining_attempts} 次`;
  return `<button type="button" class="planner-pick-card ${selected ? "is-selected" : ""}" data-pick-id="${esc(it.id)}" aria-pressed="${selected ? "true" : "false"}" title="选择 #${pad2(it.ordinal)} ${esc(it.name)}">
    <span class="planner-pick-art">${art}</span>
    <span class="planner-pick-copy">
      <span class="planner-pick-line"><span class="planner-pick-seq">#${pad2(it.ordinal)}</span><span class="planner-pick-name">${esc(it.name)}</span></span>
      <span class="planner-pick-world">${esc(it.world_name || "")} · ${esc(it.stage || it.title || "")}</span>
      <span class="planner-pick-badges"><span class="planner-pick-badge">${icon("clock")}${esc(it.duration || "时长未知")}</span><span class="planner-pick-badge">${esc(attempts)}</span></span>
      <span><span class="planner-pick-status is-${esc(it.status || "unknown")}">${esc(plannerOptionLabel(it))}</span></span>
    </span>
  </button>`;
}

function renderPlannerPicker() {
  if (!overview || !plannerDom.picker || plannerDom.picker.hidden) return;
  const all = overview.adventure && overview.adventure.items || [];
  const counts = { all: all.length };
  for (const it of all) counts[it.status] = (counts[it.status] || 0) + 1;
  const filters = [["all", "全部"], ["available", "可开始"], ["exploring", "探险中"], ["completed", "待领取"], ["exhausted", "次数耗尽"], ["locked", "未解锁"]];
  if (counts.unknown) filters.push(["unknown", "待确认"]);
  plannerDom.pickerFilters.innerHTML = filters.map(([key, label]) => `<button type="button" class="planner-pick-filter ${plannerPicker.status === key ? "is-active" : ""}" data-pick-filter="${key}" aria-pressed="${plannerPicker.status === key ? "true" : "false"}">${label}<b>${counts[key] || 0}</b></button>`).join("");
  const filtered = plannerPickerItems();
  const pages = Math.max(1, Math.ceil(filtered.length / PLANNER_PAGE_SIZE));
  plannerPicker.page = Math.max(1, Math.min(pages, plannerPicker.page));
  const start = (plannerPicker.page - 1) * PLANNER_PAGE_SIZE;
  const shown = filtered.slice(start, start + PLANNER_PAGE_SIZE);
  const selected = plannerSelectedItemId ? plannerItemMeta(plannerSelectedItemId) : null;
  plannerDom.pickerContext.textContent = plannerMode === "template"
    ? `模板：${plannerTemplateDraft && plannerTemplateDraft.name || "未命名"}`
    : "今日计划";
  plannerDom.pickerSummary.innerHTML = `共 <b>${filtered.length}</b> 项` + (selected ? ` · 已选 <b>#${pad2(selected.ordinal)} ${esc(selected.name)}</b>` : "");
  plannerDom.pickerGrid.innerHTML = shown.map((it) => plannerPickCardHtml(it, it.id === plannerSelectedItemId)).join("");
  plannerDom.pickerGrid.hidden = !shown.length;
  plannerDom.pickerEmpty.hidden = !!shown.length;
  plannerDom.pickerPageInfo.textContent = filtered.length ? `第 ${plannerPicker.page} / ${pages} 页 · ${start + 1}–${start + shown.length} / ${filtered.length} 项` : "没有匹配项";
  plannerDom.pickerPages.innerHTML = Array.from({ length: pages }, (_, i) => `<button type="button" class="planner-page-btn ${plannerPicker.page === i + 1 ? "is-active" : ""}" data-picker-page="${i + 1}" aria-label="第${i + 1}页" aria-current="${plannerPicker.page === i + 1 ? "page" : "false"}">${i + 1}</button>`).join("");
  plannerDom.pickerPrev.disabled = plannerPicker.page <= 1;
  plannerDom.pickerNext.disabled = plannerPicker.page >= pages;
}

function openPlannerPicker() {
  if (!overview) return;
  const all = (overview.adventure && overview.adventure.items || []).slice().sort((a, b) => a.ordinal - b.ordinal);
  plannerPicker.status = "all"; plannerPicker.query = ""; plannerDom.pickerSearch.value = "";
  const idx = all.findIndex((it) => it.id === plannerSelectedItemId);
  plannerPicker.page = idx >= 0 ? Math.floor(idx / PLANNER_PAGE_SIZE) + 1 : 1;
  plannerDom.picker.hidden = false;
  document.body.classList.add("planner-picker-open");
  renderPlannerPicker();
  plannerDom.pickerGrid.scrollTop = 0;
  plannerDom.pickerSearch.focus();
}

function closePlannerPicker(restoreFocus = true) {
  if (!plannerDom.picker || plannerDom.picker.hidden) return;
  plannerDom.picker.hidden = true;
  document.body.classList.remove("planner-picker-open");
  if (restoreFocus) plannerDom.itemButton.focus();
}

function choosePlannerItem(id) {
  if (!overview || !(overview.adventure.items || []).some((it) => it.id === id)) return;
  plannerSelectedItemId = id;
  closePlannerPicker();
  updatePlannerItemButton();
}

function plannerTemplateFromSaved(tpl) {
  if (!tpl) return { id: null, name: "", steps: [], settings: plannerTemplateDefaults() };
  return { id: tpl.id, name: tpl.name || "", steps: plannerTemplateCopyOf(tpl.steps || []), settings: { ...plannerTemplateDefaults(), ...(tpl.settings || {}) } };
}

function setPlannerTemplateDraft(tpl) {
  plannerTemplateDraft = plannerTemplateFromSaved(tpl);
  plannerTemplateDirty = false;
  plannerTemplateDeleteArmed = false;
  plannerTemplatesRenderedKey = "";
}

function markPlannerTemplateDirty() {
  plannerTemplateDirty = true;
  plannerTemplateDeleteArmed = false;
}

function plannerTemplateStepsForApi(steps) {
  return (steps || []).map((s) => ({ item_id: s.item_id, priority: Number(s.priority) || 0, is_fallback: !!s.is_fallback }));
}

function renderPlannerTemplateEditor(info) {
  if (!plannerTemplateDraft) setPlannerTemplateDraft(null);
  const templates = info.templates || [];
  const draft = plannerTemplateDraft;
  const key = [draft.id || "", ...templates.map((t) => [t.id, t.name, t.updated_at, t.steps && t.steps.length].join(":"))].join("|");
  if (key !== plannerTemplatesRenderedKey || plannerDom.templateSelect.options.length !== templates.length + (draft.id ? 0 : 1)) {
    plannerDom.templateSelect.innerHTML = (draft.id ? "" : `<option value="">（新模板 · 尚未保存）</option>`) + templates.map((t) => `<option value="${esc(t.id)}">${esc(t.name)} · ${t.steps.length}步</option>`).join("");
    plannerTemplatesRenderedKey = key;
  }
  plannerDom.templateSelect.value = draft.id || "";
  plannerDom.templateSelect.disabled = !templates.length && !draft.id;
  if (document.activeElement !== plannerDom.templateName) plannerDom.templateName.value = draft.name;
  const stepsCount = draft.steps.length;
  plannerDom.templateState.textContent = draft.id
    ? (plannerTemplateDirty ? "● 有未保存修改" : `已保存 · ${stepsCount}步`)
    : (plannerTemplateDirty ? "● 新模板 · 尚未保存" : "新模板 · 请配置并保存");
  plannerDom.templateState.className = `tpl-edit-state ${plannerTemplateDirty ? "is-dirty" : draft.id ? "is-saved" : ""}`;
  plannerDom.templateSave.disabled = !draft.name.trim();
  plannerDom.templateSaveAs.disabled = !draft.name.trim();
  plannerDom.templateDiscard.disabled = !plannerTemplateDirty;
  plannerDom.templateDelete.disabled = !draft.id;
  plannerDom.templateDelete.textContent = plannerTemplateDeleteArmed ? "再点一次确认删除" : "删除模板";
  const unsaved = !draft.id || plannerTemplateDirty;
  plannerDom.templateApplyStart.disabled = unsaved;
  plannerDom.templateApplyDraft.disabled = unsaved;
  plannerDom.templateApplyStart.title = plannerTemplateDirty ? "请先保存模板修改，再套用" : "生成今日计划并立即启动自动周期";
  plannerDom.templateApplyDraft.title = plannerTemplateDirty ? "请先保存模板修改，再套用" : "只生成今日计划草稿，检查后再手动开始";
}

function copyTodayPlanToTemplate() {
  if (plannerTemplateDirty) { toast("当前模板有未保存修改，请先保存或点“放弃修改”。", "error"); return; }
  const info = overview && overview.adventure_planning || {};
  const plan = info.plan;
  const steps = (plan && plan.steps || []).filter((s) => s.state !== "cancelled").map((s) => ({ item_id: s.item_id, priority: Number(s.priority) || 0, is_fallback: !!s.is_fallback }));
  if (!steps.length) { toast("今日计划还没有可复制的步骤。", "error"); return; }
  plannerTemplateDraft = { id: null, name: "我的每日探险配置", steps, settings: { ...plannerTemplateDefaults(), ...(plan.settings || {}) } };
  plannerTemplateDeleteArmed = false;
  plannerTemplateDirty = true;
  plannerTemplatesRenderedKey = "";
  toast(`已从今日计划复制 ${steps.length} 步到模板草稿；可改名称/顺序/次数/开关，保存后即可反复套用。`, "success");
  renderPlanner();
}

async function savePlannerTemplate(asCopy = false) {
  if (!plannerTemplateDraft) return;
  const draft = plannerTemplateDraft;
  const name = String(draft.name || "").trim();
  if (!name) { toast("请填写模板名称。", "error"); plannerDom.templateName.focus(); return; }
  const saveName = asCopy ? `${name} 副本`.slice(0, 40) : name;
  const payload = { name: saveName, steps: plannerTemplateStepsForApi(draft.steps), settings: { ...draft.settings } };
  if (!asCopy && draft.id) payload.id = draft.id;
  try {
    const data = await api("/api/adventure-plan-templates/save", { method: "POST", body: JSON.stringify(payload) });
    setPlannerTemplateDraft(data.template);
    plannerApplyNotice = `已${asCopy ? "另存副本" : "保存"}每日模板「${data.template.name}」：${data.template.steps.length}步；不会改变正在执行的今日计划。`;
    toast(plannerApplyNotice, "success");
    await refreshData(true);
  } catch (err) { toast(err.message, "error"); }
}

async function applyPlannerTemplate(start) {
  if (!plannerTemplateDraft || !plannerTemplateDraft.id) { toast("请先保存模板，再套用到今日。", "error"); return; }
  if (plannerTemplateDirty) { toast("模板有未保存修改，请先点“保存模板”再套用。", "error"); return; }
  try {
    toast(start ? "正在按今日可用次数套用模板并启动…" : "正在按今日可用次数生成今日草稿…", "info");
    const data = await api("/api/adventure-plan-templates/apply", { method: "POST", body: JSON.stringify({ id: plannerTemplateDraft.id, start: !!start }) });
    let msg = data.summary || "模板已套用。";
    if (data.adjustments && data.adjustments.length) msg += "\n" + data.adjustments.map((a) => `· ${a.name}：模板想要${a.requested}次，今日只排${a.applied}次（${a.reason}）`).join("\n");
    plannerApplyNotice = msg;
    plannerMode = "today";
    plannerTemplateDeleteArmed = false;
    toast(start ? `模板「${data.template_name}」已套用并启动，今日计划 ${data.plan.steps.length} 步。` : `模板「${data.template_name}」已套用为今日草稿，请检查后开始。`, "success");
    await refreshData(true);
  } catch (err) { toast(err.message, "error"); }
}

async function deletePlannerTemplate() {
  if (!plannerTemplateDraft || !plannerTemplateDraft.id) return;
  if (!plannerTemplateDeleteArmed) { plannerTemplateDeleteArmed = true; renderPlanner(); return; }
  const id = plannerTemplateDraft.id;
  const name = plannerTemplateDraft.name;
  try {
    const data = await api("/api/adventure-plan-templates/delete", { method: "POST", body: JSON.stringify({ id }) });
    setPlannerTemplateDraft(null);
    plannerApplyNotice = `已删除每日模板「${name}」；已经套用生成的今日计划保留不变。`;
    toast(plannerApplyNotice, "success");
    await refreshData(true);
    const remaining = overview && overview.adventure_planning && overview.adventure_planning.templates || [];
    if (remaining.length) setPlannerTemplateDraft(remaining[0]);
    renderPlanner();
  } catch (err) { toast(err.message, "error"); plannerTemplateDeleteArmed = false; renderPlanner(); }
}

function setPlannerMode(mode) {
  plannerMode = mode === "template" ? "template" : "today";
  if (plannerMode === "template" && !plannerTemplateDraft) {
    const templates = overview && overview.adventure_planning && overview.adventure_planning.templates || [];
    setPlannerTemplateDraft(templates[0] || null);
  }
  plannerTemplateDeleteArmed = false;
  renderPlanner();
}

function renderPlanner() {
  if (!overview || !plannerDom.status) return;
  const info = overview.adventure_planning || {};
  const plan = info.plan;
  const adv = overview.adventure || {};
  const plannerItems = (adv.items || []).slice().sort((a, b) => a.ordinal - b.ordinal);
  plannerItemsSignature = plannerOptionsSignature(plannerItems);
  if (!plannerSelectedItemId || !plannerItems.some((it) => it.id === plannerSelectedItemId)) {
    const firstAvailable = plannerItems.find((it) => it.status === "available") || plannerItems[0];
    plannerSelectedItemId = firstAvailable ? firstAvailable.id : null;
  }
  updatePlannerItemButton();
  if (plannerDom.picker && !plannerDom.picker.hidden) renderPlannerPicker();
  if (plannerDom.dataNote) {
    const sync = adv.last_sync || {};
    plannerDom.dataNote.textContent = sync.at ? `状态同步 ${formatTime(sync.at, true)}` : "等待状态同步";
  }
  const labels = { planning: ["待启动", "is-idle"], active: ["运行中", "is-active"], paused: ["已暂停派发", "is-warn"],
    needs_attention: ["需处理", "is-warn"], completed: ["已完成", "is-good"], cancelled: ["已取消", "is-idle"] };
  const st = plan ? (labels[plan.status] || [plan.status, "is-idle"]) : ["无计划", "is-idle"];
  plannerDom.status.textContent = st[0];
  plannerDom.status.className = `planner-status ${st[1]}`;
  plannerDom.applyNotice.hidden = !plannerApplyNotice;
  plannerDom.applyNotice.textContent = plannerApplyNotice;
  const isTemplate = plannerMode === "template";
  plannerDom.modeToday.classList.toggle("is-active", !isTemplate);
  plannerDom.modeTemplate.classList.toggle("is-active", isTemplate);
  plannerDom.modeToday.setAttribute("aria-selected", String(!isTemplate));
  plannerDom.modeTemplate.setAttribute("aria-selected", String(isTemplate));
  plannerDom.templatePane.hidden = !isTemplate;
  plannerDom.templateCount.textContent = `${(info.templates || []).length} 套`;
  if (isTemplate && !plannerTemplateDraft) setPlannerTemplateDraft(null);
  const settings = isTemplate ? plannerTemplateDraft.settings : (plan && plan.settings || { auto_shutdown: true, preempt_coinfarm: true, resume_interrupted: true, allow_fallback: true });
  plannerDom.autoShutdown.checked = settings.auto_shutdown !== false;
  plannerDom.preempt.checked = settings.preempt_coinfarm !== false;
  plannerDom.resume.checked = settings.resume_interrupted !== false;
  plannerDom.allowFallback.checked = settings.allow_fallback !== false;
  const state = info.scheduler || {};
  const phases = { idle: "空闲", queued: "已排入设备任务", running: "正在执行自动周期", waiting: "等待下一到期时间",
    waiting_retry: "到期未完成，准备重查", preempt_requested: "等待金币安全暂停", paused: "已暂停派发", completed: "计划全部完成", needs_attention: "需人工处理" };
  const phaseText = phases[state.phase] || "等待指令";
  plannerDom.scheduler.textContent = phaseText + (state.next_wake_at ? ` · ${formatTime(state.next_wake_at, true)}` : "");
  const actionsEl = plannerDom.start.closest(".planner-actions");
  const runsEl = plannerDom.runs.closest(".planner-runs");
  if (isTemplate) {
    renderPlannerTemplateEditor(info);
    const draft = plannerTemplateDraft;
    plannerDom.modeNote.textContent = draft.id ? draft.name || "未命名模板" : "新模板";
    plannerDom.modeNote.classList.add("is-template");
    plannerDom.power.textContent = "";
    plannerDom.next.textContent = "模板不影响今日计划。";
    const steps = draft.steps || [];
    plannerDom.steps.innerHTML = steps.length ? steps.map((s, i) => {
      const meta = plannerItemMeta(s.item_id);
      return `<div class="planner-step ${s.is_fallback ? "is-fallback" : ""}">
        <span class="planner-step-seq">${pad2(i + 1)}</span>
        <span class="planner-step-name">${esc(s.name || meta.name || s.item_id)}<small>${esc(meta.duration || "?")}</small></span>
        <span class="planner-step-prio">P${s.priority}${s.is_fallback ? " · 补位" : ""}</span>
        <span class="planner-step-state">模板</span>
        <span class="planner-step-btns"><button type="button" data-planner-move="up" data-step-id="${i}" ${i <= 0 ? "disabled" : ""} title="上移">↑</button><button type="button" data-planner-move="down" data-step-id="${i}" ${i >= steps.length - 1 ? "disabled" : ""} title="下移">↓</button><button type="button" data-planner-delete="${i}" title="从模板移除这一份">×</button></span>
      </div>`;
    }).join("") : `<p class="planner-empty">暂无步骤</p>`;
    actionsEl.hidden = true;
    runsEl.hidden = true;
    return;
  }
  plannerDom.modeNote.textContent = plan && plan.settings && plan.settings.template_name
    ? `模板：${plan.settings.template_name}` : "今日计划";
  plannerDom.modeNote.classList.remove("is-template");
  actionsEl.hidden = false;
  runsEl.hidden = false;
  plannerDom.power.textContent = info.sleep_guard_active ? "防睡眠已开启" : "";
  if (plan && plan.status === "needs_attention") {
    plannerDom.next.textContent = `需处理：${settings.last_error || "自动周期未完成"}`;
  } else if (plan && ["active", "paused"].includes(plan.status) && state.next_wake_at) {
    plannerDom.next.textContent = `下次操作：${formatTime(state.next_wake_at, true)} · ${phaseText}`;
  } else if (plan && plan.status === "completed") {
    plannerDom.next.textContent = "计划已完成。";
  } else if (plan && plan.status === "cancelled") {
    plannerDom.next.textContent = "计划已取消。";
  } else {
    plannerDom.next.textContent = plan && plan.status === "planning" && plan.steps && plan.steps.length ? `草稿 ${plan.steps.length} 步` : "暂无计划";
  }
  const steps = plan && plan.steps || [];
  const planned = steps.filter((s) => s.state === "planned");
  const stepState = { planned: ["待命", ""], active: ["已出发", "is-active"], done: ["已完成", "is-done"], cancelled: ["已取消", "is-done"] };
  plannerDom.steps.innerHTML = steps.length ? steps.map((s) => {
    const editable = s.state === "planned";
    const pi = planned.findIndex((x) => x.id === s.id);
    const ss = stepState[s.state] || [s.state, ""];
    return `<div class="planner-step ${s.is_fallback ? "is-fallback" : ""} ${ss[1]}">
      <span class="planner-step-seq">${String(planned.includes(s) ? pi + 1 : "·").padStart(2, "0")}</span>
      <span class="planner-step-name">${esc(s.name || s.item_id)}<small>${esc(s.duration || "?")}</small></span>
      <span class="planner-step-prio">P${s.priority}${s.is_fallback ? " · 补位" : ""}</span>
      <span class="planner-step-state">${esc(ss[0])}</span>
      <span class="planner-step-btns"><button type="button" data-planner-move="up" data-step-id="${s.id}" ${!editable || pi <= 0 ? "disabled" : ""} title="上移">↑</button><button type="button" data-planner-move="down" data-step-id="${s.id}" ${!editable || pi >= planned.length - 1 ? "disabled" : ""} title="下移">↓</button><button type="button" data-planner-delete="${s.id}" ${!editable ? "disabled" : ""} title="移除待命步骤">×</button></span>
    </div>`;
  }).join("") : `<p class="planner-empty">暂无步骤</p>`;
  const runLabels = { starting: "准备中", exploring: "探险中", due: "到期待领取", claiming: "领取中", claimed: "已领取", reconciled: "已对账关闭", failed: "失败", cancelled: "已取消" };
  const runs = info.recent_runs || [];
  plannerDom.runs.innerHTML = runs.length ? runs.slice(0, 12).map((r) => `<span class="planner-run-chip is-${esc(r.status)}"><b>${esc(plannerItemMeta(r.item_id).name)}</b>${esc(runLabels[r.status] || r.status)} · ${esc(formatTime(r.claimed_at || r.finished_at || r.due_at, true))}${r.source === "adopted_local_estimate" ? " · 历史接管" : ""}</span>`).join("") : `<span class="planner-empty">暂无运行记录</span>`;
  const status = plan && plan.status;
  plannerDom.start.disabled = !plan || !planned.length || status === "active";
  plannerDom.pause.disabled = status !== "active";
  plannerDom.resumePlan.disabled = !["paused", "needs_attention"].includes(status);
  plannerDom.cancel.disabled = !["planning", "active", "paused", "needs_attention"].includes(status);
}

async function plannerSave(steps, message) {
  try {
    await api("/api/adventure-plans/save", { method: "POST", body: JSON.stringify({ steps, settings: plannerSettings() }) });
    if (message) toast(message, "success");
    await refreshData(true);
  } catch (err) { toast(err.message, "error"); await refreshData(true); }
}

async function plannerAction(action, message) {
  const info = overview && overview.adventure_planning || {};
  const plan = info.plan;
  if (!plan) { toast("还没有探险计划。", "error"); return; }
  try {
    await api(`/api/adventure-plans/${action}`, { method: "POST", body: JSON.stringify({ plan_id: plan.id }) });
    toast(message, "success");
    await refreshData(false);
  } catch (err) { toast(err.message, "error"); await refreshData(true); }
}

function renderAll() {
  if (!overview) return;
  renderHeader();
  renderUpdateButton();
  renderStats();
  renderFilters();
  buildWorldOptions();
  dom.worldFilter.value = currentWorld;
  renderWorlds(false);
  renderSelection();
  renderCoinfarm();
  renderCoinfarmTask();
  renderClaim();
  renderPlanner();
  renderSignin();
  renderFriendLike();
  renderCourtyard();
  if (activityTasks.length) renderActivityList();
  if (dom.loginPicker && !dom.loginPicker.hidden) renderLoginPicker();
}

async function refreshData(silent = true) {
  if (refreshing) return;
  refreshing = true;
  try {
    const data = await api("/api/overview");
    overview = data;
    setOnline(true);
    // 清理已经不可选中的勾选项（状态被任务或外部操作改变）。
    const byId = new Map(data.adventure.items.map((i) => [i.id, i]));
    for (const id of [...selected]) {
      if (!byId.get(id) || !byId.get(id).selectable) selected.delete(id);
    }
    if (currentWorld !== "all" && !data.adventure.worlds.some((w) => w.id === currentWorld)) currentWorld = "all";
    if (data.active_task) {
      lastTaskView = data.active_task;
      trackedTaskId = data.active_task.id;
      finalizedTaskId = null;
    } else if (data.tasks && data.tasks.length) {
      const newest = data.tasks[0];
      if (newest.id !== finalizedTaskId || newest.id !== trackedTaskId) {
        try {
          const detail = await api(`/api/tasks/${newest.id}`);
          lastTaskView = detail.task;
          trackedTaskId = newest.id;
          finalizedTaskId = newest.id;
        } catch (err) { /* 保留已有日志视图 */ }
      }
    }
    renderAll();
    if (currentView === "activity") await syncActivityLive();
  } catch (err) {
    setOnline(false);
    if (!silent) toast(err.message, "error");
  } finally {
    refreshing = false;
  }
}

function toggleSelect(id) {
  if (!overview) return;
  const item = overview.adventure.items.find((x) => x.id === id);
  if (!item || !item.selectable) return;
  if (selected.has(id)) selected.delete(id); else selected.add(id);
  renderWorlds(true);
  renderSelection();
  renderStats();
}

async function submitTask(path, body, successMessage) {
  try {
    const result = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
    trackedTaskId = null;
    finalizedTaskId = null;
    toast(successMessage || "任务已加入串行队列", "success");
    await refreshData(false);
  } catch (err) {
    toast(err.message, "error");
    await refreshData(true);
  }
}

async function requestScan() {
  if (!overview || overview.active_task) return;
  await submitTask("/api/adventures/refresh", {}, "已开始只读扫描；每个页签的进度会实时写入执行流水。");
}

async function requestClaim() {
  if (!overview || overview.active_task) return;
  const info = (overview.adventure && overview.adventure.reward_claim) || {};
  claimDom.button.disabled = true;
  const msg = info.fallback_required
    ? "已提交：检测到来源未知的探险，将先全量扫描复核，再直接领取真实已完成的奖励（不看广告）。"
    : info.due_candidates && info.due_candidates.length
      ? `已提交：按时间预测优先定位 ${info.due_candidates.length} 个到期位置，直接领取，不看广告。`
      : "已提交：当前预测暂无到期项，任务会快速确认并报告下一项预计完成时间。";
  await submitTask("/api/adventures/claim", {}, msg);
}

async function requestStart() {
  if (!overview || overview.active_task) return;
  const adv = overview.adventure;
  const items = [...selected].map((id) => adv.items.find((x) => x.id === id)).filter(Boolean).sort((a, b) => a.ordinal - b.ordinal);
  if (!items.length) return;
  if (items.length > adv.idle_squads) { toast("所选项目超过空闲小队数量。", "error"); return; }
  dom.btnStart.disabled = true;
  try {
    const res = await api("/api/adventures/run", { method: "POST", body: JSON.stringify({ item_ids: items.map((x) => x.id) }) });
    selected.clear();
    worldSig = "";
    trackedTaskId = null;
    finalizedTaskId = null;
    toast(`已提交 ${items.length} 项探险任务，正在排队。`, "success");
    await refreshData(false);
  } catch (err) {
    toast(err.message, "error");
    await refreshData(true);
  }
}

async function requestCancel() {
  if (!overview || !overview.active_task) return;
  const id = overview.active_task.id;
  try {
    await api(`/api/tasks/${id}/cancel`, { method: "POST", body: "{}" });
    toast("已发送停止请求；当前原子步骤结束后停下，已完成的动作不会回滚。", "info");
    await refreshData(false);
  } catch (err) { toast(err.message, "error"); }
}

async function requestCoinfarmStart() {
  if (!overview || overview.active_task) return;
  if (!Number.isInteger(selectedRounds) || selectedRounds < 0 || selectedRounds > CF_MAX_ROUNDS) {
    toast(`自定义轮数请输入 1–${CF_MAX_ROUNDS} 之间的整数；连续刷请点“连续刷·手动停”。`, "error");
    if (overview) renderCoinfarm();
    return;
  }
  cfDom.start.disabled = true;
  const shutdownAfter = !!cfDom.shutdownAfter.checked;
  const manualLineup = cfDom.manualLineup.checked;
  const plan = selectedRounds === 0 ? "连续刷至手动停止" : `计划完成 ${selectedRounds} 轮`;
  const guide = manualLineup ? "请等到出现「等待人工选卡」提示，再到模拟器选卡并点右下角「开始战斗」。" : "";
  const msg = `金币工坊已启动，${plan}。${guide}${shutdownAfter ? "正常结束回地图后将关闭游戏和 MuMu 模拟器。" : ""}`;
  await submitTask("/api/coinfarm/run", { rounds: selectedRounds, shutdown_after: shutdownAfter, manual_lineup: manualLineup }, msg);
}

async function requestCoinfarmCancel() {
  const active = overview && overview.active_task;
  if (!active || active.feature !== "coinfarm") return;
  try {
    await api(`/api/tasks/${active.id}/cancel`, { method: "POST", body: "{}" });
    toast(waitingForManualLineup(active) ? "已请求停止选卡，请等待自动返回地图。" : "已请求停止，当前轮金币读数稳定后将暂停并返回功夫世界地图。", "info");
    await refreshData(false);
  } catch (err) { toast(err.message, "error"); await refreshData(true); }
}

async function saveCoinfarmTiming(trial) {
  const ms = Number(cfDom.tapGap.value);
  if (!Number.isFinite(ms) || ms < 12 || ms > 120) {
    toast("点击间隔必须是 12 到 120 之间的毫秒数，例如 18 或 52。", "error");
    return;
  }
  timingBusy = true;
  if (overview) renderCoinfarm();
  try {
    const data = await api("/api/coinfarm/timing", { method: "POST", body: JSON.stringify({ tap_gap_ms: ms, trial: trial === true }) });
    timingDirty = false;
    toast(trial ? `已保存 ${data.tap_gap_ms}ms，并提交 1 轮试跑；完成后看本栏结果。` : `已保存本机种植节奏 ${data.tap_gap_ms}ms。`, "success");
    await refreshData(false);
  } catch (err) { toast(err.message, "error"); }
  finally { timingBusy = false; if (overview) renderCoinfarm(); }
}

async function requestSignin() {
  if (!overview || overview.active_task) return;
  signinDom.button.disabled = true;
  await submitTask("/api/signin/run", {}, "已提交每日签到：只领一次，先定位入口与今日高亮框；未知交互停手留证。");
}

async function requestFriendLike() {
  if (!overview || overview.active_task) return;
  friendLikeDom.button.disabled = true;
  await submitTask("/api/friend-like/run", {}, "已提交好友点赞：稳定主页 → 日常 → 好友 → 一键点赞；可点才点，已变灰不重复，完成后确认回主界面。");
}

async function requestCourtyard() {
  if (!overview || overview.active_task) return;
  courtyardDom.button.disabled = true;
  await submitTask("/api/courtyard/run", {}, "已提交创意庭院签到：主界面→竞技→矩形框内实时定位创意庭院→读取游玩币/创作币→右上角×返回主页。");
}

function resetFilters() {
  currentFilter = "all"; currentWorld = "all"; searchTerm = ""; dom.search.value = "";
  renderAll();
}

function bindEvents() {
  dom.btnRefresh.addEventListener("click", requestScan);
  dom.btnUpdate.addEventListener("click", checkForUpdates);
  dom.btnDiag.addEventListener("click", exportDiagnostics);
  cfDom.saveTiming.addEventListener("click", () => saveCoinfarmTiming(false));
  cfDom.trialTiming.addEventListener("click", () => saveCoinfarmTiming(true));
  cfDom.tapGap.addEventListener("input", () => { timingDirty = true; });
  dom.btnOpenGame.addEventListener("click", () => {
    if (overview && overview.active_task) return;
    openLoginPicker();
  });
  if (dom.loginMethods) {
    dom.loginMethods.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-login-method]");
      if (!btn || btn.disabled) return;
      loginChoice = btn.dataset.loginMethod;
      renderLoginPicker();
      const picked = [...dom.loginMethods.querySelectorAll("[data-login-method]")]
        .find((el) => el.dataset.loginMethod === loginChoice);
      if (picked) picked.focus();
    });
    dom.loginConfirm.addEventListener("click", confirmLoginPicker);
    dom.loginCancel.addEventListener("click", () => closeLoginPicker());
    dom.loginClose.addEventListener("click", () => closeLoginPicker());
    dom.loginPicker.addEventListener("click", (e) => {
      if (e.target === dom.loginPicker && !loginSubmitBusy) closeLoginPicker();
    });
  }
  dom.btnStart.addEventListener("click", requestStart);
  adventureTabBoard = $("#advTabBoard");
  adventureTabPlanner = $("#advTabPlanner");
  if (adventureTabBoard) adventureTabBoard.addEventListener("click", () => setAdventureTab("board"));
  if (adventureTabPlanner) adventureTabPlanner.addEventListener("click", () => setAdventureTab("planner"));
  const openCurrentActivity = () => openActivityById((overview && overview.active_task && overview.active_task.id) || (lastTaskView && lastTaskView.id) || null);
  const advOpenActivity = $("#advOpenActivity");
  if (advOpenActivity) advOpenActivity.addEventListener("click", openCurrentActivity);
  if (cfDom.openActivity) cfDom.openActivity.addEventListener("click", openCurrentActivity);
  if (activityDom.reload) activityDom.reload.addEventListener("click", async () => {
    activityListSignature = "";
    await loadActivityTasks();
    if (currentView === "activity" && !activityDetail) ensureActivityLoaded();
  });
  if (activityDom.filters) activityDom.filters.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-activity-feature]");
    if (!btn) return;
    activityFeature = btn.dataset.activityFeature || "all";
    renderActivityList();
  });
  if (activityDom.list) activityDom.list.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-activity-task]");
    if (btn) openActivityTask(btn.dataset.activityTask);
  });
  if (activityDom.search) activityDom.search.addEventListener("input", () => {
    activityLogQuery = activityDom.search.value || "";
    activityAutoFollow = false;
    renderActivityLog(false);
  });
  if (activityDom.onlyProblems) activityDom.onlyProblems.addEventListener("change", () => {
    activityOnlyProblems = activityDom.onlyProblems.checked;
    activityAutoFollow = false;
    renderActivityLog(false);
  });
  if (activityDom.log) activityDom.log.addEventListener("scroll", () => {
    const nearBottom = activityDom.log.scrollHeight - activityDom.log.scrollTop - activityDom.log.clientHeight < 32;
    if (nearBottom !== activityAutoFollow) {
      activityAutoFollow = nearBottom;
      if (activityDom.followLatest) {
        activityDom.followLatest.classList.toggle("is-active", activityAutoFollow);
        activityDom.followLatest.setAttribute("aria-pressed", String(activityAutoFollow));
        activityDom.followLatest.textContent = activityAutoFollow ? "正在跟随最新" : "跟随最新";
      }
    }
  });
  if (activityDom.followLatest) activityDom.followLatest.addEventListener("click", () => {
    activityAutoFollow = true;
    activityDom.log.scrollTop = activityDom.log.scrollHeight;
    activityDom.followLatest.classList.add("is-active");
    activityDom.followLatest.setAttribute("aria-pressed", "true");
    activityDom.followLatest.textContent = "正在跟随最新";
  });
  if (activityDom.copyLog) activityDom.copyLog.addEventListener("click", copyActivityLog);
  if (activityDom.cancel) activityDom.cancel.addEventListener("click", requestCancel);
  claimDom.button.addEventListener("click", requestClaim);
  plannerDom.modeToday.addEventListener("click", () => { if (plannerMode !== "today") setPlannerMode("today"); });
  plannerDom.modeTemplate.addEventListener("click", () => { if (plannerMode !== "template") setPlannerMode("template"); });
  plannerDom.itemButton.addEventListener("click", openPlannerPicker);
  plannerDom.pickerClose.addEventListener("click", () => closePlannerPicker());
  plannerDom.pickerDone.addEventListener("click", () => closePlannerPicker());
  plannerDom.picker.addEventListener("click", (e) => { if (e.target === plannerDom.picker) closePlannerPicker(); });
  plannerDom.pickerSearch.addEventListener("input", () => { plannerPicker.query = plannerDom.pickerSearch.value; plannerPicker.page = 1; renderPlannerPicker(); });
  plannerDom.pickerFilters.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-pick-filter]");
    if (!btn) return;
    plannerPicker.status = btn.dataset.pickFilter; plannerPicker.page = 1; renderPlannerPicker();
  });
  plannerDom.pickerGrid.addEventListener("click", (e) => {
    const card = e.target.closest("[data-pick-id]");
    if (card) choosePlannerItem(card.dataset.pickId);
  });
  plannerDom.pickerPages.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-picker-page]");
    if (!btn) return;
    plannerPicker.page = Number(btn.dataset.pickerPage) || 1;
    renderPlannerPicker(); plannerDom.pickerGrid.scrollTop = 0;
  });
  plannerDom.pickerPrev.addEventListener("click", () => { plannerPicker.page -= 1; renderPlannerPicker(); plannerDom.pickerGrid.scrollTop = 0; });
  plannerDom.pickerNext.addEventListener("click", () => { plannerPicker.page += 1; renderPlannerPicker(); plannerDom.pickerGrid.scrollTop = 0; });
  plannerDom.templateName.addEventListener("input", () => {
    if (!plannerTemplateDraft) return;
    plannerTemplateDraft.name = plannerDom.templateName.value;
    markPlannerTemplateDirty();
    renderPlannerTemplateEditor(overview.adventure_planning || {});
  });
  plannerDom.templateSelect.addEventListener("change", () => {
    if (plannerTemplateDirty) {
      toast("当前模板有未保存修改，请先保存或点“放弃修改”，再切换模板。", "error");
      plannerDom.templateSelect.value = plannerTemplateDraft && plannerTemplateDraft.id || "";
      return;
    }
    const tpl = (overview.adventure_planning.templates || []).find((t) => t.id === plannerDom.templateSelect.value);
    setPlannerTemplateDraft(tpl || null);
    renderPlanner();
  });
  plannerDom.templateNew.addEventListener("click", () => {
    if (plannerTemplateDirty) { toast("当前模板有未保存修改，请先保存或点“放弃修改”，再新建模板。", "error"); return; }
    setPlannerTemplateDraft(null);
    renderPlanner();
  });
  plannerDom.templateCopy.addEventListener("click", copyTodayPlanToTemplate);
  plannerDom.templateSave.addEventListener("click", () => savePlannerTemplate(false));
  plannerDom.templateSaveAs.addEventListener("click", () => savePlannerTemplate(true));
  plannerDom.templateDiscard.addEventListener("click", () => {
    if (!plannerTemplateDirty) return;
    const saved = plannerTemplateDraft && plannerTemplateDraft.id
      ? (overview.adventure_planning.templates || []).find((t) => t.id === plannerTemplateDraft.id) : null;
    setPlannerTemplateDraft(saved || null);
    renderPlanner();
    toast(saved ? "已放弃未保存修改，恢复为已保存模板。" : "已放弃未保存的新模板。", "info");
  });
  plannerDom.templateDelete.addEventListener("click", deletePlannerTemplate);
  plannerDom.templateApplyStart.addEventListener("click", () => applyPlannerTemplate(true));
  plannerDom.templateApplyDraft.addEventListener("click", () => applyPlannerTemplate(false));
  plannerDom.add.addEventListener("click", async () => {
    const info = overview && overview.adventure_planning || {};
    const count = Number(plannerDom.count.value);
    if (!Number.isInteger(count) || count < 1 || count > 30) { toast("加入次数请输入1–30的整数。", "error"); return; }
    if (!plannerSelectedItemId) { toast("请先从分页图鉴选择目标植物。", "error"); return; }
    if (plannerMode === "template") {
      if (!plannerTemplateDraft) setPlannerTemplateDraft(null);
      const meta = plannerItemMeta(plannerSelectedItemId);
      for (let i = 0; i < count; i++) plannerTemplateDraft.steps.push({ item_id: plannerSelectedItemId, priority: Number(plannerDom.priority.value), is_fallback: plannerDom.fallback.checked, name: meta.name, duration_seconds: meta.duration_seconds });
      markPlannerTemplateDirty();
      renderPlanner();
      toast(`已向模板草稿加入 ${count} 次 ${meta.name}；记得点“保存模板”。`, "info");
      return;
    }
    const steps = plannerPlanned(info);
    for (let i = 0; i < count; i++) steps.push({ item_id: plannerSelectedItemId, priority: Number(plannerDom.priority.value), is_fallback: plannerDom.fallback.checked });
    await plannerSave(steps, `已加入 ${count} 次 ${plannerItemMeta(plannerSelectedItemId).name}；相同植物会自动串行等待。`);
  });
  plannerDom.recommend.addEventListener("click", async () => {
    const info = overview && overview.adventure_planning || {};
    if (plannerMode === "template") {
      if (!plannerTemplateDraft || !plannerTemplateDraft.steps.length) { toast("先向模板草稿加入至少一个步骤。", "error"); return; }
      try {
        const data = await api("/api/adventure-plans/recommend", { method: "POST", body: JSON.stringify({ steps: plannerTemplateStepsForApi(plannerTemplateDraft.steps) }) });
        plannerTemplateDraft.steps = data.steps;
        markPlannerTemplateDirty();
        renderPlanner();
        toast("已按推荐规则重排模板草稿：优先级优先，同优先级长耗时先派；保存模板后生效。", "success");
      } catch (err) { toast(err.message, "error"); }
      return;
    }
    const steps = plannerPlanned(info);
    if (!steps.length) { toast("先加入至少一个待命步骤。", "error"); return; }
    try {
      const data = await api("/api/adventure-plans/recommend", { method: "POST", body: JSON.stringify({ steps }) });
      await plannerSave(data.steps, "已按推荐规则重排：优先级优先，同优先级长耗时先派；仍可手动↑↓覆盖。");
    } catch (err) { toast(err.message, "error"); }
  });
  plannerDom.steps.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-planner-move],[data-planner-delete]");
    if (!btn || btn.disabled) return;
    if (plannerMode === "template") {
      if (!plannerTemplateDraft) return;
      const steps = plannerTemplateDraft.steps;
      if (btn.dataset.plannerDelete !== undefined) {
        const index = Number(btn.dataset.plannerDelete);
        if (index >= 0 && index < steps.length) steps.splice(index, 1);
      } else {
        const index = Number(btn.dataset.stepId);
        const target = btn.dataset.plannerMove === "up" ? index - 1 : index + 1;
        if (index >= 0 && target >= 0 && target < steps.length) [steps[index], steps[target]] = [steps[target], steps[index]];
      }
      markPlannerTemplateDirty();
      renderPlanner();
      return;
    }
    const info = overview && overview.adventure_planning || {};
    let steps = plannerPlanned(info);
    if (btn.dataset.plannerDelete) {
      // planned map与数据库一一对应；删除项优先用后端当前planned顺序定位。
      const index = info.plan.steps.filter((s) => s.state === "planned").findIndex((s) => String(s.id) === btn.dataset.plannerDelete);
      if (index >= 0) steps.splice(index, 1);
      await plannerSave(steps, "已移除该待命步骤。");
      return;
    }
    const ordered = info.plan.steps.filter((s) => s.state === "planned");
    const index = ordered.findIndex((s) => String(s.id) === btn.dataset.stepId);
    const target = btn.dataset.plannerMove === "up" ? index - 1 : index + 1;
    if (index < 0 || target < 0 || target >= steps.length) return;
    [steps[index], steps[target]] = [steps[target], steps[index]];
    await plannerSave(steps, "顺序已保存；下一次派发立即按新顺序执行，已出发的不撤回。");
  });
  for (const box of [plannerDom.autoShutdown, plannerDom.preempt, plannerDom.resume, plannerDom.allowFallback]) {
    box.addEventListener("change", async () => {
      if (plannerMode === "template") {
        if (!plannerTemplateDraft) return;
        const keys = { plannerAutoShutdown: "auto_shutdown", plannerPreempt: "preempt_coinfarm", plannerResume: "resume_interrupted", plannerAllowFallback: "allow_fallback" };
        plannerTemplateDraft.settings[keys[box.id]] = box.checked;
        markPlannerTemplateDirty();
        renderPlanner();
        return;
      }
      const info = overview && overview.adventure_planning || {};
      await plannerSave(plannerPlanned(info), "计划设置已保存。");
    });
  }
  plannerDom.start.addEventListener("click", () => plannerAction("start", "探险自动计划已启动：立即对账/派发，之后按到期时间自动执行。"));
  plannerDom.pause.addEventListener("click", () => plannerAction("pause", "已暂停后续派发；已出发的探险仍会到期自动领取，不会撤回。"));
  plannerDom.resumePlan.addEventListener("click", () => plannerAction("resume", "探险计划已恢复，将重新核对状态并继续派发。"));
  plannerDom.cancel.addEventListener("click", () => plannerAction("cancel", "计划已取消；已经出发的探险仍在游戏里，不会撤销。"));
  signinDom.button.addEventListener("click", requestSignin);
  friendLikeDom.button.addEventListener("click", requestFriendLike);
  if (courtyardDom.button) courtyardDom.button.addEventListener("click", requestCourtyard);
  cfDom.start.addEventListener("click", requestCoinfarmStart);
  cfDom.stop.addEventListener("click", requestCoinfarmCancel);
  cfDom.cancel.addEventListener("click", requestCoinfarmCancel);
  cfDom.rounds.addEventListener("click", (e) => {
    const btn = e.target.closest(".cf-round[data-rounds]");
    if (!btn || btn.disabled) return;
    customRoundsActive = false;
    cfDom.customRounds.value = "";
    selectedRounds = Number(btn.dataset.rounds);
    if (overview) renderCoinfarm();
  });
  cfDom.customRounds.addEventListener("input", () => {
    const raw = cfDom.customRounds.value.trim();
    customRoundsActive = true;
    if (/^\d+$/.test(raw)) {
      const n = Number(raw);
      selectedRounds = n >= 1 && n <= CF_MAX_ROUNDS ? n : null;
    } else {
      selectedRounds = null;
    }
    if (overview) renderCoinfarm();
  });
  $$(".side-nav .nav-item[data-view]").forEach((btn) => btn.addEventListener("click", () => setView(btn.dataset.view)));
  dom.filters.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-filter]");
    if (!btn) return;
    currentFilter = btn.dataset.filter;
    renderAll();
  });
  dom.stats.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-stat]");
    if (!btn) return;
    currentFilter = btn.dataset.stat;
    renderAll();
  });
  dom.worldFilter.addEventListener("change", () => { currentWorld = dom.worldFilter.value; renderWorlds(true); renderStats(); });
  dom.search.addEventListener("input", () => { searchTerm = dom.search.value.trim().toLowerCase(); renderWorlds(true); });
  dom.clearFilter.addEventListener("click", () => { currentFilter = "all"; currentWorld = "all"; searchTerm = ""; dom.search.value = ""; renderAll(); });
  $("#btnResetFilters").addEventListener("click", resetFilters);
  dom.plantsPrev.addEventListener("click", () => goPlantsPage(plantPage - 1));
  dom.plantsNext.addEventListener("click", () => goPlantsPage(plantPage + 1));
  dom.plantsPageNumbers.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-plant-page]");
    if (btn) goPlantsPage(btn.dataset.plantPage);
  });
  dom.worlds.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" || e.target.closest("button")) return;
    plantSwipe = { x: e.clientX, y: e.clientY, id: e.pointerId };
  });
  window.addEventListener("pointerup", (e) => {
    if (!plantSwipe || e.pointerId !== plantSwipe.id) return;
    const dx = e.clientX - plantSwipe.x;
    const dy = e.clientY - plantSwipe.y;
    plantSwipe = null;
    if (Math.abs(dx) < 48 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
    suppressPlantClick = true;
    setTimeout(() => { suppressPlantClick = false; }, 350);
    goPlantsPage(plantPage + (dx < 0 ? 1 : -1));
  });
  window.addEventListener("pointercancel", () => { plantSwipe = null; });
  dom.worlds.addEventListener("click", (e) => {
    if (suppressPlantClick) return;
    const selectBtn = e.target.closest("[data-select-id]");
    if (selectBtn) { toggleSelect(selectBtn.dataset.selectId); return; }
    const card = e.target.closest(".plant-card.selectable");
    if (card) toggleSelect(card.dataset.cardId);
  });
  dom.selectionList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove-id]");
    if (btn) toggleSelect(btn.dataset.removeId);
  });
  dom.btnClearSelection.addEventListener("click", () => { selected.clear(); renderWorlds(true); renderAll(); });
  $$(".nav-item.is-planned").forEach((btn) => btn.addEventListener("click", () => toast(btn.dataset.soon || "该功能位已预留。", "info")));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && dom.loginPicker && !dom.loginPicker.hidden) {
      if (!loginSubmitBusy) closeLoginPicker();
    } else if (e.key === "Escape" && plannerDom.picker && !plannerDom.picker.hidden) {
      closePlannerPicker();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      if (currentView === "activity") {
        e.preventDefault(); activityDom.search.focus(); activityDom.search.select();
      } else if (currentView === "adventure" && adventureTab === "board") {
        e.preventDefault(); dom.search.focus(); dom.search.select();
      }
    } else if (e.key === "Escape" && document.activeElement === dom.search && dom.search.value) {
      dom.search.value = ""; searchTerm = ""; renderWorlds(true);
    } else if (e.key === "Escape" && document.activeElement === activityDom.search && activityDom.search.value) {
      activityDom.search.value = ""; activityLogQuery = ""; activityAutoFollow = false; renderActivityLog(false);
    }
  });
}

async function init() {
  let savedView = null;
  try { savedView = localStorage.getItem("pvz-console-view"); } catch (err) { /* ignore */ }
  const validViews = ["adventure", "coinfarm", "daily", "signin", "friend_like", "courtyard", "activity"];
  const hashView = validViews.includes(location.hash.slice(1)) ? location.hash.slice(1) : null;
  currentView = hashView || (validViews.includes(savedView) ? savedView : "coinfarm");
  adventureTabBoard = $("#advTabBoard");
  adventureTabPlanner = $("#advTabPlanner");
  selectedRounds = 0;
  customRoundsActive = false;
  setView(currentView, false);
  bindEvents();
  if (window.ResizeObserver && dom.worlds) new ResizeObserver(() => schedulePlantFit()).observe(dom.worlds);
  await refreshData(false);
  if (!overview) {
    toast("未能读取本地服务。请确认已运行 run_web.bat，并刷新本页。", "error");
  } else {
    if (overview.environment && overview.environment.mumu_found === false) {
      toast("未找到 MuMu 模拟器 12。请运行环境诊断 tools\\doctor.py，或在 config.json 填写 MuMu 的安装位置。", "error");
    }
    let loginPromptDismissed = false;
    try { loginPromptDismissed = sessionStorage.getItem("pvz-login-prompt-dismissed") === "1"; } catch (err) { /* ignore */ }
    if (!overview.active_task && !loginPromptDismissed && loginMethodList().length) openLoginPicker();
  }
  setInterval(() => { if (!document.hidden) refreshData(true); }, 1400);
}

init();
