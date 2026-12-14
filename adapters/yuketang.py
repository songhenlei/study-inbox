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


def sync(cookies: list[dict]) -> list[dict]:
    jar = {c["name"]: c["value"] for c in cookies}
    now = datetime.now().replace(second=0, microsecond=0).isoformat(timespec="minutes")
    items: list[dict] = []

    # 1) 我听的课（identity=2）。课程本身作为 type=course 落库，
    #    这样「课程」页能看到雨课堂的课；有活动时再补 homework/exam。
    for course in courses(jar):
        cid = course.get("classroom_id")
        name = course.get("name") or ""
        if not cid or not name:
            continue
        items.append(
            {
                "source": "yuketang",
                "native_id": f"course:{cid}",
                "type": "course",
                "title": name,
                "course": name,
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
    return items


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
