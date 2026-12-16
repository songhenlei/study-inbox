"""雨课堂（yuketang.cn）只读适配器。

- 登录：`python adapters/login.py --platform yuketang`（微信扫码，cookie `sessionid`）
- 学生课程：GET /v2/api/web/courses/list?identity=2
- 待考考试：GET /api/v3/classroom/on-lesson-upcoming-exam
- 学习日志：GET /v2/api/web/logs/learn/{cid}?actype=-1&page=0&offset=50&sort=-1
- 未完成待办：GET /c27/online_courseware/course/classroom/{cid}/{sku_id}/todo_list/?client_type=web
- 成绩：按课堂查 sku_list、score_detail 和 score_statistic。

只读：不写入、不提交、不签到、不点开始考试。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from time import monotonic

import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.store import BEIJING_TZ, is_chapter_quiz_or_exercise, normalize_due, pick_next_online_item

BASE = "https://www.yuketang.cn"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/141.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": f"{BASE}/v2/web/index", "Accept": "application/json"}
SCORE_BUDGET = 120  # 给课程、考试和输出留出时间，避免多门课依次超时拖垮整个同步。
ACTIVITY_BUDGET = 45
MAX_WORKERS = 8

HOMEWORK_TITLE_HINTS = ("作业", "实验报告", "实验", "报告", "论文")

# 每线程一把 Session：requests.Session 不能跨线程共享，同时避开环境代理。
_tls = threading.local()


def _open_session(jar: dict | None = None) -> requests.Session:
    """直连雨课堂。trust_env=False 使 HTTP(S)_PROXY 不影响平台请求。"""
    sess = requests.Session()
    sess.trust_env = False
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS, pool_maxsize=MAX_WORKERS)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    if jar:
        sess.cookies.update(jar)
    return sess


def _thread_session(jar: dict) -> requests.Session:
    sess = getattr(_tls, "sess", None)
    jar_id = id(jar)
    if sess is None:
        sess = _open_session(jar)
        _tls.sess = sess
        _tls.jar_id = jar_id
        return sess
    if getattr(_tls, "jar_id", None) != jar_id:
        sess.cookies.clear()
        if jar:
            sess.cookies.update(jar)
        _tls.jar_id = jar_id
    return sess


def _get(jar: dict, path: str) -> dict | None:
    try:
        r = _thread_session(jar).get(BASE + path, headers=HEADERS, timeout=25)
        if r.status_code != 200:
            return None
        return r.json()
    except (requests.RequestException, ValueError):
        return None


def _iso(value) -> str | None:
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if not math.isfinite(ts) or ts <= 0:
            return None
        if ts > 1e11:  # 雨课堂接口常返回毫秒级时间戳
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="minutes")
        except (OSError, OverflowError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return _iso(int(text))
    try:
        normalized = normalize_due(text)
        return normalized[:16] if normalized else None
    except ValueError:
        pass
    # 兼容未补零的月、日、小时，不截掉时区后再将原始时刻当作北京时间。
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    return None


def _exam_start(row: dict) -> str | None:
    # 创建和发布公告的时间不能用来判断开考。
    return _iso(row.get("start_time") or row.get("exam_start_time") or row.get("startTime"))


def _type_code(value) -> int | None:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return value if type(value) is int else None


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


def _classroom_headers(cid: str, sku: str | None = None) -> dict[str, str]:
    headers = dict(HEADERS)
    headers.update(
        {
            "Referer": f"{BASE}/v2/web/studentLog/{cid}?university_id=2962&platform_id=3",
            "xtbz": "ykt",
            "xt-agent": "web",
            "uv-id": "2962",
            "university-id": "2962",
            "classroom-id": str(cid),
        }
    )
    if sku:
        headers["sku-id"] = str(sku)
    return headers


def _get_c(jar: dict, path: str, cid: str, sku: str | None = None) -> dict | None:
    headers = _classroom_headers(cid, sku)
    try:
        r = _thread_session(jar).get(BASE + path, headers=headers, timeout=(3, 8))
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def _get_sess(session: requests.Session, path: str, cid: str, sku: str | None = None) -> dict | None:
    headers = _classroom_headers(cid, sku)
    try:
        r = session.get(BASE + path, headers=headers, timeout=(4, 10))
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


def _course_url(cid: str) -> str:
    return f"{BASE}/v2/web/studentLog/{cid}?university_id=2962&platform_id=3"


def _safe_detail_url(raw_url: str | None, fallback: str) -> tuple[str, str]:
    text = str(raw_url).strip() if isinstance(raw_url, str) else ""
    if text.startswith("https://www.yuketang.cn/") or text.startswith("http://www.yuketang.cn/"):
        return text, "detail"
    return fallback, "course"


def _map_todo_item(cid: str, display: str, item: dict, now: str) -> tuple[dict | None, str | None]:
    """把 todo_list（未完成待办）条目映射为标准任务，同时返回去重 key。"""
    if not isinstance(item, dict):
        return None, None
    name = str(item.get("name") or "").strip()
    if not name:
        return None, None

    leaf_id = _identifier(item.get("leaf_id"))
    leaf_type_id = _identifier(item.get("leaf_type_id"))
    raw_type = _type_code(item.get("type"))
    fallback_url = _course_url(cid)

    if raw_type in (5, 20):
        task_type = "exam"
        url, url_kind = fallback_url, "notice"  # 考试不给作答直链
    elif raw_type in (4, 6):
        task_type = "homework"
        url, url_kind = _safe_detail_url(item.get("link_url"), fallback_url)
    elif raw_type == 9:
        # 课程公告（纯文字通知，并非线上作业提交通道）
        task_type = "notice"
        url, url_kind = fallback_url, "notice"
    else:
        task_type = "homework" if any(k in name for k in HOMEWORK_TITLE_HINTS) else "course"
        url, url_kind = _safe_detail_url(item.get("link_url"), fallback_url)

    due = _iso(item.get("score_deadline_ts") or item.get("score_deadline"))
    if task_type == "exam":
        start_at = _exam_start(item)
        due = due or _iso(item.get("end_time") or item.get("exam_end_time") or item.get("endTime"))
    else:
        start_at = _iso(item.get("publish_time_ts") or item.get("publish_time"))
    native_id = f"todo:{cid}:{leaf_id or leaf_type_id or name}"
    dedup_key = leaf_type_id or leaf_id or None

    if task_type == "homework" and is_chapter_quiz_or_exercise(name, due):
        return None, dedup_key

    task = {
        "source": "yuketang",
        "native_id": native_id,
        "type": task_type,
        "title": name,
        "course": display,
        "start_at": start_at,
        "due_at": due,
        "status": "todo",
        "url": url,
        "url_kind": url_kind,
        "source_state": "ok",
        "last_synced_at": now,
    }
    return task, dedup_key


def _map_log_activity(cid: str, display: str, act: dict, now: str) -> tuple[dict | None, str | None]:
    """把 logs/learn 活动映射为标准任务（只读，涵盖作业/试卷/公告/课堂/线上学习）。"""
    if not isinstance(act, dict):
        return None, None
    title = str(act.get("title") or "").strip()
    if not title:
        return None, None

    act_id = _identifier(act.get("id"))
    cw_id = _identifier(act.get("courseware_id"))
    raw_type = _type_code(act.get("type"))
    fallback_url = _course_url(cid)
    due = _iso(act.get("end_time") or act.get("deadline") or act.get("score_deadline"))
    start_at = _iso(act.get("create_time"))

    if raw_type in (3, 5, 20):
        # 试卷/测验考试
        task_type = "exam"
        start_at = _exam_start(act)
        due = due or _iso(act.get("exam_end_time") or act.get("endTime"))
        url, url_kind = fallback_url, "notice"
        finished = act.get("is_finished")
        status = "done" if finished is True else ("todo" if finished is False else "unknown")
    elif raw_type in (4, 6, 17):
        # 习题 / 作业 / 分组任务
        task_type = "homework"
        url, url_kind = fallback_url, "course"
        finished = act.get("is_finished")
        status = "done" if finished is True else ("todo" if finished is False else "unknown")
    elif raw_type == 15:
        # 线上学习（课件/视频/随堂作业）
        task_type = "homework" if any(k in title for k in HOMEWORK_TITLE_HINTS) else "course"
        url, url_kind = fallback_url, "course"
        finished = act.get("is_finished")
        status = "done" if finished is True else ("todo" if finished is False else "unknown")
    elif raw_type == 9:
        # 课程公告（实测「社会实践作业」为纯文字公告通知、无提交入口，固定归为 notice 并按 hasRead 判定状态）
        task_type = "notice"
        url, url_kind = fallback_url, "notice"
        has_read = act.get("hasRead")
        status = "done" if has_read is True else ("todo" if has_read is False else "unknown")
    elif raw_type == 14:
        # 课堂授课 / 签到
        task_type = "course"
        url, url_kind = fallback_url, "course"
        attend = act.get("attend_status")
        if attend is False:
            status = "todo"
        elif attend is True or act.get("is_finished") is True:
            status = "done"
        else:
            status = "unknown"
    else:
        task_type = "homework" if any(k in title for k in HOMEWORK_TITLE_HINTS) else "course"
        url, url_kind = fallback_url, "course"
        finished = act.get("is_finished")
        status = "done" if finished is True else ("todo" if finished is False else "unknown")

    native_id = f"act:{cid}:{act_id or cw_id or title}"
    dedup_key = cw_id or act_id or None

    if task_type == "homework" and is_chapter_quiz_or_exercise(title, due):
        return None, dedup_key

    task = {
        "source": "yuketang",
        "native_id": native_id,
        "type": task_type,
        "title": title,
        "course": display,
        "start_at": start_at,
        "due_at": due,
        "status": status,
        "url": url,
        "url_kind": url_kind,
        "source_state": "ok",
        "last_synced_at": now,
    }
    return task, dedup_key


def _collect_scores(
    jar: dict,
    classrooms: dict[str, str],
) -> tuple[list[dict], bool, dict[str, str]]:
    """单门课失败时保留其他成绩，标明本次无法完整替换旧数据；同时缓存 sku_id 供活动抓取复用。"""
    out: list[dict] = []
    sku_by_cid: dict[str, str] = {}
    counts = Counter(classrooms.values())
    complete = True
    deadline = monotonic() + SCORE_BUDGET

    def fetch_one(item: tuple[str, str]) -> tuple[str, str | None, dict | None, bool]:
        cid, display = item
        if monotonic() >= deadline:
            return cid, None, None, False
        sku_list = _get_c(
            jar,
            f"/c27/online_courseware/course/classroom/{cid}/0/sku_list/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
        )
        items = _data(sku_list).get("data_list")
        if not isinstance(items, list):
            return cid, None, None, False
        if not items:
            return cid, None, None, True
        sku_ids = (_identifier(x.get("sku_id")) for x in items if isinstance(x, dict))
        sku = next(filter(None, sku_ids), None)
        if not sku:
            return cid, None, None, False
        if monotonic() >= deadline:
            return cid, sku, None, False
        detail = _get_c(
            jar,
            f"/c27/online_courseware/schedule/score_detail/single/{sku}/0/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
            sku,
        )
        final = _number_text(_data(detail).get("user_final_score"))
        if final is None:
            return cid, sku, None, False
        if float(final) <= 0:
            return cid, sku, None, True
        stat_data = {}
        if monotonic() < deadline:
            stat = _get_c(jar, f"/c27/online_courseware/schedule/score_statistic/{cid}/{sku}/", cid, sku)
            stat_data = _data(_data(stat))
        row = {
            "course": f"{display}（课堂 {cid}）" if counts[display] > 1 else display,
            "score": final,
            "max_score": _number_text(stat_data.get("max_score")),
            "class_avg": _number_text(stat_data.get("average_score")),
            "attendance": None,  # 这两个成绩接口没有已确认的考勤字段。
        }
        return cid, sku, row, True

    items_list = list(classrooms.items())
    if not items_list:
        return out, complete, sku_by_cid

    # 顺序/并发均保持 classrooms 原顺序
    if len(items_list) <= 2 or SCORE_BUDGET <= 0:
        results = [fetch_one(it) for it in items_list]
    else:
        workers = min(MAX_WORKERS, len(items_list))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(fetch_one, items_list))

    for cid, sku, row, ok in results:
        if sku:
            sku_by_cid[cid] = sku
        if not ok:
            complete = False
        if row is not None:
            out.append(row)
    return out, complete, sku_by_cid


def _collect_activities(
    jar: dict,
    classrooms: dict[str, str],
    sku_by_cid: dict[str, str],
    now: str,
    *,
    session: requests.Session | None = None,
) -> list[dict]:
    """并发拉取各课堂的 todo_list（未完成）与 logs/learn（全量日志），去重并映射为标准任务。"""
    if not classrooms or SCORE_BUDGET <= 0:
        return []
    # 仅当显式注入 session 或持有真实雨课堂登录态（sessionid）时才拉取活动，避免无凭据时无效请求。
    if session is None and not jar.get("sessionid"):
        return []

    budget = min(SCORE_BUDGET, ACTIVITY_BUDGET)
    deadline = monotonic() + budget
    own_session = session is None
    if not own_session and session is not None and hasattr(session, "trust_env"):
        session.trust_env = False

    def fetch_classroom(item: tuple[str, str]) -> list[dict]:
        cid, display = item
        if monotonic() >= deadline:
            return []
        sess = session if not own_session else _thread_session(jar)
        tasks: list[dict] = []
        seen_keys: set[str] = set()

        # 1) 未完成待办（含精确 deadline、状态与详情链接）
        sku = sku_by_cid.get(cid)
        if sku and monotonic() < deadline:
            todo_resp = _get_sess(
                sess,
                f"/c27/online_courseware/course/classroom/{cid}/{sku}/todo_list/?client_type=web",
                cid,
                sku,
            )
            todo_rows = _data(todo_resp).get("result")
            if isinstance(todo_rows, list):
                for row in todo_rows:
                    task, dedup_key = _map_todo_item(cid, display, row, now)
                    if task is None:
                        continue
                    if dedup_key:
                        seen_keys.add(dedup_key)
                    tasks.append(task)

        # 2) 全量学习日志（课堂 / 线上学习 / 试卷 / 公告 / 作业）
        if monotonic() < deadline:
            log_resp = _get_sess(
                sess,
                f"/v2/api/web/logs/learn/{cid}?actype=-1&page=0&offset=50&sort=-1",
                cid,
            )
            act_rows = _data(log_resp).get("activities")
            if isinstance(act_rows, list):
                for act in act_rows:
                    task, dedup_key = _map_log_activity(cid, display, act, now)
                    if task is None:
                        continue
                    if dedup_key and dedup_key in seen_keys:
                        continue
                    if dedup_key:
                        seen_keys.add(dedup_key)
                    tasks.append(task)
        return tasks

    items_list = list(classrooms.items())
    workers = min(MAX_WORKERS, len(items_list))
    if workers <= 1 or not own_session:
        chunks = [fetch_classroom(it) for it in items_list]
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            chunks = list(ex.map(fetch_classroom, items_list))

    return [t for chunk in chunks for t in chunk]


def _iter_chapter_leaves(chapter: dict) -> list[dict]:
    """按顺序展开雨课堂单章下的全部叶子项。"""
    out: list[dict] = []
    for node in chapter.get("section_leaf_list") or []:
        if not isinstance(node, dict):
            continue
        sub = node.get("leaf_list")
        if isinstance(sub, list) and sub:
            for child in sub:
                if isinstance(child, dict):
                    out.append(child)
        else:
            out.append(node)
    return out


def parse_online_course(
    cid: str,
    display: str,
    chapter_data: dict | None,
    schedule_data: dict | None = None,
) -> dict | None:
    """从雨课堂 /course/chapter + /course/schedule 提取视频与章节测验；无此类内容返回 None。"""
    if not isinstance(chapter_data, dict):
        return None
    raw_chapters = chapter_data.get("course_chapter")
    if not isinstance(raw_chapters, list) or not raw_chapters:
        return None
    schedules = {}
    if isinstance(schedule_data, dict):
        raw_sched = schedule_data.get("leaf_schedules")
        if isinstance(raw_sched, dict):
            schedules = raw_sched

    chapters_out: list[dict] = []
    items_total = 0
    items_done = 0
    for idx, ch in enumerate(raw_chapters, 1):
        if not isinstance(ch, dict):
            continue
        ch_title = str(ch.get("name") or "").strip() or f"第 {idx} 章"
        ch_items: list[dict] = []
        for leaf in _iter_chapter_leaves(ch):
            leaf_type = _type_code(leaf.get("leaf_type"))
            # leaf_type: 0=视频, 4/6=习题作业测验, 5=考试试卷; 8=课堂PPT/授课课件(忽略)
            if leaf_type == 0:
                kind = "video"
            elif leaf_type in (4, 5, 6):
                kind = "quiz"
            else:
                continue
            leaf_id = _identifier(leaf.get("id"))
            title = str(leaf.get("name") or "").strip() or ("视频" if kind == "video" else "章节测验")
            sched_val = schedules.get(leaf_id) if leaf_id else None
            if isinstance(sched_val, dict):
                sched_val = sched_val.get("s")
            if isinstance(sched_val, (int, float, str)):
                try:
                    s_num = float(sched_val)
                except (TypeError, ValueError):
                    s_num = 0.0
                status = "done" if s_num >= 1 else "todo"
            elif leaf.get("is_finished") is True:
                status = "done"
            elif leaf.get("is_finished") is False:
                status = "todo"
            else:
                status = "unknown"

            # 视频可直达视频学习页；测验/试卷仅给课程主页（不自动开始考试）
            if kind == "video" and leaf_id:
                url = f"{BASE}/v2/web/xcloud/video-student/{cid}/{leaf_id}"
            else:
                url = _course_url(cid)

            ch_items.append({"kind": kind, "title": title, "status": status, "url": url})
            items_total += 1
            if status == "done":
                items_done += 1
        if ch_items:
            chapters_out.append({"no": idx, "title": ch_title, "items": ch_items})

    if items_total == 0:
        return None
    return {
        "source": "yuketang",
        "course_id": str(cid),
        "name": display,
        "clazz_id": str(cid),
        "enc": None,
        "open_url": _course_url(cid),
        "chapter_count": max(len(raw_chapters), len(chapters_out)),
        "items_total": items_total,
        "items_done": items_done,
        "next": pick_next_online_item(chapters_out),
        "chapters": chapters_out,
    }


def _collect_online_courses(
    jar: dict,
    classrooms: dict[str, str],
    sku_by_cid: dict[str, str],
    *,
    session: requests.Session | None = None,
) -> tuple[list[dict], bool]:
    """并发拉取各课堂的 mooc chapter/schedule，只产出含视频或章节测验的课程。"""
    if not classrooms or not sku_by_cid:
        return [], True
    if SCORE_BUDGET <= 0 or (session is None and not jar.get("sessionid")):
        return [], False

    budget = min(SCORE_BUDGET, 20)
    deadline = monotonic() + budget
    own_session = session is None
    if not own_session and session is not None and hasattr(session, "trust_env"):
        session.trust_env = False

    def fetch_one(item: tuple[str, str]) -> tuple[dict | None, bool]:
        cid, display = item
        sku = sku_by_cid.get(cid)
        if not sku:
            return None, True
        if monotonic() >= deadline:
            return None, False
        sess = session if not own_session else _thread_session(jar)
        ch_resp = _get_sess(sess, f"/mooc-api/v1/lms/learn/course/chapter?cid={cid}&sign={sku}", cid, sku)
        ch_data = _data(ch_resp)
        raw_chapters = ch_data.get("course_chapter")
        if not isinstance(raw_chapters, list):
            return None, False
        has_media_or_quiz = any(
            _type_code(lf.get("leaf_type")) in (0, 4, 5, 6)
            for ch in raw_chapters
            if isinstance(ch, dict)
            for lf in _iter_chapter_leaves(ch)
        )
        if not has_media_or_quiz:
            return None, True
        sched_resp = (
            _get_sess(sess, f"/mooc-api/v1/lms/learn/course/schedule?cid={cid}&sign={sku}", cid, sku)
            if monotonic() < deadline
            else None
        )
        return parse_online_course(cid, display, ch_data, _data(sched_resp)), True

    out: list[dict] = []
    complete = True
    items_list = [(cid, name) for cid, name in classrooms.items() if cid in sku_by_cid]
    workers = min(MAX_WORKERS, max(1, len(items_list)))
    if workers <= 1 or not own_session:
        results = [fetch_one(it) for it in items_list]
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(fetch_one, items_list))

    for course_obj, ok in results:
        if not ok:
            complete = False
        if course_obj is not None:
            out.append(course_obj)
    return out, complete


def course_scores(jar: dict) -> list[dict]:
    """单独读取有正分的课程。同步时共用已取到的课程列表。"""
    return _collect_scores(jar, _classrooms(courses(jar)))[0]


def _bundle_classrooms(
    jar: dict,
    classrooms: dict[str, str],
    now: str,
) -> tuple[list[dict], bool, dict[str, str], list[dict], list[dict], bool]:
    """每课堂一次跑完成绩、待办、学习日志和章节，去掉三段同步屏障。"""
    counts = Counter(classrooms.values())
    score_deadline = monotonic() + SCORE_BUDGET
    activity_deadline = monotonic() + min(SCORE_BUDGET, ACTIVITY_BUDGET)
    online_deadline = monotonic() + min(SCORE_BUDGET, 20)
    want_activity = bool(jar.get("sessionid")) and SCORE_BUDGET > 0

    def one(item: tuple[str, str]):
        cid, display = item
        sess = _thread_session(jar)
        score_row = None
        sku = None
        score_ok = True
        tasks: list[dict] = []
        course_obj = None
        course_ok = True

        if monotonic() >= score_deadline:
            return cid, None, None, False, [], None, False

        sku_resp = _get_sess(
            sess,
            f"/c27/online_courseware/course/classroom/{cid}/0/sku_list/?term=latest&uv_id=2962&classroom_id={cid}",
            cid,
        )
        sku_items = _data(sku_resp).get("data_list")
        if not isinstance(sku_items, list):
            score_ok = False
        elif sku_items:
            sku_ids = (_identifier(x.get("sku_id")) for x in sku_items if isinstance(x, dict))
            sku = next(filter(None, sku_ids), None)
            if not sku:
                score_ok = False
            elif monotonic() >= score_deadline:
                score_ok = False
            else:
                detail = _get_sess(
                    sess,
                    f"/c27/online_courseware/schedule/score_detail/single/{sku}/0/?term=latest&uv_id=2962&classroom_id={cid}",
                    cid,
                    sku,
                )
                final = _number_text(_data(detail).get("user_final_score"))
                if final is None:
                    score_ok = False
                elif float(final) > 0:
                    stat_data = {}
                    if monotonic() < score_deadline:
                        stat = _get_sess(
                            sess,
                            f"/c27/online_courseware/schedule/score_statistic/{cid}/{sku}/",
                            cid,
                            sku,
                        )
                        stat_data = _data(_data(stat))
                    score_row = {
                        "course": f"{display}（课堂 {cid}）" if counts[display] > 1 else display,
                        "score": final,
                        "max_score": _number_text(stat_data.get("max_score")),
                        "class_avg": _number_text(stat_data.get("average_score")),
                        "attendance": None,
                    }

        if want_activity and monotonic() < activity_deadline:
            seen_keys: set[str] = set()
            if sku:
                todo_resp = _get_sess(
                    sess,
                    f"/c27/online_courseware/course/classroom/{cid}/{sku}/todo_list/?client_type=web",
                    cid,
                    sku,
                )
                todo_rows = _data(todo_resp).get("result")
                if isinstance(todo_rows, list):
                    for row in todo_rows:
                        task, dedup_key = _map_todo_item(cid, display, row, now)
                        if task is None:
                            continue
                        if dedup_key:
                            seen_keys.add(dedup_key)
                        tasks.append(task)
            log_resp = _get_sess(
                sess,
                f"/v2/api/web/logs/learn/{cid}?actype=-1&page=0&offset=50&sort=-1",
                cid,
            )
            act_rows = _data(log_resp).get("activities")
            if isinstance(act_rows, list):
                for act in act_rows:
                    task, dedup_key = _map_log_activity(cid, display, act, now)
                    if task is None:
                        continue
                    if dedup_key and dedup_key in seen_keys:
                        continue
                    if dedup_key:
                        seen_keys.add(dedup_key)
                    tasks.append(task)

        if want_activity:
            if not sku:
                course_ok = True
            elif monotonic() >= online_deadline:
                course_ok = False
            else:
                ch_resp = _get_sess(
                    sess,
                    f"/mooc-api/v1/lms/learn/course/chapter?cid={cid}&sign={sku}",
                    cid,
                    sku,
                )
                ch_data = _data(ch_resp)
                raw_chapters = ch_data.get("course_chapter")
                if not isinstance(raw_chapters, list):
                    course_ok = False
                else:
                    has_media_or_quiz = any(
                        _type_code(lf.get("leaf_type")) in (0, 4, 5, 6)
                        for ch in raw_chapters
                        if isinstance(ch, dict)
                        for lf in _iter_chapter_leaves(ch)
                    )
                    if has_media_or_quiz:
                        sched_resp = (
                            _get_sess(
                                sess,
                                f"/mooc-api/v1/lms/learn/course/schedule?cid={cid}&sign={sku}",
                                cid,
                                sku,
                            )
                            if monotonic() < online_deadline
                            else None
                        )
                        course_obj = parse_online_course(cid, display, ch_data, _data(sched_resp))
        return cid, sku, score_row, score_ok, tasks, course_obj, course_ok

    items_list = list(classrooms.items())
    if not items_list or SCORE_BUDGET <= 0:
        failed = [(cid, None, None, False, [], None, False) for cid, _name in items_list]
        results = failed
    elif len(items_list) <= 2:
        results = [one(it) for it in items_list]
    else:
        workers = min(MAX_WORKERS, len(items_list))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(one, items_list))

    scores: list[dict] = []
    sku_by_cid: dict[str, str] = {}
    activities: list[dict] = []
    online: list[dict] = []
    complete = True
    online_complete = True
    for cid, sku, row, ok, tasks, course_obj, course_ok in results:
        if sku:
            sku_by_cid[cid] = sku
        if not ok:
            complete = False
        if row is not None:
            scores.append(row)
        activities.extend(tasks)
        if not course_ok:
            online_complete = False
        if course_obj is not None:
            online.append(course_obj)
    if not want_activity:
        activities = []
        online = []
        online_complete = False
    return scores, complete, sku_by_cid, activities, online, online_complete


def sync(cookies: list[dict], *, activity_session: requests.Session | None = None) -> dict:
    jar = {c["name"]: c["value"] for c in cookies if isinstance(c, dict) and c.get("name")}
    now = datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="minutes")
    items: list[dict] = []
    fast = activity_session is None and bool(jar.get("sessionid"))

    # 1) 我听的课（identity=2）与待考考试。有登录态时两请求并行，共用直连 Session。
    if fast:
        with ThreadPoolExecutor(max_workers=2) as ex:
            rows_f = ex.submit(courses, jar)
            exams_f = ex.submit(upcoming_exams, jar)
            rows = rows_f.result()
            exam_rows = exams_f.result()
    else:
        rows = courses(jar)
        exam_rows = upcoming_exams(jar)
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
                "url": _course_url(cid),
                "url_kind": "course",
                "source_state": "ok",
                "last_synced_at": now,
            }
        )

    # 2) 待考考试
    for exam in exam_rows:
        title = str(exam.get("title") or exam.get("name") or exam.get("exam_name") or "").strip()
        if not title:
            continue
        start_at = _exam_start(exam)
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
                "start_at": start_at,
                "due_at": due,
                "status": "todo",
                "url": f"{BASE}/v2/web/index",
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": now,
            }
        )

    # 3–5) 有登录态时每课堂单趟拉取成绩/待办/日志/章节；否则保持分段入口（测试与注入 Session）。
    if fast:
        scores, complete, sku_by_cid, activities, online_courses, online_complete = _bundle_classrooms(
            jar, classrooms, now
        )
        items.extend(activities)
    else:
        scores, complete, sku_by_cid = _collect_scores(jar, classrooms)
        items.extend(_collect_activities(jar, classrooms, sku_by_cid, now, session=activity_session))
        online_courses, online_complete = _collect_online_courses(
            jar, classrooms, sku_by_cid, session=activity_session
        )
    # 课程列表或部分课堂 SKU 未取到时，只更新成功读取的网课。
    if rows is None or len(rows) != len(classrooms) or (not complete and len(sku_by_cid) < len(classrooms)):
        online_complete = False

    result = {
        "tasks": items,
        "scores": scores,
        "online_courses": online_courses,
        "online_courses_complete": online_complete,
    }
    result["scores_complete"] = not (
        (not complete) or rows is None or len(rows) != len(classrooms)
    )
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    cookies_path = Path(args.cookies)
    if not cookies_path.is_file():
        print(f"NEEDS_REAUTH: cookie file missing ({cookies_path})", file=sys.stderr)
        return 2
    cookies = json.loads(cookies_path.read_text(encoding="utf-8-sig"))
    jar = {c["name"]: c["value"] for c in cookies if isinstance(c, dict) and c.get("name")}
    if not jar.get("sessionid"):
        print("NEEDS_REAUTH: missing sessionid cookie", file=sys.stderr)
        return 2
    items = sync(cookies)
    if not items["tasks"] and items.get("scores_complete") is False:
        print("NEEDS_REAUTH: yuketang session expired or courses unreadable", file=sys.stderr)
        return 2
    payload = json.dumps(items, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        print(f"wrote {args.out} ({len(items['tasks'])} tasks, {len(items['scores'])} scores)", file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
