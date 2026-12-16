"""学习通考试列表解析（离线样本，不连平台）。"""
from __future__ import annotations

from datetime import datetime

from adapters import chaoxing


def test_parse_exam_html_marks_doable_exam_and_completed_exam():
    html = """
    <ul>
      <li>
        <div onclick="goTest('267666464',11479545,0,'2026-12-17 13:45:00.0',590470522,false,'tok','0');">
          <div class="right-content">
            <p class="overHidden2 fl">第4章小测</p>
            <p class="status fl">未开始</p>
          </div>
        </div>
      </li>
      <li>
        <div onclick="viewExamAnswer('11318006','172544806');">
          <div class="right-content">
            <p class="overHidden2 fl">第3章小测</p>
            <p class="status fl">已完成</p>
          </div>
          <div class="time notOver">剩余 10小时 0分钟</div>
        </div>
      </li>
    </ul>
    """
    course = {"courseid": "267666464", "name": "离散数学B", "clazzid": "156163600", "cpi": "565065449"}
    items = chaoxing.parse_exam_html(html, course, now=datetime(2026, 12, 16, 12, 0, 0))
    assert len(items) == 2

    todo, done = items
    assert todo["type"] == "exam"
    assert todo["source"] == "chaoxing"
    assert todo["native_id"] == "exam:267666464:11479545"
    assert todo["title"] == "第4章小测"
    assert todo["course"] == "离散数学B"
    assert todo["status"] == "todo"
    assert todo["start_at"] is None
    assert todo["due_at"] == "2026-12-17T13:45:00"
    assert todo["url_kind"] == "detail"
    assert "examcode/examnotes" in todo["url"]
    assert "examId=11479545" in todo["url"]
    assert "courseId=267666464" in todo["url"]

    assert done["status"] == "done"
    assert done["due_at"] == "2026-12-16T22:00:00"
    assert done["url_kind"] == "detail"
    assert "/exam/test/look?" in done["url"]
    assert "examId=11318006" in done["url"]
    assert "examAnswerId=172544806" in done["url"]


def test_submit_time_from_look_page_uses_answer_time_not_page_clock():
    html = (
        "<div>当前时间 2026-12-16 19:22:12</div>"
        "<div>领取时间： 2026-08-26 14:47</div>"
        "<div>提交时间： 2026-08-26 14:59</div>"
        "<div>考试用时： 12 分钟</div>"
    )
    assert chaoxing._submit_time_from_html(html) == "2026-08-26T14:59:00"
    assert chaoxing._submit_time_from_html("<div>提交时间： 考试用时： 分钟</div>") is None
