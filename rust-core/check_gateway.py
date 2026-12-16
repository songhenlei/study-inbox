"""Offline end-to-end checks of the release gateway and a disposable Python worker."""
from __future__ import annotations

import argparse
import gc
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager, nullcontext
from urllib.parse import urlencode, urlsplit

from compare import (EXE, HOST, ROOT, SHIPPED, compare, endpoints, request,
                     server, stats, web_checks, workspace)

sys.path.insert(0, str(ROOT))
from core.store import Store
from server.demo import seed_demo


def port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def wait_closed(number):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        try:
            with socket.create_connection((HOST, number), timeout=0.1):
                time.sleep(0.04)
        except OSError:
            return
    raise AssertionError(f"listener on {number} survived shutdown")


def api(client, method, path, data=None, status=200, *, chunks=False):
    body = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
    headers = {"Origin": f"http://{HOST}:{client.port}", "Content-Type": "application/json"}
    if chunks:
        body = iter([body[:5], body[5:]])
    client.request(method, "/api/" + path, body=body, headers=headers, encode_chunked=chunks)
    response = client.getresponse()
    payload = response.read()
    assert response.status == status, (method, path, response.status, payload[:160])
    return json.loads(payload)


def event(response, name):
    assert response.readline() == f"event: {name}\n".encode()
    line = response.readline()
    assert line.startswith(b"data: ") and response.readline() == b"\n"
    return json.loads(line[6:])


def check_requests(front, back, db):
    compare(endpoints(front), endpoints(back), "hybrid")
    print("Read parity 6/6;", web_checks(front), "static assets OK")
    url = f"http://{HOST}:{front.port}/web/"
    curl = subprocess.check_output(["curl.exe" if os.name == "nt" else "curl",
                                    "--noproxy", "*", "-sS", "-o", os.devnull, "-w", "%{http_code}", url])
    assert curl == b"200"
    print("curl /web/", curl.decode())
    request(front, "/api/tasks", "POST", {"Origin": "https://other.invalid"}, 403)
    request(front, "/api/tasks", "POST", {"Sec-Fetch-Site": "cross-site"}, 403)
    request(front, "/api/tasks", "POST", {"Host": "other.invalid"}, 400)
    _, headers, _ = request(front, "/api/tasks", "OPTIONS", {
        "Origin": "http://localhost:8788", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Content-Type",
    })
    assert headers.get("Access-Control-Allow-Origin") == "http://localhost:8788"
    assert "POST" in headers["Access-Control-Allow-Methods"]
    for route in ("sync/not-a-platform", "login/not-a-platform"):
        api(front, "POST", route, status=404)
    api(front, "POST", "open", {"platform": "invalid", "url": "https://example.invalid"}, 404)
    api(front, "POST", "tasks", {}, 422)
    assert isinstance(api(front, "GET", "adapters"), list)
    assert b"event: ready" in request(front, "/api/events?once=1")[0]

    _, before, _ = request(front, "/api/tasks")
    with closing(http.client.HTTPConnection(HOST, front.port, timeout=4)) as sub:
        sub.request("GET", "/api/events", headers={"Accept": "text/event-stream"})
        with sub.getresponse() as stream:
            assert stream.status == 200 and stream.headers.get_content_type() == "text/event-stream"
            ready = event(stream, "ready")
            request(front, "/api/health")
            draft = api(front, "POST", "import/paste", {"text": "并发验证作业 2099-12-20 10:00"})["draft"]
            task = api(front, "POST", "tasks", dict(draft, status="todo"), 201, chunks=True)
            assert event(stream, "update")["rev"] > ready["rev"]
    key = task["id"]
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT title FROM tasks WHERE id=?", (key,)).fetchone()[0] == task["title"]
    raw, after, _ = request(front, "/api/tasks", headers={"If-None-Match": before["ETag"]})
    assert after["ETag"] != before["ETag"] and task in json.loads(raw)
    compare(endpoints(front), endpoints(back), "after commit")
    raw, headers, _ = request(front, "/api/export/ics")
    assert b"BEGIN:VCALENDAR" in raw and "attachment" in headers["Content-Disposition"]
    assert api(front, "PATCH", "tasks/" + key, {"status": "done"})["status"] == "done"
    api(front, "POST", "ignore", {"task_id": key})
    assert all(t["id"] != key for t in api(front, "GET", "tasks"))
    api(front, "DELETE", "ignore?" + urlencode({"task_id": key}))
    assert any(t["id"] == key for t in api(front, "GET", "tasks"))
    assert api(front, "POST", "delete", {"task_id": key})["deleted"]
    assert all(t["id"] != key for t in api(front, "GET", "tasks"))
    row = dict(day=2, start=3, end=4, name="数学", weeks="1-16周", room="A", teacher="林")
    entry = api(front, "POST", "timetable", row, 201)
    path = f'timetable/{entry["id"]}'
    api(front, "PATCH", path, {"room": "B"})
    assert api(front, "GET", "timetable")[0]["room"] == "B"
    api(front, "DELETE", path)
    assert api(front, "GET", "timetable") == []
    assert api(front, "POST", "timetable/import", [row])["count"] == 1
    compare(endpoints(front), endpoints(back), "after timetable")
    print("Origin/Host, CORS, errors, task write, WAL+ETag, ignore/restore/delete, "
          "timetable CRUD/import, ICS, live SSE ready+update OK")


