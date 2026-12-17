"""前端学期设置与课表 SSE 实时刷新静态契约测试（快速、无浏览器依赖）。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_index_html_four_asset_versions_consistent():
    html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
    matches = re.findall(r'(?:href|src)="(style\.css|timetable\.css|app\.js|timetable\.js)\?v=([^"]+)"', html)
    assert len(matches) == 4, f'Expected 4 versioned assets, got {matches}'
    names = [name for name, _ in matches]
    versions = {ver for _, ver in matches}
    assert set(names) == {'style.css', 'timetable.css', 'app.js', 'timetable.js'}
    assert len(versions) == 1, f'Asset versions must match across all 4 files: {matches}'


def test_frontend_term_api_and_timetable_sse_wired():
    app_js = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
    tt_js = (ROOT / 'web' / 'timetable.js').read_text(encoding='utf-8')

    # SSE update 解析 reason 并针对 timetable / term 刷新课表
    assert 'es.addEventListener("update", (event) =>' in app_js
    assert 'reasons.has("timetable") || reasons.has("term")' in app_js
    assert 'timetable.refresh' in app_js

    # timetable.js 接入 /api/term 读写、迁移守卫与 404/405/501 fallback
    assert 'api + "/api/term"' in tt_js
    assert 'fetchTerm()' in tt_js
    assert 'status === 404 || status === 405 || status === 501' in tt_js
    assert '!isRemoteViewer' in tt_js
    assert 'return { open, refresh' in tt_js
    assert 'refreshSchedule' in tt_js
