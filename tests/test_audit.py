import pytest
from core.store import Store, make_id

TASK = dict(source='manual', title='Quiz', course='A', type='exam',
            status='todo', source_state='manual', url_kind='none',
            due_at='2026-12-18T23:59:00')


@pytest.mark.parametrize('native', [None, '', '123'])
def test_reschedule_and_reopen(tmp_path, native):
    db = Store(tmp_path / 'tasks.db')
    first = db.upsert(dict(TASK, native_id=native, status='done', created_at='2026-01-01T00:00:00'))
    new = db.upsert(dict(TASK, native_id=native, due_at=None))
    assert db.list() == [new]
    assert new['id'] == first['id']
    assert new['created_at'] == first['created_at']
    assert new['status'] == 'todo' and new['due_at'] is None
    assert make_id(TASK) != make_id(dict(TASK, type='homework'))


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv('STUDY_INBOX_DB', str(tmp_path / 'api.db'))
    from server import app
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app, 'store', Store(tmp_path / 'api.db'))
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.delenv('STUDY_INBOX_COOKIES', raising=False)
    with TestClient(app.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000)) as client:
        yield client, app


def test_due(api):
    client, app = api
    task = client.post('/api/tasks', json=dict(TASK, due_at='2026-12-18T15:59:00.000Z')).json()
    assert task['due_at'] == TASK['due_at']
    url = '/api/tasks/' + task['id']
    assert client.patch(url, json={'due_at': '2026-12-18T23:59'}).json()['due_at'] == TASK['due_at']
    assert client.patch(url, json={'due_at': 'bad'}).status_code == 422
    assert client.post('/api/tasks', json=dict(TASK, due_at='bad')).status_code == 422
    assert app.store.patch(task['id'], {'due_at': '2026-12-18T23:59-01:00'})['due_at'] == '2026-12-19T08:59:00'


def test_calendar(api):
    from datetime import datetime, timezone
    client, app = api
    app.store.upsert(dict(TASK, title='A,;\\B\r\nC\rD\nE'))
    app.store.upsert(dict(TASK, title='missing', due_at=None))
    app.store.upsert(dict(TASK, title='finished', status='done'))
    before = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    body = client.get('/api/export/ics').text
    after = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    assert body.count('BEGIN:VEVENT') == 1
    assert before <= body.split('DTSTAMP:')[1].splitlines()[0] <= after
    assert 'DTSTART;TZID=Asia/Shanghai:20261218T235900\r\n' in body
    assert r'SUMMARY:A\,\;\\B\nC\nD\nE' in body


def test_adapter_contract(api, monkeypatch):
    from unittest.mock import MagicMock
    from adapters import chaoxing, yiban
    from core.store import FIELDS, prepare
    _, app = api
    monkeypatch.setattr(yiban, 'list_groups', lambda cookies: [dict(id='1', name='Math')])
    monkeypatch.setattr(yiban, '_get', lambda url, jar: '<html></html>')
    monkeypatch.setattr(yiban, 'parse_homeworks', lambda page: [
        dict(title='H', flow='截止时间：2026.12.18 23:59', status='【进行中】', href='/homework/3')])
    monkeypatch.setattr(yiban, 'parse_exams', lambda page: [
        dict(title='E', period='2026.12.17 12:00 - 2026.12.18 23:59', status='已完成', id='')])
    hw, exam = yiban.sync([])
    assert exam['native_id'] is None
    assert hw['due_at'] == exam['due_at'] == TASK['due_at']
    cx = chaoxing.map_row(dict(title='C'), dict(courseid=1, clazzid=2, cpi='3', name='Math'))
    for item, status in zip([hw, exam, cx], ['unknown', 'done', 'unknown']):
        assert set(item) <= set(FIELDS)
        assert set(prepare(item)) == set(FIELDS)
        assert app.TaskInput.model_validate(item).status == status


