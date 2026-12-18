"use strict";

const UNNAMED_COURSE = "未分类课程";
// Dark enough for small text on white and on the matching 11% tint.
const COURSE_COLORS = [
  "#0661cb", "#5145c2", "#b61c67", "#006e90", "#846100", "#bc2833",
  "#875035", "#00716b", "#11733e", "#8434bf", "#575c6b", "#aa4600"
];

function normalizeCourse(value) {
  const trimmed = typeof value === "string" ? value.trim() : "";
  return trimmed || UNNAMED_COURSE;
}

function courseKey(name) {
  return normalizeCourse(name).normalize("NFKC").replace(/\s+/g, " ");
}

function courseMonogram(name) {
  const core = name.replace(/^(?:大学生?|公共|普通)(?=\p{Script=Han}{2})/u, "");
  if (/^\p{Script=Latin}/u.test(core)) {
    const [first, next] = core.match(/\p{Script=Latin}+/gu);
    const letters = next ? first[0] + next[0] : first;
    return Array.from(letters.toUpperCase()).slice(0, 2).join("");
  }
  const compact = core.replace(/[^\p{L}\p{N}]/gu, "");
  const [first, second, third] = Array.from(compact || core);
  if (second === "语") return first;
  if (third && (second === "性" || second === "等")) return first + third;
  return first + (second || "");
}

function courseIdentity(name) {
  const key = courseKey(name);
  // FNV-1a over code points. Fold the high bits in before indexing the palette.
  let hash = 0x811c9dc5;
  for (const char of key) {
    hash = Math.imul(hash ^ char.codePointAt(0), 0x01000193);
  }
  const index = ((hash ^ (hash >>> 16)) >>> 0) % COURSE_COLORS.length;
  const color = COURSE_COLORS[index];
  return { color, tint: color + "1c", mono: courseMonogram(key) };
}

const SUBJECT_GLYPHS = [
  [/线性?代|linear algebra/i, "matrix"],
  [/概率|统计|probability|statistics/i, "dice"],
  [/数学|高数|微积分|离散|calculus|\bmath|discrete/i, "math"],
  [/英语|英文|english/i, "english"],
  [/程序|代码|编程|计算机语言|c语言|programming|coding|\b(python|java|c\+\+)/i, "code"],
  [/物理|physics/i, "physics"],
  [/化学|chemistry/i, "chemistry"],
  [/体育|运动|篮球|足球|physical education|sports/i, "sport"],
  [/思政|思想道德|思修|马原|马克思|形势|毛概|法治/, "flag"],
  [/心理|psychology/i, "mind"],
  [/国家安全|国安|national security/i, "shield"],
  [/军事|军训|国防|military/i, "medal"],
  [/计算机|computer science|computing/i, "computer"],
  [/写作|论文|writing|thesis/i, "pen"]
];

function subjectGlyph(name) {
  const key = courseKey(name);
  return SUBJECT_GLYPHS.find(([pattern]) => pattern.test(key))?.[1];
}

// 正常启动与演示都走同源；只有本地文件预览或显式指定端口才单独定位 API。
const apiPortParam = new URLSearchParams(location.search).get("apiPort");
const apiPort = Number(apiPortParam);
const apiPortResolved = Number.isInteger(apiPort) && apiPort > 0 && apiPort <= 65535 ? apiPort : 8788;
const isFilePreview = location.protocol === "file:";
function isLocalHostname(hostname) {
  const h = String(hostname || "").toLowerCase();
  return h === "" || h === "127.0.0.1" || h === "localhost" || h === "::1";
}
const isRemoteViewer = !isFilePreview && !isLocalHostname(location.hostname);
const api = apiPortParam
  ? (location.port === String(apiPortResolved) ? "" : "http://127.0.0.1:" + apiPortResolved)
  : (isFilePreview ? "http://127.0.0.1:" + apiPortResolved : "");
const inbox = document.querySelector("#inbox");
const dialog = document.querySelector("#import-dialog");
const parseForm = document.querySelector("#parse-form");
const draftForm = document.querySelector("#draft-form");
const pasteText = document.querySelector("#paste-text");
const batchPanel = document.querySelector("#native-batch");
const batchFile = document.querySelector("#batch-file");
const batchPreview = document.querySelector("#batch-preview");
const batchApply = document.querySelector("#batch-apply");
const batchMessage = document.querySelector("#batch-message");
let batchDraft = null;
const draftTitle = document.querySelector("#draft-title");
const draftCourse = document.querySelector("#draft-course");
const draftType = document.querySelector("#draft-type");
const draftDate = document.querySelector("#draft-date");
const draftHint = document.querySelector("#draft-hint");
const defaultDraftHint = draftHint.textContent;
const message = document.querySelector("#import-message");
const filterBar = document.querySelector(".filter-bar");
const viewSwitch = document.querySelector(".view-switch");
const toggleDone = document.querySelector("#toggle-done");
const doneCountEl = document.querySelector("#done-count");
const types = { homework: "作业", exam: "考试", course: "课程", notice: "通知" };
const sources = { xuexitong: "学习通", chaoxing: "学习通", yiban: "易班", yuketang: "雨课堂", mooc: "中国大学MOOC", jw: "教务", jiaowu: "教务", jwxt: "教务", manual: "手动" };
const actions = { detail: "打开详情", course: "打开课程", notice: "查看通知", none: "无入口" };
const hour = 3_600_000;
const day = 24 * hour;
const FIRST_SCREEN_LIMIT = 10;
const LATER_PREVIEW_MAX = 5;
let statusTimer;

function readViewFromHash() {
  // 按课程视图已移除；旧的 #view=course 书签也统一回时间视图。
  return "time";
}

function writeViewToHash(view) {
  const nextHash = view === "course" ? "#view=course" : "#view=time";
  if (location.hash !== nextHash) {
    history.replaceState(null, "", nextHash);
  }
}

let allTasks = [];
let lastRenderKey = "";
let demoMode = false;
let serverDemo = false;
let serverNative = false;
let nativePortals = new Map();
const pendingTasks = new Set();
const taskError = document.querySelector("#task-error");
const networkError = document.querySelector("#network-error");
const toastRegion = document.querySelector("#toast-region");
const syncElapsed = document.querySelector("#sync-elapsed");
const CACHE_KEY = "study-inbox:last-tasks";
const prefersReducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let hasLoadedOnce = false;
let showingCachedTasks = false;
// Demo uses its own loopback origin; its disposable rows must not survive reloads.
const isDemoOrigin = Boolean(document.querySelector('meta[name="study-inbox-demo"]'))
  || ["8790", "8791"].includes(location.port);

function saveCachedTasks(tasks) {
  if (serverDemo || demoMode || isDemoOrigin) return;
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(tasks));
  } catch {
    // Ignore storage quota or private-mode failures.
  }
}

function loadCachedTasks() {
  if (isDemoOrigin) return null;
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed) && parsed.every((task) => task && typeof task === "object" && !Array.isArray(task))) {
      return parsed;
    }
  } catch {
    // Ignore malformed cache.
  }
  return null;
}

function dismissToast(node) {
  if (!node || node.dataset.closing) return;
  node.dataset.closing = "true";
  if (prefersReducedMotion()) {
    node.remove();
    return;
  }
  node.classList.remove("toast-enter");
  node.classList.add("toast-leave");
  node.addEventListener("animationend", () => node.remove(), { once: true });
  setTimeout(() => node.remove(), 220);
}

function showToast(text, options = {}) {
  if (!toastRegion || !text) return null;
  const { type = "info", duration = type === "error" ? 3000 : 2500, actionLabel = "", onAction = null } = options;

  // Avoid stacking duplicate active toasts with identical message.
  for (const existing of toastRegion.querySelectorAll(".toast")) {
    if (!existing.dataset.closing && existing.dataset.message === text) {
      dismissToast(existing);
    }
  }

  const toast = element("div", "", `toast toast-${type}` + (prefersReducedMotion() ? "" : " toast-enter"));
  toast.dataset.message = text;
  toast.setAttribute("role", type === "error" ? "alert" : "status");

  toast.append(element("span", text, "toast-body"));

  const actionsEl = element("div", "", "toast-actions");
  if (actionLabel && typeof onAction === "function") {
    const act = element("button", actionLabel, "text-button toast-retry");
    act.type = "button";
    act.addEventListener("click", () => {
      dismissToast(toast);
      onAction();
    });
    actionsEl.append(act);
  }
  const close = element("button", "关闭", "text-button toast-close");
  close.type = "button";
  close.setAttribute("aria-label", "关闭提示");
  close.addEventListener("click", () => dismissToast(toast));
  actionsEl.append(close);
  toast.append(actionsEl);
  toastRegion.append(toast);

  if (duration > 0) {
    let remaining = duration;
    let startedAt = Date.now();
    let timer = setTimeout(() => dismissToast(toast), remaining);

    const pause = () => {
      clearTimeout(timer);
      remaining = Math.max(400, remaining - (Date.now() - startedAt));
    };
    const resume = () => {
      if (toast.dataset.closing) return;
      startedAt = Date.now();
      clearTimeout(timer);
      timer = setTimeout(() => dismissToast(toast), remaining);
    };
    toast.addEventListener("mouseenter", pause);
    toast.addEventListener("mouseleave", resume);
    toast.addEventListener("focusin", pause);
    toast.addEventListener("focusout", resume);
  }
  return toast;
}

function showNetworkError(text) {
  if (networkError) networkError.hidden = true;
  showToast(text, {
    type: "error",
    duration: 3000,
    actionLabel: "重试",
    onAction: refreshLocalView
  });
}

function hideNetworkError() {
  if (networkError) networkError.hidden = true;
}

async function animateCardCollapse(card) {
  if (prefersReducedMotion() || !card || !card.isConnected) return;
  const rect = card.getBoundingClientRect();
  const cs = getComputedStyle(card);
  card.style.overflow = "hidden";
  try {
    await card.animate([
      {
        opacity: 1,
        height: rect.height + "px",
        paddingTop: cs.paddingTop,
        paddingBottom: cs.paddingBottom,
        marginTop: cs.marginTop,
        borderTopWidth: cs.borderTopWidth,
        borderBottomWidth: cs.borderBottomWidth
      },
      {
        opacity: 0,
        height: "0px",
        paddingTop: "0px",
        paddingBottom: "0px",
        marginTop: "0px",
        borderTopWidth: "0px",
        borderBottomWidth: "0px"
      }
    ], { duration: 180, easing: "cubic-bezier(0.2, 0, 0, 1)", fill: "forwards" }).finished;
  } catch {
    // Ignore cancelled animation.
  }
}

async function animateCardSoftSwitch(card) {
  if (prefersReducedMotion() || !card || !card.isConnected) return;
  try {
    await card.animate(
      [{ opacity: 1 }, { opacity: 0.45 }, { opacity: 1 }],
      { duration: 180, easing: "ease-out" }
    ).finished;
  } catch {
    // Ignore cancelled animation.
  }
}
let currentView = readViewFromHash();
let currentFilter = "unsubmitted";
let currentTab = "homework";
let showDone = false;
let laterExpanded = false;
const expandedCourseDone = new Set();
const expandedOnlineCourses = new Set();
let onlineCoursesCache = [];
let onlineCoursesRequest = 0;
let onlineCoursesLoaded = false;
let draft = null;
let busy = false;
let syncing = false;
let importSession = 0;

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function symbolIcon(id) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#" + id);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

function applyCourseColors(node, identity) {
  node.style.setProperty("--course-color", identity.color);
  node.style.setProperty("--course-tint", identity.tint);
}

function addCourseTile(card, name) {
  const identity = courseIdentity(name);
  applyCourseColors(card, identity);
  const tile = element("span", "", "course-tile");
  tile.setAttribute("aria-hidden", "true");
  const glyph = subjectGlyph(name);
  tile.append(glyph ? symbolIcon("subject-" + glyph) : identity.mono);
  card.append(tile);
}

function typeMarker(type) {
  const marker = element("span", types[type], "type-name " + type);
  marker.prepend(symbolIcon(type === "course" ? "icon-calendar" : "icon-" + type));
  return marker;
}

function courseChip(name) {
  const chip = element("span", name, "course-top");
  chip.title = name;
  return chip;
}

// 库内无时区的时间均为北京时间。手机不在东八区时也用同一时刻、同一天分组。
function timestamp(value) {
  if (!value) return NaN;
  const iso = String(value).replace(" ", "T");
  return Date.parse(/(?:Z|[+-]\d\d:\d\d)$/i.test(iso) ? iso : iso + "+08:00");
}

function getBounds(now) {
  const offset = 8 * hour;
  const tomorrow = (Math.floor((now + offset) / day) + 1) * day - offset;
  return { tomorrow, later: tomorrow + 7 * day };
}

function shortDate(deadline) {
  const date = new Date(deadline + 8 * hour);
  return String(date.getUTCMonth() + 1).padStart(2, "0") + "." + String(date.getUTCDate()).padStart(2, "0");
}

function shortTime(value) {
  const date = new Date(value + 8 * hour);
  return String(date.getUTCHours()).padStart(2, "0") + ":" + String(date.getUTCMinutes()).padStart(2, "0");
}

function countdown(deadline, now) {
  if (!Number.isFinite(deadline)) return "无截止时间";
  const date = shortDate(deadline);
  const remaining = deadline - now;
  const days = Math.floor(Math.abs(remaining) / day);
  const hours = Math.floor(Math.abs(remaining) / hour) % 24;
  if (remaining < 0) return date + " · 已过期 " + (days ? days + " 天" : hours ? hours + " 小时" : "不足 1 小时");
  const time = [days && days + " 天", hours && hours + " 小时"].filter(Boolean).join(" ");
  return date + " · " + (time ? "还剩 " + time : "还剩不到 1 小时");
}

function examLifecycle(task, now) {
  // 考试生命周期规则：
  // 1) 平台已确认完成（status=done）→ 已结束；
  // 2) 同时有 start_at 与 due_at 且 end > start：now < start 待考，start <= now < end 正在进行，now >= end 已结束；
  // 3) 仅有 start_at（或 due_at <= start_at）：now < start 待考，当天 23:59:59 前视为正在进行，次日 00:00 后已结束；
  // 4) 仅有 due_at：now < due 待考，now >= due 已结束；
  // 5) 均无时间（如教务 kssj 未公布）：归为待考（时间未公布）。
  const start = timestamp(task.start_at);
  const due = timestamp(task.due_at);
  const hasStart = Number.isFinite(start);
  const hasDue = Number.isFinite(due);
  const hasRange = hasStart && hasDue && due > start;
  const refTime = hasStart ? start : (hasDue ? due : NaN);

  let phase = "upcoming";
  if (task.status === "done") {
    phase = "ended";
  } else if (hasRange) {
    if (now < start) phase = "upcoming";
    else if (now < due) phase = "ongoing";
    else phase = "ended";
  } else if (hasStart) {
    if (now < start) phase = "upcoming";
    else if (now < getBounds(start).tomorrow) phase = "ongoing";
    else phase = "ended";
  } else if (hasDue) {
    phase = now < due ? "upcoming" : "ended";
  } else {
    phase = "upcoming";
  }

  const label = phase === "ongoing" ? "正在进行" : phase === "ended" ? "已结束" : "待考";
  let timeText = "";
  if (hasRange) {
    const sameDay = getBounds(start).tomorrow === getBounds(due).tomorrow;
    const span = sameDay
      ? `${shortDate(start)} ${shortTime(start)}–${shortTime(due)}`
      : `${shortDate(start)} ${shortTime(start)} – ${shortDate(due)} ${shortTime(due)}`;
    if (phase === "upcoming") {
      timeText = `${span} · 未开考`;
    } else if (phase === "ongoing") {
      timeText = `${span} · 进行中`;
    } else {
      timeText = span;
    }
  } else if (Number.isFinite(refTime)) {
    if (phase === "ended") {
      timeText = `${shortDate(refTime)} ${shortTime(refTime)}`;
    } else if (phase === "ongoing") {
      timeText = `${shortDate(refTime)} ${shortTime(refTime)} 开考`;
    } else {
      timeText = hasStart
        ? `${shortDate(refTime)} ${shortTime(refTime)} 开考`
        : `${shortDate(refTime)} ${shortTime(refTime)} 截止 · 未开考`;
    }
  } else if (task.due_date_hint) {
    timeText = `${task.due_date_hint} · 具体时间未定`;
  } else if (phase !== "ended") {
    timeText = "时间未公布";
  }

  return {
    phase,
    label,
    timeText,
    refTime,
    sortAt: Number.isFinite(refTime) ? refTime : Infinity,
    isEnded: phase === "ended",
  };
}

function httpUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol === "http:" || url.protocol === "https:") return url.href;
  } catch {
    // Missing and invalid URLs both have no usable entry.
  }
  return "";
}

function localDateInput(value) {
  const time = timestamp(value);
  if (!Number.isFinite(time)) return "";
  return new Date(time + 8 * hour).toISOString().slice(0, 16);
}

function compareByDueAsc(a, b) {
  const ta = timestamp(a.due_at);
  const tb = timestamp(b.due_at);
  const fa = Number.isFinite(ta);
  const fb = Number.isFinite(tb);
  if (fa && fb) return ta - tb;
  if (fa) return -1;
  if (fb) return 1;
  return (a.title || "").localeCompare(b.title || "", "zh-CN");
}

function compareExams(a, b, now) {
  const ta = examLifecycle(a, now).sortAt;
  const tb = examLifecycle(b, now).sortAt;
  return ta === tb ? (a.title || "").localeCompare(b.title || "", "zh-CN") : ta - tb;
}

const REMOTE_LINK_NOTICE = "手机浏览器打开平台页需要先在该浏览器登录平台账号；登录态保存在电脑上，不会带到手机。";

function makeRemoteNotice() {
  const note = element("p", REMOTE_LINK_NOTICE, "remote-link-note");
  note.setAttribute("role", "note");
  return note;
}

function makeExternalControl({ label, url, platform, className, disabled = false, title = "" }) {
  const safeUrl = httpUrl(url);
  if (isRemoteViewer && !disabled && safeUrl) {
    const link = element("a", label, className + " is-external-link");
    link.href = safeUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    if (title) link.title = title;
    link.addEventListener("click", (event) => event.stopPropagation());
    return link;
  }
  const btn = element("button", label, className);
  btn.type = "button";
  btn.disabled = disabled || !safeUrl;
  if (title) btn.title = title;
  if (!btn.disabled) {
    btn.dataset.openUrl = safeUrl;
    btn.dataset.openPlatform = platform;
  }
  return btn;
}

