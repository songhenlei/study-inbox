import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient

from adapters import jw
from core.store import Store


ROOT = Path(__file__).resolve().parents[1]
SUMMARY = {
    "gpa": "3.99",
    "earned_credits": "12.5",
    "required_credits": "120.0",
    "missing_credits": "107.5",
    "scope": "当前所有课程",
}
HTML = """
<h3>当前所有课程</h3>
<p>平均学分绩点（GPA）：<b>3.99</b></p>
<p>要求学分:120.0 获得学分:12.5 未获得学分:107.5</p>
"""


def test_parse_academic_summary():
    assert jw.parse_academic_summary(HTML) == SUMMARY


@pytest.mark.parametrize("missing", ["3.99", "120.0", "12.5", "107.5", "当前所有课程"])
def test_parse_academic_summary_requires_all_fields(missing):
    assert jw.parse_academic_summary(HTML.replace(missing, "")) is None


def test_parse_academic_summary_entities_comments_and_script_labels():
    html = """
    <h3>当前&nbsp;所有课程<!-- heading --></h3>
    <p>平均学分绩点<!-- comment -->&#40;GPA&#41;&#58;&nbsp;<b>3.99</b></p>
    <!-- 要求学分:500 获得学分:400 未获得学分:100 -->
    <script>
      $('<div> ' + $.i18n.get('required')/* 要求学分 */ + ':120.0&nbsp;'
        + $.i18n.get('earned')/* 获得学分 */ + ':12.5&nbsp;'
        + $.i18n.get('remaining')/* 未获得学分 */ + ':107.5 </div>');
    </script>
    """
    assert jw.parse_academic_summary(html) == SUMMARY


@pytest.mark.parametrize(("status", "url", "html", "success"), [
    (200, jw.ACADEMIC_SUMMARY_URL, HTML, True),
    (200, jw.ACADEMIC_SUMMARY_URL, "<h1>页面已改版</h1>", False),
    (200, "https://sso.zstu.edu.cn/login", HTML, False),
    (302, jw.ACADEMIC_SUMMARY_URL, HTML, False),
    (483, jw.ACADEMIC_SUMMARY_URL, HTML, False),
])
def test_fetch_academic_summary_single_read(status, url, html, success):
    session = Mock()
    session.get.return_value = SimpleNamespace(status_code=status, url=url, text=html)
    result = jw.fetch_academic_summary(session, timeout=2)
    session.get.assert_called_once_with(
        jw.ACADEMIC_SUMMARY_URL, headers={"User-Agent": jw.UA}, timeout=2, allow_redirects=False
    )
    if success:
        assert result.pop("fetched_at")
        assert result == SUMMARY
    else:
        assert result is None


@pytest.mark.parametrize("innovation_status", ["ok", "needs_vpn"])
def test_fetch_all_keeps_other_results_when_summary_times_out(monkeypatch, tmp_path, innovation_status):
    session = Mock()
    session.get.side_effect = requests.Timeout
    monkeypatch.setattr(jw, "_ensure_jw_session", lambda *a, **kw: ("2040", "3"))
    monkeypatch.setattr(jw, "fetch_calendar", lambda *a, **kw: {
        "start": "2040-09-03", "end": "2041-01-20", "weeks": 20,
    })
    scores = [{"kcmc": "合成课程", "cj": "83", "xf": "0.5", "jd": "3.8", "xfjd": "1.9"}]

    def post(_, url, *args, **kwargs):
        if url == jw.INNOVATION_API_URL:
            if innovation_status == "needs_vpn":
                raise requests.Timeout
            return {"totalCount": 1, "items": [{"xmlbmc": "合成类别", "zgfzyq": "8", "sjyxfz": 0, "thfzcz": "0"}]}
        return {"items": scores if url == jw.SCORE_API_URL else []}

    monkeypatch.setattr(jw, "_post_jw_json", post)
    cookie = tmp_path / "cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    result = jw.fetch_all(cookie, session=session)
    assert result["academic_summary"] is None
    assert result["innovation_status"] == innovation_status
    assert result["innovation_complete"] is (innovation_status == "ok")
    assert result["innovation"] == (
        [{"category": "合成类别", "required": "8", "earned": 0, "returned": "0"}] if innovation_status == "ok" else []
    )
    assert result["scores"] == jw.parse_scores(scores)
    assert result["scores"]
    assert result["tasks"] == result["timetable"] == []
    assert result["calendar"]["weeks"] == 20
    session.get.assert_called_once()


def test_academic_summary_store_reopen_overwrite_and_preserve(tmp_path):
    path = tmp_path / "test.sqlite3"
    store = Store(path)
    initial = dict(SUMMARY, fetched_at="2040-01-01T00:00:00")
    latest = dict(initial, gpa="3.98", fetched_at="2040-01-02T00:00:00")
    assert store.get_academic_summary("jw") is None
    store.save_academic_summary("jw", initial)
    store.save_academic_summary("other", initial)
    store = Store(path)
    assert store.get_academic_summary("jw")["gpa"] == "3.99"
    store.save_academic_summary("jw", latest)
    saved = store.get_academic_summary("jw")
    assert saved["updated_at"]
    assert saved == dict(latest, source="jw", updated_at=saved["updated_at"])
    store.save_academic_summary("jw", None)
    store.save_academic_summary("jw", {"gpa": "3.97"})
    store.save_academic_summary("jw", initial)
    assert store.get_academic_summary("jw") == saved
    assert store.get_academic_summary("other")["gpa"] == "3.99"


def test_academic_summary_api_sync_and_fallback(monkeypatch, tmp_path):
    from server import app as srv

    monkeypatch.setattr(srv, "store", Store(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(srv, "ROOT", tmp_path)
    monkeypatch.setattr(srv, "sync_state", {})
    cookie = tmp_path / "cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))
    payload = {
        "tasks": [],
        "scores": [{"course": "合成课程", "score": "83", "credit": "0.5", "gpa": "3.8", "gpa_credit": "1.9"}],
        "academic_summary": dict(SUMMARY, fetched_at="2040-01-01T00:00:00"),
    }

    def fake_run(cmd, **kwargs):
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    client = TestClient(srv.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))
    origin = {"Origin": "http://127.0.0.1:8788"}
    endpoint = "/api/academic-summary"
    assert client.get(endpoint).json() == {"source": "jw", "source_label": "教务官方", "summary": None}
    assert client.post("/api/sync/jw", headers=origin).status_code == 200
    response = client.get(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    saved = response.json()["summary"]
    assert saved == dict(payload["academic_summary"], source="jw", updated_at=saved["updated_at"])
    payload["academic_summary"] = None
    payload["scores"][0]["score"] = "87"
    assert client.post("/api/sync/jw", headers=origin).status_code == 200
    assert client.get(endpoint).json()["summary"] == saved
    grade, = client.get("/api/grades").json()
    assert (grade["score"], grade["credit"], grade["gpa"], grade["gpa_credit"]) == ("87", "0.5", "3.8", "1.9")


def test_academic_summary_frontend_contract():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    for text in ("/api/academic-summary", "教务官方学业汇总", "平均学分绩点", "已获学分",
                 "要求学分", "获取于", "grade-summary-progress"):
        assert text in app
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    versions = re.findall(r"\?v=([^\"]+)", html)
    assert len(versions) == 4
    assert len(set(versions)) == 1
    assert versions[0] != "20261217ag"
