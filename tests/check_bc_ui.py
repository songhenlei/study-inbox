"""离线手机视口验收。运行 python -m tests.check_bc_ui，所有请求由本进程的 TestClient 响应。"""
import gc
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright


ORIGIN = "http://192.168.1.23:8789"


def check(page, client, store):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def route_local(route):
        request = route.request
        path = urlsplit(request.url).path
        if (not request.url.startswith(ORIGIN + "/") or request.method == "PATCH"
                or path.startswith(("/api/login/", "/api/open", "/api/sync/"))):
            errors.append(f"意外请求 {request.method} {path}")
            return route.abort()
        if path == "/api/adapters":
            return route.fulfill(json=[{"platform": "mooc", "label": "中国大学MOOC", "logged_in": False}])
        # TestClient 会等响应结束，SSE 只取首帧，让页面其余请求能继续执行。
        url = request.url + "?once=1" if path == "/api/events" else request.url
        response = client.request(request.method, url, content=request.post_data_buffer,
                                  headers={"Origin": ORIGIN, "Content-Type": "application/json"})
        route.fulfill(status=response.status_code, body=response.content,
                      content_type=response.headers["content-type"])

    page.route("**/*", route_local)
    page.clock.install(time=datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc))
    page.goto(ORIGIN + "/web/")
    loc = page.locator
    expect(loc("#inbox .empty")).to_contain_text("还没有作业或考试")
    expect(loc("#login-banner button")).to_be_disabled()
    loc(".ios-tab[data-tab=settings]").click()
    expect(loc(".settings-card button")).to_be_disabled()
    loc(".ios-tab[data-tab=course]").click()
    expect(loc("#inbox .empty")).to_contain_text("还没有含视频或测验的网课")
    loc(".ios-tab[data-tab=exam]").click()
    expect(loc("#inbox .empty")).to_contain_text("还没有考试")

    exam = dict(source="jw", native_id="exam", type="exam", title="期末", status="todo", source_state="ok",
                url_kind="notice", url="https://example.invalid/exam", due_at="2026-12-16T10:02")
    store.upsert(dict(exam, start_at="2026-12-16T10:01"))
    await_load = "() => loadTasks()"
    page.evaluate(await_load)
    expect(loc(".card-meta .badge")).to_have_text("待考")
    store.upsert(dict(exam, start_at="2026-12-16T09:00"))
    page.evaluate(await_load)
    expect(loc(".card-meta .badge")).to_have_text("正在进行")
    expect(loc("a.card-open-link")).to_have_attribute("rel", "noopener noreferrer")
    expect(loc("a.card-open-link")).to_have_attribute("target", "_blank")
    page.clock.fast_forward(130_000)
    expect(loc("#inbox .empty")).to_contain_text("没有待考的考试")
    expect(loc("[data-count=unsubmitted]")).to_have_text("0")
    loc("[data-reset-filter]").click()
    expect(loc(".card-meta .badge")).to_have_text("已结束")
    expect(loc("#toggle-done")).to_be_checked()
    loc(".toggle-track").click()
    expect(loc("#inbox .empty")).to_contain_text("已结束的考试先收起来了")
    loc("[data-filter=all]").click()
    expect(loc("#toggle-done")).not_to_be_checked()
    expect(loc("#inbox .empty")).to_contain_text("已结束的考试先收起来了")
    loc("[data-filter=week]").click()
    expect(loc("[data-count=week]")).to_have_text("0")
    expect(loc("#inbox .empty")).to_contain_text("未来 7 天没有考试")
    expect(loc("#inbox .empty")).not_to_contain_text("打开「显示历史」")

    loc("[data-filter=unsubmitted]").click()
    loc(".header-actions [data-import]").click()
    loc("#paste-text").fill("口语考试 2026-12-16")
    loc("#parse-form button").click()
    expect(loc("#draft-hint")).to_contain_text("2026-12-16")
    loc("#draft-form button").click()
    expect(loc(".card-meta .countdown")).to_have_text("2026-12-16 · 具体时间未定")
    expect(loc("[data-count=week]")).to_have_text("0")
    loc("[data-view=course]").click()
    expect(loc(".course-ignore")).to_have_count(0)
    loc(".ios-tab[data-tab=homework]").click()
    for source in ("chaoxing", "yuketang", "mooc"):
        url = f"https://example.invalid/{source}"
        store.upsert(dict(exam, source=source, type="homework", title=source, course="数学",
                          url=url, url_kind="detail", due_at=None))
        store.replace_online_courses(source, [{"course_id": "1", "name": "数学", "open_url": url,
            "chapters": [{"items": [{"kind": "video", "status": "todo", "url": url + "/video"}]}]}])
    page.evaluate(await_load)
    loc("[data-view=course]").click()
    expect(loc(".course-group")).to_have_count(3)
    expect(loc("a.card-open-link")).to_have_count(3)
    expect(loc("#inbox button").filter(has_text="完成")).to_have_count(0)
    loc(".ios-tab[data-tab=course]").click()
    expect(loc("a.online-go-btn")).to_have_count(3)
    expect(loc("a.online-open-hint")).to_have_count(3)
    loc(".online-chapters-toggle").first.click()
    assert loc("a.online-go-btn").first.get_attribute("href") == loc("a.online-item-link").get_attribute("href")
    loc(".online-course-card .course-ignore").first.click()
    expect(loc(".online-course-card")).to_have_count(2)
    expect(loc("[data-tab-count=homework]")).to_have_text("2")
    loc(".ios-tab[data-tab=ignored]").click()
    loc(".ignored-restore").click()
    expect(loc("#inbox .empty")).to_be_visible()
    expect(loc("[data-tab-count=course]")).to_have_text("3")
    loc(".ios-tab[data-tab=homework]").click()
    loc(".card-ignore").first.click()
    expect(loc(".card-ignore")).to_have_count(2)
    loc(".ios-tab[data-tab=ignored]").click()
    page.once("dialog", lambda dialog: dialog.accept())
    loc(".ignored-delete").click()
    expect(loc("#inbox .empty")).to_be_visible()
    assert len(store.deleted()) == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory() as folder:
        os.environ["STUDY_INBOX_DB"] = str(Path(folder) / "bc.sqlite3")
        os.environ["STUDY_INBOX_LAN"] = "1"
        from server import app
        with TestClient(app.app, base_url=ORIGIN) as client, sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.getenv("CHROMIUM_CHANNEL", "msedge"), headless=True)
            try:
                page = browser.new_page(viewport={"width": 375, "height": 812}, timezone_id="UTC",
                                        has_touch=True, is_mobile=True, reduced_motion="reduce")
                check(page, client, app.store)
                print("BC mobile UI OK")
            finally:
                browser.close()
                gc.collect()  # Windows 删除临时目录前释放 SQLite 连接循环引用。


if __name__ == "__main__":
    main()
