"""Offline Playwright UI regression checks for Round-3 frontend audit fixes (FB). No server or DB."""
import mimetypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parents[1] / "web"
ORIGIN = "http://localhost:18944"
NOW_ISO = "2026-12-16T10:00:00+08:00"
NOW_EPOCH = int(datetime.fromisoformat(NOW_ISO).timestamp())

TERM = dict(
    configured=True,
    manual=True,
    start="2026-12-14",
    weeks=18,
    duration=45,
    times=[
        "08:00", "08:55", "09:55", "10:50", "11:45", "13:30",
        "14:25", "15:20", "16:15", "18:30", "19:25", "20:20",
    ],
)


def run_checks(browser):
    from playwright.sync_api import expect

    page = browser.new_page(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
    page.clock.install(time=datetime.fromisoformat(NOW_ISO))
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    calls = []
    open_calls = []
    sync_calls = []
    login_status = {"state": "waiting"}
    tasks = [
        dict(id="hw-done-1", source="chaoxing", type="homework", title="已完成作业A", course="高等数学",
             due_at="2026-12-20T23:59:00", status="done", url="https://example.invalid/hw1",
             url_kind="detail", source_state="ok"),
        dict(id="hw-done-2", source="manual", type="homework", title="已完成作业B", course="线性代数",
             due_at=None, status="done", url=None, url_kind="none", source_state="manual"),
        dict(id="ex-upcoming", source="jw", type="exam", title="高数期末", course="高等数学",
             start_at="2026-12-18T09:00:00", due_at="2026-12-18T11:00:00", status="todo",
             url="https://example.invalid/exam-jw", url_kind="notice", source_state="ok"),
        dict(id="ex-ended-1", source="jw", type="exam", title="线代期中", course="线性代数",
             start_at="2026-12-10T09:00:00", due_at="2026-12-10T11:00:00", status="todo",
             url="https://example.invalid/exam-old1", url_kind="notice", source_state="ok"),
        dict(id="ex-ended-2", source="jw", type="exam", title="英语口试", course="大学英语",
             start_at="2026-12-11T09:00:00", due_at="2026-12-11T11:00:00", status="done",
             url="https://example.invalid/exam-old2", url_kind="notice", source_state="ok"),
    ]
    adapters = [
        {
            "platform": "jw",
            "label": "教务",
            "logged_in": True,
            "sync": {"state": "needs_vpn", "count": 0},
        },
        {
            "platform": "chaoxing",
            "label": "学习通",
            "logged_in": True,
            "sync": {"state": "ok", "count": 2},
        },
    ]
    ignored_items = [
        {"kind": "task", "ref": "hw-ign-1", "title": "被忽略作业", "course": "大学物理"},
    ]
    events = [
        {
            "id": 10,
            "title": "跨周通宵自习",
            "start_at": "2026-12-20T22:00:00",
            "end_at": "2026-12-21T02:00:00",
            "location": "图书馆",
            "note": "跨周测试",
        },
    ]
    next_event_id = [11]
    sessions = [
        {"id": "s1", "title": "会话一", "created_at": NOW_EPOCH - 600, "updated_at": NOW_EPOCH - 600, "message_count": 1},
        {"id": "s2", "title": "会话二", "created_at": NOW_EPOCH - 900, "updated_at": NOW_EPOCH - 900, "message_count": 1},
    ]
    config = {"configured": False, "base_url": "", "model": "", "key_saved": False}
    hold_session_s2 = [False]
    release_s2 = []
    hold_config_put = [False]
    release_config_put = []
    fail_tasks = [False]

    def route_mock(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(ORIGIN + "/"):
            errors.append("unexpected origin: " + req.url)
            return route.abort()
        if path.startswith("/web/"):
            filename = path.removeprefix("/web/") or "index.html"
            file = WEB / filename
            return route.fulfill(path=file, content_type=mimetypes.guess_type(file)[0]) if file.is_file() else route.fulfill(status=404)

        body = req.post_data_json if req.post_data else None
        method = req.method
        calls.append((method, path, body))

        if path == "/api/events":
            return route.fulfill(content_type="text/event-stream", body=": ready\n\n")
        if path == "/api/tasks":
            if fail_tasks[0]:
                return route.abort("failed")
            return route.fulfill(json=tasks)
        if path == "/api/adapters":
            return route.fulfill(json=adapters)
        if path == "/api/login/jw" and method == "POST":
            return route.fulfill(json={"started": True, "attempt": 123})
        if path == "/api/login/jw/status":
            return route.fulfill(json=login_status)
        if path.startswith("/api/sync/") and method == "POST":
            plat = path.rsplit("/", 1)[1]
            sync_calls.append(plat)
            return route.fulfill(json={"platform": plat, "synced": 1})
        if path == "/api/open" and method == "POST":
            open_calls.append(body)
            return route.fulfill(json={"opened": True})
        if path == "/api/ignore":
            if method == "DELETE":
                ignored_items.clear()
                return route.fulfill(json={"removed": 1})
            return route.fulfill(json={"items": list(ignored_items)})
        if path == "/api/grades":
            return route.fulfill(json=[{"source": "jw", "course": "高等数学", "score": 92, "gpa": "4.2", "credit": "4.0"}])
        if path == "/api/academic-summary":
            return route.fulfill(json={"source": "jw", "summary": {
                "gpa": "4.00", "earned_credits": "20", "required_credits": "160", "scope": "全部", "fetched_at": "2026-12-16T09:00:00",
            }})
        if path == "/api/innovation-credits":
            return route.fulfill(json={"source": "jw", "items": [], "status": "ok", "fetched_at": "2026-12-16T09:00:00"})
        if path == "/api/online-courses":
            return route.fulfill(json={"courses": []})
        if path == "/api/term":
            return route.fulfill(json=TERM)
        if path == "/api/timetable":
            return route.fulfill(json=[])
        if path == "/api/timetable/import" and method == "POST":
            return route.fulfill(status=422, json={"detail": [{"msg": "第 1 行格式无效"}]})
        if path == "/api/schedule":
            if method == "POST":
                ev = dict(body, id=next_event_id[0])
                next_event_id[0] += 1
                events.append(ev)
                return route.fulfill(status=201, json=ev)
            return route.fulfill(json=events)
        if path == "/api/assistant/config":
            if method == "PUT":
                if hold_config_put[0]:
                    release_config_put.append((route, body))
                    return
                config.update(base_url=body["base_url"], model=body["model"], key_saved=True, configured=True)
            return route.fulfill(json=config)
        if path == "/api/assistant/sessions":
            return route.fulfill(json={"sessions": sessions})
        if path == "/api/assistant/sessions/s1":
            return route.fulfill(json={
                **sessions[0],
                "messages": [
                    {"role": "assistant", "content": "请参考 https://example.invalid/doc；谢谢。\n路径：https://example.invalid/课程/01\n域名：https://例子.example/intro"},
                ],
            })
        if path == "/api/assistant/sessions/s2":
            if hold_session_s2[0]:
                release_s2.append(route)
                return
            return route.fulfill(json={
                **sessions[1],
                "messages": [{"role": "user", "content": "第二会话内容"}],
            })
        if path == "/api/assistant/chat":
            return route.fulfill(json={"reply": "ok", "session_id": body.get("session_id"), "pending": None})
        return route.fulfill(json=[])

    page.route("**/*", route_mock)
    page.goto(ORIGIN + "/web/")
    loc = page.locator

    # 1. Homework: default unsubmitted is empty, flipping "显示已完成" ON auto-switches to "全部" and shows done items
    expect(loc("#inbox .empty")).to_contain_text("没有未交的任务")
    expect(loc("#done-count")).to_have_text("2")
    loc(".toggle-track").click()
    expect(loc('[data-filter="all"]')).to_have_class("filter-btn is-active")
    expect(loc("#inbox .card")).to_have_count(2)
    # Turn toggleDone OFF again -> empty state should not say "切到「全部」" when already on 全部
    loc(".toggle-track").click()
    expect(loc("#inbox .empty")).to_contain_text("打开「显示已完成」")
    expect(loc("#inbox .empty")).not_to_contain_text("切到「全部」")

    # 2. Exam: "全部" count matches visible list when showDone is false (1, not 3); flipping "显示已考完" ON shows all 3
    loc('.side-item[data-tab="exam"]').click()
    expect(loc('[data-count="all"]')).to_have_text("1")
    expect(loc('[data-count="unsubmitted"]')).to_have_text("1")
    expect(loc("#inbox .card")).to_have_count(1)
    loc('[data-filter="unsubmitted"]').click()
    loc(".toggle-track").click()
    expect(loc('[data-filter="all"]')).to_have_class("filter-btn is-active")
    expect(loc('[data-count="all"]')).to_have_text("3")
    expect(loc("#inbox .card")).to_have_count(3)

    # 3. Timetable: Exam detail dialog open button triggers POST /api/open
    loc('.side-item[data-tab="timetable"]').click()
    expect(loc(".tt-exam-block")).to_have_count(1)
    loc(".tt-exam-block").click()
    expect(loc("#schedule-exam")).to_be_visible()
    loc("#schedule-exam .card-open-link").click()
    page.wait_for_function("() => true")
    assert open_calls == [{"platform": "jw", "url": "https://example.invalid/exam-jw"}], open_calls
    loc("#schedule-exam [data-tt-close]").click()

    # 4. Cross-week schedule event: Sunday stops at 24:00 (no 25:00/26:00), Week 2 Monday shows 00:00–02:00
    expect(loc(".tt-schedule-block")).to_contain_text("22:00–24:00")
    expect(loc(".tt-hour").last).to_have_text("24:00")
    expect(loc("#tt-summary")).to_contain_text("1 项日程")
    expect(loc("#tt-summary")).to_contain_text("1 场考试")
    loc("#tt-next").click()
    expect(loc("#tt-week-title")).to_have_text("第 2 周")
    expect(loc(".tt-schedule-block")).to_contain_text("00:00–02:00")
    expect(loc(".tt-hour").first).to_have_text("00:00")
    loc("#tt-prev").click()
    expect(loc("#tt-week-title")).to_have_text("第 1 周")

    # 5. Adding a schedule event for Week 2 auto-jumps to Week 2 & focuses title on open
    loc("#schedule-add").click()
    expect(loc('#schedule-form [name="title"]')).to_be_focused()
    loc('#schedule-form [name="title"]').fill("第二周研讨")
    loc('#schedule-form [name="start_at"]').fill("2026-12-22T14:00")
    loc('#schedule-form [name="end_at"]').fill("2026-12-22T15:00")
    loc('#schedule-form [type="submit"]').click()
    expect(loc("#schedule-editor")).not_to_be_visible()
    expect(loc("#tt-week-title")).to_have_text("第 2 周")
    expect(loc(".tt-schedule-block", has_text="第二周研讨")).to_be_visible()

    # Adding an event outside term weeks shows clear toast hint
    loc("#schedule-add").click()
    loc('#schedule-form [name="title"]').fill("学期外日程")
    loc('#schedule-form [name="start_at"]').fill("2026-11-01T10:00")
    loc('#schedule-form [name="end_at"]').fill("2026-11-01T11:00")
    loc('#schedule-form [type="submit"]').click()
    expect(loc("#toast-region")).to_contain_text("不在当前学期周次内")

    # 6. Timetable import structured 422 error renders readable message (not [object Object])
    loc('#tt-actions [data-tt-import]').click()
    loc('[data-tt-mode="text"]').click()
    loc("#tt-text").fill("周一 线性代数 (1-2节)1-16周")
    loc('#tt-import-form [type="submit"]').click()
    expect(loc("#tt-import .tt-error")).to_have_text("第 1 行格式无效")
    loc("#tt-import [data-tt-close]").click()

    # 7. Settings: needs_vpn status shown properly + re-login "已完成登录" button works immediately
    loc('.side-item[data-tab="settings"]').click()
    jw_card = loc(".settings-card", has_text="教务")
    expect(jw_card).to_contain_text("校园网")
    expect(jw_card.locator(".settings-status")).to_have_class("card-meta settings-status is-error")
    jw_card.get_by_role("button", name="重新登录").click()
    done_btn = jw_card.get_by_role("button", name="已完成登录")
    expect(done_btn).to_be_visible()
    done_btn.click()
    # Immediate confirmation should trigger sync without advancing the 3s timer
    page.wait_for_timeout(150)
    assert "jw" in sync_calls, f"expected immediate jw sync, got {sync_calls}"
    sync_count = len(sync_calls)
    jw_card.get_by_role("button", name="重新登录").click()
    expect(jw_card.get_by_role("button", name="已完成登录")).to_be_visible()
    login_status.update(state="failed", detail="登录窗口已关闭，请重新打开并完成登录")
    expect(jw_card).to_contain_text("登录窗口已关闭", timeout=4500)
    assert len(sync_calls) == sync_count

    # 8. Ignored tab restore removes card cleanly without stale flash
    loc('.side-item[data-tab="ignored"]').click()
    expect(loc(".ignored-card")).to_have_count(1)
    loc(".ignored-restore").click()
    expect(loc("#inbox .empty")).to_be_visible()

    # 9. Grades CSS variables resolved (no undefined --secondary fallback to black #1c1c1e)
    loc('.side-item[data-tab="grades"]').click()
    expect(loc(".grade-summary-metric").first).to_have_css("color", "rgb(103, 107, 120)")

    # 10. Agent page: clickable config badge, busy dialog ESC guard, sessionLoading guard, Chinese URL punctuation, drawer ESC
    loc('.side-item[data-tab="agent"]').click()
    expect(loc("#agent-messages a", has_text="https://example.invalid/doc")).to_have_attribute("href", "https://example.invalid/doc")
    expect(loc("#agent-messages a", has_text="https://example.invalid/课程/01")).to_have_count(1)
    expect(loc("#agent-messages a", has_text="https://例子.example/intro")).to_have_count(1)
    loc("#agent-config-badge").click()
    expect(loc("#agent-config-dialog")).to_be_visible()
    hold_config_put[0] = True
    loc('#agent-config-form [name="base_url"]').fill("https://api.example.invalid/v1")
    loc('#agent-config-form [name="model"]').fill("test-model")
    loc('#agent-config-form [name="key"]').fill("sk-test")
    loc('#agent-config-form [type="submit"]').click()
    expect(loc("#agent-config-close")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(loc("#agent-config-dialog")).to_be_visible()
    route_cfg, body_cfg = release_config_put.pop()
    hold_config_put[0] = False
    config.update(base_url=body_cfg["base_url"], model=body_cfg["model"], key_saved=True, configured=True)
    route_cfg.fulfill(json=config)
    expect(loc("#agent-config-status")).to_have_text("配置已保存。")
    loc("#agent-config-close").click()

    # Session loading blocks chat submit until loaded
    hold_session_s2[0] = True
    loc(".agent-session-item[data-session-id='s2']").click()
    expect(loc("#agent-send")).to_be_disabled()
    chat_calls_before = sum(1 for m, p, _ in calls if p == "/api/assistant/chat")
    loc("#agent-input").fill("加载中尝试发送")
    loc("#agent-input").press("Enter")
    page.wait_for_timeout(100)
    assert sum(1 for m, p, _ in calls if p == "/api/assistant/chat") == chat_calls_before
    s2_route = release_s2.pop()
    hold_session_s2[0] = False
    s2_route.fulfill(json={**sessions[1], "messages": [{"role": "user", "content": "第二会话内容"}]})
    expect(loc("#agent-messages")).to_contain_text("第二会话内容")
    expect(loc("#agent-send")).to_be_enabled()

    # Narrow screen (375px): drawer opens and closes on Escape with focus restored
    page.set_viewport_size({"width": 375, "height": 812})
    loc("#agent-sidebar-toggle").click()
    expect(loc("#agent-workspace")).to_have_class("agent-workspace is-drawer-open")
    page.keyboard.press("Escape")
    expect(loc("#agent-workspace")).not_to_have_class("agent-workspace is-drawer-open")
    expect(loc("#agent-sidebar-toggle")).to_be_focused()

    # 11. Same-origin network error toast omits empty parentheses "（）"
    loc('.ios-tab[data-tab="homework"]').click()
    fail_tasks[0] = True
    page.evaluate("() => loadTasks()")
    expect(loc("#toast-region")).to_contain_text("无法连接本地服务，已保留上次渲染的事务列表。")
    assert "（）" not in loc("#toast-region").inner_text()

    assert not errors, f"page errors: {errors}"
    page.close()


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            run_checks(browser)
        finally:
            browser.close()
    print("Audit web UI regression checks OK (11 scenario groups passed)")
