"""学习通（超星）只读适配器：课程 → 作业列表。

2026-12-14 实测：
- 课程列表：GET https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1
- 每门课的作业/章节 enc 在 stucoursemiddle 落地页的隐藏 input（workEnc / enc）里，
  纯 requests 即可读取；缺字段的旧版课程才回退 Playwright 单课。
"""
from __future__ import annotations

import argparse
import asyncio
import html as html_lib
import json
import os
import random
import re
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from requests.adapters import HTTPAdapter
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.store import is_chapter_quiz_or_exercise, pick_next_online_item

CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ["TMP"] = str(CACHE / "tmp")
os.environ["TEMP"] = str(CACHE / "tmp")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
)
COURSE_URL = (
    "https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle"
    "?courseid={cid}&clazzid={clz}&vc=1&cpi={cpi}&ismooc2=1&v=2"
)
STUDENTSTUDY_URL = (
    "https://mooc1.chaoxing.com/mycourse/studentstudy"
    "?chapterId={kid}&courseId={cid}&clazzid={clz}&cpi={cpi}&enc={enc}&mooc2=1&hidetype=0&fanyaVersion=0"
)
CARDS_URL = (
    "https://mooc1.chaoxing.com/knowledge/cards"
    "?clazzid={clz}&courseid={cid}&knowledgeid={kid}&num={num}&ut=s&cpi={cpi}&v=20160407-3&mooc2=1"
)
COURSE_API = "https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1"
ONLINE_BUDGET = 40
CARD_WORKERS = 8
# 单门课直连上限。成功路径不退避；只在确认失败后换连接再试。passport2 不占用这些次数。
COURSE_FETCH_ATTEMPTS = 4

REMAIN = re.compile(
    r"剩余\s*(?:(?P<d>\d+)\s*天\s*)?(?:(?P<h>\d+)\s*小时\s*)?(?:(?P<m>\d+)\s*分钟?)?"
)
STATUS_MAP = {
    "未交": "todo",
    "未提交": "todo",
    "打回": "todo",
    "已打回": "todo",
    "重做": "todo",
    "待批阅": "done",
    "已提交": "done",
    "已完成": "done",
    "已批阅": "done",
}
EXAM_STATUS_MAP = {
    **STATUS_MAP,
    "未开始": "todo",
    "待做": "todo",
    "已结束": "done",
    "已过期": "done",
}
EXAM_LIST_URL = "https://mooc1.chaoxing.com/exam-ans/mooc2/exam/exam-list"
EXAM_NOTES_URL = "https://mooc1.chaoxing.com/exam-ans/exam/test/examcode/examnotes"
EXAM_LOOK_URL = "https://mooc1.chaoxing.com/exam-ans/exam/test/look"
_EXAM_TIME = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?")

LI = re.compile(r'<li\b[^>]*\bdata="([^"]+)"[^>]*>(.*?)</li>', re.S)
TITLE = re.compile(r'<p class="overHidden2[^"]*"[^>]*>(.*?)</p>', re.S)
STAT = re.compile(r'<p class="status[^"]*"[^>]*>(.*?)</p>', re.S)
TAGS = re.compile(r"<[^>]+>")
MEDIA_EXT = re.compile(r"\.(?:mp4|mov|flv|avi|wmv|mkv|webm)$", re.I)


def _direct_session(jar: dict, *, referer: str | None = None) -> requests.Session:
    sess = requests.Session()
    # 学习通为国内直连域名，绕过本机海外代理可显著降低延迟并避免超时。
    sess.trust_env = False
    adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    sess.cookies.update(jar)
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    sess.headers.update(headers)
    return sess


def list_courses(cookies: dict, cpi: str = "565065449") -> list[dict]:
    sess = _direct_session(cookies)
    try:
        r = sess.get(COURSE_API, timeout=25)
    finally:
        sess.close()
    if "passport2.chaoxing.com" in (r.url or "") or r.status_code in (401, 403):
        raise RuntimeError("NEEDS_REAUTH")
    r.raise_for_status()
    try:
        payload = r.json()
    except ValueError as exc:
        raise RuntimeError("NEEDS_REAUTH") from exc
    if not isinstance(payload, dict) or payload.get("result") == 0:
        raise RuntimeError("NEEDS_REAUTH")
    out = []
    for ch in payload.get("channelList") or []:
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
    for m in REMAIN.finditer(text or ""):
        d, h, mi = m.group("d"), m.group("h"), m.group("m")
        if d is None and h is None and mi is None:
            continue
        delta = timedelta(days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0))
        return ((now or datetime.now()) + delta).replace(second=0, microsecond=0).isoformat()
    return None


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _exam_time_iso(text: str | None) -> str | None:
    match = _EXAM_TIME.search(text or "")
    if not match:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        return datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second or 0)
        ).isoformat(timespec="seconds")
    except ValueError:
        return None


