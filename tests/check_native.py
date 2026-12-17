"""Black-box check: real Study Inbox Rust executable, synthetic DB, loopback only.

  python tests/check_native.py <absolute-or-relative-path-to-built-gateway> --root .

The Python process is only the test driver. The Rust process runs a staged copy
with web assets only, an empty PATH and a scratch-only STUDY_INBOX_DB; no learning
platform or account is contacted.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import quote, urlencode


class Api:
    def __init__(self, port: int):
        self.port = port

    def request(self, method: str, route: str, *, status=200, body=None, raw=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        headers = dict(headers or {})
        assert body is None or raw is None
        if body is not None:
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif raw is not None:
            body = raw
        try:
            connection.request(method, route, body=body, headers=headers)
            with connection.getresponse() as response:
                payload = response.read()
                assert response.status == status, (method, route, status, response.status, payload)
                return response.headers, payload
        finally:
            connection.close()

    def json(self, method: str, route: str, **kwargs):
        _, data = self.request(method, route, **kwargs)
        return json.loads(data)

    @contextmanager
    def event_stream(self, route="/api/events"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            connection.request("GET", route)
            with connection.getresponse() as response:
                assert response.status == 200, response.status
                assert response.headers.get("Content-Type", "").startswith("text/event-stream")
                yield response
        finally:
            connection.close()


def read_event(stream):
    event, data = None, []
    for _ in range(14):
        line = stream.readline(8192)
        assert line, "SSE response ended before an event"
        line = line.decode("utf-8").strip()
        if not line and event is not None:
            return event, json.loads("\n".join(data))
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    raise AssertionError("no SSE event found")


def free_port():
    with socket.socket() as check:
        check.bind(("127.0.0.1", 0))
        port = check.getsockname()[1]
        if port not in {8789, 8790, 8792}:
            return port
    return free_port()


@contextmanager
def launch(binary, root, scratch, db, mode):
    port = free_port()
    empty_path = scratch / "empty-path"
    empty_path.mkdir(exist_ok=True)
    # Only the operating-system settings needed to launch a native process.
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "LANG", "LC_ALL"}
    }
    env.update(
        PATH=str(empty_path),
        HOME=str(scratch),
        USERPROFILE=str(scratch),
        TMPDIR=str(scratch),
        TEMP=str(scratch),
        TMP=str(scratch),
        STUDY_INBOX_DB=str(db),
    )
    with tempfile.TemporaryFile(dir=scratch) as logs:
        child = subprocess.Popen(
            [str(binary), mode, "--port", str(port)],
            cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=logs, stderr=subprocess.STDOUT,
        )
        try:
            api = Api(port)
            end = time.monotonic() + 12
            last_error = None
            while time.monotonic() < end and child.poll() is None:
                try:
                    headers, body = api.request("GET", "/api/health")
                    assert json.loads(body)["ok"] is True
                    assert (headers.get("X-Study-Inbox-Demo") == "1") == (mode == "--demo")
                    break
                except (OSError, http.client.HTTPException) as err:
                    last_error = err
                    time.sleep(0.025)
            else:
                raise AssertionError(f"{mode} failed to start (exit={child.poll()}): {last_error}")
            yield api
        except BaseException:
            logs.seek(0)
            print(logs.read(16_384).decode("utf-8", errors="replace"))
            raise
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)


def check_core(api):
    _, web = api.request("GET", "/web/")
    assert b"<html" in web[:4096].lower(), "Web entry point not served"
    assert api.json("GET", "/api/tasks") == []
    assert api.json("GET", "/api/timetable") == []
    assert api.json("GET", "/api/grades") == []
    assert api.json("GET", "/api/online-courses")["courses"] == []
    assert {"start", "end", "weeks", "current_week"} <= api.json("GET", "/api/calendar").keys()
    assert api.json("GET", "/api/ignore") == {"items": []}
    first_headers, _ = api.request("GET", "/api/tasks")
    empty_etag = first_headers["ETag"]
    assert empty_etag, "Missing task ETag"
    api.request("GET", "/api/tasks", status=304, headers={"If-None-Match": empty_etag})

    # Paste creates a draft, not a write. A date-only draft has no invented time.
    text = "《合成测试》作业：离线练习；截止 2099-06-21"
    draft = api.json("POST", "/api/import/paste", body={"text": text})["draft"]
    assert draft["due_at"] is None and draft["due_date_hint"] == "2099-06-21", draft
    assert draft["course"] == "合成测试" and draft["source"] == "manual"
    assert api.json("GET", "/api/tasks") == []

    # An active browser sees one update after the native transaction commits.
    with api.event_stream() as stream:
        kind, ready = read_event(stream)
        assert kind == "ready", kind
        api.request(
            "POST", "/api/tasks", status=403, body=draft,
            headers={"Origin": "https://fixture.invalid"},
        )
        assert api.json("GET", "/api/tasks") == []
        saved = api.json("POST", "/api/tasks", status=201, body=draft)
        assert saved["id"] == draft["id"]
        kind, update = read_event(stream)
        assert kind == "update" and update["rev"] > ready["rev"], update
        assert api.json("GET", "/api/revision")["rev"] == update["rev"]
    with api.event_stream("/api/events?once=1") as stream:
        assert read_event(stream)[0] == "ready"
        assert not stream.readline(8192), "SSE once=1 did not close"

    headers, body = api.request("GET", "/api/tasks", headers={"If-None-Match": empty_etag})
    assert headers["ETag"] != empty_etag and json.loads(body) == [saved]

    # Existing deadline is protected by compare-and-set. Only confirmed times leave in ICS.
    text = text + " 23:10"
    timed = api.json("POST", "/api/import/paste", body={"text": text})["draft"]
    assert timed["id"] == saved["id"] and timed["due_at"] == "2099-06-21T23:10:00", timed
    assert b"BEGIN:VEVENT" not in api.request("GET", "/api/export/ics")[1]
    conflict = api.json("POST", "/api/tasks", status=409, body=timed)["detail"]
    assert conflict["code"] == "manual_deadline_conflict", conflict
    assert conflict["due_at"] is None and conflict["due_date_hint"] == saved["due_date_hint"]
    updated = api.json("POST", "/api/tasks", status=201, body={
        **timed,
        "replace_manual_deadline": {
            "due_at": conflict["due_at"], "due_date_hint": conflict["due_date_hint"],
        },
    })
    assert updated["due_at"] == "2099-06-21T23:10:00" and updated["due_date_hint"] is None
    headers, calendar = api.request("GET", "/api/export/ics")
    assert headers["Content-Type"].startswith("text/calendar")
    assert ".ics" in headers["Content-Disposition"]
    assert b"BEGIN:VCALENDAR\r\n" in calendar
    assert b"DTSTART;TZID=Asia/Shanghai:20990621T231000" in calendar, calendar
    assert calendar.count(b"BEGIN:VEVENT") == 1

    item_path = "/api/tasks/" + quote(saved["id"], safe="")
    done = api.json("PATCH", item_path, body={"status": "done"})
    assert done["status"] == "done" and done["confirmed_at"], done
    assert b"BEGIN:VEVENT" not in api.request("GET", "/api/export/ics")[1]
    api.json("POST", "/api/ignore", body={"task_id": saved["id"]})
    assert api.json("GET", "/api/tasks") == []
    items = api.json("GET", "/api/ignore")["items"]
    assert any(r["kind"] == "task" and r["ref"] == saved["id"] for r in items), items
    api.json("DELETE", "/api/ignore?" + urlencode({"task_id": saved["id"]}))
    assert api.json("GET", "/api/tasks") == [done]
    assert api.json("POST", "/api/delete", body={"task_id": saved["id"]})["deleted"] is True
    assert api.json("GET", "/api/tasks") == []
    assert api.json("POST", "/api/tasks", status=409, body=timed)["detail"]["code"] == "permanently_deleted"
    return timed


def synthetic_pdf():
    """Generate a small selectable-text schedule, no installed fonts or accounts."""
    def pdf_stream(data):
        return f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"

    lines = []
    for d, label in enumerate(("周一", "周二", "周三", "周四", "周五", "周六", "周日")):
        lines.append((label, 90 + d * 120, 35))
    lines.extend((("数据课", 90, 75), ("(1-2节)3-6周", 90, 90),
                  ("/场地:A302", 90, 103), ("/教师:Lin Ming", 90, 116)))
    content = "".join(
        f"BT /F1 8 Tf 1 0 0 1 {x - len(text) * 4} {400 - y} Tm "
        f"<{text.encode('utf-16-be').hex()}> Tj ET\n"
        for text, x, y in lines
    ).encode()
    cmap = b""" /CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
