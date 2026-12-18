"""日程事件：store 校验、/api/schedule 与 Agent v2 schedule ops。"""

from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.store import ScheduleValidationError, Store
from server.agent_api import TOKEN_ENV_VAR, TOKEN_HEADER

URL = '/api/schedule'
TOKEN = 'schedule-test-token'
GOOD = {
    'title': '  组会  ',
    'start_at': '2026-12-17T10:00:00',
    'end_at': '2026-12-17T11:30:00',
    'location': '  ',
    'note': '',
}


def _bad_payloads():
    base = {'title': '复习', 'start_at': '2026-12-17T10:00:00', 'end_at': '2026-12-17T11:00:00'}
    return [
        {**base, 'title': '   '},
        {**base, 'title': ''},
        {**base, 'start_at': '2026-12-17T10:00:00', 'end_at': '2026-12-17T10:00:00'},
        {**base, 'start_at': '2026-02-30T10:00:00'},
        {**base, 'start_at': '昨天'},
        {**base, 'start_at': '2026-01-01T00:00:00', 'end_at': '2026-02-01T00:00:01'},
        {**base, 'title': '课' * 201},
        {**base, 'location': '地' * 1001},
        {**base, 'note': '记' * 1001},
    ]


def test_store_roundtrip_overlap_range_and_validation(tmp_path):
    path = tmp_path / 'schedule.sqlite3'
    store = Store(path)
    assert store.list_schedule_events() == []
    assert store.version == 0

    for payload in _bad_payloads():
        with pytest.raises(ScheduleValidationError):
            store.create_schedule_event(payload)
    assert store.list_schedule_events() == []
    assert store.version == 0

    long_ok = store.create_schedule_event({
        'title': '课' * 200,
        'start_at': '2026-01-01T00:00:00',
        'end_at': '2026-02-01T00:00:00',
        'location': '地' * 1000,
        'note': None,
    })
    assert long_ok['title'] == '课' * 200
    assert long_ok['source'] == 'manual'
    assert long_ok['note'] is None
    assert len(long_ok['location']) == 1000
    assert store.version == 1

    first = store.create_schedule_event(GOOD)
    assert first['title'] == '组会'
    assert first['location'] is None and first['note'] is None
    assert first['created_at'] == first['updated_at']
    # 带时区的输入收成北京时间，并且允许与上一条重叠。
    overlap = store.create_schedule_event({
        'title': '重叠',
        'start_at': '2026-12-17T02:00:00Z',
        'end_at': '2026-12-17T11:00:00+08:00',
        'note': '  带笔记本  ',
    })
    assert overlap['start_at'] == '2026-12-17T10:00:00'
    assert overlap['end_at'] == '2026-12-17T11:00:00'
    assert overlap['note'] == '带笔记本'
    assert overlap['id'] != first['id']

    later = store.create_schedule_event({
        'title': '跨夜',
        'start_at': '2026-12-17T23:00:00',
        'end_at': '2026-12-18T01:00:00',
    })
    touch_end = store.create_schedule_event({
        'title': '停在零点',
        'start_at': '2026-12-17T22:00:00',
        'end_at': '2026-12-18T00:00:00',
    })
    next_day = store.create_schedule_event({
        'title': '次日零点',
        'start_at': '2026-12-19T00:00:00',
        'end_at': '2026-12-19T01:00:00',
    })

    ordered = store.list_schedule_events()
    assert [row['title'] for row in ordered] == ['课' * 200, '组会', '重叠', '停在零点', '跨夜', '次日零点']
    same_start = [row for row in ordered if row['start_at'] == '2026-12-17T10:00:00']
    assert [row['id'] for row in same_start] == sorted(row['id'] for row in same_start)

    day18 = store.list_schedule_events(date_from='2026-12-18', date_to='2026-12-18')
    assert {row['id'] for row in day18} == {later['id']}
    assert touch_end['id'] not in {row['id'] for row in day18}
    assert next_day['id'] not in {row['id'] for row in day18}
    assert store.list_schedule_events(date_from='2026-12-19')[0]['id'] == next_day['id']
    with pytest.raises(ScheduleValidationError):
        store.list_schedule_events(date_from='2026-12-19', date_to='2026-12-18')
    with pytest.raises(ScheduleValidationError):
        store.list_schedule_events(date_from='2026-02-30')

    kept = store.update_schedule_event(first['id'], {'title': '改名'})
    assert kept['title'] == '改名'
    assert kept['start_at'] == first['start_at'] and kept['source'] == 'manual'
    before_bad = store.list_schedule_events()
    ver_before_bad = store.version
    with pytest.raises(ScheduleValidationError):
        store.update_schedule_event(first['id'], {'end_at': first['start_at']})
    assert store.list_schedule_events() == before_bad
    assert store.version == ver_before_bad
    assert store.update_schedule_event(99999, {'title': '没有'}) is None
    assert store.version == ver_before_bad
    cleared = store.update_schedule_event(overlap['id'], {'location': '', 'note': None})
    assert cleared['location'] is None and cleared['note'] is None

    assert store.delete_schedule_event(later['id']) is True
    assert store.delete_schedule_event(later['id']) is False
    assert all(row['id'] != later['id'] for row in store.list_schedule_events())

    reopened = Store(path)
    assert [row['id'] for row in reopened.list_schedule_events()] == [
        row['id'] for row in store.list_schedule_events()
    ]
    assert reopened.version == store.version


