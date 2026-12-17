import importlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from core.store import Store


@pytest.fixture
def app_module(tmp_path, monkeypatch):
    db = tmp_path / "sync-test.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(db))
    app = importlib.import_module("server.app")
    monkeypatch.setattr(app, "store", Store(db))
    monkeypatch.setattr(app, "sync_state", {})
    return app


def test_only_one_sync_per_platform(app_module, monkeypatch):
    started, release = Event(), Event()

    def fake_sync(platform, _):
        started.set()
        assert release.wait(3)
        return {"platform": platform, "synced": 0}

    monkeypatch.setattr(app_module, "_sync_platform_data", fake_sync)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(app_module.sync_platform, "yiban")
        try:
            assert started.wait(3)
            with pytest.raises(HTTPException) as exc:
                app_module.sync_platform("yiban")
            assert exc.value.status_code == 409
        finally:
            release.set()
        assert job.result(timeout=3)["synced"] == 0


def test_sync_failure_preserves_old_data_and_last_success(app_module, monkeypatch):
    app_module.store.upsert(dict(
        source="yiban", native_id="synthetic-1", type="homework", title="合成作业",
        status="unknown", url_kind="none", source_state="ok",
    ))
    with TestClient(app_module.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000)) as client:
        def fake_sync(platform, _):
            return {"platform": platform, "synced": 1}

        def yiban_status():
            return next(item["sync"] for item in client.get("/api/adapters").json() if item["platform"] == "yiban")

        monkeypatch.setattr(app_module, "_sync_platform_data", fake_sync)
        assert client.post("/api/sync/yiban").status_code == 200
        last = yiban_status()
        assert last["state"] == "ok" and last["last_success_at"]

        def session_expired(*_):
            raise HTTPException(401)

        monkeypatch.setattr(app_module, "_sync_platform_data", session_expired)
        assert client.post("/api/sync/yiban").status_code == 401
        failed = yiban_status()
        assert failed["state"] == "needs_reauth"
        assert failed["last_success_at"] == last["last_success_at"]
        assert len(client.get("/api/tasks").json()) == 1
