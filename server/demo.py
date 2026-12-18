"""Start an isolated, disposable demonstration from synthetic data only."""

import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.store import Store

DISPLAY_TIMEZONE = timezone(timedelta(hours=8))


def seed_demo(store, now=None):
    """Generate dates relative to the demo, so it does not go stale."""
    now = now or datetime.now(DISPLAY_TIMEZONE)
    today = now.date()
    week1_monday = today - timedelta(days=today.weekday())

    def due(days, clock="21:00:00"):
        return f"{(today + timedelta(days=days)).isoformat()}T{clock}"

    store.set_term_settings({
        "manual": True,
        "start": week1_monday.isoformat(),
        "weeks": 16,
    })
    store.replace_timetable([
        {
            "day": 1,
            "start": 1,
            "end": 2,
            "name": "高等数学（示例）",
            "weeks": "1-16周",
            "room": "教学楼 A201",
            "teacher": "陈老师",
            "kch": "DEMO101",
            "credit": "4.0",
            "note": "带习题册和草稿纸",
        },
        {
            "day": 2,
            "start": 3,
            "end": 4,
            "name": "程序设计（示例）",
            "weeks": "1-16周",
            "room": "实验楼 302",
            "teacher": "林老师",
            "kch": "DEMO202",
            "credit": "3.0",
            "note": "自备笔记本电脑",
        },
        {
            "day": 4,
            "start": 6,
            "end": 7,
            "name": "大学物理（示例）",
            "weeks": "1-16周",
            "room": "理学楼 B105",
            "teacher": "周老师",
            "kch": "DEMO303",
            "credit": "3.5",
            "note": None,
        },
    ], source="jw")
    if not store.list_schedule_events():
        store.create_schedule_event({
            "title": "高数答疑（示例）",
            "start_at": due(0, "16:30:00"),
            "end_at": due(0, "17:30:00"),
            "location": "图书馆三层研讨室",
            "note": "带上第三章错题本",
        }, source="manual")
        store.create_schedule_event({
            "title": "程序设计小组讨论（示例）",
            "start_at": due(1, "19:00:00"),
            "end_at": due(1, "20:15:00"),
            "location": "创新工坊 204",
            "note": "核对演示分工",
        }, source="manual")

    shared = {"source_state": "ok", "url_kind": "none"}
    return store.upsert_many([
        dict(shared, source="chaoxing", native_id="demo-hw-1", type="homework",
             course="高等数学（示例）", title="极限练习", due_at=due(1), status="todo"),
        dict(shared, source="chaoxing", native_id="demo-hw-2", type="homework",
             course="程序设计（示例）", title="循环与数组", due_at=due(4), status="todo"),
        dict(shared, source="yiban", native_id="demo-exam-1", type="exam",
             course="程序设计（示例）", title="期末考试安排",
             start_at=due(2, "14:00:00"), due_at=due(2, "16:00:00"), status="unknown"),
        dict(shared, source="manual", native_id="demo-note-1", type="notice",
             course="大学物理（示例）", title="实验报告", status="unknown",
             due_date_hint=(today + timedelta(days=3)).isoformat()),
    ])


def main(*, open_browser=False):
    from server.launch import serve

    # Do not reuse the normal database or any login files. Only this process sees
    # these settings; closing it discards all demo edits.
    with tempfile.TemporaryDirectory(prefix="study-inbox-demo-") as directory:
        db_path = Path(directory) / "demo.sqlite3"
        seed_demo(Store(db_path))
        os.environ["STUDY_INBOX_DB"] = str(db_path)
        os.environ["STUDY_INBOX_DEMO"] = "1"
        return serve(8790, open_browser=open_browser)


if __name__ == "__main__":
    raise SystemExit(main())
