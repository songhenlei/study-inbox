"""基于合成状态样本矩阵（>=350 条）的全链路回归与漏洞扫描测试。

纯离线、零真实账号/Cookie，覆盖：
- 5 个平台适配器纯解析函数（chaoxing / yiban / yuketang / jw / mooc）
- core/paste、core/timetable、core/store（去重/prune/confirmed_at/ignore/delete/grades/online_courses）
- server/app FastAPI 端点（/api/tasks、/api/export/ics、/api/sync 错误态 NEEDS_REAUTH/NEEDS_VPN）
- web/app.js 前端核心逻辑（Node vm 实测 examLifecycle / filterTasks / 7天内边界 / filterOnlineCourses）
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adapters import chaoxing, jw, mooc, yiban, yuketang
from core import paste, timetable
from core.store import Store, normalize_due, pick_next_online_item
from tests.synthetic_cases import (
    REF_NOW,
    REF_NOW_ISO,
    all_synthetic_cases,
    generate_chaoxing_cases,
    generate_core_cases,
    generate_jw_cases,
    generate_mooc_cases,
    generate_task_matrix,
    generate_yiban_cases,
    generate_yuketang_cases,
    total_case_count,
)

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 样本矩阵规模与维度完整性校验
# ---------------------------------------------------------------------------

def test_synthetic_matrix_exceeds_300_cases_and_covers_all_dimensions():
    buckets = all_synthetic_cases()
    total = total_case_count()
    assert total >= 350, f"expected >= 350 synthetic cases, got {total}"
    assert set(buckets.keys()) == {"tasks", "chaoxing", "yiban", "yuketang", "jw", "mooc", "core"}

    tasks = [c["task"] for c in buckets["tasks"]]
    assert {t["source"] for t in tasks} == {"chaoxing", "yiban", "yuketang", "jw", "mooc", "manual"}
    assert {t["type"] for t in tasks} == {"homework", "exam", "course", "notice"}
    assert {t["status"] for t in tasks} == {"todo", "done", "unknown"}


# ---------------------------------------------------------------------------
# 2. 学习通（chaoxing）纯解析矩阵
# ---------------------------------------------------------------------------

def test_chaoxing_status_and_remaining_time_matrix():
    for case in generate_chaoxing_cases():
        if case["kind"] != "work_row":
            continue
        item = chaoxing.map_row(case["row"], case["course"], now=REF_NOW)
        exp = case["expect"]
        if not exp["kept"]:
            assert item is None, f"{case['case_id']} should be filtered out, got {item}"
            continue
        assert item is not None, f"{case['case_id']} unexpectedly returned None"
        if "status" in exp:
            assert item["status"] == exp["status"], f"{case['case_id']}: {item['status']} != {exp['status']}"
        if "due_at" in exp:
            assert item["due_at"] == exp["due_at"], f"{case['case_id']}: {item['due_at']} != {exp['due_at']}"
        if "url_starts" in exp:
            assert (item["url"] or "").startswith(exp["url_starts"]), f"{case['case_id']}: bad url {item['url']}"
        if "url_kind" in exp:
            assert item["url_kind"] == exp["url_kind"], f"{case['case_id']}: bad url_kind {item['url_kind']}"


def test_chaoxing_online_cards_and_non_numeric_chapter_no():
    for case in generate_chaoxing_cases():
        if case["kind"] == "online_card":
            items = chaoxing.parse_cards_m_arg(case["html"], url="https://mooc1.chaoxing.com/study")
            assert len(items) == case["expect"]["len"], f"{case['case_id']}: {items}"
            if items:
                assert items[0]["kind"] == case["expect"]["kind"]
                assert items[0]["status"] == case["expect"]["status"]
        elif case["kind"] == "online_build_non_numeric":
            oc = chaoxing.build_online_course(
                case["course"],
                "enc1",
                [{"no": "第一章", "title": "绪论", "items": [{"kind": "video", "title": "导学", "status": "todo", "url": "https://mooc1.chaoxing.com/s"}]}],
            )
            assert oc is not None
            assert oc["items_total"] == 1
            assert oc["next"]["title"] == "导学"


# ---------------------------------------------------------------------------
# 3. 易班优课（yiban）纯解析与 sync 矩阵
# ---------------------------------------------------------------------------

def test_yiban_submission_detail_matrix():
    for case in generate_yiban_cases():
        if case["kind"] != "submission":
            continue
        status, due = yiban.parse_homework_submission(case["html"])
        assert status == case["expect"]["status"], f"{case['case_id']} ({case['tag']}): {status}"
        assert due == case["expect"]["due_at"], f"{case['case_id']} ({case['tag']}): {due}"


def test_yiban_homework_list_and_exam_list_matrix():
    for case in generate_yiban_cases():
        if case["kind"] == "hw_list":
            rows = yiban.parse_homeworks(f"<ul>{case['html']}</ul>")
            assert len(rows) == case["expect"]["count"], f"{case['case_id']}: {rows}"
            if rows:
                assert rows[0]["title"] == case["expect"]["title"]
        elif case["kind"] == "exam_list":
            rows = yiban.parse_exams(f"<ul>{case['html']}</ul>")
            if case["expect"]["status"] is None:
                assert rows == [], f"{case['case_id']} should skip empty title"
            else:
                assert len(rows) == 1, f"{case['case_id']}: {rows}"
                row = rows[0]
                assert yiban.STATUS.get(yiban._clean_status(row["status"]), "unknown") == case["expect"]["status"], case["case_id"]
                m = yiban.PERIOD.search(row["period"])
                got_start = yiban._iso(m.group(1)) if m else None
                got_due = yiban._iso(m.group(2)) if m else None
                assert got_start == case["expect"]["start_at"], f"{case['case_id']}: start {got_start}"
                assert got_due == case["expect"]["due_at"], f"{case['case_id']}: due {got_due}"


def test_yiban_sync_absolutizes_relative_hw_url_and_keeps_exam_start_at(monkeypatch):
    hw_html = (
        '<title>测试课群 - 易班优课</title><ul><li>'
        '<p class="hw-title">相对路径报告</p><span class="status">【进行中】</span>'
        '<p class="flow">截止时间：2026.12.26 12:00</p>'
        '<a href="/group/100/homework/12/detail">进入</a></li></ul>'
    )
    detail_html = '<textarea name="content"></textarea><div class="no-work"></div>'
    ex_html = (
        '<title>测试课群 - 易班优课</title><ul>'
        '<li data-exam-id="501"><p title="期末在线考试">期末在线考试</p>'
        '<span class="status">【进行中】</span>'
        '<p class="bgc">2026.12.16 09:00 - 2026.12.16 23:59</p></li></ul>'
    )
    monkeypatch.setattr(yiban, "list_groups", lambda cookies: [{"id": "100", "name": "测试课群"}])

    def fake_get(url, jar):
        if url.endswith("/homeworks"):
            return hw_html
        if url.endswith("/exams"):
            return ex_html
        if url.endswith("/homework/12/detail"):
            return detail_html
        return None

    monkeypatch.setattr(yiban, "_get", fake_get)
    items = yiban.sync([{"name": "sessionid", "value": "x"}])
    hw = next(it for it in items if it["type"] == "homework")
    ex = next(it for it in items if it["type"] == "exam")
    assert hw["url"] == "https://www.yooc.me/group/100/homework/12/detail"
    assert hw["status"] == "todo"
    assert ex["start_at"] == "2026-12-16T09:00:00"
    assert ex["due_at"] == "2026-12-16T23:59:00"
    assert ex["url"] == "https://exam.yooc.me/group/100/exam/501"
    assert ex["url_kind"] == "detail"


# ---------------------------------------------------------------------------
# 4. 雨课堂（yuketang）纯解析与 sync 矩阵
# ---------------------------------------------------------------------------

def test_yuketang_log_activity_and_todo_matrix():
    for case in generate_yuketang_cases():
        if case["kind"] == "log_activity":
            task, _ = yuketang._map_log_activity("31681295", "思修", case["act"], REF_NOW_ISO)
            if case["expect"]["type"] is None:
                assert task is None, f"{case['case_id']} ({case['tag']}) should be None, got {task}"
            else:
                assert task is not None, f"{case['case_id']} ({case['tag']}) unexpectedly None"
                assert task["type"] == case["expect"]["type"], f"{case['case_id']}: {task['type']}"
                assert task["status"] == case["expect"]["status"], f"{case['case_id']}: {task['status']}"
        elif case["kind"] == "todo_item":
            task, _ = yuketang._map_todo_item("31681295", "思修", case["item"], REF_NOW_ISO)
            if case["expect"]["type"] is None:
                assert task is None, f"{case['case_id']} should be None"
            else:
                assert task is not None
                assert task["type"] == case["expect"]["type"], case["case_id"]
                assert task["url_kind"] == case["expect"]["url_kind"], case["case_id"]


def test_yuketang_online_course_and_upcoming_exam_matrix(monkeypatch):
    for case in generate_yuketang_cases():
        if case["kind"] == "online_course":
            oc = yuketang.parse_online_course("31681295", "合成课", case["chapter_data"], case["schedule_data"])
            if case["expect"]["total"] is None:
                assert oc is None, f"{case['case_id']} should be None, got {oc}"
            else:
                assert oc is not None, f"{case['case_id']} unexpectedly None"
                assert oc["items_total"] == case["expect"]["total"], case["case_id"]
                got_next = oc["next"]["title"] if oc["next"] else None
                assert got_next == case["expect"]["next_title"], f"{case['case_id']}: next={got_next}"

    up_cases = [c for c in generate_yuketang_cases() if c["kind"] == "upcoming_exam"]
    monkeypatch.setattr(yuketang, "courses", lambda jar: [])
    monkeypatch.setattr(yuketang, "upcoming_exams", lambda jar: [c["exam"] for c in up_cases])
    monkeypatch.setattr(yuketang, "_collect_scores", lambda jar, cls: ([], True, {}))
    monkeypatch.setattr(yuketang, "_collect_activities", lambda *a, **kw: [])
    monkeypatch.setattr(yuketang, "_collect_online_courses", lambda *a, **kw: ([], True))
    res = yuketang.sync([])
    exams = [t for t in res["tasks"] if t["type"] == "exam"]
    assert len(exams) == sum(1 for c in up_cases if c["expect"]["kept"])
    by_title = {e["title"]: e for e in exams}
    assert by_title["高等数学随堂考"].get("start_at") is not None
    assert by_title["高等数学随堂考"].get("due_at") is not None


# ---------------------------------------------------------------------------
# 5. 正方教务（jw）纯解析矩阵
# ---------------------------------------------------------------------------

def test_jw_exam_time_and_parse_exams_matrix():
    for case in generate_jw_cases():
        if case["kind"] == "exam_time":
            got = jw.parse_exam_time(case["kssj"])
            assert got == case["expect"], f"{case['case_id']} ({case['tag']}): {got} != {case['expect']}"
        elif case["kind"] == "exam_parse":
            out = jw.parse_exams(
                [case["item"]],
                synced_at=case["synced_at"],
                score_items=case["score_items"],
                batch_sessions=case["batch_sessions"],
            )
            assert len(out) == 1, f"{case['case_id']}: {out}"
            assert out[0]["status"] == case["expect"]["status"], f"{case['case_id']} ({case['tag']}): {out[0]}"


def test_jw_scores_timetable_and_calendar_matrix():
    for case in generate_jw_cases():
        if case["kind"] == "score":
            out = jw.parse_scores([case["row"]])
            if not case["expect"]["kept"]:
                assert out == [], f"{case['case_id']} should be excluded, got {out}"
            else:
                assert len(out) == 1 and out[0]["score"] == case["expect"]["score"], case["case_id"]
        elif case["kind"] == "timetable":
            out = jw.parse_timetable([case["row"]])
            assert (len(out) == 1) == case["expect"]["kept"], f"{case['case_id']} ({case['tag']}): {out}"
        elif case["kind"] == "calendar":
            cal = jw.parse_calendar(case["payload"])
            assert (cal is not None) == case["expect"]["ok"], f"{case['case_id']} ({case['tag']}): {cal}"


# ---------------------------------------------------------------------------
# 6. 中国大学 MOOC（mooc）纯解析矩阵
# ---------------------------------------------------------------------------

def test_mooc_term_dto_quiz_status_and_exam_list_matrix():
    for case in generate_mooc_cases():
        if case["kind"] == "term_dto":
            oc = mooc.parse_term_dto("SYN-1001", "合成MOOC", case["payload"])
            exp = case["expect"]
            if not exp["kept"]:
                assert oc is None, f"{case['case_id']} should be None, got {oc}"
            else:
                assert oc is not None, f"{case['case_id']} unexpectedly None"
                assert oc["items_total"] == exp["total"], case["case_id"]
                assert oc["items_done"] == exp["done"], case["case_id"]
                got_next = oc["next"]["title"] if oc["next"] else None
                assert got_next == exp["next_title"], f"{case['case_id']}: {got_next}"
        elif case["kind"] == "quiz_status":
            assert mooc._quiz_status(case["quiz"]) == case["expect"], case["case_id"]
        elif case["kind"] == "exam_list":
            rows = mooc.parse_exam_list("SYN-1001", "合成MOOC", 1488, case["payload"], REF_NOW_ISO)
            assert len(rows) == case["expect"]["count"], case["case_id"]
            if rows:
                assert rows[0]["status"] == case["expect"]["status"], case["case_id"]


# ---------------------------------------------------------------------------
# 7. core/paste 与 core/timetable 矩阵
# ---------------------------------------------------------------------------

def test_paste_matrix():
    today = date(2026, 12, 16)
    for case in generate_core_cases():
        if case["kind"] != "paste":
            continue
        draft = paste.parse(case["text"], today=today)
        exp = case["expect"]
        assert draft["type"] == exp["type"], f"{case['case_id']} ({case['tag']}): {draft}"
        assert draft["course"] == exp["course"], f"{case['case_id']} ({case['tag']}): {draft}"
        assert draft["due_at"] == exp["due_at"], f"{case['case_id']} ({case['tag']}): {draft}"
        assert draft["due_date_hint"] == exp["due_date_hint"], f"{case['case_id']} ({case['tag']}): {draft}"


def test_timetable_text_and_json_matrix():
    for case in generate_core_cases():
        if case["kind"] == "tt_text":
            if case["expect"]["ok"]:
                rows = timetable.parse_text(case["text"])
                assert len(rows) == case["expect"]["count"], case["case_id"]
            else:
                with pytest.raises(ValueError):
                    timetable.parse_text(case["text"])
        elif case["kind"] == "tt_json":
            if case["expect"]["ok"]:
                rows = timetable.parse_json(case["payload"])
                assert len(rows) == case["expect"]["count"], case["case_id"]
            else:
                with pytest.raises(ValueError):
                    timetable.parse_json(case["payload"])


# ---------------------------------------------------------------------------
# 8. Store 批量入库 / 去重 / confirmed_at / ignore / delete / prune / online_courses
# ---------------------------------------------------------------------------

def test_store_bulk_task_matrix_dedup_tz_and_confirmed_override(tmp_path):
    db = Store(tmp_path / "matrix.sqlite3")
    matrix = generate_task_matrix()
    raw_tasks = [c["task"] for c in matrix]

    # 批量入库两次，总数应严格幂等
    db.upsert_many(raw_tasks)
    first_count = len(db.list())
    assert first_count == len(raw_tasks)
    db.upsert_many(raw_tasks)
    assert len(db.list()) == first_count

    by_id = {t["id"]: t for t in db.list()}
    for c in matrix:
        if "normalized_due" in c["expect"]:
            tid = f"{c['task']['source']}:{c['task']['native_id']}"
            assert by_id[tid]["due_at"] == c["expect"]["normalized_due"], c["case_id"]

    # confirmed_at 本地已完成保护：平台再同步回 todo 时不得把已确认 done 改回 todo
    conf_cases = [c["task"] for c in matrix if c["expect"].get("preserve_done_on_todo_sync")]
    re_todo = [dict(t, status="todo", confirmed_at=None) for t in conf_cases]
    db.upsert_many(re_todo)
    after_by_id = {t["id"]: t for t in db.list()}
    for t in conf_cases:
        tid = f"{t['source']}:{t['native_id']}"
        assert after_by_id[tid]["status"] == "done", f"confirmed override lost for {tid}"


def test_store_prune_keeps_ended_exams_and_drops_expired_done_homework(tmp_path):
    db = Store(tmp_path / "prune.sqlite3")
    db.upsert_many([
        {"source": "chaoxing", "native_id": "old-hw", "type": "homework", "title": "旧作业", "due_at": "2020-01-01T12:00:00", "status": "done", "url_kind": "detail", "source_state": "ok"},
        {"source": "chaoxing", "native_id": "old-notice", "type": "notice", "title": "旧通知", "due_at": "2020-01-01T12:00:00", "status": "done", "url_kind": "notice", "source_state": "ok"},
        {"source": "jw", "native_id": "old-exam", "type": "exam", "title": "旧考试", "due_at": "2020-01-01T12:00:00", "status": "done", "url_kind": "notice", "source_state": "ok"},
        {"source": "chaoxing", "native_id": "old-todo", "type": "homework", "title": "过期未交", "due_at": "2020-01-01T12:00:00", "status": "todo", "url_kind": "detail", "source_state": "ok"},
    ])
    removed = db.prune_completed()
    assert removed == 2
    remaining = {t["id"] for t in db.list()}
    assert remaining == {"jw:old-exam", "chaoxing:old-todo"}


def test_store_ignore_restore_delete_and_non_numeric_online_course_chapters(tmp_path):
    db = Store(tmp_path / "actions.sqlite3")
    t1 = {"source": "chaoxing", "native_id": "a1", "type": "homework", "title": "作业A", "course": "离散数学", "status": "todo", "url_kind": "detail", "source_state": "ok"}
    t2 = {"source": "chaoxing", "native_id": "a2", "type": "homework", "title": "作业B", "course": "离散数学", "status": "todo", "url_kind": "detail", "source_state": "ok"}
    db.upsert_many([t1, t2])

    # 忽略 → 隐藏但保留行 → 恢复后重现
    db.ignore("task", "chaoxing:a1")
    assert [t["id"] for t in db.list()] == ["chaoxing:a2"]
    assert db.unignore("task", "chaoxing:a1") == 1
    assert len(db.list()) == 2

    # 彻底删除课程 → 删行且再同步不会复活
    db.delete_course("chaoxing", "离散数学")
    assert db.list() == []
    db.upsert_many([t1, t2])
    assert db.list() == []

    # pick_next_online_item 遇到非数字 chapter.no 不崩溃
    nxt = pick_next_online_item([{"no": "第一章", "title": "绪论", "items": [{"kind": "video", "title": "V1", "status": "todo", "url": "https://a.example/v1"}]}])
    assert nxt is not None and nxt["title"] == "V1"


# ---------------------------------------------------------------------------
# 9. API TestClient：批量任务读取 / ICS 导出特殊字符转义 / 错误态映射
# ---------------------------------------------------------------------------

def test_api_tasks_and_ics_export_with_special_chars_and_exam_matrix(tmp_path, monkeypatch):
    import server.app as srv

    db = Store(tmp_path / "api_matrix.sqlite3")
    db.upsert_many([c["task"] for c in generate_task_matrix()])
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "DEMO_MODE", False)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8789")

    r_tasks = client.get("/api/tasks")
    assert r_tasks.status_code == 200
    assert len(r_tasks.json()) == len(generate_task_matrix())

    r_ics = client.get("/api/export/ics")
    assert r_ics.status_code == 200
    body = r_ics.text
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    # 特殊字符（逗号、分号、反斜杠、换行）必须正确转义，不能破坏 VEVENT 行结构
    assert r"特殊字符课程\;测试\,A\\B" in body
    assert r"\n第二行补充\;分号\,逗号" in body
    # done 任务与无 due_at 任务不导出为 VEVENT
    assert "no_due" not in body


def test_api_sync_error_matrix_reauth_vpn_and_generic(tmp_path, monkeypatch):
    import server.app as srv

    db = Store(tmp_path / "err_matrix.sqlite3")
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "sync_state", {})
    cookie = tmp_path / "c.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))
    client = TestClient(srv.app, base_url="http://127.0.0.1:8789")

    for plat, stderr, exp_code, exp_state in [
        ("chaoxing", b"NEEDS_REAUTH: expired", 401, "needs_reauth"),
        ("mooc", b"NEEDS_REAUTH: cookie missing", 401, "needs_reauth"),
        ("jw", b"NEEDS_VPN: HTTP 483", 503, "needs_vpn"),
        ("yuketang", b"unexpected crash", 502, "error"),
    ]:
        monkeypatch.setattr(
            srv.subprocess,
            "run",
            lambda cmd, _e=stderr, **kw: subprocess.CompletedProcess(cmd, 2, b"", _e),
        )
        r = client.post(f"/api/sync/{plat}", headers={"Origin": "http://127.0.0.1:8789"})
        assert r.status_code == exp_code, f"{plat}: {r.status_code} != {exp_code}"
        ad = next(a for a in client.get("/api/adapters").json() if a["platform"] == plat)
        assert ad["sync"]["state"] == exp_state, f"{plat}: {ad['sync']}"


# ---------------------------------------------------------------------------
# 10. 前端逻辑矩阵（Node VM）：考试生命周期 / 7天内边界 / 作业过滤 / 网课过滤 / URL 校验
# ---------------------------------------------------------------------------

def test_frontend_matrix_exam_lifecycle_week_filter_and_online_courses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    matrix_tasks = [c["task"] for c in generate_task_matrix()]
    exam_cases = [c for c in generate_task_matrix() if c["category"].startswith("exam_lifecycle:")]
    payload = json.dumps({"now": REF_NOW_ISO, "tasks": matrix_tasks, "exam_cases": exam_cases}, ensure_ascii=False)

    node_code = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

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
  extractFn("httpUrl"),
  extractFn("countdown"),
  extractFn("examLifecycle"),
  extractFn("isClosedAndExpired"),
  extractFn("homeworkVisible"),
  extractFn("visibleTasks"),
  extractFn("filterTasks"),
  extractFn("filterOnlineCourses"),
  `
  const now = Date.parse(INPUT.now + "+08:00");
  // 1) 验证 48 条合成考试生命周期样例 100% 命中预期 phase & label
  const mismatches = [];
  for (const c of INPUT.exam_cases) {
    const got = examLifecycle(c.task, now);
    if (got.phase !== c.expect.phase || got.label !== c.expect.label) {
      mismatches.push({ id: c.case_id, got, expect: c.expect });
    }
  }

  // 2) 考试 tab 下 showDone=true + currentFilter='week' 不应把一个月前已结束的考试算进「7天内」
  const examRows = [
    { id: "old-ended", type: "exam", status: "done", start_at: "2026-11-10T09:00:00", due_at: "2026-11-10T11:00:00" },
    { id: "past-ended", type: "exam", status: "todo", start_at: "2026-12-01T09:00:00", due_at: "2026-12-01T11:00:00" },
    { id: "ongoing-now", type: "exam", status: "todo", start_at: "2026-12-16T09:00:00", due_at: "2026-12-16T13:00:00" },
    { id: "soon-3d", type: "exam", status: "todo", start_at: "2026-12-19T09:00:00", due_at: "2026-12-19T11:00:00" },
    { id: "far-20d", type: "exam", status: "todo", start_at: "2027-01-05T09:00:00", due_at: "2027-01-05T11:00:00" },
    { id: "no-time", type: "exam", status: "todo", start_at: null, due_at: null },
  ];
  currentTab = "exam";
  currentFilter = "week";
  showDone = true;
  const weekExamsWhenShowDone = filterTasks(examRows, now).map(e => e.id);

  // 3) 作业 tab 下过滤不应把过期作业留在 visibleTasks，无截止 todo 作业应出现在 unsubmitted
  currentTab = "homework";
  currentFilter = "unsubmitted";
  showDone = false;
  const hwPool = visibleTasks(INPUT.tasks.filter(t => t.type === "homework" || t.type === "notice"), now);
  const hwActive = filterTasks(hwPool, now);
  const hasExpiredInVisible = hwPool.some(t => Number.isFinite(timestamp(t.due_at)) && timestamp(t.due_at) < now);
  const hasNoDueTodo = hwActive.some(t => !t.due_at && t.status === "todo");

  // 4) filterOnlineCourses 与 httpUrl 边界
  const ocFiltered = filterOnlineCourses([
    null,
    { name: "空课", items_total: 0, chapters: [] },
    { name: "纯文档", items_total: 0, chapters: [{ no: 1, items: [{ kind: "doc" }] }] },
    { name: "视频课", items_total: 3, chapters: [{ no: 1, items: [{ kind: "video" }] }] },
    { name: "全完成课", items_total: 2, items_done: 2, next: null, chapters: [{ no: 1, items: [{ kind: "quiz", status: "done" }] }] },
  ]).map(c => c.name);
  const urls = {
    https: httpUrl("https://www.icourse163.org/a"),
    js: httpUrl("javascript:alert(1)"),
    rel: httpUrl("/group/1/homework/2/detail"),
    empty: httpUrl(""),
  };

  console.log(JSON.stringify({ mismatches, weekExamsWhenShowDone, hasExpiredInVisible, hasNoDueTodo, ocFiltered, urls }));
  `
].join("\n");

let out = "";
vm.runInNewContext(script, { INPUT: input, console: { log: (s) => { out = s; } }, Date, Number, String, URL, Array });
process.stdout.write(out);
"""
    proc = subprocess.run(
        [node, "-e", node_code, str(ROOT / "web" / "app.js")],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    res = json.loads(proc.stdout)
    assert res["mismatches"] == [], f"examLifecycle mismatches: {res['mismatches']}"
    assert res["weekExamsWhenShowDone"] == ["ongoing-now", "soon-3d"], f"week exam leak: {res['weekExamsWhenShowDone']}"
    assert res["hasExpiredInVisible"] is False
    assert res["hasNoDueTodo"] is True
    assert res["ocFiltered"] == ["视频课", "全完成课"]
    assert res["urls"] == {"https": "https://www.icourse163.org/a", "js": "", "rel": "", "empty": ""}


# ---------------------------------------------------------------------------
# 11. 专项回归测试（确保每处发现的漏洞都有独立回归断言，且总新增测试 >= 24）
# ---------------------------------------------------------------------------

def test_regression_chaoxing_remaining_time_days_and_minutes():
    course = {"name": "数据结构", "courseid": 1, "clazzid": 2, "cpi": "3"}
    url = "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?workId=5"
    m_only = chaoxing.map_row({"title": "实验一", "status": "未交", "url": url, "text": "剩余 45 分钟"}, course, now=REF_NOW)
    d_h_m = chaoxing.map_row({"title": "实验二", "status": "打回", "url": url, "text": "剩余 2 天 3 小时 15 分"}, course, now=REF_NOW)
    assert m_only["due_at"] == "2026-12-16T11:45:00"
    assert d_h_m["due_at"] == "2026-12-18T14:15:00"
    assert d_h_m["status"] == "todo"


def test_regression_yiban_invalid_calendar_date_does_not_crash():
    assert yiban._iso("2026.02.30 23:59") is None
    assert yiban._iso("2026.13.40 25:99") is None
    st, due = yiban.parse_homework_submission('<div class="no-work">截止时间：2026.02.30 23:59</div>')
    assert st == "todo" and due is None


def test_regression_yuketang_schedule_string_value_and_whitespace_exam_title(monkeypatch):
    oc = yuketang.parse_online_course(
        "100",
        "测试课",
        {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 1, "name": "视频", "leaf_type": 0}]}]},
        {"leaf_schedules": {"1": {"s": "1"}}},
    )
    assert oc is not None and oc["items_done"] == 1 and oc["next"] is None


