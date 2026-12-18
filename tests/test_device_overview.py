"""PC worker contract tests using ASGI clients and a temporary database."""

import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from core.store import Store

OVERVIEW = '/api/device/overview'
TOKEN = 'synthetic-overview-token'
AUTH = {'X-Study-Inbox-Agent-Token': TOKEN}
BEARER = {'Authorization': f'Bearer {TOKEN}'}
LAN = '192.168.1.8:8789'
PHONE = ('192.168.1.9', 12345)
LOOPBACK = ('127.0.0.1', 12345)
SCORE = {'kind': 'score', 'source': 'jw', 'course': 'Example course'}
EVENT = {'title': 'Synthetic event', 'start_at': '2026-09-09T08:30:00', 'end_at': '2026-09-09T09:15:00'}
READ_ROUTES = {
    'term': '/api/term',
    'timetable': '/api/timetable',
    'schedule': '/api/schedule',
    'grades': '/api/grades?include_ignored=1',
    'academic_summary': '/api/academic-summary',
    'innovation_credits': '/api/innovation-credits',
    'online_courses': '/api/online-courses',
}


@pytest.fixture
def worker(tmp_path, monkeypatch):
    path = tmp_path / 'overview.sqlite3'
    monkeypatch.setenv('STUDY_INBOX_DB', str(path))
    monkeypatch.setenv('STUDY_INBOX_AGENT_TOKEN', TOKEN)
    monkeypatch.setenv('STUDY_INBOX_LAN', '1')
    from server import app as srv
    monkeypatch.setattr(srv, 'store', Store(path))
    monkeypatch.setattr(srv, 'ROOT', tmp_path)
    monkeypatch.setattr(srv, 'sync_state', {})
    monkeypatch.setattr(srv, 'DEMO_MODE', False)
    return srv


@pytest.mark.parametrize('populated', [False, True], ids=['empty', 'populated'])
def test_overview_matches_existing_read_endpoints(worker, populated):
    store = worker.store
    if populated:
        store.set_term_settings(dict(manual=True, start='2026-09-07', weeks=16))
        store.add_timetable_entry(dict(day=2, start=1, end=2, name='Example course', weeks='1,3', note='Bring book'))
        store.create_schedule_event(EVENT)
        store.create_schedule_event(dict(EVENT, start_at='2099-09-09T08:30:00', end_at='2099-09-09T09:15:00'))
        store.replace_scores('jw', [dict(course=SCORE['course'], score='98'), dict(course='Visible', score='88')])
        store.ignore('score', f"jw|{SCORE['course']}")
        store.save_academic_summary('jw', dict(
            scope='当前所有课程', gpa='3.99', earned_credits='12.5', required_credits='120',
            missing_credits='107.5', fetched_at='2026-09-07T08:00:00',
        ))
        store.replace_innovation('jw', [dict(category='Example category', earned=2)], complete=True)
        store.replace_online_courses('chaoxing', [dict(
            course_id='1', name='Example online course', chapters=[
                dict(no=1, title='Example chapter', items=[dict(kind='video', title='Example video', status='todo')]),
            ],
        )])
        exam = dict(id='fixed', type='exam', title='Example exam', course=None, start_at='2026-09-10T01:00:00',
                    due_at=None, status='todo', url=None)
        store.upsert(dict(exam, source='jw'))
        store.upsert(dict(exam, source='jw', id='floating', start_at=None, due_at='2026-09-10T03:00:00'))
        store.upsert(dict(exam, source='jw', id='homework', type='homework'))
        store.upsert(dict(exam, source='jw', id='hidden'))
        store.ignore('task', 'hidden')
        # A second Store instance can persist a revision before this worker observes it.
        Store(store.path).upsert(dict(exam, source='jw', id='external-homework', type='homework'))

    with TestClient(worker.app, base_url='http://127.0.0.1:8789', client=LOOPBACK) as client:
        response = client.get(OVERVIEW)
        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'no-store'
        overview = response.json()
        assert set(overview) == {'ok', 'revision', 'generated_at', 'exams', *READ_ROUTES}
        assert overview['ok'] is True
        assert datetime.fromisoformat(overview['generated_at']).tzinfo is None
        assert overview['revision'] == Store(store.path).version
        assert overview['revision'] == client.get('/api/agent/v2/state').json()['revision']
        for key, path in READ_ROUTES.items():
            existing = client.get(path)
            assert existing.status_code == 200
            assert overview[key] == existing.json(), key

    if populated:
        assert overview['exams'] == [{key: value for key, value in exam.items() if key != 'type'}]
        assert overview['timetable'][0]['note'] == 'Bring book'
        assert len(overview['schedule']) == 2
        assert {row['course']: row['ignored'] for row in overview['grades']} == {
            SCORE['course']: True, 'Visible': False,
        }
        assert overview['academic_summary']['summary']['gpa'] == '3.99'
        assert overview['innovation_credits']['items'][0]['earned'] == 2
        assert overview['online_courses']['courses'][0]['name'] == 'Example online course'
    else:
        assert overview['schedule'] == overview['exams'] == overview['grades'] == []
        assert overview['academic_summary']['summary'] is None
        assert overview['innovation_credits']['items'] == []
        assert overview['online_courses'] == {'courses': [], 'generated_at': None}


