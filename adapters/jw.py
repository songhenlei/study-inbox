"""浙江理工大学教务系统（正方 V-9.0，jwglxt.zstu.edu.cn）只读适配器。

- 登录：
  - 交互浏览器登录：`python adapters/login.py --platform jw`
  - 或凭据单次登录：`python adapters/jw.py --login --cookies .cache/jw-cookies.json`
    （凭据从环境变量 `ZSTU_JW_USER` / `ZSTU_JW_PASS` 或 `--username` / `--password` 读取，不落盘密码；遇验证码立刻报 `NEEDS_REAUTH` 退出）
- 同步（只读）：
  - `python adapters/jw.py --cookies .cache/jw-cookies.json --out out.json`
  - 走 `adapters/zstu_net.py` 公网 IP 直连（免 VPN，不走代理），拉取：
    1. 个人课表（`POST /jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151`）
    2. 考试安排（`POST /jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105`）
    3. 课程成绩（`POST /jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005`）
    4. 校历（`GET https://s.zstu.edu.cn/portal-api/homepage/schoolCalendar/get`）

只读，不选课、不提交业务表单、不进入任何考试作答页。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.zstu_net import make_session, playwright_host_rules
from core.timetable import _entry as validate_timetable_entry

JW_BASE = "https://jwglxt.zstu.edu.cn"
SSO_LOGIN_URL = f"{JW_BASE}/sso/jasiglogin"
KB_INDEX_URL = f"{JW_BASE}/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default"
KB_API_URL = f"{JW_BASE}/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151"
EXAM_API_URL = f"{JW_BASE}/jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105"
EXAM_NOTICE_URL = f"{JW_BASE}/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default"
SCORE_API_URL = f"{JW_BASE}/jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005"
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


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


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

    # YYYY-MM-DD(HH:MM-HH:MM) or YYYY-MM-DD HH:MM-HH:MM (also handles Chinese parens / slashes)
    m = re.search(
        r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\s*[（(\s]?\s*(\d{1,2}):(\d{2})(?:\s*[-~至]\s*(\d{1,2}):(\d{2}))?",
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


def parse_exams(items: list[dict[str, Any]] | None, *, synced_at: str | None = None) -> list[dict[str, Any]]:
    """把正方考试查询 `items[]` 转成 Study Inbox 标准任务列表。"""
    if not isinstance(items, list):
        return []
    stamp = synced_at or _now_iso()
    now_dt = datetime.fromisoformat(stamp)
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

        # 已过考试结束（或开始）时间标为 done，由 store.prune_completed 保留考试历史
        ref_iso = end_iso or start_iso
        status = "todo"
        if ref_iso:
            try:
                if datetime.fromisoformat(ref_iso) < now_dt:
                    status = "done"
            except ValueError:
                pass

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
        }
        jd = _clean(item.get("jd"))
        xfjd = _clean(item.get("xfjd"))
        xf = _clean(item.get("xf"))
        if jd:
            row["jd"] = jd
        if xfjd:
            row["xfjd"] = xfjd
        if xf:
            row["xf"] = xf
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
    if resp.status_code != 200:
        raise RuntimeError(f"教务课表页返回 HTTP {resp.status_code}")
    return _extract_selected_term(resp.text)


def _post_jw_json(session: requests.Session, url: str, data: dict[str, Any], *, timeout: float = 15.0) -> Any:
    resp = session.post(url, data=data, headers=FORM_HEADERS, timeout=timeout, allow_redirects=True)
    if _is_login_redirect(resp.url, resp.text):
        raise NeedsReauthError("NEEDS_REAUTH: 教务会话在查询期间失效")
    if resp.status_code != 200:
        raise RuntimeError(f"教务接口 {url} 返回 HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        if "login" in resp.text[:1000].lower() or "统一身份认证" in resp.text[:2000]:
            raise NeedsReauthError("NEEDS_REAUTH: 教务接口返回登录页") from exc
        raise RuntimeError(f"教务接口 {url} 未返回有效 JSON") from exc


def fetch_all(
    cookies_path: Path,
    *,
    xnm: str | None = None,
    xqm: str | None = None,
    session: requests.Session | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """只读拉取课表、考试、成绩与校历，返回标准字典。"""
    own = session is None
    sess = make_session() if own else session
    try:
        _load_cookies_into_session(sess, cookies_path)
        detected_xnm, detected_xqm = _ensure_jw_session(sess, timeout=timeout)
        calendar = fetch_calendar(sess, timeout=min(timeout, 10.0))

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
    finally:
        if own:
            sess.close()

    synced_at = _now_iso()
    timetable = parse_timetable(kb_json.get("kbList") if isinstance(kb_json, dict) else None)
    tasks = parse_exams(exam_json.get("items") if isinstance(exam_json, dict) else None, synced_at=synced_at)
    scores = parse_scores(score_json.get("items") if isinstance(score_json, dict) else None)

    result: dict[str, Any] = {
        "tasks": tasks,
        "scores": scores,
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
        host_rule = playwright_host_rules()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="msedge",
                headless=headless,
                args=[host_rule],
            )
            context = browser.new_context(ignore_https_errors=True)
            page = context.new_page()
            try:
                page.goto(SSO_LOGIN_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_selector('input[name="username"]', timeout=15000)

                challenge = _has_captcha_or_challenge(page)
                if challenge:
                    raise NeedsReauthError(f"NEEDS_REAUTH: SSO 登录页出现验证挑战 ({challenge})，已中止不重试")

                page.fill('input[name="username"]', username)
                page.fill('input[type="password"]', password)
                page.click('button[type="submit"]')

                try:
                    page.wait_for_url("**/jwglxt/**", timeout=timeout_ms)
                except Exception:
                    challenge = _has_captcha_or_challenge(page)
                    if challenge:
                        raise NeedsReauthError(f"NEEDS_REAUTH: 提交后触发验证挑战 ({challenge})，已中止不重试") from None
                    raise NeedsReauthError(f"NEEDS_REAUTH: 登录未跳转至教务首页 (当前 URL: {page.url})") from None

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