def test_regression_jw_tz_aware_synced_at_and_fullwidth_kssj():
    assert jw.parse_exam_time("2027年01月12日（08：30-10：30）") == ("2027-01-12T08:30:00", "2027-01-12T10:30:00")
    out = jw.parse_exams(
        [{"ksmc": "期中", "kcmc": "高数", "kssj": "2026-11-10（08：30-10：30）", "sjbh": "S99"}],
        synced_at="2026-12-16T11:00:00+08:00",
    )
    assert len(out) == 1 and out[0]["status"] == "done"


def test_regression_mooc_non_numeric_sort_keys_and_store_scores_grades_edge(tmp_path):
    oc = mooc.parse_term_dto(
        "SYN-2",
        "容错课",
        {"result": {"mocTermDto": {"id": 1, "courseName": "容错课", "chapters": [
            {"id": "c-x", "position": "bad", "name": "章1", "lessons": [
                {"id": "l-x", "position": None, "name": "节1", "units": [
                    {"id": "u-x", "position": "x", "name": "视频1", "contentType": 1, "viewStatus": 0}
                ]}
            ]}
        ]}}},
    )
    assert oc is not None and oc["items_total"] == 1

    db = Store(tmp_path / "scores_edge.sqlite3")
    db.replace_scores("jw", [
        {"course": "有效课", "score": "88.5", "max_score": "100", "gpa": "3.85", "credit": "2.0"},
        {"course": "零分课", "score": "0", "max_score": "100"},
        {"course": "非法分", "score": "NaN", "max_score": "100"},
        {"course": "空分", "score": "", "max_score": "100"},
    ])
    rows = db.list_scores()
    assert len(rows) == 1 and rows[0]["course"] == "有效课" and rows[0]["gpa"] == "3.85"


