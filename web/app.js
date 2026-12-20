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
let currentView = "coinfarm";
let selectedRounds = 0;
let customRoundsActive = false;
const CF_MAX_ROUNDS = 500;

const dom = {
  worlds: $("#worlds"), stats: $("#stats"), filters: $("#statusFilters"),
  worldFilter: $("#worldFilter"), search: $("#searchInput"), empty: $("#emptyState"),
  listSummary: $("#filterSummary"), clearFilter: $("#btnClearFilter"),
  selectionList: $("#selectedList"), selectionCount: $("#selectionCount"),
  selectionHint: $("#selectionHint"), btnStart: $("#btnStart"), btnStartText: $("#btnStartText"),
  capacityText: $("#capacityText"), capacityDots: $("#capacityDots"), btnClearSelection: $("#btnClearSelection"),
  squadIdle: $("#squadIdle"), squadTotal: $("#squadTotal"), squadDots: $("#squadDots"),
  lastSync: $("#lastSyncText"), onlineDot: $("#onlineDot"), onlineText: $("#onlineText"),
  taskBadge: $("#taskStatusBadge"), taskSummary: $("#taskSummary"),
  progressBar: $("#taskProgressBar"), taskStep: $("#taskStep"), taskPercent: $("#taskPercent"),
  eventLog: $("#eventLog"), btnCancel: $("#btnCancel"), recentTasks: $("#recentTasks"),
  btnRefresh: $("#btnRefresh"), btnOpenGame: $("#btnOpenGame"), toastRoot: $("#toastRoot"),
};

const cfDom = {
  view: $("#coinfarmView"), nav: $("#navCoinfarm"), navAdventure: $("#navAdventure"), crumb: $("#crumbCurrent"),
  heroState: $("#cfHeroState"), rounds: $("#cfRounds"), start: $("#cfStart"), startLabel: $("#cfStartLabel"),
  customRounds: $("#cfCustomRounds"), customRound: $("#cfCustomRound"),
  shutdownAfter: $("#cfShutdownAfter"),
  stop: $("#cfStop"), balance: $("#cfBalance"), balanceNote: $("#cfBalanceNote"), topBalance: $("#coinTopBalance"),
  lastGain: $("#cfLastGain"), lastGainNote: $("#cfLastGainNote"), totalRounds: $("#cfTotalRounds"),
  lastRunNote: $("#cfLastRunNote"), history: $("#cfHistory"),
  badge: $("#cfTaskBadge"), summary: $("#cfTaskSummary"), bar: $("#cfProgressBar"), step: $("#cfTaskStep"),
  percent: $("#cfTaskPercent"), log: $("#cfEventLog"), cancel: $("#cfCancel"),
};

