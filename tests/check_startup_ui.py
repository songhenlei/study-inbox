"""Synthetic browser startup checks; optional: CHROMIUM_BIN points to Chromium."""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CACHE_KEY = "study-inbox:last-tasks"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@contextmanager
def server(port, *arguments):
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", port)) != 0, "test port is already in use"
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as logs:
        process = subprocess.Popen(
            [sys.executable, "-m", "server.launch", *arguments], cwd=ROOT,
            env={**os.environ, "STUDY_INBOX_DB": str(Path(tmp) / "tasks.sqlite3"),
                 "STUDY_INBOX_DEMO": "0"}, stdout=logs, stderr=logs,
        )
        started = time.monotonic()
        try:
            while time.monotonic() - started < 8 and process.poll() is None:
                try:
                    with HTTP.open(url + "/api/health", timeout=0.4) as response:
                        if json.load(response).get("ok"):
                            break
                except OSError:
                    time.sleep(0.03)
            else:
                logs.seek(0)
                raise AssertionError(logs.read().decode(errors="replace"))
            print(f"{port}: process to local health {(time.monotonic() - started)*1000:.0f} ms")
            yield url
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    process.terminate()
                else:
                    process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        with socket.socket() as probe:
            assert probe.connect_ex(("127.0.0.1", port)) != 0, "listener remains after exit"


def restrict_to_site(context, url):
    """Keep the browser on one local origin and prohibit platform actions."""
    origin = urlsplit(url).netloc

    def restrict(route):
        req = route.request
        if urlsplit(req.url).netloc == origin and req.method == "GET":
            route.continue_()
        else:
            route.abort()

    context.route("**/*", restrict)


def check_normal(browser, url):
    context = browser.new_context()
    restrict_to_site(context, url)
    context.add_init_script("""
      const key = "study-inbox:last-tasks";
      localStorage.setItem(key, JSON.stringify([
        {id:"startup-check",title:"缓存作业示例",course:"测试课程",
         source:"manual",type:"homework",status:"todo",due_at:"2099-12-31T20:00"}
      ]));
      window.startedChecks = [];
      window.releaseChecks = {};
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (url, opts) => {
        if (["/api/adapters", "/api/tasks"].includes(url)) {
          window.startedChecks.push(url);
          const outcome = await new Promise(resolve => { window.releaseChecks[url] = resolve; });
          if (outcome === "fail") throw new Error("synthetic offline");
          return new Response(JSON.stringify(outcome), {headers: {"Content-Type": "application/json"}});
        }
        return originalFetch(url, opts);
      };
    """)
    page = context.new_page()
    page.goto(url + "/web/")
    expect(page.get_by_role("heading", name="缓存作业示例")).to_be_visible()
    print(f"8789: cached heading visible at {page.evaluate('Math.round(performance.now())')} ms after navigation")
    expect(page.locator("#data-source")).to_have_text("本机缓存")
    assert sorted(page.evaluate("window.startedChecks")) == ["/api/adapters", "/api/tasks"]
    # A fresh, authoritative reply must replace an old cache even if adapter metadata is still pending.
    page.evaluate("""window.releaseChecks["/api/tasks"]([{
      id:"startup-check",title:"本机最新作业",course:"测试课程",
      source:"manual",type:"homework",status:"todo",due_at:"2099-12-31T21:00"
    }])""")
    expect(page.get_by_role("heading", name="本机最新作业")).to_be_visible()
    expect(page.locator("#data-source")).not_to_have_text("本机缓存")
    page.evaluate('window.releaseChecks["/api/adapters"]([])')

    # Failed retrieval must not replace cached cards with synthetic sample data.
    page.reload()
    expect(page.get_by_role("heading", name="缓存作业示例")).to_be_visible()
    page.evaluate('window.releaseChecks["/api/tasks"]("fail")')
    expect(page.get_by_text("已保留上次渲染的事务列表", exact=False)).to_be_visible()
    expect(page.get_by_role("heading", name="缓存作业示例")).to_be_visible()
    context.close()


def check_demo(browser, url):
    context = browser.new_context()
    restrict_to_site(context, url)
    page = context.new_page()
    page.goto(url + "/web/")
    expect(page.locator("#data-source")).to_have_text("演示数据 · 不连接平台")
    expect(page.get_by_role("heading", name="极限练习")).to_be_visible()
    assert page.evaluate("key => localStorage.getItem(key)", CACHE_KEY) is None
    context.close()


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_BIN"), channel=os.environ.get("CHROMIUM_CHANNEL"))
        with server(8789) as normal:
            check_normal(browser, normal)
        with server(8790, "--demo") as demo:
            check_demo(browser, demo)
        browser.close()
    print("PASS: cached first paint, independent local refresh, cache on failure, demo isolation, listener shutdown")


if __name__ == "__main__":
    main()
