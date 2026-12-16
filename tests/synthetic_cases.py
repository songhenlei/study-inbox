"""合成「作业 / 考试 / 网课 / 成绩 / 课表」样本矩阵生成器（>= 350 条纯本地样例）。

严格依据各平台已观测接口结构（docs/interfaces/*.md 与 adapters/*.py）建模：
- 零联网、零真实账号/Cookie/个人信息
- 覆盖 6 平台 × 4 类型 × 3 状态 × 9 时间形态 × 考试生命周期 × 边界/异常/用户操作
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

REF_NOW = datetime(2026, 12, 16, 11, 0, 0)
REF_NOW_ISO = REF_NOW.isoformat(timespec="seconds")


def generate_task_matrix() -> list[dict[str, Any]]:
    """生成跨平台标准 Task 矩阵（>= 180 条），覆盖全部核心状态空间组合。"""
    cases: list[dict[str, Any]] = []
    idx = 0

    def add(category: str, task: dict[str, Any], expect: dict[str, Any]) -> None:
        nonlocal idx
        idx += 1
        cases.append({"case_id": f"task-{idx:03d}", "category": category, "task": task, "expect": expect})

    # 1) 6 平台 × 4 类型 × 3 状态 × 关键时间形态（108 条核心笛卡尔子矩阵）
    platforms = ("chaoxing", "yiban", "yuketang", "jw", "mooc", "manual")
    types = ("homework", "exam", "course", "notice")
    statuses = ("todo", "done", "unknown")
    time_specs = [
        ("no_due", None, None, None),
        ("within_24h", None, "2026-12-16T22:00:00", None),
        ("within_7d", None, "2026-12-20T23:59:00", None),
        ("later_future", None, "2027-01-05T18:00:00", None),
        ("past_overdue", None, "2026-12-01T23:59:00", None),
        ("date_hint_only", None, None, "2026-12-24"),
    ]
    url_kind_by_type = {"homework": "detail", "exam": "notice", "course": "course", "notice": "notice"}
    base_url_by_platform = {
        "chaoxing": "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?workId=1",
        "yiban": "https://www.yooc.me/group/100/exams",
        "yuketang": "https://www.yuketang.cn/v2/web/studentLog/100",
        "jw": "https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default",
        "mooc": "https://www.icourse163.org/mooc/learn/SYN-100/content?tid=1",
        "manual": None,
    }

    t_cursor = 0
    for plat in platforms:
        for ttype in types:
            for st in statuses:
                t_tag, s_at, d_at, d_hint = time_specs[t_cursor % len(time_specs)]
                t_cursor += 1
                ukind = "none" if plat == "manual" else url_kind_by_type[ttype]
                title_suffix = "作业" if ttype == "homework" else ("考试" if ttype == "exam" else ("课程" if ttype == "course" else "通知"))
                task = {
                    "source": plat,
                    "native_id": f"m:{plat}:{ttype}:{st}:{t_cursor}",
                    "type": ttype,
                    "title": f"{plat}-{t_tag}-{title_suffix}#{t_cursor}",
                    "course": f"合成课程-{plat}",
                    "start_at": s_at,
                    "due_at": d_at,
                    "due_date_hint": d_hint,
                    "status": st,
                    "url": base_url_by_platform[plat],
                    "url_kind": ukind,
                    "source_state": "manual" if plat == "manual" else "ok",
                    "last_synced_at": None if plat == "manual" else REF_NOW_ISO,
                }
                add(f"matrix:{plat}:{ttype}:{t_tag}", task, {"valid": True, "time_tag": t_tag})

    # 2) 考试生命周期全组合（48 条：6 平台 × 8 种时间/状态组合）
    exam_scenarios = [
        ("range_upcoming", "2026-12-20T08:30:00", "2026-12-20T10:30:00", "todo", "upcoming", "待考"),
        ("range_ongoing", "2026-12-16T09:30:00", "2026-12-16T12:30:00", "todo", "ongoing", "正在进行"),
        ("range_ended", "2026-12-16T08:00:00", "2026-12-16T10:00:00", "todo", "ended", "已结束"),
        ("start_only_future", "2026-12-19T14:00:00", None, "todo", "upcoming", "待考"),
        ("start_only_today_ongoing", "2026-12-16T08:30:00", None, "todo", "ongoing", "正在进行"),
        ("start_only_yesterday_ended", "2026-12-15T14:00:00", None, "todo", "ended", "已结束"),
        ("no_time_unreleased", None, None, "todo", "upcoming", "待考"),
        ("done_flag_no_time", None, None, "done", "ended", "已结束"),
    ]
    for plat in platforms:
        for sc_name, s_at, d_at, st, exp_phase, exp_label in exam_scenarios:
            task = {
                "source": plat,
                "native_id": f"exlife:{plat}:{sc_name}",
                "type": "exam",
                "title": f"{plat} 模拟考试（{sc_name}）",
                "course": f"考试课程-{plat}",
                "start_at": s_at,
                "due_at": d_at,
                "status": st,
                "url": base_url_by_platform[plat],
                "url_kind": "none" if plat == "manual" else "notice",
                "source_state": "manual" if plat == "manual" else "ok",
                "last_synced_at": REF_NOW_ISO,
            }
            add(f"exam_lifecycle:{sc_name}", task, {"phase": exp_phase, "label": exp_label})

    # 3) 时区 / 特殊字符 / 超长标题 / 同课同标题 / 跨平台同课 / source_state / confirmed_at（36 条）
    tz_and_edge_specs = [
        ("tz_utc_z", "2026-12-20T15:59:00Z", "2026-12-20T23:59:00"),
        ("tz_plus8", "2026-12-20T23:59:00+08:00", "2026-12-20T23:59:00"),
        ("tz_minus5", "2026-12-20T10:59:00-05:00", "2026-12-20T23:59:00"),
        ("tz_space", "2026-12-20 23:59:00", "2026-12-20T23:59:00"),
        ("tz_no_seconds", "2026-12-20T23:59", "2026-12-20T23:59:00"),
        ("tz_millis_z", "2026-12-20T15:59:00.123Z", "2026-12-20T23:59:00"),
    ]
    for tag, raw_due, exp_due in tz_and_edge_specs:
        add(
            f"edge:{tag}",
            {
                "source": "chaoxing",
                "native_id": f"tz:{tag}",
                "type": "homework",
                "title": f"时区边界作业-{tag}",
                "course": "高等数学A1",
                "due_at": raw_due,
                "status": "todo",
                "url": "https://mooc1.chaoxing.com/x",
                "url_kind": "detail",
                "source_state": "ok",
                "last_synced_at": REF_NOW_ISO,
            },
            {"normalized_due": exp_due},
        )

    special_titles = [
        ("emoji_title", "📝期末实验报告🔥🚀（含中文、English & 123）"),
        ("html_chars", '<script>alert("xss")</script> & 作业;逗号,反斜杠\\换行'),
        ("very_long_title", "超长作业标题测试_" + "计算机组成原理与体系结构综合课程设计实验报告" * 8),
        ("quotes_and_newlines", '关于"第一阶段"的作业说明\n第二行补充;分号,逗号'),
        ("fullwidth_punct", "【第１０周】实验报告（Ａ／Ｂ卷）：最终版"),
        ("zero_width_spaces", "离散数学\u200b第三章作业"),
    ]
    for tag, title in special_titles:
        add(
            f"edge:{tag}",
            {
                "source": "manual",
                "native_id": f"sp:{tag}",
                "type": "homework",
                "title": title,
                "course": "特殊字符课程;测试,A\\B",
                "due_at": "2026-12-22T20:00:00",
                "status": "todo",
                "url": None,
                "url_kind": "none",
                "source_state": "manual",
            },
            {"valid": True},
        )

    # 同课同标题多条（不同 native_id）+ 跨平台同课 + source_state + confirmed_at 覆盖
    for i in range(1, 5):
        add(
            "edge:same_title_diff_id",
            {
                "source": "chaoxing",
                "native_id": f"dup-title:{i}",
                "type": "homework",
                "title": "三元一次线性方程组的几何意义——无解",
                "course": "线性代数",
                "due_at": f"2026-12-2{i}T18:00:00",
                "status": "todo",
                "url": f"https://mooc1.chaoxing.com/work/{i}",
                "url_kind": "detail",
                "source_state": "ok",
                "last_synced_at": REF_NOW_ISO,
            },
            {"valid": True},
        )

    for plat in ("chaoxing", "yuketang", "jw", "mooc", "yiban"):
        add(
            "edge:cross_platform_same_course",
            {
                "source": plat,
                "native_id": f"cross:{plat}",
                "type": "homework" if plat != "jw" else "exam",
                "title": f"跨平台同课事务-{plat}",
                "course": "高等数学A1",
                "due_at": "2026-12-25T20:00:00",
                "status": "todo",
                "url": base_url_by_platform[plat],
                "url_kind": "notice" if plat == "jw" else "detail",
                "source_state": "ok",
                "last_synced_at": REF_NOW_ISO,
            },
            {"valid": True},
        )

    for sstate in ("ok", "stale", "needs_reauth", "manual"):
        add(
            f"edge:source_state:{sstate}",
            {
                "source": "manual" if sstate == "manual" else "chaoxing",
                "native_id": f"ss:{sstate}",
                "type": "homework",
                "title": f"来源状态-{sstate}作业",
                "course": "计算机类学科导论",
                "due_at": "2026-12-23T23:59:00",
                "status": "todo",
                "url": None if sstate == "manual" else "https://mooc1.chaoxing.com/x",
                "url_kind": "none" if sstate == "manual" else "detail",
                "source_state": sstate,
                "last_synced_at": REF_NOW_ISO,
            },
            {"source_state": sstate},
        )

    # confirmed_at 覆盖保护样例（5 条）
    for i in range(1, 6):
        add(
            "edge:confirmed_override",
            {
                "source": "yiban",
                "native_id": f"conf:{i}",
                "type": "homework",
                "title": f"本地已确认作业#{i}",
                "course": "心理健康",
                "due_at": "2026-12-28T23:59:00",
                "status": "done",
                "confirmed_at": REF_NOW_ISO,
                "url": "https://www.yooc.me/group/1/homework/1/detail",
                "url_kind": "detail",
                "source_state": "ok",
                "last_synced_at": REF_NOW_ISO,
            },
            {"preserve_done_on_todo_sync": True},
        )

    # 5) 分页 / 空列表 / 异常字段 / 无效输入边界（15 条）
    for i, (tag, plat, ttype, st, d_at, d_hint) in enumerate([
        ("empty_course_field", "manual", "homework", "todo", "2026-12-19T12:00:00", None),
        ("zero_due_hint_cleared_by_due", "manual", "homework", "todo", "2026-12-19T12:00:00", "2026-12-25"),
        ("exam_with_date_hint", "manual", "exam", "todo", None, "2027-01-10"),
        ("exam_unknown_no_time", "jw", "exam", "unknown", None, None),
        ("exam_corrupt_end_before_start", "yiban", "exam", "todo", "2026-12-16T08:00:00", None),
        ("notice_with_future_due", "yuketang", "notice", "todo", "2026-12-21T09:00:00", None),
        ("notice_done_no_due", "yuketang", "notice", "done", None, None),
        ("course_todo_no_due", "yuketang", "course", "todo", None, None),
        ("course_done_no_due", "yuketang", "course", "done", None, None),
        ("mooc_exam_future", "mooc", "exam", "todo", "2027-01-08T14:00:00", None),
        ("mooc_exam_done", "mooc", "exam", "done", "2026-11-15T14:00:00", None),
        ("chaoxing_hw_today_soon", "chaoxing", "homework", "todo", "2026-12-16T11:30:00", None),
        ("chaoxing_hw_done_future", "chaoxing", "homework", "done", "2026-12-20T18:00:00", None),
        ("yiban_hw_done_no_due", "yiban", "homework", "done", None, None),
        ("jw_exam_future_exact", "jw", "exam", "todo", "2027-01-12T08:30:00", None),
    ], 1):
        task = {
            "source": plat,
            "native_id": f"extra:{tag}:{i}",
            "type": ttype,
            "title": f"边界扩展-{tag}",
            "course": None if tag == "empty_course_field" else f"边界课-{plat}",
            "start_at": "2026-12-16T10:00:00" if tag == "exam_corrupt_end_before_start" else None,
            "due_at": d_at,
            "due_date_hint": d_hint,
            "status": st,
            "url": base_url_by_platform[plat],
            "url_kind": "none" if plat == "manual" else url_kind_by_type[ttype],
            "source_state": "manual" if plat == "manual" else "ok",
            "last_synced_at": None if plat == "manual" else REF_NOW_ISO,
        }
        add(f"extra:{tag}", task, {"valid": True})

    return cases


def generate_chaoxing_cases() -> list[dict[str, Any]]:
    """学习通解析矩阵（36 条）：作业状态/剩余时间/测验排除/HTML变体/章节卡片。"""
    course = {"name": "C程序设计", "courseid": 267671339, "clazzid": 156175353, "cpi": "565065449"}
    full_url = "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?courseId=267671339&workId=9001"
    cases: list[dict[str, Any]] = []

    # 1) 状态映射（11 条）
    status_cases = [
        ("未交", "todo"),
        ("未提交", "todo"),
        ("待批阅", "done"),
        ("已提交", "done"),
        ("已完成", "done"),
        ("已批阅", "done"),
        ("已打回", "todo"),
        ("打回", "todo"),
        ("重做", "todo"),
        ("已过期", "unknown"),
        ("", "unknown"),
    ]
    for i, (st_text, exp_st) in enumerate(status_cases, 1):
        cases.append({
            "case_id": f"cx-st-{i:02d}",
            "kind": "work_row",
            "course": course,
            "row": {"title": f"实验作业{i}", "status": st_text, "url": full_url, "text": f"实验作业{i} {st_text} 剩余 12 小时 30 分"},
            "expect": {"status": exp_st, "kept": True},
        })

    # 2) 剩余时间形态（7 条）
    remain_cases = [
        ("71h11m", "剩余 71 小时 11 分", "2026-12-19T10:11:00"),
        ("0h45m", "剩余 0 小时 45 分", "2026-12-16T11:45:00"),
        ("only_minutes", "剩余 45 分", "2026-12-16T11:45:00"),
        ("only_minutes_zhong", "剩余 35 分钟", "2026-12-16T11:35:00"),
        ("days_hours_mins", "剩余 2 天 3 小时 15 分", "2026-12-18T14:15:00"),
        ("only_hours", "剩余 4 小时", "2026-12-16T15:00:00"),
        ("no_remain", "已截止无倒计时", None),
    ]
    for i, (tag, txt, exp_due) in enumerate(remain_cases, 1):
        cases.append({
            "case_id": f"cx-rem-{i:02d}",
            "kind": "work_row",
            "course": course,
            "row": {"title": f"时间解析作业-{tag}", "status": "未交", "url": full_url, "text": f"时间解析作业-{tag} 未交 {txt}"},
            "expect": {"due_at": exp_due, "kept": True},
        })

    # 3) 章节测验/练习过滤 + 正常作业保护 + URL/HTML 边界（12 条）
    filter_cases = [
        ("ex_classroom", "第二章课堂练习", "未交", "", False),
        ("ex_chapter_quiz", "第一章章节测验", "未交", "剩余 5 小时 0 分", False),
        ("ex_nodue_practice", "数组练习", "未交", "", False),
        ("ex_blank", "   ", "未交", "", False),
        ("keep_hw_nodue", "第二章作业", "未交", "", True),
        ("keep_lab_nodue", "实验报告一", "未交", "", True),
        ("keep_paper_nodue", "期末论文", "未交", "", True),
        ("keep_practice_with_due", "函数练习", "未交", "剩余 20 小时 0 分", True),
        ("keep_html_entity", "第1章 &amp; 第2章作业", "未交", "", True),
        ("keep_emoji", "🔥实验二：链表实现", "未交", "剩余 10 小时 0 分", True),
    ]
    for i, (tag, title, st_text, txt, kept) in enumerate(filter_cases, 1):
        cases.append({
            "case_id": f"cx-flt-{i:02d}",
            "kind": "work_row",
            "course": course,
            "row": {"title": title, "status": st_text, "url": full_url, "text": f"{title} {st_text} {txt}"},
            "expect": {"kept": kept},
        })

    # 相对 URL 与空 URL
    cases.append({
        "case_id": "cx-url-rel",
        "kind": "work_row",
        "course": course,
        "row": {"title": "相对路径作业", "status": "未交", "url": "/mooc-ans/mooc2/work/task?workId=777&amp;enc=a", "text": ""},
        "expect": {"kept": True, "url_starts": "https://mooc1.chaoxing.com/"},
    })
    cases.append({
        "case_id": "cx-url-empty",
        "kind": "work_row",
        "course": course,
        "row": {"title": "无链接作业", "status": "未交", "url": "", "text": ""},
        "expect": {"kept": True, "url_kind": "course"},
    })

    # 4) 网课章节卡片与构建（6 条）
    card_cases = [
        ("video_todo", 'var mArg = {"attachments":[{"type":"video","job":true,"jobid":"1","property":{"name":"1.1 导论.mp4"}}]};', 1, "video", "todo"),
        ("video_done", 'var mArg = {"attachments":[{"type":"video","isPassed":true,"jobid":"2","property":{"name":"1.2 进阶.mp4"}}]};', 1, "video", "done"),
        ("quiz_todo", 'var mArg = {"attachments":[{"type":"workid","job":true,"jobid":"3","property":{"title":"第一章测验"}}]};', 1, "quiz", "todo"),
        ("doc_only_ignored", 'var mArg = {"attachments":[{"type":"document","property":{"name":"课件.pdf"}},{"type":"image","property":{"name":"图1.png"}}]};', 0, None, None),
        ("malformed_marg", 'var mArg = {broken json;', 0, None, None),
        ("non_numeric_chapter_no", None, 1, "video", "todo"),
    ]
    for i, (tag, html_s, exp_len, exp_kind, exp_st) in enumerate(card_cases, 1):
        cases.append({
            "case_id": f"cx-card-{i:02d}",
            "kind": "online_card" if html_s is not None else "online_build_non_numeric",
            "tag": tag,
            "html": html_s,
            "course": course,
            "expect": {"len": exp_len, "kind": exp_kind, "status": exp_st},
        })

    return cases


def generate_yiban_cases() -> list[dict[str, Any]]:
    """易班优课解析矩阵（30 条）：作业列表/详情提交状态/考试列表/日期边界/相对链接。"""
    cases: list[dict[str, Any]] = []

    # 1) 作业详情提交状态（12 条）
    detail_specs = [
        ("resubmit_btn", '<input class="submit-hw" value="重新提交"><p>截止时间：2026.12.20 23:59</p>', "done", "2026-12-20T23:59:00"),
        ("modify_btn", '<input value="修改提交" class="submit-hw">', "done", None),
        ("resubmit_again", '<input class="submit-hw" value="再次提交">', "done", None),
        ("textarea_filled", '<textarea name="content">&lt;p&gt;已写好的心理成长报告正文&lt;/p&gt;</textarea>', "done", None),
        ("textarea_wygiwys_filled", '<textarea class="wygiwys">正文内容</textarea>', "done", None),
        ("textarea_empty", '<textarea name="content"></textarea>', "todo", None),
        ("textarea_html_only_blank", '<textarea name="content">&lt;p&gt;&lt;br&gt;&lt;/p&gt;</textarea>', "todo", None),
        ("no_work_class", '<div class="correcting no-work">截止时间：2026.12.18 18:00</div>', "todo", "2026-12-18T18:00:00"),
        ("submit_btn_only", '<input class="submit-hw" value="提交作业">', "todo", None),
        ("unsubmitted_text", '<div>状态：未提交</div>', "todo", None),
        ("invalid_date_in_detail", '<div class="no-work">截止时间：2026.02.30 23:59</div>', "todo", None),
        ("empty_or_none_html", None, "unknown", None),
    ]
    for i, (tag, html_s, exp_st, exp_due) in enumerate(detail_specs, 1):
        cases.append({
            "case_id": f"yb-sub-{i:02d}",
            "kind": "submission",
            "tag": tag,
            "html": html_s,
            "expect": {"status": exp_st, "due_at": exp_due},
        })

    # 2) 作业列表 HTML 解析（8 条）
    hw_list_specs = [
        ("abs_href", '<li><p class="hw-title">心理成长报告</p><span class="status">【进行中】</span><p class="flow">截止时间：2026.12.25 23:59</p><a href="https://www.yooc.me/group/100/homework/11/detail">进入</a></li>', 1, "心理成长报告"),
        ("rel_href", '<li><p class="hw-title">相对路径报告</p><span class="status">【进行中】</span><p class="flow">截止时间：2026.12.26 12:00</p><a href="/group/100/homework/12/detail">进入</a></li>', 1, "相对路径报告"),
        ("no_href", '<li><p class="hw-title">无详情链接作业</p><p class="flow">无截止</p></li>', 1, "无详情链接作业"),
        ("html_entities", '<li><p class="hw-title">实验&amp;报告 &lt;一&gt;</p><p class="flow"></p></li>', 1, "实验&报告 <一>"),
        ("emoji_title", '<li><p class="hw-title">🎯社会调研报告</p><p class="flow"></p></li>', 1, "🎯社会调研报告"),
        ("empty_title_skip", '<li><p class="hw-title">   </p><p class="flow"></p></li>', 0, None),
        ("non_hw_li_skip", '<li><p class="other">导航栏项</p></li>', 0, None),
        ("invalid_due_in_list", '<li><p class="hw-title">非法日期作业</p><p class="flow">截止时间：2026.13.40 25:99</p><a href="/group/100/homework/13/detail">进入</a></li>', 1, "非法日期作业"),
    ]
    for i, (tag, html_s, exp_cnt, exp_title) in enumerate(hw_list_specs, 1):
        cases.append({
            "case_id": f"yb-hw-{i:02d}",
            "kind": "hw_list",
            "tag": tag,
            "html": html_s,
            "expect": {"count": exp_cnt, "title": exp_title},
        })

    # 3) 考试列表 HTML 解析 + start/end 区间（10 条）
    exam_specs = [
        ("ongoing", "501", "期末在线考试", "【进行中】", "2026.12.16 09:00 - 2026.12.16 23:59", "todo", "2026-12-16T09:00:00", "2026-12-16T23:59:00"),
        ("not_started", "502", "下周测试", "【未开始】", "2026.12.22 08:00 - 2026.12.22 10:00", "todo", "2026-12-22T08:00:00", "2026-12-22T10:00:00"),
        ("done", "503", "第一章测验", "【已完成】", "2026.11.01 00:00 - 2026.11.21 23:59", "done", "2026-11-01T00:00:00", "2026-11-21T23:59:00"),
        ("ended", "504", "已截止考试", "【已结束】", "2026.11.01 00:00 - 2026.11.10 23:59", "done", "2026-11-01T00:00:00", "2026-11-10T23:59:00"),
        ("expired_text", "505", "已过期测试", "【已过期】", "2026.11.01 00:00 - 2026.11.05 23:59", "done", "2026-11-01T00:00:00", "2026-11-05T23:59:00"),
        ("no_period", "506", "无时间段考试", "【进行中】", "", "todo", None, None),
        ("invalid_period_date", "507", "坏日期考试", "【进行中】", "2026.02.30 09:00 - 2026.02.31 11:00", "todo", None, None),
        ("html_entity_exam", "508", "A&amp;B 综合测试", "【未开始】", "2026.12.25 10:00 - 2026.12.25 12:00", "todo", "2026-12-25T10:00:00", "2026-12-25T12:00:00"),
        ("empty_title_exam", "509", "", "【进行中】", "2026.12.20 10:00 - 2026.12.20 12:00", None, None, None),
        ("extra_bgc_before_period", "510", "多行说明考试", "【进行中】", "2026.12.18 14:00 - 2026.12.18 16:00", "todo", "2026-12-18T14:00:00", "2026-12-18T16:00:00"),
    ]
    for i, (tag, eid, title, st_s, period, exp_st, exp_s, exp_e) in enumerate(exam_specs, 1):
        extra = '<p class="bgc">共 50 题</p>' if tag == "extra_bgc_before_period" else ""
        p_html = f'<p class="bgc">{period}</p>' if period else ""
        html_s = f'<li data-exam-id="{eid}"><p title="{title}">{title}</p><span class="status">{st_s}</span>{extra}{p_html}</li>'
        cases.append({
            "case_id": f"yb-ex-{i:02d}",
            "kind": "exam_list",
            "tag": tag,
            "html": html_s,
            "expect": {"status": exp_st, "start_at": exp_s, "due_at": exp_e},
        })

    return cases


def generate_yuketang_cases() -> list[dict[str, Any]]:
    """雨课堂解析矩阵（36 条）：logs/learn 活动、todo_list、upcoming_exam、online_course。"""
    cases: list[dict[str, Any]] = []

    # 1) logs/learn 各 actype 与状态/时间戳边界（18 条）
    log_specs = [
        ("exam_t3_todo", {"id": 1, "type": 3, "title": "期中试卷", "is_finished": False, "end_time": 1798000000000}, "exam", "todo"),
        ("exam_t5_done", {"id": 2, "type": 5, "title": "随堂测验卷", "is_finished": True}, "exam", "done"),
        ("exam_t20_unknown", {"id": 3, "type": 20, "title": "期末机考"}, "exam", "unknown"),
        ("hw_t4_real", {"id": 4, "type": 4, "title": "第一次大作业", "is_finished": False, "deadline": "2026-12-22 23:59:00"}, "homework", "todo"),
        ("hw_t4_quiz_filtered", {"id": 5, "type": 4, "title": "课堂练习", "is_finished": False}, None, None),
        ("hw_t6_lab_done", {"id": 6, "type": 6, "title": "实验报告二", "is_finished": True}, "homework", "done"),
        ("hw_t17_group", {"id": 7, "type": 17, "title": "分组调研报告", "is_finished": False}, "homework", "todo"),
        ("notice_t9_hw_title_read", {"id": 8, "type": 9, "title": "社会实践作业", "hasRead": True}, "notice", "done"),
        ("notice_t9_unread", {"id": 9, "type": 9, "title": "调课通知", "hasRead": False}, "notice", "todo"),
        ("notice_t9_unknown", {"id": 10, "type": 9, "title": "课程公告"}, "notice", "unknown"),
        ("course_t14_attended", {"id": 11, "type": 14, "title": "第3周授课", "attend_status": True}, "course", "done"),
        ("course_t14_absent", {"id": 12, "type": 14, "title": "第4周授课", "attend_status": False}, "course", "todo"),
        ("course_t15_ppt", {"id": 13, "type": 15, "title": "第一章课件", "is_finished": True}, "course", "done"),
        ("course_t15_exercise_not_hw", {"id": 14, "type": 15, "title": "第二章随堂练习", "is_finished": False}, "course", "todo"),
        ("course_t15_real_hw", {"id": 15, "type": 15, "title": "线上大作业", "is_finished": False}, "homework", "todo"),
        ("bad_ts_zero", {"id": 16, "type": 4, "title": "零时间戳作业", "is_finished": False, "end_time": 0, "create_time": "0"}, "homework", "todo"),
        ("bad_ts_str", {"id": 17, "type": 4, "title": "坏时间作业", "is_finished": False, "end_time": "not-a-date"}, "homework", "todo"),
        ("empty_title", {"id": 18, "type": 4, "title": "   "}, None, None),
    ]
    for i, (tag, act, exp_type, exp_st) in enumerate(log_specs, 1):
        cases.append({
            "case_id": f"ykt-log-{i:02d}",
            "kind": "log_activity",
            "tag": tag,
            "act": act,
            "expect": {"type": exp_type, "status": exp_st},
        })

    # 2) todo_list（6 条）
    todo_specs = [
        ("todo_exam", {"leaf_id": "10", "type": 5, "name": "期末考", "link_url": "https://www.yuketang.cn/exam/10"}, "exam", "notice"),
        ("todo_hw_detail", {"leaf_id": "11", "type": 4, "name": "第三章作业", "link_url": "https://www.yuketang.cn/hw/11"}, "homework", "detail"),
        ("todo_hw_unsafe_url", {"leaf_id": "12", "type": 6, "name": "实验报告", "link_url": "javascript:alert(1)"}, "homework", "course"),
        ("todo_hw_quiz_skip", {"leaf_id": "13", "type": 4, "name": "随堂测验"}, None, None),
        ("todo_notice_t9", {"leaf_id": "14", "type": 9, "name": "实践作业通知"}, "notice", "notice"),
        ("todo_course_ppt", {"leaf_id": "15", "type": 15, "name": "预习课件"}, "course", "course"),
    ]
    for i, (tag, item, exp_type, exp_uk) in enumerate(todo_specs, 1):
        cases.append({
            "case_id": f"ykt-todo-{i:02d}",
            "kind": "todo_item",
            "tag": tag,
            "item": item,
            "expect": {"type": exp_type, "url_kind": exp_uk},
        })

    # 3) parse_online_course（8 条）
    oc_specs = [
        ("ppt_only_filtered", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 1, "name": "PPT", "leaf_type": 8}]}]}, {}, None, None),
        ("empty_chapters", {"course_chapter": []}, {}, None, None),
        ("video_and_quiz_mixed", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 10, "name": "视频1", "leaf_type": 0}, {"id": 11, "name": "测验1", "leaf_type": 4}]}]}, {"leaf_schedules": {"10": 1, "11": 0}}, 2, "测验1"),
        ("all_done_kept", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 20, "name": "视频A", "leaf_type": 0}]}]}, {"leaf_schedules": {"20": 1}}, 1, None),
        ("nested_leaf_list", {"course_chapter": [{"name": "一", "section_leaf_list": [{"leaf_list": [{"id": 30, "name": "子视频", "leaf_type": 0}]}]}]}, {"leaf_schedules": {"30": {"s": 0}}}, 1, "子视频"),
        ("sched_dict_str_val", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 31, "name": "字符串进度视频", "leaf_type": 0}]}]}, {"leaf_schedules": {"31": {"s": "1"}}}, 1, None),
        ("is_finished_fallback", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 32, "name": "已完成测验", "leaf_type": 6, "is_finished": True}]}]}, {}, 1, None),
        ("unknown_status_kept", {"course_chapter": [{"name": "一", "section_leaf_list": [{"id": 33, "name": "未知视频", "leaf_type": 0}]}]}, {}, 1, "未知视频"),
    ]
    for i, (tag, ch_data, sc_data, exp_total, exp_next_title) in enumerate(oc_specs, 1):
        cases.append({
            "case_id": f"ykt-oc-{i:02d}",
            "kind": "online_course",
            "tag": tag,
            "chapter_data": ch_data,
            "schedule_data": sc_data,
            "expect": {"total": exp_total, "next_title": exp_next_title},
        })

    # 4) upcoming_exams（4 条）
    up_specs = [
        ("with_start_end", {"id": 901, "title": "高等数学随堂考", "course_name": "高数", "start_time": 1797400000000, "end_time": 1797407200000}, True, True),
        ("only_start", {"id": 902, "name": "线代测验", "classroom_name": "线代", "start_time": 1797400000000}, True, True),
        ("whitespace_title", {"id": 903, "title": "   ", "start_time": 1797400000000}, False, False),
        ("missing_id_and_times", {"exam_name": "无ID考试"}, True, False),
    ]
    for i, (tag, ex_row, exp_kept, exp_has_start) in enumerate(up_specs, 1):
        cases.append({
            "case_id": f"ykt-up-{i:02d}",
            "kind": "upcoming_exam",
            "tag": tag,
            "exam": ex_row,
            "expect": {"kept": exp_kept, "has_start": exp_has_start},
        })

    return cases


def generate_jw_cases() -> list[dict[str, Any]]:
    """正方教务解析矩阵（36 条）：课表、考试时间/已考完判定、成绩、校历。"""
    cases: list[dict[str, Any]] = []

    # 1) 考试时间格式解析（10 条）
    kssj_specs = [
        ("std_parens", "2027-01-12(08:30-10:30)", ("2027-01-12T08:30:00", "2027-01-12T10:30:00")),
        ("session_num", "2026-11-25 第1场(14:00-16:00)", ("2026-11-25T14:00:00", "2026-11-25T16:00:00")),
        ("space_dash", "2026-12-20 09:00-11:00", ("2026-12-20T09:00:00", "2026-12-20T11:00:00")),
        ("single_time", "2026-12-20 09:00", ("2026-12-20T09:00:00", None)),
        ("fullwidth_colon", "2027-01-12（08：30-10：30）", ("2027-01-12T08:30:00", "2027-01-12T10:30:00")),
        ("chinese_date", "2027年01月12日(08:30-10:30)", ("2027-01-12T08:30:00", "2027-01-12T10:30:00")),
        ("slash_tilde", "2027/1/5 13:30~15:30", ("2027-01-05T13:30:00", "2027-01-05T15:30:00")),
        ("unreleased", "未放开不可查", (None, None)),
        ("pending_hint", "暂未公布", (None, None)),
        ("invalid_cal_date", "2027-02-30(08:30-10:30)", (None, None)),
    ]
    for i, (tag, raw, exp) in enumerate(kssj_specs, 1):
        cases.append({"case_id": f"jw-kssj-{i:02d}", "kind": "exam_time", "tag": tag, "kssj": raw, "expect": exp})

    # 2) parse_exams 综合场景（8 条）
    exam_scenarios = [
        ("future_todo", {"ksmc": "期末考试", "kcmc": "高数A1", "kssj": "2027-01-12(08:30-10:30)", "sjbh": "S1"}, [], {}, "2026-12-16T11:00:00", "todo"),
        ("past_done", {"ksmc": "期中考试", "kcmc": "线代", "kssj": "2026-11-10(08:30-10:30)", "sjbh": "S2"}, [], {}, "2026-12-16T11:00:00", "done"),
        ("tz_aware_synced_at", {"ksmc": "期中考试", "kcmc": "离散数学", "kssj": "2026-11-10(08:30-10:30)", "sjbh": "S3"}, [], {}, "2026-12-16T11:00:00+08:00", "done"),
        ("unreleased_todo", {"ksmc": "期末考试", "kcmc": "马原", "kssj": "未放开不可查", "sjbh": "S4"}, [], {}, "2026-12-16T11:00:00", "todo"),
        ("graded_done", {"xnm": "2026", "xqm": "3", "kch": "62725", "ksmc": "期末考试", "kcmc": "计导", "kssj": "未放开不可查", "sjbh": "S5"}, [{"xnm": "2026", "xqm": "3", "kch": "62725", "kcmc": "计导", "cj": "70", "cjsfzf": "否"}], {}, "2026-12-16T11:00:00", "done"),
        ("void_grade_stays_todo", {"xnm": "2026", "xqm": "3", "kch": "62726", "ksmc": "期末考试", "kcmc": "计导2", "kssj": "未放开不可查", "sjbh": "S6"}, [{"xnm": "2026", "xqm": "3", "kch": "62726", "kcmc": "计导2", "cj": "70", "cjsfzf": "是"}], {}, "2026-12-16T11:00:00", "todo"),
        ("batch_all_ended_done", {"ksmc": "2026期中考试", "kcmc": "高数", "kssj": "未放开不可查", "sjbh": "S7"}, [], {"2026期中考试(下沙)": ["2026-11-25 第1场(14:00-16:00)"]}, "2026-12-16T11:00:00", "done"),
        ("batch_has_future_stays_todo", {"ksmc": "2026期末考试", "kcmc": "思修", "kssj": "未放开不可查", "sjbh": "S8"}, [], {"2026期末考试(下沙)": ["2026-12-01(14:00-16:00)", "2027-01-15(09:00-11:00)"]}, "2026-12-16T11:00:00", "todo"),
    ]
    for i, (tag, item, sc_items, batches, stamp, exp_st) in enumerate(exam_scenarios, 1):
        cases.append({
            "case_id": f"jw-ex-{i:02d}",
            "kind": "exam_parse",
            "tag": tag,
            "item": item,
            "score_items": sc_items,
            "batch_sessions": batches,
            "synced_at": stamp,
            "expect": {"status": exp_st},
        })

    # 3) 成绩解析（8 条）
    score_specs = [
        ("numeric_full", {"kcmc": "生涯规划", "cj": "89", "bfzcj": "89", "jd": "3.90", "xfjd": "3.90", "xf": "1.0", "cjsfzf": "否"}, True, "89"),
        ("grade_level_bfzcj", {"kcmc": "军事技能", "cj": "良好", "bfzcj": "85", "jd": "3.50", "xfjd": "7.00", "xf": "2.0", "cjsfzf": "否"}, True, "85"),
        ("grade_pass_no_bfzcj", {"kcmc": "劳育", "cj": "合格", "bfzcj": "", "jd": "", "xf": "1.0", "cjsfzf": "否"}, False, None),
        ("missing_gpa", {"kcmc": "选修课", "cj": "92", "xf": "1.5", "cjsfzf": "否"}, True, "92"),
        ("void_excluded", {"kcmc": "作废课", "cj": "95", "cjsfzf": "是"}, False, None),
        ("zero_excluded", {"kcmc": "缺考课", "cj": "0", "bfzcj": "0", "cjsfzf": "否"}, False, None),
        ("decimal_score", {"kcmc": "体育", "cj": "87.5", "jd": "3.75", "xf": "1.0", "cjsfzf": "否"}, True, "87.5"),
        ("missing_course_name", {"kcmc": " ", "cj": "88", "cjsfzf": "否"}, False, None),
    ]
    for i, (tag, row, exp_kept, exp_score) in enumerate(score_specs, 1):
        cases.append({"case_id": f"jw-sc-{i:02d}", "kind": "score", "tag": tag, "row": row, "expect": {"kept": exp_kept, "score": exp_score}})

    # 4) 课表 & 校历解析（10 条）
    tt_specs = [
        ("std_range", {"kcmc": "高等数学A1", "xqj": "1", "jcs": "3-5", "zcd": "3-18周", "xm": "林老师", "cdmc": "3-N301", "kch": "63712", "xf": "6.0"}, True),
        ("odd_weeks", {"kcmc": "物理实验", "xqj": "2", "jcor": "6-8", "zcd": "1-15周(单)", "xm": "张老师", "cdmc": "实验楼"}, True),
        ("multi_segment", {"kcmc": "体育基础", "xqj": "4", "jc": "6节", "zcd": "3-14周,18周", "xm": "王老师", "cdmc": "操场"}, True),
        ("bad_day", {"kcmc": "错星期", "xqj": "9", "jcs": "1-2", "zcd": "1-16周"}, False),
        ("bad_period_13", {"kcmc": "超节次", "xqj": "1", "jcs": "11-13", "zcd": "1-16周"}, False),
        ("bad_weeks", {"kcmc": "错周次", "xqj": "1", "jcs": "1-2", "zcd": "未知周"}, False),
    ]
    for i, (tag, row, exp_kept) in enumerate(tt_specs, 1):
        cases.append({"case_id": f"jw-tt-{i:02d}", "kind": "timetable", "tag": tag, "row": row, "expect": {"kept": exp_kept}})

    cal_specs = [
        ("valid_cal", {"code": 200, "data": {"startTime": "2026-09-14 00:00:00", "endTime": "2027-01-22 00:00:00", "weeksCount": 19, "year": "2026-2027", "semester": "1"}}, True),
        ("missing_start", {"code": 200, "data": {"weeksCount": 19}}, False),
        ("weeks_out_of_range", {"code": 200, "data": {"startTime": "2026-09-14", "weeksCount": 99}}, False),
        ("non_dict_payload", None, False),
    ]
    for i, (tag, payload, exp_ok) in enumerate(cal_specs, 1):
        cases.append({"case_id": f"jw-cal-{i:02d}", "kind": "calendar", "tag": tag, "payload": payload, "expect": {"ok": exp_ok}})

    return cases


def generate_mooc_cases() -> list[dict[str, Any]]:
    """中国大学 MOOC 解析矩阵（24 条）：章节/视频/测验/完成保留/异常字段/考试列表。"""
    cases: list[dict[str, Any]] = []

    dto_specs = [
        (
            "mixed_video_quiz",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "近代史", "chapters": [
                {"id": 10, "position": 1, "name": "第一讲", "lessons": [{"id": 100, "position": 1, "name": "1.1", "units": [
                    {"id": 1001, "lessonId": 100, "chapterId": 10, "position": 1, "name": "视频1", "contentType": 1, "viewStatus": 5},
                    {"id": 1002, "lessonId": 100, "chapterId": 10, "position": 2, "name": "课件.pdf", "contentType": 3},
                    {"id": 1003, "lessonId": 100, "chapterId": 10, "position": 3, "name": "视频2", "contentType": 1, "viewStatus": 0},
                ]}], "quizs": [{"id": 101, "contentId": 9001, "name": "第一讲测验", "viewStatus": 0, "test": {"usedTryCount": 0, "userScore": None}}]}
            ]}}},
            {"kept": True, "total": 3, "done": 1, "next_title": "视频2"},
        ),
        (
            "all_done_retained",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "已刷完课", "chapters": [
                {"id": 10, "position": 1, "name": "第一讲", "lessons": [{"id": 100, "position": 1, "name": "1.1", "units": [
                    {"id": 1001, "position": 1, "name": "视频1", "contentType": 1, "learnProgress": 100},
                ]}], "quizs": [{"id": 101, "name": "测验", "viewStatus": 5, "test": {"usedTryCount": 1, "userScore": 20.0}}]}
            ]}}},
            {"kept": True, "total": 2, "done": 2, "next_title": None},
        ),
        (
            "doc_discussion_only_filtered",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "纯资料", "chapters": [
                {"id": 10, "position": 1, "name": "资料", "lessons": [{"id": 100, "position": 1, "name": "1", "units": [
                    {"id": 1, "position": 1, "name": "doc", "contentType": 3},
                    {"id": 2, "position": 2, "name": "rich", "contentType": 4},
                    {"id": 3, "position": 3, "name": "forum", "contentType": 6},
                ]}]}
            ]}}},
            {"kept": False},
        ),
        (
            "non_numeric_position_and_id",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "非数字排序课", "chapters": [
                {"id": "ch-a", "position": "first", "name": "章A", "lessons": [{"id": "ls-1", "position": "one", "name": "节1", "units": [
                    {"id": "u-1", "position": "p1", "name": "视频A", "contentType": 1, "finished": False},
                ]}]}
            ]}}},
            {"kept": True, "total": 1, "done": 0, "next_title": "视频A"},
        ),
        (
            "out_of_order_chapters",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "乱序课", "chapters": [
                {"id": 20, "position": 2, "name": "第二章", "lessons": [{"id": 200, "position": 1, "name": "2.1", "units": [{"id": 2001, "position": 1, "name": "第二章视频", "contentType": 1, "viewStatus": 0}]}]},
                {"id": 10, "position": 1, "name": "第一章", "lessons": [{"id": 100, "position": 1, "name": "1.1", "units": [{"id": 1001, "position": 1, "name": "第一章视频", "contentType": 1, "viewStatus": 0}]}]},
            ]}}},
            {"kept": True, "total": 2, "done": 0, "next_title": "第一章视频"},
        ),
        ("empty_chapters_filtered", {"result": {"mocTermDto": {"id": 1488, "courseName": "空课", "chapters": []}}}, {"kept": False}),
        ("null_payload", None, {"kept": False}),
        (
            "in_lesson_quiz_unit",
            {"result": {"mocTermDto": {"id": 1488, "courseName": "随堂测验课", "chapters": [
                {"id": 10, "position": 1, "name": "一", "lessons": [{"id": 100, "position": 1, "name": "1.1", "units": [
                    {"id": 1005, "position": 1, "name": "随堂测验", "contentType": 5, "submitted": False},
                ]}]}
            ]}}},
            {"kept": True, "total": 1, "done": 0, "next_title": "随堂测验"},
        ),
    ]
    for i, (tag, payload, exp) in enumerate(dto_specs, 1):
        cases.append({"case_id": f"mooc-dto-{i:02d}", "kind": "term_dto", "tag": tag, "payload": payload, "expect": exp})

    # Quiz status variants (8)
    quiz_st_specs = [
        ("finished_true", {"finished": True}, "done"),
        ("submitted_true", {"submitted": True}, "done"),
        ("top_score", {"userScore": 15}, "done"),
        ("nested_score", {"test": {"userScore": 21.0}}, "done"),
        ("nested_used_try", {"test": {"usedTryCount": 1}}, "done"),
        ("view_status_5", {"viewStatus": 5}, "done"),
        ("view_status_0", {"viewStatus": 0}, "todo"),
        ("empty_unknown", {}, "unknown"),
    ]
    for i, (tag, q, exp_st) in enumerate(quiz_st_specs, 1):
        cases.append({"case_id": f"mooc-qst-{i:02d}", "kind": "quiz_status", "tag": tag, "quiz": q, "expect": exp_st})

    # Exam list variants (8)
    exam_list_specs = [
        ("list_done", {"result": [{"id": 1, "name": "期中考试", "finished": True, "startTime": 1794000000000, "deadline": 1794007200000}]}, 1, "done"),
        ("dict_list_todo", {"result": {"list": [{"id": 2, "name": "期末考试", "submitted": False, "deadline": 1799000000000}]}}, 1, "todo"),
        ("score_implies_done", {"result": [{"id": 3, "name": "补考", "userScore": 80}]}, 1, "done"),
        ("unknown_status", {"result": [{"id": 4, "name": "未公布状态考试"}]}, 1, "unknown"),
        ("blank_title_skipped", {"result": [{"id": 5, "name": "   "}]}, 0, None),
        ("null_result", {"result": None}, 0, None),
        ("empty_list", {"result": []}, 0, None),
        ("non_dict_row", {"result": ["bad", {"id": 6, "title": "备用字段考试", "finished": False}]}, 1, "todo"),
    ]
    for i, (tag, payload, exp_cnt, exp_st) in enumerate(exam_list_specs, 1):
        cases.append({"case_id": f"mooc-ex-{i:02d}", "kind": "exam_list", "tag": tag, "payload": payload, "expect": {"count": exp_cnt, "status": exp_st}})

    return cases


def generate_core_cases() -> list[dict[str, Any]]:
    """粘贴解析（core/paste.py）与课表解析（core/timetable.py）合成矩阵（34 条）。"""
    cases: list[dict[str, Any]] = []

    paste_specs = [
        ("cn_hw_dt", "《高等数学》第三章作业 12月20日 23:59 前提交", "homework", "高等数学", "2026-12-20T23:59:00", None),
        ("cn_exam_date_only", "《线性代数》期末考试 2027-01-12", "exam", "线性代数", None, "2027-01-12"),
        ("rel_tomorrow_dt", "课程：C程序设计，提交实验报告 明天 18:00 截止", "homework", "C程序设计", "2026-12-17T18:00:00", None),
        ("lab_without_submit_stays_notice", "课程：C程序设计，实验报告 明天 18:00 截止", "notice", "C程序设计", "2026-12-17T18:00:00", None),
        ("rel_today_date", "今天交《大学物理》实验报告", "notice", "大学物理", None, "2026-12-16"),
        ("rel_next_wed", "《离散数学》作业 下周三 20:00 前提交", "homework", "离散数学", "2026-12-23T20:00:00", None),
        ("iso_utc_z", "《编译原理》作业 2026-12-21T15:00:00Z 截止", "homework", "编译原理", "2026-12-21T23:00:00", None),
        ("iso_plus8", "《编译原理》考试 2026-12-21T09:00:00+08:00", "exam", "编译原理", "2026-12-21T09:00:00", None),
        ("no_date_notice", "下周五教务系统维护通知", "notice", None, None, "2026-12-25"),
        ("completely_no_date", "请同学们及时核对学分信息", "notice", None, None, None),
        ("publish_and_due_pick_due", "12月10日发布通知：《英语》作文请于12月22日 22:00前提交", "notice", "英语", "2026-12-22T22:00:00", None),
        ("invalid_date_feb30", "《高数》作业 2026-02-30 23:59 截止", "homework", "高数", None, None),
        ("emoji_and_multiline", "📢通知\n《操作系统》实验三作业\n截止：2026-12-28 23:59", "homework", "操作系统", "2026-12-28T23:59:00", None),
        ("whitespace_only", "   \n  ", "notice", None, None, None),
        ("fullwidth_colon_time", "《数据库》作业 12月19日 20：30 前提交", "homework", "数据库", "2026-12-19T20:30:00", None),
    ]
    for i, (tag, text, exp_type, exp_course, exp_due, exp_hint) in enumerate(paste_specs, 1):
        cases.append({
            "case_id": f"paste-{i:02d}",
            "kind": "paste",
            "tag": tag,
            "text": text,
            "expect": {"type": exp_type, "course": exp_course, "due_at": exp_due, "due_date_hint": exp_hint},
        })

    tt_text_specs = [
        ("single_line", "周一 高等数学 (1-2节)1-16周/场地:3-N301/教师:林老师", True, 1),
        ("odd_even", "周三 物理实验 (6-8节)1-15周(单)/教室:实验楼202/老师:张老师", True, 1),
        ("multi_seg", "周四 体育基础 (6节)3-14周,18周/场地:操场/教师:王老师", True, 1),
        ("sunday_tian", "周天 选修课 (10-11节)2-10周(双)/地点:1-101/任课教师:李老师", True, 1),
        ("grouped_by_day", "星期二\n线性代数 (3-4节)1-16周/场地:2-201/教师:赵老师\n大学英语 (6-7节)1-16周/场地:2-305/教师:周老师", True, 2),
        ("every_week_kw", "周五 形势与政策 (9-10节)每周/场地:大礼堂", True, 1),
        ("missing_day_err", "高等数学 (1-2节)1-16周", False, 0),
        ("missing_period_err", "周一 高等数学 1-16周", False, 0),
        ("two_periods_one_line_err", "周一 高数 (1-2节)1-16周 (3-4节)1-16周", False, 0),
        ("bad_week_range_err", "周一 高数 (1-2节)16-3周", False, 0),
        ("period_gt_12_err", "周一 高数 (12-14节)1-16周", False, 0),
        ("empty_text_err", "   ", False, 0),
    ]
    for i, (tag, text, exp_ok, exp_cnt) in enumerate(tt_text_specs, 1):
        cases.append({
            "case_id": f"tt-txt-{i:02d}",
            "kind": "tt_text",
            "tag": tag,
            "text": text,
            "expect": {"ok": exp_ok, "count": exp_cnt},
        })

    tt_json_specs = [
        ("alternates_ok", [{"day": 1, "start": 1, "end": 2, "name": "分周课", "weeks": "1-8周", "room": "A101", "teacher": "甲", "alternates": [{"weeks": "9-16周", "teacher": "乙"}]}], True, 2),
        ("numeric_credit_kch", [{"day": 2, "start": 3, "end": 4, "name": "高数", "weeks": "1-16周", "kch": 63712, "credit": 6.0}], True, 1),
        ("null_byte_rejected", [{"day": 1, "start": 1, "end": 2, "name": "坏\x00课", "weeks": "1-16周"}], False, 0),
        ("oversized_name_rejected", [{"day": 1, "start": 1, "end": 2, "name": "长" * 260, "weeks": "1-16周"}], False, 0),
        ("empty_list_rejected", [], False, 0),
        ("non_dict_alt_rejected", [{"day": 1, "start": 1, "end": 2, "name": "课", "weeks": "1-8周", "alternates": ["bad"]}], False, 0),
        ("nan_credit_rejected", [{"day": 1, "start": 1, "end": 2, "name": "课", "weeks": "1-8周", "credit": float("nan")}], False, 0),
        ("text_wrapper_ok", {"text": "高数 (1-2节)1-16周/场地:A101", "day": "周一"}, True, 1),
    ]
    for i, (tag, payload, exp_ok, exp_cnt) in enumerate(tt_json_specs, 1):
        cases.append({
            "case_id": f"tt-json-{i:02d}",
            "kind": "tt_json",
            "tag": tag,
            "payload": payload,
            "expect": {"ok": exp_ok, "count": exp_cnt},
        })

    return cases


def all_synthetic_cases() -> dict[str, list[dict[str, Any]]]:
    return {
        "tasks": generate_task_matrix(),
        "chaoxing": generate_chaoxing_cases(),
        "yiban": generate_yiban_cases(),
        "yuketang": generate_yuketang_cases(),
        "jw": generate_jw_cases(),
        "mooc": generate_mooc_cases(),
        "core": generate_core_cases(),
    }


def total_case_count() -> int:
    return sum(len(v) for v in all_synthetic_cases().values())