const claimDom = {
  badge: $("#claimBadge"), hint: $("#claimHint"), candidates: $("#claimCandidates"),
  button: $("#btnClaim"), label: $("#btnClaimText"), note: $("#btnClaimNote"),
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
  button: $("#btnSignin"), buttonText: $("#btnSigninText"), history: $("#signinHistoryList"), date: $("#signinDateSeal"),
};
const friendLikeDom = {
  view: $("#friendLikeView"), state: $("#friendLikeState"), title: $("#friendLikeTitle"), hint: $("#friendLikeHint"),
  button: $("#btnFriendLike"), buttonText: $("#btnFriendLikeText"), history: $("#friendLikeHistoryList"), seal: $("#friendLikeSeal"),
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
  $("#heroTabs").textContent = s.tabs;
  $("#heroWorlds").textContent = s.worlds;
  $("#heroTotal").textContent = s.total;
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
  dom.btnOpenGame.title = openActive ? "正在启动或接管游戏，进度显示在右侧实况区域" : "启动或接管游戏到稳定主界面";
  const openLabel = dom.btnOpenGame.querySelector("span");
  if (openLabel) openLabel.textContent = openActive ? (overview.active_task.status === "cancel_requested" ? "正在收尾…" : "接管中…") : "启动 / 接管游戏";
  dom.btnRefresh.title = busy ? "当前有任务在执行，完成后再同步" : "逐页扫描 9 个页签并更新 40 项真实状态（只读，不点开始）";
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
  let sub = item.name_confirmed && item.name ? esc(item.title) : (item.confirmed_title ? "名称待确认" : "关卡与名称待补充");
  if (item.status === "locked" && item.requirement) sub = "未解锁位置 · 名称待补充";
  let meta = "";
  if (item.duration_seconds) meta += `<span class="meta-pill">${icon("clock")}${esc(formatDuration(item.duration_seconds, item.duration))}</span>`;
  meta += `<span class="meta-pill is-num">${icon("hourglass")}${cardAttempts(item, meta)}</span>`;
  let note = "";
  if (item.status === "locked") note = item.requirement || "尚未解锁";
  else if (item.status === "completed") note = item.icon_url ? "金色横幅可领取" : "名称与图标将在可查看时补充";
  else if (item.status === "exhausted") note = item.note || "明日再来";
  else if (item.status === "unknown") note = "识别器暂停操作，请先同步";
  else if (chosen) note = "已加入本次出战";
  else note = item.icon_url ? "点击卡片或按钮选择" : "";
  let buttonLabel = chosen ? `${icon("check")}已选择` : "选择";
  if (!avail) buttonLabel = item.status === "completed" ? "待领取" : item.status === "unknown" ? "待确认" : item.status === "locked" ? "未解锁" : "不可选";
  return `<article class="plant-card status-${item.status} ${avail ? "selectable" : "is-unavailable"} ${chosen ? "is-selected" : ""}" data-card-id="${item.id}" style="--wc:${colorForTheme(item.world_theme, 0)};--mc:${info.color};--mc2:${info.color}">
    <div class="card-top">
      ${cardIcon(item)}
      <div class="card-heading">
        <span class="card-number">ADVENTURE / ${pad2(item.ordinal)}</span>
        <h3>${esc(name)}</h3>
        <span class="status-chip status-${item.status}">${icon(info.icon)}${esc(info.label)}</span>
      </div>
    </div>
    <div class="plant-title ${item.confirmed_title ? "" : "is-placeholder-title"}" title="${esc(item.title)}">${title}</div>
    <div class="plant-sub ${item.status === "locked" ? "is-warn" : ""}">${esc(sub)} · 世界页签 ${esc(item.tab_label)}</div>
    <div class="card-meta">${meta}</div>
    <div class="card-bottom">
      <span class="lock-note" title="${esc(note)}">${esc(note)}</span>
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

function renderWorlds(force = false) {
  const adv = overview.adventure;
  const sig = JSON.stringify([
    currentFilter, currentWorld, searchTerm, [...selected].sort(),
    adv.items.map((i) => [i.id, i.status, i.remaining_attempts, i.icon_url, i.title, i.name])
  ]);
  if (!force && sig === worldSig) return;
  worldSig = sig;
  const shown = filteredItems();
  const shownIds = new Set(shown.map((x) => x.id));
  let html = "";
  for (const world of adv.worlds) {
    const its = world.items.filter((i) => shownIds.has(i.id));
    if (!its.length) continue;
    const worldColor = colorForTheme(world.theme, 0);
    const counts = {};
    for (const it of its) counts[it.status] = (counts[it.status] || 0) + 1;
    const countHtml = Object.entries(counts).map(([st, n]) => `<span class="world-count" style="--mc:${statusInfo(st).color}">${statusInfo(st).label} ${n}</span>`).join("");
    html += `<section class="world-section" data-world="${world.id}" style="--wc:${worldColor}">
      <div class="world-head">
        <span class="world-index">${pad2(world.order)}</span>
        <div class="world-title-wrap">
          <h2>${esc(world.name)}</h2>
          <div class="world-sub">${esc(world.tab_label)} 页签<i>·</i>${world.items.length} 个探险位置</div>
        </div>
        <div class="world-counts">${countHtml}</div>
      </div>
      <div class="cards">${its.map(renderCard).join("")}</div>
    </section>`;
  }
  dom.worlds.innerHTML = html;
  dom.empty.hidden = shown.length > 0;
  const filteredActive = currentFilter !== "all" || currentWorld !== "all" || Boolean(searchTerm);
  dom.clearFilter.hidden = !filteredActive;
  let summary = `显示 <b>${shown.length}</b> / ${adv.items.length} 个探险位置`;
  if (currentFilter !== "all") summary += ` · ${statusInfo(currentFilter).label}`;
  if (currentWorld !== "all") {
    const w = adv.worlds.find((x) => x.id === currentWorld);
    if (w) summary += ` · ${esc(w.name)}`;
  }
  if (searchTerm) summary += ` · 搜索“${esc(searchTerm)}”`;
  dom.listSummary.innerHTML = summary;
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
    dom.selectionList.innerHTML = `<div class="selected-empty">${icon("sprout")}<strong>还没有选择</strong><small>在左侧点选一项或多项可开始的植物</small></div>`;
  } else {
    dom.selectionList.innerHTML = chosen.map((it) => `<div class="selected-row">
      ${it.icon_url ? `<img src="${esc(it.icon_url)}" alt="">` : `<div class="mini-placeholder">?</div>`}
      <div class="selected-copy"><strong>植物 #${pad2(it.ordinal)} · ${esc(it.confirmed_title ? it.world_name + " " + it.stage : it.title)}</strong><small>剩余 ${it.remaining_attempts ?? "—"} 次 · ${esc(formatDuration(it.duration_seconds, it.duration))}</small></div>
      <button class="remove-pick" type="button" data-remove-id="${it.id}" aria-label="移除植物 #${pad2(it.ordinal)}" ${busy ? "disabled" : ""}>${icon("x")}</button>
    </div>`).join("");
  }
  let hint = "从左侧勾选状态为“可开始”的植物。";
  let hintClass = "";
  if (busy) { hint = "当前有任务正在执行。完成并同步状态后，再提交下一批。"; }
  else if (chosen.length > adv.idle_squads) { hint = `空闲小队只有 ${adv.idle_squads} 个，请取消 ${chosen.length - adv.idle_squads} 项，或等探险完成后再选。`; hintClass = "is-warning"; }
  else if (chosen.length) { hint = `将按编号顺序依次开始这 ${chosen.length} 项，预计占用 ${chosen.length} 个空闲小队。`; hintClass = "is-ok"; }
  else if (adv.idle_squads === 0) { hint = "目前的空闲小队为 0；可等待现有探险完成后再选择。"; hintClass = "is-warning"; }
  dom.selectionHint.textContent = hint;
  dom.selectionHint.className = `selection-hint ${hintClass}`;
  const valid = !busy && chosen.length > 0 && chosen.length <= adv.idle_squads;
  dom.btnStart.disabled = !valid;
  dom.btnStartText.textContent = busy ? "任务进行中…" : chosen.length ? `开始所选探险（${chosen.length}）` : "开始所选探险";
  dom.btnClearSelection.hidden = chosen.length === 0;
  dom.btnClearSelection.disabled = busy;
}

function taskTitle(t) {
  const names = { adventure: "植物探险", game: "设备与游戏", coinfarm: "金币工坊", signin: "每日签到", friend_like: "好友点赞" };
  const actions = t.feature === "signin"
    ? { run: "自适应月历签到" }
    : t.feature === "friend_like" ? { run: "好友一键点赞并回主页" }
    : { scan: "同步探险状态", explore: "开始所选探险", claim: "快速领取已完成奖励", plan_cycle: "执行到期探险周期", open_game: "打开游戏到主界面", run: "开始刷金币" };
  return `${names[t.feature] || t.feature} · ${actions[t.action] || t.action}`;
}

const TASK_STATUS = {
  queued: ["排队中", "badge-queued"], running: ["执行中", "badge-running"],
  cancel_requested: ["正在停止", "badge-running"], succeeded: ["已完成", "badge-success"],
  failed: ["失败", "badge-failed"], cancelled: ["已取消", "badge-cancelled"],
};

function renderTask() {
  const active = overview.active_task;
  const task = active || lastTaskView;
  dom.btnCancel.hidden = !active;
  if (!task) {
    dom.taskBadge.className = "task-badge badge-idle";
    dom.taskBadge.textContent = "待命中";
    dom.taskSummary.textContent = "还没有任务。点“同步探险状态”开始第一次只读巡检。";
    dom.progressBar.style.width = "0%";
    dom.progressBar.className = "progress-fill";
    dom.taskStep.textContent = "等待任务";
    dom.taskPercent.textContent = "0%";
    dom.eventLog.innerHTML = "";
    dom.recentTasks.innerHTML = "";
    return;
  }
  const [stLabel, stClass] = TASK_STATUS[task.status] || [task.status, "badge-idle"];
  dom.taskBadge.className = `task-badge ${stClass}`;
  dom.taskBadge.textContent = active ? stLabel : (task.status === "succeeded" ? "已完成" : stLabel);
  let summary = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(task))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(task.id)}</span>`;
  if (!active && task.finished_at && task.started_at) {
    const elapsed = task.result && task.result.elapsed_seconds;
    if (elapsed) summary += ` · 用时 ${Number(elapsed).toFixed(1)}s`;
  }
  dom.taskSummary.innerHTML = summary;
  const pct = Math.max(0, Math.min(100, Number(task.progress) || 0));
  dom.progressBar.style.width = `${pct}%`;
  dom.progressBar.className = `progress-fill ${task.status === "failed" || task.status === "cancelled" ? "is-failed" : task.status === "succeeded" ? "is-success" : ""}`;
  dom.taskStep.textContent = task.current_step || stLabel;
  dom.taskPercent.textContent = `${Math.round(pct)}%`;
  const events = task.events || [];
  dom.eventLog.innerHTML = events.map((e) => `<div class="event-item level-${esc(e.level || "info")}"><span class="event-time">${timeOnly(e.ts)}</span><span class="event-dot"></span><span>${esc(e.message)}</span></div>`).join("");
  if (events.length) dom.eventLog.scrollTop = dom.eventLog.scrollHeight;
  if (active) {
    dom.btnCancel.hidden = false;
    dom.btnCancel.disabled = active.status === "cancel_requested";
    dom.btnCancel.textContent = active.status === "queued" ? "取消排队" : active.status === "cancel_requested" ? "正在等待安全停止点…" : "请求停止";
  }
  if (task.status === "failed" && task.error) {
    dom.taskSummary.innerHTML += `<div style="margin-top:6px;color:#ffa59a;line-height:1.65">${esc(task.error)}</div>`;
  }
  const recent = (overview.tasks || []).filter((t) => t.id !== task.id).slice(0, 4);
  dom.recentTasks.innerHTML = recent.map((t) => {
    const label = TASK_STATUS[t.status] ? TASK_STATUS[t.status][0] : t.status;
    return `<div class="recent-task r-${esc(t.status)}"><span class="r-dot"></span><span class="r-name">${esc(taskTitle(t))} · ${esc(label)}</span><span class="r-time">${formatTime(t.created_at)}</span></div>`;
  }).join("");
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
  const target = ["adventure", "signin", "friend_like"].includes(view) ? view : "coinfarm";
  currentView = target;
  cfDom.view.hidden = target !== "coinfarm";
  if (signinDom.view) signinDom.view.hidden = target !== "signin";
  if (friendLikeDom.view) friendLikeDom.view.hidden = target !== "friend_like";
  $$("[data-adventure-only]").forEach((el) => { el.hidden = target !== "adventure"; });
  dom.btnRefresh.hidden = target !== "adventure";
  $("#coinTopChip").hidden = target !== "coinfarm";
  $$(".side-nav .nav-item[data-view]").forEach((btn) => btn.classList.toggle("is-active", btn.dataset.view === target));
  cfDom.crumb.textContent = target === "coinfarm" ? "金币工坊" : target === "signin" ? "每日签到" : target === "friend_like" ? "好友点赞" : "植物探险";
  if (persist) {
    try { localStorage.setItem("pvz-console-view", target); } catch (err) { /* 本地存储不可用不影响功能 */ }
    try { history.replaceState(null, "", `#${target}`); } catch (err) { /* file URL 等场景忽略 */ }
  }
  if (overview) renderAll();
}

