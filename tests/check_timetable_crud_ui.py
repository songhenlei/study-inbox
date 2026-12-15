"""用临时库和示例课程检查本地 Chrome。运行 python tests/check_timetable_crud_ui.py [截图目录]。"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from check_timetable_ui import ROOT, isolated_server


SAMPLE = dict(day=2, start=3, end=4, name='线性代数', weeks='1-16周(双)',
              teacher='林老师', room='2-S535', kch='00123', credit='2.5')


def check(page, base, output):
    from server.app import store
    store.replace_timetable([
        SAMPLE,
        dict(SAMPLE, weeks='1-15周(单)', teacher='吴老师'),
        dict(day=1, start=1, end=2, name='大学英语', weeks='1-16周', room='A302'),
        dict(day=1, start=6, end=8, name='程序设计', weeks='1-18周', room='实验楼 306'),
        dict(day=3, start=1, end=2, name='高等数学', weeks='1-18周', room='2-N330'),
        dict(day=4, start=6, end=7, name='大学物理', weeks='1-16周', room='B205'),
        dict(day=5, start=3, end=4, name='大学英语', weeks='1-16周', room='A302'),
        dict(day=5, start=8, end=9, name='体育', weeks='1-18周', room='体育馆'),
    ], source='jw')
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    page.clock.set_fixed_time(datetime(2026, 10, 13, 10, 10, tzinfo=timezone(timedelta(hours=8))))
    page.goto(base + '/web/')
    page.locator('.side-item[data-tab=timetable]').click()
    week = page.locator('#tt-week')
    course = page.locator('.tt-course').filter(has_text='线性代数')
    course.click()
    detail = page.locator('#tt-detail')
    for value in ('课程代码', '00123', '学分', '2.5', '教师', '林老师', '2-S535', '1-16周(双)', '教务'):
        expect(detail).to_contain_text(value)
    page.screenshot(path=output / 'as-detail.png')
    detail.get_by_text('关闭').click()
    page.locator('#tt-add').click()
    editor = page.locator('#tt-editor')
    def field(name):
        return editor.locator(f'[name={name}]')

    save = editor.get_by_role('button', name='保存')
    expect(field('weeks')).to_have_value('1-18周')
    page.screenshot(path=output / 'as-add.png')
    for name, value in dict(name='写作', weeks='6-12周(双)', room='A205', teacher='李老师',
                            kch='01234', credit='1.5').items():
        field(name).fill(value)
    for name, value in dict(day='4', start='10', end='12').items():
        field(name).select_option(value)
    save.click()
    expect(editor).not_to_be_visible()
    expect(page.locator('.toast-success')).to_contain_text('已添加课程')
    manual = page.locator('.tt-course').filter(has_text='写作')
    expect(manual).to_have_count(1)
    week.select_option('5')
    expect(manual).to_have_count(0)
    course.click()
    expect(detail).to_contain_text('吴老师')
    page.locator('#tt-edit').click()
    expect(field('weeks')).to_have_value('1-15周(单)')
    field('teacher').fill('王老师')
    save.click()
    expect(course).to_contain_text('王老师')
    week.select_option('6')
    expect(course).to_contain_text('林老师')
    manual.click()
    expect(detail).to_contain_text('人工')
    page.locator('#tt-edit').click()
    for name, value in dict(name='写作', day='4', start='10', end='12', kch='01234', credit='1.5').items():
        expect(field(name)).to_have_value(value)
    field('room').fill('A206')
    save.click()
    expect(manual).to_contain_text('A206')
    manual.click()
    confirmations = []

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.accept()

    page.on('dialog', confirm)
    page.locator('#tt-delete').click()
    expect(manual).to_have_count(0)
    assert len(confirmations) == 1
    assert all(row['source'] == 'jw' for row in store.list_timetable())
    page.locator('#tt-settings').click()
    page.locator('#tt-weeks').fill('18')
    page.locator('#tt-config-form [type=submit]').click()
    expect(page.locator('#tt-cal-badge')).to_contain_text('共 18 周')
    for width in (375, 320):
        page.set_viewport_size({'width': width, 'height': 812})
        page.locator('#tt-today').click()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert page.locator('.tt-toolbar').evaluate('d => d.scrollWidth <= d.clientWidth')
        course.click()
        assert detail.evaluate('d => d.scrollWidth <= d.clientWidth')
        page.keyboard.press('Escape')
        page.locator('#tt-add').click()
        assert editor.evaluate('d => d.scrollWidth <= d.clientWidth')
        expect(field('name')).to_have_value('')
        page.keyboard.press('Escape')
    print('1440x900, 375x812, 320x812 | add, edit, delete, week filter, alternating teachers OK')
    print('Chrome console + page errors:', errors)
    assert not errors


if __name__ == '__main__':
    os.environ['STUDY_INBOX_DEMO'] = '1'
    tmp = ROOT / '.cache' / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else tmp
    out.mkdir(parents=True, exist_ok=True)
    with isolated_server(tmp) as server_url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            tab = browser.new_page(viewport={'width': 1440, 'height': 900}, timezone_id='Asia/Shanghai')
            tab.set_default_timeout(5000)
            check(tab, server_url, out)
            print('Screenshots:', out.resolve())
        finally:
            browser.close()