def _submit_time_from_html(page_html: str | None) -> str | None:
    """从学习通已完成考试的 look 页提取「提交时间」（不能取页头的当前时间）。"""
    text = TAGS.sub(" ", html_lib.unescape(page_html or ""))
    text = re.sub(r"\s+", " ", text)
    match = re.search(
        r"提交时间[：:]\s*(\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)",
        text,
    )
    return _exam_time_iso(match.group(1)) if match else None


def _exam_list_url(course: dict, page_html: str) -> str | None:
    fields = _hidden_inputs(page_html or "")
    exam_enc = fields.get("examEnc") or ""
    cpi = fields.get("cpi") or str(course.get("cpi") or "")
    if not exam_enc or not cpi:
        return None
    return EXAM_LIST_URL + "?" + urlencode(
        {
            "courseid": course["courseid"],
            "clazzid": course["clazzid"],
            "cpi": cpi,
            "ut": "s",
            "enc": exam_enc,
        }
    )


def parse_exam_html(page_html: str, course: dict, now: datetime | None = None) -> list[dict]:
    """解析考试列表页；可作答的考试带考试须知直链，已完成的带成绩/解析页直链。"""
    now_dt = now or datetime.now()
    stamp = now_dt.replace(second=0, microsecond=0).isoformat()
    title_re = re.compile(r'<p[^>]*class="[^"]*overHidden2[^"]*"[^>]*>(.*?)</p>', re.S)
    status_re = re.compile(r'<p[^>]*class="[^"]*status[^"]*"[^>]*>(.*?)</p>', re.S)
    items: list[dict] = []
    for block in re.findall(r"<li\b[^>]*>(.*?)</li>", page_html or "", re.S):
        title_match = title_re.search(block) or re.search(r'title="([^"]+)"', block)
        if not title_match:
            continue
        title = html_lib.unescape(TAGS.sub("", title_match.group(1))).strip()
        if not title:
            continue
        status_match = status_re.search(block)
        status_text = (
            html_lib.unescape(TAGS.sub("", status_match.group(1))).strip()
            if status_match
            else ""
        )
        onclick_match = re.search(r'onclick="([^"]*)"', block)
        onclick = html_lib.unescape(onclick_match.group(1)) if onclick_match else ""
        go_match = re.search(r"goTest\(([^)]*)\)", onclick)
        answer_match = re.search(r"viewExamAnswer\(([^)]*)\)", onclick)
        if go_match:
            args = [part.strip().strip("'\"") for part in go_match.group(1).split(",")]
            if len(args) < 5:
                continue
            exam_id = args[1]
            url = EXAM_NOTES_URL + "?" + urlencode(
                {
                    "courseId": course["courseid"],
                    "classId": course["clazzid"],
                    "examId": exam_id,
                    "cpi": course.get("cpi") or "",
                }
            )
            due_at = _exam_time_iso(args[3])
            status = EXAM_STATUS_MAP.get(status_text, "todo")
        elif answer_match:
            args = [part.strip().strip("'\"") for part in answer_match.group(1).split(",")]
            if len(args) < 2:
                continue
            exam_id, answer_id = args[0], args[1]
            url = EXAM_LOOK_URL + "?" + urlencode(
                {
                    "courseId": course["courseid"],
                    "classId": course["clazzid"],
                    "examId": exam_id,
                    "examAnswerId": answer_id,
                    "cpi": course.get("cpi") or "",
                }
            )
            due_at = _due_from_text(TAGS.sub(" ", block), now=now_dt)
            status = EXAM_STATUS_MAP.get(status_text, "done")
        else:
            continue
        items.append(
            {
                "source": "chaoxing",
                "native_id": f"exam:{course['courseid']}:{exam_id}",
                "type": "exam",
                "title": title,
                "course": course["name"],
                "start_at": None,
                "due_at": due_at,
                "status": status,
                "url": url,
                "url_kind": "detail",
                "source_state": "ok",
                "last_synced_at": stamp,
            }
        )
    return items


def map_row(row: dict, course: dict, now: datetime | None = None) -> dict | None:
    """把一条列表项映射成 Task；解析不出标题或属于章节测验/无截止课堂练习时返回 None。"""
    title = html_lib.unescape((row.get("title") or "").strip())
    if not title:
        return None
    due_at = _due_from_text(row.get("text") or "", now=now)
    if is_chapter_quiz_or_exercise(title, due_at):
        return None
    status_text = html_lib.unescape((row.get("status") or "").strip())
    work_id = ""
    m = re.search(r"workId=(\d+)", row.get("url") or "")
    if m:
        work_id = m.group(1)
    detail_url = html_lib.unescape((row.get("url") or "").strip())
    if detail_url.startswith("/"):
        detail_url = "https://mooc1.chaoxing.com" + detail_url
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
        "due_at": due_at,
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


def build_studentstudy_url(
    course_id: int | str,
    clazz_id: int | str,
    knowledge_id: int | str,
    cpi: int | str,
    enc: str | None,
) -> str:
    if enc:
        return STUDENTSTUDY_URL.format(
            kid=knowledge_id, cid=course_id, clz=clazz_id, cpi=cpi, enc=enc
        )
    return COURSE_URL.format(cid=course_id, clz=clazz_id, cpi=cpi)


