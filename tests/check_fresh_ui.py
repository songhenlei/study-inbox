"""从项目根目录运行 python -B tests/check_fresh_ui.py tests/.tmp-fresh-1，目录须是新目录。

用本机 Chrome 验收，保留副本供 pytest 复跑。只访问副本的两个本机端口。
"""
import os
import shutil
import socket
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HOST = '127.0.0.1'
API = f'http://{HOST}:8796'
WEB = f'{API}/web/'


def copy_project(target):
    target.mkdir()
    ignore = shutil.ignore_patterns('.cache', '.venv', '.pytest_cache', '.tmp-*', '__pycache__',
                                    '*.sqlite3*', '*.db', '*.pyc', target.name)
    for name in ('server', 'core', 'web', 'adapters', 'tests', 'docs', 'samples'):
        shutil.copytree(ROOT / name, target / name, ignore=ignore)
    for name in ('README.md', 'start.cmd'):
        shutil.copyfile(ROOT / name, target / name)
    print('全新副本', target)
    assert not any((target / p).exists() for p in ('.cache', '.venv', 'server/tasks.sqlite3'))
    assert not list(target.rglob('__pycache__'))


@contextmanager
def services(target):
    sys.path.insert(0, str(target))
    os.environ.pop('STUDY_INBOX_COOKIES', None)
    os.environ['STUDY_INBOX_DB'] = str(target / 'server/tasks.sqlite3')
    from server import app
    assert app.ROOT == target
    handler = partial(SimpleHTTPRequestHandler, directory=str(target))
    with ThreadingHTTPServer((HOST, 8797), handler) as static, socket.socket() as sock:
        sock.bind((HOST, 8796))
        server = uvicorn.Server(uvicorn.Config(app.app, log_level='error', loop='asyncio'))
        threads = [threading.Thread(target=static.serve_forever, daemon=True),
                   threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)]
        for thread in threads:
            thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            yield
        finally:
            static.shutdown()
            server.should_exit = True
            for thread in threads:
                thread.join(timeout=5)


