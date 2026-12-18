"""Offline unit & API tests for ZSTU JW adapter, calendar meta, and /api/sync/jw."""
from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import pytest
import requests

from adapters import jw, login, registry
from core.store import Store


def test_registry_and_login_include_jw():
    cfg = registry.get("jw")
    assert cfg is not None
    assert cfg["label"] == "教务"
    assert cfg["script"] == "adapters/jw.py"
    assert cfg["cookies"] == ".cache/jw-cookies.json"
    assert "jw" in login.PLATFORMS
    assert login.PLATFORMS["jw"]["url"] == "https://jwglxt.zstu.edu.cn/sso/jasiglogin"


def test_parse_timetable_and_jcs():
    kb_list = [
        {
            "kcmc": "高等数学A1",
            "kch": "63712",
            "xf": "6.0",
            "xqj": "1",
            "jcs": "3-5",
            "zcd": "3-18周",
            "xm": "林加云",
            "cdmc": "3-N301",
        },
        {
            "kcmc": "体育基础",
            "xqj": "4",
            "jc": "6节",
            "zcd": "3-14周,18周",
            "xm": "王老师",
            "cdmc": "操场",
        },
        # invalid row should be skipped cleanly
        {"kcmc": "坏数据", "xqj": "9", "jcs": "1-2", "zcd": "1-16周"},
    ]
    rows = jw.parse_timetable(kb_list)
    assert len(rows) == 2
    assert rows[0] == {
        "day": 1,
        "start": 3,
        "end": 5,
        "name": "高等数学A1",
        "weeks": "3-18周",
        "room": "3-N301",
        "teacher": "林加云",
        "kch": "63712",
        "credit": "6.0",
    }
    assert rows[1]["day"] == 4
    assert rows[1]["start"] == 6 and rows[1]["end"] == 6


def test_parse_exam_time_and_exams():
    assert jw.parse_exam_time("未放开不可查") == (None, None)
    assert jw.parse_exam_time("2027-01-12(08:30-10:30)") == ("2027-01-12T08:30:00", "2027-01-12T10:30:00")
    assert jw.parse_exam_time("2026-11-25 第1场(14:00-16:00)") == ("2026-11-25T14:00:00", "2026-11-25T16:00:00")
    assert jw.parse_exam_time("2026-11-05 14:00-16:00") == ("2026-11-05T14:00:00", "2026-11-05T16:00:00")

    tasks = jw.parse_exams(
        [
            {
                "ksmc": "2026-2027学年第一学期期末考试",
                "kcmc": "高等数学A1",
                "kssj": "2027-01-12(08:30-10:30)",
                "sjbh": "S-001",
            },
            {
                "ksmc": "2026-2027学年第一学期期中考试",
                "kcmc": "线性代数",
                "kssj": "2026-11-01(09:00-11:00)",
                "sjbh": "S-002",
            },
            {
                "ksmc": "期末考试",
                "kcmc": "计算机导论",
                "kssj": "未放开不可查",
                "sjbh": "S-003",
            },
        ],
        synced_at="2026-12-15T12:00:00",
    )
    assert len(tasks) == 3
    assert tasks[0]["source"] == "jw"
    assert tasks[0]["type"] == "exam"
    assert tasks[0]["url_kind"] == "notice"
    assert tasks[0]["due_at"] == "2027-01-12T08:30:00"
    assert tasks[0]["status"] == "todo"
    assert tasks[1]["status"] == "done"
    assert tasks[2]["due_at"] is None
    assert tasks[2]["status"] == "todo"


def test_parse_exams_marks_done_by_published_grade_and_completed_batch():
    exam_items = [
        {
            "xnm": "2026",
            "xqm": "3",
            "kch": "62725",
            "jxbmc": "(2026-2027-1)-62725-03",
            "ksmc": "2026-2027学年第一学期期末考试",
            "kcmc": "计算机类学科导论",
            "kssj": "未放开不可查",
            "sjbh": "EX-CS",
        },
        {
            "xnm": "2026",
            "xqm": "3",
            "kch": "63712",
            "jxbmc": "(2026-2027-1)-63712-19",
            "ksmc": "2026-2027学年第一学期期中考试",
            "kcmc": "高等数学A1",
            "kssj": "未放开不可查",
            "sjbh": "EX-MATH",
        },
        {
            "xnm": "2026",
            "xqm": "3",
            "kch": "99999",
            "jxbmc": "(2026-2027-1)-99999-01",
            "ksmc": "2026-2027学年第一学期期末考试",
            "kcmc": "未来期末课",
            "kssj": "未放开不可查",
            "sjbh": "EX-FUTURE",
        },
    ]
    score_items = [
        {
            "xnm": "2026",
            "xqm": "3",
            "kch": "62725",
            "jxbmc": "(2026-2027-1)-62725-03",
            "kcmc": "计算机类学科导论",
            "cj": "70",
            "bfzcj": "70",
            "cjsfzf": "否",
        },
        {
            "xnm": "2026",
            "xqm": "3",
            "kch": "99999",
            "jxbmc": "(2026-2027-1)-99999-01",
            "kcmc": "未来期末课",
            "cj": "90",
            "bfzcj": "90",
            "cjsfzf": "是",  # 作废成绩不能判定已考完
        },
    ]
    batch_sessions = {
        "2026-2027学年第一学期期中考试(临平校区,下沙校区)": ["2026-11-25 第1场(14:00-16:00)"],
        "2026-2027学年第一学期期末考试(临平校区,下沙校区)": [
            "2026-12-02 第1场(14:00-16:00)",
            "2027-01-12 第17场(09:00-11:00)",
        ],
    }

    tasks = jw.parse_exams(
        exam_items,
        synced_at="2026-12-15T17:00:00",
        score_items=score_items,
        batch_sessions=batch_sessions,
    )
    by_course = {t["course"]: t for t in tasks}
    # 依据 1：已公布非作废正式成绩 -> done
    assert by_course["计算机类学科导论"]["status"] == "done"
    # 依据 2：所属期中考试批次全部场次已结束（且单场次自动回填精确时间） -> done
    assert by_course["高等数学A1"]["status"] == "done"
    assert by_course["高等数学A1"]["due_at"] == "2026-11-25T14:00:00"
    # 期末批次尚有未来场次且成绩作废 -> 仍为 todo
    assert by_course["未来期末课"]["status"] == "todo"
    assert by_course["未来期末课"]["due_at"] is None


