"""Task CA 浏览器端验收：/api/term 服务端读写/迁移/兜底/失败提示 + 课表页 SSE 无感刷新。

运行：python tests/check_term_sse_ui.py
使用隔离临时库与随机端口，不触碰 8789/8790/8792 或正式库。
"""
from __future__ import annotations

import gc
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if shutil.which("node"):
    os.environ.setdefault("PLAYWRIGHT_NODEJS_PATH", shutil.which("node"))

from core.store import DEFAULT_TERM_TIMES, Store


@contextmanager
def isolated_server(tmp_dir: Path):
    import server.app as srv

    db_path = tmp_dir / f"ca-{time.time_ns()}.sqlite3"
    new_store = Store(db_path)
    old_store = srv.store
    old_demo = srv.DEMO_MODE
    srv.store = new_store
    srv.DEMO_MODE = False
    if not any(getattr(r, "path", None) == "/web" for r in srv.app.routes):
        srv.app.mount("/web", StaticFiles(directory=ROOT / "web", html=True))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(srv.app, log_level="error", loop="asyncio"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started, "本地验收服务启动失败"
            yield f"http://127.0.0.1:{port}", new_store
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            srv.store = old_store
            srv.DEMO_MODE = old_demo
            gc.collect()


def launch_browser(pw):
    channels = [os.getenv("CHROMIUM_CHANNEL")] if os.getenv("CHROMIUM_CHANNEL") else ["msedge", "chrome", None]
    last_err = None
    for ch in channels:
        try:
            kwargs = {"headless": True}
            if ch:
                kwargs["channel"] = ch
            return pw.chromium.launch(**kwargs)
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"无法启动 Chromium/Edge/Chrome: {last_err}")


def seed_basic_course(st: Store):
    st.replace_timetable([
        dict(day=2, start=1, end=2, name="高等数学", weeks="1-18周", teacher="王老师", room="A101"),
    ], source="jw")


