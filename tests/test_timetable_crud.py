import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.store import Store
from core.timetable import fingerprint


URL = '/api/timetable'
ROW = dict(day=2, start=3, end=4, name='线性代数', weeks='1-16周(双)',
           room='A302', teacher='林老师', kch='00123', credit='2.0')


def test_legacy_migration_preserves_ids_and_original_deletion_key(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as db:
        db.execute('''CREATE TABLE timetable (
            day INTEGER NOT NULL CHECK(day BETWEEN 1 AND 7),
            start INTEGER NOT NULL, end INTEGER NOT NULL,
            name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL,
            teacher TEXT NOT NULL, updated_at TEXT NOT NULL,
            CHECK(1 <= start AND start <= end AND end <= 12)
        )''')
        db.execute('''INSERT INTO timetable (rowid, day, start, end, name, weeks, room, teacher, updated_at)
                      VALUES (42, :day, :start, :end, :name, :weeks, :room, :teacher, 'old')''', ROW)
    saved, = Store(path).list_timetable()
    assert saved == dict(ROW, id=42, source='import', kch=None, credit=None, note=None, updated_at='old')
    store = Store(path)
    assert store.list_timetable() == [saved]
    assert store.update_timetable_entry(42, {'room': '北楼'})['id'] == 42
    assert store.delete_timetable_entry(42)
    store.replace_timetable([dict(ROW, kch='')])
    assert store.list_timetable() == []
    assert store.add_timetable_entry(ROW)['id'] > 42


def test_fingerprint_stable_and_unambiguous():
    parts = (2, 3, 4, '线性代数', '1-16周(双)', 'A302', '林老师', '00123')
    assert fingerprint(*parts) == 'b53b2622458b'
    assert fingerprint('2', '3', '4', *parts[3:]) == fingerprint(*parts)
    assert fingerprint(*parts[:-1], None) == fingerprint(*parts[:-1], '')
    assert fingerprint(*parts[:-1], '123') != fingerprint(*parts)
    assert fingerprint(*parts[:5], 'a|b', 'c', '') != fingerprint(*parts[:5], 'a', 'b|c', '')


def test_manual_crud_and_replacements_are_isolated(tmp_path):
    store = Store(tmp_path / 'test.db')
    added = store.add_timetable_entry(dict(ROW, source='jw', id=99))
    assert added['source'] == 'manual' and added['id'] != 99
    assert store.list_timetable() == [added]
    item = store.update_timetable_entry(added['id'], dict(day=1, source='jw', id=99, credit=0))
    assert item == dict(added, day=1, credit='0', updated_at=item['updated_at'])
    store.replace_timetable([ROW])
    store.replace_timetable([dict(ROW, day=3)], source='jw')
    store.replace_timetable([dict(ROW, day=4)])
    manual, synced, imported = store.list_timetable()
    assert manual == item
    assert (synced['source'], synced['day']) == ('jw', 3)
    assert (imported['source'], imported['day']) == ('import', 4)
    store.replace_timetable([], source='jw')
    assert store.list_timetable() == [manual, imported]
    assert store.delete_timetable_entry(item['id'])
    assert not store.delete_timetable_entry(item['id'])
    assert store.update_timetable_entry(item['id'], ROW) is None
    assert store.ignored() == set()


def test_delete_persists_across_reopen_and_clear_only_resets_timetable(tmp_path):
    path = tmp_path / 'test.db'
    store = Store(path)
    store.ignore('task', 'leave-me')
    store.replace_timetable([ROW], source='jw')
    saved, = store.list_timetable()
    store.update_timetable_entry(saved['id'], {'room': '新教室', 'teacher': '王老师'})
    assert store.delete_timetable_entry(saved['id'])
    store = Store(path)
    assert ('timetable', 'b53b2622458b') in store.ignored()
    store.replace_timetable([dict(ROW, credit='3'), dict(ROW, kch='00124')], source='jw')
    store.replace_timetable([ROW])
    kept, = store.list_timetable()
    assert kept['kch'] == '00124'
    assert not store.delete_timetable_entry(saved['id'])
    store.add_timetable_entry(ROW)
    assert len(store.list_timetable()) == 2
    store.clear_timetable()
    assert store.list_timetable() == []
    assert store.ignored() == {('task', 'leave-me')}
    store.replace_timetable([ROW], source='jw')
    assert len(store.list_timetable()) == 1


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = Store(tmp_path / 'api.db')
    monkeypatch.setenv('STUDY_INBOX_DB', store.path)
    from server import app
    monkeypatch.setattr(app, 'store', store)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app, 'sync_state', {})
    with TestClient(app.app, base_url='http://127.0.0.1:8788', client=('127.0.0.1', 12345)) as api:
        yield api


