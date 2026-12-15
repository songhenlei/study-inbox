"""本机 Chrome 验收。在项目根目录运行 python tests/check_timetable_ui.py [课表.pdf] [截图目录]。"""
import gc
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if shutil.which('node'):
    os.environ.setdefault('PLAYWRIGHT_NODEJS_PATH', shutil.which('node'))


@contextmanager
def isolated_server(output):
    # 只在本次验收进程里挂载静态页。临时端口与数据库都不依赖已运行的服务。
    with tempfile.TemporaryDirectory(dir=output) as tmp, socket.socket() as sock:
        os.environ['STUDY_INBOX_DB'] = str(Path(tmp) / 'ui.db')
        from server.app import app
        app.mount('/web', StaticFiles(directory=ROOT / 'web', html=True))
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='error', loop='asyncio'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started, '本地验收服务启动失败'
            yield f'http://127.0.0.1:{sock.getsockname()[1]}'
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            gc.collect()  # Windows 释放 sqlite3 游标持有的临时库文件句柄


def check_first_paste(page, base):
    for resource in ('timetable', 'tasks'):
        response = page.request.get(f'{base}/api/{resource}')
        print(f'GET /api/{resource}', response.status, response.text())
        assert response.ok and response.json() == []
    empty = page.locator('.tt-empty')
    expect(empty).to_contain_text('还没有课表')
    print('初始页面', empty.inner_text().splitlines())
    empty.get_by_role('button', name='导入课表').click()
    page.locator('[data-tt-mode=text]').click()
    page.locator('#tt-text').fill(
        '周 一 高等数学 (1-2节)5-8周/场地:2-S535/教师:某某\n'
        '周二 英语（3-4节）\n1-16周(双)\n/上课地点：A302\n'
        '周三 写作 (6节)3-14周,18周/教师:林老师')
    page.locator('#tt-import-date').fill('2026-09-07')
    with page.expect_response('**/api/timetable/import') as response:
        page.locator('#tt-import-form [type=submit]').click()
    result = response.value
    print('粘贴课表', result.status, result.text())
    assert result.ok and result.json() == {'count': 3}
    courses = page.locator('.tt-grid .tt-course')
    expect(courses).to_have_count(3)
    expect(courses.locator('.tt-room')).to_have_text(['2-S535', 'A302', '地点待定'])
    expect(courses.locator('.tt-teacher')).to_have_text(['某某', '林老师'])


def check_manual_task(page):
    page.locator('.side-item[data-tab=homework]').click()
    page.locator('#inbox [data-import]').click()
    page.locator('#paste-text').fill('第二章练习 2026-12-18')
    page.locator('#parse-form [type=submit]').click()
    expect(page.locator('#draft-title')).to_have_value('第二章练习')
    expect(page.locator('#draft-date')).to_have_value('2026-12-18T00:00')
    with page.expect_response('**/api/tasks') as response:
        page.locator('#draft-form [type=submit]').click()
    assert response.value.status == 201
    title = page.locator('#inbox').get_by_role('heading', name='第二章练习', exact=True)
    expect(title).to_be_visible()
    page.reload()
    expect(title).to_be_visible()
    print('手动导入', response.value.status, '刷新后可见', title.inner_text())
    with page.expect_download() as download:
        page.locator('#export-calendar').click()
    calendar = download.value.path().read_text(encoding='utf-8').splitlines()
    assert calendar.count('BEGIN:VEVENT') == 1
    assert 'SUMMARY:第二章练习' in calendar
    assert 'DTSTART;TZID=Asia/Shanghai:20261218T000000' in calendar
    print(download.value.suggested_filename, [s for s in calendar if s.startswith(('SUMMARY:', 'DTSTART'))])