def test_server_wins_and_saves_and_use_calendar_and_sse(browser, tmp_dir: Path):
    with isolated_server(tmp_dir) as (base, st):
        seed_basic_course(st)
        st.set_calendar({"start": "2026-09-07", "end": "2027-01-10", "weeks": 18})
        custom_times = ["07:55", *DEFAULT_TERM_TIMES[1:]]
        st.set_term_settings({
            "manual": True,
            "start": "2026-09-14",
            "weeks": 20,
            "times": custom_times,
            "duration": 45,
        })

        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
        try:
            page = ctx.new_page()
            page.set_default_timeout(7000)
            page_errors = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.clock.install(time=datetime(2026, 10, 13, 10, 10, tzinfo=timezone(timedelta(hours=8))))

            # 1) 写入过期 localStorage，验证服务端 configured:true 覆盖本地缓存
            page.add_init_script(
                "if (!sessionStorage.getItem('seeded')) {"
                "  sessionStorage.setItem('seeded', '1');"
                "  localStorage.setItem('study-inbox:term', JSON.stringify({"
                "    manual: true, start: '2026-09-07', weeks: 16, duration: 40,"
                "    times: ['08:05','08:55','09:55','10:50','11:45','13:30','14:25','15:20','16:15','18:30','19:25','20:20']"
                "  }));"
                "}"
            )
            page.goto(base + "/web/")
            page.locator('.side-item[data-tab="timetable"]').click()
            expect(page.locator(".tt-column").first.locator(".tt-slot").first).to_contain_text("07:55")
            expect(page.locator("#tt-cal-badge")).to_contain_text("共 20 周")
            cached = json.loads(page.evaluate("localStorage.getItem('study-inbox:term')"))
            assert cached["start"] == "2026-09-14" and cached["weeks"] == 20 and cached["times"][0] == "07:55", cached

            # 2) 模拟 PUT /api/term 失败（503）：必须显示错误，弹窗不关闭，不假装保存
            fail_put = {"active": True}

            def intercept_put_fail(route):
                if route.request.method == "PUT" and fail_put["active"]:
                    return route.fulfill(
                        status=503,
                        content_type="application/json",
                        body=json.dumps({"detail": "模拟服务端写入失败"}, ensure_ascii=False),
                    )
                return route.continue_()

            page.route("**/api/term", intercept_put_fail)
            page.locator("#tt-settings").click()
            page.locator("#tt-weeks").fill("21")
            page.locator('#tt-config-form [type="submit"]').click()
            expect(page.locator("#tt-config")).to_be_visible()
            expect(page.locator("#tt-config .tt-error")).to_contain_text("模拟服务端写入失败")
            cached_after_fail = json.loads(page.evaluate("localStorage.getItem('study-inbox:term')"))
            assert cached_after_fail["weeks"] == 20, cached_after_fail

            # 3) 恢复 PUT /api/term，正常保存并验证服务端落库
            fail_put["active"] = False
            page.locator("#tt-times input").first.fill("07:50")
            page.locator("#tt-duration").fill("50")
            with page.expect_response(lambda r: r.url.endswith("/api/term") and r.request.method == "PUT") as resp_info:
                page.locator('#tt-config-form [type="submit"]').click()
            assert resp_info.value.status == 200
            expect(page.locator("#tt-config")).not_to_be_visible()
            expect(page.locator(".tt-column").first.locator(".tt-slot").first).to_contain_text("07:50")
            expect(page.locator("#tt-cal-badge")).to_contain_text("共 21 周")
            saved_server = page.request.get(base + "/api/term").json()
            assert saved_server["manual"] is True and saved_server["weeks"] == 21 and saved_server["duration"] == 50
            assert saved_server["times"][0] == "07:50"

            # 4) 点击「用校历」：PUT manual:false 且保留 times/duration
            page.locator("#tt-settings").click()
            with page.expect_response(lambda r: r.url.endswith("/api/term") and r.request.method == "PUT") as resp_info:
                page.locator("#tt-use-calendar").click()
            assert resp_info.value.status == 200
            expect(page.locator("#tt-config")).not_to_be_visible()
            expect(page.locator("#tt-cal-badge")).to_contain_text("共 18 周")
            expect(page.locator("#tt-cal-badge")).not_to_contain_text("手动")
            cal_server = page.request.get(base + "/api/term").json()
            assert cal_server["manual"] is False and cal_server["start"] is None
            assert cal_server["times"][0] == "07:50" and cal_server["duration"] == 50

            # 4.5) 导入课表：PUT /api/term 失败时显示可见错误；恢复后写入 start + manual:true
            fail_put["active"] = True
            page.locator("#tt-actions [data-tt-import]").click()
            page.locator('[data-tt-mode="text"]').click()
            page.locator("#tt-text").fill("周一 离散数学 (1-2节)1-16周/场地:B201/教师:周老师")
            page.locator("#tt-import-date").fill("2026-09-14")
            page.locator('#tt-import-form [type="submit"]').click()
            expect(page.locator("#tt-import")).to_be_visible()
            expect(page.locator("#tt-import .tt-error")).to_contain_text("模拟服务端写入失败")
            assert page.request.get(base + "/api/term").json()["manual"] is False

            fail_put["active"] = False
            with page.expect_response(lambda r: r.url.endswith("/api/term") and r.request.method == "PUT") as imp_put:
                page.locator('#tt-import-form [type="submit"]').click()
            assert imp_put.value.status == 200
            expect(page.locator("#tt-import")).not_to_be_visible()
            imp_server = page.request.get(base + "/api/term").json()
            assert imp_server["manual"] is True and imp_server["start"] == "2026-09-14"

            # 5) 停在课表页，测试 SSE 实时无感刷新（timetable、term 及多资源防抖合并）
            # 确保 connectEventStream 的 600ms 延迟已触发
            page.clock.fast_forward(1000)
            time.sleep(0.3)

            tt_reqs = []
            term_reqs = []
            page.on("request", lambda req: tt_reqs.append(req.url) if req.url.endswith("/api/timetable") else None)
            page.on("request", lambda req: term_reqs.append(req.url) if req.url.endswith("/api/term") else None)

            # 模拟 Agent v2 同时改课表和任务（连续推送 timetable + tasks，150ms 防抖内不能丢掉 timetable）
            r_v2 = page.request.post(
                base + "/api/agent/v2/apply",
                data=json.dumps({
                    "dry_run": False,
                    "operations": [
                        {
                            "op": "timetable.add",
                            "entry": {
                                "day": 3, "start": 3, "end": 4, "name": "量子力学",
                                "weeks": "1-18周", "room": "理学院201", "teacher": "赵老师",
                            },
                        },
                        {
                            "op": "task.add",
                            "entry": {"title": "伴随任务", "type": "homework"},
                        },
                    ],
                }),
                headers={"Content-Type": "application/json", "Origin": base},
            )
            assert r_v2.status == 200, r_v2.text()
            # 触发 150ms 防抖计时器
            page.clock.fast_forward(300)
            expect(page.locator(".tt-grid .tt-course").filter(has_text="量子力学")).to_have_count(1)

            # 模拟 Agent 修改学期时间与总周数（触发 _notify_change('term')）
            sse_times = ["07:35", *DEFAULT_TERM_TIMES[1:]]
            r_term = page.request.put(
                base + "/api/term",
                data=json.dumps({
                    "manual": True, "start": "2026-09-07", "weeks": 22,
                    "times": sse_times, "duration": 45,
                }),
                headers={"Content-Type": "application/json", "Origin": base},
            )
            assert r_term.status == 200
            page.clock.fast_forward(300)
            expect(page.locator(".tt-column").first.locator(".tt-slot").first).to_contain_text("07:35")
            expect(page.locator("#tt-cal-badge")).to_contain_text("共 22 周")

            # 确认无重复/循环请求
            count_before = (len(tt_reqs), len(term_reqs))
            page.clock.fast_forward(1000)
            time.sleep(0.2)
            count_after = (len(tt_reqs), len(term_reqs))
            assert count_after == count_before, f"发现多余循环请求: {count_before} -> {count_after}"
            assert not page_errors, page_errors
        finally:
            ctx.close()
    print("[PASS] server-wins, save/error, use-calendar, SSE timetable+term refresh OK")


