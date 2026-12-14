from datetime import date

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
