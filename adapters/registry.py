"""适配器注册表：新增平台只改这里 + 加一个 adapters/<platform>.py。"""

from __future__ import annotations

from pathlib import Path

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
