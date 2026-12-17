"""在「带登录态」的浏览器里打开一个平台链接。

为什么需要它：直接 window.open 会落到系统浏览器，那里没有本 App 的 cookie，
每次都要重新扫码。这个脚本用 App 存的 cookie 起一个独立窗口，打开即可用。

用法：python adapters/open.py --platform chaoxing --url "https://..."
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
(CACHE / "tmp").mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(CACHE / "tmp")
os.environ.setdefault("TMP", str(CACHE / "tmp"))
os.environ.setdefault("TEMP", str(CACHE / "tmp"))

COOKIES = {
    "chaoxing": CACHE / "chaoxing-cookies.json",
    "yiban": CACHE / "yiban-cookies.json",
    "mooc": CACHE / "mooc-cookies.json",
    "yuketang": CACHE / "yuketang-cookies.json",
    "jw": CACHE / "jw-cookies.json",
}
ALLOWED_HOSTS = {
    "chaoxing": (".chaoxing.com", "chaoxing.com"),
    "yiban": (".yooc.me", "yooc.me", ".yiban.cn", "yiban.cn"),
    "mooc": (".icourse163.org", "icourse163.org"),
    "yuketang": (".yuketang.cn", "yuketang.cn"),
    "jw": ("jwglxt.zstu.edu.cn", "sso.zstu.edu.cn", "s.zstu.edu.cn"),
}
# 教务需要绕过环境代理并固定公网解析（与 adapters/login.py 的登录窗口一致），
# 否则在开着系统代理的电脑上会打不开，或落到内网解析失败。
ZSTU_DIRECT = {"jw"}


def _zstu_launch_kwargs() -> dict:
    """教务直连参数：清代理环境变量 + host-resolver-rules + 忽略证书问题。"""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)
    kwargs: dict = {"ignore_https_errors": True}
    try:
        from adapters.zstu_net import playwright_host_rules

        kwargs["args"] = [playwright_host_rules()]
    except Exception as exc:  # 解析失败不阻塞打开，交给系统 DNS
        print(f"zstu host rules unavailable: {exc}", file=os.sys.stderr)
    return kwargs


def allowed(platform: str, url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == h.lstrip(".") or host.endswith(h) for h in ALLOWED_HOSTS.get(platform, ()))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=sorted(COOKIES))
    ap.add_argument("--url", required=True)
    args = ap.parse_args()

    if not allowed(args.platform, args.url):
        print("URL host not allowed for platform", file=os.sys.stderr)
        return 2

    path = COOKIES[args.platform]
    if not path.is_file():
        print("no cookies", file=os.sys.stderr)
        return 3
    cookies = json.loads(path.read_text(encoding="utf-8-sig"))

    launch_kwargs: dict = {
        "channel": "msedge",
        "headless": False,
        "viewport": {"width": 1280, "height": 900},
    }
    if args.platform in ZSTU_DIRECT:
        launch_kwargs.update(_zstu_launch_kwargs())

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(CACHE / f"open-{args.platform}"),
            **launch_kwargs,
        )
        ctx.add_cookies(cookies)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
        print("OPENED", flush=True)
        # 用户关掉窗口就退出
        while ctx.pages:
            time.sleep(2)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
