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
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ.setdefault("TMP", str(CACHE / "tmp"))
os.environ.setdefault("TEMP", str(CACHE / "tmp"))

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
        "cookies": ("yiban_uid", "YBUID"),
        "home": "https://www.yiban.cn/",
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
        page.goto(cfg["url"], wait_until="domcontentloaded", timeout=60000)
        print(f"READY {args.platform} -> 请在窗口里登录", flush=True)

        deadline = time.time() + args.minutes * 60
        ok = False
        while time.time() < deadline:
            try:
                names = {c["name"] for c in ctx.cookies()}
                if set(cfg["cookies"]) & names:
                    ok = True
                    break
                home_prefix = cfg["home"].split("?")[0]
                if home_prefix and page.url.startswith(home_prefix):
                    ok = True
                    break
            except Exception:
                pass
            time.sleep(2)

        if ok:
            out.write_text(
                json.dumps(ctx.cookies(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"LOGGED_IN cookies -> {out}", flush=True)
        else:
            print("TIMEOUT", flush=True)
        time.sleep(2)
        ctx.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