def parse_chapter_tree_html(page_html: str) -> dict:
    """解析 studentcourse iframe HTML，提取 enc、任务点汇总与章节-小节树。"""
    m_enc = re.search(
        r'<input[^>]*\bid="enc"[^>]*\bvalue="([^"]+)"|<input[^>]*\bvalue="([^"]+)"[^>]*\bid="enc"',
        page_html,
    )
    enc = html_lib.unescape(m_enc.group(1) or m_enc.group(2)) if m_enc else ""
    m_stat = re.search(r"已完成任务点[:：]\s*<[^>]*>(\d+)</[^>]*>\s*/\s*(\d+)", page_html)
    stat_done = int(m_stat.group(1)) if m_stat else 0
    stat_total = int(m_stat.group(2)) if m_stat else 0

    units = re.split(r'<div[^>]*class="[^"]*chapter_unit[^"]*"[^>]*>', page_html)[1:]
    chapters: list[dict] = []
    for u_no, unit in enumerate(units, 1):
        blocks = re.split(r'(?=<div[^>]*class="[^"]*chapter_item[^"]*")', unit)
        u_title = f"第 {u_no} 章"
        sections: list[dict] = []
        for block in blocks:
            head_tag = block[:400]
            if "chapter_item" not in head_tag:
                continue
            kid_m = re.search(r'\bid="cur(\d+)"', head_tag)
            if not kid_m:
                hm = re.search(r'class="[^"]*catalog_name[^"]*"[^>]*>([\s\S]*?)</div>', block)
                if hm:
                    cleaned = html_lib.unescape(TAGS.sub(" ", hm.group(1)))
                    cleaned = re.sub(r"\s+", " ", cleaned).strip()
                    if cleaned:
                        u_title = cleaned
                continue
            kid = kid_m.group(1)
            t_m = re.search(r'\btitle="([^"]*)"', head_tag)
            stitle = html_lib.unescape(t_m.group(1)).strip() if t_m else ""
            if not stitle:
                nm = re.search(r'class="[^"]*catalog_name[^"]*"[^>]*>([\s\S]*?)</div>', block)
                if nm:
                    stitle = re.sub(r"\s+", " ", html_lib.unescape(TAGS.sub(" ", nm.group(1)))).strip()
            sbar_m = re.search(r'class="catalog_sbar"[^>]*>([\s\S]*?)</span>', block)
            sbar = re.sub(r"\s+", " ", html_lib.unescape(TAGS.sub(" ", sbar_m.group(1)))).strip() if sbar_m else ""
            j_m = re.search(
                r'class="knowledgeJobCount"[^>]*value="(\d+)"|value="(\d+)"[^>]*class="knowledgeJobCount"',
                block,
            )
            todo_jobs = int(j_m.group(1) or j_m.group(2)) if j_m else 0
            is_done = "icon_yiwanc" in block
            sections.append(
                {
                    "knowledge_id": kid,
                    "section_no": sbar,
                    "title": stitle,
                    "todo_jobs": todo_jobs,
                    "is_done": is_done,
                }
            )
        chapters.append({"no": u_no, "title": u_title, "sections": sections})

    return {
        "enc": enc,
        "stat_done": stat_done,
        "stat_total": stat_total,
        "chapters": chapters,
    }


def _extract_m_arg(cards_html: str) -> dict | None:
    """从 knowledge/cards HTML 中安全提取 mArg JSON 对象。"""
    for m in re.finditer(r"\bmArg\s*=\s*", cards_html):
        start = m.end()
        while start < len(cards_html) and cards_html[start].isspace():
            start += 1
        if start >= len(cards_html) or cards_html[start] != "{":
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(cards_html, start)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


def parse_cards_m_arg(
    cards_html: str,
    *,
    section_done: bool = False,
    section_no: str = "",
    section_title: str = "",
    url: str | None = None,
) -> list[dict]:
    """解析 knowledge/cards 里的视频和章节测验任务点；忽略文档/图片等其它类型。"""
    data = _extract_m_arg(cards_html)
    if not data:
        return []
    attachments = data.get("attachments")
    if not isinstance(attachments, list):
        return []
    out: list[dict] = []
    for att in attachments:
        if not isinstance(att, dict):
            continue
        prop = att.get("property") if isinstance(att.get("property"), dict) else {}
        att_type = str(att.get("type") or "").strip().lower()
        mod = str(prop.get("module") or "").strip().lower()
        if att_type == "video" or mod == "insertvideo":
            kind = "video"
        elif att_type == "workid" or mod == "work":
            kind = "quiz"
        else:
            continue

        is_passed = att.get("isPassed")
        is_job = att.get("job")
        has_jobid = bool(att.get("jobid"))
        if is_passed is True:
            status = "done"
        elif is_job is True:
            status = "todo"
        elif section_done:
            status = "done"
        elif has_jobid and is_job is not True:
            status = "done"
        else:
            status = "unknown"

        raw_name = str(prop.get("name") or prop.get("title") or "").strip()
        raw_name = html_lib.unescape(raw_name)
        if kind == "video":
            raw_name = MEDIA_EXT.sub("", raw_name).strip()
        title = raw_name or section_title or ("视频" if kind == "video" else "章节测验")

        item = {
            "kind": kind,
            "title": title,
            "status": status,
            "url": url,
        }
        if section_no:
            item["section_no"] = section_no
        if section_title:
            item["section_title"] = section_title
        out.append(item)
    return out


