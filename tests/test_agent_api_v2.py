"""Agent 全量接口（/api/agent/v2）、revision 持久化、学期设置与 CLI 测试套件。"""

from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from core.store import DEFAULT_TERM_DURATION, DEFAULT_TERM_TIMES, Store
from server.agent_api import TOKEN_ENV_VAR, TOKEN_HEADER

ROOT = Path(__file__).resolve().parent.parent
CLI_SCRIPT = ROOT / 'scripts' / 'study-inbox-agent.py'
TEST_TOKEN = 'test-v2-secret-token-987654321'

SAMPLE_JW_TT = {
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

SAMPLE_SYNC_TASK = {
    'source': 'chaoxing',
    'native_id': 'hw-101',
    'type': 'homework',
    'title': '第三章作业',
    'course': '高等数学',
    'due_at': '2026-12-25T23:59:00',
    'status': 'todo',
    'url': 'https://mooc1.chaoxing.com/work/101',
    'url_kind': 'detail',
    'source_state': 'ok',
}

SAMPLE_ONLINE_COURSE = {
    'course_id': 'cx-math-1',
    'name': '高等数学',
    'open_url': 'https://mooc1.chaoxing.com/course/1',
    'chapters': [
        {
            'no': 1,
            'title': '第一章',
            'items': [
                {'kind': 'video', 'title': '1.1 极限', 'status': 'todo', 'url': 'https://mooc1.chaoxing.com/v/1'},
            ],
        }
    ],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / 'agent_v2.sqlite3'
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
            'db_path': db_path,
            'root': tmp_path,
            'srv': srv,
            'headers': {TOKEN_HEADER: TEST_TOKEN},
        }


def test_v2_manifest_and_read_endpoints_never_leak_secrets(env):
    client = env['client']
    st = env['store']
    root = env['root']
    headers = env['headers']

    # 造隔离测试数据
    st.upsert(SAMPLE_SYNC_TASK)
    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    st.replace_scores('jw', [{'course': '高等数学', 'score': '92', 'credit': '5.0', 'gpa': '4.2'}])
    st.replace_online_courses('chaoxing', [SAMPLE_ONLINE_COURSE])
    st.set_calendar({'start': '2026-09-07', 'end': '2027-01-10', 'weeks': 18})

    # manifest 自描述且不泄露 token，不自动创建 token 文件；非回环无 token 读返回 401
    assert client.get('/api/agent/v2/manifest').status_code == 401
    assert client.get('/api/agent/v2/grades').status_code == 401
    r_man = client.get('/api/agent/v2/manifest', headers=headers)
    assert r_man.status_code == 200
    assert r_man.headers.get('cache-control') == 'no-store'
    assert TEST_TOKEN not in r_man.text
    assert not (root / '.cache' / 'agent-token').exists()
    man = r_man.json()
    assert man['version'] == 'v2'
    assert man['base_path'] == '/api/agent/v2'
    assert man['revision']['persistent'] is True
    assert man['defaults']['dry_run'] is True
    op_names = {op['op'] for op in man['operations']}
    for expected_op in (
        'timetable.add', 'timetable.update', 'timetable.delete', 'timetable.upsert',
        'timetable.update_course', 'timetable.delete_course', 'timetable.replace_with_manual',
        'timetable.import_text', 'timetable.clear',
        'task.add', 'task.update', 'task.upsert', 'task.delete', 'task.ignore', 'task.unignore',
        'ignore.add', 'ignore.remove', 'deleted.add_course', 'deleted.remove',
        'settings.update_term', 'settings.use_calendar',
        'schedule.add', 'schedule.update', 'schedule.delete',
    ):
        assert expected_op in op_names

    schemas = {op['op']: op['schema'] for op in man['operations']}
    for op in ('ignore.add', 'ignore.remove'):
        assert schemas[op]['kind?'].split('|') == ['task', 'course', 'timetable', 'score']
    assert man['endpoints']['ignore']['query']['kind'].endswith('task|course|timetable|score')
    for key, route, status in (
        ('innovation_credits', '/innovation-credits', 200),
        ('schedule_ics', '/schedule.ics', 200),
    ):
        endpoint = man['endpoints'][key]
        assert endpoint['path'] == man['base_path'] + route
        assert endpoint['method'] == 'GET'
        assert endpoint['writable'] is False
        assert client.get(endpoint['path'], headers=headers).status_code == status
        r_post = client.post(endpoint['path'], headers=headers, json={})
        assert r_post.status_code == 405

    # state
    r_state = client.get('/api/agent/v2/state', headers=headers)
    assert r_state.status_code == 200
    state = r_state.json()
    assert state['revision'] == st.version
    assert state['counts']['tasks'] == 1
    assert state['counts']['timetable'] == 1
    assert state['counts']['courses'] == 1
    assert state['counts']['online_courses'] == 1
    assert state['counts']['grades'] == 1
    assert state['counts']['schedule'] == 0
    assert state['schedule_count'] == 0
    assert state['calendar']['start'] == '2026-09-07'
    assert state['term']['configured'] is False

    # timetable & courses
    assert client.get('/api/agent/v2/timetable', headers=headers).json()['count'] == 1
    assert client.get('/api/agent/v2/courses', headers=headers).json()['count'] == 1

    # tasks + filters
    r_tasks = client.get('/api/agent/v2/tasks', headers=headers, params={'type': 'homework', 'source': 'chaoxing', 'status': 'todo', 'course': '高等数学'})
    assert r_tasks.status_code == 200
    t_body = r_tasks.json()
    assert t_body['revision'] == st.version
    assert t_body['count'] == 1
    assert t_body['tasks'][0]['id'] == 'chaoxing:hw-101'
    assert t_body['tasks'][0]['ignored'] is False

    # settings
    r_set = client.get('/api/agent/v2/settings', headers=headers)
    assert r_set.status_code == 200
    assert r_set.json()['calendar']['weeks'] == 18
    assert r_set.json()['term']['times'] == list(DEFAULT_TERM_TIMES)

    # online-courses / grades / adapters 只读端点
    r_oc = client.get('/api/agent/v2/online-courses', headers=headers)
    assert r_oc.status_code == 200
    assert r_oc.json()['count'] == 1

    r_gr = client.get('/api/agent/v2/grades', headers=headers)
    assert r_gr.status_code == 200
    assert r_gr.json()['count'] == 1
    assert r_gr.json()['grades'][0]['score'] == '92'

    r_ad = client.get('/api/agent/v2/adapters', headers=headers)
    assert r_ad.status_code == 200
    ad_body = r_ad.json()
    assert ad_body['count'] == 5
    for item in ad_body['adapters']:
        assert set(item.keys()) == {'platform', 'label', 'logged_in', 'sync'}
        assert isinstance(item['logged_in'], bool)
    assert 'cookies' not in r_ad.text
    assert TEST_TOKEN not in r_ad.text

    # POST /tasks/parse 纯解析不落库（非回环同样需要鉴权）
    ver_before_parse = st.version
    assert client.post('/api/agent/v2/tasks/parse', json={'text': '《离散数学》作业'}).status_code == 401
    r_parse = client.post('/api/agent/v2/tasks/parse', headers=headers, json={'text': '《离散数学》作业：完成第五章习题，2026-12-28 20:00 前提交'})
    assert r_parse.status_code == 200
    draft = r_parse.json()['draft']
    assert draft['type'] == 'homework'
    assert draft['course'] == '离散数学'
    assert draft['due_at'] == '2026-12-28T20:00:00'
    assert st.version == ver_before_parse


def test_tasks_full_crud_ignore_upsert_and_sync_overwrite_risk(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.upsert(SAMPLE_SYNC_TASK)

    # 1) task.add：支持全部可写字段；due_at 与 due_date_hint 互斥
    r_conflict_due = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': True,
            'operations': [{
                'op': 'task.add',
                'entry': {
                    'title': '互斥校验',
                    'type': 'homework',
                    'due_at': '2026-12-20T12:00:00',
                    'due_date_hint': '2026-12-20',
                },
            }],
        },
    )
    assert r_conflict_due.status_code == 422
    assert r_conflict_due.json()['detail']['code'] == 'validation_error'

    r_add = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': st.version,
            'operations': [{
                'op': 'task.add',
                'client_ref': 't-add-1',
                'entry': {
                    'title': '实验报告二',
                    'type': 'homework',
                    'course': '数据结构',
                    'start_at': '2026-12-18T08:00:00',
                    'due_at': '2026-12-24T23:59:00',
                    'status': 'todo',
                    'url': 'https://example.edu.cn/lab/2',
                    'url_kind': 'detail',
                },
            }],
        },
    )
    assert r_add.status_code == 200
    d_add = r_add.json()
    assert d_add['applied'] is True
    assert d_add['backup_path']
    manual_id = d_add['results'][0]['id']
    assert d_add['results'][0]['after']['source'] == 'manual'
    assert d_add['results'][0]['after']['confirmed_at'] is None

    # 2) task.update：改全部可写字段（切换 due_date_hint 自动清 due_at；status=done 自动填 confirmed_at）
    r_upd = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': d_add['revision'],
            'operations': [{
                'op': 'task.update',
                'id': manual_id,
                'fields': {
                    'title': '实验报告二（修订）',
                    'type': 'exam',
                    'course': '数据结构A',
                    'start_at': '2026-12-19T09:00:00',
                    'due_date_hint': '2026-12-26',
                    'status': 'done',
                    'url': 'https://example.edu.cn/lab/2-v2',
                    'url_kind': 'notice',
                },
            }],
        },
    )
    assert r_upd.status_code == 200
    after_upd = r_upd.json()['results'][0]['after']
    assert r_upd.json()['results'][0]['sync_overwrite_risk'] is False
    assert after_upd['title'] == '实验报告二（修订）'
    assert after_upd['type'] == 'exam'
    assert after_upd['course'] == '数据结构A'
    assert after_upd['due_at'] is None
    assert after_upd['due_date_hint'] == '2026-12-26'
    assert after_upd['status'] == 'done'
    assert after_upd['confirmed_at'] is not None
    assert after_upd['url'] == 'https://example.edu.cn/lab/2-v2'
    assert after_upd['url_kind'] == 'notice'

    # 切回 status=todo 清空 confirmed_at，且写 due_at 自动清 due_date_hint
    r_upd2 = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'task.update',
                'id': manual_id,
                'fields': {'status': 'todo', 'due_at': '2026-12-27T18:00:00'},
            }],
        },
    )
    assert r_upd2.status_code == 200
    after_upd2 = r_upd2.json()['results'][0]['after']
    assert after_upd2['confirmed_at'] is None
    assert after_upd2['due_at'] == '2026-12-27T18:00:00'
    assert after_upd2['due_date_hint'] is None

    # 禁止改 id / source / native_id
    for forbidden_field in ('id', 'source', 'native_id'):
        r_bad = client.post(
            '/api/agent/v2/apply',
            headers=headers,
            json={'dry_run': True, 'operations': [{'op': 'task.update', 'id': manual_id, 'fields': {forbidden_field: 'x'}}]},
        )
        assert r_bad.status_code == 422
        assert r_bad.json()['detail']['code'] == 'unknown_fields'

    # 3) 非 manual 同步任务也允许修改，但标记 sync_overwrite_risk=True
    r_sync_edit = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'task.update',
                'id': 'chaoxing:hw-101',
                'fields': {'title': '第三章作业（手改）', 'status': 'done'},
            }],
        },
    )
    assert r_sync_edit.status_code == 200
    sync_res = r_sync_edit.json()['results'][0]
    assert sync_res['sync_overwrite_risk'] is True
    assert 'sync_overwrite_note' in sync_res
    assert sync_res['after']['title'] == '第三章作业（手改）'
    assert sync_res['after']['status'] == 'done'
    assert sync_res['after']['confirmed_at'] is not None

    # 4) task.ignore / task.unignore + include_ignored 过滤
    r_ig = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'task.ignore', 'id': manual_id}]},
    )
    assert r_ig.status_code == 200
    visible_ids = [t['id'] for t in client.get('/api/agent/v2/tasks', headers=headers).json()['tasks']]
    assert manual_id not in visible_ids
    all_tasks = client.get('/api/agent/v2/tasks', headers=headers, params={'include_ignored': 'true'}).json()['tasks']
    assert any(t['id'] == manual_id and t['ignored'] is True for t in all_tasks)

    r_unig = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'task.unignore', 'id': manual_id}]},
    )
    assert r_unig.status_code == 200
    assert manual_id in [t['id'] for t in client.get('/api/agent/v2/tasks', headers=headers).json()['tasks']]

    # 5) task.upsert：match 0 -> 新增、1 -> 更新、>1 -> 422 ambiguous_match
    r_up0 = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'task.upsert',
                'match': {'source': 'manual', 'type': 'notice', 'title': '讲座通知'},
                'entry': {'course': '通识课', 'due_date_hint': '2026-12-29'},
            }],
        },
    )
    assert r_up0.status_code == 200
    assert r_up0.json()['results'][0]['status'] == 'added'
    up_id = r_up0.json()['results'][0]['id']

    r_up1 = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'task.upsert',
                'match': {'source': 'manual', 'type': 'notice', 'title': '讲座通知'},
                'entry': {'status': 'done'},
            }],
        },
    )
    assert r_up1.status_code == 200
    assert r_up1.json()['results'][0]['status'] == 'updated'
    assert r_up1.json()['results'][0]['id'] == up_id

    # 制造多条匹配 -> ambiguous_match
    st.upsert({'source': 'manual', 'type': 'notice', 'title': '讲座通知2', 'course': '通识课', 'status': 'todo', 'url_kind': 'none', 'source_state': 'manual'})
    r_amb = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': True,
            'operations': [{
                'op': 'task.upsert',
                'match': {'source': 'manual', 'course': '通识课'},
                'entry': {'status': 'done'},
            }],
        },
    )
    assert r_amb.status_code == 422
    assert r_amb.json()['detail']['code'] == 'ambiguous_match'
    assert r_amb.json()['detail']['matched_count'] == 2

    # 6) task.delete 彻底删除并写入 deleted 表
    r_del = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'task.delete', 'id': manual_id}]},
    )
    assert r_del.status_code == 200
    assert r_del.json()['results'][0]['permanently_deleted'] is True
    assert ('task', manual_id) in st.deleted()


