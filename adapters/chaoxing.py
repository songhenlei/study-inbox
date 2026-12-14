"""学习通（超星）只读适配器：课程 → 作业列表。

2026-12-14 实测：
- 课程列表：GET https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1
- 每门课的作业页需要一个会话级的 `enc`，**只能**从真实课程页拿（不能自己拼），
  所以这里用 Playwright 并发打开 12 门课，只为拿到 work/list 的完整 URL；
  HTML 再用 requests 并发抓取、解析。
- 实测 12 门课并发约 6 秒拿到全部 URL，抓取解析约 1 秒。
"""
from __future__ import annotations

import argparse
import asyncio
import html as html_lib
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import requests
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ.setdefault("TMP", str(CACHE / "tmp"))
os.environ.setdefault("TEMP", str(CACHE / "tmp"))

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

LI = re.compile(r'<li\b[^>]*\bdata="([^"]+)"[^>]*>(.*?)</li>', re.S)
TITLE = re.compile(r'<p class="overHidden2[^"]*"[^>]*>(.*?)</p>', re.S)
STAT = re.compile(r'<p class="status[^"]*"[^>]*>(.*?)</p>', re.S)
TAGS = re.compile(r"<[^>]+>")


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
    """把一条列表项映射成 Task；解析不出标题就返回 None。"""
    title = html_lib.unescape((row.get("title") or "").strip())
    if not title:
        return None
    status_text = html_lib.unescape((row.get("status") or "").strip())
    work_id = ""
    m = re.search(r"workId=(\d+)", row.get("url") or "")
    if m:
        work_id = m.group(1)
    detail_url = html_lib.unescape(row.get("url") or "")
    if detail_url:
        url, url_kind = detail_url, "detail"
    else:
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


def parse_work_html(page_html: str) -> list[dict]:
    rows = []
    for url, block in LI.findall(page_html):
        title = TITLE.search(block)
        status = STAT.search(block)
        text = TAGS.sub(" ", block)
        rows.append(
            {
                "url": url,
                "title": TAGS.sub("", title.group(1)) if title else "",
                "status": TAGS.sub("", status.group(1)) if status else "",
                "text": html_lib.unescape(text),
            }
        )
    return rows


async def _collect_urls(cookies: list[dict], courses: list[dict], concurrency: int = 12) -> dict:
    """并发打开课程页、点「作业」，拿到带 enc 的 work/list URL。"""
    result: dict[int, str] = {}
    sem = asyncio.Semaphore(concurrency)

    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="msedge", headless=True)
        ctx = await browser.new_context()
        await ctx.add_cookies(cookies)

        async def one(idx: int, course: dict) -> None:
            async with sem:
                page = await ctx.new_page()
                try:
                    await page.goto(
                        COURSE_URL.format(
                            cid=course["courseid"], clz=course["clazzid"], cpi=course["cpi"]
                        ),
                        wait_until="domcontentloaded",
                        timeout=45000,
                    )
                    await page.get_by_text("作业", exact=True).first.click(timeout=8000)
                    for _ in range(40):
                        frames = [f for f in page.frames if "/work/list" in f.url]
                        if frames:
                            result[idx] = frames[-1].url
                            return
                        await asyncio.sleep(0.2)
                except Exception:
                    return
                finally:
                    await page.close()

        await asyncio.gather(*(one(i, c) for i, c in enumerate(courses)))
        await browser.close()
    return result


def sync(cookies: list[dict]) -> list[dict]:
    jar = {c["name"]: c["value"] for c in cookies}
    courses = list_courses(jar)
    urls = asyncio.run(_collect_urls(cookies, courses))

    def fetch(idx: int) -> str | None:
        url = urls.get(idx)
        if not url:
            return None
        try:
            r = requests.get(
                url, cookies=jar, headers={"User-Agent": UA, "Referer": "https://mooc2-ans.chaoxing.com/"},
                timeout=25,
            )
            return r.text if r.status_code == 200 else None
        except requests.RequestException:
            return None

    now = datetime.now()
    items: list[dict] = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        pages = list(pool.map(fetch, range(len(courses))))
    if courses and all(p is None for p in pages):
        raise RuntimeError("ALL_COURSES_FAILED")
    for course, page_html in zip(courses, pages):
        if not page_html:
            continue
        for row in parse_work_html(page_html):
            item = map_row(row, course, now=now)
            if item:
                items.append(item)
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies = json.loads(Path(args.cookies).read_text(encoding="utf-8"))
    try:
        items = sync(cookies)
    except RuntimeError as exc:
        if str(exc) == "ALL_COURSES_FAILED":
            print("all courses failed", file=sys.stderr)
            return 1
        raise
    payload = json.dumps(items, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"wrote {args.out} ({len(items)} items)", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