@pytest.mark.parametrize(('host', 'peer', 'headers', 'status'), [
    (LAN, PHONE, {}, 401),
    (LAN, PHONE, {'X-Study-Inbox-Agent-Token': 'wrong'}, 403),
    (LAN, PHONE, {'X-Study-Inbox-Agent-Token': b'\xff'}, 403),
    (LAN, PHONE, AUTH, 200),
    ('100.71.44.8:8789', PHONE, BEARER, 200),
    ('example.tailnet.ts.net', PHONE, AUTH, 200),
    ('localhost:8789', LOOPBACK, {'X-Forwarded-For': PHONE[0]}, 401),
    ('localhost:8789', PHONE, {}, 401),
    ('8.8.8.8:8789', PHONE, AUTH, 400),
    ('invalid host', PHONE, AUTH, 400),
])
def test_overview_host_and_agent_auth(worker, host, peer, headers, status):
    with TestClient(worker.app, base_url='http://127.0.0.1:8789', client=peer) as client:
        response = client.get(OVERVIEW, headers={'Host': host, **headers})
    assert response.status_code == status
    assert TOKEN not in response.text
    if status in {401, 403}:
        assert 'detail' in response.json()


def test_overview_token_file_and_lan_mode(worker, monkeypatch):
    token_file = worker.ROOT / '.cache' / 'agent-token'
    token_file.parent.mkdir()
    token_file.write_text(TOKEN, encoding='utf-8')
    monkeypatch.delenv('STUDY_INBOX_AGENT_TOKEN')
    with TestClient(worker.app, base_url=f'http://{LAN}', client=PHONE) as client:
        assert client.get(OVERVIEW, headers=BEARER).status_code == 200
        monkeypatch.delenv('STUDY_INBOX_LAN')
        assert client.get(OVERVIEW, headers=BEARER).status_code == 400


def test_overview_read_failure_returns_detail(worker, monkeypatch):
    def unavailable():
        raise sqlite3.OperationalError('synthetic internal database path')

    monkeypatch.setattr(worker.store, 'list_schedule_events', unavailable)
    with TestClient(worker.app, base_url='http://127.0.0.1:8789', client=LOOPBACK) as client:
        response = client.get(OVERVIEW)
    assert response.status_code == 503
    assert 'detail' in response.json()
    assert 'synthetic internal database path' not in response.text


