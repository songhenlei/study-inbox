"""本机保护、日期边界与只读行为的脱敏回归用例。"""

import importlib
import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

from core.paste import parse
from core.store import Store

ORIGIN = "http://127.0.0.1:8788"
FRIDAY = "2026-12-18T18:00:00"
SUNDAY = "2026-12-20T18:00:00"
MANUAL = {
    "source": "manual",
    "title": "合成作业",
    "course": "合成课程",
    "type": "homework",
    "status": "unknown",
    "url_kind": "none",
    "source_state": "manual",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "task.db"
    monkeypatch.setenv("STUDY_INBOX_DB", str(db_path))
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "store", Store(db_path))
    with TestClient(module.app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as client:
        yield client


def test_local_ui_exposes_only_web_assets(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/web/"
    assert client.get("/web/").status_code == 200
    assert client.get("/web/app.js").status_code == 200
    assert client.get("/web/mock.json").status_code == 200
    assert client.get("/README.md").status_code == 404
    assert client.get("/api/health", headers={"Host": "other.example.invalid"}).status_code == 400


def test_same_origin_browser_writes_only(client):
    denied = client.post("/api/tasks", json=MANUAL, headers={"Origin": "https://other.example.invalid"})
    assert denied.status_code == 403
    assert "access-control-allow-origin" not in denied.headers
    cross_no_origin = client.post("/api/tasks", json=MANUAL, headers={"Sec-Fetch-Site": "cross-site"})
    assert cross_no_origin.status_code == 403
    assert client.get("/api/tasks").json() == []
    assert client.post("/api/tasks", json=MANUAL, headers={"Origin": ORIGIN}).status_code == 201


@pytest.mark.parametrize("local_origin", [
    "http://127.0.0.1:8788",
    "http://localhost:8788",
    "http://127.0.0.1:8789",
    "http://localhost:8789",
])
def test_local_static_and_hosted_origins_can_write(client, local_origin):
    preflight = client.options("/api/tasks", headers={
        "Origin": local_origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Content-Type",
    })
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == local_origin

    sec_site = "same-origin" if local_origin == ORIGIN else "cross-site"
    created = client.post("/api/tasks", json=MANUAL, headers={"Origin": local_origin, "Sec-Fetch-Site": sec_site})
    assert created.status_code == 201
    assert created.headers.get("access-control-allow-origin") == local_origin

    ignored = client.post("/api/ignore", json={"task_id": created.json()["id"]},
                          headers={"Origin": local_origin, "Sec-Fetch-Site": sec_site})
    assert ignored.status_code == 200

    tt = client.post("/api/timetable/import", json=[{"day": 1, "start": 1, "end": 2, "name": "高数", "weeks": "1-16周"}],
                     headers={"Origin": local_origin, "Sec-Fetch-Site": sec_site})
    assert tt.status_code == 200 and tt.json() == {"count": 1}


def test_date_only_is_visible_but_does_not_create_calendar_alarm(client):
    task = parse("高数作业：12月18日截止", today=date(2026, 12, 14))
    assert task["due_at"] is None and task["due_date_hint"] == "2026-12-18"
    row = client.post("/api/tasks", json=task).json()
    assert row["due_at"] is None and row["due_date_hint"] == "2026-12-18"
    assert "BEGIN:VEVENT" not in client.get("/api/export/ics").text
    exact = client.patch("/api/tasks/" + row["id"], json={"due_at": FRIDAY}).json()
    assert exact["due_date_hint"] is None
    assert "DTSTART;TZID=Asia/Shanghai:20261218T180000" in client.get("/api/export/ics").text


def test_old_manual_notice_cannot_silently_revert_deadline(client):
    first = client.post("/api/tasks", json=dict(MANUAL, due_at=FRIDAY)).json()
    proposed = client.post("/api/tasks", json=dict(MANUAL, due_at=SUNDAY))
    assert proposed.status_code == 409
    assert proposed.json()["detail"] == {
        "code": "manual_deadline_conflict", "due_at": FRIDAY, "due_date_hint": None,
    }
    confirmed = client.post("/api/tasks", json=dict(
        MANUAL, due_at=SUNDAY, replace_manual_deadline={"due_at": FRIDAY, "due_date_hint": None}
    ))
    assert confirmed.status_code == 201 and confirmed.json()["id"] == first["id"]
    replay = client.post("/api/tasks", json=dict(MANUAL, due_at=FRIDAY))
    assert replay.status_code == 409
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 1 and tasks[0]["due_at"] == SUNDAY


def test_stale_confirmation_is_not_accepted(client):
    task = client.post("/api/tasks", json=dict(MANUAL, due_at=FRIDAY)).json()
    later = "2026-12-21T19:00:00"
    client.patch("/api/tasks/" + task["id"], json={"due_at": later})
    response = client.post("/api/tasks", json=dict(
        MANUAL, due_at=SUNDAY, replace_manual_deadline={"due_at": FRIDAY, "due_date_hint": None}
    ))
    assert response.status_code == 409 and response.json()["detail"]["due_at"] == later


def test_old_local_database_is_migrated_without_losing_data(tmp_path):
    db_path = tmp_path / "legacy.db"
    from core.store import FIELDS
    with sqlite3.connect(db_path) as db:
        columns = ["id TEXT PRIMARY KEY"] + [f"{key} TEXT" for key in FIELDS if key not in {"id", "due_date_hint"}]
        db.execute("CREATE TABLE tasks (" + ", ".join(columns) + ")")
        db.execute("INSERT INTO tasks (id, title, due_at) VALUES ('keep', 'legacy', ?)", (FRIDAY,))
    assert Store(db_path).list()[0]["title"] == "legacy"
    assert Store(db_path).list()[0]["due_date_hint"] is None


def test_yiban_sync_checks_submission_without_leaking_body(monkeypatch):
    from adapters import yiban

    secret_essay = "PRIVATE_ESSAY_BODY_SHOULD_NOT_APPEAR_IN_TASK_OUTPUT"
    monkeypatch.setattr(yiban, "list_groups", lambda _: [{"id": "synthetic", "name": "合成课程"}])
    monkeypatch.setattr(yiban, "parse_homeworks", lambda _: [{
        "title": "合成练习", "status": "进行中", "flow": "", "href": "/group/synthetic/homework/24/detail",
    }])
    monkeypatch.setattr(yiban, "parse_exams", lambda _: [])

    def fake_get(url, _):
        if url.endswith("/detail"):
            return (
                '<form class="homework-editor">'
                f'<textarea class="wygiwys" name="content">{secret_essay}</textarea>'
                '<input class="submit-hw" type="button" value="重新提交">'
                '</form>'
            )
        return ""

    monkeypatch.setattr(yiban, "_get", fake_get)
    rows = yiban.sync([{"name": "synthetic", "value": "fixture"}])
    assert len(rows) == 1 and rows[0]["status"] == "done"
    assert secret_essay not in str(rows)
