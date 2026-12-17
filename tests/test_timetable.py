import json
import os
import sqlite3
from pathlib import Path

import pytest

from core.store import Store
from core.timetable import _column, parse_json, parse_text, timetable_entries, weeks_contain


SAMPLE = Path(os.environ['STUDY_INBOX_SAMPLE_PDF']) if os.environ.get('STUDY_INBOX_SAMPLE_PDF') else None
CELL = '大学生生涯规划◇ (1-2节)5-8周/校区:下沙校区/场地:2-S535/教师:陆老师,楼老师/教学班:示例'


@pytest.mark.parametrize('weeks,expected', [
    ('3-14周,18周', [*range(3, 15), 18]),
    ('5周', [5]),
    ('第5周', [5]),
    ('5-8周', [5, 6, 7, 8]),
    ('第2周，5、8周', [2, 5, 8]),
    ('1-16周(双)', list(range(2, 17, 2))),
    ('1-15周(单)', list(range(1, 16, 2))),
    ('2-9周（单周）,12周', [3, 5, 7, 9, 12]),
    ('1-6单周', [1, 3, 5]),
    ('单周', list(range(1, 21, 2))),
    ('每周', list(range(1, 21))),
    ('8-3周', []),
    ('', []),
])
def test_weeks(weeks, expected):
    assert [w for w in range(21) if weeks_contain(weeks, w)] == expected


@pytest.mark.parametrize('label', ['场地', '教室', '地点', '上课地点'])
def test_cells(label):
    text = '星期日：' + CELL.replace('场地', label) + '\n周二\n英语★\n（4节）1-16周(双)\n/教室：A302'
    first, second = parse_text(text)
    assert first == dict(day=7, start=1, end=2, name='大学生生涯规划',
                         weeks='5-8周', room='2-S535', teacher='陆老师,楼老师')
    assert second == dict(day=2, start=4, end=4, name='英语',
                          weeks='1-16周(双)', room='A302', teacher='')
    row, = parse_json([{'day': 2, 'name': '英语', 'start': 4, 'weeks': '1-16周(双)', label: 'A302'}])
    assert row == second


def test_wrapped_cells_with_optional_fields():
    rows = parse_text(
        '周 一  大学\n物理 （ 1 -\n 2 节 ）\n 3 - 14 周，\n18 周 /\n'
        '上课地\n点 ： 2-S\n535 / 教 师 ：\n某某\n'
        '周二 英语 (3-4节) 1-15 周 （ 单 ）\n教室：A302\n'
        '写作\n（5节）第5周\n/教师:林\n老师\n'
        '星期三 体育（6-7节）5-8周'
    )
    assert rows == [
        dict(day=1, name='大学物理', start=1, end=2, weeks='3-14周,18周', room='2-S535', teacher='某某'),
        dict(day=2, name='英语', start=3, end=4, weeks='1-15周(单)', room='A302', teacher=''),
        dict(day=2, name='写作', start=5, end=5, weeks='第5周', room='', teacher='林老师'),
        dict(day=3, name='体育', start=6, end=7, weeks='5-8周', room='', teacher=''),
    ]
    assert [r['week_numbers'] for r in timetable_entries(rows)] == [
        [*range(3, 15), 18], list(range(1, 16, 2)), [5], [5, 6, 7, 8]]


def test_paste_keeps_day_groups_and_name_spaces():
    rows = parse_text('周四\nData Science (1-2节)\n1-16周\n(双)\n上课地点：A 201\n'
                      '教师：Li Ming\n周五\n操作\n系统 (3-4节)第5周')
    assert [(r['day'], r['name'], r['weeks'], r['room'], r['teacher']) for r in rows] == [
        (4, 'Data Science', '1-16周(双)', 'A 201', 'Li Ming'), (5, '操作系统', '第5周', '', '')]


def test_empty_teacher_does_not_take_the_next_course_name():
    rows = parse_text('周一 数学 (1-2节)5-8周/教室:A302/教师:\n物理\n(3-4节)第5周 上课地点:东楼 教师:李老师')
    assert [(r['name'], r['room'], r['teacher']) for r in rows] == [
        ('数学', 'A302', ''), ('物理', '东楼', '李老师')]


def test_pdf_column_wraps_and_optional_fields():
    rows = _column(3, ['数学', '（1-', '2节）', '5-8周', '物理', '(3-4节)第5周',
                       '上课地', '点：东楼', '教师：李老师'])
    assert rows == parse_text('周三 数学 (1-2节)5-8周\n物理 (3-4节)第5周/地点:东楼/教师:李老师')


@pytest.mark.parametrize('cell', [
    '数学 (1-2节)5-8周/教室:A302/教师:林老师',
    '数学 (1-2节)1-16周(双)/上课地点:A302/任课教师:林老师',
    '数学 （1-2节）3-14周,18周/地点:2-S535/教师:某某',
])
def test_single_line_break_inside_cell(cell):
    expected = parse_text('周一 ' + cell)
    for pos in range(len(cell)):
        wrapped = '周一 ' + cell[:pos] + '\n' + cell[pos:]
        assert parse_text(wrapped) == expected, wrapped


