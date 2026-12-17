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


def test_demo_disables_platform_operations_but_keeps_local_import(tmp_path, monkeypatch):
    demo_db = tmp_path / "demo.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(demo_db))
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "DEMO_MODE", True)
    monkeypatch.setattr(module, "store", Store(demo_db))
    seed_demo(module.store)
    with TestClient(module.app, base_url="http://127.0.0.1:8790", client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/tasks").headers["x-study-inbox-demo"] == "1"
        assert client.get("/api/adapters").json() == []
        assert client.post("/api/login/chaoxing").status_code == 403
        assert client.post("/api/sync/chaoxing").status_code == 403
        assert client.post("/api/open", json={}).status_code == 403
        task = client.post("/api/import/paste", json={"text": "新样例作业 明天 20:00"}).json()["draft"]
        assert client.post("/api/tasks", json=task).status_code == 201
        assert "BEGIN:VEVENT" in client.get("/api/export/ics").text
