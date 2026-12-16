"""Paired local HTTP checks and process-start benchmarks. Run with the project venv."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import shutil
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = "study-inbox-gateway.exe" if os.name == "nt" else "study-inbox-gateway"
EXE = HERE / "target" / "release" / NAME
SHIPPED = HERE / "bin" / NAME
if not EXE.is_file():
    EXE = SHIPPED
HOST = "127.0.0.1"
API = ("health", "tasks", "online-courses", "grades", "timetable", "calendar")
TABLES = ("tasks", "online_courses", "course_scores", "timetable")


@contextmanager
def workspace():
    base = Path(os.environ.get("STUDY_INBOX_TMP", ROOT / ".cache/tmp")).resolve()
    directory = base / f"gateway-{uuid.uuid4().hex}"
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        if directory.resolve().parent == base:
            deadline = time.monotonic() + 3.0
            while True:
                try:
                    shutil.rmtree(directory)
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)


def readonly(db):
    return closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True))


def counts(db):
    with readonly(db) as conn:
        return {name: conn.execute("SELECT count(*) FROM " + name).fetchone()[0] for name in TABLES}


def request(client, path, method="GET", headers=None, expected=200):
    start = time.perf_counter()
    client.request(method, path, headers={"Accept-Encoding": "identity", **(headers or {})})
    response = client.getresponse()
    body = response.read()
    ms = (time.perf_counter() - start) * 1000
    if response.status != expected:
        raise AssertionError(f"{method} {path}: HTTP {response.status}, expected {expected}")
    return body, response.headers, ms


@contextmanager
def server(runtime, db, *extra):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    if port in (8788, 8789, 8790, 8791):
        raise RuntimeError("unexpected reserved port")
    env = dict(os.environ, STUDY_INBOX_DB=str(db), STUDY_INBOX_TMP=str(db.parent),
               PYTHONDONTWRITEBYTECODE="1")
    for key in ("STUDY_INBOX_LAN", "STUDY_INBOX_DEMO"):
        env.pop(key, None)
    if runtime == "Python":
        python = sys.executable
        if os.name == "nt" and sys.prefix != sys.base_prefix:
            # Start the interpreter directly with the venv launcher's environment.
            # The process handle then belongs to Uvicorn, not a redirector parent.
            env["__PYVENV_LAUNCHER__"] = python
            python = sys._base_executable
        cmd = [python, "-m", "server.launch"]
    elif runtime == "Rust":
        cmd = [str(EXE), "--read-only"]
    elif runtime == "Gateway":
        cmd = [str(SHIPPED if SHIPPED.is_file() else EXE), *extra]
    else:
        raise ValueError(runtime)
    start = time.perf_counter()
    proc = subprocess.Popen(
        [*cmd, "--port", str(port)], cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    client = http.client.HTTPConnection(HOST, port, timeout=0.003)
    try:
        while proc.poll() is None:
            if time.perf_counter() - start > 20:
                raise TimeoutError(f"{runtime} did not start in 20s")
            try:
                client.connect()
                break
            except OSError:
                time.sleep(0.001)
        else:
            raise RuntimeError(f"{runtime} exited on startup ({proc.returncode})")
        client.timeout = 5
        client.sock.settimeout(5)
        health, headers, _ = request(client, "/api/health")
        cold = (time.perf_counter() - start) * 1000
        if runtime != "Python" and headers.get("X-Study-Inbox-Gateway") != "1":
            raise AssertionError("the health reply did not come from the Rust gateway")
        if json.loads(health).get("ok") is not True:
            raise AssertionError("invalid health response")
        yield client, cold
    finally:
        client.close()
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)


def compare(a, b, path):
    # Ordinary Python equality would accept true == 1 and 1 == 1.0.
    if type(a) is not type(b):
        raise AssertionError(f"{path}: {type(a).__name__} != {type(b).__name__}")
    if isinstance(a, dict):
        if a.keys() != b.keys():
            raise AssertionError(f"{path}: differing fields {a.keys() ^ b.keys()}")
        for key in a:
            compare(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list):
        if len(a) != len(b):
            raise AssertionError(f"{path}: array sizes {len(a)} != {len(b)}")
        for i, (left, right) in enumerate(zip(a, b)):
            compare(left, right, f"{path}[{i}]")
    elif a != b:
        # Do not print task titles, grades or signed URLs on failures.
        raise AssertionError(f"{path}: differing values")


def endpoints(client):
    data = {}
    for name in API:
        body, headers, _ = request(client, f"/api/{name}")
        compare(headers.get_content_type(), "application/json", name)
        if name == "tasks":
            if not headers.get("ETag"):
                raise AssertionError("missing ETag")
            empty, _, _ = request(client, "/api/tasks", headers={"If-None-Match": headers["ETag"]}, expected=304)
            compare(empty, b"", "304 body")
        elif name != "health":
            compare(headers.get("Cache-Control"), "no-store", name)
        data[name] = json.loads(body)
    return data


def web_checks(client):
    files = sorted(p for p in (ROOT / "web").rglob("*") if p.is_file())
    for path in [None, *files]:
        file = path or ROOT / "web/index.html"
        url = "/web/" if path is None else "/" + path.relative_to(ROOT).as_posix()
        if file.suffix in (".js", ".css"):
            url += "?v=bg2"
        body, headers, _ = request(client, url)
        compare(body, file.read_bytes(), url)
        if file.name == "index.html":
            compare(headers.get("Cache-Control"), "no-cache", url)
        if "?v=" in url:
            compare(headers.get("Cache-Control"), "public, max-age=86400", url)
    for path in ("/web/../server/tasks.sqlite3", "/web/%2e%2e%5cserver%5ctasks.sqlite3"):
        request(client, path, expected=404)
    for path in ("/api/health", "/web/"):
        request(client, path, headers={"Host": "remote.invalid"}, expected=400)
    for origin in ("http://localhost:8788", "http://127.0.0.1:8789", "https://remote.invalid"):
        _, headers, _ = request(client, "/api/health", headers={"Origin": origin})
        compare(headers.get("Access-Control-Allow-Origin"),
                None if "remote.invalid" in origin else origin, "CORS")
    return len(files)


def trial(runtime, db, iterations, check_web):
    with server(runtime, db) as (client, cold):
        connection = client.sock
        body, _, first = request(client, "/api/tasks")
        request(client, "/api/tasks")
        warm = []
        for _ in range(iterations):
            payload, _, elapsed = request(client, "/api/tasks")
            compare(payload, body, "warm /api/tasks")
            warm.append(elapsed)
        if client.sock is not connection or connection is None:
            raise AssertionError(f"{runtime}: connection not reused during timing")
        data = endpoints(client)
        compare(json.loads(body), data["tasks"], "first /api/tasks")
        if check_web:
            print(f"{runtime}: {web_checks(client)} static files + /web/, cache, Host and CORS OK")
    return data, cold, first, warm, len(body)


def pair(snapshot, index=0, iterations=0, check_web=False):
    results = {}
    for runtime in (("Rust", "Python") if index % 2 else ("Python", "Rust")):
        db = snapshot.with_name(f"{runtime}-{snapshot.stem}-{index}.sqlite3")
        with readonly(snapshot) as src, closing(sqlite3.connect(db)) as dst:
            src.backup(dst)
        original = hashlib.sha256(db.read_bytes()).digest()
        results[runtime] = trial(runtime, db, iterations, check_web)
        if runtime == "Rust":
            compare(hashlib.sha256(db.read_bytes()).digest(), original, "Rust main database")
        elif index == 0:
            print(f"{snapshot.stem}: startup tasks {counts(snapshot)['tasks']} -> {counts(db)['tasks']}")
    compare(results["Python"][0], results["Rust"][0], snapshot.stem)
    return results


def stats(samples):
    p95 = sorted(samples)[math.ceil(len(samples) * .95) - 1]
    return f"{statistics.median(samples):.3f} / {p95:.3f} ms (n={len(samples)})"


def benchmark(snapshot, rounds, iterations):
    print("Snapshot rows:", counts(snapshot))
    samples = {name: ([], [], []) for name in ["Python", "Rust"]}
    for i in range(rounds):
        results = pair(snapshot, i, iterations, check_web=i == 0)
        if not i:
            for name, value in results["Python"][0].items():
                count = len(value["courses"] if name == "online-courses" else value)
                print(f"/api/{name}: HTTP 200, JSON OK, count={count}")
        for name, (_, cold, first, warm, size) in results.items():
            starts, firsts, hot = samples[name]
            starts.append(cold)
            firsts.append(first)
            hot.extend(warm)
            print(f"round {i + 1} {name}: start={cold:.3f} first={first:.3f} ms tasks={size} B")
    for name, (starts, firsts, hot) in samples.items():
        print(f"{name} p50 / p95: cold {stats(starts)}, first {stats(firsts)}, warm {stats(hot)}")


def check_readonly(db):
    # Only this disposable fixture is updated, from a separate SQLite connection.
    with closing(sqlite3.connect(db)) as writer, server("Rust", db) as (client, _):
        compare(writer.execute("PRAGMA journal_mode").fetchone()[0], "wal", "journal mode")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        before, headers, _ = request(client, "/api/tasks")
        for method in ("POST", "PATCH", "DELETE"):
            request(client, "/api/tasks", method, expected=405)
        request(client, "/api/sync/jw", "POST", {"Origin": "https://remote.invalid"}, 403)
        request(client, "/api/tasks", "POST", {"Sec-Fetch-Site": "cross-site"}, 403)
        request(client, "/api/login/jw", "POST", {"Origin": f"http://{HOST}:{client.port}"}, 405)
        request(client, "/api/tasks", "OPTIONS", {
            "Origin": "http://localhost:8788", "Access-Control-Request-Method": "GET"
        })
        compare(request(client, "/api/tasks")[0], before, "after rejected writes")
        with writer:
            writer.execute("UPDATE tasks SET title='B' WHERE id='change'")
        after, new_headers, _ = request(client, "/api/tasks", headers={"If-None-Match": headers["ETag"]})
        compare(len(before), len(after), "equal-length edit")
        compare(next(t["title"] for t in json.loads(after) if t["id"] == "change"), "B", "WAL edit")
        if headers["ETag"] == new_headers["ETag"]:
            raise AssertionError("stale ETag after external WAL commit")
    print("Rejected writes, GET preflight, equal-length WAL update and ETag refresh OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--requests", type=int, default=40, help="warm task requests per process")
    args = parser.parse_args()
    if min(args.rounds, args.requests) < 1:
        parser.error("rounds and requests must be positive")
    if not EXE.is_file():
        parser.error("build with cargo build --release in rust-core first")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))
    from cases import synthetic
    with workspace() as tmp:
        snapshot = Path(tmp) / "snapshot.sqlite3"
        with readonly(ROOT / "server/tasks.sqlite3") as src, closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst)  # includes committed data still in WAL
        benchmark(snapshot, args.rounds, args.requests)
        for db in synthetic(Path(tmp)):
            pair(db)
            print(f"{db.stem}: all six endpoints match")
        check_readonly(Path(tmp) / "edge.sqlite3")


if __name__ == "__main__":
    main()