function renderSignin() {
  if (!overview || !signinDom.view) return;
  const info = overview.signin || {};
  const active = overview.active_task || null;
  const running = !!active && active.feature === "signin";
  const busy = !!active;
  const latest = info.latest_run || null;
  const today = info.today || "";
  signinDom.date.textContent = today ? today.slice(5).replace("-", "/") : "今日";
  let title = "今日签到尚未执行", hint = "今天只保留签到机会，不会在接入时擅自点击。需要领取时点右侧按钮：程序只在右下角执行流水记录每一步与截图；遇到未知交互会停手，不猜广告或购买按钮。", state = "待执行", cls = "is-idle";
  let failedToday = false;
  if (running) {
    title = "正在自适应识别签到界面…";
    hint = "已记录：定位签到入口 → 打开面板 → 识别今日高亮框与绿勾 → 必要时点今日格/安全关闭奖励层。请看右侧执行流水，任何未知按钮都不会盲点。";
    state = active.status === "cancel_requested" ? "正在收尾" : "执行中"; cls = "is-run";
  } else if (info.today_done) {
    const st = latest && latest.local_date === today ? latest.status : "verified";
    if (st === "uncertain") {
      title = "今日已发出签到动作，等待人工确认";
      hint = "程序已点过入口或今日格，但没有明确读到绿勾/红点消失，可能遇到了新的领取交互。全过程截图已保存；为免重复消耗今日机会，今天不再自动点击。请查看游戏奖励是否到账。";
      state = "待确认"; cls = "is-warn";
    } else if (st === "already_verified") {
      title = "今日此前已签到"; hint = "识别到今日格已有绿勾，本次没有重复领取，也不会再消耗今日机会。"; state = "已确认"; cls = "is-done";
    } else {
      title = latest && latest.claimed ? "今日签到已领取" : "今日签到已完成";
      hint = latest && latest.claimed ? "本次已实际完成领取，并在画面上确认了今日完成标志。同日幂等保护已生效，再点也不会重复操作。" : "已确认今日签到完成。同日幂等保护生效，不会重复领取。"; state = "已完成"; cls = "is-done";
    }
  } else {
    failedToday = !!(latest && latest.local_date === today && latest.status === "failed");
    if (failedToday) {
      title = "上次签到尝试未完成，今日机会仍保留";
      hint = `上次未能确认：${latest.error || latest.verification || "画面不满足安全条件"}。未发出领取动作时可以安全重试；若实际游戏已领，面板绿勾会被识别为“此前已签到”。`;
      state = "上次失败 · 可重试"; cls = "is-warn";
    } else if (!latest) {
      hint = "今天只做了只读主页观察，没有消费签到机会。首次自动领取尚未实机验证：点按钮后会在右侧逐帧记录全过程；成功读到今日绿勾或提醒消失才记完成，未知界面会停手留证。";
    }
  }
  if (busy && !running) { state = "设备任务占用中"; cls = "is-idle"; }
  signinDom.title.textContent = title;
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
  }).join("") : `<p class="signin-empty">还没有签到运行记录。点击「执行每日签到」后，每一步识别、点击和留证都会记入这里。</p>`;
}