QUIZ_TITLE_HINTS = ("测验", "测试", "自测", "习题", "练习", "考核", "小测", "作业", "考试")


def _guess_kind_from_title(title: str) -> str:
    return "quiz" if any(k in (title or "") for k in QUIZ_TITLE_HINTS) else "video"


def build_online_course(
    course: dict,
    enc: str,
    chapters: list[dict],
    *,
    chapter_count: int | None = None,
    stat_done: int | None = None,
    stat_total: int | None = None,
) -> dict | None:
    """汇总一门网课的视频/章节测验；若无任何视频或章节测验则返回 None。"""
    clean_chapters: list[dict] = []
    items_total = 0
    items_done = 0
    for idx, ch in enumerate(sorted(chapters, key=lambda c: _safe_int(c.get("no"), 0)), 1):
        items = [it for it in (ch.get("items") or []) if it.get("kind") in ("video", "quiz")]
        if not items:
            continue
        items_total += len(items)
        items_done += sum(1 for it in items if it.get("status") == "done")
        ch_no = _safe_int(ch.get("no"), idx)
        clean_chapters.append(
            {
                "no": ch_no,
                "title": str(ch.get("title") or "").strip() or f"第 {ch_no} 章",
                "items": items,
            }
        )
    if items_total == 0:
        return None
    if stat_total and stat_total > 0 and stat_done is not None and 0 <= stat_done <= stat_total:
        items_total = stat_total
        items_done = stat_done
    open_url = COURSE_URL.format(cid=course["courseid"], clz=course["clazzid"], cpi=course["cpi"])
    return {
        "source": "chaoxing",
        "course_id": str(course["courseid"]),
        "name": str(course["name"] or "").strip(),
        "clazz_id": str(course["clazzid"]),
        "enc": enc or None,
        "open_url": open_url,
        "chapter_count": max(int(chapter_count or 0), len(clean_chapters)),
        "items_total": items_total,
        "items_done": items_done,
        "next": pick_next_online_item(clean_chapters),
        "chapters": clean_chapters,
    }


