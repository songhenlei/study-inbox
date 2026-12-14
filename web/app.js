"use strict";

const api = "http://127.0.0.1:8788";
const inbox = document.querySelector("#inbox");
const dialog = document.querySelector("#import-dialog");
const parseForm = document.querySelector("#parse-form");
const draftForm = document.querySelector("#draft-form");
const pasteText = document.querySelector("#paste-text");
const preview = document.querySelector("#draft-preview");
const message = document.querySelector("#import-message");
const filterBar = document.querySelector(".filter-bar");
const toggleDone = document.querySelector("#toggle-done");
const doneCountEl = document.querySelector("#done-count");
const types = { homework: "作业", exam: "考试", course: "课程", notice: "通知" };
const sources = { xuexitong: "学习通", chaoxing: "学习通", "学习通": "学习通", jw: "教务", jiaowu: "教务", jwxt: "教务", "教务": "教务", manual: "手动", "手动": "手动" };
const actions = { detail: "打开详情", course: "打开课程", notice: "查看通知", none: "无入口" };
const hour = 3_600_000;
const day = 24 * hour;
const FIRST_SCREEN_LIMIT = 10;
const LATER_PREVIEW_MAX = 5;
let statusTimer;

let allTasks = [];
let currentFilter = "unsubmitted";
let showDone = false;
let unconfirmedExpanded = false;
let laterExpanded = false;
let draft = null;
let busy = false;
let importSession = 0;

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function timestamp(value) {
  return value ? new Date(value).getTime() : NaN;
}

function getBounds(now) {
  const tomorrow = new Date(now);
  tomorrow.setHours(24, 0, 0, 0);
  const later = new Date(tomorrow);
  later.setDate(later.getDate() + 7);
  return { tomorrow: tomorrow.getTime(), later: later.getTime() };
}

