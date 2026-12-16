"""双重保险（可撤销「忽略」 + 已忽略页「彻底删除」）测试。"""

import importlib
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
    db_path = tmp_path / "two_stage.sqlite3"
    monkeypatch.setenv("STUDY_INBOX_DB", str(db_path))
    monkeypatch.delenv("STUDY_INBOX_LAN", raising=False)
    module = importlib.import_module("server.app")
    st = Store(db_path)
    monkeypatch.setattr(module, "store", st)
    monkeypatch.setattr(module, "DEMO_MODE", False)
    with TestClient(module.app, base_url=ORIGIN) as client:
        yield db_path, st, client


def test_ignore_hides_without_deleting_row_and_can_restore(env_client):
    db_path, st, client = env_client
    st.upsert_many([_task("hw1", title="线代第一章"), _task("hw2", title="线代第二章")])

    # 第一重：忽略单条任务 → 主列表隐藏，但 tasks 表仍保留该行，且 /api/ignore 带出真实标题
    assert client.post("/api/ignore", json={"task_id": "chaoxing:hw1"}, headers={"Origin": ORIGIN}).status_code == 200
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw2"]
    with sqlite3.connect(db_path) as db:
        assert sorted(r[0] for r in db.execute("SELECT id FROM tasks").fetchall()) == ["chaoxing:hw1", "chaoxing:hw2"]

    ignored_items = client.get("/api/ignore").json()["items"]
    assert len(ignored_items) == 1
    assert ignored_items[0]["kind"] == "task"
    assert ignored_items[0]["ref"] == "chaoxing:hw1"
    assert ignored_items[0]["title"] == "线代第一章"
    assert ignored_items[0]["course"] == "线性代数"

    # 被忽略的任务同步时仍可更新入库（不丢数据），依然对主列表隐藏
    st.upsert_many([_task("hw1", title="线代第一章（新版）"), _task("hw2", title="线代第二章")])
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw2"]
    assert client.get("/api/ignore").json()["items"][0]["title"] == "线代第一章（新版）"

    # 恢复后重新出现在主列表
    assert client.delete("/api/ignore", params={"task_id": "chaoxing:hw1"}, headers={"Origin": ORIGIN}).status_code == 200
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw1", "chaoxing:hw2"]
    assert client.get("/api/ignore").json()["items"] == []


def test_delete_task_from_ignored_purges_row_removes_ignore_and_blocks_resync(env_client):
    db_path, st, client = env_client
    st.upsert_many([_task("hw1", title="作业一"), _task("hw2", title="作业二")])

    assert client.post("/api/ignore", json={"task_id": "chaoxing:hw1"}, headers={"Origin": ORIGIN}).status_code == 200
    # 第二重：在已忽略页彻底删除
    r = client.post("/api/delete", json={"task_id": "chaoxing:hw1"}, headers={"Origin": ORIGIN})
    assert r.status_code == 200
    assert r.json() == {"deleted": True, "removed": 1}

    with sqlite3.connect(db_path) as db:
        assert [r[0] for r in db.execute("SELECT id FROM tasks").fetchall()] == ["chaoxing:hw2"]
        assert db.execute("SELECT kind, ref FROM ignored").fetchall() == []
        assert db.execute("SELECT kind, ref FROM deleted").fetchall() == [("task", "chaoxing:hw1")]

    # 已忽略页也不再出现
    assert client.get("/api/ignore").json()["items"] == []

    # 重新同步相同任务不会复活，也不再出现在 /api/tasks 与 /api/export/ics
    st.upsert_many([_task("hw1", title="作业一（重推）"), _task("hw2", title="作业二")])
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw2"]
    ics = client.get("/api/export/ics").text
    assert "作业一" not in ics
    assert "作业二" in ics
    with sqlite3.connect(db_path) as db:
        assert [r[0] for r in db.execute("SELECT id FROM tasks").fetchall()] == ["chaoxing:hw2"]