def test_timetable_v2_replace_with_manual_import_text_clear_and_ignore_restore(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    jw_id = st.list_timetable()[0]['id']

    # 1) timetable.replace_with_manual：一步删除 jw 行 + 写 ignored 指纹 + 新增 manual 行
    r_rep = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'timetable.replace_with_manual',
                'id': jw_id,
                'fields': {'room': 'B999', 'teacher': '新老师'},
            }],
        },
    )
    assert r_rep.status_code == 200
    rep_res = r_rep.json()['results'][0]
    assert rep_res['status'] == 'replaced'
    assert rep_res['replaced_id'] == jw_id
    assert rep_res['ignored_recorded'] is True
    assert rep_res['after']['source'] == 'manual'
    assert rep_res['after']['room'] == 'B999'
    new_manual_id = rep_res['id']
    tt_fp = rep_res['ignored_ref']
    assert tt_fp

    # 再次教务同步：原 jw 行被指纹屏蔽不会复活，manual 行保留
    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    rows_after_sync = st.list_timetable()
    assert len(rows_after_sync) == 1
    assert rows_after_sync[0]['id'] == new_manual_id

    # 对已是 manual 的行调 replace_with_manual 应报错 422
    r_rep_manual = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': True, 'operations': [{'op': 'timetable.replace_with_manual', 'id': new_manual_id}]},
    )
    assert r_rep_manual.status_code == 422
    assert r_rep_manual.json()['detail']['code'] == 'validation_error'

    # 2) GET /ignore 可见 timetable 指纹，并用 ignore.remove 恢复它
    ig_data = client.get('/api/agent/v2/ignore', headers=headers, params={'kind': 'timetable'}).json()
    assert ig_data['ignored_count'] == 1
    assert ig_data['ignored'][0]['ref'] == tt_fp

    r_restore_fp = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'ignore.remove', 'kind': 'timetable', 'ref': tt_fp}]},
    )
    assert r_restore_fp.status_code == 200
    assert st.list_timetable_ignored() == []
    # 恢复指纹后再同步 jw -> 原排课可重新出现
    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    assert len(st.list_timetable()) == 2

    # 3) timetable.import_text（append_manual + replace_import）
    r_imp = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'timetable.import_text',
                'text': '周一 计算机网络 (5-6节)1-16周/场地:2-S101/教师:周老师',
                'mode': 'append_manual',
            }],
        },
    )
    assert r_imp.status_code == 200
    assert r_imp.json()['results'][0]['added_count'] == 1
    assert any(r['name'] == '计算机网络' and r['source'] == 'manual' for r in st.list_timetable())

    # replace_import 保留已有教务课程及其代码/学分/备注，不产生重复行
    jw_row = next(r for r in st.list_timetable() if r['source'] == 'jw')
    r_note = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{'op': 'timetable.update', 'id': jw_row['id'], 'fields': {'note': '带讲义'}}],
        },
    )
    assert r_note.status_code == 200
    overlap_text = (
        '周二 线性代数 (3-4节)1-16周(双)/场地:A302/教师:林老师\n'
        '周五 大学物理 (1-2节)1-16周/场地:B205/教师:周老师'
    )
    r_rep_dry = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': True, 'operations': [{'op': 'timetable.import_text', 'text': overlap_text, 'mode': 'replace_import'}]},
    )
    assert r_rep_dry.status_code == 200
    assert r_rep_dry.json()['results'][0]['deleted_count'] == 0
    assert r_rep_dry.json()['results'][0]['added_count'] == 1

    r_rep = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'timetable.import_text', 'text': overlap_text, 'mode': 'replace_import'}]},
    )
    assert r_rep.status_code == 200
    assert r_rep.json()['results'][0]['deleted_count'] == 0
    assert r_rep.json()['results'][0]['added_count'] == 1
    jw_after = [r for r in st.list_timetable() if r['name'] == '线性代数' and r['source'] != 'manual']
    assert len(jw_after) == 1
    assert jw_after[0]['source'] == 'jw' and jw_after[0]['kch'] == '00123'
    assert jw_after[0]['credit'] == '2.0' and jw_after[0]['note'] == '带讲义'

    # 再次 replace_import 仅含 C：只替换 import 行 B，教务课程 A 与备注仍在
    r_rep2 = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'timetable.import_text',
                'text': '周四 离散数学 (6-7节)1-16周/场地:C101/教师:赵老师',
                'mode': 'replace_import',
            }],
        },
    )
    assert r_rep2.status_code == 200
    assert r_rep2.json()['results'][0]['deleted_count'] == 1
    names_by_source = {(r['source'], r['name']): r for r in st.list_timetable()}
    assert ('jw', '线性代数') in names_by_source
    assert names_by_source[('jw', '线性代数')]['note'] == '带讲义'
    assert ('import', '离散数学') in names_by_source
    assert ('import', '大学物理') not in names_by_source

    # 重同步教务 A，备注仍在且离散数学保留
    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    names_after_sync = {(r['source'], r['name']): r for r in st.list_timetable()}
    assert names_after_sync[('jw', '线性代数')]['note'] == '带讲义'
    assert ('import', '离散数学') in names_after_sync

    # 4) timetable.clear 缺少 confirm: true -> 422 confirmation_required
    r_clr_no = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'timetable.clear'}]},
    )
    assert r_clr_no.status_code == 422
    assert r_clr_no.json()['detail']['code'] == 'confirmation_required'

    # 带 confirm: true -> 清空 timetable 与 timetable ignored
    r_clr_ok = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'timetable.clear', 'confirm': True}]},
    )
    assert r_clr_ok.status_code == 200
    assert st.list_timetable() == []
    assert st.list_timetable_ignored() == []


