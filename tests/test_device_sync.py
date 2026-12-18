"""Offline device-sync contract and transaction tests (synthetic data only)."""
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from core.store import Store, make_id

TOKEN = 'synthetic-device-test-token'


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('STUDY_INBOX_DB', str(tmp_path / 'tasks.db'))
    monkeypatch.setenv('STUDY_INBOX_AGENT_TOKEN', TOKEN)
    monkeypatch.delenv('STUDY_INBOX_LAN', raising=False)
    from server import app as srv
    st = Store(tmp_path / 'tasks.db')
    monkeypatch.setattr(srv, 'store', st)
    monkeypatch.setattr(srv, 'ROOT', tmp_path)
    monkeypatch.setattr(srv, 'DEMO_MODE', False)
    with TestClient(srv.app, base_url='http://127.0.0.1:8789', client=('127.0.0.1', 12345)) as c:
        yield c, st, srv


def task(native='1', platform='yiban', **kw):
    t = dict(source=platform, native_id=native, type='homework', title='Synthetic homework',
             course='Synthetic course', status='todo', due_at='2099-12-31T23:59:00',
             url_kind='detail', source_state='ok')
    t.update(kw)
    t['id'] = make_id(t)
    return t


def body(items=None, ops=None, **kw):
    return dict(device_id='android-test', platform='yiban', items=items or [], ops=ops or [],
                client_time='2026-12-17T09:00:00+08:00', **kw)


def sync(c, payload):
    r = c.post('/api/device/sync', json=payload)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize('platform', ['yiban', 'yuketang', 'jw', 'mooc', 'chaoxing'])
def test_legacy_claim_does_not_stop_pc_after_upgrade_or_return(env, monkeypatch, platform):
    c, st, srv = env
    monkeypatch.setattr(srv, 'sync_state', {})
    monkeypatch.setattr(srv, '_sync_platform_data', lambda p, cfg: dict(synced=17, platform=p))
    with st.connect() as db:
        st._device_meta(db, 'platform_owner', {platform: 'phone'})
    payload = dict(body([task(platform=platform)], claim=True), platform=platform)
    assert Store(st.path).platform_owner(platform) == 'pc'
    # The PC can sync while the phone is absent, including after upgrade.
    assert c.post('/api/sync/' + platform).json()['synced'] == 17
    result = sync(c, payload)
    assert result['owner'] == 'pc' and result['owns_platform'] is True

    endpoint = '/api/platform-owner/' + platform
    assert c.put(endpoint, json={'owner': 'phone'}).status_code == 200
    assert Store(st.path).platform_owner(platform) == 'phone'
    assert c.put(endpoint, json={'owner': 'pc'}).json() == dict(platform=platform, owner='pc')
    assert sync(c, payload)['owner'] == 'pc'
    assert c.post('/api/sync/' + platform).json()['synced'] == 17


def test_explicit_phone_owner_still_updates_jw_grades_and_innovation(env, monkeypatch):
    c, st, srv = env
    cookie = srv.ROOT / 'synthetic.json'
    cookie.write_text('[]', encoding='utf-8')
    monkeypatch.setattr(srv, 'sync_state', {})
    monkeypatch.setattr(srv, '_sync_cookie_path', lambda _: cookie)
    row = task(platform='jw', type='exam')
    credit = dict(category='Synthetic category', required='2', earned=1, returned=None)
    payload = dict(tasks=[row], scores=[dict(course='Synthetic course', score='90')],
                   innovation=[credit], innovation_complete=True,
                   innovation_fetched_at='2040-01-01T12:00:00')

    def run(cmd, **kwargs):
        Path(cmd[cmd.index('--out') + 1]).write_text(json.dumps(payload), encoding='utf-8')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(srv.subprocess, 'run', run)
    assert c.put('/api/platform-owner/jw', json={'owner': 'phone'}).status_code == 200
    assert c.post('/api/sync/jw').json() == dict(synced=0, platform='jw', skipped='phone_owned')
    assert st.list_scores('jw')[0]['score'] == '90'
    assert st.list_innovation()['items'] == [credit]
    assert not st.list_tasks_agent()
    adapter = next(x for x in c.get('/api/adapters').json() if x['platform'] == 'jw')
    assert adapter['sync']['skipped'] == 'phone_owned'

    with st.connect() as db:
        db.execute("UPDATE meta SET updated_at='2000-01-01T00:00:00' WHERE key='phone_task_lease.jw'")
    assert st.platform_owner('jw') == 'pc'
    assert c.post('/api/sync/jw').json() == dict(synced=1, platform='jw')
    assert st.list_tasks_agent()[0]['id'] == row['id']