def _hidden_inputs(page_html: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in re.finditer(r"<input\b([^>]*)>", page_html or "", re.I):
        attrs = match.group(1)
        id_m = re.search(r'\bid=["\']([^"\']+)["\']', attrs, re.I)
        name_m = re.search(r'\bname=["\']([^"\']+)["\']', attrs, re.I)
        val_m = re.search(r'\bvalue=["\']([^"\']*)["\']', attrs, re.I)
        if not val_m:
            continue
        value = html_lib.unescape(val_m.group(1))
        if id_m and id_m.group(1) not in found:
            found[id_m.group(1)] = value
        if name_m and name_m.group(1) not in found:
            found[name_m.group(1)] = value
    return found


def _course_urls_from_html(course: dict, page_html: str, final_url: str) -> dict | None:
    """从 stucoursemiddle 落地页拼 work/list 与 studentcourse。缺 enc 时返回 None。"""
    fields = _hidden_inputs(page_html)
    query = parse_qs(urlparse(final_url or "").query)
    enc = fields.get("enc") or (query.get("enc") or [""])[0]
    work_enc = fields.get("workEnc") or ""
    cpi = fields.get("cpi") or str(course.get("cpi") or "")
    if not enc or not work_enc or not cpi:
        return None
    referer = final_url
    work_url = "https://mooc1.chaoxing.com/mooc2/work/list?" + urlencode(
        {
            "courseId": course["courseid"],
            "classId": course["clazzid"],
            "cpi": cpi,
            "ut": "s",
            "enc": work_enc,
        }
    )
    chapter_url = "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?" + urlencode(
        {
            "courseid": course["courseid"],
            "clazzid": course["clazzid"],
            "cpi": cpi,
            "ut": "s",
            "enc": enc,
        }
    )
    return {"work_url": work_url, "chapter_url": chapter_url, "referer": referer}


def _pause_before_retry(attempt: int) -> None:
    """失败后的短退避。attempt 从 1 起算，成功路径不会进来。"""
    sleep(0.12 * attempt + random.random() * 0.08)


def _is_reauth_url(url: str) -> bool:
    return "passport2.chaoxing.com" in (url or "")


def _looks_like_login(text: str) -> bool:
    """登录壳，但最终地址不是 passport2。这种页重试，不当成掉线。"""
    body = text or ""
    low = body.lower()
    has_login = "用户登录" in body or "请先登录" in body or "请登录" in body or "passport" in low
    has_secret = "密码" in body or "password" in low
    return has_login and has_secret


def _looks_busy(text: str) -> bool:
    body = text or ""
    return any(word in body for word in ("操作过于频繁", "访问频繁", "系统繁忙", "请稍后再试", "访问受限"))


def _work_html_ok(text: str | None) -> bool:
    body = text or ""
    if not body.strip() or _looks_like_login(body) or _looks_busy(body):
        return False
    if "作业列表" in body or "overHidden2" in body:
        return True
    return "暂无" in body and "作业" in body


def _chapter_html_ok(text: str | None) -> bool:
    body = text or ""
    if not body.strip() or _looks_like_login(body) or _looks_busy(body):
        return False
    return "chapter_unit" in body or "chapter_head" in body or "暂无章节内容" in body


def _failed_course(*, needs_browser: bool = False) -> dict:
    entry = {
        "work_url": None,
        "work_html": None,
        "chapter_html": None,
        "reauth": False,
        "incomplete": True,
    }
    if needs_browser:
        entry["needs_browser"] = True
    return entry


def _reauth_course() -> dict:
    return {"work_url": None, "work_html": None, "chapter_html": None, "reauth": True}


def _http_course_entry(sess: requests.Session, course: dict) -> dict:
    """直连一门课。只有跳到 passport2 才是掉线；其余失败交给上层换连接重试。"""
    url = COURSE_URL.format(cid=course["courseid"], clz=course["clazzid"], cpi=course["cpi"])
    response = sess.get(url, timeout=20, allow_redirects=True)
    final_url = response.url or ""
    if _is_reauth_url(final_url):
        return _reauth_course()
    page = response.text or ""
    if response.status_code != 200 or _looks_like_login(page) or _looks_busy(page):
        return _failed_course()
    exam_url = _exam_list_url(course, page)
    built = _course_urls_from_html(course, page, final_url)
    if built is None:
        entry = _failed_course(needs_browser=True)
        entry["exam_url"] = exam_url
        return entry
    headers = {"Referer": built["referer"]}
    work = sess.get(built["work_url"], headers=headers, timeout=20, allow_redirects=True)
    chapter = sess.get(built["chapter_url"], headers=headers, timeout=20, allow_redirects=True)
    if _is_reauth_url(work.url or "") or _is_reauth_url(chapter.url or ""):
        return _reauth_course()
    work_html = work.text if work.status_code == 200 else ""
    chapter_html = chapter.text if chapter.status_code == 200 else ""
    if not _work_html_ok(work_html) or not _chapter_html_ok(chapter_html):
        entry = _failed_course()
        entry["exam_url"] = exam_url
        return entry
    return {
        "work_url": built["work_url"],
        "work_html": work_html,
        "chapter_html": chapter_html,
        "reauth": False,
        "exam_url": exam_url,
    }


def _collect_urls(cookies: list[dict], courses: list[dict], concurrency: int = 8) -> dict:
    """纯 HTTP 并发拿作业页和章节页。旧版课程缺 enc 时回退 Playwright，不静默丢课。"""
    jar = {c["name"]: c["value"] for c in cookies if isinstance(c, dict) and c.get("name")}
    tls = threading.local()
    opened: list[requests.Session] = []
    lock = threading.Lock()

    def session() -> requests.Session:
        sess = getattr(tls, "sess", None)
        if sess is None:
            sess = _direct_session(jar, referer="https://mooc2-ans.chaoxing.com/")
            tls.sess = sess
            with lock:
                opened.append(sess)
        return sess

    def reset_session() -> None:
        sess = getattr(tls, "sess", None)
        tls.sess = None
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass

    def one(pair: tuple[int, dict]) -> tuple[int, dict]:
        idx, course = pair
        last = _failed_course()
        missing_enc = 0
        other_fail = 0
        for attempt in range(COURSE_FETCH_ATTEMPTS):
            if attempt:
                _pause_before_retry(attempt)
                reset_session()
            try:
                last = _http_course_entry(session(), course)
            except requests.RequestException:
                other_fail += 1
                last = _failed_course()
                continue
            if last.get("reauth") or not last.get("incomplete"):
                return idx, last
            if last.get("needs_browser"):
                missing_enc += 1
            else:
                other_fail += 1
        # 四次都是「页面在，但没有 enc」才回退浏览器。夹杂网络错误或限流时不启动浏览器。
        if last.get("needs_browser") and other_fail == 0 and missing_enc >= COURSE_FETCH_ATTEMPTS:
            return idx, last
        if last.get("needs_browser"):
            last = dict(last)
            last["needs_browser"] = False
        return idx, last

    result: dict[int, dict] = {}
    if courses:
        workers = min(max(1, concurrency), len(courses))
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for idx, payload in pool.map(one, list(enumerate(courses))):
                    result[idx] = payload
        finally:
            for sess in opened:
                sess.close()

    if any(isinstance(v, dict) and v.get("reauth") for v in result.values()):
        return result

    need = [
        idx
        for idx, payload in result.items()
        if isinstance(payload, dict) and payload.get("needs_browser") and not payload.get("reauth")
    ]
    if need:
        browser = asyncio.run(
            _collect_urls_browser(cookies, [courses[idx] for idx in need], concurrency=min(4, len(need)))
        )
        for local_idx, idx in enumerate(need):
            entry = browser.get(local_idx) or {"work_url": None, "chapter_html": None, "reauth": False}
            if not isinstance(entry, dict):
                entry = {"work_url": None, "chapter_html": None, "reauth": False}
            else:
                entry = dict(entry)
            if entry.get("reauth"):
                result[idx] = entry
                continue
            if not entry.get("work_url") or not entry.get("chapter_html"):
                entry["incomplete"] = True
            old = result.get(idx)
            if isinstance(old, dict) and old.get("exam_url") and not entry.get("exam_url"):
                entry["exam_url"] = old["exam_url"]
            result[idx] = entry
    return result


async def _collect_urls_browser(cookies: list[dict], courses: list[dict], concurrency: int = 4) -> dict:
    """并发打开课程页，单次浏览同时采集章节树 HTML 与带 enc 的 work/list URL。"""
    result: dict[int, dict] = {}
    sem = asyncio.Semaphore(concurrency)

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel="msedge", headless=True, args=["--no-proxy-server"]
        )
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
                    if "passport2.chaoxing.com" in (page.url or ""):
                        result[idx] = {"work_url": None, "chapter_html": None, "reauth": True}
                        return

                    # 1) 课程页默认先展示「章节」iframe（studentcourse）；先抓它的 HTML
                    chapter_html: str | None = None
                    chap_frame = None
                    for _ in range(25):
                        frames = [f for f in page.frames if "studentcourse" in f.url]
                        if frames:
                            chap_frame = frames[-1]
                            break
                        await asyncio.sleep(0.2)
                    if chap_frame is not None:
                        for _ in range(15):
                            try:
                                html = await chap_frame.content()
                                if "chapter_head" in html or "chapter_unit" in html or "暂无章节内容" in html:
                                    chapter_html = html
                                    break
                            except Exception:
                                pass
                            await asyncio.sleep(0.2)
                        if chapter_html is None:
                            try:
                                chapter_html = await chap_frame.content()
                            except Exception:
                                chapter_html = None

                    # 2) 再点「作业」，拿带 enc 的 work/list iframe URL
                    work_url: str | None = None
                    try:
                        await page.get_by_text("作业", exact=True).first.click(timeout=8000)
                        for _ in range(40):
                            frames = [f for f in page.frames if "/work/list" in f.url]
                            if frames:
                                work_url = frames[-1].url
                                break
                            await asyncio.sleep(0.2)
                    except Exception:
                        work_url = None

                    if work_url or chapter_html:
                        result[idx] = {"work_url": work_url, "chapter_html": chapter_html, "reauth": False}
                except Exception:
                    return
                finally:
                    await page.close()

        await asyncio.gather(*(one(i, c) for i, c in enumerate(courses)))
        await browser.close()
    return result