1 beginbfrange
<0000> <FFFF> <0000>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end"""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 900 400] >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /Contents 7 0 R >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Synthetic /Encoding /Identity-H "
        b"/DescendantFonts [5 0 R] /ToUnicode 6 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Synthetic /DW 1000 "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/FontDescriptor << /Type /FontDescriptor /FontName /Synthetic /Flags 4 "
        b"/FontBBox [0 0 1000 1000] /Ascent 880 /Descent -120 /CapHeight 880 /StemV 80 /ItalicAngle 0 >> >>",
        pdf_stream(cmap), pdf_stream(content),
    ]
    pdf = bytearray(b"%PDF-1.5\n")
    xref = ["0000000000 65535 f \n"]
    for i, obj in enumerate(objects, 1):
        xref.append(f"{len(pdf):010d} 00000 n \n")
        pdf.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_start = len(pdf)
    pdf.extend((f"xref\n0 {len(xref)}\n" + "".join(xref)
                + f"trailer\n<< /Size {len(xref)} /Root 1 0 R >>\n"
                  f"startxref\n{xref_start}\n%%EOF\n").encode())
    return bytes(pdf)


def upload_pdf(api, data, *, status=200):
    boundary = b"study-inbox-synthetic-test"
    message = (b"--" + boundary + b"\r\n"
               b'Content-Disposition: form-data; name="file"; filename="synthetic.pdf"\r\n'
               b"Content-Type: application/pdf\r\n\r\n" + data
               + b"\r\n--" + boundary + b"--\r\n")
    return api.json(
        "POST", "/api/timetable/import", raw=message, status=status,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary.decode()},
    )


def check_score_ignore(api, db):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO course_scores (source,course,score,updated_at) VALUES ('jw','合成|课程','92','stamp')")
    route = "/api/grades"
    include = route + "?include_ignored=1"
    original, = api.json("GET", route)
    assert "ignored" not in original
    assert api.json("GET", include) == [dict(original, ignored=False)]
    params = {"kind": "score", "source": "jw", "course": original["course"]}
    assert api.json("POST", "/api/ignore", body=params) == {"ignored": 0}
    assert api.json("GET", route) == []
    assert api.json("GET", include) == [dict(original, ignored=True)]
    assert api.json("GET", "/api/ignore") == {"items": []}
    assert api.json("DELETE", "/api/ignore?" + urlencode(params)) == {"removed": 1}
    assert api.json("GET", route) == [original]
    assert api.json("GET", include) == [dict(original, ignored=False)]


def check_timetable(api, with_import):
    path = "/api/timetable"
    row = dict(day=2, start=3, end=4, name="合成节次", weeks="1-6周(双)", room="A302", teacher="样例")
    added = api.json("POST", path, status=201, body=row)
    assert added["source"] == "manual"
    assert api.json("GET", path)[0]["week_numbers"] == [2, 4, 6]
    item = f"{path}/{added['id']}"
    updated = api.json("PATCH", item, body={"day": 3, "weeks": "3周,6周"})
    assert updated["id"] == added["id"] and updated["day"] == 3
    assert api.json("GET", path)[0]["week_numbers"] == [3, 6]
    assert api.json("DELETE", item)["deleted"] is True
    assert api.json("GET", path) == []
    if with_import:
        imported = api.json("POST", path + "/import", body=[row])
        assert imported["count"] == 1
        assert api.json("GET", path)[0]["source"] == "import"
        text = "周三 数据分析 (5-6节)1-4周 /教室:B204"
        assert api.json("POST", path + "/import", body={"text": text})["count"] == 1
        assert api.json("GET", path)[0]["day"] == 3
        assert upload_pdf(api, synthetic_pdf())["count"] == 1
        uploaded = api.json("GET", path)
        assert len(uploaded) == 1
        entry = uploaded[0]
        assert (entry["day"], entry["name"], entry["room"], entry["teacher"], entry["week_numbers"]) == (
            1, "数据课", "A302", "Lin Ming", [3, 4, 5, 6],
        ), entry
        # Malformed upload must not erase the good import.
        upload_pdf(api, b"not a pdf", status=422)
        assert api.json("GET", path) == uploaded
    assert api.json("DELETE", path) == {"count": 0}


def check_batch(api):
    path = "/api/import/tasks-json"
    first = {"source": "jw", "native_id": "batch-fixture", "title": "本地导入示例",
             "type": "homework", "due_date_hint": "2099-12-01",
             "url": "https://example.invalid/not-loaded", "confirmed_at": "not-trusted", "status": "done"}
    collision = {**first, "due_at": "2099-12-01T23:00:00", "due_date_hint": None}
    before = api.json("GET", "/api/revision")["rev"]
    preview = api.json("POST", path, body={"tasks": [first, collision]})
    assert preview["would_add"] == 1 and preview["conflict_rows"] == [2] and preview["links_omitted"] == 2
    assert api.json("GET", "/api/revision")["rev"] == before
    api.request("POST", path, status=422, body={"mode": "apply", "tasks": [first, {"source": "jw"}]})
    assert not api.json("GET", "/api/tasks")
    applied = api.json("POST", path, body={"mode": "apply", "tasks": [first, collision]})
    assert applied["added"] == 1 and applied["conflict_rows"] == [2]
    assert api.json("GET", "/api/revision")["rev"] == before + 1
    item, = api.json("GET", "/api/tasks")
    assert item["id"] == "jw:batch-fixture" and item["url"] is None and item["status"] == "unknown"
    assert item["due_at"] is None and item["due_date_hint"] == "2099-12-01" and item["confirmed_at"] is None
    applied = api.json("POST", path, body={"mode": "apply", "tasks": [first]})
    assert applied["added"] == 0 and applied["unchanged"] == 1
    assert api.json("GET", "/api/revision")["rev"] == before + 1
    api.json("POST", "/api/delete", body={"task_id": item["id"]})
    assert api.json("POST", path, body={"mode": "apply", "tasks": [first]})["permanently_deleted"] == 1
    assert not api.json("GET", "/api/tasks")


def make_sentinel(api, id):
    return api.json("POST", "/api/tasks", status=201, body={
        "id": id, "source": "manual", "type": "notice", "title": id,
        "status": "unknown", "source_state": "manual", "url_kind": "none",
    })


def check_old_db_backup(binary, root, scratch):
    legacy = scratch / "old WAL 数据.sqlite3"
    snapshot = scratch / "backup 数据.sqlite3"
    with closing(sqlite3.connect(legacy)) as conn:
        conn.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE tasks (id TEXT PRIMARY KEY, source TEXT, native_id TEXT,
                type TEXT, title TEXT, course TEXT, start_at TEXT, due_at TEXT, status TEXT,
                url TEXT, url_kind TEXT, source_state TEXT, last_synced_at TEXT, confirmed_at TEXT,
                created_at TEXT, updated_at TEXT);
            INSERT INTO tasks (id,source,type,title,status,created_at,updated_at)
                VALUES ('old-manual','manual','homework','早期版本作业','done','stamp','stamp');
            BEGIN IMMEDIATE;
            INSERT INTO tasks (id,title) VALUES ('uncommitted','未提交事务');
        """)
        env = os.environ.copy()
        env.update(STUDY_INBOX_DB=str(legacy), PATH=str(scratch / "empty-path"))
        args = [str(binary), "--backup-db", str(snapshot)]
        subprocess.run(args, cwd=root, env=env, timeout=8, check=True)
        before = snapshot.read_bytes()
        duplicate = subprocess.run(args, cwd=root, env=env, timeout=8, capture_output=True)
        assert duplicate.returncode != 0 and snapshot.read_bytes() == before
        conn.rollback()
    with closing(sqlite3.connect(snapshot)) as copied:
        assert copied.execute("SELECT id FROM tasks").fetchall() == [("old-manual",)]
        assert not any(row[1] == "due_date_hint" for row in copied.execute("PRAGMA table_info(tasks)"))
    with launch(binary, root, scratch, snapshot, "--native") as migrated:
        task, = migrated.json("GET", "/api/tasks")
        assert task["id"] == "old-manual" and task["status"] == "done" and task["title"] == "早期版本作业"
        assert task["due_date_hint"] is None
    with closing(sqlite3.connect(legacy)) as original:
        assert not any(row[1] == "due_date_hint" for row in original.execute("PRAGMA table_info(tasks)"))
        assert original.execute("SELECT id,status FROM tasks").fetchall() == [("old-manual","done")]