def test_platform_observation_advances_shared_task_and_survives_stale_snapshots(env):
    c, st, _ = env
    todo = task(platform='chaoxing')
    done = dict(todo, status='done')
    for row, expected in zip((todo, done, done, todo), ('todo', 'done', 'done', 'done')):
        returned = sync(c, dict(body([row]), platform='chaoxing'))
        assert returned['items'][0]['status'] == expected
        assert returned['status_overrides'] == []
        assert st.list_tasks_agent()[0]['status'] == expected
    st.upsert_many([todo])
    assert st.list_tasks_agent()[0]['status'] == 'done'

    another = task('pc', platform='chaoxing')
    sync(c, dict(body([another]), platform='chaoxing'))
    st.upsert_many([dict(another, status='done')])
    returned = sync(c, dict(body([another]), platform='chaoxing'))
    assert next(r for r in returned['items'] if r['id'] == another['id'])['status'] == 'done'


def test_status_flags_pc_return_and_deleted_shield(env):
    c, st, _ = env
    rows = [task(str(i)) for i in range(4)]
    sync(c, body(rows))
    st.patch('yiban:0', {'status': 'done'})
    st.ignore('task', 'yiban:1')
    st.delete_task('yiban:2')
    r = sync(c, body(rows))
    assert next(x for x in r['items'] if x['id'] == 'yiban:0')['confirmed_at']
    assert r['ignored'] == ['yiban:1'] and r['deleted'] == ['yiban:2']
    assert 'yiban:2' not in [x['id'] for x in r['items']]
    r = sync(c, body(rows, [dict(op='status', id='yiban:0', status='todo'),
                           dict(op='unignore', id='yiban:1'), dict(op='ignore', id='yiban:3')]))
    assert next(x for x in r['items'] if x['id'] == 'yiban:0')['confirmed_at'] is None
    assert r['ignored'] == ['yiban:3']
    r = sync(c, body(ops=[dict(op='status', id='yiban:0', status='done'), dict(op='delete', id='yiban:3')]))
    assert next(x for x in r['items'] if x['id'] == 'yiban:0')['status'] == 'done'
    assert r['deleted'] == ['yiban:2', 'yiban:3'] and not r['ignored']
    # Retrying a committed delete and an old status for a PC tombstone is harmless.
    sync(c, body(rows, [dict(op='delete', id='yiban:3'), dict(op='status', id='yiban:2', status='todo')]))


def test_stale_phone_done_snapshot_preserves_pc_reopen(env):
    c, st, _ = env
    row = task()
    task_id = row['id']
    assert sync(c, body([row]))['items'][0]['status'] == 'todo'
    status_op = dict(op='status', id=task_id, status='done')
    stale = sync(c, body([row], [status_op]))['items'][0]
    assert stale['status'] == 'done' and stale['confirmed_at']

    patched = c.patch(f'/api/tasks/{task_id}', json={'status': 'todo'})
    assert patched.status_code == 200, patched.text
    assert patched.json()['status'] == 'todo' and patched.json()['confirmed_at'] is None

    st = Store(st.path)
    st.upsert_many([stale])
    assert st.list_tasks_agent()[0]['status'] == 'todo'
    result = sync(c, body([stale]))
    assert result['status_overrides'] == [task_id]
    returned = result['items'][0]
    stored = st.list_tasks_agent()[0]
    for merged in (returned, stored):
        assert merged['status'] == 'todo'
        assert merged['confirmed_at'] is None