function renderFriendLike() {
  if (!overview || !friendLikeDom.view) return;
  const info = overview.friend_like || {};
  const active = overview.active_task || null;
  const running = !!active && active.feature === "friend_like";
  const busy = !!active;
  const latest = info.latest_run || null;
  const today = info.today || "";
  friendLikeDom.seal.textContent = today ? today.slice(5).replace("-", "/") : "今日";
  let title = "今日好友点赞尚未执行";
  let hint = "点击执行后：确认稳定主页 → 打开日常 → 点好友 → 识别一键点赞按钮。可点时只点一次；已经变灰则不重复点，最后关闭好友面板并确认回到主界面。";
  let state = "待执行", cls = "is-idle", failedToday = false;
  if (running) {
    title = "正在执行好友点赞…";
    hint = "实时模板定位日常/好友入口；读取一键点赞按钮的金色像素，点击后等待按钮变灰作为成功证据，再关闭面板并连续确认稳定主页。详细进度见右侧实况/执行流水。";
    state = active.status === "cancel_requested" ? "等待安全收尾" : "执行中"; cls = "is-run";
  } else if (info.today_done) {
    const todayRun = (info.history || []).find((r) => r.local_date === today && ["verified_liked", "already_liked", "uncertain"].includes(r.status));
    if (todayRun && todayRun.status === "uncertain") {
      title = "今日已发出一键点赞点击，结果待人工确认";
      hint = `已发出点击但未能确认按钮变灰：${todayRun.error || "画面证据不足"}。已尝试安全收尾；为防重复，今天不再自动重点。请查看游戏好友爱心是否变灰及点赞记录。`;
      state = "待确认"; cls = "is-warn";
    } else if (todayRun && todayRun.status === "already_liked") {
      title = "今日此前已点赞，未重复点击";
      hint = "打开好友面板时【一键点赞】已为灰色（金色像素低于阈值），说明今天已经点过或当前不可再点；本次没有点该按钮。";
      state = "已处理"; cls = "is-done";
    } else if (todayRun && todayRun.status === "verified_liked") {
      const checkedHome = todayRun.data && todayRun.data.home_verified;
      const v = todayRun.data && todayRun.data.verification_data || {};
      title = checkedHome === false ? "今日点赞已生效，但未确认回到主页" : "今日好友点赞已完成";
      hint = checkedHome === false ? "按钮变灰已确认点赞生效，但收尾未确认稳定主页；已保留截图，请查看最后画面，不会盲按返回键。" :
        `按钮由金色变灰已确认点赞生效${v.gold_before != null ? `（金色像素 ${v.gold_before} → ${v.gold_after}）` : ""}；已关闭好友面板并确认回到稳定主页。同日不会重复点击。`;
      state = checkedHome === false ? "已点赞 · 收尾待确认" : "已完成"; cls = checkedHome === false ? "is-warn" : "is-done";
    } else {
      title = "今日好友点赞已处理"; hint = "同日幂等保护生效，不会重复点击。"; state = "已完成"; cls = "is-done";
    }
  } else {
    failedToday = !!(latest && latest.local_date === today && latest.status === "failed");
    if (failedToday) {
      title = "上次尝试未完成，今日点赞机会仍保留";
      hint = `上次未确认成功：${latest.error || latest.verification || "画面不满足安全条件"}。未发出点赞点击时可以重试；若实际已点，重试时会识别到灰色按钮并跳过。`;
      state = "上次失败 · 可重试"; cls = "is-warn";
    }
  }
  if (busy && !running) { state = "设备任务占用中"; cls = "is-idle"; }
  friendLikeDom.title.textContent = title;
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
  }).join("") : `<p class="signin-empty">还没有好友点赞运行记录。点击「执行好友点赞」后，入口定位、金色/灰色判别、点击前后截图与回主页结果都会记入这里。</p>`;
}