def test_schedule_table_migration_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute(
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, source TEXT, type TEXT, title TEXT, status TEXT, due_at TEXT)'
        )
        db.execute(
            "INSERT INTO tasks (id, source, type, title, status) VALUES ('keep', 'manual', 'notice', '保留', 'todo')"
        )
        db.execute('''CREATE TABLE schedule_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            location TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )''')
        db.execute(
            "INSERT INTO schedule_events (title, start_at, end_at, source, created_at, updated_at) "
            "VALUES ('旧日程', '2026-12-01T08:00:00', '2026-12-01T09:00:00', 'manual', "
            "'2026-12-01T08:00:00', '2026-12-01T08:00:00')"
        )

    store = Store(path)
    store = Store(path)
    with sqlite3.connect(path) as db:
        cols = {row[1] for row in db.execute('PRAGMA table_info(schedule_events)')}
        assert 'note' in cols
        assert db.execute('SELECT title FROM tasks').fetchone()[0] == '保留'
    old = store.list_schedule_events()
    assert old[0]['title'] == '旧日程' and old[0]['note'] is None
    added = store.create_schedule_event({
        'title': '新日程',
        'start_at': '2026-12-02T08:00:00',
        'end_at': '2026-12-02T09:00:00',
        'note': '备注',
    })
    assert added['note'] == '备注'
    assert len(Store(path).list_schedule_events()) == 2
    assert store.list_timetable() == []


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = Store(tmp_path / 'api.sqlite3')
    monkeypatch.setenv('STUDY_INBOX_DB', store.path)
    from server import app

    monkeypatch.setattr(app, 'store', store)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app, 'sync_state', {})
    with TestClient(app.app, base_url='http://127.0.0.1:8788', client=('127.0.0.1', 12345)) as client:
        yield client, store


def test_schedule_api_crud_filter_and_errors(api):
    client, store = api
    evil = {'Origin': 'https://example.org'}
    sse0 = client.get('/api/revision').json()['rev']
    assert client.post(URL, json=GOOD, headers=evil).status_code == 403
    assert client.get('/api/revision').json()['rev'] == sse0
    assert store.list_schedule_events() == []

    created = client.post(URL, json=dict(GOOD, source='agent'))
    assert created.status_code == 422
    assert created.json()['detail'] == '包含不支持的字段：source'
    assert client.get('/api/revision').json()['rev'] == sse0

    empty = client.post(URL, json={'title': '  ', 'start_at': '2026-12-17T10:00:00', 'end_at': '2026-12-17T11:00:00'})
    assert empty.status_code == 422
    assert empty.json()['detail'] == '标题不能为空'

    created = client.post(URL, json=GOOD)
    assert created.status_code == 201
    item = created.json()
    assert item['source'] == 'manual' and item['title'] == '组会'
    assert item['location'] is None and item['note'] is None
    assert client.get('/api/revision').json()['rev'] == sse0 + 1
    assert store.version == 1

    client.post(URL, json={
        'title': '下午',
        'start_at': '2026-12-18T15:00:00',
        'end_at': '2026-12-18T16:00:00',
    })
    listed = client.get(URL).json()
    assert [row['id'] for row in listed] == [item['id'], listed[1]['id']]
    only18 = client.get(URL, params={'from': '2026-12-18', 'to': '2026-12-18'}).json()
    assert [row['title'] for row in only18] == ['下午']
    bad_range = client.get(URL, params={'from': '2026-13-01', 'to': '2026-12-18'})
    assert bad_range.status_code == 422
    assert isinstance(bad_range.json()['detail'], str)

    endpoint = f"{URL}/{item['id']}"
    assert client.patch(endpoint, json={'title': '改了'}, headers=evil).status_code == 403
    patched = client.patch(endpoint, json={'title': '改了', 'location': 'A101'})
    assert patched.status_code == 200
    assert patched.json()['title'] == '改了'
    assert patched.json()['start_at'] == item['start_at']
    assert patched.json()['location'] == 'A101'
    assert patched.json()['source'] == 'manual'
    same = client.patch(endpoint, json={'end_at': item['start_at']})
    assert same.status_code == 422
    assert client.get(URL).json()[0]['end_at'] == item['end_at']
    assert client.patch(endpoint, json={}).status_code == 422
    missing = client.patch(f'{URL}/99999', json={'title': '没有'})
    assert missing.status_code == 404
    assert missing.json()['detail'] == '未找到这条日程'
    assert client.delete(endpoint, headers=evil).status_code == 403
    deleted = client.delete(endpoint)
    assert deleted.status_code == 200 and deleted.json() == {'deleted': True}
    missing_delete = client.delete(endpoint)
    assert missing_delete.status_code == 404
    assert missing_delete.json()['detail'] == '未找到这条日程'
    assert [row['title'] for row in client.get(URL).json()] == ['下午']


