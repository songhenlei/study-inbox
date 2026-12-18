"""性能优化与近实时事件（SQLite WAL / 读缓存失效 / ETag 304 / GZip / SSE / 自适应轮询）回归测试。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from core.store import Store

ROOT = Path(__file__).resolve().parents[1]


def test_store_wal_mode_indexes_and_version_bump(tmp_path):
    db_path = tmp_path / "wal.sqlite3"
    st = Store(db_path)
    with sqlite3.connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(tasks)").fetchall()}
        assert "idx_tasks_source_type" in indexes
        assert "idx_tasks_status_due" in indexes

    v0 = st.version
    st.upsert({
        "source": "manual",
        "native_id": "v1",
        "type": "homework",
        "title": "版本测试作业",
        "status": "todo",
        "url_kind": "none",
        "source_state": "manual",
    })
    assert st.version > v0
    v1 = st.version
    st.ignore("task", "manual:v1")
    assert st.version > v1
    v2 = st.version
    st.unignore("task", "manual:v1")
    assert st.version > v2


def test_api_tasks_etag_304_cache_invalidation_and_gzip(tmp_path, monkeypatch):
    import server.app as srv

    db = Store(tmp_path / "cache.sqlite3")
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "DEMO_MODE", False)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50000))

    # 写入足够数据以触发 GZipMiddleware（> 1024 bytes）
    db.upsert_many([
        {
            "source": "chaoxing",
            "native_id": f"gz:{i}",
            "type": "homework",
            "title": f"压缩测试作业标题第 {i} 项",
            "course": "高等数学A1",
            "due_at": "2026-12-25T23:59:00",
            "status": "todo",
            "url": f"https://mooc1.chaoxing.com/work/{i}",
            "url_kind": "detail",
            "source_state": "ok",
        }
        for i in range(15)
    ])

    r1 = client.get("/api/tasks", headers={"Accept-Encoding": "gzip"})
    assert r1.status_code == 200
    assert r1.headers.get("content-encoding") == "gzip"
    etag1 = r1.headers.get("etag")
    assert etag1
    assert len(r1.json()) == 15

    # 携带相同 ETag 返回 304 Not Modified
    r2 = client.get("/api/tasks", headers={"If-None-Match": etag1})
    assert r2.status_code == 304

    # 变更数据后缓存立即失效，ETag 变化且返回新条数
    r_post = client.post(
        "/api/tasks",
        headers={"Origin": "http://127.0.0.1:8789"},
        json={
            "source": "manual",
            "native_id": "new-1",
            "type": "homework",
            "title": "新增触发缓存失效",
            "status": "todo",
            "url_kind": "none",
            "source_state": "manual",
        },
    )
    assert r_post.status_code == 201
    r3 = client.get("/api/tasks", headers={"If-None-Match": etag1})
    assert r3.status_code == 200
    assert r3.headers.get("etag") != etag1
    assert len(r3.json()) == 16


def test_api_events_sse_and_revision_bump_and_static_cache_headers(tmp_path, monkeypatch):
    import server.app as srv

    db = Store(tmp_path / "sse.sqlite3")
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "DEMO_MODE", False)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50000))

    rev0 = client.get("/api/revision").json()["rev"]
    r_sse = client.get("/api/events?once=1")
    assert r_sse.status_code == 200
    assert "text/event-stream" in r_sse.headers.get("content-type", "")
    assert "event: ready" in r_sse.text
    assert f'"rev": {rev0}' in r_sse.text

    # 写入任务应推进 revision
    client.post(
        "/api/tasks",
        headers={"Origin": "http://127.0.0.1:8789"},
        json={
            "source": "manual",
            "native_id": "sse-1",
            "type": "homework",
            "title": "触发 SSE 修订号",
            "status": "todo",
            "url_kind": "none",
            "source_state": "manual",
        },
    )
    rev1 = client.get("/api/revision").json()["rev"]
    assert rev1 > rev0

    # 版本化静态资源带长缓存，HTML 带 no-cache
    r_js = client.get("/web/app.js?v=20261216be")
    assert r_js.status_code == 200
    assert "max-age=86400" in (r_js.headers.get("cache-control") or "")
    r_html = client.get("/web/")
    assert r_html.status_code == 200
    assert "no-cache" in (r_html.headers.get("cache-control") or "")


def test_frontend_adaptive_polling_and_sse_wired():
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'new EventSource(api + "/api/events")' in js
    assert "FAST_PLATFORMS" in js
    assert "POLL_DEFAULTS_MS" in js
    assert "refreshSecondaryMeta" in js