@contextmanager
def page_for(browser):
    if not browser:
        yield None
        return
    context = browser.new_context()
    try:
        yield context.new_page()
    finally:
        context.close()


def measure_page(page, front):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    origin = f"{HOST}:{front.port}"

    def local_only(route):
        req = route.request
        if urlsplit(req.url).netloc == origin and req.method == "GET":
            route.continue_()
        else:
            route.abort()

    page.route("**/*", local_only)
    page.goto(f"http://{origin}/web/", wait_until="load", timeout=10000)
    page.get_by_role("heading", name="极限练习").wait_for(state="visible", timeout=5000)
    assert not errors, errors
    return page.evaluate("() => [performance.getEntriesByType('navigation')[0].loadEventEnd, performance.now()]")


def trial(folder, snapshot, index, external, browser):
    db = folder / f"hybrid-{index}.sqlite3"
    with closing(sqlite3.connect(snapshot)) as src, closing(sqlite3.connect(db)) as dst:
        src.backup(dst)
    samples = {}
    with (server("Python", db) if external else nullcontext((None, None))) as (worker, old):
        upstream = worker.port if worker else port()
        args = ["--worker-port", str(upstream)]
        if worker:
            samples["Python health"] = old
        with page_for(browser) as page, server("Gateway", db, *args) as (front, cold):
            samples["Rust health"] = cold
            if page:
                nav = time.perf_counter()
                load, visible = measure_page(page, front)
                samples["navigation load"] = load
                samples["navigation visible"] = visible
                samples["process to visible"] = cold + (time.perf_counter() - nav) * 1000
            front.timeout = 16
            front.sock.settimeout(16)
            api(front, "GET", "revision")
            if index == 0:
                with closing(http.client.HTTPConnection(HOST, upstream, timeout=5)) as back:
                    check_requests(front, back, db)
                subprocess.run([str(SHIPPED if SHIPPED.is_file() else EXE),
                                "--port", str(front.port), *args], cwd=ROOT, check=True, timeout=5,
                               env=dict(os.environ, STUDY_INBOX_DB=str(db), STUDY_INBOX_TMP=str(folder)))
                request(front, "/api/health")
                print("Second launch reused the gateway")
        if worker:
            request(worker, "/api/health")
    wait_closed(upstream)
    return samples


def check(args, browser):
    with workspace() as directory:
        snapshot = directory / "seed.sqlite3"
        seed_demo(Store(snapshot))
        gc.collect()
        with server("Gateway", snapshot, "--no-spawn", "--worker-port", str(port())) as (front, _):
            before = endpoints(front)
            assert "Python" in api(front, "POST", "tasks", {}, 503)["detail"]
            compare(before, endpoints(front), "offline reads")
        print("Offline reads and worker 503 OK")
        samples = {}
        for i in range(args.rounds):
            result = trial(directory, snapshot, i, args.external, browser)
            print("round", i + 1, {key: round(ms, 1) for key, ms in result.items()})
            for key, ms in result.items():
                samples.setdefault(key, []).append(ms)
        for key, values in samples.items():
            print(f"{key} p50 / p95: {stats(values)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--external", action="store_true", help="start server.launch before the gateway")
    parser.add_argument("--browser", action="store_true", help="measure a fresh tab in a running browser")
    parser.add_argument("--rounds", type=int, default=1)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    if not args.browser:
        check(args, None)
        return
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.launch(channel=os.environ.get("CHROMIUM_CHANNEL", "msedge"))
        try:
            check(args, browser)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
