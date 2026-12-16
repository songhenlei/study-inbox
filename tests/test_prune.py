from core.store import Store


def _task(**kw):
    base = {
        "id": "x:1",
        "source": "x",
        "native_id": "1",
        "type": "homework",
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


def test_prune_only_done_and_expired_homework_and_notice(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task(id="old-hw-done", type="homework", due_at="2020-01-01T00:00:00", status="done"))
    store.upsert(_task(id="old-notice-done", type="notice", due_at="2020-01-01T00:00:00", status="done"))
    store.upsert(_task(id="old-exam-done", type="exam", due_at="2020-01-01T00:00:00", status="done"))
    store.upsert(_task(id="old-course-done", type="course", due_at="2020-01-01T00:00:00", status="done"))
    store.upsert(_task(id="future-done", type="homework", due_at="2099-01-01T00:00:00", status="done"))
    store.upsert(_task(id="old-todo", type="homework", due_at="2020-01-01T00:00:00", status="todo"))
    store.upsert(_task(id="no-due-done", type="homework", due_at=None, status="done"))
    store.upsert(_task(id="no-due-notice", type="notice", due_at=None, status="done"))
    store.upsert(_task(id="no-due-todo", type="homework", due_at=None, status="todo"))
    store.upsert(_task(id="no-due-exam", type="exam", due_at=None, status="done"))
    store.upsert(_task(id="ignored-null", source="yiban", course="某课", type="homework", due_at=None, status="done"))
    store.ignore("task", "ignored-null")
    store.upsert(_task(
        id="course-null", source="chaoxing", native_id="c1", course="C程序设计",
        type="homework", due_at=None, status="done",
    ))
    store.ignore("course", "chaoxing|C程序设计")

    removed = store.prune_completed()
    ids = {t["id"] for t in store.list()}

    assert removed == 4
    assert "old-hw-done" not in ids
    assert "old-notice-done" not in ids
    assert "no-due-done" not in ids
    assert "no-due-notice" not in ids
    # 考试历史、提前完成、未完成（含已过期）必须保留
    assert {"old-exam-done", "old-course-done", "future-done", "old-todo", "no-due-todo", "no-due-exam"} <= ids
    with store.connect() as db:
        kept = {row["id"] for row in db.execute("SELECT id FROM tasks")}
    assert {"ignored-null", "course-null"} <= kept


def test_prune_preserves_expired_done_exam_across_sync_upsert(tmp_path):
    store = Store(tmp_path / "t2.db")
    store.upsert_many([
        _task(id="jw:exam1", source="jw", native_id="exam1", type="exam", due_at="2025-01-10T08:30:00", status="done"),
        _task(id="cx:hw1", source="chaoxing", native_id="hw1", type="homework", due_at="2025-01-10T23:59:00", status="done"),
    ])
    assert store.prune_completed() == 1
    remaining = {t["id"] for t in store.list()}
    assert remaining == {"jw:exam1"}