def test_ignore_and_deleted_course_operations(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.upsert(SAMPLE_SYNC_TASK)
    st.replace_online_courses('chaoxing', [SAMPLE_ONLINE_COURSE])

    # ignore.add 按课程忽略 -> 任务和网课都隐藏
    r_ig_c = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'ignore.add', 'source': 'chaoxing', 'course': '高等数学'}]},
    )
    assert r_ig_c.status_code == 200
    assert client.get('/api/agent/v2/tasks', headers=headers).json()['count'] == 0
    assert client.get('/api/agent/v2/online-courses', headers=headers).json()['count'] == 0

    # deleted.add_course 缺少 confirm: true -> 422
    r_dc_no = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'deleted.add_course', 'source': 'chaoxing', 'course': '高等数学'}]},
    )
    assert r_dc_no.status_code == 422
    assert r_dc_no.json()['detail']['code'] == 'confirmation_required'

    # deleted.add_course 带 confirm: true -> 删 tasks + online_courses + 清 ignored + 写 deleted
    r_dc = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{'op': 'deleted.add_course', 'source': 'chaoxing', 'course': '高等数学', 'confirm': True}],
        },
    )
    assert r_dc.status_code == 200
    dc_res = r_dc.json()['results'][0]
    assert dc_res['tasks_deleted'] == 1
    assert dc_res['online_courses_deleted'] == 1
    ig_view = client.get('/api/agent/v2/ignore', headers=headers).json()
    assert ig_view['ignored_count'] == 0
    assert ig_view['deleted_count'] == 1
    assert ig_view['deleted'][0]['kind'] == 'course'
    assert ig_view['deleted'][0]['ref'] == 'chaoxing|高等数学'

    # 永久屏蔽期间重新同步不入库
    assert st.upsert(SAMPLE_SYNC_TASK) is None

    # deleted.remove 解封 -> 重新同步可再次入库
    r_unblock = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'deleted.remove', 'source': 'chaoxing', 'course': '高等数学'}]},
    )
    assert r_unblock.status_code == 200
    assert r_unblock.json()['results'][0]['status'] == 'restored'
    assert st.deleted() == set()
    assert st.upsert(SAMPLE_SYNC_TASK) is not None