def test_local_desktop_migration(browser, tmp_dir: Path):
    with isolated_server(tmp_dir) as (base, st):
        seed_basic_course(st)
        assert st.get_term_settings()["configured"] is False

        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
        try:
            page = ctx.new_page()
            page.set_default_timeout(7000)
            page_errors = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.add_init_script(
                "localStorage.setItem('study-inbox:term', JSON.stringify({"
                "  manual: true, start: '2026-09-07', weeks: 19, duration: 45,"
                "  times: ['07:45','08:55','09:55','10:50','11:45','13:30','14:25','15:20','16:15','18:30','19:25','20:20']"
                "}));"
            )
            page.goto(base + "/web/")
            with page.expect_response(lambda r: r.url.endswith("/api/term") and r.request.method == "PUT") as put_info:
                page.locator('.side-item[data-tab="timetable"]').click()
            assert put_info.value.status == 200
            expect(page.locator(".tt-column").first.locator(".tt-slot").first).to_contain_text("07:45")
            migrated = st.get_term_settings()
            assert migrated["configured"] is True and migrated["weeks"] == 19 and migrated["times"][0] == "07:45"
            assert not page_errors, page_errors
        finally:
            ctx.close()
    print("[PASS] local desktop silent migration OK")


def test_remote_viewer_does_not_auto_migrate(browser, tmp_dir: Path):
    import server.app as srv

    old_store = srv.store
    old_demo = srv.DEMO_MODE
    old_lan = os.environ.get("STUDY_INBOX_LAN")
    db_path = tmp_dir / f"ca-remote-{time.time_ns()}.sqlite3"
    st = Store(db_path)
    seed_basic_course(st)
    srv.store = st
    srv.DEMO_MODE = False
    os.environ["STUDY_INBOX_LAN"] = "1"
    if not any(getattr(r, "path", None) == "/web" for r in srv.app.routes):
        srv.app.mount("/web", StaticFiles(directory=ROOT / "web", html=True))

    origin = "http://192.168.1.23:8789"
    try:
        with TestClient(srv.app, base_url=origin) as client:
            ctx = browser.new_context(viewport={"width": 375, "height": 812}, timezone_id="Asia/Shanghai")
            try:
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page_errors = []
                put_calls = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))

                def route_remote(route):
                    req = route.request
                    path = urlsplit(req.url).path
                    if path == "/api/term" and req.method == "PUT":
                        put_calls.append(req.url)
                    url = req.url + "?once=1" if path == "/api/events" else req.url
                    resp = client.request(
                        req.method, url, content=req.post_data_buffer,
                        headers={"Origin": origin, "Content-Type": "application/json"},
                    )
                    route.fulfill(status=resp.status_code, body=resp.content,
                                  content_type=resp.headers.get("content-type", "application/json"))

                page.route("**/*", route_remote)
                page.add_init_script(
                    "localStorage.setItem('study-inbox:term', JSON.stringify({"
                    "  manual: true, start: '2026-09-07', weeks: 17, duration: 45,"
                    "  times: ['07:40','08:55','09:55','10:50','11:45','13:30','14:25','15:20','16:15','18:30','19:25','20:20']"
                    "}));"
                )
                page.goto(origin + "/web/")
                page.locator('.ios-tab[data-tab="timetable"]').click()
                expect(page.locator("#tt-cal-badge")).to_contain_text("共 17 周")
                time.sleep(0.3)
                assert not put_calls, f"远程视图不应自动上传本地缓存: {put_calls}"
                assert st.get_term_settings()["configured"] is False
                assert not page_errors, page_errors
            finally:
                ctx.close()
    finally:
        srv.store = old_store
        srv.DEMO_MODE = old_demo
        if old_lan is None:
            os.environ.pop("STUDY_INBOX_LAN", None)
        else:
            os.environ["STUDY_INBOX_LAN"] = old_lan
        gc.collect()
    print("[PASS] remote viewer skips auto-migration OK")