function countdown(deadline, now) {
  if (!Number.isFinite(deadline)) return "截止时间待确认";
  const remaining = deadline - now;
  const days = Math.floor(Math.abs(remaining) / day);
  const hours = Math.floor(Math.abs(remaining) / hour) % 24;
  if (remaining < 0) return "已过期 " + (days ? days + " 天" : hours ? hours + " 小时" : "不足 1 小时");
  const time = [days && days + " 天", hours && hours + " 小时"].filter(Boolean).join(" ");
  return time ? "还剩 " + time : "还剩不到 1 小时";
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
  return new Date(time - new Date(time).getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function makeCard(task, now, editing = false) {
  const card = element("article", "", "card");
  const type = Object.hasOwn(types, task.type) ? task.type : "notice";
  const body = element("div", "", "card-body");
  const isDone = task.status === "done";
  card.classList.toggle("done", isDone);
  card.append(element("span", types[type], "badge " + type), body);

  if (editing) {
    const titleLabel = element("label", "标题");
    titleLabel.htmlFor = "draft-title";
    const title = element("input");
    title.id = "draft-title";
    title.required = true;
    title.value = task.title ?? "";
    const dateLabel = element("label", "截止时间");
    dateLabel.htmlFor = "draft-date";
    const date = element("input");
    date.id = "draft-date";
    date.type = "datetime-local";
    date.value = localDateInput(task.due_at);
    body.append(titleLabel, title, dateLabel, date);
  } else {
    const heading = element("h3", task.title || "未命名事务");
    heading.title = heading.textContent;
    body.append(heading);
  }

  const meta = element("div", "", "card-meta");
  const deadline = timestamp(task.due_at);
  if (task.course) {
    const course = element("span", task.course, "course-name");
    course.title = task.course;
    meta.append(course);
  }
  if (!editing) {
    if (isDone) {
      meta.append(element("span", "已完成", "badge done-badge"));
    }
    if (Number.isFinite(deadline) || !isDone) {
      meta.append(element("span", countdown(deadline, now), "countdown" + (deadline < now && !isDone ? " overdue" : "")));
    }
  }
  const source = Object.hasOwn(sources, task.source) ? sources[task.source] : task.source;
  meta.append(element("span", source || "手动", "badge source-badge"));
  body.append(meta);

  if (!editing) {
    const kind = Object.hasOwn(actions, task.url_kind) ? task.url_kind : "none";
    const url = httpUrl(task.url);
    const button = element("button", url ? actions[kind] : actions.none, "card-action");
    button.type = "button";
    button.disabled = task.source_state === "needs_reauth" || kind === "none" || !url;
    if (!button.disabled) button.dataset.openUrl = url;
    if (task.source_state === "needs_reauth") button.title = "登录已失效，重新授权后可打开";
    card.append(button);
  }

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

function filterTasks(tasks, now) {
  const { later } = getBounds(now);
  return tasks.filter((task) => {
    const isDone = task.status === "done";
    if (currentFilter === "unsubmitted") {
      return !isDone;
    }
    if (!showDone && isDone) {
      return false;
    }
    if (currentFilter === "week") {
      const deadline = timestamp(task.due_at);
      return Number.isFinite(deadline) && deadline < later;
    }
    if (currentFilter === "unconfirmed") {
      return !Number.isFinite(timestamp(task.due_at));
    }
    return true;
  });
}

function updateControls(tasks, now) {
  const { later } = getBounds(now);
  let doneTotal = 0;
  let unsubmittedTotal = 0;
  let weekTotal = 0;
  let unconfirmedTotal = 0;

  for (const task of tasks) {
    const isDone = task.status === "done";
    const deadline = timestamp(task.due_at);
    if (isDone) doneTotal++;
    else unsubmittedTotal++;

    if (showDone || !isDone) {
      if (!Number.isFinite(deadline)) unconfirmedTotal++;
      else if (deadline < later) weekTotal++;
    }
  }

  doneCountEl.textContent = String(doneTotal);
  toggleDone.checked = showDone;

  const counts = {
    all: tasks.length,
    unsubmitted: unsubmittedTotal,
    week: weekTotal,
    unconfirmed: unconfirmedTotal
  };

  for (const btn of filterBar.querySelectorAll("[data-filter]")) {
    const key = btn.dataset.filter;
    const active = key === currentFilter;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-checked", String(active));
    const badge = btn.querySelector("[data-count]");
    if (badge) badge.textContent = String(counts[key] ?? 0);
  }
}

function renderTasks(tasks) {
  const now = Date.now();
  updateControls(tasks, now);

  if (!tasks.length) {
    const empty = statePanel("收件箱为空", "可以手动导入第一条学习事务。", "empty");
    const button = element("button", "手动导入");
    button.type = "button";
    button.dataset.import = "";
    empty.append(button);
    inbox.replaceChildren(empty);
    return;
  }

  const filtered = filterTasks(tasks, now);
  if (!filtered.length) {
    const empty = statePanel("当前筛选下没有事务", "可以切换筛选条件或显示已完成事务。", "empty");
    const button = element("button", "查看全部事务");
    button.type = "button";
    button.dataset.resetFilter = "";
    empty.append(button);
    inbox.replaceChildren(empty);
    return;
  }

  const { tomorrow, later } = getBounds(now);
  const groups = [
    { key: "today", name: "今天", items: [] },
    { key: "week", name: "7 天内", items: [] },
    { key: "later", name: "更晚", items: [] },
    { key: "unconfirmed", name: "待确认", items: [] }
  ];

  for (const task of filtered) {
    const deadline = timestamp(task.due_at);
    if (!Number.isFinite(deadline)) groups[3].items.push(task);
    else if (deadline < tomorrow) groups[0].items.push(task);
    else if (deadline < later) groups[1].items.push(task);
    else groups[2].items.push(task);
  }

  const fragment = document.createDocumentFragment();
  let visibleCardsSoFar = 0;

  for (const group of groups) {
    const { key, name, items } = group;
    if (!items.length) continue;
    items.sort((a, b) => (timestamp(a.due_at) || 0) - (timestamp(b.due_at) || 0));

    const section = element("section", "", "task-group group-" + key);

    if (key === "unconfirmed" && currentFilter !== "unconfirmed") {
      const heading = element("h2", "", "group-heading collapsible");
      const toggle = element("button", "", "group-toggle");
      toggle.type = "button";
      toggle.dataset.toggleGroup = "unconfirmed";
      toggle.setAttribute("aria-expanded", String(unconfirmedExpanded));
      toggle.setAttribute("aria-controls", "group-unconfirmed-list");
      toggle.append(
        element("span", "▸", "chevron"),
        element("span", `${name} · ${items.length} 条`, "group-title"),
        element("span", unconfirmedExpanded ? "收起" : "点击展开", "toggle-hint")
      );
      heading.append(toggle);
      section.append(heading);

      const list = element("div", "", "card-list");
      list.id = "group-unconfirmed-list";
      list.hidden = !unconfirmedExpanded;
      for (const task of items) list.append(makeCard(task, now));
      section.append(list);
    } else {
      const titleText = key === "unconfirmed" ? `${name} · ${items.length} 条` : `${name} · ${items.length}`;
      section.append(element("h2", titleText, "group-heading"));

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
    }

    fragment.append(section);
  }

  inbox.replaceChildren(fragment);
}

async function request(url, body) {
  const options = { signal: AbortSignal.timeout(5000), cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response;
}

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
  sourceEl.textContent = demo ? "样例数据" : valid ? "实时同步" : "本地导入";
  const update = () => { timeEl.textContent = valid ? "最后同步 " + relativeTime(latest) : "未同步"; };
  update();
  if (valid) statusTimer = setInterval(update, 60000);
  timeEl.hidden = false;
}

function relativeTime(time) {
  const now = new Date();
  const minutes = Math.max(0, Math.floor((now - time) / 60000));
  const days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(time).setHours(0, 0, 0, 0)) / day);
  if (days === 1) return "昨天";
  if (days > 1) return days + " 天前";
  if (!minutes) return "刚刚";
  return minutes < 60 ? minutes + " 分钟前" : Math.floor(minutes / 60) + " 小时前";
}

const syncButton = document.querySelector("#sync-button");
const banner = document.querySelector("#sync-banner");
const syncMessage = document.querySelector("#sync-message");
const elapsed = document.querySelector("#elapsed");
syncButton.addEventListener("click", async () => {
  if (syncButton.disabled) return;
  syncButton.disabled = true;
  syncButton.textContent = "同步中…";
  banner.hidden = false;
  banner.classList.remove("error");
  syncMessage.textContent = "正在同步学习通，约 2 分钟";
  const start = performance.now();
  const tick = () => { elapsed.textContent = "已等待 " + Math.floor((performance.now() - start) / 1000) + "s"; };
  tick();
  const timer = setInterval(tick, 1000);
  let synced;
  try {
    const response = await fetch(api + "/api/sync/chaoxing", { method: "POST", signal: AbortSignal.timeout(240000) });
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      const detail = body?.detail;
      throw new Error(detail ? Array.from(typeof detail === "string" ? detail : JSON.stringify(detail)).slice(0, 120).join("") : "HTTP " + response.status);
    }
    const result = await response.json();
    if (!Number.isInteger(result?.synced) || result.synced < 0) throw new Error("服务返回的同步条数异常");
    synced = result.synced;
    syncMessage.textContent = "已同步 " + synced + " 条";
    allTasks = await taskList(await request(api + "/api/tasks"));
    renderTasks(allTasks);
    showStatus(allTasks, false);
  } catch (error) {
    banner.classList.add("error");
    const reason = error instanceof TypeError ? "无法连接本机服务" : error.name === "TimeoutError" ? "请求超时" : error.message;
    syncMessage.textContent = (synced === undefined ? "同步失败" : "已同步 " + synced + " 条，列表刷新失败") + "：" + reason;
  } finally {
    clearInterval(timer);
    elapsed.textContent = "";
    syncButton.disabled = false;
    syncButton.textContent = "同步";
  }
});