def test_term_settings_http_and_v2_validation_and_calendar_isolation(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.set_calendar({'start': '2026-09-07', 'end': '2027-01-10', 'weeks': 18})

    # 默认未配置
    r0 = client.get('/api/term', headers=headers)
    assert r0.status_code == 200
    t0 = r0.json()
    assert t0['configured'] is False
    assert t0['manual'] is False
    assert t0['times'] == list(DEFAULT_TERM_TIMES)
    assert t0['duration'] == DEFAULT_TERM_DURATION
    assert t0['calendar']['start'] == '2026-09-07'

    # 非法用例 -> 422
    bad_payloads = [
        # 非周一（2026-09-08 是周二）
        {'manual': True, 'start': '2026-09-08', 'weeks': 18},
        # weeks 越界
        {'manual': True, 'start': '2026-09-07', 'weeks': 0},
        {'manual': True, 'start': '2026-09-07', 'weeks': 54},
        {'manual': True, 'start': '2026-09-07', 'weeks': True},
        # duration 越界
        {'manual': True, 'start': '2026-09-07', 'duration': 0},
        {'manual': True, 'start': '2026-09-07', 'duration': 181},
        # times 长度不是 12
        {'manual': True, 'start': '2026-09-07', 'times': ['08:00'] * 11},
        # times 有重叠（08:00 + 45 > 08:40）
        {'manual': True, 'start': '2026-09-07', 'duration': 45, 'times': ['08:00', '08:40', *DEFAULT_TERM_TIMES[2:]]},
        # 最后一节超过 1440 分钟（23:30 + 45 = 1455 > 1440）
        {'manual': True, 'start': '2026-09-07', 'duration': 45, 'times': [*DEFAULT_TERM_TIMES[:11], '23:30']},
    ]
    for bad in bad_payloads:
        assert client.put('/api/term', headers=headers, json=bad).status_code == 422
        assert client.post(
            '/api/agent/v2/apply',
            headers=headers,
            json={'dry_run': True, 'operations': [{'op': 'settings.update_term', 'term': bad}]},
        ).status_code == 422

    # 边界合法：最后一节 23:15 + 45 = 1440
    custom_times = [*DEFAULT_TERM_TIMES[:11], '23:15']
    rev_sse_before = client.get('/api/revision', headers=headers).json()['rev']
    r_put = client.put('/api/term', headers=headers, json={'manual': True, 'start': '2026-09-14', 'weeks': 20, 'times': custom_times, 'duration': 45})
    assert r_put.status_code == 200
    saved = r_put.json()
    assert saved['configured'] is True
    assert saved['manual'] is True
    assert saved['start'] == '2026-09-14'
    assert saved['weeks'] == 20
    assert saved['times'] == custom_times
    assert client.get('/api/revision', headers=headers).json()['rev'] == rev_sse_before + 1
    # 不得覆盖 jw 同步校历
    assert st.get_calendar()['start'] == '2026-09-07'
    assert st.get_calendar()['weeks'] == 18

    # v2 settings.use_calendar：manual=false，保留 times 与 duration
    r_cal = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={'dry_run': False, 'operations': [{'op': 'settings.use_calendar'}]},
    )
    assert r_cal.status_code == 200
    s_view = client.get('/api/agent/v2/settings', headers=headers).json()
    assert s_view['term']['manual'] is False
    assert s_view['term']['times'] == custom_times
    assert s_view['term']['duration'] == 45
    assert s_view['calendar']['start'] == '2026-09-07'


