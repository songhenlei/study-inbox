"""Offline browser checks for the schedule and Agent pages. No server or database."""
import argparse
import re
import mimetypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit




WEB = Path(__file__).resolve().parents[1] / "web"
ORIGIN = "http://localhost:18942"
EXAM = dict(id="exam", title="固定考试", course="线性代数", source="jw", type="exam", status="todo",
            start_at="2026-12-14T09:00:00", url="https://example.invalid/exam", url_kind="notice")
COURSE = dict(id=1, day=1, name="线性代数", start=1, end=2, weeks="1", week_numbers=[1], room="A101")
TERM = dict(configured=True, manual=True, start="2026-12-14", weeks=18, duration=45,
            times=["08:00", "08:55", "09:55", "10:50", "11:45", "13:30",
                   "14:25", "15:20", "16:15", "18:30", "19:25", "20:20"])


def check(browser, screenshots):
    from playwright.sync_api import expect
    page = browser.new_page(viewport={"width": 1440, "height": 980}, timezone_id="Asia/Shanghai")
    page.clock.install(time=datetime.fromisoformat("2026-12-16T10:00:00+08:00"))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    calls = []
    export_ready = False
    courses = [COURSE]
    events = [{"id": 7, "title": "晨间复习", "start_at": "2026-12-14T05:35:00",
               "end_at": "2026-12-14T06:20:00", "location": "图书馆", "note": ""}]
    config = {"configured": True, "base_url": "https://example.invalid/v1", "model": "mock", "key_saved": True}
    sessions = []
    session_messages = {}
    session_counter = [0]

    def route_mock(route):
        request = route.request
        path = urlsplit(request.url).path
        if not request.url.startswith(ORIGIN + "/"):
            errors.append("unexpected origin: " + request.url)
            return route.abort()
        if path.startswith("/web/"):
            filename = path.removeprefix("/web/") or "index.html"
            file = WEB / filename
            return route.fulfill(path=file, content_type=mimetypes.guess_type(file)[0]) if file.is_file() else route.fulfill(status=404)
        body = request.post_data_json if request.post_data else None
        method = request.method
        calls.append((method, path, body))
        if path == "/api/export/schedule.ics":
            if not export_ready:
                return route.fulfill(status=409, json={"detail": "请先填写开学第一周周一"})
            return route.fulfill(content_type="text/calendar", body="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
        if path == "/api/events":
            return route.fulfill(content_type="text/event-stream", body=": ready\n\n")
        if path == "/api/tasks":
            return route.fulfill(json=[EXAM, dict(EXAM, id="unknown", title="时间未定", start_at=None)])
        if path == "/api/term":
            return route.fulfill(json=TERM)
        if path == "/api/timetable":
            if method == "POST":
                courses.append(dict(body, id=2, week_numbers=[1]))
                return route.fulfill(status=201, json=courses[-1])
            return route.fulfill(json=courses)
        if path == "/api/timetable/1" and method == "PATCH":
            COURSE.update(body)
            return route.fulfill(json=COURSE)
        if path == "/api/schedule":
            if method == "POST":
                events.append(dict(body, id=8))
                return route.fulfill(status=201, json=events[-1])
            return route.fulfill(json=events)
        if path.startswith("/api/schedule/"):
            event = next(row for row in events if row["id"] == int(path.rsplit("/", 1)[1]))
            if method == "DELETE":
                events.remove(event)
                return route.fulfill(json={"deleted": True})
            event.update(body)
            return route.fulfill(json=event)
        if path == "/api/assistant/config":
            if method == "PUT":
                config.update(base_url=body["base_url"], model=body["model"])
            return route.fulfill(json=config)
        if path == "/api/assistant/sessions":
            if method == "POST":
                session_counter[0] += 1
                sid = f"sess-{session_counter[0]}"
                row = {"id": sid, "title": (body or {}).get("title") or "新对话",
                       "created_at": 1797386400, "updated_at": 1797386400, "message_count": 0}
                sessions.insert(0, row)
                session_messages[sid] = []
                return route.fulfill(status=201, json=row)
            return route.fulfill(json={"sessions": sessions})
        if path.startswith("/api/assistant/sessions/"):
            sid = path.rsplit("/", 1)[1]
            row = next((s for s in sessions if s["id"] == sid), None)
            if not row:
                return route.fulfill(status=404, json={"detail": "会话不存在"})
            if method == "PATCH":
                row["title"] = body["title"]
                return route.fulfill(json=row)
            if method == "DELETE":
                sessions.remove(row)
                session_messages.pop(sid, None)
                return route.fulfill(json={"deleted": True})
            return route.fulfill(json={**row, "messages": session_messages.get(sid, [])})
        if path == "/api/assistant/chat":
            if body["message"] == "错误":
                return route.fulfill(status=422, json={"detail": {"message": "模拟配置错误"}})
            sid = body.get("session_id") or "sess-1"
            reply = "<b>已拟定</b>"
            plan_id = "mock-plan-2" if body["message"] == "再试一次" else "mock-plan"
            session_messages.setdefault(sid, []).extend([
                {"role": "user", "content": body["message"], "created_at": 1797386401},
                {"role": "assistant", "content": reply, "created_at": 1797386402},
            ])
            return route.fulfill(json={"reply": reply, "session_id": sid, "title": "日程安排", "pending": {
                "id": plan_id, "summary": "添加模拟日程", "operations": [{"op": "schedule.add"}]}})
        if path in ("/api/assistant/confirm", "/api/assistant/cancel"):
            return route.fulfill(json={"ok": True, "cancelled": path.endswith("cancel")})
        return route.fulfill(json=[])

    page.route("**/*", route_mock)
    page.goto(ORIGIN + "/web/")
    loc = page.locator
    expect(loc("#schedule-export")).to_be_hidden()
    expect(loc("#export-calendar")).to_have_count(0)
    loc(".side-item[data-tab=timetable]").click()
    expect(loc("#tab-title")).to_have_text("日程表")
    export = loc("#tt-actions #schedule-export")
    export.click()
    expect(loc("#toast-region")).to_contain_text("请先填写开学第一周周一")
    export_ready = True
    with page.expect_download() as download:
        export.click()
    assert download.value.suggested_filename == "study-inbox-schedule.ics"
    assert "BEGIN:VCALENDAR" in download.value.path().read_text(encoding="utf-8")
    expect(loc(".tt-course-block .tt-block-note, .tt-schedule-block .tt-block-note")).to_have_count(0)
    expect(loc(".tt-schedule-block")).to_contain_text("05:35–06:20")
    expect(loc(".tt-hour").first).to_have_text("05:00")
    expect(loc(".tt-hour").last).to_have_text("24:00")
    expect(loc(".tt-exam-block")).to_contain_text("09:00–11:00")
    expect(loc(".tt-exam-block .tt-resize-handle")).to_have_count(0)
    expect(loc(".tt-course-block")).to_contain_text("08:00–09:40")
    course = loc(".tt-course-block").bounding_box()
    exam = loc(".tt-exam-block").bounding_box()
    assert course["x"] < exam["x"]
    assert abs(course["height"] - 140) < 1
    loc(".tt-exam-block").click()
    expect(loc("#schedule-exam .card-open-link")).to_have_attribute("data-open-url", EXAM["url"])
    loc("#schedule-exam [data-tt-close]").click()

    if screenshots:
        page.screenshot(path=screenshots / "schedule-desktop.png")

    def gesture(source, dx, dy):
        source.scroll_into_view_if_needed()
        box = source.bounding_box()
        x = box["x"] + box["width"] / 2
        y = box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=10)
        page.mouse.up()

    day_width = loc(".tt-clock-body[data-day='2']").bounding_box()["width"] + 1
    gesture(loc(".tt-schedule-block"), day_width, 42)
    expect(loc(".tt-schedule-block")).to_contain_text("06:05–06:50")
    assert events[0]["start_at"] == "2026-12-15T06:05:00"
    assert events[0]["end_at"] == "2026-12-15T06:50:00"
    gesture(loc(".tt-schedule-block .tt-resize-handle"), 0, 28)
    expect(loc(".tt-schedule-block")).to_contain_text("06:05–07:10")
    assert events[0]["end_at"] == "2026-12-15T07:10:00"

    loc("#tt-edit-mode").click()
    gesture(loc(".tt-course-block"), day_width, 77)
    expect(loc(".tt-course-block")).to_contain_text("08:55–10:40")
    assert (COURSE["day"], COURSE["start"], COURSE["end"]) == (2, 2, 3)
    gesture(loc(".tt-course-block .tt-resize-handle"), 0, 77)
    expect(loc(".tt-course-block")).to_contain_text("08:55–11:35")
    assert COURSE["end"] == 4
    loc(".tt-course-block").click()
    loc("#tt-edit").click()
    expect(loc("#tt-entry-form [name=note]")).to_have_value("")
    loc("#tt-entry-form [name=note]").fill("带教材")
    loc("#tt-entry-form [type=submit]").click()
    expect(loc(".tt-course-block .tt-block-labels + .tt-block-note")).to_have_text("带教材")
    loc(".tt-course-block").click()
    loc("#tt-edit").click()
    expect(loc("#tt-entry-form [name=note]")).to_have_value("带教材")
    loc("#tt-editor [data-tt-close]").click()
    loc("#tt-add").click()
    loc("#tt-entry-form [name=name]").fill("课外讨论")
    loc("#tt-entry-form [name=note]").fill("提前阅读")
    loc("#tt-entry-form [name=weeks]").fill("1")
    loc("#tt-entry-form [type=submit]").click()
    expect(loc(".tt-course-block").filter(has_text="课外讨论").locator(".tt-block-note")).to_have_text("提前阅读")

    loc("#schedule-add").click()
    loc("#schedule-form [name=title]").fill("临时安排")
    loc("#schedule-form [name=start_at]").fill("2026-12-16T10:12")
    loc("#schedule-form [name=end_at]").fill("2026-12-16T11:00")
    loc("#schedule-form [name=location]").fill("实验室")
    loc("#schedule-form [name=note]").fill("带资料")
    loc("#schedule-form [type=submit]").click()
    expect(loc(".tt-schedule-block").filter(has_text="临时安排").locator(".tt-block-labels + .tt-block-note")).to_have_text("带资料")
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 812})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert loc("#tt-actions").evaluate("(node) => node.scrollWidth <= node.clientWidth")
    page.set_viewport_size({"width": 1440, "height": 980})
    loc(".tt-schedule-block").filter(has_text="临时安排").click()
    expect(loc("#schedule-form [name=note]")).to_have_value("带资料")
    loc("#schedule-form [name=title]").fill("修改安排")
    loc("#schedule-form [type=submit]").click()
    expect(loc(".tt-schedule-block").filter(has_text="修改安排")).to_be_visible()
    loc(".tt-schedule-block").filter(has_text="修改安排").click()
    page.once("dialog", lambda dialog: dialog.accept())
    loc("#schedule-delete").click()
    expect(loc(".tt-schedule-block").filter(has_text="修改安排")).to_have_count(0)

    events[0]["title"] = "SSE 更新"
    page.wait_for_function("typeof eventSource !== 'undefined' && eventSource !== null")
    page.evaluate("""eventSource.dispatchEvent(new MessageEvent("update", {data: '{"reason":"schedule"}'}))""")
    expect(loc(".tt-schedule-block")).to_contain_text("SSE 更新")
    loc("#tt-next").click()
    expect(loc(".tt-exam-block")).to_have_count(0)
    loc("#tt-prev").click()

    loc(".side-item[data-tab=agent]").click()
    expect(loc("#agent-config-badge")).to_contain_text("mock · 已配置")
    loc("#agent-settings-btn").click()
    expect(loc("#agent-key-saved")).to_be_visible()
    expect(loc("#agent-config-form [name=key]")).to_have_value("")
    loc("#agent-config-form [name=model]").fill("mock-new")
    loc("#agent-config-form [type=submit]").click()
    expect(loc("#agent-config-status")).to_have_text("配置已保存。")
    assert ("PUT", "/api/assistant/config", {"base_url": config["base_url"], "model": "mock-new"}) in calls
    loc("#agent-config-close").click()

    chat = loc("#agent-chat-form")
    chat.locator("[name=message]").fill("读取 https://example.invalid/info")
    chat.locator("[name=files]").set_input_files(
        {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"mock notes"})
    chat.locator("[type=submit]").click()
    preview_card = loc(".agent-preview-card").last
    expect(preview_card).to_be_visible()
    expect(loc("#agent-messages")).to_contain_text("<b>已拟定</b>")
    expect(loc("#agent-messages b")).to_have_count(0)
    assert ("POST", "/api/assistant/chat", {"message": "读取 https://example.invalid/info",
            "session_id": "sess-1",
            "files": [{"name": "notes.txt", "content_base64": "bW9jayBub3Rlcw=="}]}) in calls
    assert not any(method == "POST" and path == "/api/assistant/confirm" for method, path, _ in calls)
    if screenshots:
        page.screenshot(path=screenshots / "agent-preview.png")
    preview_card.locator(".agent-confirm-btn").click()
    expect(loc("#agent-chat-status")).to_have_text("变更已应用。")
    assert ("POST", "/api/assistant/confirm", {"id": "mock-plan"}) in calls
    chat.locator("[name=message]").fill("再试一次")
    chat.locator("[type=submit]").click()
    loc(".agent-preview-card").last.locator(".agent-cancel-btn").click()
    expect(loc("#agent-chat-status")).to_have_text("已取消变更。")
    assert ("POST", "/api/assistant/cancel", {"id": "mock-plan-2"}) in calls
    chat.locator("[name=message]").fill("错误")
    chat.locator("[type=submit]").click()
    expect(loc("#agent-chat-status")).to_have_text("模拟配置错误")

    page.set_viewport_size({"width": 375, "height": 812})
    loc(".ios-tab[data-tab=timetable]").click()
    expect(loc("#schedule-add")).to_be_visible()
    expect(loc(".tt-clock-body[data-day]")).to_have_count(7)
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    assert loc("#tt-view").evaluate("(el) => el.scrollWidth > el.clientWidth")
    if screenshots:
        page.screenshot(path=screenshots / "schedule-mobile.png")
    loc(".ios-tab[data-tab=agent]").click()
    expect(loc("#agent-page")).to_be_visible()
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--static-only", action="store_true")
    options = parser.parse_args()
    html = (WEB / "index.html").read_text(encoding="utf-8")
    versions = re.findall(r'\?v=([^"]+)', html)
    assert len(versions) == 4 and len(set(versions)) == 1
    assert html.count("?v=20261217ak") == html.count("?v=") == 4
    assert "课表" not in "".join((WEB / filename).read_text(encoding="utf-8")
                               for filename in ["index.html", "app.js", "timetable.js"])
    from html.parser import HTMLParser

    class PageIds(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = []

        def handle_starttag(self, tag, attrs):
            self.ids.extend(value for name, value in attrs if name == "id")

    page_ids = PageIds()
    page_ids.feed(html)
    assert len(page_ids.ids) == len(set(page_ids.ids))
    app = (WEB / "app.js").read_text(encoding="utf-8")
    timetable = (WEB / "timetable.js").read_text(encoding="utf-8")
    for selector in re.findall(r'\$\("#((?:agent|schedule|tt)-[\w-]+)"\)', app + timetable):
        assert selector in page_ids.ids, selector
    assert 'reasons.has("schedule")' in app and "timetable.refreshSchedule()" in app
    assert "content_base64" in app and '"POST", data: { id: plan.id }' in app
    assert 'id="export-calendar"' not in html and "/api/export/ics" not in app
    assert html.index('id="tt-actions"') < html.index('id="schedule-export"') < html.index('id="tt-add"')
    assert 'id="agent-config-dialog"' in html
    assert 'id="agent-session-list"' in html
    assert 'name="key" type="password"' in html
    assert 'multiple accept=".txt,.md,.json,.csv,.ics,.pdf"' in html
    print("Schedule + Agent static contracts OK")

    if not options.static_only:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                check(browser, options.screenshots)
            finally:
                browser.close()
        print("Schedule + Agent UI OK")