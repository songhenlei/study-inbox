"""Offline Playwright UI checks for the DSH-style Agent chat page. No server or DB."""
import mimetypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parents[1] / "web"
ORIGIN = "http://localhost:18943"
NOW_ISO = "2026-12-17T14:30:00+08:00"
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

XSS_MARKDOWN = """# 周计划汇总

这是 **重要事项** 与 `inline_code` 以及 [安全链接](https://example.invalid/ok)。

- 列表项一：<script>window.__xss = 1;</script>
- 列表项二：<img src=x onerror="window.__xss = 2">

1. 有序一：<b>不要解析标签</b>
2. 有序二：[危险链接](javascript:window.__xss=3)

```js
const raw = "<script>window.__xss = 4;</script>";
```

| 课程 | 安排 |
| --- | --- |
| 线性代数 | **周五提交** |
| 数据结构 | <img src=x onerror="window.__xss=5"> |
"""


def run_checks(browser):
    from playwright.sync_api import expect

    page = browser.new_page(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
    page.clock.install(time=datetime.fromisoformat(NOW_ISO))
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    calls = []
    config = {"configured": False, "base_url": "", "model": "", "key_saved": False}
    sessions = [
        {
            "id": "s-recent",
            "title": "本周作业整理",
            "created_at": NOW_EPOCH - 900,
            "updated_at": NOW_EPOCH - 300,  # 5 分钟前
            "message_count": 2,
        },
        {
            "id": "s-today",
            "title": "上午日程安排",
            "created_at": NOW_EPOCH - 18000,
            "updated_at": NOW_EPOCH - 14400,  # 今天 10:30
            "message_count": 1,
        },
        {
            "id": "s-old",
            "title": "上周复习",
            "created_at": NOW_EPOCH - 86400 * 3,
            "updated_at": NOW_EPOCH - 86400 * 3,  # 12-14
            "message_count": 0,
        },
        {
            "id": "s-ghost",
            "title": "已失效会话",
            "created_at": NOW_EPOCH - 86400 * 4,
            "updated_at": NOW_EPOCH - 86400 * 4,
            "message_count": 0,
        },
    ]
    messages_by_session = {
        "s-recent": [
            {"role": "user", "content": "帮我看看作业", "created_at": NOW_EPOCH - 400},
            {"role": "assistant", "content": "目前有 **2 项** 待完成作业。", "created_at": NOW_EPOCH - 300},
        ],
        "s-today": [
            {"role": "user", "content": "上午有什么安排？", "created_at": NOW_EPOCH - 14400},
        ],
        "s-old": [],
    }
    next_id = [1]
    plan_seq = [0]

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
            return route.fulfill(json=[])
        if path == "/api/term":
            return route.fulfill(json=TERM)
        if path in ("/api/timetable", "/api/schedule", "/api/adapters", "/api/grades"):
            return route.fulfill(json=[])
        if path == "/api/ignore":
            return route.fulfill(json={"items": []})
        if path == "/api/online-courses":
            return route.fulfill(json={"courses": []})

        if path == "/api/assistant/config":
            if method == "PUT":
                config["base_url"] = body["base_url"]
                config["model"] = body["model"]
                if body.get("key"):
                    config["key_saved"] = True
                config["configured"] = bool(config["base_url"] and config["model"] and config["key_saved"])
            return route.fulfill(json=config)

        if path == "/api/assistant/sessions":
            if method == "POST":
                sid = f"s-new-{next_id[0]}"
                next_id[0] += 1
                title = (body or {}).get("title") or "新对话"
                row = {
                    "id": sid,
                    "title": title,
                    "created_at": NOW_EPOCH,
                    "updated_at": NOW_EPOCH,
                    "message_count": 0,
                }
                sessions.insert(0, row)
                messages_by_session[sid] = []
                return route.fulfill(status=201, json=row)
            ordered = sorted(sessions, key=lambda s: s["updated_at"], reverse=True)
            return route.fulfill(json={"sessions": ordered})

        if path.startswith("/api/assistant/sessions/"):
            sid = path.rsplit("/", 1)[1]
            if sid == "s-ghost":
                return route.fulfill(status=404, json={"detail": "会话不存在"})
            row = next((s for s in sessions if s["id"] == sid), None)
            if not row:
                return route.fulfill(status=404, json={"detail": "会话不存在"})
            if method == "GET":
                return route.fulfill(json={**row, "messages": messages_by_session.get(sid, [])})
            if method == "PATCH":
                row["title"] = body["title"].strip()
                row["updated_at"] = NOW_EPOCH
                return route.fulfill(json=row)
            if method == "DELETE":
                sessions.remove(row)
                messages_by_session.pop(sid, None)
                return route.fulfill(json={"deleted": True})

        if path == "/api/assistant/chat":
            assert "history" not in body, f"frontend must not send history: {body}"
            sid = body["session_id"]
            msg = body.get("message", "")
            row = next((s for s in sessions if s["id"] == sid), None)
            if not row:
                return route.fulfill(status=404, json={"detail": "会话不存在"})
            msg = msg.replace("sk-secret-never-echo", "[已隐藏]")
            if msg == "触发失败":
                return route.fulfill(status=422, json={"detail": {"message": "模拟接口错误"}})

            plan_seq[0] += 1
            if msg == "测试安全渲染":
                reply = XSS_MARKDOWN
                pending = None
            elif msg == "触发冲突预览":
                reply = "已生成冲突测试方案。"
                pending = {
                    "id": f"plan-conflict-{plan_seq[0]}",
                    "summary": "更新冲突日程",
                    "operations": [{"op": "schedule.update", "id": 99}],
                }
            else:
                reply = f"收到：{msg}"
                pending = {
                    "id": f"plan-{plan_seq[0]}",
                    "summary": f"应用「{msg[:20]}」的变更",
                    "operations": [{"op": "schedule.add", "title": "明天下午讨论"}],
                }
            messages_by_session.setdefault(sid, []).extend([
                {"role": "user", "content": msg, "created_at": NOW_EPOCH},
                {"role": "assistant", "content": reply, "created_at": NOW_EPOCH},
            ])
            row["updated_at"] = NOW_EPOCH
            row["message_count"] = len(messages_by_session[sid])
            if row["title"] == "新对话" and msg:
                row["title"] = msg[:16]
            return route.fulfill(json={
                "reply": reply, "pending": pending, "session_id": sid, "title": row["title"],
                "user_message": msg, "filenames": [file["name"] for file in body.get("files", [])],
            })

        if path == "/api/assistant/confirm":
            if body["id"].startswith("plan-conflict-"):
                return route.fulfill(status=409, json={"detail": {"message": "数据版本冲突，请先刷新"}})
            return route.fulfill(json={"ok": True, "revision": 42})

        if path == "/api/assistant/cancel":
            return route.fulfill(json={"cancelled": True})

        return route.fulfill(json=[])

    page.route("**/*", route_mock)
    page.goto(ORIGIN + "/web/")
    assert page.locator(".agent-note").count() == 0
    loc = page.locator

    # 1. Open Agent tab: check unconfigured banner, badge, session list, relative times, and auto-selected first session
    loc(".side-item[data-tab=agent]").click()
    expect(loc("#agent-page")).to_be_visible()
    expect(loc("#agent-config-badge")).to_have_text("未配置")
    expect(loc("#agent-unconfigured-banner")).to_be_visible()
    expect(loc(".agent-session-item")).to_have_count(4)
    expect(loc(".agent-session-item").nth(0)).to_contain_text("本周作业整理")
    expect(loc(".agent-session-item").nth(0)).to_contain_text("5 分钟前")
    expect(loc(".agent-session-item").nth(1)).to_contain_text("今天 10:30")
    expect(loc(".agent-session-item").nth(2)).to_contain_text("12-14")
    expect(loc("#agent-messages")).to_contain_text("帮我看看作业")
    expect(loc("#agent-messages strong", has_text="2 项")).to_have_count(1)

    # 2. Configure model from inline "去配置" button; key never echoed; empty key preserves saved key
    loc("#agent-open-config-inline").click()
    expect(loc("#agent-config-dialog")).to_be_visible()
    expect(loc("#agent-key-saved")).to_be_hidden()
    loc("#agent-config-form [name=base_url]").fill("https://api.example.invalid/v1")
    loc("#agent-config-form [name=model]").fill("deepseek-flash")
    loc("#agent-config-form [name=key]").fill("sk-secret-never-echo")
    loc("#agent-config-form [type=submit]").click()
    expect(loc("#agent-config-status")).to_have_text("配置已保存。")
    expect(loc("#agent-config-form [name=key]")).to_have_value("")
    expect(loc("#agent-key-saved")).to_be_visible()
    assert "sk-secret-never-echo" not in page.content()
    expect(loc("#agent-config-badge")).to_have_text("deepseek-flash · 已配置")
    expect(loc("#agent-unconfigured-banner")).to_be_hidden()
    loc("#agent-config-close").click()

    # Re-open via gear button, update model leaving key blank -> PUT omits key
    loc("#agent-settings-btn").click()
    loc("#agent-config-form [name=model]").fill("deepseek-v3")
    loc("#agent-config-form [type=submit]").click()
    expect(loc("#agent-config-status")).to_have_text("配置已保存。")
    expect(loc("#agent-config-badge")).to_have_text("deepseek-v3 · 已配置")
    put_calls = [body for m, p, body in calls if m == "PUT" and p == "/api/assistant/config"]
    assert put_calls[-1] == {"base_url": "https://api.example.invalid/v1", "model": "deepseek-v3"}
    loc("#agent-config-form [name=base_url]").fill("https://api-other.example.invalid/v1")
    loc("#agent-config-form [type=submit]").click()
    expect(loc("#agent-config-status")).to_have_text("请为当前服务重新填写 API Key。")
    expect(loc("#agent-config-form [name=key]")).to_be_focused()
    assert sum(1 for m, p, _ in calls if m == "PUT" and p == "/api/assistant/config") == len(put_calls)
    loc("#agent-config-form [name=base_url]").fill("https://api.example.invalid/v2")
    loc("#agent-config-form [type=submit]").click()
    expect(loc("#agent-config-status")).to_have_text("配置已保存。")
    loc("#agent-config-close").click()

    # 3. Switch sessions & graceful 404 handling
    loc(".agent-session-item[data-session-id='s-today']").click()
    expect(loc("#agent-messages")).to_contain_text("上午有什么安排？")
    expect(loc("#agent-session-title")).to_have_text("上午日程安排")

    loc(".agent-session-item[data-session-id='s-ghost']").click()
    expect(loc("#agent-chat-status")).to_contain_text("不存在")
    expect(loc(".agent-session-item[data-session-id='s-ghost']")).to_have_count(0)

    # 4. Create new session, check welcome & prompt chip & focus
    loc("#agent-new-session").click()
    expect(loc(".agent-welcome")).to_be_visible()
    expect(loc("#agent-input")).to_be_focused()
    loc(".agent-prompt-chip").first.click()
    expect(loc("#agent-input")).to_have_value("帮我看看这周还有什么作业")

    # 5. IME composition Enter and Shift+Enter must NOT send; plain Enter sends
    loc("#agent-input").fill("第一行")
    loc("#agent-input").press("Shift+Enter")
    loc("#agent-input").type("第二行")
    expect(loc("#agent-input")).to_have_value("第一行\n第二行")
    chat_count_before = sum(1 for m, p, _ in calls if m == "POST" and p == "/api/assistant/chat")
    loc("#agent-input").dispatch_event("compositionstart")
    loc("#agent-input").dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    loc("#agent-input").dispatch_event("compositionend")
    assert sum(1 for m, p, _ in calls if m == "POST" and p == "/api/assistant/chat") == chat_count_before

    # 6. Attachments: add two files, remove one chip, send via Enter
    loc("#agent-files").set_input_files([
        {"name": "keep.txt", "mimeType": "text/plain", "buffer": b"hello"},
        {"name": "drop.md", "mimeType": "text/markdown", "buffer": b"# drop"},
    ])
    expect(loc(".agent-file-chip")).to_have_count(2)
    loc(".agent-file-chip", has_text="drop.md").locator(".agent-file-chip-remove").click()
    expect(loc(".agent-file-chip")).to_have_count(1)

    loc("#agent-input").fill("安排日程")
    loc("#agent-input").press("Enter")
    expect(loc("#agent-messages")).to_contain_text("收到：安排日程")
    expect(loc("#agent-messages")).to_contain_text("附件 · keep.txt")
    expect(loc(".agent-file-chip")).to_have_count(0)
    last_chat = [body for m, p, body in calls if m == "POST" and p == "/api/assistant/chat"][-1]
    assert last_chat["session_id"] == "s-new-1"
    assert "history" not in last_chat
    assert last_chat["files"] == [{"name": "keep.txt", "content_base64": "aGVsbG8="}]

    # 7. Pending preview card: confirm -> applied + refreshes schedule/timetable/tasks
    card = loc(".agent-preview-card").last
    expect(card).to_be_visible()
    expect(card).to_contain_text("应用「安排日程」的变更")
    refresh_before = sum(1 for m, p, _ in calls if m == "GET" and p == "/api/tasks")
    card.locator(".agent-confirm-btn").click()
    expect(card).to_have_attribute("data-state", "applied")
    expect(card.locator(".agent-preview-badge")).to_have_text("已应用")
    expect(loc("#agent-chat-status")).to_have_text("变更已应用。")
    assert sum(1 for m, p, _ in calls if m == "GET" and p == "/api/tasks") > refresh_before

    # Cancel flow
    loc("#agent-input").fill("待取消操作")
    loc("#agent-send").click()
    card2 = loc(".agent-preview-card").last
    expect(card2).to_be_visible()
    card2.locator(".agent-cancel-btn").click()
    expect(card2).to_have_attribute("data-state", "cancelled")
    expect(card2.locator(".agent-preview-badge")).to_have_text("已取消")
    expect(loc("#agent-chat-status")).to_have_text("已取消变更。")

    # Confirm failure (409 conflict)
    loc("#agent-input").fill("触发冲突预览")
    loc("#agent-send").click()
    card3 = loc(".agent-preview-card").last
    card3.locator(".agent-confirm-btn").click()
    expect(card3).to_have_attribute("data-state", "failed")
    expect(card3).to_contain_text("数据版本冲突，请先刷新")

    # Switching sessions clears old pending card
    loc("#agent-input").fill("未确认的预览")
    loc("#agent-send").click()
    expect(loc(".agent-preview-card[data-state='pending']")).to_have_count(1)
    loc(".agent-session-item[data-session-id='s-recent']").click()
    expect(loc(".agent-preview-card")).to_have_count(0)
    loc(".agent-session-item[data-session-id='s-new-1']").click()
    expect(loc(".agent-preview-card")).to_have_count(0)
    expect(loc("#agent-messages")).to_contain_text("未确认的预览")

    # 8. Safe Markdown rendering & XSS defense
    loc("#agent-input").fill("测试安全渲染")
    loc("#agent-send").click()
    expect(loc("#agent-messages h1")).to_have_text("周计划汇总")
    expect(loc("#agent-messages ul li")).to_have_count(2)
    expect(loc("#agent-messages ol li")).to_have_count(2)
    expect(loc("#agent-messages .agent-code-block code")).to_contain_text("<script>window.__xss = 4;</script>")
    expect(loc("#agent-messages .agent-md-table tbody tr")).to_have_count(2)
    safe_link = loc("#agent-messages a", has_text="安全链接")
    expect(safe_link).to_have_attribute("href", "https://example.invalid/ok")
    expect(safe_link).to_have_attribute("target", "_blank")
    expect(safe_link).to_have_attribute("rel", "noopener noreferrer")
    # XSS assertions: zero script/img/b/javascript: tags, text rendered literally, window.__xss untouched
    expect(loc("#agent-messages script")).to_have_count(0)
    expect(loc("#agent-messages img")).to_have_count(0)
    expect(loc("#agent-messages b")).to_have_count(0)
    expect(loc("#agent-messages a[href^='javascript:']")).to_have_count(0)
    expect(loc("#agent-messages")).to_contain_text("<script>window.__xss = 1;</script>")
    expect(loc("#agent-messages")).to_contain_text('<img src=x onerror="window.__xss = 2">')
    expect(loc("#agent-messages")).to_contain_text("[危险链接](javascript:window.__xss=3)")
    assert page.evaluate("window.__xss === undefined")

    # 9. Rename session via sidebar inline input AND header title
    s_item = loc(".agent-session-item[data-session-id='s-new-1']")
    s_item.hover()
    s_item.locator("[data-action=rename]").click()
    rename_input = s_item.locator(".agent-session-rename-input")
    rename_input.fill("侧栏改名会话")
    rename_input.press("Enter")
    expect(loc("#agent-session-title")).to_have_text("侧栏改名会话")
    expect(s_item).to_contain_text("侧栏改名会话")

    loc("#agent-session-title").click()
    expect(loc("#agent-title-input")).to_be_visible()
    loc("#agent-title-input").fill("头部改名会话")
    loc("#agent-title-input").press("Enter")
    expect(loc("#agent-session-title")).to_have_text("头部改名会话")
    expect(s_item).to_contain_text("头部改名会话")

    # 10. Reload page and verify GET /api/assistant/sessions restores session & messages cleanly
    page.reload()
    loc(".side-item[data-tab=agent]").click()
    expect(loc("#agent-session-title")).to_have_text("头部改名会话")
    expect(loc("#agent-messages")).to_contain_text("周计划汇总")
    expect(loc(".agent-preview-card")).to_have_count(0)

    # 11. Delete sessions down to empty state, then send auto-creates session
    while loc(".agent-session-item").count() > 0:
        first_item = loc(".agent-session-item").first
        first_item.hover()
        page.once("dialog", lambda d: d.accept())
        first_item.locator("[data-action=delete]").click()
        page.wait_for_timeout(50)
    expect(loc("#agent-session-empty")).to_be_visible()
    expect(loc("#agent-session-empty")).to_contain_text("还没有会话")
    expect(loc(".agent-welcome")).to_be_visible()

    loc("#agent-input").fill("空状态首条消息 sk-secret-never-echo")
    loc("#agent-send").click()
    expect(loc(".agent-session-item")).to_have_count(1)
    expect(loc("#agent-messages")).to_contain_text("收到：空状态首条消息 [已隐藏]")
    expect(loc("#agent-messages")).not_to_contain_text("sk-secret-never-echo")

    # 12. Narrow screen (390px and 375px): drawer toggle + zero horizontal overflow
    for width, height in [(390, 844), (375, 812)]:
        page.set_viewport_size({"width": width, "height": height})
        expect(loc("#agent-sidebar-toggle")).to_be_visible()
        assert page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth && document.documentElement.scrollWidth <= innerWidth"
        ), f"root overflow at {width}px"
        assert loc("#agent-workspace").evaluate("(el) => el.scrollWidth <= el.clientWidth"), f"workspace overflow at {width}px"
        assert loc(".agent-chat-header").evaluate("(el) => el.scrollWidth <= el.clientWidth"), f"header overflow at {width}px"
        assert loc(".agent-composer-wrap").evaluate("(el) => el.scrollWidth <= el.clientWidth"), f"composer overflow at {width}px"
        loc("#agent-sidebar-toggle").click()
        expect(loc("#agent-workspace")).to_have_class("agent-workspace is-drawer-open")
        expect(loc("#agent-sidebar-toggle")).to_have_attribute("aria-expanded", "true")
        expect(loc("#agent-new-session")).to_be_visible()
        loc("#agent-drawer-close").click()
        expect(loc("#agent-workspace")).not_to_have_class("agent-workspace is-drawer-open")
        assert page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth && document.documentElement.scrollWidth <= innerWidth"
        ), f"root overflow after close at {width}px"

    assert not errors, f"page errors: {errors}"
    page.close()

    # 13. Pure Python mode (501 / 404 / X-Study-Inbox-Assistant: 0) hides composer & shows clear gateway notice
    for mode, tasks_headers, assistant_status, assistant_body in (
        ("lan-header-501", {"X-Study-Inbox-Assistant": "0"}, 501, {"detail": {"code": "assistant_unavailable", "message": "内置 Agent 仅在桌面网关可用"}}),
        ("legacy-404", {}, 404, {"detail": "Not Found"}),
    ):
        py_page = browser.new_page(viewport={"width": 390, "height": 844}, timezone_id="Asia/Shanghai")
        py_errors = []
        py_page.on("pageerror", lambda err: py_errors.append(str(err)))

        def make_py_route(hdrs, st, bd):
            def py_route(route):
                path = urlsplit(route.request.url).path
                if path.startswith("/web/"):
                    filename = path.removeprefix("/web/") or "index.html"
                    file = WEB / filename
                    return route.fulfill(path=file, content_type=mimetypes.guess_type(file)[0]) if file.is_file() else route.fulfill(status=404)
                if path == "/api/events":
                    return route.fulfill(content_type="text/event-stream", body=": ready\n\n")
                if path == "/api/tasks":
                    return route.fulfill(json=[], headers=hdrs)
                if path in ("/api/timetable", "/api/schedule", "/api/adapters", "/api/grades"):
                    return route.fulfill(json=[])
                if path == "/api/ignore":
                    return route.fulfill(json={"items": []})
                if path == "/api/online-courses":
                    return route.fulfill(json={"courses": [], "generated_at": None})
                if path.startswith("/api/assistant/"):
                    return route.fulfill(status=st, json=bd)
                return route.fulfill(status=404, json={"detail": "Not Found"})
            return py_route

        py_page.route("**/*", make_py_route(tasks_headers, assistant_status, assistant_body))
        py_page.goto(ORIGIN + "/web/", wait_until="domcontentloaded")
        expect(py_page.locator(".ios-tab[data-tab='agent']")).to_be_visible()
        py_page.locator(".ios-tab[data-tab='agent']").click()
        expect(py_page.locator("#agent-unavailable")).to_be_visible()
        expect(py_page.locator("#agent-unavailable")).to_contain_text("内置 Agent 仅在桌面网关可用")
        expect(py_page.locator("#agent-workspace")).not_to_be_visible()
        assert "当前会话不存在" not in py_page.locator("#agent-page").inner_text(), mode
        assert not py_errors, f"pure python {mode} errors: {py_errors}"
        py_page.close()


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            run_checks(browser)
        finally:
            browser.close()
    print("Agent chat UI OK (13 scenario groups passed)")
