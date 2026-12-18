"""Agent 可编辑课表/课程接口（/api/agent/v1）测试套件。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.store import Store
from server.agent_api import TOKEN_ENV_VAR, TOKEN_HEADER, is_loopback_request

SAMPLE_JW = {
    'day': 2,
    'start': 3,
    'end': 4,
    'name': '线性代数',
    'weeks': '1-16周(双)',
    'room': 'A302',
    'teacher': '林老师',
    'kch': '00123',
    'credit': '2.0',
}

SAMPLE_MANUAL = {
    'day': 1,
    'start': 1,
    'end': 2,
    'name': '离散数学',
    'weeks': '1-16周',
    'room': '2-N201',
    'teacher': '王老师',
    'kch': 'CS101',
    'credit': '3.0',
}

TEST_TOKEN = 'test-agent-secret-token-xyz'


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / 'agent.sqlite3'
    st = Store(db_path)
    monkeypatch.setenv('STUDY_INBOX_DB', str(db_path))
    monkeypatch.setenv(TOKEN_ENV_VAR, TEST_TOKEN)
    monkeypatch.delenv('STUDY_INBOX_LAN', raising=False)
    from server import app as srv

    monkeypatch.setattr(srv, 'store', st)
    monkeypatch.setattr(srv, 'ROOT', tmp_path)
    monkeypatch.setattr(srv, 'DEMO_MODE', False)
    with TestClient(srv.app, base_url='http://127.0.0.1:8789') as client:
        yield {
            'client': client,
            'store': st,
            'root': tmp_path,
            'srv': srv,
            'headers': {TOKEN_HEADER: TEST_TOKEN},
        }


def test_manifest_structure_and_never_leaks_token(env):
    client = env['client']
    root = env['root']
    headers = env['headers']
    assert client.get('/api/agent/v1/manifest').status_code == 401
    res = client.get('/api/agent/v1/manifest', headers=headers)
    assert res.status_code == 200
    assert res.headers.get('cache-control') == 'no-store'
    assert TEST_TOKEN not in res.text
    assert not (root / '.cache' / 'agent-token').exists()

    data = res.json()
    assert data['api'] == 'study-inbox-agent'
    assert data['version'] == 'v1'
    assert data['base_path'] == '/api/agent/v1'
    assert data['defaults']['dry_run'] is True
    assert data['auth']['write']['loopback_exempt'] is True
    assert TOKEN_HEADER in data['auth']['write']['headers']
    assert data['auth']['write']['token_env'] == TOKEN_ENV_VAR
    assert data['auth']['write']['token_file'] == '.cache/agent-token'

    for key in ('day', 'start', 'end', 'name', 'weeks', 'room', 'teacher', 'kch', 'credit'):
        assert key in data['fields']
    assert data['fields']['weeks']['examples']

    op_names = {op['op'] for op in data['operations']}
    assert op_names == {'add', 'update', 'delete', 'upsert', 'update_course', 'delete_course'}

    for ex in ('read_timetable', 'read_courses', 'dry_run', 'add', 'update', 'delete'):
        assert ex in data['examples']
        assert 'curl' in data['examples'][ex]

    for err in ('unauthorized', 'forbidden', 'revision_conflict', 'validation_error', 'not_found', 'ambiguous_match'):
        assert err in data['error_codes']


def test_get_timetable_flat_rows_and_courses_aggregation(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    # 空库时均返回空列表而非报错
    assert client.get('/api/agent/v1/timetable').status_code == 401
    empty_tt = client.get('/api/agent/v1/timetable', headers=headers)
    assert empty_tt.status_code == 200
    assert empty_tt.json() == {'revision': 0, 'count': 0, 'entries': []}

    empty_courses = client.get('/api/agent/v1/courses', headers=headers)
    assert empty_courses.status_code == 200
    assert empty_courses.json() == {'revision': 0, 'count': 0, 'courses': []}

    # 同课程同节次分周换教师（/api/timetable 会折叠成 alternates，agent 必须保持扁平独立行）
    st.replace_timetable(
        [
            SAMPLE_JW,
            dict(SAMPLE_JW, weeks='1-15周(单)', teacher='张老师'),
            dict(SAMPLE_JW, day=4, start=1, end=2, weeks='1-16周', room='A305'),
        ],
        source='jw',
    )
    st.add_timetable_entry(dict(SAMPLE_MANUAL, kch=None, credit=None))

    tt = client.get('/api/agent/v1/timetable', headers=headers).json()
    assert tt['revision'] == st.version
    assert tt['count'] == 4
    assert len(tt['entries']) == 4
    assert all('id' in e and isinstance(e['id'], int) for e in tt['entries'])
    assert all('alternates' not in e for e in tt['entries'])
    assert all('week_numbers' in e and isinstance(e['week_numbers'], list) for e in tt['entries'])

    # 支持过滤参数
    filtered = client.get('/api/agent/v1/timetable', headers=headers, params={'source': 'manual'}).json()
    assert filtered['count'] == 1
    assert filtered['entries'][0]['name'] == '离散数学'

    courses_res = client.get('/api/agent/v1/courses', headers=headers).json()
    assert courses_res['revision'] == st.version
    assert courses_res['count'] == 2
    by_name = {c['name']: c for c in courses_res['courses']}

    la = by_name['线性代数']
    assert la['kch'] == '00123'
    assert la['credit'] == '2.0'
    assert la['teachers'] == ['林老师', '张老师']
    assert la['entry_count'] == 3
    assert len(la['entry_ids']) == 3
    assert len(la['slots']) == 3
    assert all(set(slot.keys()) >= {'id', 'day', 'start', 'end', 'weeks', 'room'} for slot in la['slots'])

    dm = by_name['离散数学']
    assert dm['kch'] is None
    assert dm['entry_count'] == 1

    # 查不到课程返回空列表而非报错
    miss = client.get('/api/agent/v1/courses', headers=headers, params={'name': '不存在的课程'})
    assert miss.status_code == 200
    assert miss.json()['courses'] == []
    assert miss.json()['count'] == 0


def test_dry_run_default_and_explicit_does_not_mutate_db_version_or_sse(env):
    client = env['client']
    st = env['store']
    headers = env['headers']
    root = env['root']

    rev0 = client.get('/api/revision', headers=headers).json()['rev']
    ver0 = st.version

    # 省略 dry_run，默认 true
    r1 = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'expected_revision': ver0,
            'operations': [{'op': 'add', 'client_ref': 'c1', 'entry': SAMPLE_MANUAL}],
        },
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body['ok'] is True
    assert body['dry_run'] is True
    assert body['applied'] is False
    assert body['revision'] == ver0
    assert body['backup_path'] is None
    assert body['summary'] == {'operations': 1, 'added': 1, 'updated': 0, 'deleted': 0, 'ignored_recorded': 0}
    assert body['results'][0]['status'] == 'would_add'
    assert body['results'][0]['client_ref'] == 'c1'
    assert body['results'][0]['id'] is None
    assert body['results'][0]['after']['source'] == 'manual'
    assert body['results'][0]['after']['week_numbers'] == list(range(1, 17))

    # 数据库、store.version、SSE rev、备份目录均未改变
    assert st.list_timetable() == []
    assert st.version == ver0
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev0
    assert not (root / '.cache' / 'tmp' / 'agent-backups').exists()


def test_apply_add_update_delete_backup_and_sse(env):
    client = env['client']
    st = env['store']
    headers = env['headers']
    root = env['root']

    rev0 = client.get('/api/revision', headers=headers).json()['rev']
    ver0 = st.version

    # 1) add
    r_add = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': ver0,
            'operations': [{'op': 'add', 'client_ref': 'add-1', 'entry': SAMPLE_MANUAL}],
        },
    )
    assert r_add.status_code == 200
    d_add = r_add.json()
    assert d_add['ok'] is True
    assert d_add['dry_run'] is False
    assert d_add['applied'] is True
    assert d_add['revision'] == ver0 + 1
    assert d_add['backup_path']
    backup_file = root / d_add['backup_path']
    assert backup_file.is_file()
    snap = json.loads(backup_file.read_text(encoding='utf-8'))
    assert snap['revision'] == ver0
    assert snap['timetable'] == []
    assert snap['ignored'] == []

    entry_id = d_add['results'][0]['id']
    assert isinstance(entry_id, int) and entry_id > 0
    assert d_add['results'][0]['status'] == 'added'
    assert d_add['results'][0]['after']['source'] == 'manual'
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev0 + 1

    # 2) update
    r_upd = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': d_add['revision'],
            'operations': [
                {
                    'op': 'update',
                    'client_ref': 'upd-1',
                    'id': entry_id,
                    'fields': {'room': '2-N305', 'weeks': '3-14周', 'credit': 3.5},
                }
            ],
        },
    )
    assert r_upd.status_code == 200
    d_upd = r_upd.json()
    assert d_upd['applied'] is True
    assert d_upd['results'][0]['status'] == 'updated'
    assert d_upd['results'][0]['before']['room'] == '2-N201'
    assert d_upd['results'][0]['after']['room'] == '2-N305'
    assert d_upd['results'][0]['after']['weeks'] == '3-14周'
    assert d_upd['results'][0]['after']['credit'] == '3.5'
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev0 + 2

    # 3) delete manual row
    r_del = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': d_upd['revision'],
            'operations': [{'op': 'delete', 'client_ref': 'del-1', 'id': entry_id}],
        },
    )
    assert r_del.status_code == 200
    d_del = r_del.json()
    assert d_del['applied'] is True
    assert d_del['results'][0]['status'] == 'deleted'
    assert d_del['results'][0]['ignored_recorded'] is False
    assert st.list_timetable() == []
    assert st.ignored() == set()
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev0 + 3


def test_upsert_add_update_and_rejects_ambiguous(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    # 0 条匹配 -> 新增（自动合并 match 中的默认字段）
    r1 = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {
                    'op': 'upsert',
                    'match': {'name': '操作系统', 'day': '周三', 'start': 1},
                    'entry': {'end': 2, 'weeks': '1-16周', 'room': 'B101', 'teacher': '陈老师'},
                }
            ],
        },
    )
    assert r1.status_code == 200
    assert r1.json()['results'][0]['status'] == 'added'
    created_id = r1.json()['results'][0]['id']

    # 1 条匹配 -> 幂等更新
    r2 = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {
                    'op': 'upsert',
                    'match': {'name': '操作系统', 'day': 3, 'start': 1},
                    'entry': {'room': 'B202'},
                }
            ],
        },
    )
    assert r2.status_code == 200
    assert r2.json()['results'][0]['status'] == 'updated'
    assert r2.json()['results'][0]['id'] == created_id
    assert r2.json()['results'][0]['after']['room'] == 'B202'

    # 再加一条同名同天同节次（不同周次）制造歧义
    st.add_timetable_entry(
        {'day': 3, 'start': 1, 'end': 2, 'name': '操作系统', 'weeks': '17-18周', 'room': 'B202', 'teacher': '李老师'}
    )
    ver_before = st.version
    rev_before = client.get('/api/revision', headers=headers).json()['rev']

    r3 = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {
                    'op': 'upsert',
                    'match': {'name': '操作系统', 'day': 3, 'start': 1},
                    'entry': {'room': 'B999'},
                }
            ],
        },
    )
    assert r3.status_code == 422
    detail = r3.json()['detail']
    assert detail['code'] == 'ambiguous_match'
    assert detail['index'] == 0
    assert detail['matched_count'] == 2
    assert len(detail['matched_ids']) == 2
    assert st.version == ver_before
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev_before


def test_update_course_and_delete_course_preserve_ignored_semantics(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    jw_rows = [
        dict(SAMPLE_JW, day=2, start=3, end=4, kch='001'),
        dict(SAMPLE_JW, day=4, start=1, end=2, kch='001'),
    ]
    st.replace_timetable(jw_rows, source='jw')
    st.add_timetable_entry(dict(SAMPLE_JW, day=5, start=5, end=6, kch='002'))

    # 仅更新 kch=001 的两行
    r_upd = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {
                    'op': 'update_course',
                    'name': '线性代数',
                    'kch': '001',
                    'fields': {'teacher': '周老师', 'credit': '2.5'},
                }
            ],
        },
    )
    assert r_upd.status_code == 200
    d_upd = r_upd.json()
    assert d_upd['summary']['updated'] == 2
    assert d_upd['results'][0]['affected_count'] == 2
    rows = st.list_timetable()
    k001 = [r for r in rows if r['kch'] == '001']
    k002 = [r for r in rows if r['kch'] == '002']
    assert len(k001) == 2 and all(r['teacher'] == '周老师' and r['credit'] == '2.5' for r in k001)
    assert len(k002) == 1 and k002[0]['teacher'] == '林老师'

    # 删除 kch=001 的两行（非 manual -> 写入原指纹到 ignored，后续同步不得复活）
    r_del = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{'op': 'delete_course', 'name': '线性代数', 'kch': '001'}],
        },
    )
    assert r_del.status_code == 200
    d_del = r_del.json()
    assert d_del['summary']['deleted'] == 2
    assert d_del['summary']['ignored_recorded'] == 2
    assert d_del['results'][0]['ignored_count'] == 2
    assert len(st.list_timetable_ignored()) == 2

    # 再次从教务同步同样的两行：必须保持被屏蔽，不复活
    st.replace_timetable(jw_rows, source='jw')
    remaining = st.list_timetable()
    assert len(remaining) == 1
    assert remaining[0]['kch'] == '002'

    # 删除不存在的课程报 422 not_found
    r_miss = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{'op': 'delete_course', 'name': '不存在的课'}],
        },
    )
    assert r_miss.status_code == 422
    assert r_miss.json()['detail']['code'] == 'not_found'


def test_delete_single_non_manual_row_after_edit_records_original_ignored(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.replace_timetable([SAMPLE_JW], source='jw')
    row_id = st.list_timetable()[0]['id']

    # 同批次先改教室再删，必须按原始排课指纹写 ignored
    res = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {'op': 'update', 'id': row_id, 'fields': {'room': '临时教室'}},
                {'op': 'delete', 'id': row_id},
            ],
        },
    )
    assert res.status_code == 200
    assert res.json()['results'][1]['ignored_recorded'] is True
    assert st.list_timetable() == []

    st.replace_timetable([SAMPLE_JW], source='jw')
    assert st.list_timetable() == []


def test_batch_atomicity_and_sequential_visibility(env):
    client = env['client']
    st = env['store']
    headers = env['headers']
    root = env['root']

    existing = st.add_timetable_entry(SAMPLE_MANUAL)
    ver0 = st.version
    rev0 = client.get('/api/revision', headers=headers).json()['rev']

    # 第 1、2 条合法，第 3 条未知 id -> 整批回滚，不写库、不建备份、不升版本、不发 SSE
    r_fail = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': ver0,
            'operations': [
                {'op': 'add', 'entry': dict(SAMPLE_MANUAL, day=5, name='新增课')},
                {'op': 'update', 'id': existing['id'], 'fields': {'room': '改坏了'}},
                {'op': 'update', 'id': 999999, 'fields': {'room': '不存在'}},
            ],
        },
    )
    assert r_fail.status_code == 422
    detail = r_fail.json()['detail']
    assert detail['code'] == 'not_found'
    assert detail['index'] == 2
    assert '999999' in detail['message']
    assert st.list_timetable() == [existing]
    assert st.version == ver0
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev0
    assert not (root / '.cache' / 'tmp' / 'agent-backups').exists()

    # 同批次先删后改同一 id -> 第 2 条报 422 not_found，且第 1 条删除也未落盘
    r_del_upd = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {'op': 'delete', 'id': existing['id']},
                {'op': 'update', 'id': existing['id'], 'fields': {'room': '不可能'}},
            ],
        },
    )
    assert r_del_upd.status_code == 422
    assert r_del_upd.json()['detail']['code'] == 'not_found'
    assert r_del_upd.json()['detail']['index'] == 1
    assert st.list_timetable() == [existing]

    # 同批次先 add 再 update_course 再 upsert -> 顺序可见，整批提交成功
    ops = [
        {'op': 'add', 'entry': {'day': 6, 'start': 1, 'end': 2, 'name': '计算方法', 'weeks': '1-8周'}},
        {'op': 'update_course', 'name': '计算方法', 'fields': {'credit': '2.5'}},
        {'op': 'upsert', 'match': {'name': '计算方法', 'day': 6}, 'entry': {'room': '东楼101'}},
    ]
    r_sim = client.post('/api/agent/v1/timetable/apply', headers=headers, json={'dry_run': True, 'operations': ops})
    assert r_sim.status_code == 200
    assert r_sim.json()['results'][2]['after']['room'] == '东楼101'
    assert r_sim.json()['results'][2]['after']['credit'] == '2.5'

    r_ok = client.post('/api/agent/v1/timetable/apply', headers=headers, json={'dry_run': False, 'operations': ops})
    assert r_ok.status_code == 200
    saved = [r for r in st.list_timetable() if r['name'] == '计算方法']
    assert len(saved) == 1
    assert saved[0]['room'] == '东楼101'
    assert saved[0]['credit'] == '2.5'


def test_expected_revision_conflict_returns_409_with_current_revision(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    r_first = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={'dry_run': False, 'expected_revision': 0, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
    )
    assert r_first.status_code == 200
    cur_rev = r_first.json()['revision']
    assert cur_rev == 1

    # dry_run 与 apply 带过期 expected_revision 均返回 409
    for dry in (True, False):
        r_conflict = client.post(
            '/api/agent/v1/timetable/apply',
            headers=headers,
            json={
                'dry_run': dry,
                'expected_revision': 0,
                'operations': [{'op': 'add', 'entry': dict(SAMPLE_MANUAL, day=3)}],
            },
        )
        assert r_conflict.status_code == 409
        detail = r_conflict.json()['detail']
        assert detail['code'] == 'revision_conflict'
        assert detail['revision'] == cur_rev
        assert detail['current_revision'] == cur_rev
        assert detail['expected_revision'] == 0

    # 现有 /api/timetable 写入也会推进 revision，触发 409
    assert client.post('/api/timetable', headers=headers, json=dict(SAMPLE_MANUAL, day=4)).status_code == 201
    r_conflict2 = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': cur_rev,
            'operations': [{'op': 'add', 'entry': dict(SAMPLE_MANUAL, day=5)}],
        },
    )
    assert r_conflict2.status_code == 409
    assert r_conflict2.json()['detail']['revision'] == st.version


def test_auth_non_loopback_requires_valid_token_and_never_echoes_secret(env):
    client = env['client']
    payload = {'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]}

    # TestClient peer 默认为 testclient（非回环）
    r_missing = client.post('/api/agent/v1/timetable/apply', json=payload)
    assert r_missing.status_code == 401
    assert r_missing.json()['detail']['code'] == 'unauthorized'
    assert TEST_TOKEN not in r_missing.text

    r_wrong = client.post(
        '/api/agent/v1/timetable/apply',
        headers={TOKEN_HEADER: 'wrong-token'},
        json=payload,
    )
    assert r_wrong.status_code == 403
    assert r_wrong.json()['detail']['code'] == 'forbidden'
    assert TEST_TOKEN not in r_wrong.text
    assert 'wrong-token' not in r_wrong.text

    r_wrong_bearer = client.post(
        '/api/agent/v1/timetable/apply',
        headers={'Authorization': 'Bearer wrong-token'},
        json=payload,
    )
    assert r_wrong_bearer.status_code == 403

    r_ok_header = client.post(
        '/api/agent/v1/timetable/apply',
        headers={TOKEN_HEADER: TEST_TOKEN},
        json=payload,
    )
    assert r_ok_header.status_code == 200

    r_ok_bearer = client.post(
        '/api/agent/v1/timetable/apply',
        headers={'Authorization': f'Bearer {TEST_TOKEN}'},
        json=payload,
    )
    assert r_ok_bearer.status_code == 200


def test_auth_token_file_auto_generation_and_env_precedence(env, monkeypatch):
    client = env['client']
    root = env['root']
    monkeypatch.delenv(TOKEN_ENV_VAR, raising=False)

    token_file = root / '.cache' / 'agent-token'
    assert not token_file.exists()

    payload = {'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]}
    # 首次无 token 的非回环请求也会自动生成 token 文件，仍返回 401 且绝不回显 token
    r_missing = client.post('/api/agent/v1/timetable/apply', json=payload)
    assert r_missing.status_code == 401
    assert token_file.is_file()

    generated = token_file.read_text(encoding='utf-8').strip()
    assert len(generated) >= 32
    assert generated not in r_missing.text

    r_bad = client.post('/api/agent/v1/timetable/apply', headers={TOKEN_HEADER: 'not-it'}, json=payload)
    assert r_bad.status_code == 403
    assert generated not in r_bad.text

    r_ok = client.post('/api/agent/v1/timetable/apply', headers={TOKEN_HEADER: generated}, json=payload)
    assert r_ok.status_code == 200

    # 环境变量优先于文件
    monkeypatch.setenv(TOKEN_ENV_VAR, 'env-wins-token')
    assert client.post('/api/agent/v1/timetable/apply', headers={TOKEN_HEADER: generated}, json=payload).status_code == 403
    assert client.post('/api/agent/v1/timetable/apply', headers={TOKEN_HEADER: 'env-wins-token'}, json=payload).status_code == 200


def test_auth_loopback_exemption_and_proxy_guard(env, monkeypatch):
    from starlette.requests import Request

    def make_req(peer: str, host: str, xff: str | None = None) -> Request:
        headers = [(b'host', host.encode('latin-1'))]
        if xff is not None:
            headers.append((b'x-forwarded-for', xff.encode('latin-1')))
        scope = {
            'type': 'http',
            'method': 'POST',
            'path': '/api/agent/v1/timetable/apply',
            'headers': headers,
            'client': (peer, 54321),
        }
        return Request(scope)

    assert is_loopback_request(make_req('127.0.0.1', '127.0.0.1:8789')) is True
    assert is_loopback_request(make_req('127.0.0.1', 'localhost:8789')) is True
    assert is_loopback_request(make_req('::1', '[::1]:8789')) is True
    assert is_loopback_request(make_req('::ffff:127.0.0.1', '127.0.0.1:8789')) is True
    assert is_loopback_request(make_req('testclient', '127.0.0.1:8789')) is False
    assert is_loopback_request(make_req('192.168.1.20', '192.168.1.10:8789')) is False
    assert is_loopback_request(make_req('127.0.0.1', '192.168.1.10:8789')) is False
    assert is_loopback_request(make_req('127.0.0.1', 'my-pc.tail123.ts.net')) is False
    assert is_loopback_request(make_req('127.0.0.1', '127.0.0.1:8789', xff='100.64.0.9')) is False

    # 端到端验证：通过真实回环 client 调用免 token 成功
    srv = env['srv']
    with TestClient(srv.app, base_url='http://127.0.0.1:8789', client=('127.0.0.1', 50000)) as local_client:
        r_local = local_client.post(
            '/api/agent/v1/timetable/apply',
            json={'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
        )
        assert r_local.status_code == 200
        assert r_local.json()['dry_run'] is True

        # LAN 模式下 Host 为私网 IP，即使 peer 为 127.0.0.1（反代）仍需 token
        monkeypatch.setenv('STUDY_INBOX_LAN', '1')
        r_lan_no_tok = local_client.post(
            '/api/agent/v1/timetable/apply',
            headers={'Host': '192.168.1.10:8789'},
            json={'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
        )
        assert r_lan_no_tok.status_code == 401
        r_lan_ok = local_client.post(
            '/api/agent/v1/timetable/apply',
            headers={'Host': '192.168.1.10:8789', TOKEN_HEADER: TEST_TOKEN},
            json={'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
        )
        assert r_lan_ok.status_code == 200


def test_request_validation_and_origin_protection(env):
    client = env['client']
    headers = env['headers']

    # 恶意浏览器 Origin 仍被拦截
    r_evil = client.post(
        '/api/agent/v1/timetable/apply',
        headers={**headers, 'Origin': 'https://evil.example'},
        json={'dry_run': True, 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
    )
    assert r_evil.status_code == 403

    # 非法 JSON
    r_bad_json = client.post(
        '/api/agent/v1/timetable/apply',
        headers={**headers, 'Content-Type': 'application/json'},
        content='{broken',
    )
    assert r_bad_json.status_code == 422
    assert r_bad_json.json()['detail']['code'] == 'invalid_request'

    # 空操作数组
    r_empty = client.post('/api/agent/v1/timetable/apply', headers=headers, json={'operations': []})
    assert r_empty.status_code == 422
    assert r_empty.json()['detail']['code'] == 'empty_operations'

    # 非布尔 dry_run
    r_str_dry = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={'dry_run': 'false', 'operations': [{'op': 'add', 'entry': SAMPLE_MANUAL}]},
    )
    assert r_str_dry.status_code == 422
    assert r_str_dry.json()['detail']['code'] == 'invalid_request'

    # 未知操作名
    r_op = client.post('/api/agent/v1/timetable/apply', headers=headers, json={'operations': [{'op': 'truncate'}]})
    assert r_op.status_code == 422
    assert r_op.json()['detail']['code'] == 'unknown_op'
    assert r_op.json()['detail']['index'] == 0

    # 拼写错误字段（如 week 代替 weeks）明确报 unknown_fields
    r_typo = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={'operations': [{'op': 'add', 'entry': {'day': 1, 'start': 1, 'name': '高数', 'week': '1-16周'}}]},
    )
    assert r_typo.status_code == 422
    assert r_typo.json()['detail']['code'] == 'unknown_fields'
    assert 'week' in r_typo.json()['detail']['unknown_fields']

    # update 空 fields
    st = env['store']
    saved = st.add_timetable_entry(SAMPLE_MANUAL)
    r_empty_fields = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={'operations': [{'op': 'update', 'id': saved['id'], 'fields': {}}]},
    )
    assert r_empty_fields.status_code == 422
    assert r_empty_fields.json()['detail']['code'] == 'empty_fields'