def _probe_section_cards(
    sess: requests.Session,
    course: dict,
    enc: str,
    sec: dict,
    *,
    max_tabs: int = 2,
) -> list[dict]:
    """对单个小节请求 knowledge/cards，提取真实视频与章节测验任务点。"""
    kid = sec["knowledge_id"]
    study_url = build_studentstudy_url(
        course["courseid"], course["clazzid"], kid, course["cpi"], enc
    )
    found: list[dict] = []
    for num in range(max_tabs):
        cards_url = CARDS_URL.format(
            clz=course["clazzid"],
            cid=course["courseid"],
            kid=kid,
            num=num,
            cpi=course["cpi"],
        )
        html_text = ""
        for attempt in range(2):
            try:
                r = sess.get(cards_url, timeout=12)
                if r.status_code == 200 and "mArg" in r.text:
                    html_text = r.text
                    break
            except requests.RequestException:
                pass
        if not html_text:
            break
        parsed = parse_cards_m_arg(
            html_text,
            section_done=sec["is_done"],
            section_no=sec["section_no"],
            section_title=sec["title"],
            url=study_url,
        )
        found.extend(parsed)
        # num=0 已找到目标未完成项且只需一个 tab 时不再多打一次
        if num == 0 and sec["todo_jobs"] > 0 and any(it["status"] == "todo" for it in parsed):
            break
    return found


