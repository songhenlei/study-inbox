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

    def due(days, clock="21:00:00"):
        return f"{(today + timedelta(days=days)).isoformat()}T{clock}"

    shared = {"source_state": "ok", "url_kind": "none"}
    return store.upsert_many([
        dict(shared, source="chaoxing", native_id="demo-hw-1", type="homework",
             course="高等数学（示例）", title="极限练习", due_at=due(1), status="todo"),
        dict(shared, source="chaoxing", native_id="demo-hw-2", type="homework",
             course="程序设计（示例）", title="循环与数组", due_at=due(4), status="todo"),
        dict(shared, source="yiban", native_id="demo-exam-1", type="exam",
             course="程序设计（示例）", title="期末考试安排", due_at=due(6, "14:00:00"), status="unknown"),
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