def test_revision_persistence_across_store_reopen_and_409(env, monkeypatch):
    client = env['client']
    st = env['store']
    db_path = env['db_path']
    srv = env['srv']
    headers = env['headers']

    assert st.version == 0
    r1 = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': 0,
            'operations': [{'op': 'task.add', 'entry': {'title': '持久化测试', 'type': 'homework'}}],
        },
    )
    assert r1.status_code == 200
    rev1 = r1.json()['revision']
    assert rev1 == 1

    # 模拟 worker 重启：用同一 sqlite 文件重新实例化 Store
    reopened = Store(db_path)
    assert reopened.version == rev1
    monkeypatch.setattr(srv, 'store', reopened)

    # 重启后使用过期 expected_revision=0 -> 409 且带当前持久化 revision
    r_conflict = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': 0,
            'operations': [{'op': 'task.add', 'entry': {'title': '冲突测试', 'type': 'homework'}}],
        },
    )
    assert r_conflict.status_code == 409
    detail = r_conflict.json()['detail']
    assert detail['code'] == 'revision_conflict'
    assert detail['current_revision'] == rev1
    assert detail['revision'] == rev1

    # v1 接口也共用同一持久化 revision
    r_v1_conflict = client.post(
        '/api/agent/v1/timetable/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': 0,
            'operations': [{'op': 'add', 'entry': {'day': 1, 'start': 1, 'name': '离散数学', 'weeks': '1-16周'}}],
        },
    )
    assert r_v1_conflict.status_code == 409
    assert r_v1_conflict.json()['detail']['current_revision'] == rev1

    # 使用最新 revision=1 提交成功 -> 递增到 2 并再次持久化
    r_ok = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': rev1,
            'operations': [{'op': 'settings.update_term', 'term': {'manual': True, 'start': '2026-09-07', 'weeks': 16}}],
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()['revision'] == 2
    assert Store(db_path).version == 2


