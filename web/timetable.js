"use strict";

const timetable = (() => {
  const $ = (selector) => document.querySelector(selector);
  const url = api + "/api/timetable";
  const calendarUrl = api + "/api/calendar";
  const termUrl = api + "/api/term";
  const view = $("#tt-view");
  const compact = matchMedia("(max-width: 760px)");
  const days = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
  const storageKey = "study-inbox:term";
  const defaults = ["08:00", "08:55", "09:55", "10:50", "11:45", "13:30",
    "14:25", "15:20", "16:15", "18:30", "19:25", "20:20"];
  const weekPicker = $("#tt-week");
  const maxWeek = 53;
  const pad = (n) => String(n).padStart(2, "0");
  const dayOfWeek = (date) => date.getDay() || 7;
  const dateKey = (date) => [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join("-");
  const localDate = (iso) => new Date(iso + "T00:00:00");
  const minutes = (time) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3));
  const timeText = (value) => pad(Math.floor(value / 60)) + ":" + pad(value % 60);

  function shiftDate(date, delta) {
    const result = new Date(date);
    result.setDate(date.getDate() + delta);
    return result;
  }

  function termDefaults() {
    // 未设置时取最近的三月或九月第一个周一，导入和学期设置均可校准。
    const now = new Date();
    let first = new Date(now.getFullYear(), now.getMonth() >= 8 ? 8 : 2, 1);
    first = shiftDate(first, (8 - dayOfWeek(first)) % 7);
    if (first > now) {
      first = new Date(first.getFullYear(), first.getMonth() - 6, 1);
      first = shiftDate(first, (8 - dayOfWeek(first)) % 7);
    }
    return { start: dateKey(first), times: defaults, duration: 45 };
  }

  function mondayOf(iso) {
    const d = localDate(iso);
    return dateKey(shiftDate(d, -(dayOfWeek(d) - 1)));
  }

  function isValidIsoDate(iso) {
    if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return false;
    const d = localDate(iso);
    return !Number.isNaN(d.getTime()) && dateKey(d) === iso;
  }

  function isValidMonday(iso) {
    return isValidIsoDate(iso) && dayOfWeek(localDate(iso)) === 1;
  }

  function isValidTimeStr(value) {
    return typeof value === "string" && /^([01]\d|2[0-3]):[0-5]\d$/.test(value);
  }

  function isValidWeeks(value) {
    return Number.isInteger(value) && value >= 1 && value <= maxWeek;
  }

  function isValidDuration(value) {
    return Number.isInteger(value) && value >= 1 && value <= 180;
  }

  function validateTimesAndDuration(times, duration) {
    if (!isValidDuration(duration)) return false;
    if (!Array.isArray(times) || times.length !== 12 || !times.every(isValidTimeStr)) return false;
    return times.every((time, i) => minutes(time) + duration <= (i < 11 ? minutes(times[i + 1]) : 1440));
  }

  function normalizeTermRecord(saved, { strict = false } = {}) {
    if (!saved || typeof saved !== "object" || Array.isArray(saved)) return null;
    if (saved.manual === false) {
      const validSchedule = validateTimesAndDuration(saved.times, saved.duration);
      if (strict && !validSchedule) return null;
      return {
        manual: false,
        start: null,
        weeks: null,
        times: validSchedule ? [...saved.times] : [...defaults],
        duration: validSchedule ? saved.duration : 45
      };
    }
    if (strict && saved.manual !== true) return null;
    if (!isValidMonday(saved.start) || !validateTimesAndDuration(saved.times, saved.duration)) return null;
    let weeks = null;
    if (saved.weeks != null && saved.weeks !== "") {
      if (!isValidWeeks(saved.weeks)) {
        if (strict) return null;
      } else {
        weeks = saved.weeks;
      }
    }
    return {
      manual: true,
      start: saved.start,
      weeks,
      times: [...saved.times],
      duration: saved.duration
    };
  }

  function isUnsupportedTermStatus(status) {
    return status === 404 || status === 405 || status === 501;
  }

  function toTermPayload(record) {
    return record.manual
      ? { manual: true, start: record.start, weeks: record.weeks ?? null, times: [...record.times], duration: record.duration }
      : { manual: false, start: null, weeks: null, times: [...record.times], duration: record.duration };
  }

  function parseServerCalendar(data) {
    if (!data || typeof data !== "object" || !isValidIsoDate(data.start)) return null;
    const weeks = isValidWeeks(data.weeks) ? data.weeks : null;
    return {
      start: mondayOf(data.start),
      end: typeof data.end === "string" ? data.end : null,
      weeks,
      current_week: Number.isInteger(data.current_week) ? data.current_week : null
    };
  }

  function loadStoredTerm() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey));
      return normalizeTermRecord(saved, { strict: false });
    } catch { /* 浏览器可能禁用了本地存储 */ }
    return null;
  }

  function writeLocalTermCache(record, { notifyOnError = false } = {}) {
    const compactRecord = record.manual
      ? { manual: true, start: record.start, weeks: record.weeks || null, times: record.times, duration: record.duration }
      : { manual: false, times: record.times, duration: record.duration };
    try {
      localStorage.setItem(storageKey, JSON.stringify(compactRecord));
    } catch {
      if (notifyOnError) showToast("浏览器未允许保存设置，本次使用期间仍会生效。");
    }
  }

  let serverCalendar = null;
  let calendarLoaded = false;
  let termApiSupported = true;
  let termMigrationAttempted = false;
  let storedTerm = loadStoredTerm();
  let term = resolveTerm();
  let week, selectedDay, entries;
  let requestId = 0;
  let lastClock = "";
  let editMode = false;
  let dragState = null;
  let entryBusy = false;

  function isManualTerm() {
    return Boolean(storedTerm && storedTerm.manual);
  }

  function resolveTerm() {
    const base = termDefaults();
    const times = storedTerm?.times || base.times;
    const duration = storedTerm?.duration || base.duration;
    if (isManualTerm()) {
      return {
        start: storedTerm.start,
        weeks: storedTerm.weeks || serverCalendar?.weeks || null,
        times,
        duration
      };
    }
    if (serverCalendar?.start) {
      return {
        start: serverCalendar.start,
        weeks: serverCalendar.weeks || null,
        times,
        duration
      };
    }
    return { start: base.start, weeks: null, times, duration };
  }

  async function saveTerm(next, { manual = true } = {}) {
    const candidate = manual
      ? { manual: true, start: next.start, weeks: next.weeks ?? null, times: next.times, duration: next.duration }
      : { manual: false, start: null, weeks: null, times: next.times, duration: next.duration };
    const normalized = normalizeTermRecord(candidate, { strict: true });
    if (!normalized) {
      return { ok: false, error: "学期设置参数无效，请检查后重试。" };
    }
    if (!termApiSupported) {
      storedTerm = normalized;
      term = resolveTerm();
      writeLocalTermCache(storedTerm, { notifyOnError: true });
      return { ok: true, localOnly: true };
    }
    try {
      const response = await fetch(termUrl, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(toTermPayload(normalized)),
        keepalive: true,
        signal: AbortSignal.timeout(10000),
      });
      if (isUnsupportedTermStatus(response.status)) {
        termApiSupported = false;
        storedTerm = normalized;
        term = resolveTerm();
        writeLocalTermCache(storedTerm, { notifyOnError: true });
        return { ok: true, localOnly: true };
      }
      if (!response.ok) {
        const result = await response.json().catch(() => null);
        const detail = typeof result?.detail === "string"
          ? result.detail
          : (typeof result?.detail?.message === "string" ? result.detail.message : "");
        return { ok: false, error: detail || "学期设置保存失败，请稍后重试。" };
      }
      const saved = await response.json().catch(() => null);
      const parsed = normalizeTermRecord(saved, { strict: true }) || normalized;
      if (saved?.calendar && typeof saved.calendar === "object") {
        serverCalendar = parseServerCalendar(saved.calendar);
      }
      termApiSupported = true;
      termMigrationAttempted = true;
      storedTerm = parsed;
      term = resolveTerm();
      writeLocalTermCache(storedTerm);
      return { ok: true, localOnly: false };
    } catch {
      return { ok: false, error: "无法连接本地服务，学期设置未保存，请稍后重试。" };
    }
  }

  function currentWeek(date) {
    if (!isManualTerm() && serverCalendar && Number.isInteger(serverCalendar.current_week)) {
      return serverCalendar.current_week;
    }
    return 1 + Math.floor(Math.round((localDate(dateKey(date)) - localDate(term.start)) / day) / 7);
  }
  const endTime = (period) => timeText(minutes(term.times[period - 1]) + term.duration);
  const periodText = (row) => "第 " + row.start + (row.end === row.start ? "" : "–" + row.end) + " 节";

  function currentPeriod(date) {
    const now = date.getHours() * 60 + date.getMinutes();
    return term.times.findIndex(t => minutes(t) <= now && now < minutes(t) + term.duration) + 1;
  }

  function weekLimit() {
    const classMax = Math.max(0, ...classWeeks());
    return Math.min(maxWeek, Math.max(term.weeks || maxWeek, classMax, 1));
  }

  function goToday() {
    const now = new Date();
    selectedDay = dayOfWeek(now);
    const limit = term.weeks || maxWeek;
    week = Math.min(limit, Math.max(1, currentWeek(now)));
  }

  function syncWeekPicker(limit) {
    const target = Math.min(maxWeek, Math.max(1, limit));
    if (weekPicker.options.length === target) return;
    weekPicker.replaceChildren();
    for (let i = 1; i <= target; i++) weekPicker.add(new Option("第 " + i + " 周", i));
  }

  async function fetchCalendar() {
    try {
      const data = await (await request(calendarUrl)).json();
      serverCalendar = parseServerCalendar(data);
    } catch {
      // 无校历数据时静默回退到现有手动/默认逻辑
    }
    term = resolveTerm();
  }

  async function fetchTerm() {
    if (!termApiSupported) return;
    try {
      const response = await fetch(termUrl, { signal: AbortSignal.timeout(5000), cache: "no-store" });
      if (isUnsupportedTermStatus(response.status)) {
        termApiSupported = false;
        storedTerm = loadStoredTerm();
        term = resolveTerm();
        return;
      }
      if (!response.ok) return;
      termApiSupported = true;
      const termDemo = response.headers.get("X-Study-Inbox-Demo") === "1";
      const data = await response.json().catch(() => null);
      if (!data || typeof data !== "object") return;
      if (data.configured === true) {
        const normalized = normalizeTermRecord(data, { strict: true });
        if (normalized) {
          storedTerm = normalized;
          writeLocalTermCache(storedTerm);
          termMigrationAttempted = true;
        }
      } else if (data.configured === false) {
        const canAutoMigrate = !isRemoteViewer && !isFilePreview && !demoMode && !serverDemo && !termDemo;
        if (canAutoMigrate && !termMigrationAttempted) {
          termMigrationAttempted = true;
          const localTerm = loadStoredTerm();
          if (localTerm) {
            try {
              const putResp = await fetch(termUrl, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(toTermPayload(localTerm)),
                signal: AbortSignal.timeout(5000),
              });
              if (isUnsupportedTermStatus(putResp.status)) {
                termApiSupported = false;
              } else if (putResp.ok) {
                const saved = await putResp.json().catch(() => null);
                const parsed = normalizeTermRecord(saved, { strict: true });
                if (parsed) {
                  storedTerm = parsed;
                  writeLocalTermCache(storedTerm);
                }
              }
            } catch {
              // 静默迁移失败时保留本地缓存，不报错。
            }
          }
        }
      }
    } catch {
      // 服务端暂不可用时保留本地缓存，页面不报错。
    }
    term = resolveTerm();
  }

  function icon(name) {
    const svg = symbolIcon("icon-" + name);
    svg.classList.add("nav-icon");
    return svg;
  }

  function empty(title, detail, text, onClick) {
    const panel = statePanel(title, detail, "empty tt-empty");
    panel.prepend(icon("timetable"));
    const button = element("button", text || "导入课表", "primary");
    button.type = "button";
    button.onclick = onClick || showImport;
    panel.append(button);
    return panel;
  }

  function classWeeks() {
    const weeks = new Set();
    for (const entry of entries || []) {
      for (const session of [entry, ...(entry.alternates || [])]) {
        for (const n of session.week_numbers || []) {
          if (n >= 1 && n <= maxWeek) weeks.add(n);
        }
      }
    }
    return [...weeks].sort((a, b) => a - b);
  }

  function nearestClassWeek(from) {
    const weeks = classWeeks();
    if (!weeks.length) return null;
    return weeks.reduce((best, n) => Math.abs(n - from) < Math.abs(best - from) ? n : best);
  }

  const detail = $("#tt-detail");
  const editor = $("#tt-editor");
  const entryForm = $("#tt-entry-form");
  const fields = entryForm.elements;
  const sources = { manual: "人工", jw: "教务", import: "导入" };
  let editingId = null;

  function showDetail(row) {
    const title = element("div", "", "tt-detail-title");
    addCourseTile(title, row.name);
    const heading = element("h3", row.name);
    heading.id = "tt-course";
    title.append(heading);
    const list = element("dl");
    const time = term.times[row.start - 1] + " – " + endTime(row.end);
    for (const [key, value] of [
      ["课程代码", row.kch], ["学分", row.credit], ["教师", row.teacher], ["教室", row.room],
      ["周次", row.weeks], ["节次", days[row.day - 1] + " · " + periodText(row)],
      ["时间", time], ["来源", sources[row.source] || row.source]
    ]) list.append(element("dt", key), element("dd", value || "未注明"));
    $("#tt-detail-content").replaceChildren(title, list);
    detail.querySelector(".tt-detail-actions").hidden = !Number.isSafeInteger(row.id);
    setError(detail);
    $("#tt-edit").onclick = () => {
      detail.close();
      showEditor(row);
    };
    $("#tt-delete").onclick = () => {
      const note = row.source === "manual" ? "" : "重新同步或导入时会跳过这条记录。";
      if (confirm("删除「" + row.name + "」" + days[row.day - 1] + periodText(row) + "（" + row.weeks + "）？" + note)) {
        changeEntry(detail, "DELETE", row.id);
      }
    };
    detail.showModal();
  }

  days.forEach((name, i) => fields.day.add(new Option(name, i + 1)));
  for (let i = 1; i <= defaults.length; i++) {
    for (const select of [fields.start, fields.end]) select.add(new Option("第 " + i + " 节", i));
  }
  fields.start.onchange = () => {
    if (Number(fields.end.value) < Number(fields.start.value)) fields.end.value = fields.start.value;
  };

  function showEditor(row) {
    editingId = row?.id ?? null;
    $("#tt-editor-title").textContent = row ? "编辑课程" : "添加课程";
    entryForm.reset();
    const values = row || { day: selectedDay || dayOfWeek(new Date()), start: 1, end: 2 };
    for (const input of fields) {
      if (input.name && input.name in values) input.value = values[input.name] ?? "";
    }
    const note = $("#tt-edit-note");
    note.hidden = !row || row.source === "manual";
    note.textContent = row?.source === "import"
      ? "再次导入课表会覆盖本次修改。" : "下次教务同步会覆盖本次修改。";
    setError(entryForm);
    editor.showModal();
  }

  $("#tt-add").onclick = () => showEditor();
  $("#tt-edit-mode").onclick = () => {
    editMode = !editMode;
    render();
    if (editMode) {
      showToast(
        compact.matches
          ? "编辑模式：手机端点「复制」新增课程；拖动和拉伸在电脑端可用。"
          : "编辑模式：拖动课程移动，拖底部把手改时长（每节 " + term.duration + " 分钟），点「复制」新增同款",
        { duration: 4000 }
      );
    }
  };
  entryForm.onsubmit = (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(entryForm));
    for (const key of ["day", "start", "end"]) data[key] = Number(data[key]);
    if (!data.name.trim()) return setError(entryForm, "请填写课程名。");
    if (data.end < data.start) return setError(entryForm, "结束节不能早于起始节。");
    changeEntry(editor, editingId === null ? "POST" : "PATCH", editingId, data);
  };

  async function changeEntry(dialog, method, id, data) {
    if (dialog.hasAttribute("aria-busy")) return;
    const controls = dialog.querySelectorAll("input, select, button");
    setError(dialog);
    dialog.setAttribute("aria-busy", "true");
    dialog.oncancel = event => event.preventDefault();
    for (const control of controls) control.disabled = true;
    try {
      const options = { method, signal: AbortSignal.timeout(10000) };
      if (data) {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify(data);
      }
      const response = await fetch(method === "POST" ? url : url + "/" + id, options);
      if (!response.ok) {
        const result = await response.json().catch(() => null);
        setError(dialog, typeof result?.detail === "string" ? result.detail : "操作失败，请稍后重试。");
        return;
      }
      if (data) selectedDay = data.day;
      await open({ afterChange: true });
      dialog.close();
      const message = { POST: "已添加课程", PATCH: "已更新课程", DELETE: "已删除课程" };
      showToast(message[method], { type: "success" });
    } catch {
      setError(dialog, "未收到操作结果，请重新读取课表后确认。");
    } finally {
      dialog.removeAttribute("aria-busy");
      dialog.oncancel = null;
      for (const control of controls) control.disabled = false;
    }
  }

  function periodAtY(day, clientY) {
    const column = view.querySelector('.tt-column[data-day="' + day + '"]');
    if (!column) return null;
    const slots = column.querySelectorAll(".tt-slot");
    if (slots.length < 2) return null;
    const first = slots[0].getBoundingClientRect();
    const second = slots[1].getBoundingClientRect();
    const height = second.top - first.top;
    if (!(height > 0)) return null;
    const index = Math.floor((clientY - first.top) / height) + 1;
    return Math.max(1, Math.min(12, index));
  }

  async function commitEntry(method, id, data, message) {
    try {
      const response = await fetch(method === "POST" ? url : url + "/" + id, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => null);
        showToast(typeof result?.detail === "string" ? result.detail : "课表更新失败，请稍后重试。", { type: "error" });
        return false;
      }
      await open({ afterChange: true });
      if (message) showToast(message, { type: "success" });
      return true;
    } catch {
      showToast("课表更新失败，请检查本机服务后重试。", { type: "error" });
      return false;
    }
  }

  async function duplicateCourse(row) {
    if (entryBusy || !Number.isSafeInteger(row.id)) return;
    entryBusy = true;
    const day = row.day === 7 ? 1 : row.day + 1;
    try {
      const payload = {
        day, start: row.start, end: row.end, name: row.name,
        weeks: row.weeks, room: row.room || "", teacher: row.teacher || "",
      };
      if (row.kch) payload.kch = row.kch;
      if (row.credit) payload.credit = row.credit;
      await commitEntry("POST", null, payload, "已复制到" + days[day - 1] + "，可拖动调整");
    } finally {
      entryBusy = false;
    }
  }

  function startCourseDrag(event, row, button) {
    if (!editMode || compact.matches || entryBusy || !Number.isSafeInteger(row.id)) {
      event.preventDefault();
      return;
    }
    const pointed = periodAtY(row.day, event.clientY);
    dragState = {
      id: row.id,
      day: row.day,
      start: row.start,
      end: row.end,
      grabOffset: pointed === null ? 0 : Math.max(0, Math.min(row.end - row.start, pointed - row.start)),
    };
    event.dataTransfer.effectAllowed = "move";
    try { event.dataTransfer.setData("text/plain", String(row.id)); } catch { /* ignore */ }
    button.classList.add("is-dragging");
    view.classList.add("tt-dragging");
  }

  function endCourseDrag(button) {
    dragState = null;
    view.classList.remove("tt-dragging");
    button.classList.remove("is-dragging");
    for (const target of view.querySelectorAll(".tt-drop-target")) target.classList.remove("tt-drop-target");
  }

  function columnDragOver(event) {
    if (!editMode || !dragState || compact.matches) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    event.currentTarget.classList.add("tt-drop-target");
  }

  function columnDragLeave(event) {
    const column = event.currentTarget;
    if (!event.relatedTarget || !column.contains(event.relatedTarget)) {
      column.classList.remove("tt-drop-target");
    }
  }

  async function columnDrop(event) {
    if (!editMode || !dragState || compact.matches) return;
    event.preventDefault();
    const column = event.currentTarget;
    column.classList.remove("tt-drop-target");
    const state = dragState;
    dragState = null;
    view.classList.remove("tt-dragging");
    const day = Number(column.dataset.day);
    const pointed = periodAtY(day, event.clientY);
    if (!day || !pointed || entryBusy) return;
    const duration = state.end - state.start + 1;
    const start = Math.max(1, Math.min(13 - duration, pointed - state.grabOffset));
    if (day === state.day && start === state.start) return;
    entryBusy = true;
    try {
      await commitEntry("PATCH", state.id, { day, start, end: start + duration - 1 }, "已移动课程");
    } finally {
      entryBusy = false;
    }
  }

  function startResize(event, row, button) {
    if (!editMode || compact.matches || entryBusy || !Number.isSafeInteger(row.id)) return;
    event.preventDefault();
    event.stopPropagation();
    const column = button.closest(".tt-column");
    const slots = column ? column.querySelectorAll(".tt-slot") : [];
    if (slots.length < 2) return;
    const first = slots[0].getBoundingClientRect();
    const second = slots[1].getBoundingClientRect();
    const height = second.top - first.top;
    if (!(height > 0)) return;
    const startY = event.clientY;
    const originalEnd = row.end;
    let nextEnd = originalEnd;
    button.classList.add("is-resizing");
    const move = (moveEvent) => {
      const delta = Math.round((moveEvent.clientY - startY) / height);
      nextEnd = Math.max(row.start, Math.min(12, originalEnd + delta));
      button.style.gridRow = (row.start + 1) + " / span " + (nextEnd - row.start + 1);
    };
    const finish = async (endEvent) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      button.classList.remove("is-resizing");
      if (endEvent.type === "pointercancel") nextEnd = originalEnd;
      if (nextEnd === originalEnd) return;
      entryBusy = true;
      try {
        const ok = await commitEntry("PATCH", row.id, { end: nextEnd }, "已调整课时");
        if (!ok) render();
      } finally {
        entryBusy = false;
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
  }

  function courseButton(row, period) {
    const live = period >= row.start && period <= row.end;
    const button = element("button", "", "tt-course");
    button.type = "button";
    button.classList.toggle("is-live", live);
    button.classList.toggle("tt-single", row.start === row.end);
    button.setAttribute("aria-label", [row.name, days[row.day - 1], periodText(row),
      row.room, row.teacher, live ? "上课中" : ""].filter(Boolean).join("，"));
    button.onclick = () => showDetail(row);
    addCourseTile(button, row.name);
    const name = element("strong", row.name, "tt-name");
    const room = element("span", row.room || "地点待定", "tt-room");
    room.prepend(icon("place"));
    const teacher = element("span", row.teacher, "tt-teacher");
    if (compact.matches) {
      const body = element("span", "", "tt-course-body");
      body.append(name, room);
      if (row.teacher) body.append(teacher);
      button.append(body, element("span", live ? "上课中" : periodText(row), "tt-range"));
    } else {
      button.append(name, room);
      if (row.teacher) button.append(teacher);
      button.style.gridRow = (row.start + 1) + " / span " + (row.end - row.start + 1);
    }
    if (editMode && Number.isSafeInteger(row.id)) {
      const copy = element("span", "复制", "tt-copy-btn");
      copy.setAttribute("role", "button");
      copy.tabIndex = 0;
      copy.title = "复制这门课到后一天同一节次，可再拖动调整";
      copy.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        duplicateCourse(row);
      });
      copy.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        event.stopPropagation();
        duplicateCourse(row);
      });
      copy.addEventListener("pointerdown", (event) => event.stopPropagation());
      button.append(copy);
      if (!compact.matches) {
        button.draggable = true;
        button.classList.add("tt-editable");
        button.addEventListener("dragstart", (event) => startCourseDrag(event, row, button));
        button.addEventListener("dragend", () => endCourseDrag(button));
        const handle = element("span", "", "tt-resize-handle");
        handle.setAttribute("role", "button");
        handle.tabIndex = 0;
        handle.title = "上下拖动调整结束节次（每节 " + term.duration + " 分钟）";
        handle.setAttribute("aria-label", handle.title);
        handle.addEventListener("pointerdown", (event) => startResize(event, row, button));
        handle.addEventListener("click", (event) => { event.preventDefault(); event.stopPropagation(); });
        handle.addEventListener("keydown", (event) => {
          if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
          event.preventDefault();
          event.stopPropagation();
          const next = Math.max(row.start, Math.min(12, row.end + (event.key === "ArrowDown" ? 1 : -1)));
          if (next === row.end || entryBusy) return;
          entryBusy = true;
          commitEntry("PATCH", row.id, { end: next }, "已调整课时").finally(() => { entryBusy = false; });
        });
        button.append(handle);
      }
    }
    return button;
  }

  function dayLabel(date, isToday, hasClass) {
    const n = dayOfWeek(date);
    const label = element(compact.matches ? "button" : "div", "", "tt-dow");
    label.classList.toggle("is-today", isToday);
    if (isToday) label.setAttribute("aria-current", "date");
    label.append(element("span", days[n - 1]), element("strong", String(date.getDate())));
    if (compact.matches) {
      label.classList.toggle("has-class", hasClass);
      label.setAttribute("aria-pressed", String(n === selectedDay));
      label.onclick = () => {
        selectedDay = n;
        render();
        view.querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
      };
    }
    return label;
  }

  function agenda(rows, period) {
    const list = element("div", "", "tt-agenda");
    for (const row of rows) {
      const item = element("div", "", "tt-agenda-row");
      const times = element("span", "", "tt-agenda-time");
      times.append(element("strong", term.times[row.start - 1]), element("span", endTime(row.end)));
      if (period >= row.start && period <= row.end) times.append(element("b", "第" + period + "节"));
      item.append(times, courseButton(row, period));
      list.append(item);
    }
    if (!rows.length) {
      const nextDay = weekRows().map((row) => row.day).find((day) => day !== selectedDay);
      list.append(empty(
        days[selectedDay - 1] + "没有课",
        nextDay ? "这一天没有课。可以点上面的日期，或直接看有课的一天。" : "这一天没有课。点上面的日期看看别的天。",
        nextDay ? "查看有课的一天" : "换一天",
        nextDay
          ? () => {
            selectedDay = nextDay;
            render();
            view.querySelector(".tt-days [aria-pressed=true]")?.focus({ preventScroll: true });
          }
          : () => view.querySelector(".tt-days button")?.focus()
      ));
    }
    return list;
  }

  function dayColumn(heading, rows, today, period) {
    const col = element("div", "", "tt-column" + (today ? " tt-current" : ""));
    col.append(heading);
    term.times.forEach((time, i) => {
      const slot = element("div", "", "tt-slot");
      slot.style.gridRow = i + 2;
      if (i + 1 === period) slot.classList.add("is-now");
      if (!rows) slot.append(element("strong", String(i + 1)), element("span", time));
      col.append(slot);
    });
    // 同日重叠的课程分列，避免某个按钮被完全覆盖。
    const lanes = [];
    for (const row of rows || []) {
      const button = courseButton(row, today ? period : 0);
      const free = lanes.findIndex(end => end < row.start);
      const lane = free === -1 ? lanes.length : free;
      lanes[lane] = row.end;
      button.style.gridColumn = rows.some(r => r !== row && r.start <= row.end && r.end >= row.start)
        ? String(lane + 1) : "1 / -1";
      col.append(button);
    }
    col.style.gridTemplateColumns = "repeat(" + (lanes.length || 1) + ", minmax(0, 1fr))";
    return col;
  }

  function weekRows() {
    const rows = [];
    for (const entry of entries) {
      if (entry.week_numbers.includes(week)) rows.push(entry);
      // 分周换教师时只操作当前排课，不能沿用第一段的 id。
      (entry.alternates || []).forEach((session, i) => {
        if (session.week_numbers.includes(week)) {
          rows.push({ ...entry, ...session, id: entry.alternate_ids?.[i] });
        }
      });
    }
    return rows;
  }

  function renderCalendarBadge(realWeek) {
    const badge = $("#tt-cal-badge");
    if (!badge) return;
    const total = term.weeks;
    const hasSource = Boolean(serverCalendar?.start || isManualTerm());
    if (!hasSource) {
      badge.hidden = true;
      return;
    }
    badge.hidden = false;
    badge.classList.remove("is-out", "is-manual");
    if (realWeek < 1) {
      badge.textContent = "未开学";
      badge.classList.add("is-out");
    } else if (total && realWeek > total) {
      badge.textContent = "学期已结束";
      badge.classList.add("is-out");
    } else {
      badge.textContent = "当前第 " + realWeek + " 周" + (total ? " / 共 " + total + " 周" : "");
      if (isManualTerm()) {
        badge.textContent += " · 手动";
        badge.classList.add("is-manual");
      }
    }
  }

  function render() {
    if (!entries || currentTab !== "timetable") return;
    const editButton = $("#tt-edit-mode");
    if (editButton) {
      editButton.classList.toggle("is-active", editMode);
      editButton.setAttribute("aria-pressed", String(editMode));
      const label = editButton.querySelector("span");
      if (label) label.textContent = editMode ? "完成编辑" : "编辑课表";
    }
    view.classList.toggle("tt-edit-mode", editMode);
    const now = new Date();
    const limit = weekLimit();
    syncWeekPicker(limit);
    week = Math.min(limit, Math.max(1, week || 1));
    const realWeek = currentWeek(now);
    const inTerm = realWeek >= 1 && (!term.weeks || realWeek <= term.weeks);
    const monday = shiftDate(localDate(term.start), (week - 1) * 7);
    const sunday = shiftDate(monday, 6);
    const isThisWeek = inTerm && week === realWeek;
    const period = isThisWeek ? currentPeriod(now) : 0;
    lastClock = dateKey(now) + currentPeriod(now);
    weekPicker.value = week;
    $("#tt-week-title").textContent = "第 " + week + " 周";
    $("#tt-prev").disabled = week <= 1;
    $("#tt-next").disabled = week >= limit;
    renderCalendarBadge(realWeek);
    $(".tt-toolbar").hidden = !entries.length;
    if (!entries.length) {
      view.replaceChildren(empty("还没有课表", "可以在右上角添加课程，也可以导入课表 PDF 或粘贴课程文本。"));
      return;
    }
    const rows = weekRows();
    const monthDay = (d) => (d.getMonth() + 1) + "月" + d.getDate() + "日";
    const summary = compact.matches ? (monday.getMonth() + 1) + "月" :
      monday.getFullYear() + "年" + monthDay(monday) + " – " + monthDay(sunday);
    $("#tt-summary").replaceChildren(element("span", summary), element("span", rows.length + " 堂课"));
    if (!rows.length) {
      const todayWeek = Math.min(limit, Math.max(1, realWeek));
      const backToToday = inTerm && !isThisWeek && classWeeks().includes(todayWeek);
      const target = backToToday ? todayWeek : nearestClassWeek(week);
      const canSwitch = target != null && target !== week;
      view.replaceChildren(empty(
        "第 " + week + " 周没有课",
        canSwitch
          ? (target === todayWeek
            ? "这周没有课。可以回到本周，或导入新的课表。"
            : "这周没有课。可以切到有课的一周，或导入新的课表。")
          : "这周没有课。可以换一周看看，或导入新的课表。",
        canSwitch ? (target === todayWeek ? "回到本周" : "切换到有课的周") : "导入课表",
        canSwitch ? () => { week = target; render(); } : showImport
      ));
      return;
    }
    const grid = element("div", "", compact.matches ? "tt-days" : "tt-grid");
    if (!compact.matches) grid.append(dayColumn(element("div", "节次", "tt-dow"), null, false, period));
    for (let d = 1; d <= 7; d++) {
      const today = isThisWeek && d === dayOfWeek(now);
      const daily = rows.filter(r => r.day === d);
      const label = dayLabel(shiftDate(monday, d - 1), today, daily.length > 0);
      if (compact.matches) {
        grid.append(label);
        continue;
      }
      const column = dayColumn(label, daily, today, period);
      column.dataset.day = String(d);
      column.addEventListener("dragover", columnDragOver);
      column.addEventListener("dragleave", columnDragLeave);
      column.addEventListener("drop", columnDrop);
      grid.append(column);
    }
    view.replaceChildren(grid);
    if (compact.matches) {
      view.append(agenda(rows.filter(r => r.day === selectedDay), selectedDay === dayOfWeek(now) ? period : 0));
    }
  }

  async function open({ afterImport = false, promptImport = false, afterChange = false, fromSse = false, termChanged = false } = {}) {
    if (fromSse && dragState) return;
    const id = ++requestId;
    const firstLoad = !calendarLoaded;
    const prevStart = term.start;
    const prevWeeks = term.weeks;
    const prevManual = isManualTerm();
    if (!entries || afterImport) {
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(element("p", "正在读取课表…", "tt-loading"));
    }
    let data;
    try {
      const [ttResp] = await Promise.all([request(url), fetchCalendar(), fetchTerm()]);
      data = await ttResp.json();
      if (!Array.isArray(data)) throw new Error("课表格式异常");
    } catch {
      if (id !== requestId) return;
      if (entries && !afterImport && !afterChange) {
        render();
        if (!fromSse) showToast("课表刷新失败，保留上次读取的课程。", { type: "error" });
        return;
      }
      entries = null;
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(empty("暂时无法读取课表", "请确认本地服务已启动。", "重新读取", () => open()));
      return;
    }
    if (id !== requestId) return;
    term = resolveTerm();
    calendarLoaded = true;
    entries = data;
    const termShifted = prevStart !== term.start || prevWeeks !== term.weeks || prevManual !== isManualTerm();
    if (!week || afterImport || firstLoad || (fromSse && termChanged && termShifted)) goToday();
    if (afterImport && entries.length) {
      let rows = weekRows();
      if (!rows.length) {
        week = Math.min(...entries.flatMap(r => [r, ...(r.alternates || [])].map(s => s.week_numbers[0])));
        rows = weekRows();
      }
      if (compact.matches && !rows.some(r => r.day === selectedDay)) selectedDay = rows[0].day;
    }
    render();
    if (promptImport && currentTab === "timetable") showImport();
  }

  function refresh(options = {}) {
    return open({ ...options, fromSse: true });
  }

  function setError(form, text = "") {
    const message = form.querySelector(".tt-error");
    message.textContent = text;
    message.hidden = !text;
  }

  function validMonday(form, date) {
    if (isValidMonday(date)) return true;
    setError(form, "请选择第一周的周一，以便准确计算教学周。");
    return false;
  }

  const config = $("#tt-config");
  const configForm = $("#tt-config-form");
  const useCalendarBtn = $("#tt-use-calendar");

  async function withConfigBusy(fn) {
    if (config.hasAttribute("aria-busy")) return;
    const controls = config.querySelectorAll("input, select, button");
    setError(configForm);
    config.setAttribute("aria-busy", "true");
    config.oncancel = event => event.preventDefault();
    for (const control of controls) control.disabled = true;
    try {
      await fn();
    } finally {
      config.removeAttribute("aria-busy");
      config.oncancel = null;
      for (const control of controls) control.disabled = false;
    }
  }

  $("#tt-settings").onclick = () => {
    $("#tt-start-date").value = term.start;
    $("#tt-weeks").value = term.weeks || "";
    $("#tt-duration").value = term.duration;
    $("#tt-times").replaceChildren(...term.times.map((time, i) => {
      const label = element("label", "第 " + (i + 1) + " 节");
      const input = element("input");
      input.type = "time";
      input.value = time;
      input.required = true;
      label.append(input);
      return label;
    }));
    const note = $("#tt-config-note");
    if (serverCalendar?.start) {
      const calDesc = serverCalendar.start + " 起" + (serverCalendar.weeks ? "，共 " + serverCalendar.weeks + " 周" : "");
      note.textContent = isManualTerm()
        ? "当前使用手动学期设置。点「用校历」可恢复教务校历（" + calDesc + "）。"
        : "当前使用教务校历（" + calDesc + "）。修改保存后将改为手动设置。";
    } else {
      note.textContent = termApiSupported
        ? "用于定位本周和当前节次，设置保存在本地服务，电脑与手机共用。"
        : "用于定位本周和当前节次，设置保存在本浏览器。";
    }
    useCalendarBtn.hidden = !serverCalendar?.start;
    setError(configForm);
    config.showModal();
  };
  useCalendarBtn.onclick = async () => {
    if (!serverCalendar?.start || config.hasAttribute("aria-busy")) return;
    const durationRaw = $("#tt-duration").value.trim();
    const duration = durationRaw ? Number(durationRaw) : term.duration;
    if (!isValidDuration(duration)) {
      setError(configForm, "每节时长应在 1 到 180 分钟之间。");
      return;
    }
    const times = Array.from(document.querySelectorAll("#tt-times input"), el => el.value);
    if (times.length !== 12 || !times.every(isValidTimeStr)) {
      setError(configForm, "请完整填写 12 节上课时间（HH:MM）。");
      return;
    }
    if (!validateTimesAndDuration(times, duration)) {
      setError(configForm, "请按先后顺序设置时间，确保各节课没有重叠且在当天结束。");
      return;
    }
    await withConfigBusy(async () => {
      const result = await saveTerm({ times, duration }, { manual: false });
      if (!result.ok) {
        setError(configForm, result.error);
        return;
      }
      config.close();
      goToday();
      render();
      const realWeek = currentWeek(new Date());
      const label = realWeek < 1 ? "未开学" : (term.weeks && realWeek > term.weeks ? "已结束" : "第 " + realWeek + " 周");
      showToast("已恢复教务校历（" + label + "）", { type: "success" });
    });
  };
  configForm.onsubmit = async (event) => {
    event.preventDefault();
    if (config.hasAttribute("aria-busy")) return;
    const start = $("#tt-start-date").value;
    if (!validMonday(configForm, start)) return;
    const weeksRaw = $("#tt-weeks").value.trim();
    let weeks = null;
    if (weeksRaw) {
      weeks = Number(weeksRaw);
      if (!isValidWeeks(weeks)) {
        setError(configForm, "学期总周数应在 1 到 " + maxWeek + " 之间。");
        return;
      }
    }
    const duration = Number($("#tt-duration").value);
    if (!isValidDuration(duration)) {
      setError(configForm, "每节时长应在 1 到 180 分钟之间。");
      return;
    }
    const times = Array.from(document.querySelectorAll("#tt-times input"), el => el.value);
    if (times.length !== 12 || !times.every(isValidTimeStr)) {
      setError(configForm, "请完整填写 12 节上课时间（HH:MM）。");
      return;
    }
    if (!validateTimesAndDuration(times, duration)) {
      setError(configForm, "请按先后顺序设置时间，确保各节课没有重叠且在当天结束。");
      return;
    }
    const prevStart = term.start;
    const prevWeeks = term.weeks;
    await withConfigBusy(async () => {
      const result = await saveTerm({ start, weeks, times, duration }, { manual: true });
      if (!result.ok) {
        setError(configForm, result.error);
        return;
      }
      const changed = term.start !== prevStart || term.weeks !== prevWeeks;
      config.close();
      if (changed) goToday();
      render();
    });
  };

  const modal = $("#tt-import");
  const form = $("#tt-import-form");
  const file = $("#tt-file");
  const submit = form.querySelector('[type="submit"]');
  const textInput = $("#tt-text");
  const modes = form.querySelectorAll("[data-tt-mode]");
  days.forEach((name, i) => $("#tt-default-day").add(new Option(name, i + 1)));

  function selectMode(mode) {
    for (const button of modes) button.setAttribute("aria-pressed", String(button.dataset.ttMode === mode));
    $(".tt-file").hidden = mode !== "file";
    $("#tt-text-panel").hidden = mode !== "text";
    file.required = mode === "file";
    textInput.required = mode === "text";
    setError(form);
    if (mode === "text") textInput.focus();
  }

  function showImport() {
    form.reset();
    $("#tt-import-date").value = term.start;
    $("#tt-filename").textContent = "选择课表 PDF";
    $("#tt-import-note").textContent = entries?.length
      ? "仅替换上次导入的课程，保留人工添加和教务同步的课程。已删除的排课会自动跳过。"
      : "请按校历核对开学日期。仅在本机解析和保存课程信息。";
    selectMode("file");
    modal.showModal();
  }

  for (const button of modes) button.onclick = () => selectMode(button.dataset.ttMode);
  for (const button of document.querySelectorAll("[data-tt-import]")) button.onclick = showImport;
  for (const button of document.querySelectorAll("[data-tt-close]")) {
    button.onclick = () => button.closest("dialog").close();
  }
  file.onchange = () => {
    $("#tt-filename").textContent = file.files[0]?.name || "选择课表 PDF";
    setError(form);
  };
  modal.oncancel = e => { if (submit.disabled) e.preventDefault(); };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const start = $("#tt-import-date").value;
    if (!validMonday(form, start) || submit.disabled) return;
    const options = { method: "POST", signal: AbortSignal.timeout(30000) };
    if (file.required) {
      if (file.files[0].size >= 10 * 1024 * 1024) {
        setError(form, "请上传小于 10 MB 的课表 PDF。");
        return;
      }
      options.body = new FormData();
      options.body.append("file", file.files[0]);
    } else {
      const text = textInput.value.trim();
      const weekday = $("#tt-default-day");
      if (!weekday.value && !/^(?:[\[{]|(?:周|星期|礼拜)\s*[一二三四五六日天1-7])/.test(text.normalize("NFKC"))) {
        setError(form, "这段文字没有标明星期，请选择上课日。");
        weekday.focus();
        return;
      }
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify({ text, day: weekday.value });
    }
    setError(form);
    const controls = modal.querySelectorAll("input, button, select, textarea");
    for (const control of controls) control.disabled = true;
    submit.textContent = "导入中…";
    submit.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(url + "/import", options);
      const data = await response.json();
      if (!response.ok) {
        setError(form, data.detail || "导入失败，请检查格式。");
        return;
      }
      const termResult = await saveTerm({ ...term, start }, { manual: true });
      if (!termResult.ok) {
        setError(form, "课表已导入（" + data.count + " 个时段），但开学日期保存失败：" + termResult.error);
        showToast("课表已导入，但学期设置保存失败：" + termResult.error, { type: "error" });
        void open({ afterImport: true });
        return;
      }
      modal.close();
      showToast("已导入 " + data.count + " 个上课时段", { type: "success" });
    } catch {
      setError(form, "未收到导入结果，请检查本地服务并重新读取课表。");
      return;
    } finally {
      for (const control of controls) control.disabled = false;
      submit.textContent = "确认导入";
      submit.removeAttribute("aria-busy");
    }
    await open({ afterImport: true });
  };

  for (let i = 1; i <= maxWeek; i++) weekPicker.add(new Option("第 " + i + " 周", i));
  weekPicker.onchange = () => { week = Number(weekPicker.value); render(); };
  $("#tt-prev").onclick = () => { week--; render(); };
  $("#tt-next").onclick = () => { week++; render(); };
  $("#tt-today").onclick = () => {
    const realWeek = currentWeek(new Date());
    goToday();
    if (realWeek < 1) {
      showToast("当前还未开学，已显示第 1 周。");
    } else if (term.weeks && realWeek > term.weeks) {
      showToast("本学期已结束（共 " + term.weeks + " 周），已显示最后一周。");
    } else if (week !== realWeek) {
      showToast("今天不在当前学期内，请核对学期设置。");
    }
    render();
  };
  compact.addEventListener("change", render);
  setInterval(() => {
    if (currentTab !== "timetable" || !entries) return;
    const now = new Date();
    if (dateKey(now) + currentPeriod(now) !== lastClock) render();
  }, 30000);
  return { open, refresh };
})();
