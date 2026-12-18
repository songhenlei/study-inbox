"""适配器注册表：新增平台只改这里 + 加一个 adapters/<platform>.py。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]

ADAPTERS: dict[str, dict[str, str]] = {
    "chaoxing": {
        "label": "学习通",
        "script": "adapters/chaoxing.py",
        "cookies": ".cache/chaoxing-cookies.json",
    },
    "yiban": {
        "label": "易班优课",
        "script": "adapters/yiban.py",
        "cookies": ".cache/yiban-cookies.json",
    },
    "yuketang": {
        "label": "雨课堂",
        "script": "adapters/yuketang.py",
        "cookies": ".cache/yuketang-cookies.json",
    },
    "jw": {
        "label": "教务",
        "script": "adapters/jw.py",
        "cookies": ".cache/jw-cookies.json",
    },
    "mooc": {
        "label": "中国大学MOOC",
        "script": "adapters/mooc.py",
        "cookies": ".cache/mooc-cookies.json",
    },
}


def get(platform: str) -> dict[str, str] | None:
    return ADAPTERS.get(platform)


def has_yiban_session(cookies: object) -> bool:
    if not isinstance(cookies, list):
        return False
    now = time.time()
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        value = cookie.get("value")
        expires = cookie.get("expires", -1)
        domain = str(cookie.get("domain", "")).lower().lstrip(".")
        name = cookie.get("name")
        if not isinstance(value, str) or not value.strip():
            continue
        if not isinstance(expires, (int, float)) or (expires != -1 and expires <= now):
            continue
        if name == "yiban_user_token" and (domain == "yiban.cn" or domain.endswith(".yiban.cn")):
            return True
        if name in ("user_token", "sessionid", "yiban_id", "user_id") and (
            domain == "yooc.me" or domain.endswith(".yooc.me")
        ):
            return True
    return False


def _logged_in(platform: str, path: Path) -> bool:
    if platform != "yiban":
        return path.is_file()
    try:
        return has_yiban_session(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return False


def describe() -> list[dict[str, object]]:
    out = []
    for key, cfg in ADAPTERS.items():
        out.append(
            {
                "platform": key,
                "label": cfg["label"],
                "logged_in": _logged_in(key, ROOT / cfg["cookies"]),
            }
        )
    return out


OPEN_HOSTS = {
    'chaoxing': ('chaoxing.com',),
    'yiban': ('yooc.me', 'yiban.cn'),
    'mooc': ('icourse163.org',),
    'yuketang': ('yuketang.cn',),
    'jw': ('jwglxt.zstu.edu.cn', 'sso.zstu.edu.cn', 's.zstu.edu.cn'),
}


def is_platform_url(platform: str, url: str) -> bool:
    if any(char.isspace() or ord(char) < 32 or char == '\\' for char in url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme in ('http', 'https')
        and bool(host)
        and parsed.username is None
        and port != 0
        and any(host == suffix or host.endswith('.' + suffix)
                for suffix in OPEN_HOSTS.get(platform, ()))
    )