function renderCoinfarm() {
  if (!overview || !cfDom.view) return;
  const info = overview.coinfarm || {};
  const latest = info.latest_run || null;
  const active = overview.active_task || null;
  const activeCoin = !!active && active.feature === "coinfarm";
  const busy = !!active;
  const finished = [latest, ...(info.history || [])].find((r) => r && r.status !== "running") || null;
  const shown = finished || latest;

  let stateText = "等待启动", stateClass = "is-idle";
  if (activeCoin) {
    stateText = active.status === "cancel_requested" ? "正在安全收尾…" : "自动化循环中";
    stateClass = "is-running";
  } else if (busy) {
    stateText = "设备任务占用中";
    stateClass = "is-idle";
  } else if (latest) {
    const st = RUN_STATUS[latest.status] || [latest.status, "is-idle"];
    stateText = latest.status === "completed" ? "已安全结束" : st[0];
    stateClass = latest.status === "failed" ? "is-error" : latest.status === "running" ? "is-error" : "is-done";
  }
  cfDom.heroState.className = `cf-state-pill ${stateClass}`;
  cfDom.heroState.innerHTML = `<i></i> ${esc(stateText)}`;

  const balance = shown && shown.coin_balance_after != null ? shown.coin_balance_after : null;
  cfDom.balance.textContent = formatCoins(balance);
  cfDom.topBalance.textContent = formatCoins(balance);
  cfDom.balanceNote.textContent = balance == null ? "等待实机读数" : (activeCoin ? "上一轮结束余额" : "游戏内读数 · 金币余额");
  const gain = shown && shown.coins_gained != null ? shown.coins_gained : null;
  cfDom.lastGain.textContent = signedCoins(gain);
  cfDom.lastGainNote.textContent = shown && shown.rounds_completed
    ? `最近运行 ${shown.rounds_completed} 轮 · 右下角金币读数`
    : "完成一轮后更新";
  cfDom.totalRounds.innerHTML = `${shown ? Number(shown.rounds_completed) || 0 : 0} <em>轮</em>`;
  if (shown) {
    const st = RUN_STATUS[shown.status] || [shown.status];
    cfDom.lastRunNote.textContent = `${st[0]} · ${formatTime(shown.finished_at || shown.started_at, true)}`;
  } else {
    cfDom.lastRunNote.textContent = "尚无运行记录";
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
  if (activeCoin && active.payload && typeof active.payload.shutdown_after === "boolean") {
    cfDom.shutdownAfter.checked = active.payload.shutdown_after;
  }
  cfDom.shutdownAfter.disabled = busy;
  cfDom.start.disabled = busy || selectedRounds === null;
  cfDom.startLabel.textContent = customInvalid ? "请输入 1–500 的整数轮数" : activeCoin ? "金币工坊执行中…" : busy ? "设备任务占用中…" : "开始刷金币";
  const stopping = activeCoin && active.status === "cancel_requested";
  cfDom.stop.hidden = !activeCoin;
  cfDom.stop.disabled = stopping;
  cfDom.stop.querySelector("span").textContent = stopping ? "已请求停止 · 本轮结算中…" : "完成本轮后安全停止";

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
  }).join("") : `<tr><td colspan="6" class="cf-empty-row">还没有运行记录，选择轮数后开始第一轮金币之旅。</td></tr>`;
}