def check_demo(binary, root, scratch, db, normal):
    # Keep native and demo alive together and point both at the normal sentinel
    # through the environment. Demo must ignore that path when selecting its DB.
    with launch(binary, root, scratch, db, "--demo") as demo:
        assert demo.json("GET", "/api/adapters") == []
        assert demo.json("GET", "/api/platform-links") == []
        fixture_rows = demo.json("GET", "/api/tasks")
        assert len(fixture_rows) == 4, fixture_rows
        assert all(r["url"] is None and r["last_synced_at"] is None for r in fixture_rows)
        assert any(r["due_at"] is None and r["due_date_hint"] for r in fixture_rows)
        assert not any(r["id"] == "normal-only-sentinel" for r in fixture_rows)
        # Placeholder invalid platform: proves intended fast demo guard without
        # triggering external networking even if the guard were misrouted.
        demo.request("POST", "/api/sync/nonexistent-fixture-adapter", status=403)
        made = make_sentinel(demo, "demo-only-sentinel")
        assert made["id"] == "demo-only-sentinel"
        assert len(demo.json("GET", "/api/tasks")) == 5
        assert [r["id"] for r in normal.json("GET", "/api/tasks")] == ["normal-only-sentinel"]
    with launch(binary, root, scratch, db, "--demo") as restarted:
        assert {r["id"] for r in restarted.json("GET", "/api/tasks")} == {
            r["id"] for r in fixture_rows
        }, "demo edits leaked across launches"


