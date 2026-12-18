import json
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient

from adapters import jw
from core.store import Store


RAW = {"xmlbmc": "合成项目类别", "zgfzyq": "9.00", "sjyxfz": 0, "thfzcz": "0", "hdfz": 44, "xh_id": "synthetic"}
ITEM = {"category": "合成项目类别", "required": "9.00", "earned": 0, "returned": "0"}
FETCHED = "2040-01-01T12:00:00"


def page(total, number, items):
    return json.dumps({"totalCount": total, "currentPage": number, "items": items}, ensure_ascii=False)


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result.url = jw.INNOVATION_API_URL
    result.encoding = "utf-8"
    result._content = body.encode("utf-8")
    return result


def test_innovation_fetch_paginates_whitelists_and_preserves_zero_and_missing():
    session = Mock()
    session.post.side_effect = [
        response(page(21, 1, [RAW] * 20)),
        response(page(21, 2, [{"xmlbmc": "另一个项目", "zgfzyq": "", "sjyxfz": None}])),
    ]
    rows, status = jw.fetch_innovation(session, timeout=2)
    assert status == "ok"
    assert rows == [ITEM] * 20 + [{"category": "另一个项目", "required": "", "earned": None, "returned": None}]
    for number, call in enumerate(session.post.call_args_list, 1):
        assert call.args == (jw.INNOVATION_API_URL,)
        assert call.kwargs["data"] == {"queryModel.showCount": "20", "queryModel.currentPage": str(number)}
        assert call.kwargs["timeout"] == 2


def test_innovation_fetch_complete_empty():
    session = Mock()
    session.post.return_value = response(page(0, 1, []))
    assert jw.fetch_innovation(session) == ([], "ok")


@pytest.mark.parametrize(("pages", "status"), [
    ([response("<html>统一身份认证</html>")], "needs_reauth"),
    ([response("", 401)], "needs_reauth"),
    ([response("", 483)], "needs_vpn"),
    ([requests.Timeout()], "needs_vpn"),
    ([response("<html>页面不可用</html>")], "error"),
    ([response('{"items": []}')], "error"),
    ([response(page(1, 1, []))], "error"),
    ([response(page(201, 1, [RAW] * 20))], "error"),
    ([response(page(21, 1, [RAW] * 20)), response(page(22, 2, [RAW, RAW]))], "error"),
    ([response(page(21, 1, [RAW] * 20)), response(page(21, 1, [RAW]))], "error"),
    ([response(page(21, 1, [RAW] * 20)), response("", 500)], "error"),
])
def test_innovation_fetch_rejects_failed_or_incomplete_results(pages, status):
    session = Mock()
    session.post.side_effect = pages
    assert jw.fetch_innovation(session) == ([], status)
    assert session.post.call_count == len(pages)


def test_innovation_store_round_trip_and_old_db_migration(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE course_scores (source TEXT, course TEXT, score TEXT, max_score TEXT, "
                   "class_avg TEXT, attendance TEXT, updated_at TEXT, PRIMARY KEY (source, course))")
        db.execute("INSERT INTO course_scores (source, course, score) VALUES ('jw', 'synthetic', '77')")
    store = Store(path)
    assert store.list_scores("jw")[0]["score"] == "77"
    assert store.list_innovation() == {"items": [], "fetched_at": None, "status": "idle"}
    rows = [ITEM, {"category": "另一个项目", "required": "", "earned": 0.0, "returned": None}]
    store.replace_innovation("jw", rows, complete=True, fetched_at=FETCHED)
    store.replace_innovation("other", [], complete=True, fetched_at=FETCHED)
    store = Store(path)
    saved = {"items": rows, "fetched_at": FETCHED, "status": "ok"}
    assert store.list_innovation() == saved
    store.replace_innovation("jw", [], complete=False, status="needs_reauth")
    assert store.list_innovation() == dict(saved, status="needs_reauth")
    store.replace_innovation("jw", [], complete=True, fetched_at="2030-01-01T00:00:00")
    assert store.list_innovation() == dict(saved, status="needs_reauth")
    store.replace_innovation("jw", [], complete=True, fetched_at="2040-01-02T00:00:00")
    assert store.list_innovation() == {"items": [], "fetched_at": "2040-01-02T00:00:00", "status": "ok"}
    assert store.list_innovation("other") == {"items": [], "fetched_at": FETCHED, "status": "ok"}


def test_innovation_api_sync_and_fallback(monkeypatch, tmp_path):
    from server import app as srv

    monkeypatch.setattr(srv, "store", Store(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(srv, "ROOT", tmp_path)
    monkeypatch.setattr(srv, "sync_state", {})
    cookie = tmp_path / "cookies.json"
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))
    payload = {"tasks": [], "innovation": [ITEM], "innovation_complete": True,
               "innovation_status": "ok", "innovation_fetched_at": FETCHED}
    returncode = 0

    def fake_run(cmd, **kwargs):
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, stderr="NEEDS_REAUTH")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))
    origin = {"Origin": "http://127.0.0.1:8788"}
    endpoint = "/api/innovation-credits"
    sync = "/api/sync/jw"
    empty = {"source": "jw", "items": [], "fetched_at": None, "status": "idle"}
    assert client.get(endpoint).json() == empty
    assert client.post(sync, headers=origin).status_code == 400
    assert client.get(endpoint).json() == empty
    cookie.write_text("[]", encoding="utf-8")
    assert client.post(sync, headers=origin).status_code == 200
    result = client.get(endpoint)
    assert result.headers["cache-control"] == "no-store"
    saved = {"source": "jw", "items": [ITEM], "fetched_at": FETCHED, "status": "ok"}
    assert result.json() == saved
    payload.update(innovation=[], innovation_complete=False, innovation_status="error")
    assert client.post(sync, headers=origin).status_code == 200
    assert client.get(endpoint).json() == dict(saved, status="error")
    returncode = 2
    assert client.post(sync, headers=origin).status_code == 401
    assert client.get(endpoint).json() == dict(saved, status="needs_reauth")
    returncode = 0
    payload.update(innovation_complete=True, innovation_status="ok")
    assert client.post(sync, headers=origin).status_code == 200
    assert client.get(endpoint).json() == dict(saved, items=[])
