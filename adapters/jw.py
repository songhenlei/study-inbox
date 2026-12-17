"""浙江理工大学教务系统（正方 V-9.0，jwglxt.zstu.edu.cn）只读适配器。

- 登录：
  - 交互浏览器登录：`python adapters/login.py --platform jw`
  - 或凭据单次登录：`python adapters/jw.py --login --cookies .cache/jw-cookies.json`
    （凭据从环境变量 `ZSTU_JW_USER` / `ZSTU_JW_PASS` 或 `--username` / `--password` 读取，不落盘密码；遇验证码立刻报 `NEEDS_REAUTH` 退出）
- 同步（只读）：
  - `python adapters/jw.py --cookies .cache/jw-cookies.json --out out.json`
  - 沿用校园网/aTrust 的教务会话（不走环境代理），拉取：
    1. 个人课表（`POST /jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151`）
    2. 考试安排（`POST /jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105`）
    3. 课程成绩（`POST /jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005`）
    4. 校历（`GET https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get`）
    5. 学业情况汇总（`GET /jwglxt/xsxy/xsxyqk_cxXsxyqkIndex.html?gnmkdm=N105515`）
    6. 创新创业获得学分（`POST /jwglxt/xmfzgl/xshdfzcx_cxXshdfzcxIndex.html?gnmkdm=N4780&doType=query`）

只读，不选课、不提交业务表单、不进入任何考试作答页。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import socket
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Any

import requests
import urllib3
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.zstu_net import make_session, playwright_host_rules
from core.store import BEIJING_TZ
from core.timetable import _entry as validate_timetable_entry

JW_BASE = "https://jwglxt.zstu.edu.cn"
SSO_LOGIN_URL = f"{JW_BASE}/sso/jasiglogin"
KB_INDEX_URL = f"{JW_BASE}/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default"
KB_API_URL = f"{JW_BASE}/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151"
EXAM_API_URL = f"{JW_BASE}/jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105"
EXAM_NOTICE_URL = f"{JW_BASE}/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default"
EXAM_BATCH_API_URL = f"{JW_BASE}/jwglxt/ksglcommon/common_cxKsmcByXnxq.html?gnmkdm=N358105"
EXAM_SESSIONS_API_URL = f"{JW_BASE}/jwglxt/kwgl/kscx_cxKssjByKsmc.html?gnmkdm=N358105"
SCORE_API_URL = f"{JW_BASE}/jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005"
ACADEMIC_SUMMARY_URL = f"{JW_BASE}/jwglxt/xsxy/xsxyqk_cxXsxyqkIndex.html?gnmkdm=N105515&layout=default"
INNOVATION_API_URL = f"{JW_BASE}/jwglxt/xmfzgl/xshdfzcx_cxXshdfzcxIndex.html?gnmkdm=N4780&doType=query"
INNOVATION_FIELDS = {"xmlbmc": "category", "zgfzyq": "required", "sjyxfz": "earned", "thfzcz": "returned"}
INNOVATION_PAGE_SIZE = 20
INNOVATION_MAX_PAGES = 10
CALENDAR_API_URL = "https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/141.0 Safari/537.36"
FORM_HEADERS = {
    "User-Agent": UA,
    "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

CAPTCHA_HINTS = ("验证码", "滑块", "滑动验证", "图形验证", "短信验证", "手机验证", "安全验证", "请拖动")
UNRELEASED_HINTS = ("未放开", "不可查", "未公布", "待定", "暂未")


class NeedsReauthError(RuntimeError):
    """登录态失效或触发验证码，需重新登录。"""


class NeedsVpnError(RuntimeError):
    """教务系统返回 HTTP 483 或连接超时，需连接校园网或开启 aTrust 零信任。"""


def _now_iso() -> str:
    return datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _is_numeric_score(value: Any) -> str | None:
    text = _clean(value)
    if not text:
        return None
    try:
        if text.isascii() and "_" not in text and math.isfinite(float(text)) and float(text) > 0:
            return text
    except ValueError:
        return None
    return None


def parse_jcs(row: dict[str, Any]) -> tuple[int, int] | None:
    """解析正方课表节次字段（如 jcs='3-5' / jc='3-5节' / jcs='3'）。"""
    for key in ("jcs", "jcor", "jc"):
        raw = _clean(row.get(key)).replace("节", "")
        if not raw:
            continue
        m = re.fullmatch(r"(\d{1,2})(?:\s*[-~至]\s*(\d{1,2}))?", raw)
        if m:
            start = int(m.group(1))
            end = int(m.group(2) or start)
            if 1 <= start <= end <= 12:
                return start, end
    return None


def parse_timetable(kb_list: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把正方 `kbList[]` 转成 `store.replace_timetable` 兼容的行列表。"""
    if not isinstance(kb_list, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in kb_list:
        if not isinstance(item, dict):
            continue
        periods = parse_jcs(item)
        if periods is None:
            continue
        start, end = periods
        raw_row = {
            "day": _clean(item.get("xqj") or item.get("xqjmc")),
            "start": start,
            "end": end,
            "name": _clean(item.get("kcmc")),
            "weeks": _clean(item.get("zcd")),
            "room": _clean(item.get("cdmc") or item.get("cdbh")),
            "teacher": _clean(item.get("xm")),
            "kch": _clean(item.get("kch")) or None,
            "credit": _clean(item.get("xf")) or None,
        }
        try:
            rows.append(validate_timetable_entry(raw_row))
        except ValueError:
            continue
    return rows


def parse_exam_time(kssj: str | None) -> tuple[str | None, str | None]:
    """解析正方考试时间 `kssj`。

    常见格式：
    - '2027-01-12(08:30-10:30)' -> ('2027-01-12T08:30:00', '2027-01-12T10:30:00')
    - '2027-01-12 08:30-10:30'  -> ('2027-01-12T08:30:00', '2027-01-12T10:30:00')
    - '2027-01-12 08:30'        -> ('2027-01-12T08:30:00', None)
    - '未放开不可查'             -> (None, None)
    """
    text = _clean(kssj)
    if not text or any(hint in text for hint in UNRELEASED_HINTS):
        return None, None

    # 支持 YYYY-MM-DD(HH:MM-HH:MM)、YYYY年MM月DD日(HH:MM-HH:MM)、YYYY-MM-DD 第1场(HH:MM-HH:MM)、全角冒号与括号
    m = re.search(
        r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:\s*第\d+场)?\s*[（(\s]?\s*(\d{1,2})[:：](\d{2})(?:\s*[-~至]\s*(\d{1,2})[:：](\d{2}))?",
        text,
    )
    if not m:
        return None, None
    y, mo, d, sh, sm, eh, em = m.groups()
    try:
        start_dt = datetime(int(y), int(mo), int(d), int(sh), int(sm))
    except ValueError:
        return None, None
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = None
    if eh is not None and em is not None:
        try:
            end_iso = datetime(int(y), int(mo), int(d), int(eh), int(em)).isoformat(timespec="seconds")
        except ValueError:
            end_iso = None
    return start_iso, end_iso


def _graded_course_keys(score_items: list[dict[str, Any]] | None) -> set[tuple[str, str, str]]:
    """提取已公布正式成绩（未作废、有效分数）的课程键集合，用于判定同课程考试已完成。"""
    keys: set[tuple[str, str, str]] = set()
    for row in score_items or []:
        if not isinstance(row, dict):
            continue
        if _clean(row.get("cjsfzf")) == "是":
            continue
        raw_cj = _clean(row.get("cj"))
        if _is_numeric_score(raw_cj) is None and _is_numeric_score(row.get("bfzcj")) is None:
            continue
        xnm = _clean(row.get("xnm"))
        xqm = _clean(row.get("xqm"))
        for field in ("jxbmc", "kch", "kcmc"):
            val = _clean(row.get(field))
            if val:
                keys.add((xnm, xqm, f"{field}:{val}"))
                if not xnm and not xqm:
                    keys.add(("", "", f"{field}:{val}"))
    return keys


def _match_batch_sessions(ksmc: str, batch_sessions: dict[str, list[str]] | None) -> list[str]:
    if not ksmc or not isinstance(batch_sessions, dict):
        return []
    if ksmc in batch_sessions:
        return batch_sessions[ksmc]
    # 批次名称常带校区后缀，例如 "2026-2027学年第一学期期中考试(临平校区,下沙校区)"
    for name, sess_list in batch_sessions.items():
        if name.startswith(ksmc) or ksmc.startswith(name):
            return sess_list
    return []


def _exam_ended(start: str | None, end: str | None, now: datetime) -> bool:
    if not start:
        return False
    if end and end > start:
        return datetime.fromisoformat(end) <= now
    # 只有开考时间时，当天仍可能在考试。与页面的次日零点边界一致。
    return datetime.fromisoformat(start).date() < now.date()


def parse_exams(
    items: list[dict[str, Any]] | None,
    *,
    synced_at: str | None = None,
    score_items: list[dict[str, Any]] | None = None,
    batch_sessions: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """把正方考试查询 `items[]` 转成 Study Inbox 标准任务列表。

    已完成（`status='done'`）判定依据（满足其一即可）：
    1. 已到明确的结束时间，或只知道开始时间且已过开考当日；
    2. 同课程同学期在成绩接口（`cjcx_cxXsgrcj.html`）已有未作废的正式成绩（`jxbmc`/`kch`/`kcmc` 匹配）；
    3. 当 `kssj` 为「未放开不可查」时，若该考试所属批次（`kscx_cxKssjByKsmc.html`）的**全部**场次均已结束
       （如全校期中考试仅 1 场且已过），则判定该批次考试已完成（单场次时同时回填精确开始时间）。
    """
    if not isinstance(items, list):
        return []
    stamp = synced_at or _now_iso()
    now_dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if now_dt.tzinfo is not None:
        now_dt = now_dt.astimezone(BEIJING_TZ).replace(tzinfo=None)
    graded_keys = _graded_course_keys(score_items)
    tasks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for item in items:
        if not isinstance(item, dict):
            continue
        kcmc = _clean(item.get("kcmc"))
        ksmc = _clean(item.get("ksmc"))
        if not kcmc and not ksmc:
            continue

        title = f"{ksmc} · {kcmc}" if (ksmc and kcmc and kcmc not in ksmc) else (ksmc or kcmc)
        start_iso, end_iso = parse_exam_time(item.get("kssj"))
        due_at = start_iso

        # 依据 1：kssj 明确时间已过
        status = "done" if _exam_ended(start_iso, end_iso, now_dt) else "todo"

        # 依据 2：同课程同学期已出正式成绩（未作废）
        if status != "done" and graded_keys:
            xnm = _clean(item.get("xnm"))
            xqm = _clean(item.get("xqm"))
            for field in ("jxbmc", "kch", "kcmc"):
                val = _clean(item.get(field))
                if val and (
                    (xnm, xqm, f"{field}:{val}") in graded_keys
                    or ("", "", f"{field}:{val}") in graded_keys
                ):
                    status = "done"
                    break

        # 依据 3：kssj 未放开，但所属考试批次（ksmc）全部场次均已结束
        if status != "done" and not start_iso and batch_sessions:
            sessions = _match_batch_sessions(ksmc, batch_sessions)
            parsed_sessions = [parse_exam_time(s) for s in sessions]
            if parsed_sessions and all(_exam_ended(s, e, now_dt) for s, e in parsed_sessions):
                status = "done"
                if len(parsed_sessions) == 1:
                    start_iso = parsed_sessions[0][0]
                    due_at = start_iso

        sjbh = _clean(item.get("sjbh"))
        if sjbh:
            native_id = f"exam:{hashlib.sha1(sjbh.encode('utf-8')).hexdigest()[:12]}"
        else:
            raw_key = f"{_clean(item.get('xnm'))}|{_clean(item.get('xqm'))}|{_clean(item.get('kch'))}|{ksmc}|{kcmc}"
            native_id = f"exam:{hashlib.sha1(raw_key.encode('utf-8')).hexdigest()[:12]}"
        if native_id in seen_ids:
            continue
        seen_ids.add(native_id)

        tasks.append(
            {
                "source": "jw",
                "native_id": native_id,
                "type": "exam",
                "title": title,
                "course": kcmc or None,
                "start_at": start_iso,
                "due_at": due_at,
                "status": status,
                "url": EXAM_NOTICE_URL,
                "url_kind": "notice",
                "source_state": "ok",
                "last_synced_at": stamp,
            }
        )
    return tasks


def parse_scores(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把正方成绩查询 `items[]` 转成成绩列表（保留 jd/xfjd/xf/raw_score 扩展字段）。"""
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if _clean(item.get("cjsfzf")) == "是":
            continue
        course = _clean(item.get("kcmc"))
        if not course:
            continue
        raw_cj = _clean(item.get("cj"))
        score = _is_numeric_score(raw_cj) or _is_numeric_score(item.get("bfzcj"))
        if score is None:
            continue
        row: dict[str, Any] = {
            "course": course,
            "score": score,
            "max_score": "100",
            "class_avg": None,
            "gpa": _clean(item.get("jd")) or None,
            "gpa_credit": _clean(item.get("xfjd")) or None,
            "credit": _clean(item.get("xf")) or None,
        }
        if raw_cj and raw_cj != score:
            row["raw_score"] = raw_cj
        out.append(row)
    return out


def parse_calendar(payload: Any) -> dict[str, Any] | None:
    """解析 `s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get` 响应。"""
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    start_raw = _clean(data.get("startTime") or data.get("start"))
    end_raw = _clean(data.get("endTime") or data.get("end"))
    weeks_raw = data.get("weeksCount") if data.get("weeksCount") is not None else data.get("weeks")

    m_start = re.match(r"(\d{4}-\d{2}-\d{2})", start_raw)
    if not m_start:
        return None
    start = m_start.group(1)
    m_end = re.match(r"(\d{4}-\d{2}-\d{2})", end_raw)
    end = m_end.group(1) if m_end else None

    weeks: int | None = None
    if weeks_raw is not None and str(weeks_raw).strip():
        try:
            w = int(str(weeks_raw).strip())
            if 1 <= w <= 53:
                weeks = w
        except ValueError:
            pass
    if weeks is None:
        return None

    result: dict[str, Any] = {"start": start, "end": end, "weeks": weeks}
    year = _clean(data.get("year"))
    semester = _clean(data.get("semester"))
    if year:
        result["year"] = year
    if semester:
        result["semester"] = semester
    return result


def _extract_selected_term(html_text: str) -> tuple[str | None, str | None]:
    """从正方课表页 `<select id='xnm'>`/`<select id='xqm'>` 提取默认学年与学期代码。"""
    def _find(select_id: str) -> str | None:
        m_sel = re.search(
            rf'<select[^>]+(?:id|name)=["\']{select_id}["\'][^>]*>(.*?)</select>',
            html_text,
            flags=re.I | re.S,
        )
        if not m_sel:
            return None
        m_opt = re.search(
            r'<option[^>]*selected[^>]*value=["\']([^"\']*)["\']|<option[^>]*value=["\']([^"\']*)["\'][^>]*selected',
            m_sel.group(1),
            flags=re.I,
        )
        if not m_opt:
            return None
        val = (m_opt.group(1) if m_opt.group(1) is not None else m_opt.group(2)) or ""
        return val.strip() or None

    return _find("xnm"), _find("xqm")


def _term_from_calendar(cal: dict[str, Any] | None) -> tuple[str, str]:
    """把校历的 year/semester 或 start 映射为正方 (xnm, xqm) 参数。"""
    if cal:
        year = _clean(cal.get("year"))
        m = re.match(r"(\d{4})", year or _clean(cal.get("start")))
        xnm = m.group(1) if m else str(datetime.now().year)
        sem = _clean(cal.get("semester"))
        if sem in ("1", "第一学期"):
            return xnm, "3"
        if sem in ("2", "第二学期"):
            return xnm, "12"
        if sem in ("3", "第三学期", "短学期"):
            return xnm, "16"
        # 根据开学月份推断
        start = _clean(cal.get("start"))
        if len(start) >= 7:
            month = int(start[5:7])
            if month >= 8:
                return xnm, "3"
            return str(int(xnm) - 1), "12"
    now = datetime.now()
    if now.month >= 8:
        return str(now.year), "3"
    return str(now.year - 1), "12"


def fetch_calendar(session: requests.Session | None = None, *, timeout: float = 10.0) -> dict[str, Any] | None:
    """获取浙理工校历（免登录公开 JSON）。"""
    own = session is None
    sess = make_session() if own else session
    try:
        resp = sess.get(CALENDAR_API_URL, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=timeout)
        if resp.status_code != 200:
            return None
        return parse_calendar(resp.json())
    except (requests.RequestException, ValueError):
        return None
    finally:
        if own:
            sess.close()


def _is_login_redirect(url: str, body: str = "") -> bool:
    low_url = (url or "").lower()
    if "sso.zstu.edu.cn" in low_url or "login_slogin" in low_url:
        return True
    if body and ("login_slogin" in body[:2000] and "统一身份认证" in body[:4000]):
        return True
    return False


def _load_cookies_into_session(session: requests.Session, cookies_path: Path) -> None:
    raw = json.loads(cookies_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            session.cookies.set(
                item["name"],
                str(item.get("value", "")),
                domain=str(item.get("domain", "")).lstrip(".") or None,
                path=str(item.get("path", "/")) or "/",
            )
    elif isinstance(raw, dict):
        for k, v in raw.items():
            session.cookies.set(str(k), str(v), domain="jwglxt.zstu.edu.cn", path="/")


def _ensure_jw_session(session: requests.Session, *, timeout: float = 15.0) -> tuple[str | None, str | None]:
    """验证教务登录态，若 JSESSIONID 失效则尝试用已存 CAS Cookie 静默续签一次。"""
    resp = session.get(KB_INDEX_URL, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
    if _is_login_redirect(resp.url, resp.text):
        # 仅做一次静默 CAS 续签（不涉及密码，不循环重试）
        r_sso = session.get(SSO_LOGIN_URL, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
        if _is_login_redirect(r_sso.url, r_sso.text):
            raise NeedsReauthError("NEEDS_REAUTH: 教务登录已失效，请重新登录")
        resp = session.get(KB_INDEX_URL, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
        if _is_login_redirect(resp.url, resp.text):
            raise NeedsReauthError("NEEDS_REAUTH: 教务登录已失效，请重新登录")
    if resp.status_code == 483:
        raise NeedsVpnError(
            "NEEDS_VPN: 教务系统返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任后重试"
        )
    if resp.status_code != 200:
        raise RuntimeError(f"教务课表页返回 HTTP {resp.status_code}")
    return _extract_selected_term(resp.text)


def _post_jw_json(session: requests.Session, url: str, data: dict[str, Any], *, timeout: float = 15.0) -> Any:
    resp = session.post(url, data=data, headers=FORM_HEADERS, timeout=timeout, allow_redirects=True)
    if resp.status_code == 483:
        raise NeedsVpnError(
            "NEEDS_VPN: 教务系统返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任后重试"
        )
    if resp.status_code == 401 or _is_login_redirect(resp.url, resp.text):
        raise NeedsReauthError("NEEDS_REAUTH: 教务会话在查询期间失效")
    if resp.status_code != 200:
        raise RuntimeError(f"教务接口 {url} 返回 HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        if "login" in resp.text[:1000].lower() or "统一身份认证" in resp.text[:2000]:
            raise NeedsReauthError("NEEDS_REAUTH: 教务接口返回登录页") from exc
        raise RuntimeError(f"教务接口 {url} 未返回有效 JSON") from exc


def _is_private_ip(ip: str) -> bool:
    return ip.startswith(("10.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31.", "192.168."))


def _system_jw_ip() -> str | None:
    try:
        return socket.gethostbyname("jwglxt.zstu.edu.cn")
    except OSError:
        return None


def _make_jw_session(*, timeout: float = 12.0) -> tuple[requests.Session, bool]:
    """智能选择教务通道：
    - 若系统 DNS 已由 aTrust 解析为校内 10.x IP，优先走系统 DNS（直通内网，避免公网 483 浪费时间）；
    - 否则优先走公网 IP 直连（zstu_net.make_session），遇 483 再回退系统 DNS。
    """
    sys_ip = _system_jw_ip()
    prefer_sys = bool(sys_ip and _is_private_ip(sys_ip))

    def _try_sys() -> tuple[requests.Session | None, bool]:
        sys_sess = requests.Session()
        sys_sess.trust_env = False
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        saw_483 = False
        for _ in range(2):
            try:
                r = sys_sess.get(
                    SSO_LOGIN_URL,
                    headers={"User-Agent": UA},
                    timeout=timeout,
                    allow_redirects=False,
                    verify=False,
                )
                if r.status_code in (200, 301, 302, 303, 307, 308):
                    sys_sess.verify = False
                    return sys_sess, False
                if r.status_code == 483:
                    saw_483 = True
                    break
            except requests.RequestException:
                continue
        sys_sess.close()
        return None, saw_483

    def _try_pub() -> tuple[requests.Session | None, bool]:
        pub_sess = make_session()
        try:
            r = pub_sess.get(SSO_LOGIN_URL, headers={"User-Agent": UA}, timeout=min(timeout, 6.0), allow_redirects=False)
            if r.status_code in (200, 301, 302, 303, 307, 308):
                return pub_sess, True
            saw_483 = r.status_code == 483
        except requests.RequestException:
            saw_483 = False
        pub_sess.close()
        return None, saw_483

    if prefer_sys:
        sess, s483 = _try_sys()
        if sess is not None:
            return sess, False
        sess, p483 = _try_pub()
        if sess is not None:
            return sess, True
        if s483 or p483:
            raise NeedsVpnError(
                "NEEDS_VPN: 教务系统当前返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任后重试"
            )
    else:
        sess, p483 = _try_pub()
        if sess is not None:
            return sess, True
        sess, s483 = _try_sys()
        if sess is not None:
            return sess, False
        if p483 or s483:
            raise NeedsVpnError(
                "NEEDS_VPN: 教务系统当前返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任后重试"
            )

    raise NeedsVpnError(
        "NEEDS_VPN: 连接教务系统超时或被拒绝，请确认已连接校园网或开启 aTrust 零信任后重试"
    )


def _playwright_jw_launch_args(*, timeout: float = 6.0) -> list[str]:
    """为 Playwright 选择可通达教务系统的 host-resolver-rules（优先公网，遇 483 切 aTrust 内网 IP）。"""
    pub_483 = False
    try:
        with make_session() as pub_sess:
            r = pub_sess.get(SSO_LOGIN_URL, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=False)
            if r.status_code in (200, 301, 302, 303, 307, 308):
                return ["--no-proxy-server", playwright_host_rules()]
            pub_483 = r.status_code == 483
    except requests.RequestException:
        pass

    # 公网 483 时：显式把系统 DNS（aTrust 10.x）写入 host-resolver-rules，避免 Edge 内置 DoH 绕回公网 115.236.14.218
    mappings: list[str] = []
    for host in ("jwglxt.zstu.edu.cn", "sso.zstu.edu.cn", "s.zstu.edu.cn"):
        try:
            ip = socket.gethostbyname(host)
            if ip:
                mappings.append(f"MAP {host} {ip}")
        except OSError:
            pass
    if mappings:
        return ["--no-proxy-server", f"--host-resolver-rules={', '.join(mappings)}"]
    if pub_483:
        raise NeedsVpnError(
            "NEEDS_VPN: 教务系统当前返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任后重试"
        )
    return ["--no-proxy-server", playwright_host_rules()]


def _fetch_exam_batch_sessions(
    session: requests.Session,
    xnm: str,
    xqm: str,
    exam_items: list[dict[str, Any]],
    *,
    timeout: float = 10.0,
) -> dict[str, list[str]]:
    """当存在 `kssj` 为「未放开不可查」的考试时，查询对应考试批次的官方场次时间列表（只读）。"""
    unreleased_batches = {
        _clean(it.get("ksmc"))
        for it in exam_items
        if isinstance(it, dict) and _clean(it.get("ksmc")) and parse_exam_time(it.get("kssj")) == (None, None)
    }
    if not unreleased_batches:
        return {}
    try:
        batches = _post_jw_json(session, EXAM_BATCH_API_URL, {"xnm": xnm, "xqm": xqm}, timeout=timeout)
    except Exception:
        return {}
    if not isinstance(batches, list):
        return {}

    out: dict[str, list[str]] = {}
    for batch in batches:
        if not isinstance(batch, dict):
            continue
        b_name = _clean(batch.get("KSMC") or batch.get("ksmc"))
        b_id = _clean(batch.get("KSMCDMB_ID") or batch.get("ksmcdmb_id"))
        if not b_name or not b_id:
            continue
        if not any(b_name.startswith(u) or u.startswith(b_name) for u in unreleased_batches):
            continue
        try:
            rows = _post_jw_json(
                session,
                EXAM_SESSIONS_API_URL,
                {"xnm": xnm, "xqm": xqm, "ksmcdmb_id": b_id},
                timeout=timeout,
            )
        except Exception:
            continue
        if isinstance(rows, list):
            kssj_list = [_clean(r.get("kssj")) for r in rows if isinstance(r, dict) and _clean(r.get("kssj"))]
            if kssj_list:
                out[b_name] = kssj_list
    return out


def _clone_jw_session(session: requests.Session) -> requests.Session:
    cloned = requests.Session()
    cloned.trust_env = False
    cloned.verify = session.verify
    cloned.cookies.update(session.cookies)
    cloned.headers.update(session.headers)
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
    cloned.mount("https://", adapter)
    cloned.mount("http://", adapter)
    return cloned


def _term_cache_path() -> Path:
    return ROOT / ".cache" / "jw-term.json"


def _load_cached_term() -> tuple[str, str] | None:
    try:
        data = json.loads(_term_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    xnm, xqm = _clean(data.get("xnm")), _clean(data.get("xqm"))
    if xnm and xqm:
        return xnm, xqm
    return None


def _store_cached_term(xnm: str, xqm: str) -> None:
    try:
        path = _term_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"xnm": xnm, "xqm": xqm}), encoding="utf-8")
    except OSError:
        pass


def _open_direct_jw_session() -> requests.Session:
    """aTrust 已把教务解析到内网时，跳过 SSO 探活，直接建直连会话。"""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    sess = requests.Session()
    sess.trust_env = False
    sess.verify = False
    adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


def _jw_has_rows(payload: Any, key: str) -> bool:
    return isinstance(payload, dict) and isinstance(payload.get(key), list) and len(payload[key]) > 0


def _parallel_jw_pull(
    session: requests.Session,
    xnm: str,
    xqm: str,
    timeout: float,
) -> tuple[Any, Any, Any, dict[str, Any] | None]:
    """课表、考试、成绩、校历四路并发。每个请求用独立 Session，避免共享连接池竞态。"""

    def _post(url: str, data: dict[str, Any]) -> Any:
        child = _clone_jw_session(session)
        try:
            return _post_jw_json(child, url, data, timeout=timeout)
        finally:
            child.close()

    def _calendar() -> dict[str, Any] | None:
        child = _clone_jw_session(session)
        try:
            calendar = fetch_calendar(child, timeout=min(timeout, 10.0))
        finally:
            child.close()
        if calendar is None:
            return fetch_calendar(None, timeout=min(timeout, 10.0))
        return calendar

    form = {"xnm": xnm, "xqm": xqm, "queryModel.showCount": "50", "queryModel.currentPage": "1"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        kb_f = pool.submit(_post, KB_API_URL, {"xnm": xnm, "xqm": xqm})
        exam_f = pool.submit(_post, EXAM_API_URL, form)
        score_f = pool.submit(_post, SCORE_API_URL, form)
        cal_f = pool.submit(_calendar)
        return kb_f.result(), exam_f.result(), score_f.result(), cal_f.result()


def _preferred_term(xnm: str | None, xqm: str | None) -> tuple[str, str] | None:
    """显式学期，或与日期推断一致的缓存学期。缓存和日期不一致时返回 None，改走课表页。"""
    if xnm and xqm:
        return xnm, xqm
    guessed = _term_from_calendar(None)
    cached = _load_cached_term()
    if cached and cached != guessed:
        return None
    return cached or guessed


def _pull_with_term_fallback(
    session: requests.Session,
    xnm: str | None,
    xqm: str | None,
    timeout: float,
) -> tuple[Any, Any, Any, dict[str, Any] | None, list[dict[str, Any]] | None, list[dict[str, Any]] | None, dict[str, list[str]]]:
    """先用缓存/日期学期直连四接口；401、登录跳转或全空时再走 KB_INDEX 续签。"""
    kb_json = exam_json = score_json = None
    calendar: dict[str, Any] | None = None
    preferred = _preferred_term(xnm, xqm)
    needs_renew = preferred is None
    populated = False
    if preferred is not None:
        use_xnm, use_xqm = preferred
        try:
            kb_json, exam_json, score_json, calendar = _parallel_jw_pull(session, use_xnm, use_xqm, timeout)
            populated = any(
                (
                    _jw_has_rows(kb_json, "kbList"),
                    _jw_has_rows(exam_json, "items"),
                    _jw_has_rows(score_json, "items"),
                )
            )
        except NeedsReauthError:
            needs_renew = True
    else:
        use_xnm, use_xqm = xnm or "", xqm or ""
    if needs_renew or not populated:
        detected_xnm, detected_xqm = _ensure_jw_session(session, timeout=timeout)
        if calendar is None:
            calendar = fetch_calendar(session, timeout=min(timeout, 10.0))
            if calendar is None:
                calendar = fetch_calendar(None, timeout=min(timeout, 10.0))
        fallback_xnm, fallback_xqm = _term_from_calendar(calendar)
        use_xnm = xnm or detected_xnm or fallback_xnm
        use_xqm = xqm or detected_xqm or fallback_xqm
        kb_json, exam_json, score_json, calendar_retry = _parallel_jw_pull(session, use_xnm, use_xqm, timeout)
        if calendar is None:
            calendar = calendar_retry
    _store_cached_term(use_xnm, use_xqm)
    raw_exams = exam_json.get("items") if isinstance(exam_json, dict) else None
    raw_scores = score_json.get("items") if isinstance(score_json, dict) else None
    batch_sessions = (
        _fetch_exam_batch_sessions(session, use_xnm, use_xqm, raw_exams, timeout=min(timeout, 10.0))
        if isinstance(raw_exams, list) and raw_exams
        else {}
    )
    return kb_json, exam_json, score_json, calendar, raw_exams, raw_scores, batch_sessions


def parse_academic_summary(html: str) -> dict[str, str] | None:
    """读取全课程 GPA 和累计学分，保留教务原始小数位。"""
    content = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    # 教务把本地化的学分标签拼入 JS 字符串，标签原文写在调用旁的注释中。
    content = re.sub(
        r"""['"]\s*\+\s*\$\.i18n\.[a-zA-Z]+\([^()\r\n]*\)\s*/\*\s*"""
        r"""(要求学分|获得学分|未获得学分)\s*\*/\s*\+\s*['"]""",
        r" \1",
        content,
    )
    # 部分标签位于内嵌的 HTML 字符串中，保留脚本里的文本。
    content = re.sub(r"<[^>]+>", " ", unescape(content))
    number = r"([0-9]+(?:\.[0-9]+)?)(?![\d.])"
    gpa = re.search(r"平均学分绩点\s*(?:[（(]\s*GPA\s*[）)]\s*)?[:：]\s*" + number, content)
    credits = re.search(
        r"要求学分\s*[:：]\s*" + number
        + r"\s+获得学分\s*[:：]\s*" + number
        + r"\s+未获得学分\s*[:：]\s*" + number,
        content,
    )
    if gpa is None or credits is None or not re.search(r"当前\s*所有\s*课程", content):
        return None
    return {
        "gpa": gpa[1],
        "required_credits": credits[1],
        "earned_credits": credits[2],
        "missing_credits": credits[3],
        "scope": "当前所有课程",
    }


def fetch_academic_summary(session: requests.Session, *, timeout: float = 10.0) -> dict[str, str] | None:
    """单次只读请求，汇总缺失时仍可同步单科成绩。"""
    try:
        response = session.get(
            ACADEMIC_SUMMARY_URL, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=False
        )
        if response.status_code != 200 or _is_login_redirect(response.url, response.text):
            return None
        summary = parse_academic_summary(response.text)
    except requests.RequestException:
        return None
    if summary is not None:
        summary["fetched_at"] = _now_iso()
    return summary


def _innovation_page(payload: Any, page: int, expected_total: int | None) -> tuple[list[dict], int]:
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("Invalid N4780 items")
    total = payload.get("totalCount")
    current = payload.get("currentPage")
    if type(total) is not int or total < 0 or (expected_total is not None and total != expected_total):
        raise ValueError("Invalid N4780 totalCount")
    if current is not None and current != page:
        raise ValueError("Unexpected N4780 currentPage")
    items = payload["items"]
    remaining = max(total - (page - 1) * INNOVATION_PAGE_SIZE, 0)
    if len(items) != min(remaining, INNOVATION_PAGE_SIZE):
        raise ValueError("Incomplete N4780 page")
    rows = []
    for item in items:
        if not isinstance(item, dict) or not INNOVATION_FIELDS.keys() & item.keys():
            raise ValueError("Invalid N4780 row")
        row = {field: item.get(key) for key, field in INNOVATION_FIELDS.items()}
        if any(
            value is not None and (
                type(value) not in (str, int, float) or (isinstance(value, float) and not math.isfinite(value))
            )
            for value in row.values()
        ):
            raise ValueError("Invalid N4780 field")
        rows.append(row)
    return rows, total


def fetch_innovation(session: requests.Session, *, timeout: float = 10.0) -> tuple[list[dict], str]:
    """仅返回完整的 N4780 快照；错误或分页不完整时丢弃本次结果。"""
    rows: list[dict] = []
    total = None
    try:
        for page in range(1, INNOVATION_MAX_PAGES + 1):
            payload = _post_jw_json(session, INNOVATION_API_URL, {
                "queryModel.showCount": str(INNOVATION_PAGE_SIZE),
                "queryModel.currentPage": str(page),
            }, timeout=timeout)
            page_rows, total = _innovation_page(payload, page, total)
            rows.extend(page_rows)
            if len(rows) == total:
                return rows, "ok"
            if total > INNOVATION_MAX_PAGES * INNOVATION_PAGE_SIZE:
                break
    except NeedsReauthError:
        return [], "needs_reauth"
    except (NeedsVpnError, requests.Timeout, requests.ConnectionError):
        return [], "needs_vpn"
    except (requests.RequestException, RuntimeError, ValueError):
        pass
    return [], "error"


def fetch_all(
    cookies_path: Path,
    *,
    xnm: str | None = None,
    xqm: str | None = None,
    session: requests.Session | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """只读拉取课表、考试、成绩、校历、官方学业汇总与创新创业学分。"""
    own = session is None
    if own:
        sys_ip = _system_jw_ip()
        if sys_ip and _is_private_ip(sys_ip):
            sess = _open_direct_jw_session()
        else:
            sess, _ = _make_jw_session(timeout=min(timeout, 12.0))
    else:
        sess = session
    try:
        _load_cookies_into_session(sess, cookies_path)
        if own:
            kb_json, exam_json, score_json, calendar, raw_exams, raw_scores, batch_sessions = _pull_with_term_fallback(
                sess, xnm, xqm, timeout
            )
        else:
            detected_xnm, detected_xqm = _ensure_jw_session(sess, timeout=timeout)
            calendar = fetch_calendar(sess, timeout=min(timeout, 10.0))
            if calendar is None:
                calendar = fetch_calendar(None, timeout=min(timeout, 10.0))

            fallback_xnm, fallback_xqm = _term_from_calendar(calendar)
            use_xnm = xnm or detected_xnm or fallback_xnm
            use_xqm = xqm or detected_xqm or fallback_xqm

            kb_json = _post_jw_json(sess, KB_API_URL, {"xnm": use_xnm, "xqm": use_xqm}, timeout=timeout)
            exam_json = _post_jw_json(
                sess,
                EXAM_API_URL,
                {"xnm": use_xnm, "xqm": use_xqm, "queryModel.showCount": "50", "queryModel.currentPage": "1"},
                timeout=timeout,
            )
            score_json = _post_jw_json(
                sess,
                SCORE_API_URL,
                {"xnm": use_xnm, "xqm": use_xqm, "queryModel.showCount": "50", "queryModel.currentPage": "1"},
                timeout=timeout,
            )
            raw_exams = exam_json.get("items") if isinstance(exam_json, dict) else None
            raw_scores = score_json.get("items") if isinstance(score_json, dict) else None
            batch_sessions = (
                _fetch_exam_batch_sessions(sess, use_xnm, use_xqm, raw_exams, timeout=min(timeout, 10.0))
                if isinstance(raw_exams, list) and raw_exams
                else {}
            )
        summary_timeout = min(timeout, 10.0)
        if own:
            # 两份汇总沿用已验证/续签的 Cookie，各用独立会话并行读取。
            with _clone_jw_session(sess) as child, ThreadPoolExecutor(max_workers=2) as pool:
                innovation_future = pool.submit(fetch_innovation, child, timeout=summary_timeout)
                academic_summary = fetch_academic_summary(sess, timeout=summary_timeout)
                innovation, innovation_status = innovation_future.result()
        else:
            academic_summary = fetch_academic_summary(sess, timeout=summary_timeout)
            innovation, innovation_status = fetch_innovation(sess, timeout=summary_timeout)
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise NeedsVpnError(
            "NEEDS_VPN: 连接教务系统超时或网络不可达，请确认已连接校园网或开启 aTrust 零信任后重试"
        ) from exc
    finally:
        if own:
            sess.close()

    synced_at = _now_iso()
    timetable = parse_timetable(kb_json.get("kbList") if isinstance(kb_json, dict) else None)
    tasks = parse_exams(
        raw_exams,
        synced_at=synced_at,
        score_items=raw_scores,
        batch_sessions=batch_sessions,
    )
    scores = parse_scores(raw_scores)

    result: dict[str, Any] = {
        "tasks": tasks,
        "scores": scores,
        "academic_summary": academic_summary,
        "innovation": innovation,
        "innovation_complete": innovation_status == "ok",
        "innovation_status": innovation_status,
        "innovation_fetched_at": synced_at,
        "timetable": timetable,
    }
    if calendar is not None:
        result["calendar"] = {
            "start": calendar["start"],
            "end": calendar["end"],
            "weeks": calendar["weeks"],
        }
    return result


def _has_captcha_or_challenge(page) -> str | None:
    """检测 SSO 页面是否出现可见的验证码输入框/图形码/滑块/短信验证挑战；有则返回命中原因。"""
    try:
        hit = page.evaluate("""() => {
            const vis = el => {
                if (!el) return false;
                const s = window.getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden' && el.offsetWidth > 0 && el.offsetHeight > 0;
            };
            for (const inp of document.querySelectorAll('input')) {
                if (!vis(inp)) continue;
                const ph = (inp.placeholder || '');
                const nm = (inp.name || '').toLowerCase();
                if (ph.includes('验证') || ph.includes('动态码') || nm.includes('captcha') || nm.includes('verify') || nm.includes('smscode')) {
                    return 'input:' + (inp.name || inp.placeholder);
                }
            }
            for (const sel of ['img[src*="captcha" i]', '.geetest_holder', '.nc_wrapper', '.verify-bar-area', '.slide-verify']) {
                const el = document.querySelector(sel);
                if (vis(el)) return 'widget:' + sel;
            }
            return null;
        }""")
        return hit
    except Exception:
        return None


def login_with_credentials(
    username: str,
    password: str,
    cookies_out: Path,
    *,
    headless: bool = True,
    timeout_ms: int = 30000,
) -> str:
    """用 Playwright（系统 Edge + 公网 IP host-resolver-rules）单次提交 SSO 登录并保存 Cookie。

    - 遇到验证码/滑块/短信验证立刻抛出 `NeedsReauthError`，绝不重试。
    - 不落盘用户名与密码。
    """
    from playwright.sync_api import sync_playwright

    cache_tmp = ROOT / ".cache" / "tmp"
    cache_tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(cache_tmp)
    os.environ["TMP"] = str(cache_tmp)
    os.environ["TEMP"] = str(cache_tmp)

    # 清除代理环境变量，防止校园站流量被本地代理劫持
    saved_proxies = {}
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        if k in os.environ:
            saved_proxies[k] = os.environ.pop(k)

    try:
        launch_args = _playwright_jw_launch_args()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="msedge",
                headless=headless,
                args=launch_args,
            )
            context = browser.new_context(ignore_https_errors=True)
            page = context.new_page()
            try:
                try:
                    resp = page.goto(SSO_LOGIN_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    raise NeedsVpnError(
                        "NEEDS_VPN: 打开教务登录页超时或网络不可达，请确认已连接校园网或开启 aTrust 零信任后重试"
                    ) from exc
                if resp is not None and resp.status == 483:
                    raise NeedsVpnError(
                        "NEEDS_VPN: 教务系统返回 HTTP 483（仅限校园网/零信任访问），请先连接校园网或开启 aTrust 零信任"
                    )
                page.wait_for_selector('input[name="username"]', timeout=15000)
                page.wait_for_timeout(1500)

                challenge = _has_captcha_or_challenge(page)
                if challenge:
                    raise NeedsReauthError(f"NEEDS_REAUTH: SSO 登录页出现验证挑战 ({challenge})，已中止不重试")

                page.locator('input[placeholder*="学工号"], input[name="username"]').first.fill(username)
                page.locator('input[type="password"]').first.fill(password)
                page.wait_for_timeout(300)
                page.locator('button[type="submit"], button:has-text("登 录"), button:has-text("登录")').first.click()

                try:
                    page.wait_for_url("**/jwglxt/**", timeout=timeout_ms)
                except Exception:
                    challenge = _has_captcha_or_challenge(page)
                    if challenge:
                        raise NeedsReauthError(f"NEEDS_REAUTH: 提交后触发验证挑战 ({challenge})，已中止不重试") from None
                    hint = ""
                    try:
                        err_text = page.evaluate("""() => {
                            const sels = ['.el-message', '.ant-message', '.error', '.err-msg', '[role="alert"]', '.tips', '.msg'];
                            for (const s of sels) {
                                const el = document.querySelector(s);
                                if (el && el.innerText && el.innerText.trim()) return el.innerText.trim();
                            }
                            return '';
                        }""")
                        if err_text:
                            hint = f" / 页面提示: {err_text[:120]}"
                    except Exception:
                        pass
                    raise NeedsReauthError(f"NEEDS_REAUTH: 登录未跳转至教务首页 (当前 URL: {page.url}{hint})") from None

                page.wait_for_load_state("domcontentloaded", timeout=15000)
                final_url = page.url
                if "jwglxt.zstu.edu.cn/jwglxt/" not in final_url or "login_slogin" in final_url:
                    raise NeedsReauthError(f"NEEDS_REAUTH: 最终落地页非教务首页 ({final_url})")

                cookies = context.cookies()
                cookies_out.parent.mkdir(parents=True, exist_ok=True)
                cookies_out.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
                return final_url
            finally:
                context.close()
                browser.close()
    finally:
        for k, v in saved_proxies.items():
            os.environ[k] = v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="浙江理工大学正方教务系统只读适配器")
    ap.add_argument("--cookies", default=str(ROOT / ".cache" / "jw-cookies.json"), help="Cookie JSON 路径")
    ap.add_argument("--out", help="输出 JSON 路径（省略则打印到 stdout）")
    ap.add_argument("--xnm", help="可选学年参数（如 2026）")
    ap.add_argument("--xqm", help="可选学期参数（3=第一学期, 12=第二学期）")
    ap.add_argument("--login", action="store_true", help="使用学号/密码通过 Playwright SSO 单次登录并保存 Cookie")
    ap.add_argument("--username", help="配合 --login 使用（也可设环境变量 ZSTU_JW_USER）")
    ap.add_argument("--password", help="配合 --login 使用（也可设环境变量 ZSTU_JW_PASS）")
    ap.add_argument("--headed", action="store_true", help="配合 --login 显示浏览器窗口")
    args = ap.parse_args(argv)

    cookies_path = Path(args.cookies)

    if args.login:
        user = args.username or os.environ.get("ZSTU_JW_USER", "")
        pwd = args.password or os.environ.get("ZSTU_JW_PASS", "")
        if not user or not pwd:
            print("ERROR: --login 需要 --username/--password 或 ZSTU_JW_USER/ZSTU_JW_PASS", file=sys.stderr)
            return 2
        try:
            final_url = login_with_credentials(user, pwd, cookies_path, headless=not args.headed)
        except NeedsReauthError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except NeedsVpnError as exc:
            print(str(exc), file=sys.stderr)
            return 3
        except Exception as exc:
            print(f"ERROR: 登录失败: {exc}", file=sys.stderr)
            return 1
        print(f"LOGGED_IN {final_url}")
        return 0

    if not cookies_path.is_file():
        print(f"NEEDS_REAUTH: cookie file missing ({cookies_path})", file=sys.stderr)
        return 2

    try:
        payload = fetch_all(cookies_path, xnm=args.xnm, xqm=args.xqm)
    except NeedsReauthError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except NeedsVpnError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"ERROR: 教务同步失败: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
