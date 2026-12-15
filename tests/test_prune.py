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

    removed = store.prune_completed()
    ids = {t["id"] for t in store.list()}

    assert removed == 2
    assert "old-hw-done" not in ids
    assert "old-notice-done" not in ids
    # 考试历史（done + 过期）必须保留
    assert {"old-exam-done", "old-course-done", "future-done", "old-todo", "no-due-done"} <= ids


def test_prune_preserves_expired_done_exam_across_sync_upsert(tmp_path):
    store = Store(tmp_path / "t2.db")
    store.upsert_many([
        _task(id="jw:exam1", source="jw", native_id="exam1", type="exam", due_at="2025-01-10T08:30:00", status="done"),
        _task(id="cx:hw1", source="chaoxing", native_id="hw1", type="homework", due_at="2025-01-10T23:59:00", status="done"),
    ])
    assert store.prune_completed() == 1
    remaining = {t["id"] for t in store.list()}
    assert remaining == {"jw:exam1"}
