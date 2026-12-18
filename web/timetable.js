"use strict";

const timetable = (() => {
  const $ = (selector) => document.querySelector(selector);
  const url = api + "/api/timetable";
  const calendarUrl = api + "/api/calendar";
  const termUrl = api + "/api/term";
  const view = $("#tt-view");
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
  let termHintShown = false;
  let storedTerm = loadStoredTerm();
  let term = resolveTerm();
  let week, selectedDay, entries;
  let requestId = 0;
  let lastClock = "";
  let editMode = false;
  let dragging = false;
  let schedule = [];
  let scheduleRequest = 0;
  const minuteMs = 60000;
  const scale = 1.4;
  const snap = 5;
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
    const button = element("button", text || "导入日程表", "primary");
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
    if (row.note) list.append(element("dt", "备注"), element("dd", row.note, "tt-detail-note"));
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
      ? "再次导入日程表时会保留备注，其他修改可能被覆盖。" : "下次教务同步时会保留备注，其他修改可能被覆盖。";
    setError(entryForm);
    editor.showModal();
    fields.name.focus();
  }

  $("#schedule-export").onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const response = await fetch(api + "/api/export/schedule.ics", {
        cache: "no-store",
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => null);
        const detail = apiErrorMessage(result?.detail);
        throw new Error(serverNative ? "导出日程需要连接本地 Python 服务。" : detail || "日程导出失败，请稍后重试。");
      }
      const href = URL.createObjectURL(await response.blob());
      const download = document.createElement("a");
      download.href = href;
      download.download = "study-inbox-schedule.ics";
      document.body.append(download);
      download.click();
      download.remove();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch (error) {
      const message = error instanceof TypeError || error.name === "TimeoutError"
        ? "未收到本地服务响应，请检查连接后重试。" : error.message;
      showToast(message, { type: "error" });
    } finally {
      button.disabled = false;
    }
  };

  $("#tt-add").onclick = () => showEditor();
  $("#tt-edit-mode").onclick = () => {
    editMode = !editMode;
    render();
    if (editMode) {
      showToast(
        "拖动课程可换天或调整节次，拖动底部手柄可调整结束节次。",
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
    const controls = dialog.querySelectorAll("input, select, textarea, button");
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
        setError(dialog, apiErrorMessage(result?.detail) || "操作失败，请稍后重试。");
        return;
      }
      if (data) selectedDay = data.day;
      await open({ afterChange: true });
      dialog.close();
      const message = { POST: "已添加课程", PATCH: "已更新课程", DELETE: "已删除课程" };
      showToast(message[method], { type: "success" });
    } catch {
      setError(dialog, "未收到操作结果，请重新读取日程表后确认。");
    } finally {
      dialog.removeAttribute("aria-busy");
      dialog.oncancel = null;
      for (const control of controls) control.disabled = false;
    }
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
        showToast(apiErrorMessage(result?.detail) || "日程表更新失败，请稍后重试。", { type: "error" });
        return false;
      }
      await open({ afterChange: true });
      if (message) showToast(message, { type: "success" });
      return true;
    } catch {
      showToast("日程表更新失败，请检查本机服务后重试。", { type: "error" });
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
        weeks: row.weeks, room: row.room || "", teacher: row.teacher || "", note: row.note ?? null,
      };
      if (row.kch) payload.kch = row.kch;
      if (row.credit) payload.credit = row.credit;
      await commitEntry("POST", null, payload, "已复制到" + days[day - 1] + "，可拖动调整");
    } finally {
      entryBusy = false;
    }
  }

  const periodStart = (n) => minutes(term.times[n - 1]);
  const periodEnd = (n) => periodStart(n) + term.duration;
  const selectedMonday = () => shiftDate(localDate(term.start), ((week || 1) - 1) * 7);
  // Treat local ISO values as wall-clock coordinates without browser timezone conversion.
  function wallMinutes(value) {
    if (typeof value !== "string") return NaN;
    if (/(?:Z|[+-]\d\d:\d\d)$/i.test(value)) return Date.parse(value) / minuteMs + 480;
    const match = value.match(/^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d(?::\d\d)?)/);
    return match ? Date.parse(match[1] + "T" + match[2] + "Z") / minuteMs : NaN;
  }
  const wallISO = (value) => new Date(Math.round(value * minuteMs)).toISOString().slice(0, 19);
  const dayMinutes = (date) => wallMinutes(dateKey(date) + "T00:00");
  const clock = (value) => timeText(Math.floor(value));

  function nearestPeriod(target, first, last, at) {
    let best = first;
    for (let i = first + 1; i <= last; i++) {
      if (Math.abs(at(i) - target) < Math.abs(at(best) - target)) best = i;
    }
    return best;
  }

  function timeBlocks(rows, monday) {
    const blocks = rows.map(row => ({
      kind: "course", row, day: row.day, start: periodStart(row.start), end: periodEnd(row.end),
    }));
    const first = dayMinutes(monday);
    const limit = first + 7 * 1440;
    for (const [kind, records] of [["schedule", schedule], ["exam", allTasks.filter(row => row.type === "exam")]]) {
      for (const row of records) {
        const start = wallMinutes(row.start_at);
        let end = wallMinutes(kind === "exam" ? row.due_at : row.end_at);
        if (!Number.isFinite(start)) continue;
        if (!(end > start)) {
          if (kind === "schedule") continue;
          end = start + 120;
        }
        if (end <= first || start >= limit) continue;
        const clampedStart = Math.max(first, start);
        const clampedEnd = Math.min(limit, end);
        for (let date = first + Math.floor((clampedStart - first) / 1440) * 1440; date < clampedEnd; date += 1440) {
          const segmentEnd = Math.min(date + 1440, end);
          blocks.push({
            kind, row, day: (date - first) / 1440 + 1,
            start: Math.max(0, start - date), end: segmentEnd - date,
            fullStart: start, fullEnd: end, date, first: start >= date, last: segmentEnd === end,
          });
        }
      }
    }
    return blocks.filter(block => Number.isFinite(block.start) && block.end > block.start);
  }

  function positionBlock(button, start, end, axisStart) {
    button.style.top = Math.max(0, (start - axisStart) * scale) + "px";
    button.style.height = (end - start) * scale + "px";
  }

  function gestureChange(block, resize, delta, nextDay) {
    let { start, end } = block;
    let patch;
    if (block.kind === "course") {
      const row = block.row;
      if (resize) {
        const period = nearestPeriod(end + delta, row.start, term.times.length, periodEnd);
        end = periodEnd(period);
        if (period !== row.end) patch = { end: period };
      } else {
        const count = row.end - row.start;
        const period = nearestPeriod(start + delta, 1, term.times.length - count, periodStart);
        start = periodStart(period);
        end = periodEnd(period + count);
        if (period !== row.start || nextDay !== row.day) patch = { day: nextDay, start: period, end: period + count };
      }
    } else if (resize) {
      const snapped = Math.round((block.fullEnd + delta) / snap) * snap;
      const next = Math.max(block.fullStart + 1, Math.min(block.fullStart + 31 * 1440, snapped));
      end = Math.max(start + 1, Math.min(Math.max(1440, block.end), next - block.date));
      if (next !== block.fullEnd) patch = { end_at: wallISO(next) };
    } else {
      start = Math.max(0, Math.min(1440 - snap, Math.round((start + delta) / snap) * snap));
      const next = block.date + (nextDay - block.day) * 1440 + start;
      const duration = block.fullEnd - block.fullStart;
      end = Math.min(Math.max(1440, block.end), start + duration);
      if (next !== block.fullStart) patch = { start_at: wallISO(next), end_at: wallISO(next + duration) };
    }
    return { start, end, patch };
  }

  function attachGesture(button, block, axisStart, handle) {
    const target = handle || button;
    const resize = Boolean(handle);
    target.addEventListener("pointerdown", down => {
      if (down.button !== 0 || dragging || entryBusy || down.target.closest(".tt-copy-btn")) return;
      if (!resize && down.target.closest(".tt-resize-handle")) return;
      const body = button.closest(".tt-clock-body");
      const originTop = body.getBoundingClientRect().top;
      const initialScroll = view.scrollLeft;
      const pointer = down.pointerId;
      let moved = false;
      let patch;
      let destination;
      dragging = true;
      try {
        target.setPointerCapture(pointer);
      } catch {
        // Synthetic or released pointers may reject capture; pointercancel still cleans up.
      }

      function move(event) {
        if (event.pointerId !== pointer) return;
        const dy = event.clientY - down.clientY + originTop - body.getBoundingClientRect().top;
        const dx = event.clientX - down.clientX + view.scrollLeft - initialScroll;
        if (!moved && Math.hypot(dx, dy) < 4) return;
        moved = true;
        const over = document.elementFromPoint(event.clientX, event.clientY)?.closest(".tt-column");
        const column = resize ? body : over?.querySelector(".tt-clock-body");
        destination?.classList.remove("tt-drop-target");
        destination = column?.dataset.day ? column : body;
        destination.classList.add("tt-drop-target");
        const change = gestureChange(block, resize, dy / scale, Number(destination.dataset.day));
        patch = change.patch;
        positionBlock(button, change.start, change.end, axisStart);
        button.style.transform = "translateX(" + (destination.getBoundingClientRect().left - body.getBoundingClientRect().left) + "px)";
        button.classList.add("tt-moving");
      }

      function finish(event) {
        if (event.pointerId !== pointer) return;
        target.removeEventListener("pointermove", move);
        target.removeEventListener("pointerup", finish);
        target.removeEventListener("pointercancel", finish);
        target.removeEventListener("lostpointercapture", finish);
        dragging = false;
        if (!moved && event.type === "pointerup") return;
        if (moved) button.addEventListener("click", click => click.stopImmediatePropagation(), { once: true, capture: true });
        destination?.classList.remove("tt-drop-target");
        button.classList.remove("tt-moving");
        button.style.transform = "";
        positionBlock(button, block.start, block.end, axisStart);
        if (event.type !== "pointerup" || !patch) {
          render();
          return;
        }
        entryBusy = true;
        const save = block.kind === "course"
          ? commitEntry("PATCH", block.row.id, patch, resize ? "已调整课时" : "已移动课程")
          : saveSchedule("PATCH", block.row.id, patch);
        void save.catch(error => showToast(error.message, { type: "error" })).finally(() => {
          entryBusy = false;
          render();
        });
      }
      target.addEventListener("pointermove", move);
      target.addEventListener("pointerup", finish);
      target.addEventListener("pointercancel", finish);
      target.addEventListener("lostpointercapture", finish);
    });
  }

  function showExam(row) {
    const card = makeCard(row, Date.now());
    card.querySelector(".card-ignore")?.remove();
    $("#schedule-exam-card").replaceChildren(card);
    $("#schedule-exam").showModal();
  }

  function blockButton(block, axisStart, period) {
    const { row, kind } = block;
    const title = kind === "course" ? row.name : row.title;
    const location = kind === "course" ? row.room : row.location;
    const range = clock(block.start) + "–" + clock(block.end);
    const button = element("button", "", "tt-course tt-" + kind + "-block");
    button.type = "button";
    button.title = [kind === "exam" ? "考试" : "", title, range, location, kind === "exam" ? "" : row.note].filter(Boolean).join(" · ");
    button.setAttribute("aria-label", button.title);
    button.onclick = () => {
      if (kind === "course") showDetail(row);
      if (kind === "schedule") showScheduleEditor(row);
      if (kind === "exam") showExam(row);
    };
    const editable = kind === "course" && editMode && Number.isSafeInteger(row.id);
    if (kind === "course") {
      addCourseTile(button, title);
      button.classList.toggle("is-live", period >= row.start && period <= row.end);
    }
    if (editable) {
      const copy = element("span", "复制", "tt-copy-btn");
      copy.title = "复制到后一天同一节次";
      copy.setAttribute("role", "button");
      copy.tabIndex = 0;
      copy.onclick = event => {
        event.stopPropagation();
        void duplicateCourse(row);
      };
      copy.onkeydown = event => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          copy.click();
        }
      };
      button.append(copy);
    }
    const note = kind === "exam" ? null : row.note;
    const labels = note ? element("span", "", "tt-block-labels") : button;
    labels.append(element("strong", title, "tt-name"), element("span", range, "tt-clock-range"));
    if (location) labels.append(element("span", location, "tt-room"));
    if (kind === "course" && row.teacher) labels.append(element("span", row.teacher, "tt-teacher"));
    if (note) button.append(labels, element("span", note, "tt-block-note"));
    if (editable || (kind === "schedule" && block.first)) {
      button.classList.add("tt-editable");
      attachGesture(button, block, axisStart);
    }
    if (editable || (kind === "schedule" && block.last)) {
      const handle = element("span", "", "tt-resize-handle");
      handle.title = editable ? "拖动调整结束节次" : "拖动调整结束时间";
      handle.setAttribute("aria-label", handle.title);
      handle.onclick = event => event.stopPropagation();
      button.append(handle);
      attachGesture(button, block, axisStart, handle);
      if (editable) {
        handle.tabIndex = 0;
        handle.setAttribute("role", "button");
        handle.onkeydown = async event => {
          if (!["ArrowUp", "ArrowDown"].includes(event.key) || entryBusy) return;
          event.preventDefault();
          event.stopPropagation();
          const end = Math.max(row.start, Math.min(term.times.length, row.end + (event.key === "ArrowDown" ? 1 : -1)));
          if (end === row.end) return;
          entryBusy = true;
          try {
            await commitEntry("PATCH", row.id, { end }, "已调整课时");
          } finally {
            entryBusy = false;
          }
        };
      }
    }
    positionBlock(button, block.start, block.end, axisStart);
    if (block.end - block.start < 25) button.classList.add("tt-short");
    return button;
  }

  function addBlocks(body, blocks, axisStart, period) {
    const sorted = blocks.sort((a, b) => a.start - b.start || a.end - b.end);
    let group = [];
    let groupEnd = -Infinity;
    let laneEnds = [];
    function flush() {
      for (const [block, lane] of group) {
        const button = blockButton(block, axisStart, period);
        button.style.left = (lane / laneEnds.length * 100) + "%";
        button.style.width = (100 / laneEnds.length) + "%";
        body.append(button);
      }
      group = [];
      laneEnds = [];
      groupEnd = -Infinity;
    }
    for (const block of sorted) {
      if (block.start >= groupEnd) flush();
      const free = laneEnds.findIndex(end => end <= block.start);
      const lane = free < 0 ? laneEnds.length : free;
      laneEnds[lane] = block.end;
      groupEnd = Math.max(groupEnd, block.end);
      group.push([block, lane]);
    }
    flush();
  }

  function clockGrid(blocks, monday, today, period) {
    const grid = element("div", "", "tt-grid");
    const first = Math.floor(Math.min(360, ...blocks.map(block => block.start)) / 60) * 60;
    const last = Math.ceil(Math.max(1440, ...blocks.map(block => block.end)) / 60) * 60;
    grid.style.setProperty("--clock-height", ((last - first) * scale) + "px");
    grid.style.setProperty("--clock-hour", (60 * scale) + "px");
    for (let d = 0; d <= 7; d++) {
      const column = element("div", "", "tt-column");
      const date = shiftDate(monday, d - 1);
      const isToday = d > 0 && dateKey(date) === today;
      column.classList.toggle("tt-current", isToday);
      const label = element("div", d ? days[d - 1] : "时间", "tt-dow");
      if (d) label.append(element("strong", String(date.getDate())));
      label.classList.toggle("is-today", isToday);
      if (isToday) label.setAttribute("aria-current", "date");
      const body = element("div", "", "tt-clock-body");
      if (d) {
        body.dataset.day = String(d);
        addBlocks(body, blocks.filter(block => block.day === d), first, isToday ? period : 0);
      } else {
        for (let t = first; t <= last; t += 60) {
          const tick = element("span", clock(t), "tt-hour");
          tick.style.top = ((t - first) * scale) + "px";
          body.append(tick);
        }
      }
      column.append(label, body);
      grid.append(column);
    }
    return grid;
  }

  async function refreshSchedule() {
    const id = ++scheduleRequest;
    const notice = $("#schedule-load-error");
    try {
      const data = await jsonApi("/api/schedule");
      if (!Array.isArray(data)) throw new Error("日程格式异常。");
      if (id !== scheduleRequest) return;
      schedule = data;
      notice.hidden = true;
    } catch (error) {
      if (id !== scheduleRequest) return;
      notice.textContent = "日程读取失败：" + error.message;
      notice.hidden = false;
    }
    render();
  }

  const scheduleEditor = $("#schedule-editor");
  const scheduleForm = $("#schedule-form");
  let scheduleId = null;
  const scheduleDelete = $("#schedule-delete");

  function showScheduleEditor(row) {
    scheduleForm.reset();
    setError(scheduleForm);
    scheduleId = row?.id ?? null;
    $("#schedule-title").textContent = row ? "编辑日程" : "新建日程";
    scheduleDelete.hidden = !row;
    const monday = selectedMonday();
    const today = dateKey(new Date());
    const start = today >= dateKey(monday) && today <= dateKey(shiftDate(monday, 6)) ? today : dateKey(monday);
    const fields = row || { start_at: start + "T09:00", end_at: start + "T10:00" };
    for (const name of ["title", "start_at", "end_at", "location", "note"]) {
      if (name.endsWith("_at")) {
        const m = wallMinutes(fields[name]);
        scheduleForm.elements[name].value = Number.isFinite(m) ? wallISO(m) : "";
      } else {
        scheduleForm.elements[name].value = fields[name] || "";
      }
    }
    scheduleEditor.showModal();
    scheduleForm.elements.title.focus();
  }

  async function saveSchedule(method, id, data, { jumpToWeek = false } = {}) {
    await jsonApi(id == null ? "/api/schedule" : "/api/schedule/" + encodeURIComponent(id), { method, data });
    let suffix = "";
    if (jumpToWeek && data?.start_at && isValidIsoDate(data.start_at.slice(0, 10))) {
      const eventWeek = 1 + Math.floor(Math.round((localDate(data.start_at.slice(0, 10)) - localDate(term.start)) / day) / 7);
      const limit = weekLimit();
      if (eventWeek >= 1 && eventWeek <= limit) {
        week = eventWeek;
      } else {
        suffix = "（不在当前学期周次内）";
      }
    }
    showToast(({ POST: "已新建日程", PATCH: "已更新日程", DELETE: "已删除日程" }[method] || "已保存") + suffix, { type: "success" });
    await refreshSchedule();
  }

  async function submitSchedule(method, data) {
    if (entryBusy) return;
    entryBusy = true;
    setError(scheduleForm);
    scheduleEditor.setAttribute("aria-busy", "true");
    const controls = scheduleEditor.querySelectorAll("button, input, textarea");
    for (const control of controls) control.disabled = true;
    try {
      await saveSchedule(method, scheduleId, data, { jumpToWeek: method !== "DELETE" });
      scheduleEditor.close();
    } catch (error) {
      setError(scheduleForm, error.message);
    } finally {
      for (const control of controls) control.disabled = false;
      scheduleEditor.removeAttribute("aria-busy");
      entryBusy = false;
    }
  }

  scheduleEditor.oncancel = event => {
    if (entryBusy) event.preventDefault();
  };
  $("#schedule-add").onclick = () => showScheduleEditor();
  scheduleDelete.onclick = () => {
    if (window.confirm("删除这条日程？")) void submitSchedule("DELETE");
  };
  scheduleForm.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(scheduleForm));
    data.title = data.title.trim();
    if (!data.title) return setError(scheduleForm, "请填写标题。");
    const start = wallMinutes(data.start_at);
    const end = wallMinutes(data.end_at);
    if (!(end > start) || end - start > 31 * 1440) {
      return setError(scheduleForm, "结束时间须晚于开始时间，时长最多 31 天。");
    }
    data.start_at = wallISO(start);
    data.end_at = wallISO(end);
    void submitSchedule(scheduleId == null ? "POST" : "PATCH", data);
  };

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
      if (entries?.length) {
        badge.hidden = false;
        badge.classList.remove("is-manual");
        badge.classList.add("is-out");
        badge.textContent = "未设开学日期";
        badge.title = "请在「学期设置」填写第一周的周一，以准确排周和导出日程";
        return;
      }
      badge.hidden = true;
      badge.title = "";
      return;
    }
    badge.hidden = false;
    badge.title = "";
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
    if (!entries || currentTab !== "timetable" || dragging) return;
    const editButton = $("#tt-edit-mode");
    if (editButton) {
      editButton.classList.toggle("is-active", editMode);
      editButton.setAttribute("aria-pressed", String(editMode));
      const label = editButton.querySelector("span");
      if (label) label.textContent = editMode ? "完成编辑" : "编辑日程表";
    }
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
    $(".tt-toolbar").hidden = false;
    const rows = weekRows();
    const blocks = timeBlocks(rows, monday);
    const schedCount = new Set(blocks.filter(b => b.kind === "schedule").map(b => b.row)).size;
    const examCount = new Set(blocks.filter(b => b.kind === "exam").map(b => b.row)).size;
    const countParts = [];
    if (rows.length || (!schedCount && !examCount)) countParts.push(rows.length + " 堂课");
    if (schedCount) countParts.push(schedCount + " 项日程");
    if (examCount) countParts.push(examCount + " 场考试");
    const monthDay = (d) => (d.getMonth() + 1) + "月" + d.getDate() + "日";
    const summary = monday.getFullYear() + "年" + monthDay(monday) + " – " + monthDay(sunday);
    $("#tt-summary").replaceChildren(element("span", summary), element("span", countParts.join(" · ")));
    if (!blocks.length) {
      const target = nearestClassWeek(week);
      const canSwitch = target != null && target !== week;
      view.replaceChildren(empty(
        entries.length || schedule.length ? "第 " + week + " 周没有日程" : "还没有日程",
        "可以新建日程、添加课程或导入日程表 PDF。",
        canSwitch ? "切换到有课的周" : "导入日程表",
        canSwitch ? () => { week = target; render(); } : showImport
      ));
      return;
    }
    const scroll = view.scrollLeft;
    view.replaceChildren(clockGrid(blocks, monday, dateKey(now), period));
    view.scrollLeft = scroll;
  }

  async function open({ afterImport = false, promptImport = false, afterChange = false, fromSse = false, termChanged = false } = {}) {
    const id = ++requestId;
    const firstLoad = !calendarLoaded;
    const prevStart = term.start;
    const prevWeeks = term.weeks;
    const prevManual = isManualTerm();
    if ((!entries || afterImport) && currentTab === "timetable") {
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(element("p", "正在读取日程表…", "tt-loading"));
    }
    let data;
    try {
      const [ttResp] = await Promise.all([request(url), fetchCalendar(), fetchTerm()]);
      data = await ttResp.json();
      if (!Array.isArray(data)) throw new Error("日程表格式异常");
    } catch {
      if (id !== requestId) return;
      if (entries && !afterImport && !afterChange) {
        render();
        if (!fromSse) showToast("日程表刷新失败，保留上次读取的课程。", { type: "error" });
        return;
      }
      entries = null;
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(empty("暂时无法读取日程表", "请确认本地服务已启动。", "重新读取", () => open()));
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
        const firstWeek = classWeeks()[0];
        if (firstWeek) week = firstWeek;
        rows = weekRows();
      }
      if (rows.length && !rows.some(r => r.day === selectedDay)) selectedDay = rows[0].day;
    }
    render();
    if (entries.length && !serverCalendar?.start && !isManualTerm() && !termHintShown && currentTab === "timetable" && !afterImport) {
      termHintShown = true;
      showToast("尚未设置开学日期，请点击「学期设置」确认第一周的周一，以便准确排周和导出日程。", { duration: 5000 });
    }
    if (promptImport && currentTab === "timetable") showImport();
    await refreshSchedule();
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
    $("#tt-start-date").focus();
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
    $("#tt-filename").textContent = "选择日程表 PDF";
    const hasTermStart = Boolean(serverCalendar?.start || isManualTerm());
    $("#tt-import-note").textContent = entries?.length
      ? (hasTermStart
        ? "仅替换上次导入的课程，保留人工添加和教务同步的课程。已删除的排课会自动跳过。"
        : "仅替换上次导入的课程，保留人工添加和教务同步的课程。当前尚未设置开学日期，请核对第一周的周一。")
      : (hasTermStart
        ? "请按校历核对开学日期。仅在本机解析和保存课程信息。"
        : "当前尚未设置开学日期，请按校历核对第一周的周一（上方为默认估算日期）。仅在本机解析和保存课程信息。");
    selectMode("file");
    modal.showModal();
  }

  for (const button of modes) button.onclick = () => selectMode(button.dataset.ttMode);
  for (const button of document.querySelectorAll("[data-tt-import]")) button.onclick = showImport;
  for (const button of document.querySelectorAll("[data-tt-close]")) {
    button.onclick = () => button.closest("dialog").close();
  }
  file.onchange = () => {
    $("#tt-filename").textContent = file.files[0]?.name || "选择日程表 PDF";
    setError(form);
  };
  modal.oncancel = e => { if (submit.disabled) e.preventDefault(); };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const start = $("#tt-import-date").value;
    if (!validMonday(form, start) || submit.disabled) return;
    const options = { method: "POST", signal: AbortSignal.timeout(30000) };
    if (file.required) {
      if (!file.files?.[0]) {
        setError(form, "请选择日程表 PDF 文件。");
        return;
      }
      if (file.files[0].size >= 10 * 1024 * 1024) {
        setError(form, "请上传小于 10 MB 的日程表 PDF。");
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
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        setError(form, apiErrorMessage(data?.detail) || "导入失败（HTTP " + response.status + "），请检查格式。");
        return;
      }
      if (!data || typeof data.count !== "number") {
        setError(form, "导入响应格式异常，请重新读取日程表确认。");
        return;
      }
      const hadTermStart = Boolean(serverCalendar?.start || isManualTerm());
      const termResult = await saveTerm({ ...term, start }, { manual: true });
      if (!termResult.ok) {
        setError(form, "日程表已导入（" + data.count + " 个时段），但开学日期保存失败：" + termResult.error);
        showToast("日程表已导入，但学期设置保存失败：" + termResult.error, { type: "error" });
        void open({ afterImport: true });
        return;
      }
      modal.close();
      showToast(
        hadTermStart
          ? "已导入 " + data.count + " 个上课时段"
          : "已导入 " + data.count + " 个上课时段，已保存开学日期 " + start + "（可在学期设置修改）",
        { type: "success" }
      );
    } catch {
      setError(form, "未收到导入结果，请检查本地服务并重新读取日程表。");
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
  setInterval(() => {
    if (currentTab !== "timetable" || !entries) return;
    const now = new Date();
    if (dateKey(now) + currentPeriod(now) !== lastClock) render();
  }, 30000);
  return { open, refresh, refreshSchedule, render };
})();