@pytest.mark.parametrize('case, code', [
    ('unknown', 404), ('missing', 400), ('crash', 502), ('timeout', 504),
    ('invalid', 502), ('wrong_source', 502), ('bad_enum', 502), ('ok', 200),
])
def test_sync(api, tmp_path, monkeypatch, case, code):
    import json
    import subprocess
    from pathlib import Path
    client, app = api
    cookie = tmp_path / 'cookie.json'
    if case != 'missing':
        cookie.write_text('[]')
        monkeypatch.setenv('STUDY_INBOX_COOKIES', str(cookie))

    def run(args, **kwargs):
        assert case not in ('unknown', 'missing')
        assert kwargs['timeout'] == 900
        assert args[args.index('--cookies') + 1] == str(cookie)
        if case == 'timeout':
            raise subprocess.TimeoutExpired(args, 900)
        if case == 'crash':
            return subprocess.CompletedProcess(args, 1, stderr=b'private traceback')
        row = dict(TASK, source='yiban', source_state='ok')
        rows = [row]
        if case == 'wrong_source':
            rows.append(TASK)
        if case == 'bad_enum':
            rows.append(dict(row, status='broken'))
        Path(args[-1]).write_text('{' if case == 'invalid' else json.dumps(rows))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(app.subprocess, 'run', run)
    result = client.post('/api/sync/' + ('nope' if case == 'unknown' else 'yiban'))
    assert result.status_code == code
    assert 'private' not in result.text
    assert len(app.store.list()) == int(case == 'ok')
    if code == 200:
        assert result.json() == {'synced': 1, 'platform': 'yiban'}
    else:
        assert result.json()['detail']


def test_all_courses_failed(tmp_path, monkeypatch):
    from adapters import chaoxing
    cookie = tmp_path / 'cookies.json'
    cookie.write_text('[]')
    monkeypatch.setattr(chaoxing.sys, 'argv', ['adapter', '--cookies', str(cookie)])
    monkeypatch.setattr(chaoxing, 'list_courses', lambda jar: [{'name': 'Math'}])

    async def no_urls(*args, **kwargs):
        return {}

    monkeypatch.setattr(chaoxing, '_collect_urls', no_urls)
    assert chaoxing.main() == 1


def test_paste_iso():
    from core.paste import parse
    draft = parse('Quiz 2026-12-18T15:59:00Z')
    assert draft['due_at'] == TASK['due_at']
    assert draft['title'] == 'Quiz'


def test_paste_to_calendar_without_platforms(api):
    client, _ = api
    assert client.get('/api/tasks').json() == client.get('/api/timetable').json() == []
    drafts = []
    for text in ('第二章练习 2026-12-18', '《大学物理》期末考试 截止时间：2026-12-22 09:00', '乱写一行'):
        response = client.post('/api/import/paste', json={'text': text})
        assert response.status_code == 200
        drafts.append(response.json()['draft'])
    assert client.get('/api/tasks').json() == []
    for draft in drafts:
        if draft['due_at']:
            draft['status'] = 'todo'
        assert client.post('/api/tasks', json=draft).status_code == 201
    saved = client.get('/api/tasks').json()
    assert saved[0]['type'] == 'exam' and saved[0]['status'] == 'todo'
    assert {(row['title'], row['type'], row['status'], row['due_at'], row['due_date_hint']) for row in saved} == {
        ('期末考试', 'exam', 'todo', '2026-12-22T09:00:00', None),
        ('第二章练习', 'homework', 'unknown', None, '2026-12-18'),
        ('乱写一行', 'notice', 'unknown', None, None),
    }
    response = client.get('/api/export/ics')
    assert response.headers['content-type'].startswith('text/calendar')
    assert response.text.count('BEGIN:VEVENT') == 1
    assert 'DTSTART;TZID=Asia/Shanghai:20261222T090000\r\nSUMMARY:期末考试（大学物理）\r\n' in response.text
    assert '第二章练习' not in response.text
    assert '乱写一行' not in response.text


@pytest.mark.parametrize('platform', ['chaoxing', 'yiban', 'yuketang'])
def test_sync_without_login(api, platform, monkeypatch):
    client, app = api
    monkeypatch.setattr(app.subprocess, 'run', lambda *a, **kw: pytest.fail('未登录时不应启动同步'))
    result = client.post('/api/sync/' + platform)
    assert result.status_code == 400
    assert '登录' in result.json()['detail'] and 'cookie' not in result.json()['detail']
    assert client.get('/api/tasks').json() == []