@pytest.fixture
def agent(tmp_path, monkeypatch):
    db_path = tmp_path / 'agent.sqlite3'
    store = Store(db_path)
    monkeypatch.setenv('STUDY_INBOX_DB', str(db_path))
    monkeypatch.setenv(TOKEN_ENV_VAR, TOKEN)
    monkeypatch.delenv('STUDY_INBOX_LAN', raising=False)
    from server import app as srv

    monkeypatch.setattr(srv, 'store', store)
    monkeypatch.setattr(srv, 'ROOT', tmp_path)
    monkeypatch.setattr(srv, 'DEMO_MODE', False)
    with TestClient(srv.app, base_url='http://127.0.0.1:8789') as client:
        yield {'client': client, 'store': store, 'root': tmp_path, 'srv': srv}


def _op_add(**extra):
    body = {
        'op': 'schedule.add',
        'title': '答辩',
        'start_at': '2026-12-20T09:00:00',
        'end_at': '2026-12-20T10:00:00',
        'location': '报告厅',
    }
    body.update(extra)
    return body


def test_agent_schedule_read_apply_dry_run_rollback_and_auth(agent):
    client = agent['client']
    store = agent['store']
    root = agent['root']
    headers = {TOKEN_HEADER: TOKEN}

    assert client.get('/api/agent/v2/schedule').status_code == 401
    empty = client.get('/api/agent/v2/schedule', headers=headers)
    assert empty.status_code == 200
    assert empty.json() == {'revision': 0, 'count': 0, 'events': []}
    ops = {item['op'] for item in client.get('/api/agent/v2/manifest', headers=headers).json()['operations']}
    assert {'schedule.add', 'schedule.update', 'schedule.delete'} <= ops
    state = client.get('/api/agent/v2/state', headers=headers).json()
    assert state['schedule_count'] == 0 and state['counts']['schedule'] == 0

    ver0 = store.version
    sse0 = client.get('/api/revision', headers=headers).json()['rev']
    preview = client.post('/api/agent/v2/apply', headers=headers, json={'operations': [_op_add()]})
    assert preview.status_code == 200
    body = preview.json()
    assert body['dry_run'] is True and body['applied'] is False
    assert body['revision'] == ver0 and body['previous_revision'] == ver0
    assert body['backup_path'] is None
    assert body['results'][0]['status'] == 'would_add'
    assert body['results'][0]['after']['source'] == 'agent'
    assert body['results'][0]['after']['id'] is None
    assert store.list_schedule_events() == []
    assert client.get('/api/revision', headers=headers).json()['rev'] == sse0
    assert not (root / '.cache' / 'tmp' / 'agent-backups').exists()

    missing = client.post('/api/agent/v2/apply', json={'dry_run': True, 'operations': [_op_add()]})
    assert missing.status_code == 401
    assert client.post(
        '/api/agent/v2/apply',
        headers={TOKEN_HEADER: 'bad'},
        json={'dry_run': True, 'operations': [_op_add()]},
    ).status_code == 403

    conflict = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'expected_revision': 9, 'operations': [_op_add()]},
    )
    assert conflict.status_code == 409
    assert conflict.json()['detail']['code'] == 'revision_conflict'
    assert store.list_schedule_events() == []

    committed = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'expected_revision': ver0, 'operations': [_op_add(), _op_add(title='重叠答辩')]},
    )
    assert committed.status_code == 200
    done = committed.json()
    assert done['applied'] is True and done['dry_run'] is False
    assert done['revision'] == ver0 + 1
    assert done['previous_revision'] == ver0
    assert done['summary']['added'] == 2
    assert done['summary']['affected_resources'] == ['schedule']
    assert [row['status'] for row in done['results']] == ['added', 'added']
    saved = store.list_schedule_events()
    assert [row['title'] for row in saved] == ['答辩', '重叠答辩']
    assert {row['source'] for row in saved} == {'agent'}
    assert client.get('/api/agent/v2/schedule', headers=headers).json()['count'] == 2
    assert client.get('/api/revision', headers=headers).json()['rev'] == sse0 + 1
    backup = json.loads((root / done['backup_path']).read_text(encoding='utf-8'))
    assert backup['schedule_events'] == []

    target = saved[0]
    updated = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'schedule.update',
                'id': target['id'],
                'title': '正式答辩',
                'location': None,
            }],
        },
    )
    assert updated.status_code == 200
    after = updated.json()['results'][0]['after']
    assert after['title'] == '正式答辩' and after['location'] is None
    assert after['source'] == 'agent' and after['end_at'] == target['end_at']
    assert store.version == ver0 + 2

    stale = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': True, 'operations': [{'op': 'schedule.update', 'id': target['id']}]},
    )
    assert stale.status_code == 422
    assert stale.json()['detail']['code'] == 'empty_fields'

    removed = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'schedule.delete', 'id': target['id']}]},
    )
    assert removed.status_code == 200
    assert removed.json()['results'][0]['status'] == 'deleted'
    assert store.version == ver0 + 3
    left = store.list_schedule_events()
    assert [row['title'] for row in left] == ['重叠答辩']

    sse_before_fail = client.get('/api/revision', headers=headers).json()['rev']
    ver_before_fail = store.version
    rolled = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': ver_before_fail,
            'operations': [
                _op_add(title='不该留下'),
                {'op': 'schedule.delete', 'id': left[0]['id']},
                {'op': 'schedule.add', 'title': '坏的', 'start_at': '2026-12-21T08:00:00', 'end_at': '2026-12-21T08:00:00'},
            ],
        },
    )
    assert rolled.status_code == 422
    assert rolled.json()['detail']['code'] == 'validation_error'
    assert rolled.json()['detail']['index'] == 2
    assert [row['title'] for row in store.list_schedule_events()] == ['重叠答辩']
    assert store.version == ver_before_fail
    assert client.get('/api/revision', headers=headers).json()['rev'] == sse_before_fail

    missing_id = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {'op': 'task.add', 'entry': {'title': '不该留下的任务', 'type': 'homework'}},
                {'op': 'schedule.update', 'id': 99999, 'title': '没有这条'},
            ],
        },
    )
    assert missing_id.status_code == 422
    assert missing_id.json()['detail']['code'] == 'not_found'
    assert missing_id.json()['detail']['index'] == 1
    assert store.list() == []
    assert [row['title'] for row in store.list_schedule_events()] == ['重叠答辩']
    assert store.version == ver_before_fail

    with TestClient(agent['srv'].app, base_url='http://127.0.0.1:8789', client=('127.0.0.1', 51234)) as local:
        local_preview = local.post('/api/agent/v2/apply', json={'operations': [_op_add(title='回环预演')]})
    assert local_preview.status_code == 200
    assert local_preview.json()['applied'] is False
    assert [row['title'] for row in store.list_schedule_events()] == ['重叠答辩']