def _fetch_course_online(
    sess: requests.Session,
    course: dict,
    chapter_html: str,
    deadline: float,
) -> dict | None:
    """结合章节目录 HTML 与按需 knowledge/cards 探测构建网课结构，避免触发超星频控。

    策略：
    1. 仅处理有任务点（未完成或已完成）的课程；0/0 纯课件/无章节课程直接跳过。
    2. 对最靠前的未完成小节（或全部完成时的前 2 个小节）发少量 knowledge/cards 请求，
       精确确认该课确实包含视频/章节测验，并拿到 `next` 的真实类型（video/quiz）与名称。
    3. 其余活跃小节直接复用章节目录树与精确的 `已完成任务点: done/total`，
       整门同步仅需 1~3 次 cards 请求，不会触发超星 WAF 频控。
    """
    tree = parse_chapter_tree_html(chapter_html)
    enc = tree["enc"]
    stat_done = tree["stat_done"]
    stat_total = tree["stat_total"]
    raw_chapters = tree["chapters"]
    if not raw_chapters:
        return None

    # 过滤掉纯父级分组节点（例如 1.1 下有 1.1.1/1.1.2 且自身无未完成任务点）
    for ch in raw_chapters:
        secs = ch["sections"]
        sec_nos = [s["section_no"] for s in secs if s.get("section_no")]
        filtered_secs = []
        for s in secs:
            sno = s.get("section_no") or ""
            is_parent_folder = (
                bool(sno)
                and s["todo_jobs"] == 0
                and any(other.startswith(sno + ".") for other in sec_nos)
            )
            if not is_parent_folder:
                filtered_secs.append(s)
        ch["sections"] = filtered_secs

    active_sections: list[tuple[int, int, dict]] = []
    todo_sections: list[tuple[int, int, dict]] = []
    done_sections: list[tuple[int, int, dict]] = []
    for ch_idx, ch in enumerate(raw_chapters):
        for sec_idx, sec in enumerate(ch["sections"]):
            if sec["todo_jobs"] > 0:
                active_sections.append((ch_idx, sec_idx, sec))
                todo_sections.append((ch_idx, sec_idx, sec))
            elif sec["is_done"]:
                active_sections.append((ch_idx, sec_idx, sec))
                done_sections.append((ch_idx, sec_idx, sec))
    if not active_sections:
        return None

    probed: dict[tuple[int, int], list[dict]] = {}
    confirmed_media_or_quiz = False

    # 1) 优先探测最靠前的未完成小节（最多探 5 个，拿到第一个真实未完成视频/测验即止）
    for ch_idx, sec_idx, sec in todo_sections[:5]:
        if monotonic() >= deadline:
            break
        items = _probe_section_cards(sess, course, enc, sec, max_tabs=2)
        probed[(ch_idx, sec_idx)] = items
        if items:
            confirmed_media_or_quiz = True
            if any(it["status"] == "todo" for it in items):
                break

    # 2) 若全部已完成（或未完成小节未探出），再探前 2 个已完成小节确认确实含视频/测验
    if not confirmed_media_or_quiz:
        for ch_idx, sec_idx, sec in done_sections[:2]:
            if monotonic() >= deadline:
                break
            items = _probe_section_cards(sess, course, enc, sec, max_tabs=2)
            probed[(ch_idx, sec_idx)] = items
            if items:
                confirmed_media_or_quiz = True
                break

    if not confirmed_media_or_quiz:
        return None

    # 3) 组装完整章节与小节列表
    chapters_out: list[dict] = []
    for ch_idx, ch in enumerate(raw_chapters):
        ch_items: list[dict] = []
        for sec_idx, sec in enumerate(ch["sections"]):
            if sec["todo_jobs"] <= 0 and not sec["is_done"]:
                continue
            key = (ch_idx, sec_idx)
            if key in probed:
                ch_items.extend(probed[key])
                continue
            study_url = build_studentstudy_url(
                course["courseid"], course["clazzid"], sec["knowledge_id"], course["cpi"], enc
            )
            title = sec["title"] or sec["section_no"] or "任务点"
            entry = {
                "kind": _guess_kind_from_title(title),
                "title": title,
                "status": "todo" if sec["todo_jobs"] > 0 else "done",
                "url": study_url,
            }
            if sec["section_no"]:
                entry["section_no"] = sec["section_no"]
            if sec["title"]:
                entry["section_title"] = sec["title"]
            ch_items.append(entry)
        if ch_items:
            chapters_out.append({"no": ch["no"], "title": ch["title"], "items": ch_items})

    return build_online_course(
        course,
        enc,
        chapters_out,
        chapter_count=len(raw_chapters),
        stat_done=stat_done,
        stat_total=stat_total,
    )