def test_api_crud_and_origin(client):
    evil = {'Origin': 'https://example.org'}
    assert client.post(URL, json=ROW, headers=evil).status_code == 403
    result = client.post(URL, json=dict(ROW, name=' 线性代数 ', credit=2.5))
    assert result.status_code == 201
    item = result.json()
    assert item['source'] == 'manual' and item['credit'] == '2.5' and item['kch'] == '00123'
    assert item['name'] == '线性代数'
    endpoint = f"{URL}/{item['id']}"
    assert client.patch(endpoint, json={'day': 1}, headers=evil).status_code == 403
    assert client.delete(endpoint, headers=evil).status_code == 403
    assert client.get(URL).json() == [dict(item, week_numbers=list(range(2, 17, 2)))]
    result = client.patch(endpoint, json={'weeks': '3周,6周', 'end': 5, 'source': 'jw'})
    assert result.status_code == 200
    assert result.json() == dict(item, weeks='3周,6周', end=5, updated_at=result.json()['updated_at'])
    assert client.get(URL).json() == [dict(result.json(), week_numbers=[3, 6])]
    assert client.delete(endpoint).status_code == 200
    assert client.get(URL).json() == []
    assert client.patch(endpoint, json={'day': 1}).status_code == 404
    assert client.delete(endpoint).status_code == 404


@pytest.mark.parametrize('change', [
    {'name': ' '}, {'day': 8}, {'start': 5}, {'end': 13}, {'weeks': '19-10周'},
    {'kch': ['x']}, {'credit': True},
])
def test_validate_before_writing(client, change):
    assert client.post(URL, json=dict(ROW, **change)).status_code == 422
    saved = client.post(URL, json=ROW).json()
    assert client.patch(f"{URL}/{saved['id']}", json=change).status_code == 422
    assert client.get(URL).json() == [dict(saved, week_numbers=list(range(2, 17, 2)))]


def test_grouped_sessions_are_individually_addressable(client):
    rows = [ROW, dict(ROW, teacher='张老师', weeks='单周')]
    assert client.post(URL + '/import', json=rows).json() == {'count': 1}
    first, = client.get(URL).json()
    alternate_id, = first['alternate_ids']
    assert alternate_id != first['id']
    assert client.patch(f'{URL}/{alternate_id}', json={'teacher': '李老师'}).status_code == 200
    updated, = client.get(URL).json()
    assert updated['teacher'] == ROW['teacher']
    assert updated['alternates'][0]['teacher'] == '李老师'
    assert client.delete(f'{URL}/{alternate_id}').status_code == 200
    assert client.post(URL + '/import', json=rows).json() == {'count': 1}
    remaining, = client.get(URL).json()
    assert 'alternates' not in remaining and remaining['teacher'] == ROW['teacher']
    assert client.get('/api/ignore').json() == {'items': []}
    assert client.post('/api/ignore', json={'task_id': 'other'}).json() == {'ignored': 1}


def test_sync_and_import_preserve_manual_and_respect_deletions(client, tmp_path, monkeypatch):
    cookie = tmp_path / 'cookie.json'
    cookie.write_text('[]')
    monkeypatch.setenv('STUDY_INBOX_COOKIES', str(cookie))

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_text(json.dumps({'timetable': [ROW]}), encoding='utf-8')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, 'run', fake_run)
    manual = client.post(URL, json=ROW).json()
    imported = dict(ROW, name='大学物理')
    for _ in range(2):
        assert client.post(URL + '/import', json=[imported]).json() == {'count': 1}
        assert client.post('/api/sync/jw').status_code == 200
        rows = client.get(URL).json()
        assert len(rows) == 3
        by_source = {row['source']: row for row in rows}
        assert by_source['manual']['id'] == manual['id']
        assert by_source['jw']['credit'] == '2.0' and by_source['jw']['kch'] == '00123'
        assert by_source['import']['name'] == '大学物理'
    for source in ('jw', 'import'):
        assert client.delete(f"{URL}/{by_source[source]['id']}").status_code == 200
    assert client.post('/api/sync/jw').status_code == 200
    assert client.post(URL + '/import', json=[imported]).json() == {'count': 0}
    assert [row['id'] for row in client.get(URL).json()] == [manual['id']]
    assert client.delete(URL).json() == {'count': 0}
    assert client.get(URL).json() == []
    assert client.post('/api/sync/jw').status_code == 200
    assert client.post(URL + '/import', json=[imported]).json() == {'count': 1}
    assert {row['source'] for row in client.get(URL).json()} == {'jw', 'import'}