def check_empty(page):
    for endpoint in ('tasks', 'timetable'):
        assert page.request.get(f'{API}/api/{endpoint}').json() == []
    platforms = page.request.get(API + '/api/adapters').json()
    print('平台', platforms)
    assert {'chaoxing', 'yiban', 'yuketang', 'jw', 'mooc'} <= {p['platform'] for p in platforms}
    assert not any(p['logged_in'] for p in platforms)
    page.goto(WEB + '?apiPort=8796')
    empty = page.locator('#inbox .empty')
    expect(empty).to_contain_text('还没有作业或考试')
    login = page.locator('#login-banner')
    expect(login.locator('.platform-row button')).to_have_text(['登录'] * len(platforms))
    expect(login).to_contain_text('教务')
    expect(login).to_contain_text('自动同步')
    print('首页', empty.inner_text().splitlines(), login.inner_text().splitlines())
    empty.get_by_role('button', name='连接平台').click()
    expect(login).to_be_focused()
    page.locator('#sync-button').click()
    toast = page.locator('.toast')
    expect(toast).to_contain_text('尚未连接平台')
    print('全部同步', toast.locator('.toast-body').inner_text())
    toast.get_by_role('button', name='连接平台').click()
    expect(login).to_be_focused()
    page.set_viewport_size({'width': 375, 'height': 812})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    empty.get_by_role('button', name='导入课表').click()
    expect(page.locator('#tt-import')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.tt-empty')).to_contain_text('还没有课表')
    page.locator('.ios-tab[data-tab=homework]').click()
    empty.get_by_role('button', name='手动导入').click()


def check_pastes(page):
    today = date.today()
    future = today + timedelta(days=3)
    cases = [
        ('第二章练习 2026-12-18', '第二章练习', 'homework', '', '2026-12-18'),
        ('12月20日前提交 实验报告', '实验报告', 'homework', '', f'{today.year}-12-20'),
        ('明天 交 英语作业', '英语作业', 'homework', '', str(today + timedelta(days=1))),
        (f'《大学物理》期末考试 {future} 09:00', '期末考试', 'exam', '大学物理', f'{future}T09:00'),
        (f'课程：高数，第三章作业 截止：{future} 18:00', '第三章作业', 'homework', '高数', f'{future}T18:00'),
        (f'截止时间：{future} 15:30 数据结构作业', '数据结构作业', 'homework', '', f'{future}T15:30'),
        ('乱写一行', '乱写一行', 'notice', '', ''),
    ]
    for i, (text, title, kind, course, due) in enumerate(cases):
        if i:
            page.locator('.header-actions [data-import]').click()
        page.locator('#paste-text').fill(text)
        page.locator('#parse-form button').click()
        expect(page.locator('#draft-title')).to_have_value(title)
        expect(page.locator('#draft-type')).to_have_value(kind)
        expect(page.locator('#draft-course')).to_have_value(course)
        exact = 'T' in due
        expect(page.locator('#draft-date')).to_have_value(due if exact else '')
        if due and not exact:
            expect(page.locator('#draft-hint')).to_contain_text(due)
        with page.expect_response(lambda r: r.url == API + '/api/tasks' and r.request.method == 'POST') as result:
            page.locator('#draft-form button').click()
        row = result.value.json()
        assert result.value.status == 201 and row['status'] == 'todo'
        assert row['due_at'] == (due + ':00' if exact else None)
        assert row['due_date_hint'] == (due if due and not exact else None)
        print(text, '→', result.value.status, row['title'], row['type'], row['course'], row['due_at'], row['status'])
        expect(page.locator('#inbox').get_by_role('heading', name=title, exact=True)).to_be_visible()
        if i == 0:
            page.set_viewport_size({'width': 1440, 'height': 900})
    expect(page.locator('[data-filter=unsubmitted]')).to_have_attribute('aria-checked', 'true')
    page.reload()
    expect(page.locator('#inbox h3')).to_have_count(6)
    page.locator('.side-item[data-tab=exam]').click()
    expect(page.locator('#inbox h3')).to_have_text('期末考试')
    assert len(page.request.get(API + '/api/tasks').json()) == len(cases)
    with page.expect_download() as download:
        page.locator('#export-calendar').click()
    data = download.value.path().read_text(encoding='utf-8')
    print(download.value.suggested_filename, data.count('BEGIN:VEVENT'), '个事件')
    print('\n'.join(line for line in data.splitlines() if line.startswith(('DTSTART', 'SUMMARY'))))
    assert data.count('BEGIN:VEVENT') == sum('T' in due for *_, due in cases)
    for _, title, _, course, due in cases:
        if 'T' not in due:
            assert title not in data
            continue
        stamp = due.replace('-', '').replace(':', '') + '00'
        summary = title + (f'（{course}）' if course else '')
        assert f'DTSTART;TZID=Asia/Shanghai:{stamp}\nSUMMARY:{summary}\n' in data


if __name__ == '__main__':
    target = Path(sys.argv[1]).resolve()
    copy_project(target)
    if shutil.which('node'):
        os.environ.setdefault('PLAYWRIGHT_NODEJS_PATH', shutil.which('node'))
    with services(target), sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900}, timezone_id='Asia/Shanghai')
            page.set_default_timeout(6000)
            errors = []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)

            def local_only(route):
                url = route.request.url
                if url.startswith((WEB, API + '/api/')) and '/api/sync/' not in url and '/api/login/' not in url:
                    return route.continue_()
                errors.append('意外请求 ' + url)
                route.abort()

            page.route('**/*', local_only)
            check_empty(page)
            check_pastes(page)
            assert not errors, errors
            print('Chrome 验收通过，无页面错误、控制台错误或登录/同步请求。')
        finally:
            browser.close()