def test_pasted_pdf_line_wraps_and_mixed_days():
    rows = parse_text('周二 英语★\n(1-2节)3-18周/校区:下沙校\n区/教室:A302/教师:林\n老师/教学班:1\n'
                      '周四 选修课(8节)2周/地点:北楼')
    assert [(r['day'], r['room'], r['teacher']) for r in rows] == [(2, 'A302', '林老师'), (4, '北楼', '')]
    with pytest.raises(ValueError):
        parse_text('周一 ' + CELL + ' 周二 ' + CELL)
    with pytest.raises(ValueError):
        parse_text('周一 ' + CELL + '\n周二\n教室:不应覆盖周一')


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / 'timetable.db'
    monkeypatch.setenv('STUDY_INBOX_DB', str(path))
    from server import app
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app, 'store', Store(path))
    with TestClient(app.app, base_url='http://127.0.0.1:8788', client=('127.0.0.1', 50000)) as api:
        yield api


def test_replace_read_clear(client):
    url = '/api/timetable'
    assert client.get(url).json() == []
    assert client.post(url + '/import', json={'text': CELL, 'day': 2}).json() == {'count': 1}
    first, = client.get(url).json()
    assert first['day'] == 2 and first['week_numbers'] == [5, 6, 7, 8]
    assert first['updated_at']
    rows = [dict(day='周六', start=3, end=5, name='素描', weeks='1-4周(单)', 教室='A208'),
            dict(day=1, start=6, end=7, name='摄影', weeks='3周')]
    for body in [rows, {'text': json.dumps(rows)}]:
        assert client.post(url + '/import', json=body).json() == {'count': 2}
        result = client.get(url)
        assert result.headers['cache-control'] == 'no-store'
        assert result.json()[1]['room'] == 'A208'
        assert [(r['day'], r['name'], r['week_numbers']) for r in result.json()] == [
            (1, '摄影', [3]), (6, '素描', [1, 3])]
    assert client.delete(url).json() == {'count': 0}
    assert client.get(url).json() == []


def test_invalid_input_keeps_old_timetable(client):
    url = '/api/timetable/import'
    assert client.post(url, json={'text': '周一 ' + CELL}).status_code == 200
    original = client.get('/api/timetable').json()
    row = original[0]
    for body in [[], None, {'text': ''}, {'text': CELL}, {'text': '周二 ' + CELL + '\n残缺'},
                 [row, dict(row, day=0)], [dict(row, start=3)], [dict(row, end=13)],
                 [dict(row, weeks='2周,坏数据')], [dict(row, name='')]]:
        assert client.post(url, content=json.dumps(body),
                           headers={'Content-Type': 'application/json'}).status_code == 422
    broken = client.post(url, files={'file': ('test.pdf', b'not PDF', 'application/pdf')})
    assert broken.status_code == 422
    assert '不是有效的 PDF' in broken.json()['detail']
    assert client.post(url, content=b'text').status_code == 415
    assert client.get('/api/timetable').json() == original


def test_failed_insert_rolls_back_delete(tmp_path):
    db = Store(tmp_path / 'test.db')
    row, = parse_text(CELL, day=1)
    db.replace_timetable([row])
    saved = db.list_timetable()
    with pytest.raises(sqlite3.IntegrityError):
        db.replace_timetable([dict(row, day=4), dict(row, day=8)])
    assert db.list_timetable() == saved


@pytest.mark.skipif(not (SAMPLE and SAMPLE.is_file()), reason='未设置 STUDY_INBOX_SAMPLE_PDF 或文件不存在')
def test_sample_pdf(client):
    assert SAMPLE is not None
    result = client.post('/api/timetable/import',
                         files={'file': (SAMPLE.name, SAMPLE.read_bytes(), 'application/pdf')})
    assert result.status_code == 200, result.text
    assert result.json() == {'count': 16}
    entries = client.get('/api/timetable').json()
    by_slot = {(r['day'], r['start']): r for r in entries}
    assert len(by_slot) == len(entries) == 16
    assert by_slot[1, 1]['room'] == '2-S535'
    assert by_slot[2, 6]['teacher'] == '薛冰'
    assert by_slot[4, 6]['teacher'] == '何利力,杨嘉南'
    assert by_slot[5, 6]['teacher'] == '王艳娟'
    assert by_slot[2, 10]['end'] == 12
    split = by_slot[3, 3]
    assert (split['weeks'], split['teacher']) == ('3-14周,18周', '陈瑞伞')
    assert split['alternates'] == [
        {'weeks': '15-17周', 'teacher': '范冰川', 'week_numbers': [15, 16, 17]}]
    assert client.post('/api/timetable/import', json=entries).json() == {'count': 16}
