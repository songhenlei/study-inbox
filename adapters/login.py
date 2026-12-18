"""本地登录助手：开一个可见浏览器，用户自己扫码/输密码，登录成功后把 cookie 存到 .cache/。

用法：
    python adapters/login.py --platform chaoxing
    python adapters/login.py --platform mooc
    python adapters/login.py --platform yiban

设计原则：
- 不代填密码，不碰输入框，只负责开窗 + 等 + 存 cookie
- cookie 只写本机 .cache/（gitignore），不上传
- 用户随时关窗即取消
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.registry import has_yiban_session

CACHE = ROOT / ".cache"

PLATFORMS = {
    "chaoxing": {
        "url": "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com",
        "cookies": ("_uid", "uf"),
        "home": "https://i.chaoxing.com/base",
    },
    "mooc": {
        "url": "https://www.icourse163.org/member/login.htm",
        # App 扫码登录后可能无 P_INFO，实际鉴权票据为 STUDY_SESS / STUDY_INFO；
        # 匿名登录页 URL 本身也以 icourse163.org/ 开头，故不设宽泛 home 前缀，改以鉴权 cookie 判据。
        "cookies": ("STUDY_SESS", "STUDY_INFO", "P_INFO"),
        "home": "",
    },
    "yiban": {
        "url": "https://www.yiban.cn/login",
    },
    "yuketang": {
        "url": "https://www.yuketang.cn/",
        # 雨课堂网页版登录后会跳到 /v2/web/index，且带 sessionid
        "cookies": ("sessionid",),
        "home": "https://www.yuketang.cn/v2/web/index",
    },
    "jw": {
        "url": "https://jwglxt.zstu.edu.cn/sso/jasiglogin",
        # 匿名访问教务登录页也可能下发 JSESSIONID/route，故以落地教务首页 URL 为登录成功判据
        "cookies": (),
        "home": "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html",
        "zstu_direct": True,
    },
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    ap.add_argument("--minutes", type=float, default=10)
    args = ap.parse_args()
    (CACHE / "tmp").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("TMP", str(CACHE / "tmp"))
    os.environ.setdefault("TEMP", str(CACHE / "tmp"))

    cfg = PLATFORMS[args.platform]
    out = CACHE / f"{args.platform}-cookies.json"

    launch_kwargs = {
        "channel": "msedge",
        "headless": False,
        "viewport": {"width": 1100, "height": 850},
    }
    if cfg.get("zstu_direct"):
        from adapters.zstu_net import playwright_host_rules
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(k, None)
        launch_kwargs["args"] = [playwright_host_rules()]
        launch_kwargs["ignore_https_errors"] = True

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(CACHE / f"profile-{args.platform}"),
            **launch_kwargs,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        closed = False

        def on_close(_context):
            nonlocal closed
            closed = True

        ctx.on("close", on_close)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(cfg["url"], wait_until="domcontentloaded", timeout=60000)
            print(f"READY {args.platform} -> 请在窗口里登录", flush=True)
            deadline = time.monotonic() + args.minutes * 60
            while time.monotonic() < deadline:
                if closed or page.is_closed():
                    return 2
                cookies = ctx.cookies()
                if _session_ready(args.platform, page.url, cookies):
                    with tempfile.NamedTemporaryFile(
                        mode="w", encoding="utf-8", dir=CACHE, delete=False
                    ) as output:
                        staged = Path(output.name)
                        try:
                            json.dump(cookies, output, ensure_ascii=False, indent=2)
                            output.close()
                            staged.replace(out)
                        finally:
                            output.close()
                            staged.unlink(missing_ok=True)
                    print(f"LOGGED_IN cookies -> {out}", flush=True)
                    return 0
                page.wait_for_timeout(1000)
            return 3
        except Error:
            if closed or page.is_closed():
                return 2
            raise
        finally:
            if not closed:
                ctx.close()


def _session_ready(platform: str, url: str, cookies: list[dict]) -> bool:
    if platform == "yiban":
        return has_yiban_session(cookies)
    cfg = PLATFORMS[platform]
    return bool(set(cfg["cookies"]) & {cookie["name"] for cookie in cookies}) or (
        bool(cfg["home"]) and url.startswith(cfg["home"])
    )


if __name__ == "__main__":
    code = main()
    if code:
        print({2: "CANCELLED", 3: "TIMEOUT"}[code], file=sys.stderr, flush=True)
    raise SystemExit(code)
