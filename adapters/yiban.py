"""易班优课（yooc.me）只读适配器：课群 → 实践作业 + 习题测试。

2026-12-14 实测：页面是服务端渲染，**不需要浏览器**，用 cookies 直接 requests 即可。
- 课群列表：GET /dashboard/mygroup
- 作业：    GET /group/{gid}/homeworks
- 作业详情：GET /group/{gid}/homework/{hid}/detail（编辑框回填已提交正文 → 判断是否已交）
- 考试：    GET /group/{gid}/exams
实测 1 个课群约 1–2 秒。
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

BASE = "https://www.yooc.me"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
)
STATUS = {"进行中": "todo", "未开始": "todo", "已完成": "done", "已结束": "done", "已过期": "done"}
DUE = re.compile(r"截止时间：(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})")
PERIOD = re.compile(r"(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})\s*-\s*(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})")
TAGS = re.compile(r"<[^>]+>")


def _get(url: str, jar: dict) -> str | None:
    try:
        r = requests.get(
            url,
            cookies=jar,
            headers={"User-Agent": UA, "Referer": BASE + "/"},
            proxies={"http": "", "https": ""},
            timeout=15,
        )
        return r.text if r.status_code == 200 and "/login" not in r.url else None
    except requests.RequestException:
        return None


def _clean(text: str | None) -> str:
    return html_lib.unescape(TAGS.sub("", text or "")).strip()


def _iso(text: str) -> str | None:
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})", (text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups())
    try:
        return datetime(y, mo, d, h, mi).isoformat()
    except ValueError:
        return None


def list_groups(cookies: list[dict]) -> list[dict]:
    """课群列表走 XHR：GET /group/joined（HTML 里没有，别去解析 dashbord）。"""
    import time

    jar = {c["name"]: c["value"] for c in cookies}
    r = requests.get(
        f"{BASE}/group/joined?_={int(time.time() * 1000)}&page=1",
        cookies=jar,
        headers={"User-Agent": UA, "Referer": f"{BASE}/dashboard/mygroup"},
        proxies={"http": "", "https": ""},
        timeout=15,
    )
    if r.status_code != 200 or "/login" in r.url:
        raise RuntimeError("NEEDS_REAUTH")
    out: list[dict] = []
    for item in (r.json().get("items") or []):
        m = re.search(r"/group/(\d+)", item.get("url") or "")
        if not m:
            continue
        name = _clean(item.get("title") or "").removeprefix("课程 ").strip()
        out.append({"id": m.group(1), "name": name or f"课群{m.group(1)}"})
    return out


def _group_name(page: str, fallback: str) -> str:
    m = re.search(r"<title>\s*(.*?)\s*</title>", page, re.S)
    if not m:
        return fallback
    head = re.split(r"\s+-\s+|\s*\|\s*", _clean(m.group(1)))[0]
    return head.removeprefix("课程 ").strip() or fallback


def parse_homeworks(page: str) -> list[dict]:
    rows = []
    for block in re.findall(r"<li\b[^>]*>(.*?)</li>", page, re.S):
        if 'class="hw-title"' not in block:
            continue
        title = re.search(r'<p class="hw-title"[^>]*>(.*?)</p>', block, re.S)
        status = re.search(r'<span class="status"[^>]*>(.*?)</span>', block, re.S)
        flow = re.search(r'<p class="flow"[^>]*>(.*?)</p>', block, re.S)
        href = re.search(r'href="([^"]*/homework/\d+/detail)"', block)
        rows.append(
            {
                "title": _clean(title.group(1)) if title else "",
                "status": _clean(status.group(1)) if status else "",
                "flow": _clean(flow.group(1)) if flow else "",
                "href": href.group(1) if href else "",
            }
        )
    return [r for r in rows if r["title"]]


def parse_exams(page: str) -> list[dict]:
    rows = []
    for eid, block in re.findall(r'<li\b[^>]*data-exam-id="(\d+)"[^>]*>(.*?)</li>', page, re.S):
        title = re.search(r'<p title="([^"]*)"', block)
        status = re.search(r'<span class="status"[^>]*>(.*?)</span>', block, re.S)
        period = ""
        for m in re.finditer(r'<p class="bgc[^"]*"[^>]*>(.*?)</p>', block, re.S):
            text = _clean(m.group(1))
            if PERIOD.search(text):
                period = text
                break
        rows.append(
            {
                "id": eid,
                "title": _clean(title.group(1)) if title else "",
                "status": _clean(status.group(1)) if status else "",
                "period": period,
            }
        )
    return [r for r in rows if r["title"]]


def _clean_status(raw: str) -> str:
    return (raw or "").replace("【", "").replace("】", "").strip()


def _abs_url(href: str) -> str:
    text = (href or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        return text
    return BASE + (text if text.startswith("/") else "/" + text)


def parse_homework_submission(detail_html: str | None) -> tuple[str, str | None]:
    """从作业详情页 HTML 判定本人提交状态（done/todo/unknown），不保留任何正文内容。

    依据（2026-12-15 实测 yooc.me 服务端渲染 HTML）：
    1. 编辑表单出现 `value="重新提交"` / `修改提交` 按钮 → done；
    2. `<textarea name="content">`（或 `class="wygiwys"`）回填正文长度 > 0 → done；为空 → todo；
    3. 页面包含 `no-work` 或提交按钮 `value="提交"/"提交作业"` 或 `未提交` → todo；
    4. 页面缺失或无法识别（如测试 stub / 抓取失败）→ unknown。
    """
    if not detail_html:
        return "unknown", None

    due_match = DUE.search(detail_html)
    due_iso = (
        _iso(f"{due_match.group(1)}.{due_match.group(2)}.{due_match.group(3)} {due_match.group(4)}:{due_match.group(5)}")
        if due_match
        else None
    )

    if re.search(
        r'class="submit-hw"[^>]*value=["\'](?:重新提交|修改提交|再次提交)["\']'
        r'|value=["\'](?:重新提交|修改提交|再次提交)["\'][^>]*class="submit-hw"',
        detail_html,
        re.I,
    ):
        return "done", due_iso

    ta_match = re.search(
        r'<textarea\b[^>]*(?:name=["\']content["\']|class=["\'][^"\']*wygiwys[^"\']*["\'])[^>]*>(.*?)</textarea>',
        detail_html,
        re.S | re.I,
    )
    if ta_match:
        plain = _clean(html_lib.unescape(ta_match.group(1)))
        return ("done" if plain else "todo"), due_iso

    if (
        "no-work" in detail_html
        or re.search(
            r'class="submit-hw"[^>]*value=["\'](?:提交|提交作业)["\']'
            r'|value=["\'](?:提交|提交作业)["\'][^>]*class="submit-hw"',
            detail_html,
            re.I,
        )
        or "未提交" in detail_html
    ):
        return "todo", due_iso

    return "unknown", due_iso


def sync(cookies: list[dict]) -> list[dict]:
    jar = {c["name"]: c["value"] for c in cookies}
    groups = list_groups(cookies)
    now = datetime.now().replace(second=0, microsecond=0).isoformat()

    def load(group: dict) -> tuple[dict, str, str]:
        gid = group["id"]
        hw_page = _get(f"{BASE}/group/{gid}/homeworks", jar) or ""
        ex_page = _get(f"{BASE}/group/{gid}/exams", jar) or ""
        return group, hw_page, ex_page

    with ThreadPoolExecutor(max_workers=6) as pool:
        pages = list(pool.map(load, groups))

    parsed_groups = []
    detail_urls: list[str] = []
    for group, hw_page, ex_page in pages:
        hws = parse_homeworks(hw_page)
        parsed_groups.append((group, hw_page, ex_page, hws))
        for row in hws:
            full_url = _abs_url(row.get("href") or "")
            if full_url:
                detail_urls.append(full_url)

    # 并发抓取作业详情页，仅用于判定个人提交状态（通常仅 2–5 条，耗时 <1s）
    detail_by_url: dict[str, str | None] = {}
    if detail_urls:
        unique_urls = list(dict.fromkeys(detail_urls))
        with ThreadPoolExecutor(max_workers=min(6, len(unique_urls))) as pool:
            fetched = list(pool.map(lambda u: _get(u, jar), unique_urls))
        detail_by_url = dict(zip(unique_urls, fetched))

    items: list[dict] = []
    for group, hw_page, ex_page, homeworks in parsed_groups:
        gid = group["id"]
        gname = _group_name(hw_page or ex_page, group["name"])
        for row in homeworks:
            m = DUE.search(row["flow"])
            wid = re.search(r"/homework/(\d+)", row["href"])
            full_url = _abs_url(row.get("href") or "")
            sub_status, detail_due = parse_homework_submission(detail_by_url.get(full_url))
            list_due = (
                _iso(f"{m.group(1)}.{m.group(2)}.{m.group(3)} {m.group(4)}:{m.group(5)}")
                if m
                else None
            )
            items.append(
                {
                    "source": "yiban",
                    "native_id": f"hw:{gid}:{wid.group(1)}" if wid else None,
                    "type": "homework",
                    "title": row["title"],
                    "course": gname,
                    "due_at": list_due or detail_due,
                    "status": sub_status,
                    "url": full_url or f"{BASE}/group/{gid}/homeworks",
                    "url_kind": "detail" if full_url else "course",
                    "source_state": "ok",
                    "last_synced_at": now,
                }
            )
        for row in parse_exams(ex_page):
            m = PERIOD.search(row["period"])
            items.append(
                {
                    "source": "yiban",
                    "native_id": f"exam:{gid}:{row['id']}" if row["id"] else None,
                    "type": "exam",
                    "title": row["title"],
                    "course": gname,
                    "start_at": _iso(m.group(1)) if m else None,
                    "due_at": _iso(m.group(2)) if m else None,
                    "status": STATUS.get(_clean_status(row["status"]), "unknown"),
                    # 不直接开到试卷页：有些平台一打开就开始计时
                    "url": f"{BASE}/group/{gid}/exams",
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