def test_snapshot_initializes_new_status_and_ops_win_for_existing_rows(env):
    c, _, _ = env
    confirmed_at = '2026-12-17T08:00:00'
    done = task(status='done', confirmed_at=confirmed_at)
    platform_done = task('2', status='done')
    rows = sync(c, body([done, platform_done]))['items']
    assert [(r['status'], r['confirmed_at']) for r in rows] == [
        ('done', confirmed_at), ('done', None),
    ]

    old_todos = [task(title='Updated title'), task('2')]
    rows = sync(c, body(old_todos))['items']
    assert [(r['status'], r['confirmed_at']) for r in rows] == [
        ('done', confirmed_at), ('done', None),
    ]
    assert rows[0]['title'] == 'Updated title'

    todo_op = dict(op='status', id=done['id'], status='todo')
    row = sync(c, body([done], [todo_op]))['items'][0]
    assert row['status'] == 'todo' and row['confirmed_at'] is None

    done_op = dict(op='status', id=done['id'], status='done')
    row = sync(c, body([task()], [done_op]))['items'][0]
    assert row['status'] == 'done' and row['confirmed_at']


def test_hash_ids_and_pc_only_rows(env):
    c, st, _ = env
    row = task(None)
    st.upsert(row)
    st.ignore('task', row['id'])
    r = sync(c, body())
    assert r['items'][0]['id'] == row['id'] and r['ignored'] == [row['id']]
    st.delete_task(row['id'])
    r = sync(c, body())
    assert r['deleted'] == [row['id']]


@pytest.mark.parametrize('header', [None, 'bad', 'bearer', 'direct', 'file'])
def test_remote_auth(env, monkeypatch, header):
    _, st, srv = env
    monkeypatch.setenv('STUDY_INBOX_LAN', '1')
    headers = {}
    if header == 'bad': headers = {'Authorization': 'Bearer wrong'}
    if header == 'bearer': headers = {'Authorization': 'Bearer ' + TOKEN}
    if header in ('direct', 'file'): headers = {'X-Study-Inbox-Agent-Token': TOKEN}
    if header == 'file':
        monkeypatch.delenv('STUDY_INBOX_AGENT_TOKEN')
        (srv.ROOT / '.cache').mkdir()
        (srv.ROOT / '.cache' / 'agent-token').write_text(TOKEN, encoding='utf-8')
    with TestClient(srv.app, base_url='http://192.168.1.8:8789', client=('192.168.1.9', 12345)) as c:
        for path, method, payload in [('/api/device/sync', c.post, body()),
                                     ('/api/platform-owner/yiban', c.put, {'owner': 'phone'})]:
            r = method(path, json=payload, headers=headers)
            assert r.status_code == (401 if header is None else 403 if header == 'bad' else 200)
            assert TOKEN not in r.text