def check(page, base, pdf, out, web_base=None):
    errors = []
    testing_bad_pdf = False

    def record_console(msg):
        if msg.type != 'error':
            return
        # Chrome 会把故意上传坏文件时的 HTTP 422 也记作资源加载错误。
        if (testing_bad_pdf and msg.location['url'].endswith('/api/timetable/import')
                and msg.text.startswith('Failed to load resource:') and '422' in msg.text):
            return
        errors.append(msg.text)

    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.on('console', record_console)
    page.route('http://127.0.0.1:8788/**',
               lambda route: route.continue_(url=route.request.url.replace('http://127.0.0.1:8788', base)))
    # 固定为第六周的周二第 3 节，以便复现今天、当前节次及全周 16 个课程块。
    page.clock.set_fixed_time(datetime(2026, 10, 13, 10, 10, tzinfo=timezone(timedelta(hours=8))))
    page.goto((web_base or base) + '/web/')
    page.locator('.side-item[data-tab=timetable]').click()
    check_first_paste(page, base)
    page.locator('#tt-actions [data-tt-import]').click()
    page.locator('#tt-file').set_input_files(pdf)
    page.locator('#tt-import-date').fill('2026-09-07')
    with page.expect_response('**/api/timetable/import', timeout=30000) as response:
        page.locator('#tt-import-form [type=submit]').click()
    result = response.value
    print('POST /api/timetable/import', result.status, result.text())
    assert result.ok and result.json() == {'count': 16}
    entries = page.request.get(base + '/api/timetable').json()
    assert len(entries) == 16
    print('GET /api/timetable', len(entries))
    courses = page.locator('.tt-grid .tt-course')
    expect(courses).to_have_count(16)
    expect(page.locator('.tt-grid .tt-current .tt-dow')).to_contain_text('周二')
    expect(page.locator('.tt-grid .is-live')).to_contain_text('线性代数')
    expect(page.locator('.toast')).to_have_count(0)
    page.screenshot(path=out / 'x-1440.png')
    page.locator('#tt-actions [data-tt-import]').click()
    page.screenshot(path=out / 'x-import.png')
    page.locator('#tt-file').set_input_files(
        {'name': 'broken.pdf', 'mimeType': 'application/pdf', 'buffer': b'plain text'})
    testing_bad_pdf = True
    with page.expect_response('**/api/timetable/import') as response:
        page.locator('#tt-import-form [type=submit]').click()
    assert response.value.status == 422
    message = page.locator('#tt-import .tt-error')
    expect(message).to_have_text('文件不是有效的 PDF')
    assert page.request.get(base + '/api/timetable').json() == entries
    testing_bad_pdf = False
    print('损坏 PDF', response.value.status, message.inner_text(), '原课表未改变')
    page.keyboard.press('Escape')
    page.locator('#tt-prev').click()
    expect(page.locator('#tt-week')).to_have_value('5')
    page.locator('#tt-next').click()
    expect(page.locator('#tt-week')).to_have_value('6')
    for week, teacher in [(14, '陈瑞伞'), (15, '范冰川'), (18, '陈瑞伞')]:
        page.locator('#tt-week').select_option(str(week))
        courses.filter(has_text='马克思主义').click()
        detail = page.locator('#tt-detail')
        expect(detail).to_contain_text(teacher)
        expect(detail).to_contain_text('2-N330')
        detail.get_by_text('关闭').click()
    page.locator('#tt-week').select_option('19')
    expect(courses).to_have_count(0)
    expect(page.locator('.tt-empty')).to_contain_text('没有课')
    page.locator('#tt-today').click()
    page.set_viewport_size({'width': 375, 'height': 812})
    expect(page.locator('.tt-agenda-row')).to_have_count(4)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.locator('.tt-agenda .tt-teacher').evaluate_all(
        'nodes => nodes.every(el => el.scrollWidth <= el.clientWidth)')
    page.screenshot(path=out / 'x-375.png')
    page.locator('.tt-days button').last.click()
    expect(page.locator('.tt-agenda')).to_contain_text('没有课')
    page.locator('#tt-today').click()
    page.locator('.tt-agenda .is-live').click()
    expect(page.locator('#tt-detail')).to_contain_text('陈新')
    page.keyboard.press('Escape')
    page.locator('#tt-settings').click()
    page.locator('#tt-start-date').fill('2026-09-08')
    page.locator('#tt-config-form [type=submit]').click()
    expect(page.locator('#tt-config .tt-error')).to_contain_text('周一')
    page.locator('#tt-start-date').fill('2026-09-07')
    page.locator('#tt-times input').first.fill('07:50')
    page.locator('#tt-config-form [type=submit]').click()
    page.reload()
    page.locator('.ios-tab[data-tab=timetable]').click()
    expect(page.locator('.tt-agenda-time').first).to_contain_text('07:50')
    page.locator('.ios-tab[data-tab=homework]').click()
    expect(page.locator('#inbox')).to_be_visible()
    page.locator('.ios-tab[data-tab=timetable]').click()
    page.locator('#tt-actions [data-tt-import]').click()
    page.locator('[data-tt-mode=text]').click()
    page.locator('#tt-text').fill('写作 (1-2节)1-16周(双)/地点:南楼101/教师:李老师')
    page.locator('#tt-import-form [type=submit]').click()
    expect(page.locator('#tt-import .tt-error')).to_contain_text('上课日')
    assert page.request.get(base + '/api/timetable').json() == entries
    page.locator('#tt-default-day').select_option('2')
    page.locator('#tt-import-form [type=submit]').click()
    expect(page.locator('.tt-agenda .tt-name')).to_have_count(1)
    expect(page.locator('.tt-agenda .tt-name')).to_have_text('写作')
    page.locator('#tt-next').click()
    expect(page.locator('.tt-empty')).to_contain_text('没有课')
    expect(page.locator('.ios-tabbar button')).to_have_count(7)
    print('Week navigation, teacher changes, empty state, settings and paste OK')
    page.set_viewport_size({'width': 1440, 'height': 900})
    check_manual_task(page)
    print('Chrome console + page errors:', errors)
    assert not errors


if __name__ == '__main__':
    if len(sys.argv) > 1:
        sample = Path(sys.argv[1])
    else:
        from test_timetable import SAMPLE as sample
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / '.cache' / 'tmp'
    output.mkdir(parents=True, exist_ok=True)
    with isolated_server(output) as server_url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            tab = browser.new_page(viewport={'width': 1440, 'height': 900}, timezone_id='Asia/Shanghai')
            tab.set_default_timeout(7000)
            check(tab, server_url, sample, output)
            print('Timetable UI checks passed', output.resolve())
        finally:
            browser.close()