def sync(cookies: list[dict]) -> dict:
    jar = {c["name"]: c["value"] for c in cookies}
    courses = list_courses(jar)
    collected_or_coro = _collect_urls(cookies, courses)
    if asyncio.iscoroutine(collected_or_coro):
        collected = asyncio.run(collected_or_coro)
    else:
        collected = collected_or_coro

    if any(isinstance(v, dict) and v.get("reauth") for v in collected.values()):
        raise RuntimeError("NEEDS_REAUTH")

    def _work_url(idx: int) -> str | None:
        entry = collected.get(idx)
        if isinstance(entry, str):
            return entry
        if isinstance(entry, dict):
            return entry.get("work_url")
        return None

    def _chapter_html(idx: int) -> str | None:
        entry = collected.get(idx)
        if isinstance(entry, dict):
            return entry.get("chapter_html")
        return None

    sess = _direct_session(jar, referer="https://mooc2-ans.chaoxing.com/")

    def fetch(idx: int) -> str | None:
        entry = collected.get(idx)
        if isinstance(entry, dict) and _work_html_ok(entry.get("work_html") if isinstance(entry.get("work_html"), str) else None):
            return entry["work_html"]
        url = _work_url(idx)
        if not url:
            return None
        for _ in range(2):
            try:
                r = sess.get(url, timeout=25)
                if r.status_code == 200 and _work_html_ok(r.text):
                    return r.text
            except requests.RequestException:
                pass
        return None

    now = datetime.now()
    items: list[dict] = []
    online_courses: list[dict] = []
    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            pages = list(pool.map(fetch, range(len(courses))))
        for course, page_html in zip(courses, pages):
            if not page_html:
                continue
            for row in parse_work_html(page_html):
                item = map_row(row, course, now=now)
                if item:
                    items.append(item)

        failed: list[str] = []
        for idx, course in enumerate(courses):
            if pages[idx] and _chapter_html_ok(_chapter_html(idx)):
                continue
            name = str(course.get("name") or "").strip() or f"course-{idx}"
            failed.append(name)
        if failed:
            return {
                "tasks": items,
                "online_courses": [],
                "online_courses_complete": False,
                "incomplete_courses": failed,
            }

        # 网课视频/章节测验抓取（按课程平分剩余预算，避免单门大课耗尽时间）
        sess.headers.update({"Referer": "https://mooc1.chaoxing.com/"})
        candidates = [
            (idx, c, _chapter_html(idx))
            for idx, c in enumerate(courses)
            if _chapter_html_ok(_chapter_html(idx))
        ]
        online_complete = bool(courses)
        global_deadline = monotonic() + ONLINE_BUDGET
        for pos, (idx, course, ch_html) in enumerate(candidates):
            remaining_courses = max(1, len(candidates) - pos)
            rem_time = global_deadline - monotonic()
            if rem_time <= 0:
                online_complete = False
                break
            course_deadline = min(global_deadline, monotonic() + max(8.0, rem_time / remaining_courses))
            oc = _fetch_course_online(sess, course, ch_html, course_deadline)
            if oc is None and monotonic() >= course_deadline:
                online_complete = False
            if oc is not None:
                online_courses.append(oc)

        def fetch_exams(idx: int) -> str | None:
            entry = collected.get(idx)
            url = entry.get("exam_url") if isinstance(entry, dict) else None
            if not url:
                return None
            for _ in range(2):
                try:
                    response = sess.get(url, timeout=20)
                    if response.status_code == 200 and "考试列表" in (response.text or ""):
                        return response.text
                except requests.RequestException:
                    pass
            return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            exam_pages = list(pool.map(fetch_exams, range(len(courses))))
        exam_items: list[dict] = []
        for course, exam_html in zip(courses, exam_pages):
            if exam_html:
                exam_items.extend(parse_exam_html(exam_html, course, now=now))

        # 已完成考试的列表页只有「已完成」没有结束时间。逐个抓 look 页的
        # 「提交时间」作为 due_at，供考试 7 天保留规则计算结束日期；取不到就保留原值。
        done_items = [
            item for item in exam_items
            if item.get("status") == "done" and "/exam/test/look" in str(item.get("url") or "")
        ]

        def fetch_submit_time(item: dict) -> str | None:
            try:
                response = sess.get(item["url"], timeout=20, allow_redirects=True)
                if response.status_code == 200 and not _is_reauth_url(response.url or ""):
                    return _submit_time_from_html(response.text or "")
            except requests.RequestException:
                pass
            return None

        if done_items:
            with ThreadPoolExecutor(max_workers=8) as pool:
                submit_times = list(pool.map(fetch_submit_time, done_items))
            for item, submit_time in zip(done_items, submit_times):
                if submit_time:
                    item["due_at"] = submit_time
        items.extend(exam_items)
    finally:
        sess.close()

    return {
        "tasks": items,
        "online_courses": online_courses,
        "online_courses_complete": online_complete,
        "incomplete_courses": [],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies_path = Path(args.cookies)
    if not cookies_path.is_file():
        print(f"NEEDS_REAUTH: cookie file missing ({cookies_path})", file=sys.stderr)
        return 2
    cookies = json.loads(cookies_path.read_text(encoding="utf-8"))
    try:
        data = sync(cookies)
    except RuntimeError as exc:
        if str(exc) == "NEEDS_REAUTH":
            print("NEEDS_REAUTH: chaoxing session expired", file=sys.stderr)
            return 2
        if str(exc) == "ALL_COURSES_FAILED":
            print("all courses failed", file=sys.stderr)
            return 1
        raise
    failed = [str(name) for name in (data.get("incomplete_courses") or []) if str(name).strip()]
    if failed:
        print("INCOMPLETE: " + "、".join(failed), file=sys.stderr)
        return 1
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        print(
            f"wrote {args.out} ({len(data['tasks'])} tasks, {len(data['online_courses'])} online courses)",
            file=sys.stderr,
        )
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