function renderCoinfarmTask() {
  if (!overview || !cfDom.badge) return;
  const active = overview.active_task || null;
  const activeCoin = !!active && active.feature === "coinfarm";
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
    cfDom.step.textContent = isActive ? (t.current_step || lab) : succeeded ? "已确认稳定主界面 · 现在可以开始后续任务" : failed ? "启动 / 接管未完成" : (t.current_step || lab);
    cfDom.percent.textContent = `${Math.round(pct)}%`;
    const events = t.events || [];
    cfDom.log.innerHTML = events.map((e) => `<div class="event-item level-${esc(e.level || "info")}"><span class="event-time">${timeOnly(e.ts)}</span><span class="event-dot"></span><span>${esc(e.message)}</span></div>`).join("");
    if (events.length) cfDom.log.scrollTop = cfDom.log.scrollHeight;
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
      ? `上一轮：${(RUN_STATUS[latest.status] || [latest.status])[0]} · 完成 ${Number(latest.rounds_completed) || 0} 轮。选择次数后可开始新任务。`
      : "等待任务。开始后，这里会实时滚动种植、强化掉落、金币读数与暂停重开日志。";
    cfDom.log.innerHTML = "";
  };
  if (!activeCoin) {
    // 刚结束时保留最后一次金币任务的完整日志；其他任务运行时也不混入探险流水。
    if (!active && lastTaskView && lastTaskView.feature === "coinfarm") {
      const t = lastTaskView;
      const safeStopped = t.status === "cancelled" && t.result && t.result.stopped_by_user;
      const [lab, cls] = safeStopped ? ["已安全停止", "badge-success"] : (TASK_STATUS[t.status] || [t.status, "badge-idle"]);
      cfDom.badge.className = `task-badge ${cls}`;
      cfDom.badge.textContent = lab;
      cfDom.summary.innerHTML = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(t))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(t.id)}</span>`;
      const pct = safeStopped ? 100 : Math.max(0, Math.min(100, Number(t.progress) || 0));
      cfDom.bar.style.width = `${pct}%`;
      cfDom.bar.className = `progress-fill ${(t.status === "failed" || (t.status === "cancelled" && !safeStopped)) ? "is-failed" : (t.status === "succeeded" || safeStopped) ? "is-success" : ""}`;
      cfDom.step.textContent = safeStopped ? "已在本轮稳定点暂停并返回功夫世界地图" : (t.current_step || lab);
      cfDom.percent.textContent = `${Math.round(pct)}%`;
      const events = t.events || [];
      cfDom.log.innerHTML = events.map((e) => `<div class="event-item level-${esc(e.level || "info")}"><span class="event-time">${timeOnly(e.ts)}</span><span class="event-dot"></span><span>${esc(e.message)}</span></div>`).join("");
      if (events.length) cfDom.log.scrollTop = cfDom.log.scrollHeight;
      if (t.status === "failed" && t.error) cfDom.summary.innerHTML += `<div style="margin-top:6px;color:#ffa59a;line-height:1.65">${esc(t.error)}</div>`;
      cfDom.cancel.hidden = true;
      return;
    }
    idleRest();
    return;
  }
  const t = active;
  const [lab, cls] = TASK_STATUS[t.status] || [t.status, "badge-running"];
  cfDom.badge.className = `task-badge ${cls}`;
  cfDom.badge.textContent = lab;
  cfDom.summary.innerHTML = `<b style="color:#dce8d5;font-weight:600">${esc(taskTitle(t))}</b> · <span style="font-family:var(--num);font-size:10px;color:#779486">#${esc(t.id)}</span>`;
  const pct = Math.max(0, Math.min(100, Number(t.progress) || 0));
  cfDom.bar.style.width = `${pct}%`;
  cfDom.bar.className = `progress-fill ${t.status === "failed" || t.status === "cancelled" ? "is-failed" : t.status === "succeeded" ? "is-success" : ""}`;
  cfDom.step.textContent = t.current_step || lab;
  cfDom.percent.textContent = `${Math.round(pct)}%`;
  const events = t.events || [];
  cfDom.log.innerHTML = events.map((e) => `<div class="event-item level-${esc(e.level || "info")}"><span class="event-time">${timeOnly(e.ts)}</span><span class="event-dot"></span><span>${esc(e.message)}</span></div>`).join("");
  if (events.length) cfDom.log.scrollTop = cfDom.log.scrollHeight;
  cfDom.cancel.hidden = false;
  cfDom.cancel.disabled = t.status === "cancel_requested";
  cfDom.cancel.textContent = t.status === "cancel_requested" ? "正在等待本轮安全停止点…" : "完成本轮后安全停止";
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
  let badge = "正在计算…", cls = "is-wait", hint = "";
  if (running) {
    badge = active.status === "cancel_requested" ? "正在安全收尾…" : "领取执行中…";
    cls = "is-scan";
    hint = "先按本地时间账本缩小范围；只访问预测命中的位置。奖励面板中只点紫色【完成探险】，不点广告翻倍。";
  } else if (fallback) {
    badge = "需要先遍历复核";
    cls = "is-scan";
    hint = `发现无法确认由本系统启动的探险（${esc((info.fallback_reasons || []).join("；"))}）。点击后将先回退全量只读扫描，以屏幕真实状态为准再领取。`;
  } else if (due.length) {
    badge = `预测 ${due.length} 项可能可领`;
    cls = "is-due";
    hint = `按本地记录的<strong>启动时间 + 探险时长</strong>计算，以下项目已到期。只定位这些命中位置，不遍历其余40项。`;
  } else if (upcoming.length) {
    badge = "暂无到期奖励";
    cls = "is-wait";
    const n = upcoming[0];
    hint = `历史记录都在本系统内，计时可信。下一项 <strong>${esc(n.title)}</strong> 预计还需 <strong>${esc(formatWait(n.seconds_remaining))}</strong>，当前无需遍历或点击。`;
  } else {
    badge = "没有进行中的探险";
    cls = "is-wait";
    hint = "本地记录中没有探险中或已完成待领取的项目。若刚在系统外出发/完成，下一次全量扫描会校准。";
  }
  const latest = info.latest_run;
  if (!running && latest && latest.status !== "running") {
    const parts = [];
    if (Number(latest.claimed_count)) parts.push(`真实领取 ${latest.claimed_count} 项`);
    if (Number(latest.reconciled_count)) parts.push(`已外部领取对账 ${latest.reconciled_count} 项`);
    if (parts.length) hint += ` <span style="color:#78d6ad">上次：${esc(parts.join("，"))}。</span>`;
  }
  claimDom.badge.className = `claim-badge ${cls}`;
  claimDom.badge.textContent = badge;
  claimDom.hint.innerHTML = hint;
  const chips = [];
  for (const r of due) {
    const when = r.status === "completed" ? "已完成待领取" : "预计已完成";
    chips.push(`<span class="claim-chip is-due">${icon("gift")}<b>${esc(r.item_id)} ${esc(r.title)}</b><em>${when}</em></span>`);
  }
  for (const r of upcoming.slice(0, 2)) {
    chips.push(`<span class="claim-chip is-wait"><b>${esc(r.item_id)} ${esc(r.title)}</b><em>还需${esc(formatWait(r.seconds_remaining))}</em></span>`);
  }
  if (latest && !running && Number(latest.reconciled_count)) {
    const recIds = (latest.data && latest.data.reconciled_ids) || [];
    for (const id of recIds) chips.push(`<span class="claim-chip is-recon"><b>${esc(id)}</b><em>屏幕已可开始 · 已对账</em></span>`);
  }
  claimDom.candidates.innerHTML = chips.join("");
  claimDom.button.disabled = busy;
  claimDom.button.classList.toggle("is-busy", running);
  claimDom.label.textContent = running ? "正在领取…" : busy ? "设备任务占用中…" : fallback ? "扫描并领取已完成" : "一键领取已完成";
  claimDom.note.textContent = fallback ? "来源未知 · 先全量扫描复核" : "按时间预测快速定位 · 直接完成 · 不看广告";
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
    ? "正在编辑每日模板：全部植物都可预配置（包括今日耗尽/探险中的）；保存后可反复套用。"
    : "正在为今日计划选择植物：显示图标、关卡、时长、剩余次数与当前状态，每页8项。";
  plannerDom.pickerSummary.innerHTML = `当前筛选 <b>${filtered.length}</b> / ${all.length} 项 · 每页 ${PLANNER_PAGE_SIZE} 项` + (selected ? ` · 已选 <b>#${pad2(selected.ordinal)} ${esc(selected.name)}</b>（${esc(plannerOptionLabel(selected))}）` : "");
  plannerDom.pickerGrid.innerHTML = shown.map((it) => plannerPickCardHtml(it, it.id === plannerSelectedItemId)).join("");
  plannerDom.pickerGrid.hidden = !shown.length;
  plannerDom.pickerEmpty.hidden = !!shown.length;
  plannerDom.pickerPageInfo.textContent = filtered.length ? `第 ${plannerPicker.page} / ${pages} 页 · 显示 ${start + 1}–${start + shown.length} / 共 ${filtered.length} 项` : "第 1 / 1 页 · 没有匹配项";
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
    plannerDom.dataNote.textContent = sync.at ? `规划列表已同步探险状态 · ${formatTime(sync.at, true)}` : "规划列表等待首次探险状态同步";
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
  plannerDom.scheduler.textContent = `调度器：${phaseText}` + (state.next_wake_at ? ` · 下次 ${formatTime(state.next_wake_at, true)}` : "");
  const actionsEl = plannerDom.start.closest(".planner-actions");
  const runsEl = plannerDom.runs.closest(".planner-runs");
  if (isTemplate) {
    renderPlannerTemplateEditor(info);
    const draft = plannerTemplateDraft;
    plannerDom.modeNote.textContent = draft.id ? `正在编辑每日模板：${draft.name || "未命名"} · 保存后不影响其它模板或今日计划` : "正在编辑新每日模板 · 配置后保存，以后每天可一键套用";
    plannerDom.modeNote.classList.add("is-template");
    plannerDom.power.textContent = "模板模式：不会启动/暂停/关机；今日调度保持原样";
    plannerDom.next.textContent = "📋 在模板模式里配置每日常用步骤、次数/优先级/补位和四个开关；保存模板后回到“套用并启动今日”。当前今日计划不会被这里的操作改变。";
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
    }).join("") : `<p class="planner-empty">这个模板还没有步骤。通过上方“目标植物”打开分页图鉴（含图标、关卡、时长、剩余次数和状态），选好次数/优先级后点“加入队列”。也可点“从今日计划复制”。</p>`;
    actionsEl.hidden = true;
    runsEl.hidden = true;
    return;
  }
  plannerDom.modeNote.textContent = plan && plan.settings && plan.settings.template_name
    ? `正在编辑：今日计划 · 来自模板「${plan.settings.template_name}」${plan.settings.template_applied_at ? `（${formatTime(plan.settings.template_applied_at, true)}套用）` : ""}`
    : "正在编辑：今日计划（只影响今天）";
  plannerDom.modeNote.classList.remove("is-template");
  actionsEl.hidden = false;
  runsEl.hidden = false;
  plannerDom.power.textContent = info.sleep_guard_active ? "Windows空闲防睡眠：已开启（允许关显示器）" : "待命：不阻止系统睡眠";
  if (plan && plan.status === "needs_attention") {
    plannerDom.next.textContent = `⚠ 需处理：${settings.last_error || "自动周期未完成"}。已出发的探险仍在游戏里；核对后用“恢复计划”重新对账。`;
  } else if (plan && ["active", "paused"].includes(plan.status) && state.next_wake_at) {
    plannerDom.next.textContent = `⏰ 预计下一次自动操作：${formatTime(state.next_wake_at, true)}（${phaseText}）。计划期间只需保持控制台运行和电脑可运行，MuMu/游戏可关闭。`;
  } else if (plan && plan.status === "completed") {
    plannerDom.next.textContent = "✅ 这个计划已全部执行并领取完毕。可以继续添加步骤创建新计划。";
  } else if (plan && plan.status === "cancelled") {
    plannerDom.next.textContent = "计划已取消；已经出发的探险不会撤销，仍可在游戏/手动扫描中处理。";
  } else {
    plannerDom.next.textContent = `添加目标并点击“开始自动计划”：会立即领取已完成、按空闲小队派发，然后关闭MuMu等下一次到期。${plan && plan.status === "planning" && plan.steps && plan.steps.length ? ` 当前草稿共${plan.steps.length}步。` : ""}`;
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
  }).join("") : `<p class="planner-empty">还没有步骤。点上方“目标植物”打开分页图鉴，挑选植物并设置次数/优先级后加入队列；或到“每日模板”一键套用常用配置。</p>`;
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
  renderStats();
  renderFilters();
  buildWorldOptions();
  dom.worldFilter.value = currentWorld;
  renderWorlds(false);
  renderSelection();
  renderTask();
  renderCoinfarm();
  renderCoinfarmTask();
  renderClaim();
  renderPlanner();
  renderSignin();
  renderFriendLike();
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
  await submitTask("/api/adventures/refresh", {}, "已开始只读扫描；右侧流水会实时显示每个页签。");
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
    toast("已发送停止请求；当前原子步骤结束后停下，不会自动回滚已启动的探险。", "info");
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
  const msg = selectedRounds === 0
    ? `金币工坊已开始：将连续种植、开战、划屏收金币并自动重开，直到你点安全停止。${shutdownAfter ? "安全停止回地图后将关闭游戏和MuMu模拟器。" : ""}`
    : `金币工坊已开始：计划自动完成 ${selectedRounds} 轮，结束后自动回到功夫世界地图。${shutdownAfter ? `随后关闭游戏和MuMu模拟器。` : ""}`;
  await submitTask("/api/coinfarm/run", { rounds: selectedRounds, shutdown_after: shutdownAfter }, msg);
}