def test_delete_course_from_ignored_purges_tasks_and_online_course_and_blocks_resync(env_client):
    db_path, st, client = env_client
    st.upsert_many([
        _task("hw1", course="线性代数", title="线代一"),
        _task("hw2", course="线性代数", title="线代二"),
        _task("hw3", course="高等数学", title="高数一"),
    ])
    st.replace_online_courses("chaoxing", [_online_course("1", "线性代数"), _online_course("2", "高等数学")])

    # 第一重：忽略整门课 → 隐藏但数据行仍在
    assert client.post("/api/ignore", json={"source": "chaoxing", "course": "线性代数"}, headers={"Origin": ORIGIN}).status_code == 200
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw3"]
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学"]
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM online_courses").fetchone()[0] == 2

    # 第二重：彻底删除该课程 → 删 tasks/online_courses + 清 ignored + 写 deleted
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
        assert db.execute("SELECT kind, ref FROM ignored").fetchall() == []
        assert db.execute("SELECT kind, ref FROM deleted").fetchall() == [("course", "chaoxing|线性代数")]

    # 再次同步该课的新任务与网课记录，全部被永久屏蔽不入库
    st.upsert_many([_task("hw99", course="线性代数", title="线代新作业"), _task("hw3", course="高等数学", title="高数一")])
    st.replace_online_courses("chaoxing", [_online_course("1", "线性代数"), _online_course("2", "高等数学")])
    assert [t["id"] for t in client.get("/api/tasks").json()] == ["chaoxing:hw3"]
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学"]


def test_legacy_ignored_entries_remain_restorable_and_resyncable(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    st1 = Store(db_path)
    st1.upsert_many([_task("keep_me", course="高等数学", title="保留作业")])
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO ignored (kind, ref, created_at) VALUES ('course', 'chaoxing|线性代数', '2026-12-14')")

    # 重新打开 Store 不删 ignored，也不阻止下次同步把旧忽略课程的数据同步回来（供恢复查看）
    st2 = Store(db_path)
    assert ("course", "chaoxing|线性代数") in st2.ignored()
    st2.upsert_many([_task("hw1", course="线性代数", title="线代一")])
    assert [t["id"] for t in st2.list()] == ["chaoxing:keep_me"]
    st2.unignore("course", "chaoxing|线性代数")
    assert sorted(t["id"] for t in st2.list()) == ["chaoxing:hw1", "chaoxing:keep_me"]


def test_delete_endpoints_enforce_local_origin_protection(env_client):
    _, st, client = env_client
    st.upsert_many([_task("hw1")])
    assert client.post("/api/delete", json={"task_id": "chaoxing:hw1"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.delete("/api/tasks/chaoxing:hw1", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/delete", json={}, headers={"Origin": ORIGIN}).status_code == 400
    assert len(client.get("/api/tasks").json()) == 1


def test_frontend_two_stage_ignore_and_delete_ui():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    # 侧栏与移动端底栏保留「已忽略」入口，顶栏已去掉重复的「恢复忽略」按钮
    assert 'data-tab="ignored"' in html
    assert 'id="restore-ignored"' not in html
    assert "恢复忽略" not in html

    # 主卡片只提供「忽略」/「忽略此课程」，不直接提供删除按钮
    make_card_src = js[js.index("function makeCard("):js.index("function statePanel(")]
    assert 'card-ignore' in make_card_src
    assert '"/api/ignore"' in make_card_src
    assert '"/api/delete"' not in make_card_src

    online_src = js[js.index("function renderOnlineCoursesPanel("):js.index("async function refreshOnlineCourses(")]
    assert '"忽略此课程"' in online_src
    assert '"/api/delete"' not in online_src

    # 「已忽略」页同时提供「恢复」与「删除」（调用 /api/delete）
    ignored_src = js[js.index("function renderIgnoredPanel("):js.index("function settingsStatus(")]
    assert 'ignored-restore' in ignored_src
    assert 'ignored-delete' in ignored_src
    assert '"/api/delete"' in ignored_src
    assert "window.confirm" in ignored_src