def test_atomic_rollback_503_auth_and_readonly_boundaries(env, monkeypatch):
    client = env['client']
    st = env['store']
    srv = env['srv']
    root = env['root']
    headers = env['headers']

    ver0 = st.version
    sse0 = client.get('/api/revision', headers=headers).json()['rev']

    # 1) 跨资源整批原子回滚：前两条合法，第三条 not_found -> 全部回滚
    r_fail = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'expected_revision': ver0,
            'operations': [
                {'op': 'task.add', 'entry': {'title': '会被回滚的任务', 'type': 'homework'}},
                {'op': 'settings.update_term', 'term': {'manual': True, 'start': '2026-09-07', 'weeks': 18}},
                {'op': 'timetable.update', 'id': 99999, 'fields': {'room': '不存在'}},
            ],
        },
    )
    assert r_fail.status_code == 422
    assert r_fail.json()['detail']['code'] == 'not_found'
    assert r_fail.json()['detail']['index'] == 2
    assert st.list() == []
    assert st.get_term_settings()['configured'] is False
    assert st.version == ver0
    assert client.get('/api/revision', headers=headers).json()['rev'] == sse0
    assert not (root / '.cache' / 'tmp' / 'agent-backups').exists()

    # 2) 鉴权：非回环缺 token -> 401，错 token -> 403，Header/Bearer -> 200，回环免 token -> 200
    payload = {'dry_run': True, 'operations': [{'op': 'task.add', 'entry': {'title': '鉴权测试', 'type': 'notice'}}]}
    assert client.post('/api/agent/v2/apply', json=payload).status_code == 401
    assert client.post('/api/agent/v2/apply', headers={TOKEN_HEADER: 'bad'}, json=payload).status_code == 403
    assert client.post('/api/agent/v2/apply', headers={'Authorization': 'Bearer bad'}, json=payload).status_code == 403
    assert client.post('/api/agent/v2/apply', headers={TOKEN_HEADER: TEST_TOKEN}, json=payload).status_code == 200
    assert client.post('/api/agent/v2/apply', headers={'Authorization': f'Bearer {TEST_TOKEN}'}, json=payload).status_code == 200

    with TestClient(srv.app, base_url='http://127.0.0.1:8789', client=('127.0.0.1', 51234)) as local_client:
        assert local_client.post('/api/agent/v2/apply', json=payload).status_code == 200

    # 3) 只读资源无写操作
    for ro_op in ('grades.update', 'grades.add', 'innovation_credits.update', 'online_courses.update', 'adapters.login', 'sync.run'):
        r_ro = client.post('/api/agent/v2/apply', headers=headers, json={'dry_run': True, 'operations': [{'op': ro_op}]})
        assert r_ro.status_code == 422
        assert r_ro.json()['detail']['code'] == 'unknown_op'
    for ro_path in ('/api/agent/v2/grades', '/api/agent/v2/online-courses', '/api/agent/v2/adapters'):
        assert client.post(ro_path, headers=headers, json={}).status_code == 405

    # 4) sqlite3.Error -> 503 db_error
    def boom(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(st, 'apply_v2_operations', boom)
    r_503 = client.post('/api/agent/v2/apply', headers=headers, json=payload)
    assert r_503.status_code == 503
    assert r_503.json()['detail']['code'] == 'db_error'


def test_v2_score_ignore_round_trip_and_write_protection(env):
    client, st = env['client'], env['store']
    st.replace_scores('jw', [
        {'course': '示例课程', 'score': '92'},
        {'course': '另一门课', 'score': '80'},
    ])
    st.replace_scores('yuketang', [{'course': '网课', 'score': '80'}])
    original = st.list_scores()
    revision = st.version
    path = '/api/agent/v2/apply'
    add = {'op': 'ignore.add', 'kind': 'score', 'source': 'jw', 'course': ' 示例课程 '}
    payload = {'dry_run': False, 'operations': [add]}
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, headers={TOKEN_HEADER: 'bad'}, json=payload).status_code == 403
    assert client.post(path, headers={**env['headers'], 'Origin': 'https://example.invalid'},
                       json=payload).status_code == 403
    preview = client.post(path, headers=env['headers'], json={'operations': [add]})
    assert preview.status_code == 200
    assert preview.json()['results'][0]['ref'] == 'jw|示例课程'
    assert st.ignored() == set()
    assert st.version == revision

    result = client.post(path, headers=env['headers'], json=payload)
    assert result.status_code == 200
    assert result.json()['revision'] == revision + 1
    assert result.json()['summary']['affected_resources'] == ['ignore']
    ignored = client.get('/api/agent/v2/ignore?kind=score', headers=env['headers']).json()
    assert ignored['ignored_count'] == 1
    assert ignored['deleted_count'] == 0
    row, = ignored['ignored']
    assert row == {'kind': 'score', 'ref': 'jw|示例课程', 'created_at': row['created_at']}
    assert row['created_at']
    assert client.get('/api/agent/v2/ignore?kind=course', headers=env['headers']).json()['ignored'] == []

    grades_path = '/api/agent/v2/grades'
    grades = client.get(grades_path, headers=env['headers']).json()
    assert grades['count'] == 2
    assert {r['course']: r['ignored'] for r in grades['grades']} == {'示例课程': True, '另一门课': False}
    filtered = client.get(grades_path, headers=env['headers'], params={'include_ignored': '0'}).json()
    assert filtered['count'] == 1
    assert filtered['grades'][0]['course'] == '另一门课'
    assert client.get('/api/grades?include_ignored=1', headers=env['headers']).json() == grades['grades']

    remove = {'op': 'ignore.remove', 'kind': 'score', 'ref': 'jw|示例课程'}
    assert client.post(path, headers=env['headers'],
                       json={'dry_run': False, 'operations': [remove]}).status_code == 200
    assert client.get('/api/agent/v2/ignore?kind=score', headers=env['headers']).json()['ignored'] == []
    assert all(row['ignored'] is False for row in client.get(grades_path, headers=env['headers']).json()['grades'])
    assert st.list_scores() == original


