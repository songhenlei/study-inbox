"""Offline unit tests for Yiban homework submission status detection."""
from __future__ import annotations

from adapters import yiban


def test_parse_homework_submission_states():
    # 1. 已提交：有重新提交按钮 + 回填正文
    submitted_html = (
        '<p><span class="tag">作业提交</span>截止时间：2026.12.18 23:59</p>'
        '<form class="homework-editor">'
        '<textarea class="wygiwys" name="content">&lt;p&gt;这是学生提交的心理成长报告正文内容&lt;/p&gt;</textarea>'
        '<input class="submit-hw" type="button" value="重新提交">'
        '</form>'
    )
    assert yiban.parse_homework_submission(submitted_html) == ("done", "2026-12-18T23:59:00")

    # 2. 已提交：仅靠 textarea 非空正文即可判定 done
    text_only_html = '<textarea class="wygiwys" name="content">已填写的作业内容</textarea>'
    assert yiban.parse_homework_submission(text_only_html) == ("done", None)

    # 3. 未提交：编辑框存在但正文为空（仅空白或空 HTML 标签）
    empty_editor_html = (
        '<form class="homework-editor">'
        '<textarea class="wygiwys" name="content">&lt;p&gt;   &lt;/p&gt;</textarea>'
        '<input class="submit-hw" type="button" value="提交作业">'
        '</form>'
    )
    assert yiban.parse_homework_submission(empty_editor_html) == ("todo", None)

    # 4. 未提交（已过期无编辑框，页面含 no-work 标记）
    no_work_html = (
        '<p><span class="tag">作业提交</span>截止时间：2026.09.13 23:59</p>'
        '<div class="correcting no-work">未提交作业</div>'
    )
    assert yiban.parse_homework_submission(no_work_html) == ("todo", "2026-09-13T23:59:00")

    # 5. 无法识别或抓取失败 -> unknown
    assert yiban.parse_homework_submission("<html></html>") == ("unknown", None)
    assert yiban.parse_homework_submission(None) == ("unknown", None)


def test_yiban_sync_maps_three_homeworks_accurately(monkeypatch):
    monkeypatch.setattr(
        yiban,
        "list_groups",
        lambda _: [
            {"id": "10759183", "name": "大学生情商与心理发展"},
            {"id": "10672795", "name": "新生入学教育"},
        ],
    )

    hw_list_1 = (
        '<ul>'
        '<li><p class="hw-title">个人心理成长报告</p><span class="status">【进行中】</span>'
        '<p class="flow">截止时间：2026.12.18 23:59</p>'
        '<a href="https://www.yooc.me/group/10759183/homework/299305/detail">进入作业</a></li>'
        '<li><p class="hw-title">小组心理健康主题调研报告</p><span class="status">【进行中】</span>'
        '<p class="flow">截止时间：2026.12.18 23:59</p>'
        '<a href="https://www.yooc.me/group/10759183/homework/299306/detail">进入作业</a></li>'
        '</ul>'
    )
    hw_list_2 = (
        '<ul>'
        '<li><p class="hw-title">应聘作业</p><span class="status">【已结束】</span>'
        '<p class="flow"></p>'
        '<a href="https://www.yooc.me/group/10672795/homework/290898/detail">进入作业</a></li>'
        '</ul>'
    )

    pages = {
        "https://www.yooc.me/group/10759183/homeworks": hw_list_1,
        "https://www.yooc.me/group/10759183/exams": "",
        "https://www.yooc.me/group/10672795/homeworks": hw_list_2,
        "https://www.yooc.me/group/10672795/exams": "",
        "https://www.yooc.me/group/10759183/homework/299305/detail": (
            '<textarea class="wygiwys" name="content">SECRET_BODY_1</textarea>'
            '<input class="submit-hw" type="button" value="重新提交">'
        ),
        "https://www.yooc.me/group/10759183/homework/299306/detail": (
            '<textarea class="wygiwys" name="content">SECRET_BODY_2</textarea>'
            '<input class="submit-hw" type="button" value="重新提交">'
        ),
        "https://www.yooc.me/group/10672795/homework/290898/detail": (
            '<p><span class="tag">作业提交</span>截止时间：2026.09.13 23:59</p>'
            '<div class="correcting no-work"></div>'
        ),
    }
    monkeypatch.setattr(yiban, "_get", lambda url, jar: pages.get(url))

    rows = yiban.sync([{"name": "sessionid", "value": "fake"}])
    by_id = {r["native_id"]: r for r in rows}
    assert by_id["hw:10759183:299305"]["status"] == "done"
    assert by_id["hw:10759183:299306"]["status"] == "done"
    assert by_id["hw:10672795:290898"]["status"] == "todo"
    assert by_id["hw:10672795:290898"]["due_at"] == "2026-09-13T23:59:00"
    assert "SECRET_BODY" not in str(rows)
