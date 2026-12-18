import importlib
from datetime import datetime

from fastapi.testclient import TestClient

from core.store import Store
from server.demo import seed_demo


def test_demo_seed_has_no_real_links_and_relative_dates(tmp_path):
    store = Store(tmp_path / "demo.sqlite3")
    seed_demo(store, datetime(2026, 12, 14, 10))
    rows = store.list()
    assert len(rows) == 4
    assert all(row["native_id"].startswith("demo-") and not row["url"] for row in rows)
    assert rows[0]["due_at"] == "2026-12-15T21:00:00"
    assert rows[-1]["due_at"] is None and rows[-1]["due_date_hint"] == "2026-12-17"


def test_demo_seed_populates_term_timetable_schedule_and_timed_exam(tmp_path):
    store = Store(tmp_path / "demo.sqlite3")
    now = datetime(2026, 12, 16, 10)  # 周三 -> 本周第一天周一为 2026-12-14
    seed_demo(store, now)

    term = store.get_term_with_calendar()
    assert term["configured"] is True
    assert term["manual"] is True
    assert term["start"] == "2026-12-14"
    assert term["weeks"] == 16
    assert len(term["times"]) == 12 and term["duration"] == 45

    courses = store.list_timetable()
    assert len(courses) == 3
    assert any(c["note"] == "带习题册和草稿纸" for c in courses)
    assert any(c["note"] == "自备笔记本电脑" for c in courses)
    assert all(c["source"] == "jw" and c["kch"] and c["credit"] for c in courses)

    events = store.list_schedule_events()
    assert len(events) == 2
    assert events[0]["start_at"] == "2026-12-16T16:30:00"
    assert events[0]["note"] == "带上第三章错题本"
    assert events[1]["start_at"] == "2026-12-17T19:00:00"
    assert events[1]["note"] == "核对演示分工"

    exams = [row for row in store.list() if row["type"] == "exam"]
    assert len(exams) == 1
    assert exams[0]["start_at"] == "2026-12-18T14:00:00"
    assert exams[0]["due_at"] == "2026-12-18T16:00:00"

    # 重复调用不应制造重复日程或重复课程
    seed_demo(store, now)
    assert len(store.list_timetable()) == 3
    assert len(store.list_schedule_events()) == 2


def test_demo_disables_platform_operations_but_keeps_local_import(tmp_path, monkeypatch):
    demo_db = tmp_path / "demo.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(demo_db))
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "DEMO_MODE", True)
    monkeypatch.setattr(module, "store", Store(demo_db))
    seed_demo(module.store, datetime(2026, 12, 16, 10))
    with TestClient(module.app, base_url="http://127.0.0.1:8790", client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/tasks").headers["x-study-inbox-demo"] == "1"
        assert client.get("/api/adapters").json() == []
        assert client.post("/api/login/chaoxing").status_code == 403
        assert client.post("/api/sync/chaoxing").status_code == 403
        assert client.post("/api/open", json={}).status_code == 403
        task = client.post("/api/import/paste", json={"text": "新样例作业 明天 20:00"}).json()["draft"]
        assert client.post("/api/tasks", json=task).status_code == 201
        assert "BEGIN:VEVENT" in client.get("/api/export/ics").text


def test_demo_defense_flow_and_schedule_ics_export(tmp_path, monkeypatch):
    demo_db = tmp_path / "demo-defense.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(demo_db))
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "DEMO_MODE", True)
    monkeypatch.setattr(module, "store", Store(demo_db))
    seed_demo(module.store, datetime(2026, 12, 16, 10))

    with TestClient(module.app, base_url="http://127.0.0.1:8791", client=("127.0.0.1", 50000)) as client:
        # 按 docs/答辩速查.md 连续粘贴两句同课同名不同截止时刻的通知
        first = client.post(
            "/api/import/paste",
            json={"text": "《高等数学（示例）》第三章练习作业 后天 20:00 前提交"},
        ).json()["draft"]
        assert client.post("/api/tasks", json=first).status_code == 201

        second = client.post(
            "/api/import/paste",
            json={"text": "《高等数学（示例）》第三章练习作业 后天 21:00 前提交"},
        ).json()["draft"]
        conflict = client.post("/api/tasks", json=second)
        assert conflict.status_code == 409
        detail = conflict.json()["detail"]
        assert detail["code"] == "manual_deadline_conflict"
        confirmed = client.post("/api/tasks", json={
            **second,
            "replace_manual_deadline": {
                "due_at": detail["due_at"],
                "due_date_hint": detail["due_date_hint"],
            },
        })
        assert confirmed.status_code == 201
        assert len(client.get("/api/tasks").json()) == 5

        # 日程表与学期起点非空，且「导出日程」按钮对应的 /api/export/schedule.ics 返回 200
        assert client.get("/api/term").json()["start"] == "2026-12-14"
        assert len(client.get("/api/timetable").json()) == 3
        assert len(client.get("/api/schedule").json()) == 2

        ics = client.get("/api/export/schedule.ics")
        assert ics.status_code == 200
        assert ics.headers["content-type"] == "text/calendar; charset=utf-8"
        assert all(len(line) <= 75 for line in ics.content.split(b"\r\n"))
        text = ics.text.replace("\r\n ", "")
        assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
        assert text.endswith("END:VCALENDAR\r\n")
        # 3 门课 * 16 周 + 2 项日程 + 1 场固定考试 = 51 个 VEVENT
        assert text.count("BEGIN:VEVENT") == 51
        uids = [line for line in text.splitlines() if line.startswith("UID:")]
        assert len(set(uids)) == 51
        for expected in (
            "SUMMARY:高等数学（示例）",
            "SUMMARY:程序设计（示例）",
            "SUMMARY:大学物理（示例）",
            r"DESCRIPTION:陈老师\n带习题册和草稿纸",
            r"DESCRIPTION:林老师\n自备笔记本电脑",
            "DTSTART;TZID=Asia/Shanghai:20261214T080000",
            "SUMMARY:高数答疑（示例）",
            "DESCRIPTION:带上第三章错题本",
            "DTSTART;TZID=Asia/Shanghai:20261216T163000",
            "SUMMARY:程序设计小组讨论（示例）",
            "DESCRIPTION:核对演示分工",
            "SUMMARY:期末考试安排",
            "DTSTART;TZID=Asia/Shanghai:20261218T140000",
            "DTEND;TZID=Asia/Shanghai:20261218T160000",
        ):
            assert expected in text
