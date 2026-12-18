"""适配器快路径的离线约束：直连会话、分页、enc 提取、学期选择。"""
from adapters import chaoxing, jw, mooc, yuketang


def test_yuketang_session_ignores_proxy_env():
    sess = yuketang._open_session({"sessionid": "not-a-real-secret"})
    try:
        assert sess.trust_env is False
    finally:
        sess.close()


def test_mooc_learned_page_paginates_and_rejects_auth_errors():
    page, more = mooc.parse_learned_course_page({
        "code": 0,
        "result": {
            "pagination": {"pageIndex": 1, "pageSize": 20, "totlePageCount": 2},
            "result": [{"id": 7, "name": "数学", "schoolPanel": {"shortName": "ZJU"}, "termPanel": {"id": 3}}],
        },
    })
    assert more is True
    assert page == [{"slug": "ZJU-7", "name": "数学", "tid": "3"}]
    short, done = mooc.parse_learned_course_page({"code": 0, "result": {"result": [], "pagination": {"pageSize": 20}}})
    assert short == [] and done is False
    try:
        mooc.parse_learned_course_page({"code": 1, "result": None})
    except RuntimeError as exc:
        assert str(exc) == "NEEDS_REAUTH"
    else:
        raise AssertionError("auth error must raise")


def test_chaoxing_reads_hidden_enc_and_builds_direct_urls():
    html = """
    <input type="hidden" id="enc" value="abc123">
    <input type="hidden" id="workEnc" name="workEnc" value="def456">
    <input type="hidden" id="cpi" value="99">
    """
    fields = chaoxing._hidden_inputs(html)
    assert fields["enc"] == "abc123" and fields["workEnc"] == "def456"
    built = chaoxing._course_urls_from_html(
        {"courseid": 1, "clazzid": 2, "cpi": "3"},
        html,
        "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu?enc=abc123",
    )
    assert built is not None
    assert "mooc2/work/list" in built["work_url"] and "enc=def456" in built["work_url"]
    assert "mooc2-ans.chaoxing.com" in built["chapter_url"] and "enc=abc123" in built["chapter_url"]
    assert chaoxing._course_urls_from_html({"courseid": 1, "clazzid": 2, "cpi": "3"}, "<html></html>", "") is None


def _cx_course(name, cid):
    return {"name": name, "courseid": cid, "clazzid": cid + 10, "cpi": "3"}


def _cx_work_html(count, cid):
    rows = ["<html><title>作业列表</title>"]
    for i in range(count):
        rows.append(
            f'<li data="https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?workId={cid}{i}">'
            f'<p class="overHidden2">第{i + 1}次作业</p><p class="status">未交</p></li>'
        )
    rows.append("</html>")
    return "".join(rows)


_CX_CHAPTER = "<html>暂无章节内容</html>"


def _cx_ok(course, count):
    return {
        "work_url": "https://mooc1.chaoxing.com/mooc2/work/list",
        "work_html": _cx_work_html(count, course["courseid"]),
        "chapter_html": _CX_CHAPTER,
        "reauth": False,
    }


class _CxResp:
    def __init__(self, status, url, text=""):
        self.status_code = status
        self.url = url
        self.text = text


class _CxSess:
    def __init__(self, items):
        self.items = list(items)

    def get(self, url, **kwargs):
        return self.items.pop(0)


def test_chaoxing_classifies_reauth_login_page_and_empty_body():
    course = _cx_course("离散数学B", 1)
    passport = chaoxing._http_course_entry(
        _CxSess([_CxResp(302, "https://passport2.chaoxing.com/login")]), course
    )
    assert passport["reauth"] is True and not passport.get("incomplete")
    login_html = "<html><title>用户登录</title><input type='password'></html>"
    login = chaoxing._http_course_entry(
        _CxSess([_CxResp(200, "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu", login_html)]),
        course,
    )
    assert login["reauth"] is False and login["incomplete"] is True and not login.get("needs_browser")
    missing = chaoxing._http_course_entry(
        _CxSess([_CxResp(200, "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu", "<html><title>课</title></html>")]),
        course,
    )
    assert missing["needs_browser"] is True and missing["reauth"] is False
    entry_html = '<input id="enc" value="abc"><input id="workEnc" value="def"><input id="cpi" value="3">'
    empty_work = chaoxing._http_course_entry(
        _CxSess([
            _CxResp(200, "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu", entry_html),
            _CxResp(200, "https://mooc1.chaoxing.com/mooc2/work/list", ""),
            _CxResp(200, "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse", _CX_CHAPTER),
        ]),
        course,
    )
    assert empty_work["incomplete"] is True and empty_work["reauth"] is False and not empty_work.get("needs_browser")


def test_chaoxing_retries_then_succeeds_and_stops_on_reauth(monkeypatch):
    monkeypatch.setattr(chaoxing, "_pause_before_retry", lambda attempt: None)
    courses = [_cx_course("离散数学B", 1), _cx_course("英语2", 2)]
    calls = []

    def entry(sess, course):
        calls.append(course["name"])
        if course["name"] == "离散数学B" and calls.count("离散数学B") == 1:
            raise chaoxing.requests.ConnectionError("reset")
        if course["name"] == "英语2" and calls.count("英语2") == 1:
            return chaoxing._failed_course()
        return _cx_ok(course, 2)

    monkeypatch.setattr(chaoxing, "_http_course_entry", entry)
    monkeypatch.setattr(chaoxing, "list_courses", lambda jar: courses)
    data = chaoxing.sync([{"name": "UID", "value": "x"}])
    assert calls.count("离散数学B") == 2
    assert calls.count("英语2") == 2
    assert data["incomplete_courses"] == []
    assert data["online_courses_complete"] is True
    assert sorted(t["course"] for t in data["tasks"]) == ["离散数学B", "离散数学B", "英语2", "英语2"]

    reauth_calls = []

    def expired(sess, course):
        reauth_calls.append(course["name"])
        return chaoxing._reauth_course()

    monkeypatch.setattr(chaoxing, "_http_course_entry", expired)
    try:
        chaoxing.sync([{"name": "UID", "value": "x"}])
    except RuntimeError as exc:
        assert str(exc) == "NEEDS_REAUTH"
    else:
        raise AssertionError("passport2 must ask for login")
    assert sorted(reauth_calls) == ["离散数学B", "英语2"]


