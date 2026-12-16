from datetime import datetime, timedelta

from core.store import Store, now


def _task(**kw):
    base = {
        "id": "x:1",
        "source": "x",
        "native_id": "1",
        "type": "exam",
        "title": "T",
        "course": "C",
        "due_at": None,
        "status": "done",
        "url": None,
        "url_kind": "none",
        "source_state": "ok",
    }
    base.update(kw)
    return base


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def test_prune_expired_exams_retains_last_seven_days(tmp_path):
    base = datetime.fromisoformat(now())
    old_end = base - timedelta(days=8)
    recent_end = base - timedelta(days=6)
    store = Store(tmp_path / "e.db")
    rows = [
        _task(id="range-old", start_at=_iso(old_end - timedelta(days=5)), due_at=_iso(old_end), status="done"),
        _task(id="start-only-old", start_at=_iso(old_end - timedelta(days=1)), status="done"),
        _task(id="due-only-old", due_at=_iso(old_end), status="todo"),
        _task(id="range-recent", start_at=_iso(recent_end - timedelta(days=5)), due_at=_iso(recent_end), status="done"),
        _task(id="future", start_at=_iso(base + timedelta(days=1)), due_at=_iso(base + timedelta(days=2)), status="todo"),
        _task(id="no-time-done", status="done"),
        _task(id="ignored-old", start_at=_iso(old_end - timedelta(days=5)), due_at=_iso(old_end), status="done"),
        _task(id="course-old", course="旧课", start_at=_iso(old_end - timedelta(days=5)), due_at=_iso(old_end), status="done"),
    ]
    store.upsert_many(rows)
    store.ignore("task", "ignored-old")
    store.ignore("course", "x|旧课")

    removed = store.prune_expired_exams()

    with store.connect() as db:
        ids = {row["id"] for row in db.execute("SELECT id FROM tasks")}
    assert removed == 3
    assert {"range-old", "start-only-old", "due-only-old"}.isdisjoint(ids)
    assert {"range-recent", "future", "no-time-done", "ignored-old", "course-old"} <= ids
    assert all(t["type"] == "exam" for t in store.list())


def test_prune_expired_exams_does_not_touch_homework(tmp_path):
    base = datetime.fromisoformat(now())
    store = Store(tmp_path / "h.db")
    store.upsert(_task(id="old-hw", type="homework", due_at=_iso(base - timedelta(days=30)), status="done"))
    assert store.prune_expired_exams() == 0
    assert {t["id"] for t in store.list()} == {"old-hw"}
