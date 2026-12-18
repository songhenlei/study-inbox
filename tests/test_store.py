import json
from datetime import date
from pathlib import Path
from core.store import Store, make_id
from core.paste import parse

SAMPLES = json.loads((Path(__file__).resolve().parents[1] / 'samples' / 'tasks.json').read_text(encoding='utf-8'))

def test_upsert_and_reschedule(tmp_path):
    store = Store(tmp_path / 'test.db')
    store.upsert(SAMPLES[2])
    store.upsert(SAMPLES[2])
    assert len(store.list()) == 1
    store.upsert(SAMPLES[3])
    assert len(store.list()) == 1
    assert store.list()[0]['due_at'] == '2026-12-22T23:59:00'

def test_null_sort_and_same_title(tmp_path):
    store = Store(tmp_path / 'test.db')
    for task in SAMPLES:
        store.upsert(task)
    tasks = store.list()
    assert len(tasks) == 6
    assert len([t for t in tasks if t['title'] == '第一章练习']) == 2
    assert tasks[-1]['due_at'] is None
    assert [t['due_at'] for t in tasks if t['due_at']] == sorted(t['due_at'] for t in tasks if t['due_at'])
    assert make_id({'source': 'manual', 'title': '同名', 'course': 'A'}) != make_id({'source': 'manual', 'title': '同名', 'course': 'B'})
    assert next(t for t in tasks if t['title'] == '提交材料')['due_at'] is None

def test_paste():
    draft = parse('高数作业：12月18日 23:59 前提交', date(2026, 12, 14))
    assert draft['due_at'] == '2026-12-18T23:59:00'
    assert draft['type'] == 'homework'


def test_task_patch_rolls_back_when_revision_write_fails(tmp_path, monkeypatch):
    import sqlite3

    import pytest

    store = Store(tmp_path / 'patch.db')
    task = store.upsert(SAMPLES[0])
    revision = store.version

    def fail_revision(db):
        raise sqlite3.OperationalError('synthetic revision failure')

    monkeypatch.setattr(store, '_write_revision_in_tx', fail_revision)
    with pytest.raises(sqlite3.OperationalError):
        store.patch(task['id'], {'due_at': '2026-12-20T12:00:00'})
    assert store.version == revision
    assert store.list()[0]['due_at'] == task['due_at']

def test_adapters_registry():
    from adapters.registry import ADAPTERS, describe
    assert 'chaoxing' in ADAPTERS
    items = describe()
    assert items and items[0]['platform'] == 'chaoxing'
    assert items[0]['logged_in'] in (True, False)

def test_http(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv('STUDY_INBOX_DB', str(tmp_path / 'api.db'))
    app_module = importlib.import_module('server.app')
    monkeypatch.setattr(app_module, 'store', Store(tmp_path / 'api.db'))
    from fastapi.testclient import TestClient
    with TestClient(app_module.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000)) as client:
        assert client.get('/api/health').json() == {'ok': True}
        draft = client.post('/api/import/paste', json={'text': '高数作业：12月18日 23:59 前提交'}).json()['draft']
        assert draft['due_at'].endswith('-12-18T23:59:00')
        assert client.get('/api/tasks').json() == []
        created = client.post('/api/tasks', json=SAMPLES[0])
        assert created.status_code == 201
        task_id = created.json()['id']
        updated = client.patch('/api/tasks/' + task_id, json={'due_at': None, 'status': 'todo'})
        assert updated.status_code == 200 and updated.json()['due_at'] is None
        assert client.get('/api/tasks').json()[0]['status'] == 'todo'
        assert client.get('/api/adapters').json()[0]['platform'] == 'chaoxing'
        assert client.post('/api/sync/nope').status_code == 404
        ics = client.get('/api/export/ics')
        assert ics.status_code == 200 and 'BEGIN:VCALENDAR' in ics.text

def test_version_is_visible_to_another_store_instance(tmp_path):
    first = Store(tmp_path / 'shared.db')
    second = Store(tmp_path / 'shared.db')
    assert second.version == 0
    first.upsert({'id': 'manual:cross-instance', 'source': 'manual', 'type': 'homework',
                  'title': '跨实例版本', 'status': 'todo'})
    assert first.version >= 1
    assert second.version == first.version
