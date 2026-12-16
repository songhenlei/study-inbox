"""Run the Rust-only Study Inbox rehearsal in actual headless Chromium.

  CHROMIUM_BIN=/usr/bin/chromium python tests/check_native_ui.py \
      rust-core/target/debug/study-inbox-gateway --root .

Requires Playwright only for the test driver. The staged app contains only its
native binary and web assets, never a Python server or existing browser profile.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import os
import json
from pathlib import Path
import shutil
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from check_native import launch


def add_allowed_routes(context, origin):
    blocked = []
    target = urlsplit(origin)

    def restrict(route):
        req = route.request
        url = urlsplit(req.url)
        same_origin = (url.scheme, url.netloc) == (target.scheme, target.netloc)
        approved = (
            req.method == "GET"
            and (url.path.startswith("/web/") or url.path.startswith("/api/"))
        ) or (req.method == "POST" and url.path in {"/api/import/paste", "/api/import/tasks-json", "/api/tasks"})
        # Do not click, log into, sync, or open external platforms, even if the
        # application tries to do so automatically owing to a regression.
        excluded = url.path == "/api/open" or url.path.startswith(("/api/login/", "/api/sync/"))
        if same_origin and approved and not excluded:
            route.continue_()
        else:
            blocked.append((req.method, url.scheme, url.netloc, url.path))
            route.abort()

    context.route("**/*", restrict)
    return blocked


def run(browser, api, download_dir):
    with browser.new_context(accept_downloads=True, service_workers="block", timezone_id="America/Los_Angeles") as context:
        origin = f"http://127.0.0.1:{api.port}"
        blocked = add_allowed_routes(context, origin)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.set_default_timeout(6000)
        page.goto(origin + "/web/")
        expect(page.locator("#data-source")).to_have_text("演示数据 · 不连接平台")
        expect(page.get_by_role("heading", name="极限练习", exact=True)).to_be_visible()

        dialog = page.get_by_role("dialog", name="手动导入")
        task_name = "Rust 浏览器彩排作业"
        tomorrow = (datetime.now(timezone(timedelta(hours=8))).date() + timedelta(days=1))
        date_only = tomorrow.isoformat()
        base = f"《合成课程》作业：{task_name}；截止 {date_only}"
        card = page.get_by_role("heading", name=task_name, exact=True)
        draft_date = dialog.get_by_label("截止时间（北京时间）")

        def draft(text):
            page.locator(".header-actions [data-import]").click()
            expect(dialog).to_be_visible()
            dialog.get_by_label("粘贴一条作业、考试或通知").fill(text)
            dialog.get_by_role("button", name="解析", exact=True).click()
            expect(dialog.get_by_label("标题")).to_have_value(task_name)

        draft(base)
        expect(draft_date).to_have_value("")
        expect(dialog.locator("#draft-hint")).to_contain_text(f"只识别到日期 {date_only}")
        dialog.get_by_role("button", name="确认添加").click()
        expect(dialog).not_to_be_visible()
        expect(card).to_be_visible()
        expect(page.get_by_text(f"{date_only} · 具体时间未定", exact=True)).to_be_visible()

        def confirm_update(accept):
            shown = []

            def handle(choice):
                shown.append((choice.type, choice.message))
                choice.accept() if accept else choice.dismiss()

            page.once("dialog", handle)
            dialog.get_by_role("button", name="确认添加").click()
            if accept:
                expect(dialog).not_to_be_visible()
            else:
                expect(dialog.get_by_role("status")).to_have_text("未覆盖原来的截止时间。")
            assert len(shown) == 1 and shown[0][0] == "confirm", shown
            assert date_only in shown[0][1] and "23:10" in shown[0][1], shown

        draft(base + " 23:10")
        expect(draft_date).to_have_value(f"{date_only}T23:10")
        confirm_update(False)
        assert next(task for task in api.json("GET", "/api/tasks")
                    if task["title"] == task_name)["due_at"] is None
        confirm_update(True)
        expect(card).to_have_count(1)
        expect(page.get_by_text(f"{date_only} · 具体时间未定", exact=True)).to_have_count(0)
        task = next(task for task in api.json("GET", "/api/tasks") if task["title"] == task_name)
        assert task["due_at"] == f"{date_only}T23:10:00", task

        with page.expect_download() as download_info:
            page.get_by_role("button", name="导出日历", exact=True).click()
        download = download_info.value
        assert download.suggested_filename == "study-inbox.ics", download.suggested_filename
        saved = download_dir / download.suggested_filename
        download.save_as(saved)
        ics = saved.read_bytes()
        assert ics.startswith(b"BEGIN:VCALENDAR\r\n")
        assert f"DTSTART;TZID=Asia/Shanghai:{tomorrow:%Y%m%d}T231000\r\n".encode() in ics
        assert task_name.encode() in ics
        # The UI must preview without writing and only import after confirmation.
        page.locator(".header-actions [data-import]").click()
        dialog.get_by_text("从本地 JSON 批量导入", exact=True).click()
        batch_name = "离线 JSON 批量导入测试"
        fixture = [{"source": "manual", "type": "homework", "title": batch_name, "due_date_hint": date_only}]
        dialog.locator("#batch-file").set_input_files({
            "name": "synthetic.json", "mimeType": "application/json",
            "buffer": json.dumps(fixture, ensure_ascii=False).encode(),
        })
        dialog.get_by_role("button", name="预览批量导入").click()
        expect(dialog.locator("#batch-message")).to_contain_text("可新增 1 条")
        assert not any(row["title"] == batch_name for row in api.json("GET", "/api/tasks"))
        dialog.get_by_role("button", name="确认导入新事项").click()
        expect(dialog.locator("#batch-message")).to_contain_text("已新增 1 条")
        dialog.get_by_role("button", name="关闭", exact=True).click()
        expect(page.get_by_role("heading", name=batch_name, exact=True)).to_be_visible()
        assert page.evaluate("localStorage.getItem('study-inbox:last-tasks')") is None
        assert not blocked, blocked
        assert not page_errors, page_errors


def check_portals(browser, api):
    with browser.new_context(service_workers="block") as context:
        origin = f"http://127.0.0.1:{api.port}"
        blocked = add_allowed_routes(context, origin)
        page = context.new_page()
        api.json("POST", "/api/import/tasks-json", body={"mode": "apply", "tasks": [{
            "source": "jw", "native_id": "portal-exam", "title": "本地考试事项",
            "type": "exam", "due_date_hint": "2099-12-01",
            "url": "https://example.invalid/not-used",
        }]})
        page.goto(origin + "/web/")
        page.locator('.side-item[data-tab="settings"]').click()
        expect(page.get_by_role("heading", name="学习平台入口")).to_be_visible()
        portal = page.get_by_role("link", name="打开学校教务首页")
        expect(portal).to_have_attribute("href", "https://jwglxt.zstu.edu.cn/")
        expect(portal).to_have_attribute("rel", "noopener noreferrer")
        assert len(page.locator(".settings-panel a").all()) == 5
        page.locator('.side-item[data-tab="exam"]').click()
        expect(page.get_by_role("heading", name="本地考试事项")).to_be_visible()
        expect(page.get_by_role("link", name="打开学校教务首页")).to_have_attribute(
            "href", "https://jwglxt.zstu.edu.cn/"
        )
        assert not blocked, blocked


def main():
    if not __debug__:
        raise SystemExit("Run without -O to retain assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    original = args.binary.resolve(strict=True)
    assets = args.root.resolve(strict=True) / "web"
    with tempfile.TemporaryDirectory(prefix="study-inbox-native-ui-") as temp, sync_playwright() as playwright:
        scratch = Path(temp)
        stage = scratch / "浏览器 Rust 演示"
        stage.mkdir()
        shutil.copytree(assets, stage / "web", symlinks=True)
        binary = Path(shutil.copy2(original, stage / original.name))
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_BIN"), channel=os.environ.get("CHROMIUM_CHANNEL"),
            args=["--disable-background-networking", "--disable-component-update"],
        )
        try:
            with launch(binary, stage, scratch, scratch / "existing-profile.sqlite3", "--demo") as api:
                run(browser, api, scratch)
            with launch(binary, stage, scratch, scratch / "portal-profile.sqlite3", "--native") as api:
                check_portals(browser, api)
        finally:
            browser.close()
    print("PASS Chromium: synthetic banner, paste date-only, reject then confirm deadline change, "
          "one task, ICS download, batch preview/apply, public portal links, no persistent demo cache or nonlocal requests")


if __name__ == "__main__":
    main()