def test_course_notes_validate_and_survive_replacement(client):
    from server.app import store

    created = client.post(URL, json=dict(ROW, note='  带教材  ')).json()
    path = f'{URL}/{created["id"]}'
    assert created['note'] == '带教材'
    assert client.patch(path, json={'note': '字' * 1001}).status_code == 422
    assert client.post(URL, json=dict(ROW, note=1)).status_code == 422
    assert client.patch(path, json={'note': '字' * 1000}).json()['note'] == '字' * 1000
    assert client.patch(path, json={'note': '  '}).json()['note'] is None

    store.replace_timetable([ROW], source='jw')
    imported, = [row for row in client.get(URL).json() if row['source'] == 'jw']
    assert client.patch(f'{URL}/{imported["id"]}', json={'note': '保留', 'room': '临时换教室'}).status_code == 200
    store.replace_timetable([ROW], source='jw')
    imported, = [row for row in client.get(URL).json() if row['source'] == 'jw']
    assert imported['note'] == '保留'
    # 导入同槽位课程不覆盖教务来源、课程代码、学分与备注，也不产生重复行。
    store.replace_timetable([dict(ROW, kch='different', credit=None)], source='import')
    kept_jw, = [row for row in client.get(URL).json() if row['source'] == 'jw']
    assert kept_jw['kch'] == '00123' and kept_jw['credit'] == '2.0' and kept_jw['note'] == '保留'
    assert [row for row in client.get(URL).json() if row['source'] == 'import'] == []
    assert len(client.get(URL).json()) == 2

    # 反向：先导入再加备注，后续教务同步同槽位时继承备注并取代 import 影子行。
    other = dict(ROW, day=4, name='概率论', kch=None, credit=None)
    store.replace_timetable([other], source='import')
    imp_other, = [row for row in client.get(URL).json() if row['source'] == 'import']
    assert client.patch(f'{URL}/{imp_other["id"]}', json={'note': '带公式表'}).status_code == 200
    store.replace_timetable([ROW, dict(other, kch='00999', credit='3.0')], source='jw')
    by_name = {row['name']: row for row in client.get(URL).json() if row['source'] != 'manual'}
    assert set(by_name) == {'线性代数', '概率论'}
    assert by_name['概率论']['source'] == 'jw'
    assert by_name['概率论']['kch'] == '00999' and by_name['概率论']['credit'] == '3.0'
    assert by_name['概率论']['note'] == '带公式表'


def test_import_preserves_jw_course_metadata_and_notes_across_sequence(client):
    from server.app import store

    # 1) 教务同步课程 A（带课程代码、学分）并添加用户备注
    store.replace_timetable([ROW], source='jw')
    jw_a, = client.get(URL).json()
    assert client.patch(f'{URL}/{jw_a["id"]}', json={'note': '带教材'}).status_code == 200

    # 2) 导入同名同槽位但缺课程代码与学分的 A（模拟 PDF/文本导入）
    import_a = {k: ROW[k] for k in ('day', 'start', 'end', 'name', 'weeks', 'room', 'teacher')}
    res_a = client.post(URL + '/import', json=[import_a])
    assert res_a.status_code == 200 and res_a.json() == {'count': 1}
    after_a = client.get(URL).json()
    assert len(after_a) == 1
    assert after_a[0]['source'] == 'jw'
    assert after_a[0]['kch'] == '00123' and after_a[0]['credit'] == '2.0'
    assert after_a[0]['note'] == '带教材'

    # 3) 再导入仅含 B 的课表：A（教务）不能消失，且保留代码/学分/备注；B 为 import
    import_b = dict(day=5, start=1, end=2, name='大学物理', weeks='1-16周', room='B205', teacher='周老师')
    res_b = client.post(URL + '/import', json=[import_b])
    assert res_b.status_code == 200 and res_b.json() == {'count': 1}
    after_b = {row['name']: row for row in client.get(URL).json()}
    assert set(after_b) == {'线性代数', '大学物理'}
    assert after_b['线性代数']['source'] == 'jw'
    assert after_b['线性代数']['kch'] == '00123' and after_b['线性代数']['credit'] == '2.0'
    assert after_b['线性代数']['note'] == '带教材'
    assert after_b['大学物理']['source'] == 'import'

    # 4) 重新同步教务 A：A 的教务来源/代码/学分/备注仍在，B 也在，无重复幽灵行
    store.replace_timetable([ROW], source='jw')
    final_rows = client.get(URL).json()
    assert len(final_rows) == 2
    by_name = {row['name']: row for row in final_rows}
    assert by_name['线性代数']['source'] == 'jw'
    assert by_name['线性代数']['kch'] == '00123' and by_name['线性代数']['credit'] == '2.0'
    assert by_name['线性代数']['note'] == '带教材'
    assert by_name['大学物理']['source'] == 'import'

    # 5) 导出 ICS：A 按周展开不重复，且保留备注
    store.set_term_settings({'manual': True, 'start': '2026-09-07', 'weeks': 16})
    ics = client.get('/api/export/schedule.ics')
    assert ics.status_code == 200
    text = ics.text.replace('\r\n ', '')
    assert text.count('SUMMARY:线性代数') == 8  # 1-16周(双) 共 8 周，无重复行
    assert text.count('SUMMARY:大学物理') == 16
    assert r'DESCRIPTION:林老师\n带教材' in text

    # 6) 教务暂时同步空列表后再同步回 A，持久化备注仍可恢复
    store.replace_timetable([], source='jw')
    store.replace_timetable([ROW], source='jw')
    recovered, = [row for row in client.get(URL).json() if row['name'] == '线性代数']
    assert recovered['note'] == '带教材'

    # 7) 用户显式清空备注后，重同步不应复活旧备注
    assert client.patch(f'{URL}/{recovered["id"]}', json={'note': ''}).json()['note'] is None
    store.replace_timetable([ROW], source='jw')
    cleared, = [row for row in client.get(URL).json() if row['name'] == '线性代数']
    assert cleared['note'] is None
