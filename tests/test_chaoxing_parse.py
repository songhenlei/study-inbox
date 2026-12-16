from datetime import datetime

from adapters.chaoxing import map_row

COURSE = {"name": "C程序设计", "courseid": 123456789, "clazzid": 987654321, "cpi": "565065449"}
NOW = datetime(2026, 12, 14, 10, 0, 0)
URL = (
    "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task"
    "?courseId=123456789&classId=987654321&workId=111222333&enc=abc"
)


def test_normal_homework():
    item = map_row(
        {"title": "函数作业", "status": "未交", "url": URL, "text": "函数作业 未交 剩余 71 小时 11 分"},
        COURSE,
        now=NOW,
    )
    assert item["status"] == "todo"
    assert item["due_at"] == "2026-12-17T09:11:00"
    assert item["url_kind"] == "detail"
    assert item["native_id"] == "123456789:111222333"
    assert item["course"] == "C程序设计"
    assert item["last_synced_at"] == "2026-12-14T10:00:00"


def test_submitted_without_remaining_time():
    item = map_row(
        {"title": "第一章作业", "status": "已提交", "url": URL, "text": "第一章作业 已提交 待批阅"},
        COURSE,
        now=NOW,
    )
    assert item["status"] == "done"
    assert item["due_at"] is None  # 不猜日期


def test_no_url_falls_back_to_course():
    item = map_row({"title": "课后作业", "status": "未交", "url": "", "text": ""}, COURSE, now=NOW)
    assert item["url_kind"] == "course"
    assert "stucoursemiddle" in item["url"]
    assert item["due_at"] is None


def test_blank_title_skipped():
    assert map_row({"title": "  ", "status": "未交", "url": URL, "text": ""}, COURSE) is None


def test_chapter_quiz_and_no_due_exercise_excluded_but_real_homework_kept():
    # 无截止的课堂练习/章节练习/章节测验不计入 homework
    for title in ("数组练习", "第三章练习", "第二章课堂练习", "第四章练习", "第一章章节测验", "随堂测验", "练习"):
        assert map_row({"title": title, "status": "未交", "url": URL, "text": f"{title} 未交"}, COURSE, now=NOW) is None

    # 明确章节测验、以及带倒计时的泛化练习，都不算 homework
    assert (
        map_row(
            {"title": "第一章章节测验", "status": "未交", "url": URL, "text": "第一章章节测验 未交 剩余 10 小时 0 分"},
            COURSE,
            now=NOW,
        )
        is None
    )
    assert (
        map_row(
            {"title": "函数练习", "status": "未交", "url": URL, "text": "函数练习 未交 剩余 71 小时 11 分"},
            COURSE,
            now=NOW,
        )
        is None
    )

    # 含「作业/实验/报告/论文」的正常作业（即使无截止）必须保留
    for title in ("第二章作业", "社会实践作业", "1.1 三角函数作业", "实验报告一", "课程论文"):
        item = map_row({"title": title, "status": "未交", "url": URL, "text": f"{title} 未交"}, COURSE, now=NOW)
        assert item is not None and item["type"] == "homework" and item["title"] == title
