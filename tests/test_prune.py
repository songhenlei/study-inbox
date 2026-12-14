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


def test_prune_only_done_and_expired(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task(id="old-done", due_at="2020-01-01T00:00:00", status="done"))
    store.upsert(_task(id="future-done", due_at="2099-01-01T00:00:00", status="done"))
    store.upsert(_task(id="old-todo", due_at="2020-01-01T00:00:00", status="todo"))
    store.upsert(_task(id="no-due-done", due_at=None, status="done"))

    removed = store.prune_completed()
    ids = {t["id"] for t in store.list()}

    assert removed == 1
    assert "old-done" not in ids
    assert {"future-done", "old-todo", "no-due-done"} <= ids