@pytest.mark.parametrize('op', ['ignore.add', 'ignore.remove'])
def test_v2_score_ignore_rejects_invalid_refs(env, op):
    for target in ({'source': 'yuketang', 'course': '示例课程'},
                   {'source': 'jw ', 'course': '示例课程'},
                   {'ref': 'yuketang|示例课程'}, {'ref': 'jw| '},
                   {'ref': 'jw|错\x00误'}):
        result = env['client'].post('/api/agent/v2/apply', headers=env['headers'], json={
            'dry_run': False, 'operations': [{'op': op, 'kind': 'score', **target}],
        })
        assert result.status_code == 422
        assert result.json()['detail']['code'] == 'validation_error'
    assert env['store'].ignored() == set()


def test_v2_innovation_credits_matches_pc_snapshot(env, monkeypatch):
    client, st, headers = env['client'], env['store'], env['headers']
    path = '/api/agent/v2/innovation-credits'
    monkeypatch.setattr(env['srv'], 'sync_state', {})
    assert client.get(path, headers=headers).json() == {
        'revision': st.version, 'source': 'jw', 'items': [], 'fetched_at': None, 'status': 'idle',
    }
    item = {'category': '示例类别', 'required': '2', 'earned': '1', 'returned': '0'}
    stamp = '2026-12-17T12:00:00'
    st.replace_innovation('jw', [item], complete=True, fetched_at=stamp)
    monkeypatch.setitem(env['srv'].sync_state, 'jw', {'state': 'needs_vpn'})
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert response.json() == {
        'revision': st.version, 'source': 'jw', 'items': [item], 'fetched_at': stamp, 'status': 'needs_vpn',
    }
    assert response.json() == {**client.get('/api/innovation-credits', headers=headers).json(), 'revision': st.version}


