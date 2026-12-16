"""彻底删除 + 屏蔽键防复活 + 旧忽略迁移 + UI 静态检查测试。"""

import importlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.store import Store

ORIGIN = "http://127.0.0.1:8789"
ROOT = Path(__file__).resolve().parents[1]


def _task(native_id="hw1", *, source="chaoxing", course="线性代数", title="第一章习题", due_at="2026-12-25T23:59:00"):
    return {
        "source": source,
        "native_id": native_id,
        "type": "homework",
        "title": title,
        "course": course,
        "due_at": due_at,
        "status": "todo",
        "url": "https://mooc1.chaoxing.com/work/1",
        "url_kind": "detail",
        "source_state": "ok",
    }


def _online_course(course_id="c1", name="线性代数"):
    return {
        "course_id": course_id,
        "name": name,
        "clazz_id": "clz1",
        "open_url": "https://mooc1.chaoxing.com/course/1",
        "chapter_count": 3,
        "items_total": 10,
        "items_done": 1,
        "chapters": [
            {"no": 1, "title": "第一章", "items": [{"kind": "video", "title": "1.1", "status": "todo", "url": "https://mooc1.chaoxing.com/v1"}]}
        ],
    }


@pytest.fixture
def env_client(tmp_path, monkeypatch):
    db_path = tmp_path / "delete.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(db_path))
    monkeypatch.delenv("STUDY_INBOX_LAN", raising=False)
    module = importlib.import_module("server.app")
    st = Store(db_path)
    monkeypatch.setattr(module, "store", st)
    monkeypatch.setattr(module, "DEMO_MODE", False)
    with TestClient(module.app, base_url=ORIGIN) as client:
        yield db_path, st, client


def test_delete_task_removes_row_and_blocks_resurrection(env_client):
    db_path, st, client = env_client
    st.upsert_many([_task("hw1", title="作业一"), _task("hw2", title="作业二")])

    r = client.delete("/api/tasks/chaoxing:hw1", headers={"Origin": ORIGIN})
    assert r.status_code == 200
    assert r.json() == {"deleted": True, "removed": 1}

    # 数据库 tasks 表中确实已无该行
    with sqlite3.connect(db_path) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM tasks").fetchall()]
        tombstones = db.execute("SELECT kind, ref FROM ignored").fetchall()
    assert ids == ["chaoxing:hw2"]
    assert ("task", "chaoxing:hw1") in tombstones

    # 重新同步相同任务不会复活，也不再出现在 /api/tasks 与 /api/export/ics
    st.upsert_many([_task("hw1", title="作业一（重推）"), _task("hw2", title="作业二")])
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw2"]
    ics = client.get("/api/export/ics").text
    assert "作业一" not in ics
    assert "作业二" in ics
    with sqlite3.connect(db_path) as db:
        assert [row[0] for row in db.execute("SELECT id FROM tasks").fetchall()] == ["chaoxing:hw2"]


def test_delete_course_removes_tasks_and_online_course_and_blocks_sync(env_client):
    db_path, st, client = env_client
    st.upsert_many([
        _task("hw1", course="线性代数", title="线代一"),
        _task("hw2", course="线性代数", title="线代二"),
        _task("hw3", course="高等数学", title="高数一"),
    ])
    st.replace_online_courses("chaoxing", [_online_course("1", "线性代数"), _online_course("2", "高等数学")])

    r = client.post(
        "/api/delete",
        json={"source": "chaoxing", "course": "线性代数"},
        headers={"Origin": ORIGIN},
    )
    assert r.status_code == 200
    assert r.json() == {"deleted": True, "tasks_deleted": 2, "online_courses_deleted": 1}

    with sqlite3.connect(db_path) as db:
        assert [row[0] for row in db.execute("SELECT id FROM tasks").fetchall()] == ["chaoxing:hw3"]
        assert [row[0] for row in db.execute("SELECT name FROM online_courses").fetchall()] == ["高等数学"]

    # 再次同步该课的新任务与网课记录，全部被屏蔽不入库
    st.upsert_many([_task("hw99", course="线性代数", title="线代新作业"), _task("hw3", course="高等数学", title="高数一")])
    st.replace_online_courses("chaoxing", [_online_course("1", "线性代数"), _online_course("2", "高等数学")])
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw3"]
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学"]


def test_legacy_ignored_rows_are_purged_on_store_migration(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    st1 = Store(db_path)
    st1.upsert_many([
        _task("old_task", course="离散数学", title="旧被忽略作业"),
        _task("old_course_hw", course="已忽略课程", title="旧课作业"),
        _task("keep_me", course="高等数学", title="保留作业"),
    ])
    st1.replace_online_courses("chaoxing", [_online_course("c1", "已忽略课程"), _online_course("c2", "高等数学")])

    # 模拟旧版数据库：tasks/online_courses 里仍留存着已被 ignored 标记的行
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO ignored (kind, ref, created_at) VALUES ('task', 'chaoxing:old_task', '2026-12-14')")
        db.execute("INSERT INTO ignored (kind, ref, created_at) VALUES ('course', 'chaoxing|已忽略课程', '2026-12-14')")

    # 重新打开 Store 时应自动清理旧的被忽略行，同时保留屏蔽键与无关数据
    st2 = Store(db_path)
    with sqlite3.connect(db_path) as db:
        task_ids = [r[0] for r in db.execute("SELECT id FROM tasks").fetchall()]
        oc_names = [r[0] for r in db.execute("SELECT name FROM online_courses").fetchall()]
    assert task_ids == ["chaoxing:keep_me"]
    assert oc_names == ["高等数学"]
    assert ("task", "chaoxing:old_task") in st2.ignored()
    assert ("course", "chaoxing|已忽略课程") in st2.ignored()


def test_delete_endpoints_enforce_local_origin_protection(env_client):
    _, st, client = env_client
    st.upsert_many([_task("hw1")])
    assert client.post("/api/delete", json={"task_id": "chaoxing:hw1"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.delete("/api/tasks/chaoxing:hw1", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/delete", json={}, headers={"Origin": ORIGIN}).status_code == 400
    assert len(client.get("/api/tasks").json()) == 1


def test_frontend_removed_ignored_tab_and_uses_delete_buttons():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'data-tab="ignored"' not in html
    assert 'id="restore-ignored"' not in html
    assert "恢复忽略" not in html
    assert "renderIgnoredPanel" not in js
    assert "refreshIgnoredButton" not in js
    assert '"/api/delete"' in js
    assert '"删除"' in js
    assert '"删除此课程"' in js