def test_schedule_export_uses_real_dates_and_leaves_legacy_route_available(api):
    client, store = api
    url = '/api/export/schedule.ics'
    assert client.get(url).status_code == 409
    assert '第一周周一' in client.get(url).json()['detail']
    store.set_term_settings(dict(manual=True, start='2026-09-07', weeks=16))
    store.add_timetable_entry(dict(day=2, start=1, end=2, name='课程,甲', weeks='1,3',
                                   room='A;101', teacher='甲', note='带教材'))
    store.create_schedule_event(dict(title='带\\资料', start_at='2026-09-09T00:30:00Z',
                                     end_at='2026-09-09T01:15:00Z', note='第一行\n第二行'))
    store.upsert(dict(id='fixed', source='jw', type='exam', title='固定考试', course='课程',
                      start_at='2026-09-10T01:00:00Z', url='https://example.invalid/exam'))
    store.upsert(dict(id='end', source='jw', type='exam', title='固定结束',
                      start_at='2026-09-11T14:00:00', due_at='2026-09-11T15:00:00', url='ftp://example.invalid'))
    store.upsert(dict(id='floating', source='jw', type='exam', title='时间未定', due_at='2026-09-12T09:00:00'))
    store.upsert(dict(id='homework', source='manual', type='homework', title='作业', due_at='2026-09-12T09:00:00'))

    response = client.get(url)
    assert response.status_code == 200
    assert response.headers['content-type'] == 'text/calendar; charset=utf-8'
    assert response.headers['content-disposition'] == 'attachment; filename="study-inbox-schedule.ics"'
    assert all(len(line) <= 75 for line in response.content.split(b'\r\n'))
    text = response.text.replace('\r\n ', '')
    assert text.startswith('BEGIN:VCALENDAR\r\nVERSION:2.0\r\n')
    assert 'TZID:Asia/Shanghai\r\n' in text
    assert text.count('BEGIN:VEVENT') == 5
    for time in ('20260908T080000', '20260922T080000', '20260909T083000', '20260910T090000', '20260911T140000'):
        assert 'DTSTART;TZID=Asia/Shanghai:' + time in text
    for time in ('20260908T094000', '20260909T091500', '20260910T110000', '20260911T150000'):
        assert 'DTEND;TZID=Asia/Shanghai:' + time in text
    assert r'SUMMARY:课程\,甲' in text and r'LOCATION:A\;101' in text
    assert r'DESCRIPTION:甲\n带教材' in text and r'DESCRIPTION:第一行\n第二行' in text
    assert r'SUMMARY:带\\资料' in text
    assert text.count('BEGIN:VALARM') == 3
    assert 'URL:https://example.invalid/exam' in text and 'URL:ftp:' not in text
    assert '时间未定' not in text and '作业' not in text
    uids = [line for line in text.splitlines() if line.startswith('UID:')]
    assert len(set(uids)) == 5
    assert uids == [line for line in client.get(url).text.splitlines() if line.startswith('UID:')]
    assert '作业' in client.get('/api/export/ics').text