def test_v2_schedule_ics_matches_pc_export_and_errors(env, monkeypatch):
    client, st, headers = env['client'], env['store'], env['headers']
    path = '/api/agent/v2/schedule.ics'
    pc_path = '/api/export/schedule.ics'
    assert client.get(path, headers={'Host': 'example.invalid'}).status_code == 400
    response = client.get(path, headers=headers)
    assert response.status_code == 409
    assert response.json() == client.get(pc_path, headers=headers).json() == {'detail': '请先在学期设置里填写开学第一周周一'}

    st.set_term_settings({'manual': True, 'start': '2026-09-07', 'weeks': 16})
    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    st.create_schedule_event({'title': '示例日程', 'note': '带资料',
                              'start_at': '2026-09-09T08:30:00', 'end_at': '2026-09-09T09:15:00'})
    st.upsert({'id': 'fixed', 'source': 'jw', 'type': 'exam', 'title': '示例考试',
               'start_at': '2026-09-10T09:00:00'})
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.headers['content-type'] == 'text/calendar; charset=utf-8'
    assert response.headers['content-disposition'] == 'attachment; filename="study-inbox-schedule.ics"'
    assert response.headers['cache-control'] == 'no-store'
    assert response.text.startswith('BEGIN:VCALENDAR\r\n')
    assert response.text.endswith('END:VCALENDAR\r\n')
    for line in ('SUMMARY:线性代数', 'SUMMARY:示例日程', 'SUMMARY:示例考试', 'DESCRIPTION:带资料'):
        assert line in response.text.splitlines()
    assert [line for line in response.text.splitlines() if not line.startswith('DTSTAMP:')] == [
        line for line in client.get(pc_path, headers=headers).text.splitlines() if not line.startswith('DTSTAMP:')
    ]

    monkeypatch.setattr(st, 'get_term_with_calendar', lambda: {
        'manual': True, 'start': '2026-09-07', 'times': [], 'duration': 45,
    })
    response = client.get(path, headers=headers)
    assert response.status_code == 409
    assert response.json() == client.get(pc_path, headers=headers).json() == {
        'detail': '请先在学期设置里填写有效的上课时间和节次时长',
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def test_cli_help_and_isolated_server_dry_run_commit_and_error(tmp_path, monkeypatch):
    # 1) --help 中文输出
    help_proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), '--help'],
        capture_output=True, text=True, encoding='utf-8', timeout=15,
    )
    assert help_proc.returncode == 0
    assert 'Study Inbox Agent v2' in help_proc.stdout
    assert 'apply' in help_proc.stdout

    # 2) 启动完全隔离的临时 uvicorn 服务（独立临时 SQLite + 随机空闲端口）
    db_path = tmp_path / 'cli_e2e.sqlite3'
    st = Store(db_path)
    monkeypatch.setenv('STUDY_INBOX_DB', str(db_path))
    monkeypatch.setenv(TOKEN_ENV_VAR, TEST_TOKEN)
    monkeypatch.delenv('STUDY_INBOX_LAN', raising=False)
    from server import app as srv

    monkeypatch.setattr(srv, 'store', st)
    monkeypatch.setattr(srv, 'ROOT', tmp_path)
    monkeypatch.setattr(srv, 'DEMO_MODE', False)

    port = _free_port()
    config = uvicorn.Config(srv.app, host='127.0.0.1', port=port, log_level='error')
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        base = f'http://127.0.0.1:{port}'
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started

        # 读取 state
        p_state = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), '--base', base, '--json', 'state'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_state.returncode == 0, p_state.stderr
        state_json = json.loads(p_state.stdout)
        assert state_json['revision'] == 0

        # 准备 plan.json（故意写 dry_run: false 验证未加 --commit 仍强制 dry_run=true）
        plan_file = tmp_path / 'plan.json'
        plan_file.write_text(
            json.dumps({
                'dry_run': False,
                'expected_revision': 0,
                'operations': [
                    {'op': 'task.add', 'client_ref': 'cli-1', 'entry': {'title': 'CLI 测试作业', 'type': 'homework', 'course': '软件工程'}},
                    {'op': 'settings.update_term', 'term': {'manual': True, 'start': '2026-09-07', 'weeks': 18}},
                ],
            }, ensure_ascii=False),
            encoding='utf-8',
        )

        # 默认预演（无 --commit）
        p_dry = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), '--base', base, '--json', 'apply', str(plan_file)],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_dry.returncode == 0, p_dry.stderr
        dry_json = json.loads(p_dry.stdout)
        assert dry_json['dry_run'] is True
        assert dry_json['applied'] is False
        assert st.list() == []
        assert st.version == 0

        # 显式 --commit 正式落盘
        p_commit = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), '--base', base, '--json', 'apply', str(plan_file), '--commit'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_commit.returncode == 0, p_commit.stderr
        commit_json = json.loads(p_commit.stdout)
        assert commit_json['dry_run'] is False
        assert commit_json['applied'] is True
        assert commit_json['revision'] == 1
        assert len(st.list()) == 1

        # CLI 读取 tasks 确认落盘
        p_tasks = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), '--base', base, '--json', 'tasks'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_tasks.returncode == 0
        assert json.loads(p_tasks.stdout)['tasks'][0]['title'] == 'CLI 测试作业'

        # 再次用过期 expected_revision=0 -> 非零退出且不回显 token
        p_err = subprocess.run(
            [
                sys.executable, str(CLI_SCRIPT),
                '--base', base, '--token', TEST_TOKEN,
                'apply', str(plan_file), '--commit', '--expected-revision', '0',
            ],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_err.returncode != 0
        assert '409' in p_err.stderr
        assert 'revision_conflict' in p_err.stderr
        assert TEST_TOKEN not in p_err.stdout
        assert TEST_TOKEN not in p_err.stderr

        # 人类可读中文输出验证
        p_human = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), '--base', base, 'state'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        assert p_human.returncode == 0
        assert '当前 revision：1' in p_human.stdout
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_v2_timetable_crud_replace_import_and_task_upsert_by_id(env):
    client = env['client']
    st = env['store']
    headers = env['headers']

    st.replace_timetable([SAMPLE_JW_TT], source='jw')
    jw_id = st.list_timetable()[0]['id']

    # v2 timetable.update 非 manual 行标 sync_overwrite_risk=True
    r_upd = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {'op': 'timetable.update', 'id': jw_id, 'fields': {'room': 'C101'}},
                {'op': 'timetable.add', 'entry': {'day': 5, 'start': 1, 'end': 2, 'name': '离散数学', 'weeks': '1-16周'}},
                {'op': 'timetable.update_course', 'name': '离散数学', 'fields': {'credit': '3.0'}},
            ],
        },
    )
    assert r_upd.status_code == 200
    assert r_upd.json()['results'][0]['sync_overwrite_risk'] is True
    assert r_upd.json()['results'][2]['sync_overwrite_risk'] is False

    # timetable.import_text 使用 JSON + mode=replace_import，保留 manual 行
    imported = {'day': 3, 'start': 7, 'end': 8, 'name': '大学物理', 'weeks': '1-16周', 'room': '理A102'}
    st.replace_timetable([dict(imported, note='自带讲义')])
    r_imp_json = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [{
                'op': 'timetable.import_text',
                'text': json.dumps([imported]),
                'mode': 'replace_import',
            }],
        },
    )
    assert r_imp_json.status_code == 200
    assert r_imp_json.json()['results'][0]['added_count'] == 1
    names = {r['name']: r['source'] for r in st.list_timetable()}
    assert names['大学物理'] == 'import'
    assert r_imp_json.json()['results'][0]['after'][0]['note'] == '自带讲义'
    assert names['离散数学'] == 'manual'

    # task.upsert 按显式 id 新增与更新
    r_tid = client.post(
        '/api/agent/v2/apply',
        headers=headers,
        json={
            'dry_run': False,
            'operations': [
                {'op': 'task.upsert', 'id': 'manual:custom-1', 'entry': {'title': '自定义任务', 'type': 'homework'}},
                {'op': 'task.upsert', 'id': 'manual:custom-1', 'entry': {'status': 'done'}},
            ],
        },
    )
    assert r_tid.status_code == 200
    assert r_tid.json()['results'][0]['status'] == 'added'
    assert r_tid.json()['results'][1]['status'] == 'updated'
    assert r_tid.json()['results'][1]['after']['status'] == 'done'
    assert r_tid.json()['results'][1]['after']['confirmed_at'] is not None

