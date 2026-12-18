"""适配器注册表：新增平台只改这里 + 加一个 adapters/<platform>.py。"""

from __future__ import annotations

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


def describe() -> list[dict[str, object]]:
    out = []
    for key, cfg in ADAPTERS.items():
        out.append(
            {
                "platform": key,
                "label": cfg["label"],
                "logged_in": (ROOT / cfg["cookies"]).is_file(),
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