def test_schedule_export_rejects_missing_period_times(api, monkeypatch):
    client, store = api
    monkeypatch.setattr(store, 'get_term_with_calendar', lambda: {
        'manual': True, 'start': '2026-09-07', 'times': [], 'duration': 45,
    })
    result = client.get('/api/export/schedule.ics')
    assert result.status_code == 409
    assert '上课时间' in result.json()['detail']


def test_schedule_export_allows_schedule_and_exam_without_term_start_when_no_courses(api):
    client, store = api
    url = '/api/export/schedule.ics'
    # 完全空库且无学期起点 -> 仍返回 409
    assert client.get(url).status_code == 409

    # 没有课程但有日程与固定考试 -> 不要求学期起点，允许导出 200
    store.create_schedule_event({
        'title': '无课表日程',
        'start_at': '2026-12-18T10:00:00',
        'end_at': '2026-12-18T11:00:00',
        'note': '单独导出',
    })
    store.upsert({
        'id': 'fixed-no-term',
        'source': 'jw',
        'type': 'exam',
        'title': '定时考试',
        'course': '线性代数',
        'start_at': '2026-12-19T14:00:00',
        'due_at': '2026-12-19T16:00:00',
    })
    ok = client.get(url)
    assert ok.status_code == 200
    text = ok.text.replace('\r\n ', '')
    assert text.count('BEGIN:VEVENT') == 2
    assert 'SUMMARY:无课表日程' in text and 'DESCRIPTION:单独导出' in text
    assert 'SUMMARY:定时考试' in text and 'DTSTART;TZID=Asia/Shanghai:20261219T140000' in text

    # 一旦存在课程但仍未配置开学第一周周一（如手机首导 PDF 无校历），必须返回 409 提醒设置，不静默排错周
    store.replace_timetable([{
        'day': 1, 'start': 1, 'end': 2, 'name': '高等数学', 'weeks': '1-16周', 'room': 'A101', 'teacher': '王老师',
    }], source='import')
    blocked = client.get(url)
    assert blocked.status_code == 409
    assert '第一周周一' in blocked.json()['detail']
