"""雨课堂（yuketang.cn）只读适配器。

2026-12-14 实测：
- 登录：`python adapters/login.py --platform yuketang`（微信扫码）
- 课程列表：GET /v2/api/web/courses/list?identity=1
- 待考考试：GET /api/v3/classroom/on-lesson-upcoming-exam
- 当前账号在雨课堂上**没有课程**，所以作业/课件接口无法抓包确认；
  先只接「待考考试」，课程列表留作后续（有课程后再补作业接口）。

不写入、不提交、不代答。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import requests

BASE = "https://www.yuketang.cn"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/141.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": f"{BASE}/v2/web/index", "Accept": "application/json"}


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


def courses(jar: dict) -> list[dict]:
    # identity=1 是「我教的课」，学生的课在 identity=2
    data = _get(jar, "/v2/api/web/courses/list?identity=2") or {}
    return ((data.get("data") or {}).get("list")) or []


def upcoming_exams(jar: dict) -> list[dict]:
    data = _get(jar, "/api/v3/classroom/on-lesson-upcoming-exam") or {}
    return ((data.get("data") or {}).get("upcomingExam")) or []


def _get_c(jar: dict, path: str, cid: str, sku: str | None = None) -> dict | None:
    headers = dict(HEADERS)
    headers.update({"xtbz": "ykt", "xt-agent": "web", "uv-id": "2962", "university-id": "2962", "classroom-id": str(cid)})
    if sku:
        headers["sku-id"] = str(sku)
    try:
        r = requests.get(BASE + path, cookies=jar, headers=headers, timeout=25)
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def course_scores(jar: dict) -> list[dict]:
    """有实际计算成绩的课程：课程 -> sku -> score_detail + 班级统计。"""
    out: list[dict] = []
    for course in courses(jar):
        cid = str(course.get("classroom_id") or "")
        display = ((course.get("course") or {}).get("name")) or course.get("name") or ""
        if not cid or not display:
            continue
        sku_list = _get_c(
            jar,
            f"/c27/online_courseware/course/classroom/{cid}/0/sku_list/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
        ) or {}
        items = ((sku_list.get("data") or {}).get("data_list")) or []
        sku = next((str(x.get("sku_id")) for x in items if x.get("sku_id")), None)
        if not sku:
            continue
        detail = _get_c(
            jar,
            f"/c27/online_courseware/schedule/score_detail/single/{sku}/0/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
            sku,
        ) or {}
        final = (detail.get("data") or {}).get("user_final_score")
        if _num(final) is None or _num(final) <= 0:
            continue
        stat = _get_c(jar, f"/c27/online_courseware/schedule/score_statistic/{cid}/{sku}/", cid, sku) or {}
        stat_data = (stat.get("data") or {}).get("data") or {}
        out.append(
            {
                "course": display,
                "score": str(final),
                "max_score": str(stat_data.get("max_score")) if stat_data.get("max_score") is not None else None,
                "class_avg": str(stat_data.get("average_score")) if stat_data.get("average_score") is not None else None,
                "attendance": None,
            }
        )
    return out


def sync(cookies: list[dict]) -> dict:
    jar = {c["name"]: c["value"] for c in cookies}
    now = datetime.now().replace(second=0, microsecond=0).isoformat(timespec="minutes")
    items: list[dict] = []

    # 1) 我听的课（identity=2）。课程本身作为 type=course 落库，
    #    这样「课程」页能看到雨课堂的课；有活动时再补 homework/exam。
    for course in courses(jar):
        cid = course.get("classroom_id")
        name = course.get("name") or ""
        display = ((course.get("course") or {}).get("name")) or name
        if not cid or not name:
            continue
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
    try:
        scores = course_scores(jar)
    except Exception:
        scores = []
    return {"tasks": items, "scores": scores}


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
        print(f"wrote {args.out} ({len(items)} items)", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
