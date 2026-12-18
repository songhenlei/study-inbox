from core.store import Store


def _task(**kw):
    base = {
        "id": "chaoxing:x1",
        "source": "chaoxing",
        "native_id": "x1",
        "type": "homework",
        "title": "第一章练习",
        "course": "高等数学",
        "due_at": "2026-12-18T23:59:00",
        "status": "todo",
        "url": "https://example.invalid/1",
        "url_kind": "detail",
        "source_state": "ok",
    }
    base.update(kw)
    return base


def test_local_done_survives_sync(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task())
    store.patch("chaoxing:x1", {"status": "done"})
    assert store.list()[0]["confirmed_at"] is not None
    # 平台还没更新，下一次同步仍报 todo
    store.upsert(_task())
    assert store.list()[0]["status"] == "done"


def test_undo_clears_confirmation_and_survives_platform_done(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task())
    store.patch("chaoxing:x1", {"status": "done"})
    store.patch("chaoxing:x1", {"status": "todo"})
    assert store.list()[0]["confirmed_at"] is None
    store.upsert(_task(status="done"))
    assert store.list()[0]["status"] == "todo"


def test_platform_done_sets_done(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task(status="done"))
    assert store.list()[0]["status"] == "done"


def test_local_confirmation_survives_platform_done_then_reopen(tmp_path):
    store = Store(tmp_path / "t.db")
    store.upsert(_task())
    stamp = store.patch("chaoxing:x1", {"status": "done"})["confirmed_at"]
    store.upsert(_task(status="done", confirmed_at=None))
    for status in ("unknown", "todo"):
        row = store.upsert(_task(status=status, title="平台更新标题"))
        assert (row["status"], row["confirmed_at"], row["title"]) == ("done", stamp, "平台更新标题")


def test_deadline_patch_does_not_pin_platform_done(tmp_path):
    store = Store(tmp_path / "t.db")
    row = store.upsert(_task(status="done"))
    patched = store.patch(row["id"], {"due_at": None})
    assert patched["confirmed_at"] is None
    assert store.upsert(_task(status="todo"))["status"] == "todo"