def test_parse_scores_numeric_grade_and_void():
    scores = jw.parse_scores(
        [
            {"kcmc": "大学生生涯规划", "cj": "89", "bfzcj": "89", "jd": "3.90", "xfjd": "3.90", "xf": "1.0", "cjsfzf": "否"},
            {"kcmc": "军事技能", "cj": "良好", "bfzcj": "85", "jd": "3.50", "xfjd": "7.00", "xf": "2.0", "cjsfzf": "否"},
            {"kcmc": "作废课", "cj": "90", "bfzcj": "90", "cjsfzf": "是"},
        ]
    )
    assert len(scores) == 2
    assert scores[0]["course"] == "大学生生涯规划"
    assert scores[0]["score"] == "89"
    assert scores[0]["max_score"] == "100"
    assert scores[0]["gpa"] == "3.90"
    assert scores[0]["gpa_credit"] == "3.90"
    assert scores[0]["credit"] == "1.0"
    assert scores[1]["course"] == "军事技能"
    assert scores[1]["score"] == "85"
    assert scores[1]["raw_score"] == "良好"
    assert scores[1]["gpa"] == "3.50"
    assert scores[1]["gpa_credit"] == "7.00"
    assert scores[1]["credit"] == "2.0"


def test_parse_calendar_and_store_current_week(tmp_path):
    cal = jw.parse_calendar(
        {
            "code": 200,
            "data": {
                "startTime": "2026-09-14 00:00:00",
                "endTime": "2027-01-22 00:00:00",
                "weeksCount": 19,
                "year": "2026-2027",
                "semester": "1",
            },
        }
    )
    assert cal == {"start": "2026-09-14", "end": "2027-01-22", "weeks": 19, "year": "2026-2027", "semester": "1"}

    db = Store(tmp_path / "cal.db")
    assert db.get_calendar() == {"start": None, "end": None, "weeks": None, "current_week": None}

    db.set_calendar(cal)
    assert db.get_calendar(today=date(2026, 9, 13))["current_week"] == 0
    assert db.get_calendar(today=date(2026, 9, 14))["current_week"] == 1  # Monday W1
    assert db.get_calendar(today=date(2026, 9, 20))["current_week"] == 1  # Sunday W1
    assert db.get_calendar(today=date(2026, 9, 21))["current_week"] == 2  # Monday W2
    assert db.get_calendar(today=date(2026, 12, 15)) == {
        "start": "2026-09-14",
        "end": "2027-01-22",
        "weeks": 19,
        "current_week": 14,
    }


def test_fetch_all_reauth_when_redirected_to_sso(tmp_path):
    cookies = tmp_path / "jw-cookies.json"
    cookies.write_text("[]", encoding="utf-8")

    class _FakeResp:
        def __init__(self, status_code, url, text=""):
            self.status_code = status_code
            self.url = url
            self.text = text

    class _FakeSess:
        def __init__(self):
            self.cookies = requests.cookies.RequestsCookieJar()

        def get(self, url, **kwargs):
            return _FakeResp(200, "https://sso.zstu.edu.cn/login", "统一身份认证")

    with pytest.raises(jw.NeedsReauthError):
        jw.fetch_all(cookies, session=_FakeSess())


