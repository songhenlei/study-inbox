"""中国大学 MOOC（icourse163.org）只读适配器。

- 登录：`python adapters/login.py --platform mooc`（App 扫码 / 微信扫码，cookie `STUDY_SESS` / `STUDY_INFO`）
- 课程发现：POST /web/j/learnerCourseRpcBean.getMyLearnedCoursePanelList.rpc?csrfKey=<NTESSTUDYSI>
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
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import requests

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


def _mooc_jar(cookies: list[dict]) -> dict[str, str]:
    """优先 icourse163.org 域的 cookie，避免其它域同名 cookie 覆盖 csrf。"""
    preferred: dict[str, str] = {}
    fallback: dict[str, str] = {}
    for item in cookies:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        name = str(item["name"])
        value = str(item.get("value") or "")
        domain = str(item.get("domain") or "")
        if "icourse163.org" in domain:
            preferred[name] = value
        else:
            fallback.setdefault(name, value)
    if preferred:
        merged = dict(fallback)
        merged.update(preferred)
        return merged
    return fallback


def parse_learned_course_page(payload: dict | None) -> tuple[list[dict], bool]:
    """解析一页 getMyLearnedCoursePanelList。code 非 0 视为鉴权失败。

    返回 (课程, 是否还有下一页)。满页或 pagination 声明未到末页时 has_more 为 True。
    """
    if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
        raise RuntimeError("NEEDS_REAUTH")
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    rows = result.get("result") if isinstance(result.get("result"), list) else []
    pagination = result.get("pagination") if isinstance(result.get("pagination"), dict) else {}
    courses: list[dict] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        school = item.get("schoolPanel") if isinstance(item.get("schoolPanel"), dict) else {}
        term = item.get("termPanel") if isinstance(item.get("termPanel"), dict) else {}
        course_id = item.get("id")
        if course_id in (None, ""):
            continue
        short = str(school.get("shortName") or "").strip()
        slug = f"{short}-{course_id}" if short else str(course_id)
        tid = term.get("id")
        courses.append(
            {
                "slug": slug,
                "name": str(item.get("name") or "").strip(),
                "tid": str(tid) if tid not in (None, "") else None,
            }
        )
    page_size = _safe_int(pagination.get("pageSize") or pagination.get("psize") or 20, 20)
    page_index = _safe_int(pagination.get("pageIndex") or pagination.get("page") or 1, 1)
    total_page = (
        pagination.get("totlePageCount")
        or pagination.get("totalPageCount")
        or pagination.get("pageCount")
    )
    if total_page not in (None, ""):
        has_more = page_index < _safe_int(total_page, page_index)
    else:
        has_more = page_size > 0 and len(rows) >= page_size
    return courses, has_more


def _rpc_post(sess: requests.Session, csrf_key: str, bean: str, data: dict, referer: str) -> dict:
    response = sess.post(
        f"{BASE}/web/j/{bean}?csrfKey={quote(csrf_key, safe='')}",
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Referer": referer,
        },
        timeout=15,
    )
    if response.status_code in (401, 403):
        raise RuntimeError("NEEDS_REAUTH")
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("NEEDS_REAUTH") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("NEEDS_REAUTH")
    return payload


def _collect_live(cookies: list[dict]) -> dict:
    """纯 HTTP 拉取已选课、学期进度和考试。鉴权失败抛 NEEDS_REAUTH，不看页面登录按钮。"""
    if not _has_auth_cookie(cookies):
        raise RuntimeError("NEEDS_REAUTH")

    jar = _mooc_jar(cookies)
    csrf_key = jar.get("NTESSTUDYSI", "")
    if not csrf_key:
        raise RuntimeError("NEEDS_REAUTH")
    now_iso = datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="minutes")
    list_sess = _direct_session(jar)
    discovered: list[dict] = []
    seen: set[str] = set()
    try:
        for page in range(1, 11):
            payload = _rpc_post(
                list_sess,
                csrf_key,
                "learnerCourseRpcBean.getMyLearnedCoursePanelList.rpc",
                {"type": "30", "p": str(page), "psize": "20", "courseType": "0"},
                f"{BASE}/",
            )
            rows, has_more = parse_learned_course_page(payload)
            for row in rows:
                if row["slug"] in seen:
                    continue
                seen.add(row["slug"])
                discovered.append(row)
            if not has_more:
                break
    finally:
        list_sess.close()

    online_courses: list[dict] = []
    tasks: list[dict] = []
    online_complete = True
    if not discovered:
        return {
            "tasks": tasks,
            "scores": [],
            "online_courses": online_courses,
            "online_courses_complete": True,
        }

    local = threading.local()
    opened: list[requests.Session] = []
    lock = threading.Lock()

    def thread_session() -> requests.Session:
        sess = getattr(local, "sess", None)
        if sess is None:
            sess = _direct_session(jar)
            local.sess = sess
            with lock:
                opened.append(sess)
        return sess

    def fetch_course(entry: dict) -> tuple[dict | None, list[dict], bool]:
        slug = entry["slug"]
        name = entry["name"] or slug
        tid = entry.get("tid")
        if not tid:
            return None, [], False
        sess = thread_session()
        referer = f"{BASE}/learn/{slug}?tid={tid}"
        try:
            term_payload = _rpc_post(
                sess,
                csrf_key,
                "courseBean.getLastLearnedMocTermDto.rpc",
                {"termId": str(tid)},
                referer,
            )
            exam_payload = _rpc_post(
                sess,
                csrf_key,
                "courseBean.getNewExamList.rpc",
                {"termId": str(tid)},
                referer,
            )
        except RuntimeError as exc:
            if str(exc) == "NEEDS_REAUTH":
                raise
            return None, [], False
        except requests.RequestException:
            return None, [], False
        if term_payload.get("code") not in (0, "0"):
            return None, [], False
        ok = isinstance(_term_dto(term_payload).get("chapters"), list)
        course = parse_term_dto(slug, name, term_payload, term_id=tid) if ok else None
        exams = (
            parse_exam_list(slug, name, tid, exam_payload, now_iso)
            if exam_payload.get("code") in (0, "0", None)
            else []
        )
        return course, exams, ok

    try:
        workers = min(4, len(discovered))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fetched = list(pool.map(fetch_course, discovered))
    finally:
        for sess in opened:
            sess.close()

    for course, exams, ok in fetched:
        if not ok:
            online_complete = False
        if course is not None:
            online_courses.append(course)
        tasks.extend(exams)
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