def test_chaoxing_exhausted_retry_is_incomplete_not_a_zero_exit(tmp_path, monkeypatch, capsys):
    """掉一门 4 条作业的课会变成 28 条且 complete=false；这时必须失败，不能 rc=0。"""
    monkeypatch.setattr(chaoxing, "_pause_before_retry", lambda attempt: None)
    specs = [
        ("英语2", 10),
        ("高等数学", 7),
        ("线性代数", 5),
        ("计算机类学科导论", 4),
        ("形势与政策（大一07506）", 1),
        ("C程序设计", 1),
        ("离散数学B", 4),
    ]
    courses = [_cx_course(name, idx + 1) for idx, (name, _count) in enumerate(specs)]
    counts = {name: count for name, count in specs}
    hits = []

    def entry(sess, course):
        hits.append(course["name"])
        if course["name"] == "离散数学B":
            return chaoxing._failed_course()
        return _cx_ok(course, counts[course["name"]])

    monkeypatch.setattr(chaoxing, "_http_course_entry", entry)
    monkeypatch.setattr(chaoxing, "list_courses", lambda jar: courses)
    data = chaoxing.sync([])
    assert hits.count("离散数学B") == chaoxing.COURSE_FETCH_ATTEMPTS
    assert len(data["tasks"]) == 28
    assert data["online_courses_complete"] is False
    assert data["incomplete_courses"] == ["离散数学B"]
    assert "离散数学B" not in {t["course"] for t in data["tasks"]}

    cookie = tmp_path / "cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(chaoxing.sys, "argv", ["adapter", "--cookies", str(cookie)])
    assert chaoxing.main() == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "INCOMPLETE: 离散数学B"
    assert "online_courses_complete" not in captured.out


def test_chaoxing_incomplete_sync_keeps_previous_rows(tmp_path, monkeypatch):
    import subprocess

    import server.app as srv
    from fastapi.testclient import TestClient

    from core.store import Store

    db = Store(tmp_path / "keep.sqlite3")
    db.upsert({
        "source": "chaoxing",
        "native_id": "keep",
        "type": "homework",
        "title": "旧作业",
        "course": "英语2",
        "status": "todo",
        "source_state": "ok",
        "url_kind": "detail",
        "due_at": "2026-12-18T23:59:00",
    })
    db.replace_online_courses("chaoxing", [{
        "course_id": "1",
        "name": "高等数学",
        "chapters": [{"no": 1, "title": "函数", "items": [{"kind": "video", "title": "导论", "status": "todo"}]}],
    }])
    monkeypatch.setattr(srv, "store", db)
    monkeypatch.setattr(srv, "sync_state", {})
    monkeypatch.setattr(srv, "DEMO_MODE", False)
    cookie = tmp_path / "cookies.json"
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie))

    def incomplete(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, b"", "INCOMPLETE: 离散数学B".encode())

    monkeypatch.setattr(srv.subprocess, "run", incomplete)
    with TestClient(srv.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000)) as client:
        response = client.post("/api/sync/chaoxing", headers={"Origin": "http://127.0.0.1:8788"})
        assert response.status_code == 503
        assert response.json()["detail"] == "学习通同步不完整，已保留上次数据，请稍后重试"
        assert [row["title"] for row in db.list()] == ["旧作业"]
        assert [row["name"] for row in db.list_online_courses()[0]] == ["高等数学"]
        state = next(item for item in client.get("/api/adapters").json() if item["platform"] == "chaoxing")
        assert state["sync"]["state"] == "error"

        def other(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, b"", b"INCOMPLETE: not-chaoxing")

        monkeypatch.setattr(srv.subprocess, "run", other)
        yuketang = client.post("/api/sync/yuketang", headers={"Origin": "http://127.0.0.1:8788"})
        assert yuketang.status_code == 502
        assert yuketang.json()["detail"] == "适配器执行失败，请检查登录状态后重试"

        def reauth(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 2, b"", "NEEDS_REAUTH: expired\nINCOMPLETE: 离散数学B".encode())

        monkeypatch.setattr(srv.subprocess, "run", reauth)
        again = client.post("/api/sync/chaoxing", headers={"Origin": "http://127.0.0.1:8788"})
        assert again.status_code == 401
        assert "重新登录" in again.json()["detail"]
    assert [row["title"] for row in db.list()] == ["旧作业"]


def test_jw_term_cache_disagrees_with_date_goes_back_to_index(tmp_path, monkeypatch):
    monkeypatch.setattr(jw, "_term_cache_path", lambda: tmp_path / "jw-term.json")
    monkeypatch.setattr(jw, "_term_from_calendar", lambda cal: ("2026", "3"))
    assert jw._preferred_term(None, None) == ("2026", "3")
    (tmp_path / "jw-term.json").write_text('{"xnm":"2025","xqm":"12"}', encoding="utf-8")
    assert jw._preferred_term(None, None) is None
    assert jw._preferred_term("2024", "3") == ("2024", "3")