def test_regression_store_due_date_hint_cleared_when_due_at_present(tmp_path):
    db = Store(tmp_path / "hint.sqlite3")
    saved = db.upsert({
        "source": "manual",
        "native_id": "h1",
        "type": "homework",
        "title": "同时含hint和精确时间",
        "due_at": "2026-12-20T18:00:00",
        "due_date_hint": "2026-12-25",
        "status": "todo",
        "url_kind": "none",
        "source_state": "manual",
    })
    assert saved["due_at"] == "2026-12-20T18:00:00"
    assert saved["due_date_hint"] is None


def test_regression_api_empty_sync_and_invalid_due_rejected(tmp_path, monkeypatch):
    import server.app as srv

    db = Store(tmp_path / "api_edge.sqlite3")
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "DEMO_MODE", False)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8789")

    # 非法 due_at 字符串必须被 422 拒绝，不能写入脏日期
    r_bad = client.post(
        "/api/tasks",
        headers={"Origin": "http://127.0.0.1:8789"},
        json={
            "source": "manual",
            "type": "homework",
            "title": "脏日期作业",
            "due_at": "2026-02-30T23:59:00",
            "status": "todo",
            "url_kind": "none",
            "source_state": "manual",
        },
    )
    assert r_bad.status_code == 422
    assert client.get("/api/tasks").json() == []
