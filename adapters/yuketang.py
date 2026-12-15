"""雨课堂（yuketang.cn）只读适配器。

- 登录：`python adapters/login.py --platform yuketang`（微信扫码）
- 学生课程：GET /v2/api/web/courses/list?identity=2
- 待考考试：GET /api/v3/classroom/on-lesson-upcoming-exam
- 成绩：按课堂查 sku_list、score_detail 和 score_statistic。

不写入、不提交、不代答。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from time import monotonic

import requests

BASE = "https://www.yuketang.cn"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/141.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": f"{BASE}/v2/web/index", "Accept": "application/json"}
SCORE_BUDGET = 120  # 给课程、考试和输出留出时间，避免多门课依次超时拖垮整个同步。


def _get(jar: dict, path: str) -> dict | None:
    try:
        r = requests.get(BASE + path, cookies=jar, headers=HEADERS, timeout=25)
        if r.status_code != 200:
            return None
        return r.json()
    except (requests.RequestException, ValueError):
        return None


def _iso(value) -> str | None:
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value).isoformat(timespec="minutes")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    return None


def _data(response) -> dict:
    data = response.get("data") if isinstance(response, dict) else None
    return data if isinstance(data, dict) else {}


def courses(jar: dict) -> list[dict] | None:
    # identity=1 是「我教的课」，学生的课在 identity=2
    rows = _data(_get(jar, "/v2/api/web/courses/list?identity=2")).get("list")
    return rows if isinstance(rows, list) else None


def upcoming_exams(jar: dict) -> list[dict]:
    rows = _data(_get(jar, "/api/v3/classroom/on-lesson-upcoming-exam")).get("upcomingExam")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _get_c(jar: dict, path: str, cid: str, sku: str | None = None) -> dict | None:
    headers = dict(HEADERS)
    headers.update({"xtbz": "ykt", "xt-agent": "web", "uv-id": "2962", "university-id": "2962", "classroom-id": str(cid)})
    if sku:
        headers["sku-id"] = str(sku)
    try:
        r = requests.get(BASE + path, cookies=jar, headers=headers, timeout=(3, 8))
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def _number_text(value) -> str | None:
    if type(value) not in (str, int, float):
        return None
    try:
        text = str(value).strip()
        return text if text.isascii() and "_" not in text and math.isfinite(float(text)) else None
    except ValueError:
        return None


def _identifier(value) -> str:
    text = str(value).strip() if type(value) in (str, int) and value else ""
    return text if text.isascii() and all(c.isalnum() or c in "-_" for c in text) else ""


def _classrooms(rows: list[dict] | None) -> dict[str, str]:
    names = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cid = _identifier(row.get("classroom_id"))
        course = row.get("course")
        display = course.get("name") if isinstance(course, dict) else None
        if not isinstance(display, str) or not display.strip():
            display = row.get("name")
        if cid and isinstance(display, str) and display.strip():
            names[cid] = display.strip()
    return names


def _collect_scores(jar: dict, classrooms: dict[str, str]) -> tuple[list[dict], bool]:
    """单门课失败时保留其他成绩，标明本次无法完整替换旧数据。"""
    out: list[dict] = []
    counts = Counter(classrooms.values())
    complete = True
    deadline = monotonic() + SCORE_BUDGET
    for cid, display in classrooms.items():
        if monotonic() >= deadline:
            complete = False
            break
        sku_list = _get_c(
            jar,
            f"/c27/online_courseware/course/classroom/{cid}/0/sku_list/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
        )
        items = _data(sku_list).get("data_list")
        if not isinstance(items, list):
            complete = False
            continue
        if not items:
            continue
        sku_ids = (_identifier(x.get("sku_id")) for x in items if isinstance(x, dict))
        sku = next(filter(None, sku_ids), None)
        if not sku:
            complete = False
            continue
        if monotonic() >= deadline:
            complete = False
            break
        detail = _get_c(
            jar,
            f"/c27/online_courseware/schedule/score_detail/single/{sku}/0/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
            sku,
        )
        final = _number_text(_data(detail).get("user_final_score"))
        if final is None:
            complete = False
            continue
        if float(final) <= 0:
            continue
        stat_data = {}
        if monotonic() < deadline:
            stat = _get_c(jar, f"/c27/online_courseware/schedule/score_statistic/{cid}/{sku}/", cid, sku)
            stat_data = _data(_data(stat))
        out.append(
            {
                "course": f"{display}（课堂 {cid}）" if counts[display] > 1 else display,
                "score": final,
                "max_score": _number_text(stat_data.get("max_score")),
                "class_avg": _number_text(stat_data.get("average_score")),
                "attendance": None,  # 这两个成绩接口没有已确认的考勤字段。
            }
        )
    return out, complete


def course_scores(jar: dict) -> list[dict]:
    """单独读取有正分的课程。同步时共用已取到的课程列表。"""
    return _collect_scores(jar, _classrooms(courses(jar)))[0]


def sync(cookies: list[dict]) -> dict:
    jar = {c["name"]: c["value"] for c in cookies}
    now = datetime.now().replace(second=0, microsecond=0).isoformat(timespec="minutes")
    items: list[dict] = []

    # 1) 我听的课（identity=2）。课程本身作为 type=course 落库，
    #    这样「课程」页能看到雨课堂的课；有活动时再补 homework/exam。
    rows = courses(jar)
    classrooms = _classrooms(rows)
    for cid, display in classrooms.items():
        items.append(
            {
                "source": "yuketang",
                "native_id": f"course:{cid}",
                "type": "course",
                "title": display,
                "course": display,
                "due_at": None,
                "status": "unknown",
                "url": f"{BASE}/v2/web/studentLog/{cid}?university_id=2962&platform_id=3",
                "url_kind": "course",
                "source_state": "ok",
                "last_synced_at": now,
            }
        )

    # 2) 待考考试
    for exam in upcoming_exams(jar):
        title = exam.get("title") or exam.get("name") or exam.get("exam_name")
        if not title:
            continue
        due = _iso(
            exam.get("end_time")
            or exam.get("exam_end_time")
            or exam.get("endTime")
            or exam.get("start_time")
        )
        items.append(
            {
                "source": "yuketang",
                "native_id": str(exam.get("id") or exam.get("exam_id") or exam.get("classroom_id") or ""),
                "type": "exam",
                "title": title,
                "course": exam.get("course_name") or exam.get("classroom_name") or "",
                "due_at": due,
                "status": "todo",
                "url": f"{BASE}/v2/web/index",
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": now,
            }
        )
    scores, complete = _collect_scores(jar, classrooms)
    result = {"tasks": items, "scores": scores}
    if not complete or rows is None or len(rows) != len(classrooms):
        result["scores_complete"] = False
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies = json.loads(Path(args.cookies).read_text(encoding="utf-8-sig"))
    items = sync(cookies)
    payload = json.dumps(items, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"wrote {args.out} ({len(items['tasks'])} tasks, {len(items['scores'])} scores)", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