async function requestCoinfarmCancel() {
  const active = overview && overview.active_task;
  if (!active || active.feature !== "coinfarm") return;
  try {
    await api(`/api/tasks/${active.id}/cancel`, { method: "POST", body: "{}" });
    toast("已发送停止请求：会在当前轮金币读数稳定、暂停并安全回到功夫世界地图后结束。", "info");
    await refreshData(false);
  } catch (err) { toast(err.message, "error"); await refreshData(true); }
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

function resetFilters() {
  currentFilter = "all"; currentWorld = "all"; searchTerm = ""; dom.search.value = "";
  renderAll();
}

function bindEvents() {
  dom.btnRefresh.addEventListener("click", requestScan);
  dom.btnOpenGame.addEventListener("click", () => {
    if (overview && overview.active_task) return;
    submitTask("/api/system/open-game", {}, "已提交启动 / 接管游戏：正在检查并恢复到稳定主界面，进度显示在右侧实况区域。");
  });
  dom.btnStart.addEventListener("click", requestStart);
  dom.btnCancel.addEventListener("click", requestCancel);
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
  $$(".side-nav .nav-item[data-view], .side-nav .nav-item[data-view-link]").forEach((btn) => btn.addEventListener("click", (e) => {
    const targetView = btn.dataset.view || btn.dataset.viewLink;
    if (btn.tagName === "A" && btn.getAttribute("href") && btn.getAttribute("href").startsWith("#")) {
      e.preventDefault();
      setView(targetView);
      const target = document.getElementById(btn.getAttribute("href").slice(1));
      if (target) setTimeout(() => target.scrollIntoView({ behavior: "smooth", block: "start" }), 30);
    } else {
      setView(targetView);
    }
  }));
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
  dom.worlds.addEventListener("click", (e) => {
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
    if (e.key === "Escape" && plannerDom.picker && !plannerDom.picker.hidden) {
      closePlannerPicker();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault(); dom.search.focus(); dom.search.select();
    } else if (e.key === "Escape" && document.activeElement === dom.search && dom.search.value) {
      dom.search.value = ""; searchTerm = ""; renderWorlds(true);
    }
  });
}

async function init() {
  let savedView = null;
  try { savedView = localStorage.getItem("pvz-console-view"); } catch (err) { /* ignore */ }
  const hashView = ["adventure", "coinfarm", "signin", "friend_like"].includes(location.hash.slice(1)) ? location.hash.slice(1) : null;
  currentView = hashView || (["adventure", "signin", "friend_like"].includes(savedView) ? savedView : "coinfarm");
  selectedRounds = 0;
  customRoundsActive = false;
  setView(currentView, false);
  bindEvents();
  await refreshData(false);
  if (!overview) {
    dom.taskSummary.textContent = "未能读取本地服务。请确认已运行 run_web.bat，并刷新本页。";
  }
  setInterval(() => { if (!document.hidden) refreshData(true); }, 1400);
}

init();
