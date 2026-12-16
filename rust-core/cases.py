"""Small isolated DB fixtures, including rows no longer accepted by Python writes."""
import gc
import json
import sqlite3
from contextlib import closing

from core.store import Store


def synthetic(directory):
    empty = directory / "empty.sqlite3"
    Store(empty)
    gc.collect()  # release Python Store's SQLite connections before Windows cleanup
    yield empty

    db = directory / "edge.sqlite3"
    Store(db)
    gc.collect()
    due = "2030-04-03T11:11:00"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO tasks(id,source,type,title,course,due_at) VALUES (?,?,?,?,?,?)",
            [
                ("change", "manual", "homework", "A", None, due),
                ("a", "chaoxing", "homework", "普通练习", "数学", due),
                ("b", "yuketang", "homework", "课堂测验报告", "数学", None),
                ("c", "yuketang", "homework", "课堂测验", "数学", due),
                ("d", "chaoxing", "homework", "普通练习", "数学", None),
                ("e", "chaoxing", "exam", "课堂测验", "数学", None),
                ("hidden", "manual", "homework", "X", None, None),
                ("deleted", "manual", "notice", "X", None, due),
                ("h", "mooc", "homework", "X", "隐藏", None),
                ("i", "mooc", "homework", "X", "删除", due),
            ],
        )
        conn.execute("INSERT INTO ignored(kind,ref) VALUES ('task','hidden'),('course','mooc|隐藏')")
        conn.execute("INSERT INTO deleted(kind,ref) VALUES ('task','deleted'),('course','mooc|删除')")
        conn.executemany(
            "INSERT INTO course_scores(source,course,score,attendance,class_avg,gpa) "
            "VALUES ('jw',?,?,?,?,?)",
            [
                (" 课程 ", " 88.50 ", " 90.00% ", "bad", "3.60"),
                ("课程B", "1e2", "bad", "0", "NaN"),
                ("课程C", "0", None, None, None),
                ("课程D", "-1", None, None, None),
                ("课程E", "9_9", None, None, None),
                ("课程F", "inf", None, None, None),
                (" ", "89", None, None, None),
            ],
        )
        ch = {"items": [{"kind": "video", "status": "done"}]}
        todo = {"kind": "quiz", "status": "todo", "section_no": 2, "section_title": " 单元 "}
        unknown = {"kind": "video", "status": "bad", "url": "  "}
        for i, (name, chapters) in enumerate([
            ("完成", [ch]),
            ("待定", [{"no": "bad", "items": [unknown]}]),
            ("待办", [{"no": "2", "items": [todo]}, {"no": 1, "items": [unknown]}]),
            ("无效", [{"items": [{"kind": "document"}]}]),
            ("隐藏", [ch]),
            ("删除", [ch]),
        ], 1):
            raw = {"course_id": i, "name": name, "chapters": chapters, "items_total": 15,
                   "items_done": 4 if name == "待办" else 20, "next": "stale", "chapter_count": 6}
            conn.execute("INSERT INTO online_courses VALUES ('mooc',?,?,?,?)",
                         (i, name, json.dumps(raw), f"2026-01-0{i}"))
        conn.execute("INSERT INTO online_courses VALUES ('mooc','bad','bad','{','2099-01-01')")
        conn.executemany(
            "INSERT INTO timetable(day,start,end,name,weeks,room,teacher,updated_at,source) "
            "VALUES (1,1,2,'数学',?,'A',?,'stamp',?)",
            [("第２至９周（单周），12周、5", "甲", "jw"), ("1~12周(双)", "乙", "jw"),
             ("15—18周", "丙", "jw"), ("每周", "甲", "manual")],
        )
        conn.execute("INSERT INTO meta VALUES ('calendar_start','2099-01-01','x'),"
                     "('calendar_end','','x'),('calendar_weeks','18','x')")
    yield db