function makeCard(task, now, hideCourse = false) {
  const card = element("article", "", "card");
  card.tabIndex = 0;
  const type = Object.hasOwn(types, task.type) ? task.type : "notice";
  const body = element("div", "", "card-body");
  const examState = type === "exam" ? examLifecycle(task, now) : null;
  const isDone = examState ? examState.isEnded : task.status === "done";
  card.classList.toggle("done", isDone);
  const source = Object.hasOwn(sources, task.source) ? sources[task.source] : task.source;
  const courseName = normalizeCourse(task.course);
  const content = element("div", "", "card-content");
  content.append(body);
  addCourseTile(card, courseName);
  card.append(content);

  const top = element("div", "", "card-top");
  if (!hideCourse) top.append(courseChip(courseName));
  top.append(typeMarker(type), element("span", source || "手动", "source-name"));
  body.append(top);

  const heading = element("h3", task.title || "未命名事务");
  heading.title = heading.textContent;
  body.append(heading);

  const meta = element("div", "", "card-meta");
  if (examState) {
    const badgeCls = examState.phase === "ongoing"
      ? "badge exam-ongoing-badge"
      : examState.phase === "ended"
        ? "badge done-badge"
        : "badge exam-upcoming-badge";
    meta.append(element("span", examState.label, badgeCls));
    if (examState.timeText) {
      meta.append(element("span", examState.timeText, "countdown"));
    }
  } else {
    const deadline = timestamp(task.due_at);
    if (isDone) {
      meta.append(element("span", "已完成", "badge done-badge"));
    }
    if (Number.isFinite(deadline) || !isDone) {
      const dateLabel = !Number.isFinite(deadline) && task.due_date_hint
        ? task.due_date_hint + " · 具体时间未定"
        : countdown(deadline, now);
      meta.append(element("span", dateLabel, "countdown" + (deadline < now && !isDone ? " overdue" : "")));
    }
  }
  if (task.source === "manual" && !isDone) {
    meta.append(element("span", "手动导入 · 完成后可忽略", "manual-hint"));
  }
  body.append(meta);

  const controls = element("div", "", "card-actions");
  if (serverNative) {
    const portal = platformPortal(task.source, null, "card-action card-open-link");
    if (portal) controls.append(portal);
  } else if (task.source !== "manual" || task.url) {
    const kind = Object.hasOwn(actions, task.url_kind) ? task.url_kind : "none";
    const url = httpUrl(task.url);
    // 自考型考试（学习通/易班）给到考试入口直链；固定场次考试仍是通知/课程级入口。
    const navLabel = kind === "notice" && type === "exam" ? "查看考试通知"
      : kind === "detail" && type === "homework" ? "打开作业"
      : kind === "detail" && type === "exam" ? (task.status === "done" ? "查看考试" : "打开考试")
      : actions[kind];
    const navDisabled = serverDemo || task.source_state === "needs_reauth" || kind === "none" || !url;
    const navTitle = kind === "detail" && type === "exam"
      ? (task.status === "done" ? "在平台打开考试结果页（需要登录态）" : "在平台打开考试入口（需要登录态）")
      : task.source_state === "needs_reauth" ? "登录已失效，重新授权后可打开"
      : isRemoteViewer && !navDisabled ? "在手机浏览器打开原页面（需在手机浏览器登录）"
      : "";
    const navEl = makeExternalControl({
      label: url ? navLabel : actions.none,
      url,
      platform: task.source,
      className: "card-action card-open-link",
      disabled: navDisabled,
      title: navTitle,
    });
    controls.append(navEl);
  }
  const ignore = element("button", "忽略", "card-action card-ignore");
  ignore.type = "button";
  ignore.disabled = demoMode;
  ignore.title = demoMode ? "样例任务仅供预览" : "隐藏后可在「已忽略」里恢复或彻底删除";
  ignore.onclick = async () => {
    ignore.disabled = true;
    try {
      await request(api + "/api/ignore", { task_id: task.id });
      refreshIgnoredButton();
      await animateCardCollapse(card);
      allTasks = await taskList(await request(api + "/api/tasks"));
      saveCachedTasks(allTasks);
      renderTasks(allTasks);
      showToast("已忽略，可在「已忽略」里恢复或彻底删除", { type: "success", duration: 2200 });
    } catch {
      ignore.disabled = false;
      showToast("忽略失败，请重试", { type: "error", duration: 2500 });
    }
  };
  controls.append(ignore);
  content.append(controls);

  if (task.source_state === "needs_reauth") {
    card.append(element("p", "登录已失效，需重新授权", "warning"));
  } else if (task.source_state === "stale") {
    card.append(element("p", "数据可能已过期", "stale"));
  }
  return card;
}

function statePanel(title, detail, kind) {
  const panel = element("div", "", "state-panel " + kind);
  panel.setAttribute("role", "status");
  panel.append(element("h2", title), element("p", detail));
  return panel;
}

function makeSkeleton() {
  const wrap = element("div", "", "skeleton-list");
  wrap.setAttribute("role", "status");
  wrap.setAttribute("aria-label", "正在读取事务");
  wrap.append(element("span", "正在读取事务…", "sr-only"));
  const widths = [
    { title: "sk sk-title", meta: "sk sk-meta" },
    { title: "sk sk-title sk-title-mid", meta: "sk sk-meta sk-meta-short" },
    { title: "sk sk-title sk-title-short", meta: "sk sk-meta" }
  ];
  for (const spec of widths) {
    const card = element("div", "", "skeleton-card");
    card.setAttribute("aria-hidden", "true");
    const content = element("div", "", "sk-content");
    const body = element("div", "", "sk-body");
    body.append(element("span", "", spec.title), element("span", "", spec.meta));
    const actionsEl = element("div", "", "sk-actions");
    actionsEl.append(element("span", "", "sk sk-btn"), element("span", "", "sk sk-btn sk-btn-sm"));
    content.append(body, actionsEl);
    card.append(element("span", "", "sk sk-tag"), content);
    wrap.append(card);
  }
  return wrap;
}

function emptyTaskPanel(hasTasks) {
  const actions = element("div", "", "state-actions");
  function action(text, attr, hint) {
    const button = element("button", "", actions.childElementCount ? "secondary" : "primary");
    button.type = "button";
    button.dataset[attr] = "";
    if (hint) {
      button.classList.add("choice");
      button.append(element("strong", text), element("span", hint));
    } else {
      button.textContent = text;
    }
    if (attr === "syncAll" && syncing) {
      button.disabled = true;
      button.replaceChildren(document.createTextNode("同步中…"));
      button.setAttribute("aria-busy", "true");
    }
    actions.append(button);
  }

  let panel;
  const hasConnected = connected().length > 0;
  if (!hasTasks && currentTab === "exam") {
    panel = statePanel("还没有考试", "考试会在平台发布后自动出现在这里。你也可以粘贴一条考试通知。", "empty");
    if (hasConnected) action("全部同步", "syncAll");
    else action("连接平台", "connect");
    action("手动导入", "import");
  } else if (!hasTasks && currentTab === "course") {
    panel = statePanel("还没有网课", hasConnected
      ? "网课会跟着作业一起同步过来。也可以粘贴一条课程通知。"
      : "先连接平台，或粘贴一条课程通知，网课就会出现在这里。", "empty");
    if (hasConnected) action("全部同步", "syncAll");
    else action("连接平台", "connect");
    action("手动导入", "import");
  } else if (!hasTasks && !allTasks.length && !hasConnected) {
    panel = statePanel("还没有作业或考试", "先做下面一件事，作业和考试就会出现在这里。", "empty");
    actions.classList.add("state-choices");
    action("连接平台", "connect", "登录学习通、易班或雨课堂，之后自动同步");
    action("手动导入", "import", "粘贴一条作业或考试通知");
    action("导入日程表", "importTimetable", "上传教务 PDF，或粘贴课程文本");
  } else if (!hasTasks) {
    const title = allTasks.length ? "还没有" + document.querySelector("#tab-title").textContent : "还没有作业或考试";
    panel = statePanel(title, hasConnected
      ? "同步已连接的平台，或粘贴一条作业、考试通知。"
      : "连接平台后会自动同步。也可以粘贴一条通知，或导入日程表。", "empty");
    if (hasConnected) action("全部同步", "syncAll");
    else action("连接平台", "connect");
    action("手动导入", "import");
    if (!hasConnected) action("导入日程表", "importTimetable");
  } else {
    const isExamTab = currentTab === "exam";
    const title = {
      unsubmitted: isExamTab ? "没有待考的考试" : "没有未交的任务",
      week: isExamTab ? "未来 7 天没有考试" : "未来 7 天没有要交的",
      all: isExamTab ? "已结束的考试先收起来了" : "已完成的先收起来了"
    }[currentFilter] || "暂无事务";
    const detail = currentFilter === "week"
      ? "切到「全部」，可以查看其他时间的事项。"
      : showDone
        ? "当前筛选下没有符合条件的条目。"
        : isExamTab
          ? "打开「显示已考完」，可以看到往期考试。"
          : "打开「显示已完成」，可以看到已完成的作业。";
    panel = statePanel(title, detail, "empty");
    action("查看全部事务", "resetFilter");
    if (hasConnected) action("全部同步", "syncAll");
    else action("手动导入", "import");
  }
  panel.append(actions);
  return panel;
}

function isClosedAndExpired(task, now) {
  // 考试由生命周期（待考/正在进行/已结束）统一管理，不在此丢弃；
  // 作业/通知截止时间已过（没法补）不再展示。
  if (task.type === "exam") return false;
  const deadline = timestamp(task.due_at);
  return Number.isFinite(deadline) && deadline < now;
}

function visibleTasks(tasks, now) {
  return tasks.filter((task) => !isClosedAndExpired(task, now));
}

// 作业/通知与列表同一套可见性。已过期不展示；showDone 关闭时已完成不展示。
// filter 与「全部 / 未交 / 7天内」一致。考试不走这里。
function homeworkVisible(task, now, filter = currentFilter) {
  if (isClosedAndExpired(task, now)) return false;
  const isDone = task.status === "done";
  if (filter === "unsubmitted") return !isDone;
  if (!showDone && isDone) return false;
  if (filter === "week") {
    const deadline = timestamp(task.due_at);
    return Number.isFinite(deadline) && deadline < getBounds(now).later;
  }
  return true;
}

function filterTasks(tasks, now) {
  if (currentTab === "course") return tasks.slice();
  const { later } = getBounds(now);
  const isExamTab = currentTab === "exam";
  return tasks.filter((task) => {
    if (isExamTab) {
      const ex = examLifecycle(task, now);
      if (currentFilter === "unsubmitted") {
        return !ex.isEnded;
      }
      if (!showDone && ex.isEnded) {
        return false;
      }
      if (currentFilter === "week") {
        return !ex.isEnded && Number.isFinite(ex.refTime) && ex.refTime < later;
      }
      return true;
    }
    return homeworkVisible(task, now);
  });
}

function updateControls(tasks, now) {
  const { later } = getBounds(now);
  const isExamTab = currentTab === "exam";
  let doneTotal = 0;
  let unsubmittedTotal = 0;
  let weekTotal = 0;
  let allTotal = 0;

  for (const task of tasks) {
    if (isExamTab) {
      const ex = examLifecycle(task, now);
      if (ex.isEnded) doneTotal++;
      else unsubmittedTotal++;
      if (!ex.isEnded && Number.isFinite(ex.refTime) && ex.refTime < later) {
        weekTotal++;
      }
    } else {
      if (task.status === "done" && !isClosedAndExpired(task, now)) doneTotal++;
      if (homeworkVisible(task, now, "unsubmitted")) unsubmittedTotal++;
      if (homeworkVisible(task, now, "week")) weekTotal++;
      if (homeworkVisible(task, now, "all")) allTotal++;
    }
  }

  const unsubLabel = filterBar.querySelector('[data-filter="unsubmitted"] .filter-label');
  if (unsubLabel) unsubLabel.textContent = "未完成";
  const toggleDoneLabel = document.querySelector("#toggle-done-label");
  if (toggleDoneLabel) toggleDoneLabel.textContent = isExamTab ? "显示已考完" : "显示已完成";

  doneCountEl.textContent = String(doneTotal);
  toggleDone.checked = showDone;

  const counts = {
    all: isExamTab ? (showDone ? tasks.length : unsubmittedTotal) : allTotal,
    unsubmitted: unsubmittedTotal,
    week: weekTotal
  };

  for (const btn of filterBar.querySelectorAll("[data-filter]")) {
    const key = btn.dataset.filter;
    const active = key === currentFilter;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-checked", String(active));
    const badge = btn.querySelector("[data-count]");
    if (badge) badge.textContent = String(counts[key] ?? 0);
  }

  if (viewSwitch) {
    for (const btn of viewSwitch.querySelectorAll("[data-view]")) {
      const active = btn.dataset.view === currentView;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }
  }
}

function renderTimeView(filtered, now) {
  const { tomorrow, later } = getBounds(now);
  const isExamTab = currentTab === "exam";
  const groups = isExamTab
    ? [
      { key: "ongoing", name: "正在进行", items: [] },
      { key: "upcoming", name: "待考", items: [] },
      { key: "ended", name: "已结束", items: [] }
    ]
    : [
      { key: "today", name: "今天", items: [] },
      { key: "week", name: "7 天内", items: [] },
      { key: "later", name: "更晚", items: [] },
      { key: "nodue", name: "无截止时间", items: [] },
      { key: "done", name: "已完成", items: [] }
    ];

  for (const task of filtered) {
    if (isExamTab) {
      const ex = examLifecycle(task, now);
      if (ex.phase === "ongoing") groups[0].items.push(task);
      else if (ex.phase === "upcoming") groups[1].items.push(task);
      else groups[2].items.push(task);
      continue;
    }
    const deadline = timestamp(task.due_at);
    if (!Number.isFinite(deadline)) {
      if (task.status === "done") groups[4].items.push(task);
      else groups[3].items.push(task);
    } else if (deadline < tomorrow) groups[0].items.push(task);
    else if (deadline < later) groups[1].items.push(task);
    else groups[2].items.push(task);
  }

  const fragment = document.createDocumentFragment();
  let visibleCardsSoFar = 0;

  for (const group of groups) {
    const { key, name, items } = group;
    if (!items.length) continue;
    if (isExamTab) {
      items.sort((a, b) => compareExams(a, b, now));
    } else {
      items.sort(compareByDueAsc);
    }

    const section = element("section", "", "task-group group-" + key);
    section.append(element("h2", `${name} · ${items.length}`, "group-heading"));

    const list = element("div", "", "card-list");
    const priorVisible = visibleCardsSoFar;
    const previewLimit = Math.min(LATER_PREVIEW_MAX, Math.max(0, FIRST_SCREEN_LIMIT - priorVisible));
    const shouldCapLater = key === "later" && currentFilter === "unsubmitted" && !laterExpanded;
    const cap = shouldCapLater ? previewLimit : items.length;
    const hiddenCount = shouldCapLater && items.length > cap ? items.length - cap : 0;

    for (let i = 0; i < items.length; i++) {
      const card = makeCard(items[i], now);
      if (hiddenCount > 0 && i >= cap) {
        card.hidden = true;
        card.dataset.laterOverflow = "true";
      } else {
        visibleCardsSoFar++;
      }
      list.append(card);
    }
    section.append(list);

    if (hiddenCount > 0) {
      const more = element("button", `展开其余 ${hiddenCount} 条`, "more-btn");
      more.type = "button";
      more.dataset.toggleLater = "expand";
      section.append(more);
    } else if (key === "later" && currentFilter === "unsubmitted" && laterExpanded && items.length > previewLimit) {
      const less = element("button", "收起部分更晚事务", "more-btn");
      less.type = "button";
      less.dataset.toggleLater = "collapse";
      section.append(less);
    }

    fragment.append(section);
  }

  inbox.replaceChildren(fragment);
}

function formatOnlineNextLabel(next) {
  if (!next) return "";
  const kindLabel = next.kind === "quiz" ? "章节测验" : "视频";
  const chapPart = next.chapter_no ? `第 ${next.chapter_no} 章` : "章节";
  const secPart = next.section_no ? ` (${next.section_no})` : "";
  const titlePart = next.title || next.section_title || kindLabel;
  return `${chapPart}${secPart} · ${kindLabel} · ${titlePart}`;
}

function filterOnlineCourses(courses) {
  if (!Array.isArray(courses)) return [];
  return courses.filter((c) => {
    if (!c || typeof c !== "object") return false;
    const chs = Array.isArray(c.chapters) ? c.chapters : [];
    return chs.some((ch) =>
      Array.isArray(ch?.items) && ch.items.some((it) => it && (it.kind === "video" || it.kind === "quiz"))
    );
  });
}

async function openExternalUrl(platform, url) {
  if (serverNative) {
    const portal = platformPortal(platform);
    if (portal) portal.click();
    return;
  }
  const safeUrl = httpUrl(url);
  if (!safeUrl) return;
  if (serverDemo) {
    showToast("演示模式不打开外部学习平台。", { duration: 2200 });
    return;
  }
  if (isRemoteViewer) {
    // 远程/手机端使用真 <a> 触发导航，避免 iOS Safari 拦截异步 window.open 弹窗。
    const anchor = document.createElement("a");
    anchor.href = safeUrl;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    anchor.style.display = "none";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    return;
  }
  try {
    const res = await fetch(api + "/api/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ platform, url: safeUrl }),
    });
    if (!res.ok) {
      // 带登录态的窗口没打开（缺 cookie、缺 Edge、子进程崩溃等）：回退到系统默认浏览器，
      // 并把后端给的原因告诉用户，而不是静默失败。
      const body = await res.json().catch(() => null);
      const detail = apiErrorMessage(body?.detail) || "";
      const opened = window.open(safeUrl, "_blank", "noopener,noreferrer");
      if (!opened) {
        showToast(detail || "没能打开页面，请检查浏览器是否拦截了弹窗。", { type: "error", duration: 3200 });
      } else if (detail) {
        showToast(detail + "，已改用默认浏览器打开。", { duration: 3000 });
      }
    }
  } catch {
    const opened = window.open(safeUrl, "_blank", "noopener,noreferrer");
    if (!opened) showToast("没能打开页面，请检查浏览器是否拦截了弹窗。", { type: "error", duration: 3000 });
  }
}

