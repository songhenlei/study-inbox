"""中国大学 MOOC（icourse163.org）只读适配器。

- 登录：`python adapters/login.py --platform mooc`（App 扫码 / 微信扫码，cookie `STUDY_SESS` / `STUDY_INFO`）
- 课程发现：打开首页 https://www.icourse163.org/，从「我的课程」卡片提取 `course/<school>-<id>` 链接
- 章节/任务点：POST /web/j/courseBean.getLastLearnedMocTermDto.rpc?csrfKey=<csrf>
- 考试列表：POST /web/j/courseBean.getNewExamList.rpc?csrfKey=<csrf>

严格只读：不播放视频、不提交测验、不进入作答页、不修改任何平台数据。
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
from urllib.parse import parse_qs, urlparse

import requests
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.store import BEIJING_TZ, pick_next_online_item

CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ["TMP"] = str(CACHE / "tmp")
os.environ["TEMP"] = str(CACHE / "tmp")

BASE = "https://www.icourse163.org"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
)
AUTH_COOKIE_NAMES = ("STUDY_SESS", "STUDY_INFO", "P_INFO")
SLUG_RE = re.compile(r"/(?:course|learn)/([A-Za-z0-9_-]+-\d+)")


def _iso_ms(value) -> str | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    if ts > 1e11:
        ts /= 1000.0
    try:
        return datetime.fromtimestamp(ts, BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="minutes")
    except (OSError, OverflowError, ValueError):
        return None


def _direct_session(jar: dict[str, str]) -> requests.Session:
    sess = requests.Session()
    sess.trust_env = False
    sess.cookies.update(jar)
    sess.headers.update({"User-Agent": UA, "Referer": f"{BASE}/"})
    return sess


def _unit_status(unit: dict, kind: str) -> str:
    """从 icourse163 unit 字段判断完成状态；无明确字段返回 unknown，不编造。"""
    if unit.get("finished") is True or unit.get("isLearned") is True:
        return "done"
    view_status = unit.get("viewStatus")
    if isinstance(view_status, int):
        # 慕课常见约定：viewStatus==5 为已完成，0..4 为未看/进行中
        if view_status >= 5:
            return "done"
        if 0 <= view_status < 5:
            return "todo"
    learn_status = unit.get("learnStatus")
    if learn_status == 1:
        return "done"
    if learn_status == 0:
        return "todo"
    progress = unit.get("learnProgress")
    if isinstance(progress, (int, float)):
        if progress >= 100:
            return "done"
        if 0 <= progress < 100:
            return "todo"
    if kind == "quiz":
        if unit.get("submitted") is True or unit.get("userScore") is not None or unit.get("score") is not None:
            return "done"
        test_status = unit.get("testStatus")
        if test_status in (1, 2):
            return "done"
        if test_status == 0 or unit.get("submitted") is False:
            return "todo"
    if unit.get("finished") is False or unit.get("isLearned") is False:
        return "todo"
    return "unknown"


def _quiz_status(quiz: dict) -> str:
    if quiz.get("finished") is True or quiz.get("submitted") is True:
        return "done"
    if quiz.get("userScore") is not None or quiz.get("score") is not None:
        return "done"
    test_obj = quiz.get("test") if isinstance(quiz.get("test"), dict) else {}
    if test_obj.get("userScore") is not None or test_obj.get("score") is not None:
        return "done"
    used_try = test_obj.get("usedTryCount")
    if isinstance(used_try, int) and used_try > 0:
        return "done"
    view_status = quiz.get("viewStatus")
    if isinstance(view_status, int):
        if view_status >= 5:
            return "done"
        if 0 <= view_status < 5:
            return "todo"
    ts = quiz.get("testStatus")
    if ts in (1, 2):
        return "done"
    if ts == 0 or quiz.get("finished") is False or quiz.get("submitted") is False:
        return "todo"
    if isinstance(used_try, int) and used_try == 0:
        return "todo"
    return "unknown"


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _learn_base_url(course_slug: str, term_id: str | int | None) -> str:
    if term_id:
        return f"{BASE}/learn/{course_slug}?tid={term_id}"
    return f"{BASE}/learn/{course_slug}"


def _mooc_content_url(
    course_slug: str,
    term_id: str | int | None,
    lesson_id: str | int | None,
    unit_id: str | int | None,
    chapter_id: str | int | None = None,
) -> str:
    """构造新版中国大学 MOOC 课时内容深链（实测可直达指定视频且不报「该课时数据不存在」）。"""
    if not lesson_id:
        return f"{_learn_base_url(course_slug, term_id)}#/learn/content"
    params: list[str] = []
    if term_id:
        params.append(f"tid={term_id}")
    if unit_id:
        params.append(f"unitId={unit_id}")
    if chapter_id:
        params.append(f"chapterId={chapter_id}")
    qs = f"?{'&'.join(params)}" if params else ""
    return f"{BASE}/mooc/learn/{course_slug}/content/{lesson_id}{qs}"


def _mooc_assessments_url(course_slug: str, term_id: str | int | None) -> str:
    """构造新版「测验与作业」安全列表页链接（不自动进入作答）。"""
    if term_id:
        return f"{BASE}/mooc/learn/{course_slug}/assessments?tid={term_id}"
    return f"{BASE}/mooc/learn/{course_slug}/assessments"


def _term_dto(payload: dict | None) -> dict:
    if not isinstance(payload, dict):
        return {}
    dto = payload.get("result", payload)
    if isinstance(dto, dict) and isinstance(dto.get("mocTermDto"), dict):
        dto = dto["mocTermDto"]
    return dto if isinstance(dto, dict) else {}


def parse_term_dto(
    course_slug: str,
    course_name: str,
    payload: dict | None,
    *,
    term_id: str | int | None = None,
) -> dict | None:
    """解析 courseBean.getLastLearnedMocTermDto.rpc 返回，产出标准网课结构。

    - 仅提取视频（contentType=1）与章节测验（contentType=5 或 chapter.quizs）
    - 文档（3）/ 富文本（4）/ 讨论（6）自动忽略
    - 无任何视频/测验的课程返回 None；全部完成的课程保留（next=None）
    """
    dto = _term_dto(payload)

    tid = term_id or dto.get("id") or dto.get("termId")
    name = (course_name or dto.get("courseName") or "").strip()
    if not name:
        return None
    base_learn = _learn_base_url(course_slug, tid)
    open_url = f"{base_learn}#/learn/content"
    assessments_url = _mooc_assessments_url(course_slug, tid)

    raw_chapters = dto.get("chapters")
    if not isinstance(raw_chapters, list) or not raw_chapters:
        return None

    sorted_chapters = sorted(
        (ch for ch in raw_chapters if isinstance(ch, dict)),
        key=lambda c: (_safe_int(c.get("position")), _safe_int(c.get("id"))),
    )

    chapters_out: list[dict] = []
    items_total = 0
    items_done = 0

    for ch_no, ch in enumerate(sorted_chapters, 1):
        ch_id = ch.get("id")
        ch_title = str(ch.get("name") or "").strip() or f"第 {ch_no} 章"
        ch_items: list[dict] = []

        # 1) 课时下的视频 / 随堂测验 unit
        lessons = sorted(
            (ls for ls in (ch.get("lessons") or []) if isinstance(ls, dict)),
            key=lambda l: (_safe_int(l.get("position")), _safe_int(l.get("id"))),
        )
        for lesson in lessons:
            lesson_id = lesson.get("id")
            lesson_name = str(lesson.get("name") or "").strip()
            units = sorted(
                (u for u in (lesson.get("units") or []) if isinstance(u, dict)),
                key=lambda u: (_safe_int(u.get("position")), _safe_int(u.get("id"))),
            )
            for unit in units:
                ctype = unit.get("contentType")
                if ctype == 1:
                    kind = "video"
                elif ctype == 5:
                    kind = "quiz"
                else:
                    continue
                unit_id = unit.get("id")
                eff_lesson_id = unit.get("lessonId") or lesson_id
                eff_chapter_id = unit.get("chapterId") or ch_id
                title = str(unit.get("name") or "").strip() or lesson_name or ("视频" if kind == "video" else "章节测验")
                status = _unit_status(unit, kind)
                if kind == "video" and eff_lesson_id and unit_id:
                    url = _mooc_content_url(course_slug, tid, eff_lesson_id, unit_id, eff_chapter_id)
                else:
                    url = assessments_url
                item = {"kind": kind, "title": title, "status": status, "url": url}
                if lesson_name and lesson_name != title:
                    item["section_title"] = lesson_name
                ch_items.append(item)
                items_total += 1
                if status == "done":
                    items_done += 1

        # 2) 章节级单元测验（quizs）
        for quiz in ch.get("quizs") or []:
            if not isinstance(quiz, dict):
                continue
            q_title = str(quiz.get("name") or "").strip() or f"{ch_title} 测验"
            status = _quiz_status(quiz)
            ch_items.append({"kind": "quiz", "title": q_title, "status": status, "url": assessments_url})
            items_total += 1
            if status == "done":
                items_done += 1

        if ch_items:
            chapters_out.append({"no": ch_no, "title": ch_title, "items": ch_items})

    if items_total == 0:
        return None

    return {
        "source": "mooc",
        "course_id": str(course_slug),
        "name": name,
        "clazz_id": str(tid) if tid else None,
        "enc": None,
        "open_url": open_url,
        "chapter_count": max(len(sorted_chapters), len(chapters_out)),
        "items_total": items_total,
        "items_done": items_done,
        "next": pick_next_online_item(chapters_out),
        "chapters": chapters_out,
    }


def parse_exam_list(
    course_slug: str,
    course_name: str,
    term_id: str | int | None,
    payload: dict | None,
    now_iso: str,
) -> list[dict]:
    """解析 courseBean.getNewExamList.rpc，考试仅给列表页链接（url_kind=notice）。"""
    if not isinstance(payload, dict):
        return []
    result = payload.get("result")
    rows = result if isinstance(result, list) else (result.get("list") if isinstance(result, dict) else [])
    if not isinstance(rows, list):
        return []
    exam_url = f"{_learn_base_url(course_slug, term_id)}#/learn/examlist"
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("name") or row.get("title") or "").strip()
        if not title:
            continue
        eid = row.get("id") or row.get("examId") or title
        due_at = _iso_ms(row.get("deadline") or row.get("endTime"))
        start_at = _iso_ms(row.get("startTime") or row.get("releaseTime"))
        if row.get("finished") is True or row.get("submitted") is True or row.get("userScore") is not None:
            status = "done"
        elif row.get("finished") is False or row.get("submitted") is False:
            status = "todo"
        else:
            status = "unknown"
        out.append(
            {
                "source": "mooc",
                "native_id": f"exam:{course_slug}:{eid}",
                "type": "exam",
                "title": title,
                "course": course_name,
                "start_at": start_at,
                "due_at": due_at,
                "status": status,
                "url": exam_url,
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": now_iso,
            }
        )
    return out


def extract_home_courses(links: list[dict]) -> list[dict]:
    """从首页「我的课程」链接提取去重后的 (slug, name, tid)。"""
    seen: set[str] = set()
    out: list[dict] = []
    for item in links or []:
        if not isinstance(item, dict):
            continue
        href = str(item.get("href") or "").strip()
        m = SLUG_RE.search(href)
        if not m:
            continue
        slug = m.group(1)
        if slug in seen:
            continue
        seen.add(slug)
        qs = parse_qs(urlparse(href).query)
        tid = qs.get("tid", [None])[0]
        name = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        out.append({"slug": slug, "name": name, "tid": tid})
    return out


def _has_auth_cookie(cookies: list[dict]) -> bool:
    names = {c.get("name") for c in cookies if isinstance(c, dict)}
    return bool(set(AUTH_COOKIE_NAMES) & names)


def _collect_live(cookies: list[dict]) -> dict:
    """用 Playwright 注入 cookie 打开首页与学习页，只读采集章节进度与考试。"""
    if not _has_auth_cookie(cookies):
        raise RuntimeError("NEEDS_REAUTH")

    jar = {c["name"]: c["value"] for c in cookies if isinstance(c, dict) and c.get("name")}
    now_iso = datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="minutes")
    csrf_key = jar.get("NTESSTUDYSI", "")
    online_courses: list[dict] = []
    tasks: list[dict] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server"])
        ctx = browser.new_context()
        ctx.add_cookies(cookies)
        page = ctx.new_page()

        rpc_hits: list[tuple[str, dict]] = []
        user_info_seen: list[object] = []

        def on_resp(resp):
            nonlocal csrf_key
            u = resp.url
            if "csrfKey=" in u:
                qs = parse_qs(urlparse(u).query)
                if qs.get("csrfKey"):
                    csrf_key = qs["csrfKey"][0]
            if any(
                k in u
                for k in (
                    "courseBean.getLastLearnedMocTermDto.rpc",
                    "courseBean.getNewExamList.rpc",
                    "mocMemberFollowBean.userInfo.rpc",
                )
            ):
                try:
                    data = resp.json()
                except Exception:
                    return
                if "mocMemberFollowBean.userInfo.rpc" in u:
                    user_info_seen.append(data.get("result") if isinstance(data, dict) else None)
                else:
                    rpc_hits.append((u, data))

        page.on("response", on_resp)
        try:
            # 1) 打开首页核验登录态 + 抓取「我的课程」卡片
            page.goto(f"{BASE}/", wait_until="networkidle", timeout=30000)
            page.wait_for_timeout(1500)
            home_state = page.evaluate(
                """() => {
                    const txt = (document.body?.innerText || '').replace(/\\s+/g, ' ');
                    const hasLoginBtn = txt.includes('登录 | 注册') || txt.includes('登录/注册');
                    // 优先在「我的课程」区块附近取链接
                    const myLinks = [];
                    const containers = Array.from(document.querySelectorAll('div, section'))
                        .filter(el => {
                            const t = (el.innerText || '');
                            return t.includes('我的课程') && t.length < 2000;
                        });
                    const scopes = containers.length ? containers : [document];
                    for (const sc of scopes) {
                        for (const a of sc.querySelectorAll('a[href*="/course/"], a[href*="/learn/"]')) {
                            myLinks.push({
                                text: (a.innerText || a.title || '').replace(/\\s+/g, ' ').trim().slice(0, 120),
                                href: a.href,
                            });
                        }
                    }
                    return { hasLoginBtn, myLinks: myLinks.slice(0, 40) };
                }"""
            )
            if home_state.get("hasLoginBtn") or (user_info_seen and all(u is None for u in user_info_seen)):
                raise RuntimeError("NEEDS_REAUTH")

            discovered = extract_home_courses(home_state.get("myLinks") or [])
            online_complete = True
            # 同步更新 cookie jar（拿最新 NTESSTUDYSI）
            fresh_jar = {c["name"]: c["value"] for c in ctx.cookies() if c.get("name")}
            if not csrf_key:
                csrf_key = fresh_jar.get("NTESSTUDYSI", "")

            sess = _direct_session(fresh_jar)
            try:
                for entry in discovered:
                    slug = entry["slug"]
                    name = entry["name"]
                    tid = entry["tid"]
                    rpc_hits.clear()

                    # 进入学习页（先尝试 /learn/<slug>，未带 tid 时会落到当前/最近学期或详情页）
                    target = f"{_learn_base_url(slug, tid)}#/learn/content"
                    page.goto(target, wait_until="networkidle", timeout=30000)
                    page.wait_for_timeout(2000)

                    # 若落到 /course/<slug>，尝试点「已参加，查看内容」或「进入学习」
                    if "/course/" in page.url:
                        for btn_txt in ("已参加，查看内容", "进入学习", "继续学习"):
                            loc = page.get_by_text(btn_txt)
                            if loc.count() > 0:
                                try:
                                    loc.first.click(timeout=5000)
                                    page.wait_for_timeout(2500)
                                    break
                                except Exception:
                                    pass
                        if "/learn/" in page.url and "#/learn/content" not in page.url:
                            page.goto(page.url.split("#")[0] + "#/learn/content", wait_until="networkidle", timeout=25000)
                            page.wait_for_timeout(2000)

                    if "/learn/" not in page.url:
                        online_complete = False
                        continue

                    qs = parse_qs(urlparse(page.url).query)
                    if qs.get("tid"):
                        tid = qs["tid"][0]
                    if not name:
                        page_title = (page.title() or "").split("_")[0].strip()
                        name = page_title or slug

                    term_dto_payload = next(
                        (data for u, data in reversed(rpc_hits) if "getLastLearnedMocTermDto.rpc" in u),
                        None,
                    )
                    exam_payload = next(
                        (data for u, data in reversed(rpc_hits) if "getNewExamList.rpc" in u),
                        None,
                    )

                    # 若页面未自动触发，用当前登录态直接 POST RPC
                    if term_dto_payload is None and tid and csrf_key:
                        try:
                            r = sess.post(
                                f"{BASE}/web/j/courseBean.getLastLearnedMocTermDto.rpc?csrfKey={csrf_key}",
                                data={"termId": str(tid)},
                                headers={"Referer": page.url},
                                timeout=15,
                            )
                            if r.status_code == 200:
                                term_dto_payload = r.json()
                        except (requests.RequestException, ValueError):
                            pass

                    if exam_payload is None and tid and csrf_key:
                        try:
                            r = sess.post(
                                f"{BASE}/web/j/courseBean.getNewExamList.rpc?csrfKey={csrf_key}",
                                data={"termId": str(tid)},
                                headers={"Referer": page.url},
                                timeout=15,
                            )
                            if r.status_code == 200:
                                exam_payload = r.json()
                        except (requests.RequestException, ValueError):
                            pass

                    if not isinstance(_term_dto(term_dto_payload).get("chapters"), list):
                        online_complete = False
                    oc = parse_term_dto(slug, name, term_dto_payload, term_id=tid)
                    if oc is not None:
                        online_courses.append(oc)
                    tasks.extend(parse_exam_list(slug, name, tid, exam_payload, now_iso))
            finally:
                sess.close()
        finally:
            browser.close()

    return {
        "tasks": tasks,
        "scores": [],
        "online_courses": online_courses,
        "online_courses_complete": online_complete,
    }


def sync(cookies: list[dict]) -> dict:
    return _collect_live(cookies)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies_path = Path(args.cookies)
    if not cookies_path.is_file():
        print(f"NEEDS_REAUTH: cookie file missing ({cookies_path})", file=sys.stderr)
        return 2
    try:
        cookies = json.loads(cookies_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        print("NEEDS_REAUTH: invalid cookie file", file=sys.stderr)
        return 2
    if not isinstance(cookies, list) or not cookies:
        print("NEEDS_REAUTH: empty cookie list", file=sys.stderr)
        return 2
    try:
        data = sync(cookies)
    except RuntimeError as exc:
        if str(exc) == "NEEDS_REAUTH":
            print("NEEDS_REAUTH: mooc session expired or not logged in", file=sys.stderr)
            return 2
        raise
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
