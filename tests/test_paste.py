from datetime import date

import pytest

from core.paste import parse

TODAY = date(2026, 12, 14)


def test_title_removes_trailing_verb_phrase():
    draft = parse("高数作业：12月20日 23:59 前提交", TODAY)
    assert draft["title"] == "高数"
    assert draft["due_at"] == "2026-12-20T23:59:00"
    assert draft["type"] == "homework"


def test_title_keeps_chapter_number():
    draft = parse("第3章 作业 12月18日 23:59", TODAY)
    assert "第3章" in draft["title"]
    assert draft["due_at"] == "2026-12-18T23:59:00"


def test_course_in_book_marks():
    draft = parse("《大学物理》实验报告 12月19日 截止", TODAY)
    assert draft["course"] == "大学物理"
    assert draft["type"] == "notice"


def test_unknown_free_text():
    draft = parse("明天交材料", TODAY)
    assert draft["due_at"] is None
    assert draft["due_date_hint"] == "2026-12-15"
    assert draft["title"]


def test_exam_keyword():
    draft = parse("高数考试 12月22日 09:00", TODAY)
    assert draft["type"] == "exam"


@pytest.mark.parametrize("text, title, kind, due, hint, course", [
    ("第二章练习 2026-12-18", "第二章练习", "homework", None, "2026-12-18", None),
    ("12月20日前提交 实验报告", "实验报告", "homework", None, "2026-12-20", None),
    ("明天 交 英语作业", "英语作业", "homework", None, "2026-12-15", None),
    ("《大学物理》期末考试 12月22日 09:00", "期末考试", "exam", "2026-12-22T09:00:00", None, "大学物理"),
    ("课程：高数，第三章作业 截止：12月19日 18:00", "第三章作业", "homework", "2026-12-19T18:00:00", None, "高数"),
    ("截止时间：12月21日 15:30 数据结构作业", "数据结构作业", "homework", "2026-12-21T15:30:00", None, None),
    ("课程：大学英语\n口语考试\n12月18日 9：30截止", "口语考试", "exam", "2026-12-18T09:30:00", None, "大学英语"),
    ("《高数》作业：12月20日", "作业", "homework", None, "2026-12-20", "高数"),
    ("课程：Linear Algebra，练习（明天截止）", "练习", "homework", None, "2026-12-15", "Linear Algebra"),
    ("今天的作业 明天 23:00 截止", "今天的作业", "homework", "2026-12-15T23:00:00", None, None),
    ("作文 请于2026年12月19日 21:30 前完成", "作文", "notice", "2026-12-19T21:30:00", None, None),
    ("化学作业 截止：2026-02-30", "化学作业", "homework", None, None, None),
    ("交互设计练习 明天 20:00 前完成", "交互设计练习", "homework", "2026-12-15T20:00:00", None, None),
    ("提交材料清单", "提交材料清单", "notice", None, None, None),
    ("乱写一行", "乱写一行", "notice", None, None, None),
])
def test_pasted_assignment(text, title, kind, due, hint, course):
    draft = parse(text, TODAY)
    assert (draft["title"], draft["type"], draft["due_at"], draft["due_date_hint"], draft["course"]) == (
        title, kind, due, hint, course
    )
    assert draft["source"] == "manual"
    assert draft["status"] == "unknown"