def main():
    if not __debug__:
        raise SystemExit("Run without python -O (assertions are the test).")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--skip-timetable-import", action="store_true",
                        help="Only for an intermediate Rust build without the import endpoint.")
    args = parser.parse_args()
    binary, root = args.binary.resolve(strict=True), args.root.resolve(strict=True)
    assert (root / "web/index.html").is_file(), f"No app web assets under {root}"
    with tempfile.TemporaryDirectory(prefix="study-inbox-native-test-") as directory:
        scratch = Path(directory)
        # Relocation also tests spaces and Unicode in installation paths.
        standalone = scratch / "独立 Rust 测试"
        standalone.mkdir()
        shutil.copytree(root / "web", standalone / "web", symlinks=True)
        binary = Path(shutil.copy2(binary, standalone / binary.name))
        root = standalone
        db = scratch / "native.sqlite3"
        with launch(binary, root, scratch, db, "--native") as normal:
            assert len(normal.json("GET", "/api/platform-links")) == 5
            check_batch(normal)
            deleted = check_core(normal)
            check_score_ignore(normal, db)
            check_timetable(normal, not args.skip_timetable_import)
            make_sentinel(normal, "normal-only-sentinel")
            check_demo(binary, root, scratch, db, normal)
        # Persistence and tombstones are exercised over a process restart, not a
        # single in-memory router. The DB is synthetic and lives in the tempdir.
        with launch(binary, root, scratch, db, "--native") as reopened:
            assert [r["id"] for r in reopened.json("GET", "/api/tasks")] == ["normal-only-sentinel"]
            reopened.request("POST", "/api/tasks", status=409, body=deleted)
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT id FROM tasks").fetchall() == [("normal-only-sentinel",)]
        check_old_db_backup(binary, root, scratch)
    coverage = "timetable CRUD" if args.skip_timetable_import else "timetable CRUD+JSON/text/PDF import"
    print(f"PASS native binary on loopback: health, web, reads, ETag, SSE, paste, batch preview/apply, "
          f"deadline conflict, ICS, task edits, delete/ignore, score ignore/cache, {coverage}, demo isolation, old DB backup/migration and restart")


if __name__ == "__main__":
    main()
