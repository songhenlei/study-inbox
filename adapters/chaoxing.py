"""学习通（超星）只读适配器：课程 → 作业列表。

依据 2026-12-14 实测抓包：
- 课程列表：GET https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1
- 课程页：  GET https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle?courseid=&clazzid=&vc=1&cpi=&ismooc2=1&v=2
            会跳转到 mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu?...&enc=...
- 作业列表：点击课程页「作业」后，iframe 指向
            https://mooc1.chaoxing.com/mooc2/work/list?courseId=&classId=&cpi=&ut=s&t=&stuenc=&enc=
- 作业项：  <li data="<详情深链>" aria-label="标题 ; 状态">，内含 p.overHidden2（标题）、p.status（状态）
- 详情深链：/mooc-ans/mooc2/work/task?...&workId=<id>&enc=<enc>  ← 可直接跳转

用法（本地调试）：
    python adapters/chaoxing.py --cookies <repo-external-tmp>\\cx-cookies.json --limit 3
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# Playwright 默认在 %TEMP% 下建 artifacts 目录；某些受限进程里会 EPERM。
# 统一放到仓库内的 .cache/（已 gitignore），保证从 API 进程里调用也能起来。
ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ.setdefault("TMP", str(CACHE / "tmp"))
os.environ.setdefault("TEMP", str(CACHE / "tmp"))

import requests
from playwright.sync_api import sync_playwright

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
)
COURSE_URL = (
    "https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle"
    "?courseid={cid}&clazzid={clz}&vc=1&cpi={cpi}&ismooc2=1&v=2"
)
COURSE_API = "https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1"

REMAIN = re.compile(r"剩余\s*(\d+)\s*小时\s*(\d+)\s*分")
STATUS_MAP = {"未交": "todo", "待批阅": "done", "已提交": "done", "已完成": "done"}


def list_courses(cookies: dict, cpi: str = "565065449") -> list[dict]:
    r = requests.get(COURSE_API, cookies=cookies, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    out = []
    for ch in r.json().get("channelList") or []:
        content = ch.get("content") or {}
        course = (content.get("course") or {}).get("data") or []
        if not course:
            continue
        co = course[0]
        out.append(
            {
                "name": co.get("name"),
                "courseid": co.get("id"),
                "clazzid": content.get("id"),
                "cpi": content.get("cpi") or cpi,
            }
        )
    return out


def _due_from_text(text: str, now: datetime | None = None) -> str | None:
    m = REMAIN.search(text)
    if not m:
        return None
    delta = timedelta(hours=int(m.group(1)), minutes=int(m.group(2)))
    return ((now or datetime.now()) + delta).replace(second=0, microsecond=0).isoformat()


def map_row(row: dict, course: dict, now: datetime | None = None) -> dict | None:
    """把列表里的一条 <li> 映射成 Task；解析不出标题就返回 None。"""
    title = (row.get("title") or "").strip()
    if not title:
        return None
    status_text = (row.get("status") or "").strip()
    work_id = ""
    m = re.search(r"workId=(\d+)", row.get("url") or "")
    if m:
        work_id = m.group(1)
    detail_url = (row.get("url") or "").replace("&amp;", "&")
    if detail_url:
        url, url_kind = detail_url, "detail"
    else:
        # 列表项没带深链时，退回课程页，按钮文案会显示“打开课程”
        url = COURSE_URL.format(
            cid=course["courseid"], clz=course["clazzid"], cpi=course["cpi"]
        )
        url_kind = "course"
    return {
        "source": "chaoxing",
        "native_id": f"{course['courseid']}:{work_id}" if work_id else None,
        "type": "homework",
        "title": title,
        "course": course["name"],
        "due_at": _due_from_text(row.get("text") or "", now=now),
        "status": STATUS_MAP.get(status_text, "unknown"),
        "url": url or None,
        "url_kind": url_kind,
        "source_state": "ok",
        "last_synced_at": (now or datetime.now()).replace(second=0, microsecond=0).isoformat(),
    }


def list_works(page, course: dict) -> list[dict]:
    url = COURSE_URL.format(cid=course["courseid"], clz=course["clazzid"], cpi=course["cpi"])
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)
    if "passport2.chaoxing.com/login" in page.url:
        raise RuntimeError("NEEDS_REAUTH")
    page.get_by_text("作业", exact=True).first.click(timeout=8000)
    page.wait_for_timeout(5000)

    frames = [f for f in page.frames if "/work/list" in f.url]
    if not frames:
        return []
    frame = frames[-1]
    rows = frame.eval_on_selector_all(
        "li[data]",
        """els => els.map(e => ({
            title: (e.querySelector('.overHidden2') || {}).innerText || '',
            status: (e.querySelector('.status') || {}).innerText || '',
            url: e.getAttribute('data') || (e.querySelector('a[href]') || {}).href || '',
            text: e.innerText || ''
        }))""",
    )
    items = []
    for row in rows:
        item = map_row(row, course)
        if item:
            items.append(item)
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--limit", type=int, default=99)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    cookies = json.loads(Path(args.cookies).read_text(encoding="utf-8"))
    jar = {c["name"]: c["value"] for c in cookies}
    courses = list_courses(jar)[: args.limit]
    print(f"courses={len(courses)}", file=sys.stderr)

    failed = 0
    all_items: list[dict] = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(CACHE / "browser-profile"),
            channel="msedge",
            headless=True,
            viewport={"width": 1440, "height": 900},
        )
        ctx.add_cookies(cookies)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for course in courses:
            try:
                items = list_works(page, course)
                print(f"{course['name']}: {len(items)}", file=sys.stderr)
                all_items.extend(items)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"{course['name']}: ERROR {exc}", file=sys.stderr)
        ctx.close()

    if courses and failed == len(courses):
        return 1
    payload = json.dumps(all_items, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"wrote {args.out} ({len(all_items)} items)", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