function renderOnlineCoursesPanel() {
  const courses = filterOnlineCourses(onlineCoursesCache);
  setTabCount("course", courses.length);
  if (!courses.length) {
    const hasConnected = connected().length > 0;
    const panel = statePanel(
      "还没有含视频或测验的网课",
      hasConnected
        ? "这里只显示有视频或章节测验的网课。点「全部同步」拉取最新章节进度。"
        : "先连接学习通、雨课堂或中国大学 MOOC，有视频或章节测验的网课会自动出现在这里。",
      "empty"
    );
    const actionsEl = element("div", "", "state-actions");
    const btn = element("button", hasConnected ? (syncing ? "同步中…" : "全部同步") : "连接平台", "primary");
    btn.type = "button";
    if (hasConnected) {
      btn.dataset.syncAll = "";
      btn.disabled = syncing;
      if (syncing) btn.setAttribute("aria-busy", "true");
    } else {
      btn.dataset.connect = "";
    }
    actionsEl.append(btn);
    panel.append(actionsEl);
    inbox.replaceChildren(panel);
    return;
  }

  const fragment = document.createDocumentFragment();
  if (isRemoteViewer) {
    fragment.append(makeRemoteNotice());
  }
  for (const course of courses) {
    const displayName = normalizeCourse(course.name);
    const total = Math.max(0, Number(course.items_total || 0));
    const done = Math.min(total, Math.max(0, Number(course.items_done || 0)));
    const pct = total > 0 ? Math.round((done / total) * 100) : 0;
    const openUrl = httpUrl(course.open_url);
    const courseKeyId = `${course.source}:${course.course_id || displayName}`;
    const isExpanded = expandedOnlineCourses.has(courseKeyId);

    const card = element("section", "", "course-card online-course-card" + (openUrl && !isRemoteViewer ? " is-clickable" : ""));
    if (openUrl) {
      card.dataset.courseOpenUrl = openUrl;
      card.dataset.courseOpenPlatform = course.source;
      if (!isRemoteViewer) {
        card.tabIndex = 0;
        card.setAttribute("role", "link");
        card.setAttribute("aria-label", `打开网课 ${displayName}`);
        card.addEventListener("click", (event) => {
          if (event.target.closest("button, a, [data-open-url], .online-chapters")) return;
          openExternalUrl(course.source, openUrl);
        });
        card.addEventListener("keydown", (event) => {
          if (event.target !== card) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            openExternalUrl(course.source, openUrl);
          }
        });
      }
    }

    addCourseTile(card, displayName);

    const mainCol = element("div", "", "online-course-main");

    const head = element("div", "", "course-card-head");
    const titleEl = element("h3", displayName);
    titleEl.title = displayName;
    head.append(
      titleEl,
      element("span", sources[course.source] || course.source, "source-name online-source-pill")
    );
    if (openUrl) {
      if (isRemoteViewer && !serverDemo) {
        const openLink = element("a", "打开课程 ›", "online-open-hint is-external-link");
        openLink.href = openUrl;
        openLink.target = "_blank";
        openLink.rel = "noopener noreferrer";
        openLink.title = "在手机浏览器打开课程页";
        head.append(openLink);
      } else {
        head.append(element("span", "打开课程 ›", "online-open-hint"));
      }
    }

    const meta = element("div", "", "course-card-meta");
    meta.append(
      element("span", `已完成 ${done}/${total}`, "online-progress-text"),
      element("span", `${pct}%`, "online-pct"),
      element("span", `${course.chapter_count || (course.chapters?.length || 0)} 章`)
    );

    const bar = element("div", "", "course-progress");
    const fill = element("span", "", "course-progress-fill");
    fill.style.width = pct + "%";
    bar.append(fill);

    mainCol.append(head, meta, bar);

    // 下一项未完成视频/章节测验
    const next = course.next;
    if (next) {
      const nextRow = element("div", "", "online-next-row");
      const nextInfo = element("div", "", "online-next-info");
      nextInfo.append(
        element("span", next.kind === "quiz" ? "测验" : "视频", "online-kind-badge " + (next.kind === "quiz" ? "is-quiz" : "is-video")),
        element("span", formatOnlineNextLabel(next), "online-next-text")
      );
      const nextUrl = httpUrl(next.url) || openUrl;
      const nextActions = element("div", "", "online-next-actions");
      const goEl = makeExternalControl({
        label: "去完成",
        url: nextUrl,
        platform: course.source,
        className: "primary online-go-btn",
        disabled: serverDemo || !nextUrl,
      });
      nextActions.append(goEl);
      nextRow.append(nextInfo, nextActions);
      mainCol.append(nextRow);
    } else {
      const doneRow = element("div", "", "online-next-row is-all-done");
      doneRow.append(element("span", "全部视频与章节测验已完成", "online-all-done-text"));
      if (openUrl) {
        const doneActions = element("div", "", "online-next-actions");
        const openEl = makeExternalControl({
          label: "进入课程",
          url: openUrl,
          platform: course.source,
          className: "secondary online-go-btn",
          disabled: serverDemo,
        });
        doneActions.append(openEl);
        doneRow.append(doneActions);
      }
      mainCol.append(doneRow);
    }

    // 底部工具行：展开章节 + 忽略此课程
    const foot = element("div", "", "online-course-foot");
    const chapters = Array.isArray(course.chapters) ? course.chapters : [];
    if (chapters.length) {
      const toggleCh = element("button", isExpanded ? "收起章节" : `查看章节 (${chapters.length})`, "text-button online-chapters-toggle");
      toggleCh.type = "button";
      toggleCh.setAttribute("aria-expanded", String(isExpanded));
      toggleCh.onclick = (event) => {
        event.stopPropagation();
        if (expandedOnlineCourses.has(courseKeyId)) expandedOnlineCourses.delete(courseKeyId);
        else expandedOnlineCourses.add(courseKeyId);
        renderOnlineCoursesPanel();
      };
      foot.append(toggleCh);
    }

    const ign = element("button", "忽略此课程", "course-ignore");
    ign.type = "button";
    ign.disabled = demoMode;
    ign.title = demoMode ? "样例数据仅供预览" : "隐藏该课程（可在「已忽略」里恢复或彻底删除）";
    ign.onclick = async (event) => {
      event.stopPropagation();
      ign.disabled = true;
      try {
        await request(api + "/api/ignore", { course: course.name, source: course.source });
        refreshIgnoredButton();
        await refreshOnlineCourses();
        allTasks = await taskList(await request(api + "/api/tasks"));
        saveCachedTasks(allTasks);
        renderTasks(allTasks);
        showToast("已忽略 " + displayName, { type: "success", duration: 2200 });
      } catch {
        ign.disabled = false;
        showToast("忽略失败，请重试", { type: "error", duration: 2500 });
      }
    };
    foot.append(ign);
    mainCol.append(foot);

    // 展开的章节列表
    if (isExpanded && chapters.length) {
      const chWrap = element("div", "", "online-chapters");
      for (const ch of chapters) {
        const chSec = element("div", "", "online-chapter-group");
        const chItems = Array.isArray(ch.items) ? ch.items : [];
        const chDone = chItems.filter((it) => it.status === "done").length;
        const chHead = element("div", "", "online-chapter-head");
        chHead.append(
          element("span", `第 ${ch.no} 章 · ${ch.title || ""}`, "online-chapter-title"),
          element("span", `${chDone}/${chItems.length}`, "online-chapter-stat")
        );
        chSec.append(chHead);

        const chList = element("ul", "", "online-chapter-items");
        for (const it of chItems) {
          const li = element("li", "", "online-item-row" + (it.status === "done" ? " is-done" : it.status === "todo" ? " is-todo" : ""));
          const dot = element("span", "", "online-item-dot");
          dot.setAttribute("aria-hidden", "true");
          const kindBadge = element("span", it.kind === "quiz" ? "测验" : "视频", "online-kind-mini " + (it.kind === "quiz" ? "is-quiz" : "is-video"));
          const label = (it.section_no ? it.section_no + " " : "") + (it.title || "");
          const itUrl = httpUrl(it.url) || openUrl;
          const itemEl = makeExternalControl({
            label,
            url: itUrl,
            platform: course.source,
            className: "online-item-link",
            disabled: serverDemo || !itUrl,
            title: label,
          });
          const stText = it.status === "done" ? "已完成" : "未完成";
          li.append(dot, kindBadge, itemEl, element("span", stText, "online-item-status"));
          chList.append(li);
        }
        chSec.append(chList);
        chWrap.append(chSec);
      }
      mainCol.append(chWrap);
    }

    card.append(mainCol);
    fragment.append(card);
  }
  fragment.append(element("p", `共 ${courses.length} 门含视频/测验的网课`, "list-end"));
  inbox.replaceChildren(fragment);
}

async function refreshOnlineCourses() {
  const requestId = ++onlineCoursesRequest;
  let data;
  try {
    data = await (await request(api + "/api/online-courses")).json();
  } catch {
    if (currentTab === "course" && !onlineCoursesLoaded) {
      renderOnlineCoursesPanel();
    }
    return;
  }
  if (requestId !== onlineCoursesRequest) return;
  onlineCoursesCache = filterOnlineCourses(data?.courses);
  onlineCoursesLoaded = true;
  setTabCount("course", onlineCoursesCache.length);
  if (currentTab === "course") renderOnlineCoursesPanel();
}

function renderCourseOverview(all, now) {
  renderOnlineCoursesPanel();
}

function renderCourseView(all, filtered, now) {
  const isExamTab = currentTab === "exam";
  const isDoneTask = (t) => (isExamTab ? examLifecycle(t, now).isEnded : t.status === "done");
  // 整课忽略和删除均按平台、原课名定位，同名课不能共用一个操作按钮。
  const groupKey = (task) => `${task.source}|${task.course || ""}`;
  const fullTotals = new Map();
  for (const task of all) {
    if (!isExamTab && !homeworkVisible(task, now, "all")) continue;
    const key = groupKey(task);
    let stat = fullTotals.get(key);
    if (!stat) {
      stat = { total: 0, unsubmitted: 0 };
      fullTotals.set(key, stat);
    }
    stat.total++;
    if (!isDoneTask(task)) stat.unsubmitted++;
  }

  const courseMap = new Map();
  for (const task of filtered) {
    const key = groupKey(task);
    let group = courseMap.get(key);
    if (!group) {
      group = { key, name: normalizeCourse(task.course), active: [], done: [], nearestActiveDue: Infinity, nearestAnyDue: Infinity };
      courseMap.set(key, group);
    }
    const deadline = isExamTab ? examLifecycle(task, now).refTime : timestamp(task.due_at);
    if (Number.isFinite(deadline) && deadline < group.nearestAnyDue) {
      group.nearestAnyDue = deadline;
    }
    if (isDoneTask(task)) {
      group.done.push(task);
    } else {
      group.active.push(task);
      if (Number.isFinite(deadline) && deadline < group.nearestActiveDue) {
        group.nearestActiveDue = deadline;
      }
    }
  }

  const useFullTotals = currentFilter === "all" || currentFilter === "unsubmitted";
  const courses = Array.from(courseMap.values()).map((group) => {
    const full = fullTotals.get(group.key) || { total: 0, unsubmitted: 0 };
    const unsubmittedCount = useFullTotals ? full.unsubmitted : group.active.length;
    const totalCount = useFullTotals ? full.total : (group.active.length + group.done.length);
    const nearestDue = Number.isFinite(group.nearestActiveDue) ? group.nearestActiveDue : group.nearestAnyDue;
    return { ...group, unsubmittedCount, totalCount, nearestDue };
  });

  courses.sort((a, b) => {
    if (b.unsubmittedCount !== a.unsubmittedCount) return b.unsubmittedCount - a.unsubmittedCount;
    if (a.nearestDue !== b.nearestDue) return a.nearestDue - b.nearestDue;
    const aUnnamed = a.name === UNNAMED_COURSE ? 1 : 0;
    const bUnnamed = b.name === UNNAMED_COURSE ? 1 : 0;
    if (aUnnamed !== bUnnamed) return aUnnamed - bUnnamed;
    if (b.totalCount !== a.totalCount) return b.totalCount - a.totalCount;
    return a.name.localeCompare(b.name, "zh-CN");
  });

  const fragment = document.createDocumentFragment();
  const compareTasks = isExamTab ? (a, b) => compareExams(a, b, now) : compareByDueAsc;
  courses.forEach((course, index) => {
    course.active.sort(compareTasks);
    course.done.sort(compareTasks);

    const section = element("section", "", "task-group course-group" + (course.unsubmittedCount === 0 ? " course-all-done" : ""));
    section.dataset.course = course.name;
    const heading = element("h2", "", "group-heading heading-row");
    applyCourseColors(heading, courseIdentity(course.name));
    heading.append(courseChip(course.name), element("span", `${isExamTab ? "待考" : "未交"} ${course.unsubmittedCount} / 共 ${course.totalCount}`));
    const firstTask = course.active[0] || course.done[0];
    if (firstTask?.course?.trim() && firstTask.source) {
      const ign = element("button", "忽略此课程", "course-ignore");
      ign.type = "button";
      ign.disabled = demoMode;
      ign.title = `隐藏${sources[firstTask.source] || firstTask.source}的这门课（可在「已忽略」里恢复或彻底删除）`;
      ign.onclick = async () => {
        ign.disabled = true;
        try {
          await request(api + "/api/ignore", { course: firstTask.course, source: firstTask.source });
          refreshIgnoredButton();
          await refreshOnlineCourses();
          allTasks = await taskList(await request(api + "/api/tasks"));
          saveCachedTasks(allTasks);
          renderTasks(allTasks);
          showToast("已忽略 " + course.name, { type: "success", duration: 2200 });
        } catch {
          ign.disabled = false;
          showToast("忽略失败，请重试", { type: "error", duration: 2500 });
        }
      };
      heading.append(ign);
    }
    section.append(heading);

    if (course.active.length) {
      const activeList = element("div", "", "card-list");
      for (const task of course.active) activeList.append(makeCard(task, now, true));
      section.append(activeList);
    }

    if (course.done.length) {
      const doneWrap = element("div", "", "course-done-wrap");
      const expanded = expandedCourseDone.has(course.key);
      const listId = `course-done-list-${index}`;

      const toggle = element("button", "", "group-toggle course-done-toggle");
      toggle.type = "button";
      toggle.dataset.toggleCourseDone = course.key;
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.setAttribute("aria-controls", listId);
      toggle.append(
        element("span", "▸", "chevron"),
        element("span", `${isExamTab ? "已结束" : "已完成"} · ${course.done.length} 条`, "group-title"),
        element("span", expanded ? "收起" : "点击展开", "toggle-hint")
      );
      doneWrap.append(toggle);

      const doneList = element("div", "", "card-list course-done-list");
      doneList.id = listId;
      doneList.hidden = !expanded;
      for (const task of course.done) doneList.append(makeCard(task, now, true));
      doneWrap.append(doneList);

      section.append(doneWrap);
    }

    fragment.append(section);
  });

  inbox.replaceChildren(fragment);
}

function triggerInboxFadeIn() {
  if (prefersReducedMotion()) return;
  inbox.classList.remove("inbox-fade-in");
  void inbox.offsetWidth;
  inbox.classList.add("inbox-fade-in");
  inbox.addEventListener("animationend", () => inbox.classList.remove("inbox-fade-in"), { once: true });
}

let gradesCache = [];
let gradesEditing = false;
let gradeWritePending = false;
let academicSummary = null;
let gradesRequest = 0;
let innovationCredits = { items: [], status: "loading" };
let innovationRequest = 0;

function formatMetric(value, decimals = 1) {
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  return Number.isInteger(num) ? num.toFixed(decimals) : String(Number(num.toFixed(2)));
}

function renderAcademicSummary() {
  const { gpa, earned_credits, required_credits, scope, fetched_at } = academicSummary;
  const summary = element("section", "", "card grade-summary");
  summary.setAttribute("aria-label", "教务官方学业汇总");
  const metrics = element("div", "", "grade-summary-metrics");
  const average = element("div", "", "grade-summary-metric");
  average.append(
    element("span", scope ? `平均学分绩点（${scope}）` : "平均学分绩点"),
    element("strong", gpa == null || gpa === "" ? "—" : String(gpa), "grade-summary-value")
  );
  const credits = element("div", "", "grade-summary-metric");
  const creditValues = element("div", "", "grade-summary-credits");
  const earned = earned_credits === "" ? null : earned_credits;
  const required = required_credits === "" ? null : required_credits;
  creditValues.append(
    element("strong", String(earned ?? "—")),
    element("span", "/"),
    element("strong", String(required ?? "—"))
  );
  credits.append(element("span", "已获学分 / 要求学分"), creditValues);
  if (earned != null && Number.isFinite(Number(earned)) && Number(earned) >= 0
      && Number.isFinite(Number(required)) && Number(required) > 0) {
    const progress = element("progress", "", "grade-summary-progress");
    progress.setAttribute("aria-label", "已获学分进度");
    progress.max = Number(required);
    progress.value = Math.min(Number(earned), progress.max);
    credits.append(progress);
  }
  metrics.append(average, credits);
  const provenance = typeof fetched_at === "string" && fetched_at
    ? `来自教务学业情况查询，获取于 ${fetched_at.replace("T", " ")}`
    : "来自教务学业情况查询";
  summary.append(
    element("h2", "教务官方", "grade-summary-label"),
    metrics,
    element("div", provenance, "grade-summary-meta")
  );
  return summary;
}

function renderInnovationCredits() {
  const card = element("section", "", "card grade-summary innovation-credits");
  card.setAttribute("aria-label", "创新创业 / 二课学分");
  card.append(element("h2", "创新创业 / 二课学分", "grade-summary-label"));
  const { items, fetched_at, status } = innovationCredits;
  const messages = {
    loading: "正在读取教务创新创业学分…",
    needs_reauth: "教务登录已失效，请重新登录后同步。",
    needs_vpn: "无法连接教务，请接入校园网或开启零信任（aTrust）后同步。",
    error: "暂时无法读取教务创新创业学分，请稍后重试。",
  };
  if (Object.hasOwn(messages, status)) {
    const message = messages[status] + (status !== "loading" && fetched_at ? " 当前显示上次成功获取的数据。" : "");
    const notice = element("p", message, "innovation-notice");
    notice.setAttribute("role", "status");
    card.append(notice);
  }
  if (items.length) {
    const fields = [
      ["category", "项目类别"], ["required", "最高分值要求"],
      ["earned", "有效分值"], ["returned", "退回分值"],
    ];
    const table = element("table", "", "innovation-table");
    const heading = table.createTHead().insertRow();
    for (const [, label] of fields) {
      const cell = element("th", label);
      cell.scope = "col";
      heading.append(cell);
    }
    const body = table.createTBody();
    for (const item of items) {
      const row = body.insertRow();
      for (const [key] of fields) {
        const value = item[key];
        row.append(element("td", value == null || String(value).trim() === "" ? "—" : String(value)));
      }
    }
    card.append(table);
  } else if (fetched_at || status === "idle" || status === "ok") {
    card.append(element("p", "教务暂无创新创业/二课学分记录", "innovation-notice"));
  }
  const provenance = fetched_at
    ? `来自教务创新创业学分查询，获取于 ${fetched_at.replace("T", " ")}`
    : "来自教务创新创业学分查询";
  const meta = element("div", "", "grade-summary-meta innovation-meta");
  const link = element("a", "去教务查看");
  link.href = "https://jwglxt.zstu.edu.cn/jwglxt/xmfzgl/xshdfzcx_cxXshdfzcxIndex.html?gnmkdm=N4780&layout=default";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  meta.append(element("div", provenance), element("div", "此处为教务学分汇总，范围限于教务认定的分值，不含独立活动或志愿工时记录。"), link);
  card.append(meta);
  return card;
}