@pytest.mark.parametrize(('host', 'peer', 'headers', 'pair_browser'), [
    ('127.0.0.1:8789', LOOPBACK, {}, False),
    (LAN, PHONE, AUTH, False),
    ('100.71.44.8:8789', PHONE, BEARER, False),
    ('example.tailnet.ts.net', PHONE, AUTH, False),
    (LAN, PHONE, {'Origin': f'http://{LAN}', 'Sec-Fetch-Site': 'same-origin'}, True),
], ids=['loopback', 'lan', 'tailscale-ip', 'tailscale-dns', 'lan-browser'])
def test_mobile_style_ignore_schedule_crud_and_ics(worker, monkeypatch, host, peer, headers, pair_browser):
    store = worker.store
    store.set_term_settings(dict(manual=True, start='2026-09-07', weeks=16))
    store.replace_scores('jw', [dict(course=SCORE['course'], score='98')])
    notifications = []
    monkeypatch.setattr(worker, '_notify_change', notifications.append)
    monkeypatch.setenv('STUDY_INBOX_LAN_TOKEN', 'synthetic-lan-pair-code')
    with TestClient(worker.app, base_url=f'http://{host}', client=peer, headers=headers) as client:
        if pair_browser:
            assert client.post('/api/ignore', json=SCORE).status_code == 401
            paired = client.get('/web/?pair=synthetic-lan-pair-code', follow_redirects=False)
            assert paired.status_code == 302
        for ref in (SCORE, {'task_id': 'synthetic-task'}, {'source': 'jw', 'course': 'Synthetic task course'}):
            assert client.post('/api/ignore', json=ref).status_code == 200
            if ref == SCORE:
                assert client.get(READ_ROUTES['grades']).json()[0]['ignored'] is True
            assert client.delete('/api/ignore', params=ref).json() == {'removed': 1}
        assert client.get(READ_ROUTES['grades']).json()[0]['ignored'] is False
        revision = store.version
        created = client.post('/api/schedule', json=EVENT)
        assert created.status_code == 201
        assert Store(store.path).version == revision + 1
        path = f"/api/schedule/{created.json()['id']}"
        assert client.get('/api/schedule').json() == [created.json()]
        updated = client.patch(path, json={'title': 'Updated synthetic event'})
        assert updated.status_code == 200
        assert Store(store.path).version == revision + 2
        exported = client.get('/api/export/schedule.ics')
        assert exported.status_code == 200
        assert exported.headers['content-type'].startswith('text/calendar')
        assert 'SUMMARY:Updated synthetic event' in exported.text
        assert client.delete(path).json() == {'deleted': True}
        assert Store(store.path).version == revision + 3
        assert client.get('/api/schedule').json() == []
    assert notifications == ['ignore'] * 6 + ['schedule'] * 3


@pytest.mark.parametrize(('host', 'headers', 'status'), [
    (LAN, {}, 401),
    (LAN, {'X-Study-Inbox-Agent-Token': 'wrong'}, 403),
    (LAN, {'Sec-Fetch-Site': 'same-origin'}, 401),
    (LAN, {**AUTH, 'Origin': 'https://public.example'}, 403),
    (LAN, {**AUTH, 'Sec-Fetch-Site': 'cross-site'}, 403),
    ('8.8.8.8:8789', AUTH, 400),
    ('invalid host', AUTH, 400),
])
def test_mobile_writes_reject_invalid_auth_and_browser_headers(worker, host, headers, status):
    store = worker.store
    path = f"/api/schedule/{store.create_schedule_event(EVENT)['id']}"
    revision = store.version
    with TestClient(worker.app, base_url='http://127.0.0.1:8789', client=PHONE) as client:
        client.headers.update({'Host': host, **headers})
        assert client.post('/api/ignore', json=SCORE).status_code == status
        assert client.delete('/api/ignore', params=SCORE).status_code == status
        assert client.post('/api/schedule', json=EVENT).status_code == status
        assert client.patch(path, json={'title': 'Denied'}).status_code == status
        assert client.delete(path).status_code == status
        if status == 400:
            assert client.get('/api/export/schedule.ics').status_code == 400
    assert Store(store.path).version == revision
