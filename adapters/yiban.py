"""易班优课（yooc.me）只读适配器：课群 → 实践作业 + 习题测试。

登录：先登 yiban.cn，再走 `https://www.yooc.me/yiban_account/sso?access_token=...`。
实测 2026-12-14：课群 10759183 有 2 个作业、11 场考试。

结构（实测 DOM）：
- 作业: ul > li > .hw-title / .status【进行中】/ .flow 里 "截止时间：2026.12.18 23:59"
       详情链接 a[href*="/homework/"]
- 考试: li[data-exam-id] > .board-title p[title] / .status【已完成】
       .bgc 里 "2026.11.02 00:00 - 2026.11.23 19:01"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ.setdefault("TMP", str(CACHE / "tmp"))
os.environ.setdefault("TEMP", str(CACHE / "tmp"))

BASE = "https://www.yooc.me"
STATUS = {"进行中": "todo", "未开始": "todo", "已完成": "done", "已结束": "done"}
DUE = re.compile(r"截止时间：(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})")
PERIOD = re.compile(r"(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})\s*-\s*(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})")


def _iso(text: str) -> str | None:
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})", text.strip())
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups())
    return datetime(y, mo, d, h, mi).isoformat()


def list_groups(page) -> list[dict]:
    page.goto(f"{BASE}/dashboard/mygroup", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)
    if "/login" in page.url:
        raise RuntimeError("NEEDS_REAUTH")
    rows = page.eval_on_selector_all(
        "a[href*='/group/']",
        "els => els.map(e => [e.innerText.trim(), e.getAttribute('href')])",
    )
    seen, out = set(), []
    for text, href in rows:
        m = re.search(r"/group/(\d+)(?:/|$)", href or "")
        if not m:
            continue
        gid = m.group(1)
        if gid in seen:
            continue
        seen.add(gid)
        out.append({"id": gid, "name": text or f"课群{gid}"})
    return out


def parse_homeworks(page) -> list[dict]:
    rows = page.eval_on_selector_all(
        "ul li",
        """els => els.map(e => ({
            title: (e.querySelector('.hw-title') || {}).innerText || '',
            status: (e.querySelector('.status') || {}).innerText || '',
            flow: (e.querySelector('.flow') || {}).innerText || '',
            href: (e.querySelector('a[href*="/homework/"]') || {}).href || ''
        }))""",
    )
    return [r for r in rows if (r.get("title") or "").strip()]


def parse_exams(page) -> list[dict]:
    rows = page.eval_on_selector_all(
        "li[data-exam-id]",
        """els => els.map(e => ({
            id: e.getAttribute('data-exam-id') || '',
            title: ((e.querySelector('.board-title p[title]') || {}).innerText || '').trim(),
            status: (e.querySelector('.status') || {}).innerText || '',
            period: Array.from(e.querySelectorAll('.bgc')).map(x => x.innerText.trim()).find(t => t.includes(' - ')) || ''
        }))""",
    )
    return [r for r in rows if r.get("title")]


def _clean_status(raw: str) -> str:
    return (raw or "").replace("【", "").replace("】", "").strip()


def is_submitted(page, href: str) -> bool:
    """进作业详情页，编辑框里有没有正文 —— 有就是已提交（易班网页只有这一处能看出来）。"""
    if not href:
        return False
    page.goto(href, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    raw = page.eval_on_selector_all("textarea", "els => (els[0] && els[0].value) || ''")
    text = re.sub(r"<[^>]+>", "", raw).replace("\xa0", " ")
    return len(re.sub(r"\s+", "", text)) > 50


def sync(cookies: list[dict]) -> list[dict]:
    now = datetime.now().replace(second=0, microsecond=0).isoformat()
    items: list[dict] = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(CACHE / "profile-yiban"),
            channel="msedge",
            headless=True,
            viewport={"width": 1440, "height": 900},
        )
        ctx.add_cookies(cookies)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        for group in list_groups(page):
            gid, gname = group["id"], group["name"]
            page.goto(f"{BASE}/group/{gid}/homeworks", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            if gname.startswith("课群"):
                title = (page.title() or "").strip()
                if title:
                    head = re.split(r"\s+-\s+|\s*\|\s*", title)[0].strip() or gname
                    gname = head.removeprefix("课程 ").strip() or gname

            for row in parse_homeworks(page):
                m = DUE.search(row.get("flow") or "")
                detail = (row.get("href") or "").strip()
                wid = re.search(r"/homework/(\d+)", detail)
                done = is_submitted(page, detail)
                items.append({
                    "source": "yiban",
                    "native_id": f"hw:{gid}:{wid.group(1)}" if wid else None,
                    "type": "homework",
                    "title": row["title"].strip(),
                    "course": gname,
                    "due_at": _iso(f"{m.group(1)}.{m.group(2)}.{m.group(3)} {m.group(4)}:{m.group(5)}") if m else None,
                    # 列表页【进行中】只是活动状态；提交与否看详情页编辑框有没有正文
                    "status": "done" if done else "todo",
                    "url": detail or f"{BASE}/group/{gid}/homeworks",
                    "url_kind": "detail" if detail else "course",
                    "source_state": "ok",
                    "last_synced_at": now,
                })

            page.goto(f"{BASE}/group/{gid}/exams", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            for row in parse_exams(page):
                m = PERIOD.search(row.get("period") or "")
                items.append({
                    "source": "yiban",
                    "native_id": f"exam:{gid}:{row['id']}" if row.get("id") else None,
                    "type": "exam",
                    "title": row["title"],
                    "course": gname,
                    "due_at": _iso(m.group(2)) if m else None,
                    "status": STATUS.get(_clean_status(row.get("status")), "unknown"),
                    # 不直接开到试卷页：有些平台一打开就开始计时
                    "url": f"{BASE}/group/{gid}/exams",
                    "url_kind": "notice",
                    "source_state": "ok",
                    "last_synced_at": now,
                })
        ctx.close()
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies = json.loads(Path(args.cookies).read_text(encoding="utf-8"))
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
