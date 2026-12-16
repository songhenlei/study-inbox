"""离线复查平台原始字段到任务状态、网课缓存的边界。"""
import pytest

from adapters import chaoxing, jw, mooc, yiban, yuketang
from core.store import Store


@pytest.mark.parametrize("period, synced, expected", [
    ("2026-12-16 09:00", "2026-12-16T15:59:59Z", "todo"),
    ("2026-12-16 09:00", "2026-12-16T16:00:00Z", "done"),
    ("2026-12-16 09:00-11:00", "2026-12-16T03:00:00Z", "done"),
])
def test_jw_direct_and_batch_share_end_boundary(period, synced, expected):
    item = {"ksmc": "期末", "kcmc": "离散数学"}
    direct, = jw.parse_exams([dict(item, kssj=period)], synced_at=synced)
    batch, = jw.parse_exams([item], synced_at=synced, batch_sessions={"期末": [period]})
    assert direct["status"] == batch["status"] == expected
    assert direct["start_at"] == direct["due_at"] == "2026-12-16T09:00:00"


def test_yiban_compact_range_after_other_text():
    html = ('<li data-exam-id="11"><p title="期末"></p><p class="bgc">A - B</p>'
            '<p class="bgc">2026.12.16 09:00-2026.12.16 11:00</p></li>')
    row, = yiban.parse_exams(html)
    assert row["period"] == "2026.12.16 09:00-2026.12.16 11:00"


def test_yuketang_exam_start_uses_exam_time_and_respects_offsets():
    meta = {"type": 5, "start_time": "2026-12-15T20:00:00-05:00", "end_time": "2026-12-16T03:00Z"}
    log, _ = yuketang._map_log_activity("1", "数学", dict(meta, title="期末", create_time="2026-11-01 10:00"), "")
    todo, _ = yuketang._map_todo_item("1", "数学", dict(meta, name="期末", publish_time="2026-11-01 10:00"), "")
    assert log["start_at"] == todo["start_at"] == "2026-12-16T09:00"
    assert log["due_at"] == todo["due_at"] == "2026-12-16T11:00"
    no_time, _ = yuketang._map_log_activity("1", "数学", {"type": 5, "title": "期末", "create_time": "2026-11-01 10:00"}, "")
    assert no_time["start_at"] is None
    assert yuketang._iso(1_735_689_600_000) == mooc._iso_ms(1_735_689_600) == "2025-01-01T08:00"


def test_yuketang_numeric_codes_keep_announcement_and_video_semantics():
    for code in ("9", 9, 9.0):
        log, _ = yuketang._map_log_activity("1", "数学", {"type": code, "title": "作业通知", "hasRead": True}, "")
        todo, _ = yuketang._map_todo_item("1", "数学", {"type": code, "name": "作业通知"}, "")
        assert log["type"] == todo["type"] == "notice" and log["status"] == "done"
    leaf = [{"leaf_type": "0", "id": 1}, {"leaf_type": "8", "id": 2}, {"leaf_type": "4", "id": 3}]
    course = yuketang.parse_online_course("1", "数学", {"course_chapter": [{"section_leaf_list": leaf}]},
                                         {"leaf_schedules": {"1": "1", "3": "0"}})
    assert (course["items_total"], course["items_done"]) == (2, 1)
    assert course["next"]["kind"] == "quiz"


def test_yuketang_partial_snapshot_keeps_previous_courses(tmp_path, monkeypatch):
    store = Store(tmp_path / "courses.db")
    store.replace_online_courses("yuketang", [{"course_id": "1", "name": "数学", "chapters": [
        {"no": 1, "items": [{"kind": "video", "status": "todo", "title": "导论"}]}]}])
    monkeypatch.setattr(yuketang, "_get", lambda *args: None)
    result = yuketang.sync([])
    store.replace_online_courses("yuketang", result["online_courses"], complete=result["online_courses_complete"])
    assert [c["name"] for c in store.list_online_courses()[0]] == ["数学"]
    monkeypatch.setattr(yuketang, "_get_sess", lambda *args: None)
    args = ({}, {"1": "数学"}, {"1": "sku"})
    assert yuketang._collect_online_courses(*args, session=object()) == ([], False)
    monkeypatch.setattr(yuketang, "_get_sess", lambda *args: {"data": {"course_chapter": []}})
    assert yuketang._collect_online_courses(*args, session=object()) == ([], True)
    monkeypatch.setattr(yuketang, "courses", lambda jar: [])
    assert yuketang.sync([])["online_courses_complete"] is True


def test_chaoxing_partial_chapter_snapshot_is_not_complete(monkeypatch):
    async def partial(*args):
        return {0: {"chapter_html": "暂无章节内容"}}

    monkeypatch.setattr(chaoxing, "list_courses", lambda jar: [{"name": "数学"}, {"name": "英语"}])
    monkeypatch.setattr(chaoxing, "_collect_urls", partial)
    assert chaoxing.sync([])["online_courses_complete"] is False


def test_mooc_missing_term_response_is_not_an_empty_snapshot(monkeypatch):
    class _Resp:
        def __init__(self, payload, status_code=200):
            self.payload = payload
            self.status_code = status_code

        def json(self):
            return self.payload

    class _Sess:
        def post(self, url, data=None, headers=None, timeout=None):
            if "getMyLearnedCoursePanelList" in url:
                return _Resp({
                    "code": 0,
                    "result": {
                        "pagination": {"pageIndex": 1, "pageSize": 20},
                        "result": [{
                            "id": 123,
                            "name": "数学",
                            "schoolPanel": {"shortName": "ABC"},
                            "termPanel": {"id": 9},
                        }],
                    },
                })
            if "getLastLearnedMocTermDto" in url:
                return _Resp({"code": 0, "result": {}})
            return _Resp({"code": 0, "result": []})

        def close(self):
            return None

    monkeypatch.setattr(mooc, "_direct_session", lambda jar: _Sess())
    result = mooc.sync([
        {"name": "STUDY_SESS", "value": "fixture", "domain": ".icourse163.org"},
        {"name": "NTESSTUDYSI", "value": "csrf", "domain": ".icourse163.org"},
    ])
    assert result["online_courses"] == []
    assert result["online_courses_complete"] is False
