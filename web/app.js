"use strict";

const api = "http://127.0.0.1:8788";
const inbox = document.querySelector("#inbox");
const dialog = document.querySelector("#import-dialog");
const parseForm = document.querySelector("#parse-form");
const draftForm = document.querySelector("#draft-form");
const pasteText = document.querySelector("#paste-text");
const preview = document.querySelector("#draft-preview");
const message = document.querySelector("#import-message");
const types = { homework: "作业", exam: "考试", course: "课程", notice: "通知" };
const sources = { xuexitong: "学习通", chaoxing: "学习通", "学习通": "学习通", jw: "教务", jiaowu: "教务", jwxt: "教务", "教务": "教务", manual: "手动", "手动": "手动" };
const actions = { detail: "打开详情", course: "打开课程", notice: "查看通知", none: "无入口" };
const hour = 3_600_000;
const day = 24 * hour;
const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" });
let draft = null;
let busy = false;

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function timestamp(value) {
  return value ? new Date(value).getTime() : NaN;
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
    body.append(element("h3", task.title || "未命名事务"));
  }

  if (task.course) body.append(element("p", task.course));
  const meta = element("div", "", "card-meta");
  const deadline = timestamp(task.due_at);
  if (!editing) meta.append(element("p", countdown(deadline, now), deadline < now ? "overdue" : ""));
  const source = Object.hasOwn(sources, task.source) ? sources[task.source] : task.source;
  meta.append(element("span", source || "手动", "badge"));
  body.append(meta);

  if (!editing) {
    const kind = Object.hasOwn(actions, task.url_kind) ? task.url_kind : "none";
    const url = httpUrl(task.url);
    const button = element("button", actions[kind]);
    button.type = "button";
    button.disabled = task.source_state === "needs_reauth" || kind === "none" || !url;
    button.addEventListener("click", () => window.open(url, "_blank", "noopener,noreferrer"));
    card.append(button);
  }

  if (task.source_state === "needs_reauth") {
    card.append(element("p", "登录已失效，需重新授权", "warning"));
  } else if (task.source_state === "stale") {
    card.append(element("p", "数据可能已过期", "stale"));
  }
  return card;
}

function renderTasks(tasks) {
  inbox.replaceChildren();
  if (!tasks.length) {
    const empty = element("div", "", "empty");
    const button = element("button", "手动导入");
    button.type = "button";
    button.dataset.import = "";
    empty.append(element("p", "今天没有待办"), button);
    inbox.append(empty);
    return;
  }

  const now = Date.now();
  const tomorrow = new Date(now);
  tomorrow.setHours(24, 0, 0, 0);
  const later = new Date(tomorrow);
  later.setDate(later.getDate() + 7);
  const groups = [
    { name: "今天", items: [] },
    { name: "7 天内", items: [] },
    { name: "更晚", items: [] },
    { name: "待确认", items: [] }
  ];
  for (const task of tasks) {
    const deadline = timestamp(task.due_at);
    if (!Number.isFinite(deadline)) groups[3].items.push(task);
    else if (deadline < tomorrow) groups[0].items.push(task);
    else if (deadline < later) groups[1].items.push(task);
    else groups[2].items.push(task);
  }
  for (const { name, items } of groups) {
    if (!items.length) continue;
    items.sort((a, b) => (timestamp(a.due_at) || 0) - (timestamp(b.due_at) || 0));
    const section = element("section");
    section.append(element("h2", name));
    for (const task of items) section.append(makeCard(task, now));
    inbox.append(section);
  }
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
  const manual = tasks.length > 0 && tasks.every((task) => task.source_state === "manual" || task.source === "manual");
  document.querySelector("#data-source").textContent = demo ? "样例数据" : manual ? "手动导入" : "实时同步";
  const synced = tasks.map((task) => timestamp(task.last_synced_at)).filter(Number.isFinite);
  const latest = synced.reduce((max, time) => Math.max(max, time), -Infinity);
  document.querySelector("#sync-time").textContent = "最后同步 " + (Number.isFinite(latest) ? dateFormat.format(latest) : "暂无记录");
}

async function loadTasks() {
  inbox.setAttribute("aria-busy", "true");
  inbox.replaceChildren(element("p", "加载中…"));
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
  renderTasks(tasks);
  showStatus(tasks, demo);
}

function showLoadFailure() {
  inbox.replaceChildren(element("p", "暂时无法读取事务，请刷新页面重试。"));
  document.querySelector("#data-source").textContent = "读取失败";
  document.querySelector("#sync-time").textContent = "";
}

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
  parseForm.reset();
  clearDraft();
  setMessage("");
  dialog.showModal();
  pasteText.focus();
});
document.querySelector("#close-import").addEventListener("click", () => {
  if (!busy) dialog.close();
});
dialog.addEventListener("cancel", (event) => {
  if (busy) event.preventDefault();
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
  setBusy(true);
  pasteText.readOnly = true;
  setMessage("正在解析…");
  try {
    const response = await request(api + "/api/import/paste", { text });
    const result = await response.json();
    if (!result?.draft || typeof result.draft !== "object" || Array.isArray(result.draft)) {
      throw new Error("Missing draft");
    }
    draft = result.draft;
    preview.append(makeCard(draft, Date.now(), true));
    draftForm.hidden = false;
    setMessage("");
    document.querySelector("#draft-title").focus();
  } catch {
    setMessage("没能解析这段内容。请确认服务已启动，再检查粘贴内容后重试。");
  } finally {
    pasteText.readOnly = false;
    setBusy(false);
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
  setBusy(true);
  pasteText.readOnly = true;
  setMessage("正在添加…");
  try {
    await request(api + "/api/tasks", { ...draft, title, due_at });
    dialog.close();
    await loadTasks().catch(showLoadFailure);
  } catch {
    setMessage("添加失败，请确认服务已启动后重试。");
  } finally {
    pasteText.readOnly = false;
    setBusy(false);
  }
});

loadTasks().catch(showLoadFailure);