function renderGradesPanel() {
  const nodes = academicSummary ? [renderAcademicSummary()] : [];
  nodes.push(renderInnovationCredits());
  const actions = element("div", "", "grade-actions");
  const edit = element("button", gradesEditing ? "完成" : "编辑", "secondary");
  edit.type = "button";
  edit.setAttribute("aria-pressed", String(gradesEditing));
  edit.disabled = gradeWritePending;
  edit.onclick = () => {
    gradesEditing = !gradesEditing;
    renderGradesPanel();
    void refreshGradesCount({ refreshCards: false });
  };
  actions.append(edit);
  nodes.push(actions);
  const visible = gradesCache.filter(g => gradesEditing || !g.ignored);
  if (!visible.length) {
    inbox.replaceChildren(...nodes, statePanel("教务暂未公布课程成绩", "", "empty"));
    return;
  }
  const list = element("div", "", "card-list");
  for (const g of visible) {
    const card = element("article", "", "card grade-card");
    const body = element("div", "", "card-body");
    const head = element("div", "", "card-top");
    head.append(element("span", "教务官方", "source-name"));
    const title = element("h3", g.course);
    const meta = element("div", "", "card-meta");
    const max = Number(g.max_score);
    meta.append(element("span", `成绩 ${g.score}${max > 0 ? " / " + g.max_score : ""}`));
    const hasGpa = g.gpa !== null && g.gpa !== undefined && g.gpa !== "" && Number.isFinite(Number(g.gpa));
    const hasGpaCredit = g.gpa_credit !== null && g.gpa_credit !== undefined && g.gpa_credit !== "" && Number.isFinite(Number(g.gpa_credit));
    const hasCredit = g.credit !== null && g.credit !== undefined && g.credit !== "" && Number.isFinite(Number(g.credit));
    if (hasGpa) meta.append(element("span", `绩点 ${formatMetric(g.gpa, 1)}`));
    if (hasGpaCredit) meta.append(element("span", `学分绩点 ${formatMetric(g.gpa_credit, 1)}`));
    if (hasCredit) meta.append(element("span", `学分 ${formatMetric(g.credit, 1)}`));
    body.append(head, title, meta);
    const score = element("div", "", "grade-score");
    score.textContent = Number(g.score).toFixed(1);
    const content = element("div", "", "card-content");
    content.append(body, score);
    card.append(content);
    if (gradesEditing) {
      card.classList.toggle("grade-ignored", Boolean(g.ignored));
      const toggle = element("button", g.ignored ? "恢复" : "忽略", "secondary");
      toggle.type = "button";
      toggle.disabled = gradeWritePending;
      toggle.onclick = () => void changeGradeVisibility(g);
      card.append(toggle);
    }
    list.append(card);
  }
  nodes.push(list);
  inbox.replaceChildren(...nodes);
}

async function changeGradeVisibility(grade) {
  if (gradeWritePending) return;
  gradeWritePending = true;
  renderGradesPanel();
  const data = { kind: "score", source: "jw", course: grade.course };
  try {
    if (grade.ignored) {
      await jsonApi("/api/ignore?" + new URLSearchParams(data), { method: "DELETE" });
    } else {
      await jsonApi("/api/ignore", { method: "POST", data });
    }
    showToast(grade.ignored ? "已恢复成绩" : "已忽略成绩", { type: "success" });
    grade.ignored = !grade.ignored;
    await refreshGradesCount({ refreshCards: false });
  } catch (error) {
    showToast(error.message, { type: "error" });
  } finally {
    gradeWritePending = false;
    if (currentTab === "grades") renderGradesPanel();
  }
}

let summaryRequest = 0;
async function refreshAcademicSummary() {
  const requestId = ++summaryRequest;
  try {
    const data = await (await request(api + "/api/academic-summary")).json();
    if (requestId !== summaryRequest || data?.source !== "jw") return;
    academicSummary = data.summary ?? null;
    if (currentTab === "grades") renderGradesPanel();
  } catch {
    // 汇总接口不可用时，继续展示成绩和上次取得的汇总。
  }
}

async function refreshInnovationCredits() {
  const requestId = ++innovationRequest;
  try {
    const data = await (await request(api + "/api/innovation-credits")).json();
    if (data?.source !== "jw" || !Array.isArray(data.items)) throw new Error("Invalid innovation credits");
    if (requestId !== innovationRequest) return;
    innovationCredits = data;
  } catch (error) {
    if (requestId !== innovationRequest) return;
    const unavailable = error.status === 404 && (serverNative || serverDemo || isFilePreview);
    const status = unavailable ? "idle" : error.status === 401 ? "needs_reauth" : "error";
    innovationCredits = { ...innovationCredits, status };
  }
  if (currentTab === "grades") renderGradesPanel();
}

async function refreshGradesCount({ refreshCards = true } = {}) {
  const requestId = ++gradesRequest;
  if (refreshCards && currentTab === "grades") {
    refreshAcademicSummary();
    refreshInnovationCredits();
  }
  let rows;
  try {
    const query = gradesEditing ? "?include_ignored=1" : "";
    rows = await (await request(api + "/api/grades" + query)).json();
  } catch {
    if (currentTab === "grades") {
      showToast("课程成绩没有读到，请稍后重试。", { type: "error", duration: 3000 });
    }
    return;
  }
  if (requestId !== gradesRequest || !Array.isArray(rows)) return;
  gradesCache = rows.filter((g) => g?.source === "jw" && Number(g.score) > 0);
  setTabCount("grades", gradesCache.filter(g => !g.ignored).length);
  if (currentTab === "grades") renderGradesPanel();
}

let ignoredItems = [];

function renderIgnoredPanel() {
  if (!ignoredItems.length) {
    inbox.replaceChildren(statePanel("没有忽略过的内容", "在作业卡片或网课里点「忽略」，它们会先收在这里；可以随时恢复，也可以在这里彻底删除。", "empty"));
    return;
  }
  const wrap = element("div", "", "settings-panel");
  wrap.append(element("p", "这里的条目已在主列表隐藏。点「恢复」会重新显示；点「删除」将彻底移除，之后不再从平台同步回来。", "settings-lead"));
  const list = element("div", "", "card-list");
  for (const item of ignoredItems) {
    const row = element("article", "", "card ignored-card");
    const body = element("div", "", "card-body");
    const isCourse = item.kind === "course";
    const [srcKey, ...restParts] = item.ref.split("|");
    const courseRefName = restParts.join("|");
    const label = isCourse ? (courseRefName || item.ref) : (item.title || item.ref || "单条作业");
    const metaText = isCourse
      ? `已忽略课程 · ${sources[srcKey] || srcKey}`
      : (item.course ? `${item.course} · 已忽略任务` : "已忽略任务");
    if (isCourse) addCourseTile(row, label);
    else if (item.course) addCourseTile(row, item.course);
    body.append(element("h3", label, isCourse ? "course-title" : ""), element("div", metaText, "card-meta"));

    const restore = element("button", "恢复", "card-action ignored-restore");
    restore.type = "button";
    restore.onclick = async () => {
      if (restore.disabled) return;
      restore.disabled = true;
      del.disabled = true;
      restore.textContent = "恢复中…";
      const params = new URLSearchParams();
      if (item.kind === "task") {
        params.set("task_id", item.ref);
      } else {
        params.set("source", srcKey);
        params.set("course", courseRefName);
      }
      try {
        const res = await fetch(api + "/api/ignore?" + params.toString(), {
          method: "DELETE",
          signal: AbortSignal.timeout(10000),
        });
        if (!res.ok) throw new Error("HTTP " + res.status);
        showToast("已恢复", { type: "success", duration: 2000 });
        await refreshIgnoredButton();
        await loadTasks();
      } catch {
        restore.disabled = false;
        del.disabled = false;
        restore.textContent = "恢复";
        showToast("恢复失败，请重试", { type: "error", duration: 2500 });
      }
    };

    const del = element("button", "删除", "card-action ignored-delete");
    del.type = "button";
    del.title = "彻底删除，之后不再从平台同步回来";
    del.onclick = async () => {
      if (del.disabled) return;
      if (!window.confirm(`彻底删除「${label}」？\n删除后将永久移除，之后不再从平台同步回来。`)) return;
      del.disabled = true;
      restore.disabled = true;
      del.textContent = "删除中…";
      const payload = item.kind === "task"
        ? { task_id: item.ref }
        : { source: srcKey, course: courseRefName };
      try {
        await request(api + "/api/delete", payload);
        showToast("已彻底删除", { type: "success", duration: 2200 });
        await refreshIgnoredButton();
        await loadTasks();
      } catch {
        del.disabled = false;
        restore.disabled = false;
        del.textContent = "删除";
        showToast("删除失败，请重试", { type: "error", duration: 2500 });
      }
    };

    const controls = element("div", "", "card-actions");
    controls.append(restore, del);
    const content = element("div", "", "card-content");
    content.append(body, controls);
    row.append(content);
    list.append(row);
  }
  wrap.append(list);
  inbox.replaceChildren(wrap);
}

function settingsStatus(item) {
  const state = item.sync;
  if (loginErrors.has(item.platform)) return loginErrors.get(item.platform);
  if (!item.logged_in) return isRemoteViewer ? "未登录。请在电脑端完成授权。" : "未登录。点「登录」，在弹出的窗口里完成授权。";
  if (state?.state === "needs_reauth") return "登录已过期。旧记录还在，重新登录后会继续同步。";
  if (state?.state === "running") return "正在同步";
  if (state?.state === "ok" || state?.state === "error" || state?.state === "needs_vpn") return platformStatus(item);
  return "已登录。点「全部同步」可以马上拉取一次。";
}

function platformPortal(source, label, cls = "text-button") {
  const item = nativePortals.get(source);
  if (serverDemo || !item) return null;
  const link = element("a", label ?? `打开${item.label}首页`, cls);
  link.href = item.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

async function loadNativePortals() {
  if (!serverNative || serverDemo || isRemoteViewer) return;
  try {
    const values = await (await request(api + "/api/platform-links")).json();
    // Never trust destinations from task metadata, including an imported URL.
    nativePortals = new Map(values.filter(item => {
      try {
        const url = new URL(item.url);
        return Object.hasOwn(sources, item.source) && url.protocol === "https:"
          && url.pathname === "/" && !url.search && !url.hash && !url.username && !url.password;
      } catch { return false; }
    }).map(item => [item.source, item]));
    renderTasks(allTasks);
  } catch {
    nativePortals = new Map();
  }
}

let pairingInfo = null;
let pairingVisible = false;
let pairingLoading = false;
let pairingError = "";

async function copySecretText(text, label) {
  if (!text) return;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      showToast(`已复制${label}`, { type: "success", duration: 2200 });
      return;
    }
  } catch {
    // Fallback below.
  }
  showToast(`请手动选中并复制${label}`, { duration: 2500 });
}

async function fetchPairingInfo() {
  if (isRemoteViewer || serverDemo || isFilePreview || serverNative || pairingLoading) return pairingInfo;
  pairingLoading = true;
  pairingError = "";
  if (currentTab === "settings") renderSettingsPanel();
  try {
    pairingInfo = await jsonApi("/api/agent/pairing");
    return pairingInfo;
  } catch (error) {
    pairingError = error.message || "无法读取本机配对信息";
    return null;
  } finally {
    pairingLoading = false;
    if (currentTab === "settings") renderSettingsPanel();
  }
}

function buildPairingSection() {
  const frag = document.createDocumentFragment();
  frag.append(element("h2", "连接手机与局域网配对", "group-heading"));
  frag.append(element(
    "p",
    "手机 App 或外部 Agent 通过局域网连接电脑时，请先用 start.cmd lan 启动局域网模式，再填写电脑地址与同步令牌。令牌仅限本机查看，请勿泄露给他人。",
    "settings-lead"
  ));
  const card = element("article", "", "card settings-card pairing-card");
  const body = element("div", "", "card-body");
  body.append(element("h3", "同步令牌与配对信息"));
  const metaText = pairingError
    ? pairingError
    : pairingInfo
      ? (pairingInfo.lan_mode
        ? "当前已开启局域网模式，可复制配对链接（手机浏览器）或同步令牌（手机 App / Agent）。"
        : "同步令牌已就绪（保存在 .cache/agent-token）。如需手机连接，请用 start.cmd lan 启动。")
      : "点右侧按钮可查看或复制本机同步令牌（首次查看时会自动生成）。";
  const statusEl = element("div", metaText, "card-meta settings-status" + (pairingError ? " is-error" : ""));
  body.append(statusEl);

  if (pairingInfo && pairingVisible) {
    const box = element("div", "", "pairing-secret-box");
    const makeRow = (label, value, copyLabel) => {
      const row = element("div", "", "pairing-code-row");
      row.append(element("span", label, "pairing-code-label"));
      const input = document.createElement("input");
      input.type = "text";
      input.readOnly = true;
      input.className = "pairing-code-input";
      input.value = value;
      input.setAttribute("aria-label", label);
      input.onclick = () => input.select();
      const copyBtn = element("button", "复制", "text-button");
      copyBtn.type = "button";
      copyBtn.onclick = () => void copySecretText(value, copyLabel);
      row.append(input, copyBtn);
      return row;
    };
    box.append(makeRow("同步令牌", pairingInfo.agent_token || "", "同步令牌"));
    if (pairingInfo.lan_mode && pairingInfo.lan_token) {
      box.append(makeRow("局域网访问码", pairingInfo.lan_token, "局域网访问码"));
    }
    if (pairingInfo.lan_mode && Array.isArray(pairingInfo.lan_pair_urls) && pairingInfo.lan_pair_urls.length) {
      box.append(makeRow("配对链接", pairingInfo.lan_pair_urls[0], "局域网配对链接"));
    }
    body.append(box);
  }

  const controls = element("div", "", "card-actions");
  const toggleBtn = element(
    "button",
    pairingLoading ? "读取中…" : (pairingVisible && pairingInfo ? "隐藏令牌" : "查看令牌"),
    "text-button"
  );
  toggleBtn.type = "button";
  toggleBtn.disabled = pairingLoading;
  toggleBtn.onclick = async () => {
    if (pairingVisible && pairingInfo) {
      pairingVisible = false;
      renderSettingsPanel();
      return;
    }
    pairingVisible = true;
    if (!pairingInfo) await fetchPairingInfo();
    else renderSettingsPanel();
  };

  const copyTokenBtn = element("button", "复制同步令牌", "primary");
  copyTokenBtn.type = "button";
  copyTokenBtn.disabled = pairingLoading;
  copyTokenBtn.onclick = async () => {
    const data = pairingInfo || await fetchPairingInfo();
    if (data?.agent_token) await copySecretText(data.agent_token, "同步令牌");
    else showToast(pairingError || "读取同步令牌失败", { type: "error", duration: 2500 });
  };
  controls.append(toggleBtn, copyTokenBtn);

  const content = element("div", "", "card-content");
  content.append(body, controls);
  card.append(content);
  frag.append(card);
  return frag;
}

function renderSettingsPanel() {
  if (serverNative) {
    const wrap = element("div", "", "settings-panel");
    wrap.append(element("h2", "学习平台入口", "group-heading"));
    wrap.append(element("p", serverDemo
      ? "演示模式不连接学习平台。"
      : "独立 Rust 版只提供平台官网入口，不会替你登录或同步。同步仍需启动兼容版。",
    "settings-lead"));
    const list = element("ul", "", "card-list");
    for (const [source] of nativePortals) {
      const link = platformPortal(source);
      if (link) {
        const item = element("li", "", "platform-row");
        item.append(link);
        list.append(item);
      }
    }
    wrap.append(list);
    inbox.replaceChildren(wrap);
    return;
  }
  if (!adapters.length) {
    const panel = statePanel("还没读到平台", "请确认本地服务已启动，然后重试。", "empty");
    const button = element("button", "重试", "primary");
    button.type = "button";
    button.onclick = () => checkConnection(false);
    panel.append(button);
    inbox.replaceChildren(panel);
    return;
  }
  const wrap = element("div", "", "settings-panel");
  wrap.append(element("h2", "平台", "group-heading"));
  wrap.append(element(
    "p",
    isRemoteViewer
      ? "当前为手机/局域网查看模式：登录授权需要在电脑端完成，电脑同步完成后本页会自动实时刷新。"
      : "登录后会自动同步作业、考试和成绩（轻量平台每 2 分钟轮询，重量平台每 8 分钟轮询；同步完成后通过实时事件自动刷新各端页面）。登录过期时，点「重新登录」。",
    "settings-lead"
  ));
  const list = element("div", "", "card-list");
  for (const item of adapters) {
    const waiting = pending.get(item.platform);
    const expired = item.sync?.state === "needs_reauth";
    const failed = item.sync?.state === "error" || item.sync?.state === "needs_vpn" || loginErrors.has(item.platform);
    const needsAction = !item.logged_in || expired || failed;
    const row = element("article", "", "card settings-card");
    const body = element("div", "", "card-body");
    const status = element("div", settingsStatus(item), "card-meta settings-status");
    if (!item.logged_in) status.classList.add("is-offline");
    else if (expired) status.classList.add("is-expired");
    else if (failed) status.classList.add("is-error");
    else if (item.sync?.state === "ok") status.classList.add("is-ok");
    body.append(element("h3", item.label || item.platform), status);
    const button = element(
      "button",
      isRemoteViewer ? "请在电脑端登录" : waiting ? (waiting.confirmedByUser ? "正在确认…" : "等待扫码…") : item.logged_in ? "重新登录" : "登录",
      !isRemoteViewer && needsAction ? "primary" : "text-button"
    );
    button.type = "button";
    button.disabled = isRemoteViewer || !!waiting;
    if (isRemoteViewer) button.title = "登录弹窗仅在电脑端运行";
    if (waiting) button.setAttribute("aria-busy", "true");
    button.onclick = () => login(item);
    const controls = element("div", "", "card-actions");
    controls.append(button);
    if (!isRemoteViewer && waiting?.confirm && waiting.started) {
      const done = element("button", "已完成登录", "primary");
      done.type = "button";
      done.onclick = () => {
        waiting.confirm = false;
        waiting.confirmedByUser = true;
        renderConnections();
        waiting.checkNow?.();
      };
      controls.append(done);
    }
    const content = element("div", "", "card-content");
    content.append(body, controls);
    row.append(content);
    list.append(row);
  }
  wrap.append(list);
  if (!isRemoteViewer && !serverDemo && !isFilePreview && !serverNative) {
    wrap.append(buildPairingSection());
  }
  inbox.replaceChildren(wrap);
}

function renderTasks(allIn) {
  const fromSkeleton = !!inbox.querySelector(".skeleton-list");
  const now = Date.now();
  updateTabCounts(allIn, now);
  if (currentTab === "timetable" || currentTab === "agent") return;
  if (currentTab === "course") { renderOnlineCoursesPanel(); return; }
  if (currentTab === "ignored") { renderIgnoredPanel(); return; }
  if (currentTab === "grades") { renderGradesPanel(); return; }
  if (currentTab === "settings") { renderSettingsPanel(); return; }
  const alive = visibleTasks(allIn, now);
  const tasks = currentTab === "homework"
    ? alive.filter((t) => t.type === "homework" || t.type === "notice")
    : currentTab === "exam"
      ? alive.filter((t) => t.type === "exam")
      : alive;
  // 时段、倒计时和跨日分组也会在数据不变时改变。
  const renderKey = JSON.stringify([
    currentTab,
    currentFilter,
    currentView,
    showDone,
    laterExpanded,
    connected().length,
    demoMode,
    serverDemo,
    serverNative,
    nativePortals.size,
    getBounds(now).tomorrow,
    tasks.map((task) => [task.id, task.status, task.start_at, task.due_at, task.due_date_hint,
      task.type === "exam" ? examLifecycle(task, now) : countdown(timestamp(task.due_at), now),
      task.title, task.course, task.type, task.source, task.source_state, task.url, task.url_kind]),
  ]);
  if (!fromSkeleton && renderKey === lastRenderKey && inbox.childElementCount) {
    updateControls(tasks, now);
    return;
  }
  lastRenderKey = renderKey;
  const scrollY = window.scrollY;
  updateControls(tasks, now);

  const filtered = filterTasks(tasks, now);
  if (!tasks.length || !filtered.length) {
    inbox.replaceChildren(emptyTaskPanel(tasks.length > 0));
    if (fromSkeleton) triggerInboxFadeIn();
    restoreScroll(scrollY);
    return;
  }

  if (currentTab === "course") {
    renderCourseOverview(tasks, now);
  } else if (currentView === "course") {
    renderCourseView(tasks, filtered, now);
  } else {
    renderTimeView(filtered, now);
  }
  if (isRemoteViewer && (currentTab === "homework" || currentTab === "exam")) {
    inbox.prepend(makeRemoteNotice());
  }
  const endText = currentTab === "course"
    ? `共 ${inbox.querySelectorAll(".course-card").length} 门课`
    : `已经到底了 · ${filtered.length} 条`;
  inbox.append(element("p", endText, "list-end"));
  if (fromSkeleton) triggerInboxFadeIn();
  restoreScroll(scrollY);
}