def test_invalid_local_storage_does_not_migrate(browser, tmp_dir: Path):
    with isolated_server(tmp_dir) as (base, st):
        seed_basic_course(st)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
        try:
            page = ctx.new_page()
            page.set_default_timeout(7000)
            page_errors = []
            put_calls = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("request", lambda req: put_calls.append(req.url) if req.url.endswith("/api/term") and req.method == "PUT" else None)
            # 非法 start（周二）+ 重叠时间，绝不应触发静默迁移或报错
            page.add_init_script(
                "localStorage.setItem('study-inbox:term', JSON.stringify({"
                "  manual: true, start: '2026-09-08', weeks: 18, duration: 45,"
                "  times: ['08:00','08:20','09:55','10:50','11:45','13:30','14:25','15:20','16:15','18:30','19:25','20:20']"
                "}));"
            )
            page.goto(base + "/web/")
            page.locator('.side-item[data-tab="timetable"]').click()
            expect(page.locator(".tt-grid .tt-course")).to_have_count(1)
            time.sleep(0.25)
            assert not put_calls, f"非法本地缓存不应上传: {put_calls}"
            assert st.get_term_settings()["configured"] is False
            assert not page_errors, page_errors
        finally:
            ctx.close()
    print("[PASS] invalid localStorage skips migration without error OK")


def test_native_404_and_501_fallback_localstorage(browser, tmp_dir: Path):
    for status_code in (404, 501):
        with isolated_server(tmp_dir) as (base, st):
            seed_basic_course(st)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
            try:
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page_errors = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))
                def make_unsupported_handler(code: int):
                    return lambda route: route.fulfill(status=code, body="Unsupported")

                page.route("**/api/term", make_unsupported_handler(status_code))
                page.goto(base + "/web/")
                page.locator('.side-item[data-tab="timetable"]').click()
                expect(page.locator(".tt-grid .tt-course")).to_have_count(1)
                page.locator("#tt-settings").click()
                expect(page.locator("#tt-config-note")).to_contain_text("本浏览器")
                page.locator("#tt-times input").first.fill("07:42")
                page.locator('#tt-config-form [type="submit"]').click()
                expect(page.locator("#tt-config")).not_to_be_visible()
                expect(page.locator(".tt-column").first.locator(".tt-slot").first).to_contain_text("07:42")
                cached = json.loads(page.evaluate("localStorage.getItem('study-inbox:term')"))
                assert cached["times"][0] == "07:42", cached
                assert not page_errors, page_errors
            finally:
                ctx.close()
    print("[PASS] 404 & 501 native localStorage fallback OK")


def main():
    tmp_root = ROOT / ".cache" / "tmp" / "ca"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as folder, sync_playwright() as pw:
        tmp_dir = Path(folder)
        browser = launch_browser(pw)
        try:
            test_server_wins_and_saves_and_use_calendar_and_sse(browser, tmp_dir)
            test_local_desktop_migration(browser, tmp_dir)
            test_invalid_local_storage_does_not_migrate(browser, tmp_dir)
            test_remote_viewer_does_not_auto_migrate(browser, tmp_dir)
            test_native_404_and_501_fallback_localstorage(browser, tmp_dir)
        finally:
            browser.close()
    print("ALL Task CA term + SSE UI checks passed!")


if __name__ == "__main__":
    main()