def test_sync_jw_endpoint_updates_tasks_timetable_grades_and_calendar(tmp_path, monkeypatch):
    db = Store(tmp_path / "jw_api.db")
    monkeypatch.setenv("STUDY_INBOX_DB", db.path)
    from fastapi.testclient import TestClient
    from server import app as srv

    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "ROOT", tmp_path)
    monkeypatch.setattr(srv, "sync_state", {})
    cookie = tmp_path / "jw-cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))

    payload = {
        "tasks": [
            {
                "source": "jw",
                "native_id": "exam:past",
                "type": "exam",
                "title": "期中考试 · 高等数学A1",
                "course": "高等数学A1",
                "due_at": "2025-11-01T08:30:00",
                "status": "done",
                "url": jw.EXAM_NOTICE_URL,
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": "2026-12-15T12:00:00",
            },
            {
                "source": "jw",
                "native_id": "exam:future",
                "type": "exam",
                "title": "期末考试 · 计算机类学科导论",
                "course": "计算机类学科导论",
                "due_at": None,
                "status": "todo",
                "url": jw.EXAM_NOTICE_URL,
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": "2026-12-15T12:00:00",
            },
        ],
        "scores": [
            {"course": "大学生生涯规划", "score": "89", "max_score": "100", "class_avg": None, "gpa": "3.90", "gpa_credit": "3.90", "credit": "1.0"},
            {"course": "军事技能", "score": "85", "max_score": "100", "class_avg": None, "gpa": "3.50", "gpa_credit": "7.00", "credit": "2.0", "raw_score": "良好"},
        ],
        "timetable": [
            {"day": 1, "start": 3, "end": 5, "name": "高等数学A1", "weeks": "3-18周", "room": "3-N301", "teacher": "林加云"},
        ],
        "calendar": {"start": "2026-09-14", "end": "2027-01-22", "weeks": 19},
    }

    def fake_run(cmd, **kwargs):
        out_path = Path(cmd[cmd.index("--out") + 1])
        out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))

    r = client.post("/api/sync/jw", headers={"Origin": "http://127.0.0.1:8788"})
    assert r.status_code == 200
    assert r.json() == {"synced": 2, "platform": "jw"}

    # 已结束超过 7 天的考试在同步后被清理；无时间的待考考试保留
    tasks = client.get("/api/tasks").json()
    assert {t["native_id"] for t in tasks} == {"exam:future"}

    tt = client.get("/api/timetable").json()
    assert len(tt) == 1
    assert tt[0]["name"] == "高等数学A1"

    grades = client.get("/api/grades").json()
    assert {(g["source"], g["course"], g["score"], g["gpa"], g["gpa_credit"], g["credit"]) for g in grades} == {
        ("jw", "大学生生涯规划", "89", "3.90", "3.90", "1.0"),
        ("jw", "军事技能", "85", "3.50", "7.00", "2.0"),
    }

    cal = client.get("/api/calendar").json()
    assert cal["start"] == "2026-09-14"
    assert cal["end"] == "2027-01-22"
    assert cal["weeks"] == 19
    assert isinstance(cal["current_week"], int) and cal["current_week"] >= 1

    # 空 timetable 不应清空已有课表
    payload_empty_tt = dict(payload, timetable=[])
    def fake_run_empty_tt(cmd, **kwargs):
        out_path = Path(cmd[cmd.index("--out") + 1])
        out_path.write_text(json.dumps(payload_empty_tt, ensure_ascii=False), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(srv.subprocess, "run", fake_run_empty_tt)
    r2 = client.post("/api/sync/jw", headers={"Origin": "http://127.0.0.1:8788"})
    assert r2.status_code == 200
    assert len(client.get("/api/timetable").json()) == 1

    # NEEDS_REAUTH 映射为 401
    monkeypatch.setattr(
        srv.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 2, b"", b"NEEDS_REAUTH: expired"),
    )
    r3 = client.post("/api/sync/jw", headers={"Origin": "http://127.0.0.1:8788"})
    assert r3.status_code == 401

    # NEEDS_VPN 映射为 503，状态为 needs_vpn 并给出校园网/零信任提示
    monkeypatch.setattr(
        srv.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 3, b"", b"NEEDS_VPN: HTTP 483"),
    )
    r4 = client.post("/api/sync/jw", headers={"Origin": "http://127.0.0.1:8788"})
    assert r4.status_code == 503
    assert "校园网" in r4.json()["detail"] or "零信任" in r4.json()["detail"]
    jw_adapter = next(a for a in client.get("/api/adapters").json() if a["platform"] == "jw")
    assert jw_adapter["sync"]["state"] == "needs_vpn"


def test_fetch_all_raises_needs_vpn_on_483_and_timeout(tmp_path):
    cookies = tmp_path / "jw-cookies.json"
    cookies.write_text("[]", encoding="utf-8")

    class _Resp483:
        status_code = 483
        url = jw.KB_INDEX_URL
        text = "本资源仅限内网访问"

    class _Sess483:
        def __init__(self):
            self.cookies = requests.cookies.RequestsCookieJar()

        def get(self, url, **kwargs):
            return _Resp483()

    with pytest.raises(jw.NeedsVpnError, match="NEEDS_VPN"):
        jw.fetch_all(cookies, session=_Sess483())

    class _SessTimeout:
        def __init__(self):
            self.cookies = requests.cookies.RequestsCookieJar()

        def get(self, url, **kwargs):
            raise requests.Timeout("timed out")

    with pytest.raises(jw.NeedsVpnError, match="NEEDS_VPN"):
        jw.fetch_all(cookies, session=_SessTimeout())