function restoreScroll(y) {
  requestAnimationFrame(() => window.scrollTo(0, y));
}

// 平台没有新数据时也要切换考试状态。手机回到前台后立即校准。
function refreshTaskClock() {
  if (!hasLoadedOnce || document.visibilityState !== "visible") return;
  if (currentTab === "exam" || currentTab === "homework") renderTasks(allTasks);
  else updateTabCounts(allTasks);
}
setInterval(refreshTaskClock, 60000);
document.addEventListener("visibilitychange", refreshTaskClock);

async function request(url, body, method = "POST") {
  const options = { signal: AbortSignal.timeout(5000), cache: "no-store" };
  if (body !== undefined) {
    options.method = method;
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = new Error("HTTP " + response.status);
    error.status = response.status;
    if (response.status === 409) error.detail = (await response.json().catch(() => null))?.detail;
    throw error;
  }
  return response;
}

function apiErrorMessage(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map(apiErrorMessage).filter(Boolean).join("；");
  if (detail && typeof detail === "object") return apiErrorMessage(detail.message || detail.msg || detail.error || detail.detail) || JSON.stringify(detail);
  return "";
}

async function jsonApi(path, { method = "GET", data, timeout = 10000 } = {}) {
  const options = { method, signal: AbortSignal.timeout(timeout), cache: "no-store" };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(api + path, options).catch(() => {
    throw new Error("未收到本地服务响应，请检查连接后重试。");
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(apiErrorMessage(result?.detail) || apiErrorMessage(result?.message) || "请求失败（HTTP " + response.status + "）");
    error.status = response.status;
    error.detail = result?.detail;
    throw error;
  }
  return result;
}

const assistantPage = (() => {
  const $ = selector => document.querySelector(selector);
  const endpoint = "/api/assistant/";
  const MAX_FILES = 8;
  const MAX_FILE_BYTES = 8 * 1024 * 1024;
  const ALLOWED_FILE_RE = /\.(txt|md|json|csv|ics|pdf)$/i;
  const DEFAULT_PROMPTS = [
    "帮我看看这周还有什么作业",
    "新建一条明天下午的日程",
    "整理一下我最近的考试安排"
  ];

  const unavailableEl = $("#agent-unavailable");
  const unavailableDetailEl = $("#agent-unavailable-detail");
  const workspace = $("#agent-workspace");
  const drawerBackdrop = $("#agent-drawer-backdrop");
  const sidebarToggle = $("#agent-sidebar-toggle");
  const drawerClose = $("#agent-drawer-close");
  const newSessionBtn = $("#agent-new-session");
  const sessionListEl = $("#agent-session-list");
  const sessionEmptyEl = $("#agent-session-empty");
  const sessionTitleBtn = $("#agent-session-title");
  const headerTitleInput = $("#agent-title-input");
  const configBadge = $("#agent-config-badge");
  const settingsBtn = $("#agent-settings-btn");
  const messagesEl = $("#agent-messages");
  const unconfiguredBanner = $("#agent-unconfigured-banner");
  const openConfigInlineBtn = $("#agent-open-config-inline");
  const chatStatus = $("#agent-chat-status");
  const chatForm = $("#agent-chat-form");
  const fileChipsEl = $("#agent-file-chips");
  const fileInput = $("#agent-files");
  const inputEl = $("#agent-input");
  const sendBtn = $("#agent-send");
  const configDialog = $("#agent-config-dialog");
  const configCloseBtn = $("#agent-config-close");
  const configForm = $("#agent-config-form");
  const keySavedEl = $("#agent-key-saved");
  const configStatus = $("#agent-config-status");

  let configState = { configured: false, base_url: "", model: "", key_saved: false };
  let loadedConfig = false;
  let configBusy = false;
  let sessions = [];
  let sessionsLoaded = false;
  let activeSessionId = null;
  let loadedSessionId = null;
  let activeMessages = [];
  let activePending = null;
  let editingSidebarSessionId = null;
  let selectedFiles = [];
  let chatBusy = false;
  let sessionBusy = false;
  let sessionLoading = false;
  let sessionLoadSeq = 0;
  let imeComposing = false;
  let assistantUnavailable = false;

  function isAssistantUnavailableError(error, { allow404 = false } = {}) {
    if (!error) return false;
    if (error.status === 501 || error.detail?.code === "assistant_unavailable") return true;
    return Boolean(allow404 && error.status === 404);
  }

  function markUnavailable(detailText = "") {
    assistantUnavailable = true;
    if (workspace) workspace.hidden = true;
    if (unavailableEl) unavailableEl.hidden = false;
    if (unavailableDetailEl && detailText) unavailableDetailEl.textContent = detailText;
    setDrawerOpen(false);
    if (configDialog?.open) configDialog.close();
    if (sendBtn) sendBtn.disabled = true;
    if (inputEl) inputEl.disabled = true;
    if (fileInput) fileInput.disabled = true;
    if (newSessionBtn) newSessionBtn.disabled = true;
  }

  function makeSvgIcon(symbolId) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "nav-icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#" + symbolId);
    svg.append(use);
    return svg;
  }

  function status(node, message, error = false) {
    if (!node) return;
    node.textContent = message;
    node.classList.toggle("tt-error", error);
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function formatSessionTime(epochSeconds) {
    const sec = Number(epochSeconds);
    if (!Number.isFinite(sec) || sec <= 0) return "";
    const date = new Date(sec * 1000);
    const now = new Date();
    const diffSec = Math.floor((now.getTime() - date.getTime()) / 1000);
    if (diffSec < 60) return "刚刚";
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
    if (
      date.getFullYear() === now.getFullYear() &&
      date.getMonth() === now.getMonth() &&
      date.getDate() === now.getDate()
    ) {
      return `今天 ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
    }
    return `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
  }

  function formatFileSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function safeHttpUrl(raw) {
    try {
      const parsed = new URL(raw);
      return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : null;
    } catch {
      return null;
    }
  }

  // Safe DOM-based Markdown subset renderer (never uses innerHTML).
  function renderInlineMarkdown(text) {
    const frag = document.createDocumentFragment();
    const tokenRe = /`([^`\n]+)`|\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*\n]+?)\*\*|(https?:\/\/[^\s<>()[\]"'\u3000-\u303f\uff00-\uffef]+)/g;
    let lastIndex = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > lastIndex) {
        frag.append(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      if (match[1] !== undefined) {
        const code = document.createElement("code");
        code.textContent = match[1];
        frag.append(code);
      } else if (match[2] !== undefined && match[3] !== undefined) {
        const href = safeHttpUrl(match[3]);
        if (href) {
          const link = document.createElement("a");
          link.href = href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = match[2];
          frag.append(link);
        } else {
          frag.append(document.createTextNode(match[0]));
        }
      } else if (match[4] !== undefined) {
        const strong = document.createElement("strong");
        strong.textContent = match[4];
        frag.append(strong);
      } else if (match[5] !== undefined) {
        let rawUrl = match[5];
        let trailing = "";
        while (rawUrl.length && /[.,;:!?)】）》，。；：、？！》」”]$/.test(rawUrl)) {
          trailing = rawUrl.slice(-1) + trailing;
          rawUrl = rawUrl.slice(0, -1);
        }
        const href = safeHttpUrl(rawUrl);
        if (href) {
          const link = document.createElement("a");
          link.href = href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = rawUrl;
          frag.append(link);
          if (trailing) frag.append(document.createTextNode(trailing));
        } else {
          frag.append(document.createTextNode(match[0]));
        }
      }
      lastIndex = tokenRe.lastIndex;
    }
    if (lastIndex < text.length) {
      frag.append(document.createTextNode(text.slice(lastIndex)));
    }
    return frag;
  }

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    return trimmed.split("|").map(cell => cell.trim());
  }

  function isTableSeparator(line) {
    return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line) && line.includes("-");
  }

  function renderMarkdown(rawText) {
    const container = document.createElement("div");
    container.className = "agent-md";
    const lines = String(rawText ?? "").replace(/\r\n?/g, "\n").split("\n");
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i++;
        continue;
      }

      // Fenced code block
      const fenceMatch = line.match(/^\s*```([^\s`]*)\s*$/);
      if (fenceMatch) {
        i++;
        const codeLines = [];
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        const pre = document.createElement("pre");
        pre.className = "agent-code-block";
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.append(code);
        container.append(pre);
        continue;
      }

      // ATX Heading
      const headingMatch = line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
      if (headingMatch) {
        const level = Math.min(6, headingMatch[1].length);
        const heading = document.createElement("h" + level);
        heading.append(renderInlineMarkdown(headingMatch[2]));
        container.append(heading);
        i++;
        continue;
      }

      // Simple GFM Table
      if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const wrap = document.createElement("div");
        wrap.className = "agent-table-wrap";
        const table = document.createElement("table");
        table.className = "agent-md-table";
        const thead = document.createElement("thead");
        const headRow = document.createElement("tr");
        for (const h of headers) {
          const th = document.createElement("th");
          th.append(renderInlineMarkdown(h));
          headRow.append(th);
        }
        thead.append(headRow);
        table.append(thead);
        const tbody = document.createElement("tbody");
        while (i < lines.length && lines[i].trim() && lines[i].includes("|") && !/^\s*```/.test(lines[i])) {
          const cells = splitTableRow(lines[i]);
          const tr = document.createElement("tr");
          for (let c = 0; c < Math.max(headers.length, cells.length); c++) {
            const td = document.createElement("td");
            td.append(renderInlineMarkdown(cells[c] ?? ""));
            tr.append(td);
          }
          tbody.append(tr);
          i++;
        }
        table.append(tbody);
        wrap.append(table);
        container.append(wrap);
        continue;
      }

      // Unordered list
      if (/^\s*[-*+]\s+/.test(line)) {
        const ul = document.createElement("ul");
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.append(renderInlineMarkdown(lines[i].replace(/^\s*[-*+]\s+/, "")));
          ul.append(li);
          i++;
        }
        container.append(ul);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const ol = document.createElement("ol");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.append(renderInlineMarkdown(lines[i].replace(/^\s*\d+\.\s+/, "")));
          ol.append(li);
          i++;
        }
        container.append(ol);
        continue;
      }

      // Paragraph
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^\s*```/.test(lines[i]) &&
        !/^(#{1,6})\s+/.test(lines[i]) &&
        !/^\s*[-*+]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        paraLines.push(lines[i]);
        i++;
      }
      const p = document.createElement("p");
      paraLines.forEach((pLine, idx) => {
        if (idx > 0) p.append(document.createElement("br"));
        p.append(renderInlineMarkdown(pLine));
      });
      container.append(p);
    }

    return container;
  }

  function setDrawerOpen(open, { restoreFocus = false } = {}) {
    workspace.classList.toggle("is-drawer-open", open);
    drawerBackdrop.hidden = !open;
    sidebarToggle.setAttribute("aria-expanded", String(open));
    if (open) {
      newSessionBtn.focus();
    } else if (restoreFocus && currentTab === "agent") {
      sidebarToggle.focus();
    }
  }

  function autoResizeInput() {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 180) + "px";
  }

  function updateConfigIndicators(errorMessage = "") {
    if (errorMessage) {
      configBadge.dataset.state = "error";
      configBadge.textContent = "配置读取失败";
      configBadge.title = errorMessage;
      unconfiguredBanner.hidden = true;
      return;
    }
    if (configState.configured) {
      configBadge.dataset.state = "configured";
      configBadge.textContent = configState.model ? `${configState.model} · 已配置` : "已配置";
      configBadge.title = configState.base_url || "模型已配置";
      unconfiguredBanner.hidden = true;
    } else {
      configBadge.dataset.state = "unconfigured";
      configBadge.textContent = "未配置";
      configBadge.title = "点击设置模型接口与 API Key";
      unconfiguredBanner.hidden = !loadedConfig;
    }
  }

  function showConfig(data) {
    configState = {
      configured: Boolean(data?.configured),
      base_url: data?.base_url ?? configState.base_url ?? "",
      model: data?.model ?? configState.model ?? "",
      key_saved: typeof data?.key_saved === "boolean" ? data.key_saved : Boolean(configState.key_saved),
    };
    configForm.elements.base_url.value = configState.base_url;
    configForm.elements.model.value = configState.model;
    configForm.elements.key.value = "";
    keySavedEl.hidden = !configState.key_saved;
    keySavedEl.textContent = "已保存 Key（本机）· 同一服务可留空";
    configForm.elements.key.placeholder = configState.key_saved
      ? "同一服务可留空，切换服务须重新填写"
      : "输入 API Key";
    updateConfigIndicators();
  }

  function setConfigBusy(busy) {
    configBusy = busy;
    configForm.setAttribute("aria-busy", String(busy));
    for (const input of configForm.elements) input.disabled = busy;
    configCloseBtn.disabled = busy;
  }

  async function loadConfig({ silent = false } = {}) {
    if (assistantUnavailable || configBusy) return;
    setConfigBusy(true);
    if (!silent) {
      configBadge.dataset.state = "loading";
      configBadge.textContent = "读取配置…";
    }
    try {
      const data = await jsonApi(endpoint + "config");
      loadedConfig = true;
      showConfig(data);
      status(configStatus, "");
    } catch (error) {
      loadedConfig = true;
      if (isAssistantUnavailableError(error, { allow404: true })) {
        markUnavailable();
        return;
      }
      updateConfigIndicators(error.message);
      status(configStatus, error.message, true);
    } finally {
      setConfigBusy(false);
    }
  }

  function openConfigDialog() {
    setDrawerOpen(false);
    configForm.elements.key.value = "";
    status(configStatus, "");
    if (!configDialog.open) configDialog.showModal();
    if (!loadedConfig && !configBusy) void loadConfig();
    configForm.elements.base_url.focus();
  }

  configForm.onsubmit = async event => {
    event.preventDefault();
    if (configBusy) return;
    const { base_url, model, key } = Object.fromEntries(new FormData(configForm));
    const data = { base_url: base_url.trim(), model: model.trim() };
    if (!/^https?:\/\//i.test(data.base_url) || !data.model) {
      return status(configStatus, "请输入 HTTP 或 HTTPS 地址和模型名。", true);
    }
    let sameOrigin = false;
    try {
      const origin = new URL(data.base_url).origin;
      sameOrigin = configState.key_saved && origin === new URL(configState.base_url).origin;
    } catch {
      return status(configStatus, "请输入有效的模型地址。", true);
    }
    if (key.trim()) {
      data.key = key.trim();
    } else if (!sameOrigin) {
      configForm.elements.key.focus();
      return status(configStatus, "请为当前服务重新填写 API Key。", true);
    }
    setConfigBusy(true);
    status(configStatus, "保存中…");
    try {
      const saved = await jsonApi(endpoint + "config", { method: "PUT", data });
      loadedConfig = true;
      showConfig(saved);
      status(configStatus, "配置已保存。");
    } catch (error) {
      status(configStatus, error.message, true);
    } finally {
      setConfigBusy(false);
    }
  };

  function sortSessions() {
    sessions.sort((a, b) => (Number(b.updated_at) || 0) - (Number(a.updated_at) || 0));
  }

  function getActiveSession() {
    return sessions.find(item => item.id === activeSessionId) || null;
  }

  function upsertSession(summary, { prepend = false } = {}) {
    if (!summary?.id) return;
    const idx = sessions.findIndex(item => item.id === summary.id);
    if (idx >= 0) {
      sessions[idx] = { ...sessions[idx], ...summary };
    } else if (prepend) {
      sessions.unshift(summary);
    } else {
      sessions.push(summary);
    }
    sortSessions();
  }

  function updateHeaderTitle() {
    const active = getActiveSession();
    const title = active?.title || "新对话";
    sessionTitleBtn.textContent = title;
    sessionTitleBtn.disabled = !active;
    sessionTitleBtn.title = active ? "点击重命名会话" : "发送消息或新建会话开始";
    if (!active) {
      headerTitleInput.hidden = true;
      sessionTitleBtn.hidden = false;
    }
  }

  function renderSessionList() {
    sessionListEl.replaceChildren();
    sessionEmptyEl.hidden = sessions.length > 0;
    for (const session of sessions) {
      const isActive = session.id === activeSessionId;
      const item = element("div", "", "agent-session-item" + (isActive ? " is-active" : ""));
      item.setAttribute("role", "listitem");
      item.dataset.sessionId = session.id;
      if (isActive) item.setAttribute("aria-current", "true");

      const body = element("div", "", "agent-session-body");
      if (editingSidebarSessionId === session.id) {
        const renameInput = document.createElement("input");
        renameInput.type = "text";
        renameInput.className = "agent-session-rename-input";
        renameInput.maxLength = 100;
        renameInput.value = session.title || "";
        renameInput.setAttribute("aria-label", "重命名会话");
        let committed = false;
        const finishRename = async save => {
          if (committed) return;
          committed = true;
          editingSidebarSessionId = null;
          if (save) {
            await commitRename(session.id, renameInput.value);
          } else {
            renderSessionList();
          }
        };
        renameInput.addEventListener("keydown", e => {
          if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
            e.preventDefault();
            void finishRename(true);
          } else if (e.key === "Escape") {
            e.preventDefault();
            void finishRename(false);
          }
        });
        renameInput.addEventListener("blur", () => void finishRename(true));
        renameInput.addEventListener("click", e => e.stopPropagation());
        body.append(renameInput);
        queueMicrotask(() => {
          renameInput.focus();
          renameInput.select();
        });
      } else {
        const nameEl = element("div", session.title || "未命名会话", "agent-session-name");
        nameEl.title = session.title || "未命名会话";
        const timeEl = element("div", formatSessionTime(session.updated_at || session.created_at), "agent-session-time");
        body.append(nameEl, timeEl);
      }

      const ops = element("div", "", "agent-session-ops");
      const renameBtn = element("button", "", "agent-session-op");
      renameBtn.type = "button";
      renameBtn.title = "重命名";
      renameBtn.setAttribute("aria-label", `重命名「${session.title || "会话"}」`);
      renameBtn.dataset.action = "rename";
      renameBtn.append(makeSvgIcon("icon-edit"));
      renameBtn.onmousedown = event => event.preventDefault();
      renameBtn.onclick = event => {
        event.stopPropagation();
        if (chatBusy) return;
        editingSidebarSessionId = session.id;
        renderSessionList();
      };

      const deleteBtn = element("button", "", "agent-session-op is-danger");
      deleteBtn.type = "button";
      deleteBtn.title = "删除会话";
      deleteBtn.setAttribute("aria-label", `删除「${session.title || "会话"}」`);
      deleteBtn.dataset.action = "delete";
      deleteBtn.append(makeSvgIcon("icon-trash"));
      deleteBtn.onmousedown = event => event.preventDefault();
      deleteBtn.onclick = event => {
        event.stopPropagation();
        void deleteSession(session.id);
      };

      ops.append(renameBtn, deleteBtn);
      item.append(body, ops);

      item.tabIndex = 0;
      item.onclick = () => {
        if (editingSidebarSessionId === session.id) return;
        void selectSession(session.id);
      };
      item.onkeydown = event => {
        if (event.target !== item) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          void selectSession(session.id);
        }
      };

      sessionListEl.append(item);
    }
    updateHeaderTitle();
  }

  async function commitRename(sessionId, rawTitle) {
    const title = String(rawTitle || "").trim();
    const existing = sessions.find(item => item.id === sessionId);
    if (!title || title.length > 100) {
      if (rawTitle.trim().length > 100) {
        status(chatStatus, "会话标题不能超过 100 个字符。", true);
      }
      renderSessionList();
      return;
    }
    if (existing && existing.title === title) {
      renderSessionList();
      return;
    }
    try {
      const updated = await jsonApi(endpoint + "sessions/" + encodeURIComponent(sessionId), {
        method: "PATCH",
        data: { title },
      });
      upsertSession(updated?.id ? updated : { ...(existing || { id: sessionId }), title });
      renderSessionList();
      status(chatStatus, "");
    } catch (error) {
      if (error.status === 404) {
        handleMissingSession(sessionId, "该会话不存在或已被删除。");
      } else {
        status(chatStatus, error.message, true);
        renderSessionList();
      }
    }
  }

  function startHeaderRename() {
    const active = getActiveSession();
    if (!active || chatBusy) return;
    sessionTitleBtn.hidden = true;
    headerTitleInput.hidden = false;
    headerTitleInput.value = active.title || "";
    headerTitleInput.focus();
    headerTitleInput.select();
  }

  let headerRenameCommitted = false;
  async function finishHeaderRename(save) {
    if (headerTitleInput.hidden || headerRenameCommitted) return;
    headerRenameCommitted = true;
    const id = activeSessionId;
    const val = headerTitleInput.value;
    headerTitleInput.hidden = true;
    sessionTitleBtn.hidden = false;
    try {
      if (save && id) await commitRename(id, val);
    } finally {
      headerRenameCommitted = false;
    }
  }

  sessionTitleBtn.onclick = startHeaderRename;
  headerTitleInput.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      void finishHeaderRename(true).then(() => sessionTitleBtn.focus());
    } else if (event.key === "Escape") {
      event.preventDefault();
      void finishHeaderRename(false).then(() => sessionTitleBtn.focus());
    }
  });
  headerTitleInput.addEventListener("blur", () => void finishHeaderRename(true));

  function clearActivePending(markText = "") {
    if (activePending?.cardEl && markText && activePending.state === "pending") {
      setPreviewCardState(activePending.cardEl, "expired", "已失效", markText);
    }
    activePending = null;
  }

  function formatOperationText(operation) {
    if (typeof operation === "string") return operation;
    if (operation && typeof operation === "object") {
      return JSON.stringify(operation);
    }
    return String(operation ?? "");
  }

  function setPreviewCardState(cardEl, state, badgeText, resultText) {
    cardEl.dataset.state = state;
    const badge = cardEl.querySelector(".agent-preview-badge");
    if (badge) badge.textContent = badgeText;
    const resultEl = cardEl.querySelector(".agent-preview-result");
    if (resultEl) {
      resultEl.textContent = resultText || "";
      resultEl.hidden = !resultText;
    }
    const actionsEl = cardEl.querySelector(".agent-preview-actions");
    if (actionsEl && state !== "pending") {
      actionsEl.hidden = true;
      for (const btn of actionsEl.querySelectorAll("button")) btn.disabled = true;
    }
  }

  function buildPreviewCard(plan) {
    const card = element("section", "", "agent-preview-card");
    card.tabIndex = -1;
    card.dataset.pendingId = plan.id;
    card.dataset.state = "pending";
    card.setAttribute("aria-label", "变更预览");

    const head = element("div", "", "agent-preview-head");
    head.append(element("h3", "变更预览"), element("span", "待确认", "agent-preview-badge"));

    const summaryEl = element("p", plan.summary || "请确认以下变更操作：", "agent-preview-summary");
    const opsList = element("ul", "", "agent-preview-ops");
    for (const op of plan.operations || []) {
      opsList.append(element("li", formatOperationText(op)));
    }

    const resultEl = element("p", "", "agent-preview-result");
    resultEl.hidden = true;

    const actions = element("div", "", "agent-preview-actions");
    const confirmBtn = element("button", "确认应用", "primary agent-confirm-btn");
    confirmBtn.type = "button";
    const cancelBtn = element("button", "取消", "secondary agent-cancel-btn");
    cancelBtn.type = "button";
    confirmBtn.onclick = () => void resolvePreview(card, plan, "confirm");
    cancelBtn.onclick = () => void resolvePreview(card, plan, "cancel");
    actions.append(confirmBtn, cancelBtn);

    card.append(head, summaryEl, opsList, resultEl, actions);
    return card;
  }

  function createMessageNode({ role, content, filenames = [], pending = null }) {
    if (role === "user") {
      const article = element("article", "", "agent-msg agent-msg-user");
      if (content) {
        article.append(element("div", content, "agent-bubble-user"));
      }
      if (filenames.length) {
        const filesRow = element("div", "", "agent-msg-files");
        for (const name of filenames) {
          filesRow.append(element("span", "附件 · " + name, "agent-msg-file-tag"));
        }
        article.append(filesRow);
      }
      return article;
    }

    const article = element("article", "", "agent-msg agent-msg-assistant");
    const avatar = element("div", "", "agent-avatar");
    avatar.setAttribute("aria-hidden", "true");
    avatar.append(makeSvgIcon("icon-agent"));

    const col = element("div", "", "agent-assistant-col");
    const meta = element("div", "", "agent-assistant-meta");
    meta.append(element("strong", "Agent"));
    col.append(meta);

    if (content) {
      col.append(renderMarkdown(content));
    }
    if (pending && pending.id) {
      const card = buildPreviewCard(pending);
      activePending = { ...pending, state: "pending", cardEl: card };
      col.append(card);
    }
    article.append(avatar, col);
    return article;
  }

  function renderWelcome() {
    const welcome = element("div", "", "agent-welcome");
    const iconWrap = element("div", "", "agent-welcome-icon");
    iconWrap.setAttribute("aria-hidden", "true");
    iconWrap.append(makeSvgIcon("icon-agent"));
    welcome.append(
      iconWrap,
      element("h2", "有什么我可以帮你整理的？"),
      element("p", "我可以查看你的作业、考试和日程表，提出变更方案并等你确认后再应用。")
    );
    const chips = element("div", "", "agent-prompt-chips");
    for (const promptText of DEFAULT_PROMPTS) {
      const chip = element("button", promptText, "agent-prompt-chip");
      chip.type = "button";
      chip.onclick = () => {
        inputEl.value = promptText;
        autoResizeInput();
        inputEl.focus();
      };
      chips.append(chip);
    }
    welcome.append(chips);
    messagesEl.replaceChildren(welcome);
  }

  function scrollMessagesToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function renderMessages() {
    clearActivePending();
    if (!activeMessages.length) {
      renderWelcome();
      return;
    }
    const frag = document.createDocumentFragment();
    for (const item of activeMessages) {
      frag.append(createMessageNode(item));
    }
    messagesEl.replaceChildren(frag);
    scrollMessagesToBottom();
  }

  function handleMissingSession(sessionId, noticeText) {
    sessions = sessions.filter(item => item.id !== sessionId);
    const wasActive = activeSessionId === sessionId;
    if (wasActive) {
      clearActivePending();
      activeSessionId = null;
      loadedSessionId = null;
      activeMessages = [];
    }
    renderSessionList();
    status(chatStatus, noticeText, true);
    if (wasActive) {
      if (sessions.length) {
        void selectSession(sessions[0].id, { preserveStatus: true });
      } else {
        renderWelcome();
      }
    }
  }

  async function selectSession(sessionId, { force = false, preserveStatus = false } = {}) {
    if (!sessionId) return;
    if (chatBusy) {
      status(chatStatus, "请等待当前回复完成后再切换会话。", true);
      return;
    }
    if (!force && sessionId === activeSessionId && sessionId === loadedSessionId) {
      setDrawerOpen(false);
      return;
    }
    const seq = ++sessionLoadSeq;
    clearActivePending();
    activeSessionId = sessionId;
    loadedSessionId = null;
    activeMessages = [];
    sessionLoading = true;
    sendBtn.disabled = chatBusy || sessionLoading;
    editingSidebarSessionId = null;
    if (!preserveStatus) status(chatStatus, "");
    renderSessionList();
    setDrawerOpen(false);
    messagesEl.replaceChildren(element("p", "正在加载会话…", "agent-loading-hint"));
    try {
      const detail = await jsonApi(endpoint + "sessions/" + encodeURIComponent(sessionId));
      if (seq !== sessionLoadSeq) return;
      loadedSessionId = sessionId;
      upsertSession({
        id: detail.id || sessionId,
        title: detail.title,
        created_at: detail.created_at,
        updated_at: detail.updated_at,
        message_count: Array.isArray(detail.messages) ? detail.messages.length : undefined,
      });
      activeMessages = Array.isArray(detail.messages)
        ? detail.messages.map(m => ({ role: m.role, content: m.content ?? "", created_at: m.created_at }))
        : [];
      renderSessionList();
      renderMessages();
    } catch (error) {
      if (seq !== sessionLoadSeq) return;
      if (error.status === 404) {
        handleMissingSession(sessionId, "该会话不存在或已被删除。");
      } else {
        activeMessages = [];
        renderWelcome();
        status(chatStatus, error.message, true);
      }
    } finally {
      if (seq === sessionLoadSeq) {
        sessionLoading = false;
        sendBtn.disabled = chatBusy || sessionLoading;
      }
    }
  }

  async function loadSessions({ autoSelect = true } = {}) {
    if (assistantUnavailable || sessionBusy) return;
    sessionBusy = true;
    try {
      const data = await jsonApi(endpoint + "sessions");
      sessions = Array.isArray(data?.sessions) ? data.sessions.slice() : [];
      sortSessions();
      sessionsLoaded = true;
      if (activeSessionId && !sessions.some(item => item.id === activeSessionId)) {
        activeSessionId = null;
        activeMessages = [];
        clearActivePending();
      }
      renderSessionList();
      if (autoSelect && !activeSessionId) {
        if (sessions.length) {
          await selectSession(sessions[0].id, { force: true });
        } else {
          activeMessages = [];
          renderWelcome();
        }
      }
    } catch (error) {
      sessionsLoaded = true;
      if (isAssistantUnavailableError(error, { allow404: true })) {
        markUnavailable();
        return;
      }
      renderSessionList();
      if (!activeMessages.length) renderWelcome();
      status(chatStatus, error.message, true);
    } finally {
      sessionBusy = false;
    }
  }

  async function createSession() {
    if (assistantUnavailable || chatBusy || sessionBusy) return;
    sessionBusy = true;
    newSessionBtn.disabled = true;
    status(chatStatus, "");
    try {
      const created = await jsonApi(endpoint + "sessions", { method: "POST", data: {} });
      clearActivePending();
      editingSidebarSessionId = null;
      upsertSession(created, { prepend: true });
      activeSessionId = created.id;
      loadedSessionId = created.id;
      activeMessages = [];
      renderSessionList();
      renderWelcome();
      setDrawerOpen(false);
      inputEl.focus();
    } catch (error) {
      if (isAssistantUnavailableError(error, { allow404: true })) {
        markUnavailable();
        return;
      }
      status(chatStatus, error.message, true);
    } finally {
      sessionBusy = false;
      newSessionBtn.disabled = assistantUnavailable || chatBusy;
    }
  }

  async function deleteSession(sessionId) {
    if (chatBusy || sessionBusy) return;
    const target = sessions.find(item => item.id === sessionId);
    const label = target?.title || "未命名会话";
    if (!window.confirm(`确定删除会话「${label}」？删除后消息无法恢复。`)) return;
    sessionBusy = true;
    try {
      await jsonApi(endpoint + "sessions/" + encodeURIComponent(sessionId), { method: "DELETE" });
    } catch (error) {
      if (error.status !== 404) {
        status(chatStatus, error.message, true);
        sessionBusy = false;
        return;
      }
    }
    if (editingSidebarSessionId === sessionId) editingSidebarSessionId = null;
    sessions = sessions.filter(item => item.id !== sessionId);
    const deletedActive = activeSessionId === sessionId;
    if (deletedActive) {
      clearActivePending();
      activeSessionId = null;
      loadedSessionId = null;
      activeMessages = [];
    }
    sessionBusy = false;
    renderSessionList();
    if (deletedActive) {
      if (sessions.length) {
        await selectSession(sessions[0].id, { force: true });
      } else {
        renderWelcome();
      }
    }
  }

  function renderFileChips() {
    fileChipsEl.replaceChildren();
    fileChipsEl.hidden = !selectedFiles.length;
    selectedFiles.forEach((file, index) => {
      const chip = element("span", "", "agent-file-chip");
      const nameEl = element("span", `${file.name} (${formatFileSize(file.size)})`, "agent-file-chip-name");
      nameEl.title = file.name;
      const removeBtn = element("button", "×", "agent-file-chip-remove");
      removeBtn.type = "button";
      removeBtn.setAttribute("aria-label", `移除附件 ${file.name}`);
      removeBtn.onclick = () => {
        selectedFiles.splice(index, 1);
        renderFileChips();
      };
      chip.append(nameEl, removeBtn);
      fileChipsEl.append(chip);
    });
  }

  fileInput.addEventListener("change", () => {
    const incoming = Array.from(fileInput.files || []);
    fileInput.value = "";
    if (!incoming.length) return;
    let rejected = "";
    for (const file of incoming) {
      if (!ALLOWED_FILE_RE.test(file.name) || file.size > MAX_FILE_BYTES) {
        rejected = "附件格式不支持或超过 8 MB：" + file.name;
        continue;
      }
      if (selectedFiles.length >= MAX_FILES) {
        rejected = `最多只能添加 ${MAX_FILES} 个附件。`;
        break;
      }
      selectedFiles.push(file);
    }
    renderFileChips();
    status(chatStatus, rejected, Boolean(rejected));
  });

  function setChatBusy(busy) {
    chatBusy = busy;
    chatForm.setAttribute("aria-busy", String(busy));
    sendBtn.disabled = busy || sessionLoading;
    fileInput.disabled = busy;
    newSessionBtn.disabled = busy || sessionBusy;
    const sendLabel = sendBtn.querySelector("span");
    if (sendLabel) sendLabel.textContent = busy ? "发送中…" : "发送";
    if (activePending?.cardEl) {
      for (const btn of activePending.cardEl.querySelectorAll(".agent-preview-actions button")) {
        btn.disabled = busy;
      }
    }
  }

  function encodeFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ name: file.name, content_base64: reader.result.split(",", 2)[1] });
      reader.onerror = () => reject(new Error("附件读取失败：" + file.name));
      reader.readAsDataURL(file);
    });
  }

  function createThinkingNode() {
    const article = element("article", "", "agent-msg agent-msg-assistant agent-msg-thinking");
    const avatar = element("div", "", "agent-avatar");
    avatar.setAttribute("aria-hidden", "true");
    avatar.append(makeSvgIcon("icon-agent"));
    const col = element("div", "", "agent-assistant-col");
    col.append(element("div", "Agent 正在思考…", "agent-thinking"));
    article.append(avatar, col);
    return article;
  }

  chatForm.onsubmit = async event => {
    event.preventDefault();
    if (assistantUnavailable || chatBusy || sessionLoading) return;
    const input = inputEl.value.trim();
    const files = selectedFiles.slice();
    if (!input && !files.length) return status(chatStatus, "请输入消息或选择附件。", true);
    if (files.length > MAX_FILES) return status(chatStatus, `最多只能发送 ${MAX_FILES} 个附件。`, true);
    const invalid = files.find(file => !ALLOWED_FILE_RE.test(file.name) || file.size > MAX_FILE_BYTES);
    if (invalid) return status(chatStatus, "附件格式不支持或超过 8 MB：" + invalid.name, true);

    setChatBusy(true);
    status(chatStatus, "Agent 正在处理…");
    let thinkingNode = null;
    let creatingSession = false;
    try {
      if (!activeSessionId) {
        creatingSession = true;
        const created = await jsonApi(endpoint + "sessions", { method: "POST", data: {} });
        creatingSession = false;
        upsertSession(created, { prepend: true });
        activeSessionId = created.id;
        renderSessionList();
      }
      const encodedFiles = await Promise.all(files.map(encodeFile));
      const payload = { message: input, session_id: activeSessionId };
      if (encodedFiles.length) payload.files = encodedFiles;

      if (activeMessages.length === 0) {
        messagesEl.replaceChildren();
      }
      thinkingNode = createThinkingNode();
      messagesEl.append(thinkingNode);
      scrollMessagesToBottom();

      const result = await jsonApi(endpoint + "chat", { method: "POST", data: payload, timeout: 400000 });
      thinkingNode.remove();
      thinkingNode = null;

      clearActivePending("已发起新对话，旧预览已失效。");
      const targetSessionId = result.session_id || activeSessionId;
      activeSessionId = targetSessionId;
      loadedSessionId = targetSessionId;

      const userEntry = {
        role: "user",
        content: result.user_message ?? "",
        filenames: result.filenames ?? [],
      };
      activeMessages.push(userEntry);
      messagesEl.append(createMessageNode(userEntry));

      if (result.reply || result.pending) {
        const assistantEntry = { role: "assistant", content: result.reply || "", pending: result.pending || null };
        activeMessages.push(assistantEntry);
        messagesEl.append(createMessageNode(assistantEntry));
      }

      inputEl.value = "";
      autoResizeInput();
      selectedFiles = [];
      renderFileChips();

      const nowEpoch = Math.floor(Date.now() / 1000);
      const current = sessions.find(item => item.id === targetSessionId);
      upsertSession({
        id: targetSessionId,
        title: result.title || current?.title || "新对话",
        created_at: current?.created_at || nowEpoch,
        updated_at: nowEpoch,
        message_count: (current?.message_count || 0) + (result.reply || result.pending ? 2 : 1),
      }, { prepend: true });
      renderSessionList();

      status(chatStatus, result.pending ? "请确认或取消上面的变更。" : "");
      scrollMessagesToBottom();
      if (result.pending && activePending?.cardEl && currentTab === "agent") {
        activePending.cardEl.focus({ preventScroll: false });
      }
    } catch (error) {
      if (thinkingNode) thinkingNode.remove();
      if (isAssistantUnavailableError(error, { allow404: creatingSession })) {
        markUnavailable();
        return;
      }
      if (!activeMessages.length) renderWelcome();
      if (error.status === 404 && activeSessionId) {
        handleMissingSession(activeSessionId, "当前会话不存在或已被删除，请新建会话后重试。");
      } else {
        status(chatStatus, error.message, true);
      }
    } finally {
      setChatBusy(false);
    }
  };

  async function resolvePreview(cardEl, plan, action) {
    if (chatBusy || !activePending || activePending.id !== plan.id) return;
    setChatBusy(true);
    status(chatStatus, action === "confirm" ? "正在应用…" : "正在取消…");
    try {
      await jsonApi(endpoint + action, { method: "POST", data: { id: plan.id } });
      activePending = null;
      if (action === "confirm") {
        setPreviewCardState(cardEl, "applied", "已应用", "变更已应用。");
        status(chatStatus, "变更已应用。");
        void timetable.refresh();
        void loadTasks();
      } else {
        setPreviewCardState(cardEl, "cancelled", "已取消", "已取消变更。");
        status(chatStatus, "已取消变更。");
      }
    } catch (error) {
      activePending = null;
      setPreviewCardState(cardEl, "failed", "失败", error.message);
      status(chatStatus, error.message, true);
    } finally {
      setChatBusy(false);
    }
  }

  inputEl.addEventListener("input", autoResizeInput);
  inputEl.addEventListener("compositionstart", () => { imeComposing = true; });
  inputEl.addEventListener("compositionend", () => { imeComposing = false; });
  inputEl.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !imeComposing && event.keyCode !== 229) {
      event.preventDefault();
      chatForm.requestSubmit();
    }
  });

  sidebarToggle.onclick = () => setDrawerOpen(!workspace.classList.contains("is-drawer-open"), { restoreFocus: true });
  drawerClose.onclick = () => setDrawerOpen(false, { restoreFocus: true });
  drawerBackdrop.onclick = () => setDrawerOpen(false, { restoreFocus: true });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && workspace.classList.contains("is-drawer-open")) {
      event.preventDefault();
      setDrawerOpen(false, { restoreFocus: true });
    }
  });
  newSessionBtn.onclick = () => void createSession();
  configBadge.onclick = openConfigDialog;
  settingsBtn.onclick = openConfigDialog;
  openConfigInlineBtn.onclick = openConfigDialog;
  configCloseBtn.onclick = () => { if (!configBusy) configDialog.close(); };
  configDialog.oncancel = event => { if (configBusy) event.preventDefault(); };
  configDialog.addEventListener("click", event => {
    if (event.target === configDialog && !configBusy) configDialog.close();
  });

  async function open() {
    if (assistantUnavailable) {
      markUnavailable();
      return;
    }
    const tasks = [];
    if (!loadedConfig && !configBusy) tasks.push(loadConfig());
    if (!sessionsLoaded && !sessionBusy) tasks.push(loadSessions({ autoSelect: true }));
    if (tasks.length) await Promise.all(tasks);
  }

  return { open, markUnavailable };
})();

async function taskList(response) {
  const tasks = await response.json();
  if (!Array.isArray(tasks) || tasks.some((task) => !task || typeof task !== "object" || Array.isArray(task))) {
    throw new Error("Invalid task list");
  }
  return tasks;
}

async function loadSamples() {
  if (location.protocol !== "file:") {
    try {
      return await taskList(await request("./mock.json"));
    } catch {
      // The embedded copy also covers a missing or unreadable mock.json.
    }
  }
  return JSON.parse(document.querySelector("#offline-tasks").textContent);
}

function showStatus(tasks, demo) {
  const sourceEl = document.querySelector("#data-source");
  const timeEl = document.querySelector("#sync-time");
  const synced = tasks.map((task) => timestamp(task.last_synced_at)).filter(Number.isFinite);
  const latest = synced.reduce((max, time) => Math.max(max, time), -Infinity);

  clearInterval(statusTimer);
  const valid = Number.isFinite(latest);
  sourceEl.textContent = serverDemo ? "演示数据 · 不连接平台" : demo ? "样例数据" : showingCachedTasks ? "本机缓存" : valid ? "已同步" : tasks.length ? "本地导入" : "还没有任务";
  const update = () => { timeEl.textContent = valid ? "最后同步 " + relativeTime(latest) : "未同步"; };
  update();
  if (valid) statusTimer = setInterval(update, 60000);
  timeEl.hidden = false;
}

function relativeTime(time) {
  const now = new Date();
  const minutes = Math.max(0, Math.floor((now - time) / 60000));
  const days = (getBounds(now.getTime()).tomorrow - getBounds(time).tomorrow) / day;
  if (days === 1) return "昨天";
  if (days > 1) return days + " 天前";
  if (!minutes) return "刚刚";
  return minutes < 60 ? minutes + " 分钟前" : Math.floor(minutes / 60) + " 小时前";
}

const syncButton = document.querySelector("#sync-button");
const banner = document.querySelector("#sync-banner");
const syncMessage = document.querySelector("#sync-message");
const elapsed = document.querySelector("#elapsed");
const loginBanner = document.querySelector("#login-banner");
let adapters = [];
const pending = new Map();
const loginErrors = new Map();
const connected = () => adapters.filter(item => item.logged_in);

async function readAdapters() {
  const adapters = await (await request(api + "/api/adapters")).json();
  if (!Array.isArray(adapters)) throw new Error("平台列表异常");
  return adapters;
}

function platformStatus(item) {
  const state = item.sync;
  if (state?.state === "running") return "正在同步";
  if (state?.state === "needs_reauth") return "登录已过期 · 旧记录还在";
  if (state?.state === "needs_vpn") return "需要连接校园网或零信任（aTrust） · 旧记录还在";
  if (state?.state === "error") {
    const last = state.last_success_at ? " · 上次成功 " + relativeTime(timestamp(state.last_success_at)) : "";
    return "同步失败 · 旧记录还在" + last;
  }
  if (state?.state === "ok" && state.skipped === "phone_owned") return "手机负责作业、考试和通知 · 电脑已同步其他数据";
  if (state?.state === "ok") return "同步成功 · 本次读到 " + state.count + " 条";
  return item.logged_in ? "已登录 · 还没同步过" : "未登录";
}

function renderConnections() {
  const active = connected();
  setTabCount("settings", active.length);
  document.querySelector("#sidebar-platforms")?.replaceChildren(
    ...active.map(item => element("li", item.label || item.platform))
  );
  syncButton.hidden = !adapters.length;
  loginBanner.hidden = !adapters.length;
  loginBanner.replaceChildren();
  let container = loginBanner;
  if (!active.length) {
    loginBanner.append(element("p", isRemoteViewer
      ? "请在电脑端登录学习平台，登录成功后会自动同步。"
      : "选择一个平台，点「登录」，在弹出的 Edge 窗口扫码或输入账号密码。登录成功后会自动同步。"));
  } else if (active.length === adapters.length && !pending.size && !loginErrors.size) {
    container = element("details");
    const needsAttention = active.some(item => ["needs_reauth", "needs_vpn", "error"].includes(item.sync?.state));
    container.append(element("summary", needsAttention
      ? "有平台同步失败 · 展开查看"
      : "已连接：" + active.map(item => item.label).join("、")));
    loginBanner.append(container);
  }
  for (const item of adapters) {
    const { platform, label, logged_in } = item;
    const state = pending.get(platform);
    const row = element("div", "", "platform-row");
    if (!logged_in) row.classList.add("is-offline");
    else if (item.sync?.state === "needs_reauth") row.classList.add("is-expired");
    else if (item.sync?.state === "needs_vpn" || item.sync?.state === "error" || loginErrors.has(platform)) row.classList.add("is-error");
    const status = loginErrors.get(platform) || platformStatus(item);
    const expired = item.sync?.state === "needs_reauth";
    const button = element(
      "button",
      isRemoteViewer ? "在电脑上登录" : state ? (state.confirmedByUser ? "正在确认…" : "等待扫码…") : logged_in ? "重新登录" : "登录",
      !isRemoteViewer && (!logged_in || expired) ? "primary" : "text-button"
    );
    button.type = "button";
    button.disabled = isRemoteViewer || !!state;
    if (isRemoteViewer) button.title = "登录弹窗仅在电脑端运行";
    if (state) button.setAttribute("aria-busy", "true");
    button.onclick = () => login(item);
    row.append(element("strong", label), element("span", status, item.sync?.state === "ok" ? "connected" : ""), button);
    if (!isRemoteViewer && state?.confirm && state.started) {
      const done = element("button", "已完成登录", "primary");
      done.type = "button";
      done.onclick = () => {
        state.confirm = false;
        state.confirmedByUser = true;
        renderConnections();
        state.checkNow?.();
      };
      row.append(done);
    }
    container.append(row);
  }
  if (currentTab === "settings") renderSettingsPanel();
}

async function focusPlatforms() {
  if (serverNative) {
    setTab("settings");
    return;
  }
  if (loginBanner.hidden) await checkConnection();
  if (loginBanner.hidden) return;
  loginBanner.focus({ preventScroll: true });
  loginBanner.scrollIntoView({ block: "center" });
}

async function checkConnection(silent = false) {
  try {
    adapters = await readAdapters();
    renderConnections();
    if (hasLoadedOnce && inbox.querySelector(".empty")) renderTasks(allTasks);
  } catch {
    loginBanner.hidden = true;
    if (currentTab === "settings") renderSettingsPanel();
    if (!silent) {
      showToast("读取平台状态失败，请确认本地服务已启动。", {
        type: "error",
        duration: 3000,
        actionLabel: "重试",
        onAction: () => checkConnection(false)
      });
    }
  }
}

async function login({ platform, logged_in }) {
  if (isRemoteViewer) {
    showToast("登录授权需要在电脑端完成。", { duration: 2500 });
    return;
  }
  if (pending.has(platform)) return;
  const state = { confirm: logged_in, started: false };
  pending.set(platform, state);
  loginErrors.delete(platform);
  renderConnections();
  const fail = message => {
    pending.delete(platform);
    loginErrors.set(platform, message);
    renderConnections();
    showToast(message, { type: "error", duration: 3000 });
  };
  try {
    const loginUrl = api + "/api/login/" + encodeURIComponent(platform);
    const response = await fetch(loginUrl, {
      method: "POST", signal: AbortSignal.timeout(10000)
    });
    const result = await response.json();
    if (!response.ok || !result.started) {
      fail(result.detail || "无法启动登录，请重试");
      return;
    }
    state.started = true;
    renderConnections();
    const deadline = Date.now() + 300000;
    let checking = false;
    let poll;
    const checkOnce = async () => {
      if (checking || !pending.has(platform)) return;
      if (Date.now() >= deadline) {
        clearInterval(poll);
        fail("登录超时，请重试");
        return;
      }
      checking = true;
      try {
        const response = await fetch(loginUrl + "/status?attempt=" + result.attempt, {
          cache: "no-store", signal: AbortSignal.timeout(5000)
        });
        if (!response.ok && response.status !== 404) return;
        const status = await response.json();
        if (response.status === 404 || status.state === "failed") {
          clearInterval(poll);
          fail(status.detail);
          return;
        }
        if (status.state !== "succeeded" && !state.confirmedByUser) return;
        const list = await readAdapters();
        const item = list.find(entry => entry.platform === platform);
        // An existing cookie can stay present throughout a re-login.
        if (!item?.logged_in) {
          state.confirm = false;
          return;
        }
        if (state.confirm) return;
        clearInterval(poll);
        pending.delete(platform);
        adapters = list;
        renderConnections();
        enqueueSync([item]);
      } catch {
        // Retry transient network errors until the login deadline.
      } finally {
        checking = false;
      }
    };
    state.checkNow = checkOnce;
    poll = setInterval(checkOnce, 3000);
  } catch {
    fail("无法启动登录，请重试");
  }
}

// Keep background, login-triggered and manual syncs in the same queue.
let syncQueue = Promise.resolve();
let queuedSyncs = 0;
function setSyncBusy(busy, headerLabel) {
  syncing = busy;
  syncButton.disabled = busy;
  if (busy) syncButton.setAttribute("aria-busy", "true");
  else syncButton.removeAttribute("aria-busy");
  syncButton.textContent = busy ? (headerLabel || "同步中…") : "全部同步";
  if (!busy) syncButton.hidden = !adapters.length;
  for (const button of document.querySelectorAll("[data-sync-all]")) {
    button.disabled = busy;
    if (busy) button.setAttribute("aria-busy", "true");
    else button.removeAttribute("aria-busy");
    button.textContent = busy ? "同步中…" : "全部同步";
  }
}
function enqueueSync(items, silent = false) {
  if (serverDemo || (silent && (queuedSyncs || syncing))) return;
  if (!items.length) {
    if (!silent) {
      showToast("尚未连接平台，请先登录一个平台，或直接手动导入。", {
        duration: 5000, actionLabel: "连接平台", onAction: focusPlatforms
      });
    }
    return;
  }
  if (!silent && syncing) return;
  queuedSyncs++;
  if (!silent) setSyncBusy(true, `同步中 · ${items.length} 个平台`);
  syncQueue = syncQueue
    .then(() => silent ? silentSync(items) : syncTasks(items))
    .catch(() => {})
    .finally(() => {
      queuedSyncs--;
      if (!silent) setSyncBusy(false);
    });
}
syncButton.onclick = () => enqueueSync(connected());

async function refreshIgnoredButton() {
  try {
    const res = await request(api + "/api/ignore");
    const data = await res.json();
    const n = (data.items || []).length;
    ignoredItems = data.items || [];
    setTabCount("ignored", n);
    if (currentTab === "ignored") renderIgnoredPanel();
  } catch {
    if (currentTab === "ignored") {
      showToast("已忽略列表没有读到，请稍后重试。", { type: "error", duration: 3000 });
    }
  }
}

// 后台自适应静默轮询（仅本机电脑端触发，避免手机端重复发起同步）：
// - 轻量平台（易班/教务，耗时 ~3s）：默认每 2 分钟
// - 重量平台（学习通/雨课堂/MOOC，耗时 14–54s）：默认每 8 分钟，避免触发平台频控
const FAST_PLATFORMS = new Set(["yiban", "jw"]);
const POLL_DEFAULTS_MS = { fast: 2 * 60 * 1000, heavy: 8 * 60 * 1000 };
const lastAutoSyncAt = new Map();

function readPollIntervalsMs() {
  try {
    const raw = localStorage.getItem("study-inbox:poll-intervals");
    if (raw) {
      const parsed = JSON.parse(raw);
      return {
        fast: Math.max(60 * 1000, Number(parsed?.fast) || POLL_DEFAULTS_MS.fast),
        heavy: Math.max(5 * 60 * 1000, Number(parsed?.heavy) || POLL_DEFAULTS_MS.heavy),
      };
    }
  } catch {
    // Ignore malformed custom poll config.
  }
  return POLL_DEFAULTS_MS;
}

async function silentSync(items) {
  try {
    const nowMs = Date.now();
    for (const it of items) lastAutoSyncAt.set(it.platform, nowMs);
    const results = await Promise.allSettled(items.map(item => syncPlatform(item.platform)));
    if (results.some(result => result.status === "fulfilled")) await loadTasks();
  } finally {
    await checkConnection(true);
  }
}

setInterval(() => {
  if (demoMode || serverDemo || isRemoteViewer || document.visibilityState !== "visible") return;
  const intervals = readPollIntervalsMs();
  const nowMs = Date.now();
  const dueItems = connected().filter((item) => {
    if (item.sync?.state === "needs_reauth" || item.sync?.state === "needs_vpn") return false;
    const interval = FAST_PLATFORMS.has(item.platform) ? intervals.fast : intervals.heavy;
    const prev = lastAutoSyncAt.get(item.platform) || 0;
    return nowMs - prev >= interval;
  });
  if (dueItems.length) enqueueSync(dueItems, true);
}, 60 * 1000);

// 实时事件订阅（SSE /api/events）：任一端同步或编辑后自动无感刷新本页
let eventSource = null;
let sseRefreshTimer = null;
let ssePendingReasons = new Set();
function connectEventStream() {
  if (isFilePreview || serverDemo || demoMode || typeof EventSource !== "function") return;
  if (eventSource) return;
  try {
    const es = new EventSource(api + "/api/events");
    eventSource = es;
    es.addEventListener("update", (event) => {
      let reason = "";
      try {
        const payload = JSON.parse(event?.data || "{}");
        if (typeof payload?.reason === "string") reason = payload.reason;
      } catch {
        // 忽略异常负载，仍按默认逻辑刷新任务。
      }
      if (reason) ssePendingReasons.add(reason);
      if (sseRefreshTimer) clearTimeout(sseRefreshTimer);
      sseRefreshTimer = setTimeout(() => {
        sseRefreshTimer = null;
        const reasons = ssePendingReasons;
        ssePendingReasons = new Set();
        const shouldRefreshTimetable = currentTab === "timetable"
          && (reasons.has("timetable") || reasons.has("term") || reasons.has("sync:jw") || reasons.has("revision"))
          && typeof timetable !== "undefined"
          && typeof timetable?.refresh === "function";
        if (shouldRefreshTimetable) {
          void timetable.refresh({ termChanged: reasons.has("term") || reasons.has("sync:jw") });
        }
        void loadTasks();
        if (currentTab === "timetable" && (reasons.has("schedule") || reasons.has("revision")) && !shouldRefreshTimetable) {
          void timetable.refreshSchedule();
        }
        void checkConnection(true);
      }, 150);
    });
    es.onerror = () => {
      // EventSource 自动重连；本地服务关闭时不弹干扰提示。
    };
  } catch {
    eventSource = null;
  }
}

async function syncPlatform(platform) {
  const response = await fetch(api + "/api/sync/" + encodeURIComponent(platform), { method: "POST", signal: AbortSignal.timeout(240000) });
  if (!response.ok) {
    if (platform === "jw" && currentTab === "grades") refreshInnovationCredits();
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    throw new Error(detail ? Array.from(typeof detail === "string" ? detail : JSON.stringify(detail)).slice(0, 120).join("") : "HTTP " + response.status);
  }
  const result = await response.json();
  if (!Number.isInteger(result?.synced) || result.synced < 0) throw new Error("服务返回的同步条数异常");
  return result;
}

async function syncTasks(items) {
  if (!items.length) return;
  banner.hidden = true;
  banner.classList.remove("error");
  const start = performance.now();
  const tick = () => {
    const text = "已等待 " + Math.floor((performance.now() - start) / 1000) + "s";
    if (syncElapsed) {
      syncElapsed.textContent = text;
      syncElapsed.hidden = false;
    }
    if (elapsed) elapsed.textContent = text;
  };
  tick();
  const timer = setInterval(tick, 1000);
  try {
    // 两个平台并行同步：学习通约 8s、易班约 6s，合起来仍是个位数
    syncButton.textContent = `同步中 · ${items.length} 个平台`;
    const results = await Promise.all(items.map(async (item) => {
      const name = Object.hasOwn(sources, item.platform) ? sources[item.platform] : item.label;
      try {
        const result = await syncPlatform(item.platform);
        if (result.skipped === "phone_owned") {
          showToast(name + "作业、考试和通知由手机负责，本次电脑跳过这些任务", { duration: 3500 });
        } else {
          showToast(name + "本次读到 " + result.synced + " 条", { type: "success", duration: 2500 });
        }
        return true;
      } catch (error) {
        const reason = error instanceof TypeError ? "无法连接本机服务" : error.name === "TimeoutError" ? "请求超时" : error.message;
        showToast(`${name} 同步失败：${reason}`, { type: "error", duration: 3000 });
        return false;
      }
    }));
    if (results.some(Boolean)) {
      refreshIgnoredButton();
      refreshGradesCount();
      refreshOnlineCourses();
      allTasks = await taskList(await request(api + "/api/tasks"));
      showingCachedTasks = false;
      saveCachedTasks(allTasks);
      hideNetworkError();
      renderTasks(allTasks);
      showStatus(allTasks, false);
    }
  } catch {
    showToast("同步完成，但列表刷新失败，请稍后重试。", { type: "error", duration: 3000 });
  } finally {
    clearInterval(timer);
    if (syncElapsed) {
      syncElapsed.textContent = "";
      syncElapsed.hidden = true;
    }
    if (elapsed) elapsed.textContent = "";
    await checkConnection(true);
  }
}

function refreshSecondaryMeta() {
  refreshIgnoredButton();
  refreshGradesCount();
  refreshOnlineCourses();
}

async function loadTasks() {
  inbox.setAttribute("aria-busy", "true");
  if (!hasLoadedOnce) {
    inbox.replaceChildren(makeSkeleton());
  }
  try {
    // 首屏优先拉取核心 /api/tasks 并立刻渲染，再异步补齐侧栏角标计数，减少首屏请求争抢。
    const response = await request(api + "/api/tasks");
    serverDemo = response.headers.get("X-Study-Inbox-Demo") === "1";
    if (response.headers.get("X-Study-Inbox-Assistant") === "0") {
      assistantPage.markUnavailable();
    }
    const native = !api && !isFilePreview && !isRemoteViewer && response.headers.get("X-Study-Inbox-Native") === "1";
    const portalLoadNeeded = native && !serverNative;
    serverNative = native;
    if (!serverNative || serverDemo) nativePortals = new Map();
    if (batchPanel) batchPanel.hidden = !serverNative || isRemoteViewer;
    if (portalLoadNeeded) void loadNativePortals();
    const tasks = await taskList(response);
    allTasks = tasks;
    if (currentTab === "timetable") timetable.render();
    demoMode = false;
    hasLoadedOnce = true;
    showingCachedTasks = false;
    saveCachedTasks(tasks);
    hideNetworkError();
    renderTasks(allTasks);
    showStatus(allTasks, false);
    if (!serverDemo) setTimeout(connectEventStream, 600);
    setTimeout(refreshSecondaryMeta, 0);
  } catch (error) {
    if (isRemoteViewer && error?.status === 401) {
      showNetworkError("局域网配对已失效或尚未配对，请刷新页面重新完成配对。");
      return;
    }
    const apiLabel = api ? "（" + api + "）" : "";
    if (hasLoadedOnce) {
      showNetworkError("无法连接本地服务" + apiLabel + "，已保留上次渲染的事务列表。");
      return;
    }
    const cached = loadCachedTasks();
    if (cached && cached.length) {
      allTasks = cached;
      demoMode = false;
      showingCachedTasks = true;
      hasLoadedOnce = true;
      showNetworkError("无法连接本地服务" + apiLabel + "，已保留上次缓存的事务列表。");
      renderTasks(allTasks);
      showStatus(allTasks, false);
      return;
    }
    const samples = await loadSamples();
    allTasks = samples;
    demoMode = true;
    hasLoadedOnce = true;
    showNetworkError("无法连接本地服务" + apiLabel + "，当前展示本地样例数据。");
    renderTasks(allTasks);
    showStatus(allTasks, true);
  } finally {
    inbox.setAttribute("aria-busy", "false");
  }
}

function showLoadFailure() {
  const panel = statePanel("暂时无法读取事务", "服务和本地样例均读取失败。", "failure");
  const retry = element("button", "重新读取");
  retry.onclick = () => loadTasks().catch(showLoadFailure);
  panel.append(retry);
  inbox.replaceChildren(panel);
  document.querySelector("#data-source").textContent = "读取失败";
  const timeEl = document.querySelector("#sync-time");
  timeEl.textContent = "";
  timeEl.hidden = true;
}

function setTabCount(tab, count) {
  const badge = document.querySelector(`[data-tab-count="${tab}"]`);
  if (badge) badge.textContent = String(count);
}

function updateTabCounts(all, now = Date.now()) {
  const homework = all.filter((t) =>
    (t.type === "homework" || t.type === "notice") && homeworkVisible(t, now, "all")
  ).length;
  const exam = all.filter((t) => t.type === "exam" && !examLifecycle(t, now).isEnded).length;
  setTabCount("homework", homework);
  setTabCount("exam", exam);
  setTabCount("course", onlineCoursesCache.length);
}

function setTab(tab, { promptImport = false } = {}) {
  if (tab === currentTab) return;
  currentTab = tab;
  if (tab === "grades") refreshGradesCount();
  if (tab === "course") refreshOnlineCourses();
  if (tab === "ignored") refreshIgnoredButton();
  // 管理面板替换了列表的 DOM，返回同一列表时也要重新渲染。
  lastRenderKey = "";
  for (const btn of document.querySelectorAll("[data-tab]")) {
    const on = btn.dataset.tab === tab;
    btn.classList.toggle("is-active", on);
    btn.setAttribute("aria-current", on ? "page" : "false");
  }
  const label = document.querySelector(".side-item.is-active .tab-label");
  document.querySelector("#tab-title").textContent = label.textContent;
  document.body.classList.toggle("tab-course", tab === "course");
  const isTimetable = tab === "timetable";
  document.body.classList.toggle("tab-timetable", isTimetable);
  const isAgent = tab === "agent";
  document.body.classList.toggle("tab-agent", isAgent);
  document.querySelector("#agent-page").hidden = !isAgent;
  inbox.hidden = isTimetable || isAgent;
  if (isAgent) void assistantPage.open();
  document.querySelector("#tt-page").hidden = !isTimetable;
  document.querySelector(".toolbar-wrap").hidden = ["ignored", "settings", "grades", "timetable", "course", "agent"].includes(tab);
  if (isTimetable) timetable.open({ promptImport });
  if (tab === "course") {
    currentView = "course";
  } else if (currentView === "course") {
    currentView = "time";
    writeViewToHash("time");
  }
  window.scrollTo(0, 0);
  renderTasks(allTasks);
}

for (const nav of document.querySelectorAll(".sidebar-nav, .ios-tabbar, .type-tabs")) {
  nav.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-tab]");
    if (btn) setTab(btn.dataset.tab);
  });
}

filterBar.addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter]");
  if (!button) return;
  const next = button.dataset.filter;
  if (next === currentFilter) return;
  currentFilter = next;
  renderTasks(allTasks);
});

if (viewSwitch) {
  viewSwitch.addEventListener("click", (event) => {
    const button = event.target.closest("[data-view]");
    if (!button) return;
    const next = button.dataset.view === "course" ? "course" : "time";
    if (next === currentView) return;
    currentView = next;
    writeViewToHash(currentView);
    renderTasks(allTasks);
  });
}

window.addEventListener("hashchange", () => {
  const next = readViewFromHash();
  if (next === currentView) return;
  currentView = next;
  renderTasks(allTasks);
});

toggleDone.addEventListener("change", () => {
  showDone = toggleDone.checked;
  if (showDone && (currentFilter === "unsubmitted" || (currentTab === "exam" && currentFilter === "week"))) {
    currentFilter = "all";
  }
  renderTasks(allTasks);
});

document.addEventListener("click", async (event) => {
  const openBtn = event.target.closest("[data-open-url]");
  if (openBtn && !openBtn.disabled) {
    event.stopPropagation();
    await openExternalUrl(openBtn.dataset.openPlatform, openBtn.dataset.openUrl);
  }
});

inbox.addEventListener("click", async (event) => {
  if (event.target.closest("[data-connect]")) {
    focusPlatforms();
    return;
  }
  if (event.target.closest("[data-import-timetable]")) {
    setTab("timetable", { promptImport: true });
    return;
  }

  const courseDoneBtn = event.target.closest("[data-toggle-course-done]");
  if (courseDoneBtn) {
    const courseName = courseDoneBtn.dataset.toggleCourseDone;
    const nextExpanded = !expandedCourseDone.has(courseName);
    if (nextExpanded) expandedCourseDone.add(courseName);
    else expandedCourseDone.delete(courseName);
    courseDoneBtn.setAttribute("aria-expanded", String(nextExpanded));
    const listId = courseDoneBtn.getAttribute("aria-controls");
    const list = listId ? document.getElementById(listId) : null;
    if (list) list.hidden = !nextExpanded;
    const hint = courseDoneBtn.querySelector(".toggle-hint");
    if (hint) hint.textContent = nextExpanded ? "收起" : "点击展开";
    return;
  }

  const laterBtn = event.target.closest("[data-toggle-later]");
  if (laterBtn) {
    laterExpanded = laterBtn.dataset.toggleLater === "expand";
    renderTasks(allTasks);
    return;
  }

  const syncAllBtn = event.target.closest("[data-sync-all]");
  if (syncAllBtn) {
    enqueueSync(connected());
    return;
  }

  const resetBtn = event.target.closest("[data-reset-filter]");
  if (resetBtn) {
    currentFilter = "all";
    showDone = true;
    renderTasks(allTasks);
  }
});

const parseButton = parseForm.querySelector("button");
const addButton = draftForm.querySelector("button");

function setBusy(value) {
  busy = value;
  parseButton.disabled = value;
  addButton.disabled = value;
  if (value) {
    parseButton.setAttribute("aria-busy", "true");
    addButton.setAttribute("aria-busy", "true");
  } else {
    parseButton.removeAttribute("aria-busy");
    addButton.removeAttribute("aria-busy");
  }
}

function setMessage(value) {
  message.textContent = value;
  message.hidden = !value;
}

function clearDraft() {
  draft = null;
  draftForm.hidden = true;
  draftForm.reset();
}

document.addEventListener("click", (event) => {
  if (!event.target.closest("[data-import]") || dialog.open) return;
  importSession++;
  pasteText.readOnly = false;
  parseButton.textContent = "解析";
  addButton.textContent = "确认添加";
  setBusy(false);
  parseForm.reset();
  clearDraft();
  setMessage("");
  dialog.showModal();
  pasteText.focus();
});
document.querySelector("#close-import").addEventListener("click", () => {
  dialog.close();
});

function resetBatch() {
  batchDraft = null;
  if (!batchPanel) return;
  batchFile.value = "";
  batchApply.hidden = true;
  batchMessage.textContent = "";
}

function showBatchSummary(result, preview) {
  const added = preview ? result.would_add : result.added;
  const parts = [preview ? `可新增 ${added} 条` : `已新增 ${added} 条`];
  if (result.unchanged) parts.push(`已有相同事项 ${result.unchanged} 条`);
  if (result.conflict_rows?.length) {
    const rows = result.conflict_rows.slice(0, 8).join("、");
    parts.push(`有差异但未覆盖 ${result.conflict_rows.length} 条（第 ${rows}${result.conflict_rows.length > 8 ? " 等" : ""}条）`);
  }
  if (result.permanently_deleted) parts.push(`跳过已彻底删除 ${result.permanently_deleted} 条`);
  if (result.links_omitted) parts.push(`未导入 ${result.links_omitted} 个链接`);
  batchMessage.textContent = parts.join("；") + "。";
}

async function submitBatch(mode) {
  if (batchPanel.hidden || busy) return;
  const session = importSession;
  const preview = mode === "preview";
  batchApply.hidden = true;
  setBusy(true);
  batchFile.disabled = batchPreview.disabled = batchApply.disabled = true;
  try {
    let tasks = batchDraft;
    if (preview) {
      batchDraft = null;
      const file = batchFile.files?.[0];
      if (!file || file.size > 2 * 1024 * 1024) throw new Error("请选择不超过 2 MB 的本地 JSON 文件。");
      const decoded = JSON.parse(await file.text());
      tasks = Array.isArray(decoded) ? decoded : decoded?.tasks;
      if (!Array.isArray(tasks) || !tasks.length || tasks.length > 1000) {
        throw new Error("JSON 需包含 1–1000 条任务。");
      }
    }
    if (!tasks || session !== importSession || !dialog.open) return;
    const response = await fetch(api + "/api/import/tasks-json", {
      method: "POST", cache: "no-store", signal: AbortSignal.timeout(8000),
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode, tasks }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "导入失败，请稍后重试。");
    if (session === importSession && dialog.open) {
      showBatchSummary(result, preview);
      batchDraft = preview && result.would_add > 0 ? tasks : null;
      batchApply.hidden = !batchDraft;
    }
    if (!preview) await loadTasks().catch(showLoadFailure);
  } catch (error) {
    if (session === importSession && dialog.open) {
      batchMessage.textContent = error instanceof SyntaxError ? "文件需要是合法 JSON。" : error.message;
    }
  } finally {
    if (session === importSession) setBusy(false);
    batchFile.disabled = batchPreview.disabled = batchApply.disabled = false;
  }
}

if (batchPanel) {
  batchPreview.addEventListener("click", () => submitBatch("preview"));
  batchApply.addEventListener("click", () => submitBatch("apply"));
  batchFile.addEventListener("change", () => {
    batchDraft = null;
    batchApply.hidden = true;
    batchMessage.textContent = "";
  });
  dialog.addEventListener("close", resetBatch);
}

pasteText.addEventListener("input", () => {
  clearDraft();
  setMessage("");
});

parseForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  const text = pasteText.value.trim();
  clearDraft();
  if (!text) {
    setMessage("请先粘贴要导入的事务内容。");
    return;
  }
  const session = importSession;
  setBusy(true);
  parseButton.textContent = "解析中…";
  pasteText.readOnly = true;
  setMessage("");
  try {
    const response = await request(api + "/api/import/paste", { text });
    const result = await response.json();
    if (session !== importSession || !dialog.open) return;
    if (!result?.draft || typeof result.draft !== "object" || Array.isArray(result.draft)) {
      throw new Error("Missing draft");
    }
    draft = result.draft;
    draftTitle.value = draft.title ?? "";
    draftCourse.value = draft.course ?? "";
    draftType.value = ["homework", "exam", "notice"].includes(draft.type) ? draft.type : "homework";
    draftDate.value = localDateInput(draft.due_at);
    draftHint.textContent = draft.due_date_hint
      ? `只识别到日期 ${draft.due_date_hint}，留空会保留日期提示，补充具体时间后才会导出到日历。`
      : defaultDraftHint;
    draftForm.hidden = false;
    setMessage("");
    draftTitle.focus();
  } catch (error) {
    if (session !== importSession || !dialog.open) return;
    let reason = "服务返回的草稿格式异常，请重新解析。";
    if (error.name === "TimeoutError") reason = "解析超时，请稍后重试。";
    else if (error instanceof TypeError) reason = "无法连接解析服务，请确认本地服务已启动。";
    else if (error.message.startsWith("HTTP ")) reason = "解析服务返回 " + error.message + "，请检查内容后重试。";
    setMessage(reason);
    showToast(reason, { type: "error", duration: 3000 });
  } finally {
    if (session === importSession) {
      pasteText.readOnly = false;
      parseButton.textContent = "解析";
      setBusy(false);
    }
  }
});

draftForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy || !draft) return;
  const title = draftTitle.value.trim();
  const date = draftDate.value;
  if (!title) {
    setMessage("请填写标题。");
    return;
  }
  // 保留原始秒数。用户改过的时间按北京时间提交，不经过浏览器时区转换。
  const due_at = date === localDateInput(draft.due_at) && date
    ? draft.due_at
    : date || null;
  const session = importSession;
  setBusy(true);
  addButton.textContent = "添加中…";
  pasteText.readOnly = true;
  setMessage("");
  try {
    // 草稿 ID 由服务端按最终标题/类型/课程重新计算；同时保留手动改期的冲突确认。
    const { id: _draftId, ...fields } = draft;
    const payload = {
      ...fields,
      title,
      type: draftType.value,
      course: draftCourse.value.trim() || null,
      due_at,
      status: "todo",
    };
    let response;
    try {
      response = await request(api + "/api/tasks", payload);
    } catch (error) {
      if (error.status !== 409 || error.detail?.code !== "manual_deadline_conflict") throw error;
      if (session !== importSession || !dialog.open) return;
      const { due_at: originalTime, due_date_hint: originalDate } = error.detail;
      const previous = originalTime?.replace("T", " ") ?? originalDate ?? "无截止时间";
      const next = date?.replace("T", " ") || fields.due_date_hint || "无截止时间";
      if (!window.confirm("已有一条同名事项。把截止时间从「" + previous + "」改为「" + next + "」？")) {
        setMessage("未覆盖原来的截止时间。");
        return;
      }
      response = await request(api + "/api/tasks", {
        ...payload, replace_manual_deadline: { due_at: originalTime, due_date_hint: originalDate }
      });
    }
    const task = await response.json();
    if (session === importSession) {
      dialog.close();
      setTab(task.type === "exam" ? "exam" : "homework");
      const nowMs = Date.now();
      if (!filterTasks([task], nowMs).length) {
        currentFilter = "unsubmitted";
        if (!filterTasks([task], nowMs).length) {
          currentFilter = "all";
          showDone = true;
        }
      }
      showToast(`已添加「${title}」`, { type: "success", duration: 2500 });
    }
    await loadTasks().catch(showLoadFailure);
  } catch (error) {
    if (session === importSession) {
      const reason = error.detail?.code === "permanently_deleted"
        ? "该事项或所属课程已彻底删除，无法重新添加。"
        : error.status === 409 ? "已有事项刚刚更新，未覆盖，请重新确认。" : "添加失败，请确认服务已启动后重试。";
      setMessage(reason);
      showToast(reason, { type: "error", duration: 3000 });
    }
  } finally {
    if (session === importSession) {
      pasteText.readOnly = false;
      addButton.textContent = "确认添加";
      setBusy(false);
    }
  }
});

// Paint cached rows before waiting for any requests, then refresh the local
// list and platform-status metadata independently. Startup does not sync platforms.
const startupCache = loadCachedTasks();
if (startupCache?.length) {
  allTasks = startupCache;
  hasLoadedOnce = true;
  showingCachedTasks = true;
  renderTasks(allTasks);
  showStatus(allTasks, false);
}
function refreshLocalView() {
  void loadTasks().catch(showLoadFailure);
  void checkConnection(true);
}
refreshLocalView();