def test_loopback_and_host_origin_protection(env):
    c, _, _ = env
    assert c.post('/api/device/sync', json=body()).status_code == 200
    assert c.post('/api/device/sync', json=body(), headers={'Host': 'evil.example'}).status_code == 400
    for path, method, payload in [('/api/device/sync', c.post, body()),
                                 ('/api/platform-owner/yiban', c.put, {'owner': 'phone'})]:
        assert method(path, json=payload, headers={'Origin': 'https://evil.example'}).status_code == 403
        assert method(path, json=payload, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert c.post('/api/device/sync', json=body(), headers={'X-Forwarded-For': '192.168.1.9'}).status_code == 401


@pytest.mark.parametrize('change', [
    {'platform': 'manual'}, {'platform': []}, {'claim': 'true'}, {'device_id': ''},
    {'items': [{}]}, {'items': [task(source='jw')]}, {'items': [task(type='course')]},
    {'items': [task(status='bad')]}, {'items': [task(title=[])]}, {'items': [task(source_state='invalid')]},
    {'items': [dict(task(), id='wrong')]}, {'items': [task(due_at='nonsense')]},
    {'items': [task(), task()]}, {'items': 'bad'}, {'ops': [{'op': []}]},
    {'ops': [{'op': 'status', 'id': 'yiban:1', 'status': []}]}, {'client_time': None},
])
def test_validation_no_partial_writes(env, change):
    c, st, _ = env
    p = body([task()], claim=True); p.update(change)
    rev = st.version
    assert c.post('/api/device/sync', json=p).status_code == 422
    assert st.version == rev and not st.list() and st.platform_owner('yiban') == 'pc'


def test_operation_failure_rolls_back_claim_items_and_revision(env):
    c, st, srv = env
    rev, events = st.version, srv._event_rev
    p = body([task()], [dict(op='status', id='yiban:1', status='done'),
                       dict(op='ignore', id='yiban:1'),
                       dict(op='delete', id='yiban:1'),
                       dict(op='status', id='jw:other', status='done')], claim=True)
    assert c.post('/api/device/sync', json=p).status_code == 422
    assert not st.list() and st.platform_owner('yiban') == 'pc'
    assert Store(st.path).version == rev and srv._event_rev == events


def test_db_failure_rolls_back_and_success_notifies(env, monkeypatch):
    c, st, srv = env
    before = st.version
    original = st._write_revision_in_tx
    def fail(db):
        raise sqlite3.OperationalError('synthetic failure')
    monkeypatch.setattr(st, '_write_revision_in_tx', fail)
    assert c.post('/api/device/sync', json=body([task()], claim=True)).status_code == 503
    assert not st.list() and st.platform_owner('yiban') == 'pc' and st.version == before
    monkeypatch.setattr(st, '_write_revision_in_tx', original)
    events = srv._event_rev
    reasons = []
    original_notify = srv._notify_change
    def notify(reason):
        reasons.append(reason)
        return original_notify(reason)
    monkeypatch.setattr(srv, '_notify_change', notify)
    r = sync(c, body([task()]))
    assert reasons == ['tasks']
    assert r['revision'] == before + 1 == Store(st.path).version
    assert srv._event_rev == events + 1
    event = c.get('/api/events?once=1').text
    assert 'event: ready' in event and json.loads(event.split('data: ')[1])['rev'] == events + 1


def test_cleanup_rules(env):
    c, st, _ = env
    rows = [task('done', status='done', due_at='2000-01-01T00:00:00'),
            task('exam', type='exam', due_at='2000-01-01T00:00:00'),
            task('keep', status='done', due_at='2000-01-01T00:00:00')]
    r = sync(c, body(rows, [dict(op='ignore', id='yiban:keep')]))
    assert [x['id'] for x in r['items']] == ['yiban:keep']
    quiz = task('quiz', platform='chaoxing', title='章节测验', due_at=None)
    p = body([quiz]); p['platform'] = 'chaoxing'
    assert sync(c, p)['items'] == []


@pytest.mark.parametrize('path,payload', [
    ('/api/platform-owner/invalid', {'owner': 'pc'}),
    ('/api/platform-owner/yiban', {'owner': []}),
    ('/api/platform-owner/yiban', {'owner': 'other'}),
    ('/api/platform-owner/yiban', {}),
    ('/api/device/sync', []),
])
def test_invalid_envelopes(env, path, payload):
    c, st, _ = env
    before = st.version
    method = c.put if 'platform-owner' in path else c.post
    assert method(path, json=payload).status_code == 422
    assert st.version == before


def test_malformed_and_oversized_body(env):
    c, st, _ = env
    before = st.version
    assert c.post('/api/device/sync', content='{broken').status_code == 422
    assert c.post('/api/device/sync', content=b' ' * (2 * 1024 * 1024 + 1)).status_code == 413
    assert st.version == before