async function loadTasks() {
  inbox.setAttribute("aria-busy", "true");
  inbox.replaceChildren(statePanel("正在读取事务", "正在整理收件箱…", "loading"));
  let tasks;
  let demo = false;
  try {
    tasks = await taskList(await request(api + "/api/tasks"));
  } catch {
    demo = true;
    tasks = await loadSamples();
  } finally {
    inbox.setAttribute("aria-busy", "false");
  }
  allTasks = tasks;
  renderTasks(allTasks);
  showStatus(allTasks, demo);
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

filterBar.addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter]");
  if (!button) return;
  const next = button.dataset.filter;
  if (next === currentFilter && !(next === "all" && !showDone)) return;
  currentFilter = next;
  if (next === "all") {
    showDone = true;
  } else if (next === "unsubmitted") {
    showDone = false;
  }
  renderTasks(allTasks);
});

toggleDone.addEventListener("change", () => {
  showDone = toggleDone.checked;
  if (showDone && currentFilter === "unsubmitted") {
    currentFilter = "all";
  }
  renderTasks(allTasks);
});

inbox.addEventListener("click", (event) => {
  const openBtn = event.target.closest("[data-open-url]");
  if (openBtn && !openBtn.disabled) {
    window.open(openBtn.dataset.openUrl, "_blank", "noopener,noreferrer");
    return;
  }

  const groupBtn = event.target.closest("[data-toggle-group='unconfirmed']");
  if (groupBtn) {
    unconfirmedExpanded = !unconfirmedExpanded;
    groupBtn.setAttribute("aria-expanded", String(unconfirmedExpanded));
    const list = document.querySelector("#group-unconfirmed-list");
    if (list) list.hidden = !unconfirmedExpanded;
    const hint = groupBtn.querySelector(".toggle-hint");
    if (hint) hint.textContent = unconfirmedExpanded ? "收起" : "点击展开";
    return;
  }

  const laterBtn = event.target.closest("[data-toggle-later]");
  if (laterBtn) {
    laterExpanded = laterBtn.dataset.toggleLater === "expand";
    renderTasks(allTasks);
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
}

function setMessage(value) {
  message.textContent = value;
  message.hidden = !value;
}

function clearDraft() {
  draft = null;
  draftForm.hidden = true;
  preview.replaceChildren();
}

document.addEventListener("click", (event) => {
  if (!event.target.closest("[data-import]") || dialog.open) return;
  importSession++;
  pasteText.readOnly = false;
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
  pasteText.readOnly = true;
  setMessage("正在解析…");
  try {
    const response = await request(api + "/api/import/paste", { text });
    const result = await response.json();
    if (session !== importSession || !dialog.open) return;
    if (!result?.draft || typeof result.draft !== "object" || Array.isArray(result.draft)) {
      throw new Error("Missing draft");
    }
    draft = result.draft;
    preview.append(makeCard(draft, Date.now(), true));
    draftForm.hidden = false;
    setMessage("");
    document.querySelector("#draft-title").focus();
  } catch (error) {
    if (session !== importSession || !dialog.open) return;
    let reason = "服务返回的草稿格式异常，请重新解析。";
    if (error.name === "TimeoutError") reason = "解析超时，请稍后重试。";
    else if (error instanceof TypeError) reason = "无法连接解析服务，请确认本机 8788 服务已启动。";
    else if (error.message.startsWith("HTTP ")) reason = "解析服务返回 " + error.message + "，请检查内容后重试。";
    setMessage(reason);
  } finally {
    if (session === importSession) {
      pasteText.readOnly = false;
      setBusy(false);
    }
  }
});

draftForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy || !draft) return;
  const title = document.querySelector("#draft-title").value.trim();
  const date = document.querySelector("#draft-date").value;
  if (!title) {
    setMessage("请填写标题。");
    return;
  }
  const due = date ? timestamp(date) : NaN;
  if (date && !Number.isFinite(due)) {
    setMessage("请选择有效的截止时间。");
    return;
  }

  const due_at = date === localDateInput(draft.due_at) && date
    ? draft.due_at
    : Number.isFinite(due) ? new Date(due).toISOString() : null;
  const session = importSession;
  setBusy(true);
  pasteText.readOnly = true;
  setMessage("正在添加…");
  try {
    await request(api + "/api/tasks", { ...draft, title, due_at });
    if (session === importSession) dialog.close();
    await loadTasks().catch(showLoadFailure);
  } catch {
    if (session === importSession) setMessage("添加失败，请确认服务已启动后重试。");
  } finally {
    if (session === importSession) {
      pasteText.readOnly = false;
      setBusy(false);
    }
  }
});

loadTasks().catch(showLoadFailure);
