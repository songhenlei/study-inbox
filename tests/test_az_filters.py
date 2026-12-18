"""Task AZ 专项单测：待确认过滤、章节测验/练习排除、雨课堂映射与在线课程 quiz 保留。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adapters import chaoxing, yuketang
from core.store import Store, is_chapter_quiz_or_exercise

ROOT = Path(__file__).resolve().parents[1]


def test_is_chapter_quiz_or_exercise_rules_and_boundaries():
    # 明确章节测验/随堂练习/课堂练习排除
    assert is_chapter_quiz_or_exercise("第一章章节测验", None) is True
    assert is_chapter_quiz_or_exercise("第二章课堂练习", None) is True
    assert is_chapter_quiz_or_exercise("随堂测验", "2026-12-20T12:00:00") is True
    assert is_chapter_quiz_or_exercise("数组练习", None) is True
    assert is_chapter_quiz_or_exercise("第三章练习", None) is True
    assert is_chapter_quiz_or_exercise("练习", None) is True

    # 正常作业/实验/报告/论文/设计保留；泛化「练习」即使有截止时间也排除
    assert is_chapter_quiz_or_exercise("社会实践作业", None) is False
    assert is_chapter_quiz_or_exercise("第二章作业", None) is False
    assert is_chapter_quiz_or_exercise("1.1 三角函数作业", None) is False
    assert is_chapter_quiz_or_exercise("实验报告一", None) is False
    assert is_chapter_quiz_or_exercise("课程设计", "2026-12-17T09:00:00") is False
    assert is_chapter_quiz_or_exercise("函数练习", "2026-12-17T09:00:00") is True
    assert is_chapter_quiz_or_exercise("数组练习", "2026-12-20T12:00:00") is True


def test_yuketang_quiz_and_exercise_mapping():
    now = "2026-12-16T11:00"
    # 试卷/测验 (type 3/5/20) 保留为 exam，不算 homework
    exam_task, _ = yuketang._map_log_activity(
        "31681295",
        "思想道德与法治",
        {"id": 101, "type": 5, "title": "期中随堂测验", "is_finished": False},
        now,
    )
    assert exam_task is not None and exam_task["type"] == "exam"

    # 线上学习 (type 15) 标题含「随堂练习」不生成 homework，保持 course
    course_task, _ = yuketang._map_log_activity(
        "31681295",
        "思想道德与法治",
        {"id": 102, "type": 15, "title": "第二章随堂练习", "is_finished": False},
        now,
    )
    assert course_task is not None and course_task["type"] == "course"

    # 纯随堂练习且无截止 (type 4) 不生成 homework
    skipped_task, _ = yuketang._map_log_activity(
        "31681295",
        "思想道德与法治",
        {"id": 103, "type": 4, "title": "课堂练习", "is_finished": False},
        now,
    )
    assert skipped_task is None

    # 课程公告（type=9，如「社会实践作业」）始终归为 notice（并非线上作业通道），按 hasRead 判定状态
    notice_read, _ = yuketang._map_log_activity(
        "31681295",
        "思想道德与法治",
        {"id": 58612002, "type": 9, "title": "社会实践作业", "hasRead": True},
        now,
    )
    assert notice_read is not None
    assert notice_read["type"] == "notice"
    assert notice_read["status"] == "done"

    notice_unread, _ = yuketang._map_log_activity(
        "31681295",
        "思想道德与法治",
        {"id": 58612003, "type": 9, "title": "实验课通知", "hasRead": False},
        now,
    )
    assert notice_unread is not None
    assert notice_unread["type"] == "notice"
    assert notice_unread["status"] == "todo"


def test_store_prune_and_sync_filter_quiz_homework_while_keeping_manual_and_online_quiz(tmp_path, monkeypatch):
    import server.app as srv

    db_path = tmp_path / "az.sqlite3"
    db = Store(db_path)

    # 直接写入一条历史遗留的无截止练习 homework，调用 prune_non_homework_quizzes 应自动清理
    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO tasks (id, source, native_id, type, title, course, due_at, status, url_kind, source_state) "
            "VALUES (?, 'chaoxing', ?, 'homework', ?, 'C程序设计', ?, 'todo', 'detail', 'ok')",
            [
                ("chaoxing:1:99", "1:99", "第二章课堂练习", None),
                ("chaoxing:1:98", "1:98", "函数练习", "2026-12-17T09:00:00"),
            ],
        )
    assert db.prune_non_homework_quizzes() == 2
    assert [t["id"] for t in db.list()] == []

    # /api/sync/chaoxing 最终过滤跳过平台练习 homework，保留正常作业；manual 同名条目不受影响
    db.upsert(
        {
            "source": "manual",
            "native_id": "m:1",
            "type": "homework",
            "title": "第三章练习",
            "course": "自建",
            "due_at": None,
            "status": "todo",
            "url_kind": "none",
            "source_state": "manual",
        }
    )
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "sync_state", {})
    cookie = tmp_path / "cx-cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))

    oc = chaoxing.build_online_course(
        {"courseid": 267671339, "clazzid": 156175353, "cpi": "565065449", "name": "C程序设计"},
        "enc123",
        [
            {
                "no": 1,
                "title": "第一章",
                "items": [{"kind": "quiz", "title": "第一章章节测验", "status": "todo", "url": "https://mooc1.chaoxing.com/x"}],
            }
        ],
    )
    assert oc is not None and oc["next"]["kind"] == "quiz"

    sync_payload = {
        "tasks": [
            {
                "source": "chaoxing",
                "native_id": "1:100",
                "type": "homework",
                "title": "第三章练习",
                "course": "C程序设计",
                "due_at": None,
                "status": "todo",
                "url_kind": "detail",
                "source_state": "ok",
            },
            {
                "source": "chaoxing",
                "native_id": "1:101",
                "type": "homework",
                "title": "第二章作业",
                "course": "C程序设计",
                "due_at": None,
                "status": "todo",
                "url_kind": "detail",
                "source_state": "ok",
            },
            {
                "source": "chaoxing",
                "native_id": "1:102",
                "type": "homework",
                "title": "函数练习",
                "course": "C程序设计",
                "due_at": "2026-12-17T09:00:00",
                "status": "todo",
                "url_kind": "detail",
                "source_state": "ok",
            },
        ],
        "online_courses": [oc],
        "online_courses_complete": True,
    }

    def fake_run(cmd, **kwargs):
        out_path = Path(cmd[cmd.index("--out") + 1])
        out_path.write_text(json.dumps(sync_payload, ensure_ascii=False), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))
    r = client.post("/api/sync/chaoxing", headers={"Origin": "http://127.0.0.1:8788"})
    assert r.status_code == 200
    assert r.json() == {"synced": 1, "platform": "chaoxing"}

    ids = {t["id"] for t in db.list()}
    assert "chaoxing:1:100" not in ids
    assert "chaoxing:1:102" not in ids
    assert "chaoxing:1:101" in ids
    assert "manual:m:1" in ids

    # online_courses 里的章节测验（quiz）不受 homework 过滤影响，仍正常保留
    courses, _ = db.list_online_courses()
    assert len(courses) == 1 and courses[0]["next"]["title"] == "第一章章节测验"


def test_frontend_removed_redundant_ui_and_exam_lifecycle():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    # A & B: 去掉顶栏恢复忽略、复制链接、待确认筛选、卡片完成/撤销按钮
    assert 'id="restore-ignored"' not in html
    assert 'data-filter="unconfirmed"' not in html
    assert "待确认" not in html
    assert "复制链接" not in app_js
    assert "isUnconfirmedTask" not in app_js
    # 任务/其它写接口仍不使用 PATCH；唯一例外是 Agent 会话重命名（PATCH /api/assistant/sessions/{id}）
    patch_hits = [app_js.index(hit) for hit in ('method: "PATCH"', "method: 'PATCH'") if hit in app_js]
    assert len(patch_hits) <= 1
    if patch_hits:
        window = app_js[max(0, patch_hits[0] - 250):patch_hits[0]]
        assert "sessions/" in window, window
    make_card_src = app_js[app_js.index("function makeCard("):app_js.index("function statePanel(")]
    assert '"完成"' not in make_card_src
    assert '"撤销"' not in make_card_src
    assert "手动导入 · 完成后可忽略" in make_card_src

    # 用 Node 实测 examLifecycle 与 filterTasks（考试生命周期 + 无截止作业）
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    node_code = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const idx = src.indexOf(`function ${name}(`);
  if (idx < 0) throw new Error("missing " + name);
  let depth = 0, start = src.indexOf("{", idx);
  for (let i = start; i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}") {
      depth--;
      if (depth === 0) return src.slice(idx, i + 1);
    }
  }
  throw new Error("unterminated " + name);
}

const script = [
  "const hour = 3600000; const day = 24 * hour;",
  "let currentTab = 'exam';",
  "let currentFilter = 'unsubmitted';",
  "let showDone = false;",
  extractFn("timestamp"),
  extractFn("getBounds"),
  extractFn("shortDate"),
  extractFn("shortTime"),
  extractFn("countdown"),
  extractFn("examLifecycle"),
  extractFn("isClosedAndExpired"),
  extractFn("homeworkVisible"),
  extractFn("filterTasks"),
  `
  const now = Date.parse("2026-12-16T10:00:00+08:00");
  const mixed = examLifecycle({start_at:"2026-12-16T01:00Z", due_at:"2026-12-16T11:00:00"}, now);
  const midnight = Date.parse("2026-12-16T16:00:00Z");
  const onlyStart = {start_at:"2026-12-16T15:00:00Z"};
  const boundary = [midnight - 1, midnight].map(t => examLifecycle(onlyStart, t).phase);
  const dueOnly = examLifecycle({due_at:"2026-12-16T10:00"}, now);
  const dueUpcoming = examLifecycle({ type: "exam", status: "todo", due_at: "2026-12-17T13:45:00" }, now);
  const exams = [
    { id: "ex-nodate", type: "exam", status: "todo", start_at: null, due_at: null, title: "期末 · 近代史" },
    { id: "ex-upcoming", type: "exam", status: "todo", start_at: "2026-12-20T08:30:00", due_at: "2026-12-20T10:30:00", title: "高数期末" },
    { id: "ex-ongoing", type: "exam", status: "todo", start_at: "2026-12-16T09:00:00", due_at: "2026-12-16T11:00:00", title: "英语口语" },
    { id: "ex-start-only-today", type: "exam", status: "todo", start_at: "2026-12-16T08:00:00", due_at: null, title: "当日开考无结束" },
    { id: "ex-start-only-past", type: "exam", status: "todo", start_at: "2026-12-15T08:00:00", due_at: null, title: "昨日开考" },
    { id: "ex-ended-range", type: "exam", status: "todo", start_at: "2026-12-16T07:00:00", due_at: "2026-12-16T09:00:00", title: "刚结束" },
    { id: "ex-done-flag", type: "exam", status: "done", start_at: null, due_at: null, title: "已出成绩考试" },
  ];
  const states = Object.fromEntries(exams.map(e => [e.id, examLifecycle(e, now)]));
  const activeExams = filterTasks(exams, now).map(e => e.id);
  currentFilter = "all"; showDone = true;
  const allExams = filterTasks(exams, now).map(e => e.id);

  currentTab = "homework"; currentFilter = "unsubmitted"; showDone = false;
  const hws = [
    { id: "hw-nodue-todo", type: "homework", status: "todo", due_at: null, title: "第二章作业" },
    { id: "hw-done", type: "homework", status: "done", due_at: null, title: "1.1 三角函数作业" },
  ];
  const activeHw = filterTasks(hws, now).map(h => h.id);
  console.log(JSON.stringify({ states, activeExams, allExams, activeHw, mixed, boundary, dueOnly, dueUpcoming }));
  `
].join("\n");

const vm = require("vm");
let out = "";
vm.runInNewContext(script, { console: { log: (s) => { out = s; } }, Date, Number, String });
process.stdout.write(out);
"""
    proc = subprocess.run([node, "-e", node_code, str(ROOT / "web" / "app.js")],
                          env={**os.environ, "TZ": "UTC"}, capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout)
    st = res["states"]
    assert st["ex-nodate"]["phase"] == "upcoming" and st["ex-nodate"]["label"] == "待考" and st["ex-nodate"]["timeText"] == "时间未公布"
    assert st["ex-upcoming"]["phase"] == "upcoming" and st["ex-upcoming"]["label"] == "待考"
    assert "未开考" in st["ex-upcoming"]["timeText"] and "距开考" not in st["ex-upcoming"]["timeText"]
    assert st["ex-ongoing"]["phase"] == "ongoing" and st["ex-ongoing"]["label"] == "正在进行"
    assert st["ex-start-only-today"]["phase"] == "ongoing" and st["ex-start-only-today"]["label"] == "正在进行"
    assert st["ex-start-only-past"]["phase"] == "ended" and st["ex-start-only-past"]["label"] == "已结束"
    assert st["ex-ended-range"]["phase"] == "ended" and st["ex-ended-range"]["label"] == "已结束"
    assert st["ex-done-flag"]["phase"] == "ended" and st["ex-done-flag"]["label"] == "已结束"

    assert res["activeExams"] == ["ex-nodate", "ex-upcoming", "ex-ongoing", "ex-start-only-today"]
    assert len(res["allExams"]) == 7
    assert res["activeHw"] == ["hw-nodue-todo"]
    assert res["mixed"]["timeText"] == "12.16 09:00–11:00 · 进行中"
    assert res["boundary"] == ["ongoing", "ended"]
    assert res["dueOnly"]["phase"] == "ended"
    assert res["dueUpcoming"]["phase"] == "upcoming"
    assert "未开考" in res["dueUpcoming"]["timeText"]
    assert "还剩" not in res["dueUpcoming"]["timeText"]
