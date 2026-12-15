"use strict";

const timetable = (() => {
  const $ = (selector) => document.querySelector(selector);
  const url = api + "/api/timetable";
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

  function loadTerm() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey));
      if (saved && dayOfWeek(localDate(saved.start)) === 1 && saved.times?.length === 12 &&
          saved.times.every(t => /^\d\d:\d\d$/.test(t)) && Number.isInteger(saved.duration)) return saved;
    } catch { /* 浏览器可能禁用了本地存储 */ }
    return termDefaults();
  }

  function saveTerm(next) {
    term = next;
    try {
      localStorage.setItem(storageKey, JSON.stringify(term));
    } catch {
      showToast("浏览器未允许保存设置，本次使用期间仍会生效。");
    }
  }

  let term = loadTerm();
  let week, selectedDay, entries;
  let requestId = 0;
  let lastClock = "";
  const currentWeek = (date) => 1 + Math.floor(Math.round((localDate(dateKey(date)) - localDate(term.start)) / day) / 7);
  const endTime = (period) => timeText(minutes(term.times[period - 1]) + term.duration);
  const periodText = (row) => "第 " + row.start + (row.end === row.start ? "" : "–" + row.end) + " 节";

  function currentPeriod(date) {
    const now = date.getHours() * 60 + date.getMinutes();
    return term.times.findIndex(t => minutes(t) <= now && now < minutes(t) + term.duration) + 1;
  }

  function goToday() {
    const now = new Date();
    selectedDay = dayOfWeek(now);
    week = Math.min(maxWeek, Math.max(1, currentWeek(now)));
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

  function showDetail(row) {
    const title = element("div", "", "tt-detail-title");
    addCourseTile(title, row.name);
    const heading = element("h3", row.name);
    heading.id = "tt-course";
    title.append(heading);
    const list = element("dl");
    const time = term.times[row.start - 1] + " – " + endTime(row.end);
    for (const [key, value] of [
      ["教师", row.teacher], ["场地", row.room], ["周次", row.weeks],
      ["节次", days[row.day - 1] + " · " + periodText(row)], ["时间", time]
    ]) list.append(element("dt", key), element("dd", value || "未注明"));
    $("#tt-detail-content").replaceChildren(title, list);
    $("#tt-detail").showModal();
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
      const sessions = [entry, ...(entry.alternates || [])].filter(s => s.week_numbers.includes(week));
      if (!sessions.length) continue;
      const teacher = [...new Set(sessions.map(s => s.teacher).filter(Boolean))].join("、");
      rows.push({ ...entry, teacher, weeks: sessions.map(s => s.weeks).join("，") });
    }
    return rows;
  }

  function render() {
    if (!entries || currentTab !== "timetable") return;
    const now = new Date();
    const monday = shiftDate(localDate(term.start), (week - 1) * 7);
    const sunday = shiftDate(monday, 6);
    const isThisWeek = week === currentWeek(now);
    const period = isThisWeek ? currentPeriod(now) : 0;
    lastClock = dateKey(now) + currentPeriod(now);
    weekPicker.value = week;
    $("#tt-week-title").textContent = "第 " + week + " 周";
    $("#tt-prev").disabled = week === 1;
    $("#tt-next").disabled = week === maxWeek;
    $(".tt-toolbar").hidden = !entries.length;
    if (!entries.length) {
      view.replaceChildren(empty("还没有课表", "上传教务系统导出的 PDF，或粘贴课程文本。"));
      return;
    }
    const rows = weekRows();
    const monthDay = (d) => (d.getMonth() + 1) + "月" + d.getDate() + "日";
    const summary = compact.matches ? (monday.getMonth() + 1) + "月" :
      monday.getFullYear() + "年" + monthDay(monday) + " – " + monthDay(sunday);
    $("#tt-summary").replaceChildren(element("span", summary), element("span", rows.length + " 堂课"));
    if (!rows.length) {
      const todayWeek = Math.min(maxWeek, Math.max(1, currentWeek(now)));
      const backToToday = !isThisWeek && classWeeks().includes(todayWeek);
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
      grid.append(compact.matches ? label : dayColumn(label, daily, today, period));
    }
    view.replaceChildren(grid);
    if (compact.matches) {
      view.append(agenda(rows.filter(r => r.day === selectedDay), selectedDay === dayOfWeek(now) ? period : 0));
    }
  }

  async function open({ afterImport = false, promptImport = false } = {}) {
    const id = ++requestId;
    if (!week || afterImport) goToday();
    if (!entries || afterImport) {
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(element("p", "正在读取课表…", "tt-loading"));
    }
    let data;
    try {
      data = await (await request(url)).json();
      if (!Array.isArray(data)) throw new Error("课表格式异常");
    } catch {
      if (id !== requestId) return;
      if (entries && !afterImport) {
        render();
        showToast("课表刷新失败，保留上次读取的课程。", { type: "error" });
        return;
      }
      entries = null;
      $(".tt-toolbar").hidden = true;
      view.replaceChildren(empty("暂时无法读取课表", "请确认本地服务已启动。", "重新读取", () => open()));
      return;
    }
    if (id !== requestId) return;
    entries = data;
    setTabCount("timetable", entries.length);
    $('[data-tab-count="timetable"]').hidden = false;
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

  function setError(form, text = "") {
    const message = form.querySelector(".tt-error");
    message.textContent = text;
    message.hidden = !text;
  }

  function validMonday(form, date) {
    if (dayOfWeek(localDate(date)) === 1) return true;
    setError(form, "请选择第一周的周一，以便准确计算教学周。");
    return false;
  }

  const config = $("#tt-config");
  const configForm = $("#tt-config-form");
  $("#tt-settings").onclick = () => {
    $("#tt-start-date").value = term.start;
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
    setError(configForm);
    config.showModal();
  };
  configForm.onsubmit = (event) => {
    event.preventDefault();
    const start = $("#tt-start-date").value;
    if (!validMonday(configForm, start)) return;
    const duration = Number($("#tt-duration").value);
    const times = Array.from(document.querySelectorAll("#tt-times input"), el => el.value);
    if (times.some((time, i) => minutes(time) + duration > (i < 11 ? minutes(times[i + 1]) : 1440))) {
      setError(configForm, "请按先后顺序设置时间，确保各节课没有重叠且在当天结束。");
      return;
    }
    const changed = start !== term.start;
    saveTerm({ start, times, duration });
    config.close();
    if (changed) goToday();
    render();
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
      ? "导入成功后会替换现有的 " + entries.length + " 个上课时段。导入失败时保留原课表。"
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
      saveTerm({ ...term, start });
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
    goToday();
    if (week !== currentWeek(new Date())) showToast("今天不在当前学期内，请核对学期设置。");
    render();
  };
  compact.addEventListener("change", render);
  setInterval(() => {
    if (currentTab !== "timetable" || !entries) return;
    const now = new Date();
    if (dateKey(now) + currentPeriod(now) !== lastClock) render();
  }, 30000);
  return { open };
})();
