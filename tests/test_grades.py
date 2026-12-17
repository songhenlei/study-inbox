import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters import yuketang
from core.store import Store


@pytest.fixture
def db(tmp_path):
    return Store(tmp_path / 'grades.db')


def test_replace_scores_by_source_and_course(db):
    assert db.list_scores() == []
    db.replace_scores('other', [{'course': 'B', 'score': 68}])
    db.replace_scores('yuketang', [
        {'course': 'B', 'score': '70'},
        {'course': 'A', 'score': '88.50', 'max_score': 100, 'class_avg': 0, 'attendance': '90%'},
        {'course': ' B ', 'score': 93},
    ])
    rows = db.list_scores()
    assert [(r['course'], r['source'], r['score']) for r in rows] == [
        ('A', 'yuketang', '88.50'), ('B', 'other', '68'), ('B', 'yuketang', '93'),
    ]
    assert (rows[0]['max_score'], rows[0]['class_avg'], rows[0]['attendance']) == ('100', '0', '90%')
    assert rows[0]['updated_at']
    db.replace_scores('yuketang', [{'course': 'C', 'score': 75}])
    assert [r['course'] for r in db.list_scores()] == ['B', 'C']
    db.replace_scores('yuketang', [])
    assert db.list_scores() == [rows[1]]


def test_replace_scores_rolls_back_delete_on_write_error(db):
    import sqlite3
    db.replace_scores('yuketang', [{'course': 'Old', 'score': 72}])
    original = db.list_scores()
    with db.connect() as conn:
        conn.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON course_scores
                        WHEN NEW.course = 'Fail' BEGIN SELECT RAISE(ABORT, 'failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        db.replace_scores('yuketang', [{'course': 'New', 'score': 75}, {'course': 'Fail', 'score': 90}])
    assert db.list_scores() == original


@pytest.fixture
def api(tmp_path, db, monkeypatch):
    monkeypatch.setenv('STUDY_INBOX_DB', db.path)
    from fastapi.testclient import TestClient
    from server import app

    monkeypatch.setattr(app, 'store', db)
    monkeypatch.setattr(app, 'ROOT', tmp_path)
    monkeypatch.setattr(app, 'sync_state', {})
    cookie = tmp_path / 'fake-cookie.json'
    cookie.write_text('[]')
    monkeypatch.setenv('STUDY_INBOX_COOKIES', str(cookie))

    def sync(payload, stderr=None):
        def run(args, **kwargs):
            Path(args[-1]).write_text(json.dumps(payload), encoding='utf-8')
            return subprocess.CompletedProcess(args, int(stderr is not None), stderr=stderr)
        monkeypatch.setattr(app.subprocess, 'run', run)
        return client.post('/api/sync/yuketang')

    with TestClient(app.app, base_url='http://127.0.0.1:8788', client=('127.0.0.1', 12345)) as client:
        yield client, sync


def test_grade_endpoints_only_return_jw(api, db):
    client, _ = api
    assert client.get('/api/grades').json() == []
    db.replace_scores('yuketang', [{'course': '平台课', 'score': 75}])
    db.replace_scores('jw', [{'course': '教务课', 'score': 91.5, 'token': 'private'}])

    grades = client.get('/api/grades')
    assert grades.status_code == 200
    assert grades.headers['cache-control'] == 'no-store'
    grade, = grades.json()
    assert grade['updated_at']
    assert {key: val for key, val in grade.items() if key != 'updated_at'} == dict(
        source='jw', course='教务课', score='91.5', max_score=None,
        class_avg=None, attendance=None, gpa=None, gpa_credit=None, credit=None,
    )
    assert 'private' not in grades.text
    agent = client.get('/api/agent/v2/grades')
    assert agent.status_code == 200
    assert agent.json()['count'] == 1
    assert agent.json()['grades'] == [dict(grade, ignored=False)]
    assert len(db.list_scores()) == 2


def test_grades_do_not_echo_legacy_metadata(api, db):
    client, _ = api
    with db.connect() as conn:
        conn.execute(
            'INSERT INTO course_scores (source, course, score, class_avg, attendance) VALUES (?,?,?,?,?)',
            ('jw', 'A', '82', 'token=private', 'cookie=private'),
        )
    response = client.get('/api/grades')
    grade, = response.json()
    assert grade['score'] == '82'
    assert grade['class_avg'] is grade['attendance'] is None
    assert grade['gpa'] is grade['gpa_credit'] is grade['credit'] is None
    assert 'private' not in response.text


def test_grades_store_and_api_include_gpa_fields(api, db):
    client, _ = api
    db.replace_scores('jw', [
        {'course': '军事技能', 'score': '85', 'max_score': '100', 'gpa': '3.50', 'gpa_credit': '7.00', 'credit': '2.0'},
        {'course': '旧格式课', 'score': '89', 'max_score': '100', 'jd': '3.90', 'xfjd': '3.90', 'xf': '1.0'},
        {'course': '脏绩点课', 'score': '70', 'gpa': 'bad', 'gpa_credit': {'x': 1}, 'credit': 'NaN'},
    ])
    rows = {r['course']: r for r in client.get('/api/grades').json()}
    assert (rows['军事技能']['gpa'], rows['军事技能']['gpa_credit'], rows['军事技能']['credit']) == ('3.50', '7.00', '2.0')
    assert (rows['旧格式课']['gpa'], rows['旧格式课']['gpa_credit'], rows['旧格式课']['credit']) == ('3.90', '3.90', '1.0')
    assert (rows['脏绩点课']['gpa'], rows['脏绩点课']['gpa_credit'], rows['脏绩点课']['credit']) == (None, None, None)


TASK = dict(source='yuketang', title='Quiz', type='exam', status='todo',
            url_kind='none', source_state='ok')


def test_bad_scores_do_not_break_tasks_or_erase_other_grades(api, db):
    client, sync = api
    db.replace_scores('yuketang', [{'course': 'A', 'score': 78}])
    scores = [
        None, 'bad', [], {}, {'course': ' ', 'score': 10}, {'course': [], 'score': 80},
        {'course': 'B', 'score': '92', 'class_avg': {'token': 'private'}, 'max_score': 'private'},
        *[{'course': 'B', 'score': s} for s in (None, True, [], {}, 'NaN', 'Infinity', -1, 0, 'private')],
    ]
    assert sync({'tasks': [TASK], 'scores': scores}).json() == {'synced': 1, 'platform': 'yuketang'}
    assert [t['title'] for t in db.list()] == ['Quiz']
    grades = db.list_scores(source='yuketang')
    assert [(r['course'], r['score']) for r in grades] == [('A', '78'), ('B', '92')]
    assert 'private' not in json.dumps(grades)
    assert client.get('/api/grades').json() == []


@pytest.mark.parametrize('payload', [
    [TASK], {'tasks': [TASK]}, {'tasks': [TASK], 'scores': 'bad'},
    {'tasks': [TASK], 'scores': {'course': 'B'}}, {'tasks': [TASK], 'scores': [None]},
])
def test_missing_or_unusable_scores_leave_previous_snapshot(api, db, payload):
    _, sync = api
    db.replace_scores('yuketang', [{'course': 'A', 'score': 75}])
    before = db.list_scores()
    assert sync(payload).status_code == 200
    assert len(db.list()) == 1
    assert db.list_scores() == before


def test_partial_scores_merge_and_complete_empty_snapshot_clears(api, db):
    _, sync = api
    db.replace_scores('yuketang', [{'course': 'A', 'score': 71}])
    assert sync({'scores': [{'course': 'B', 'score': 77}], 'scores_complete': False}).status_code == 200
    assert [r['course'] for r in db.list_scores()] == ['A', 'B']
    assert sync({'tasks': [], 'scores': [], 'scores_complete': False}).status_code == 200
    assert len(db.list_scores()) == 2
    assert sync({'tasks': [], 'scores': []}).status_code == 200
    assert db.list_scores() == []


def test_invalid_tasks_and_adapter_errors_do_not_publish_grades_or_secrets(api, db):
    _, sync = api
    payload = {'tasks': {}, 'scores': [{'course': 'A', 'score': 90}], 'token': 'private'}
    for stderr, status in [(None, 502), (b'cookie=private', 502), (b'NEEDS_REAUTH token=private', 401)]:
        response = sync(payload, stderr)
        assert response.status_code == status
        assert 'private' not in response.text
    assert db.list_scores() == []


@pytest.mark.parametrize('inject_session', [False, True])
def test_yuketang_sync_skips_grade_requests_and_preserves_learning_data(monkeypatch, api, db, inject_session):
    rows = [
        {'classroom_id': 1, 'name': 'No Mooc'},
        {'classroom_id': 2, 'name': 'With Mooc'},
        {'classroom_id': 3, 'name': 'Timeout'},
    ]
    calls = []

    def get(self, url, **kwargs):
        calls.append(url)
        headers = kwargs['headers']
        cid = headers.get('classroom-id')
        if 'courses/list?identity=2' in url:
            data = {'list': rows}
        elif 'upcoming-exam' in url:
            data = {'upcomingExam': [{'id': 10, 'title': 'Exam'}]}
        elif 'sku_list' in url:
            if cid == '3':
                raise yuketang.requests.Timeout('private')
            data = {'data_list': [] if cid == '1' else [None, {}, {'sku_id': 50}]}
        elif '/todo_list/' in url:
            assert cid == '2' and headers['sku-id'] == '50'
            data = {'result': [{'name': 'Todo', 'type': 4, 'leaf_type_id': '12'}]}
        elif '/logs/learn/' in url:
            data = {'activities': [{'id': 13, 'title': 'Notice', 'type': 9, 'hasRead': False}]}
        elif '/course/chapter' in url:
            assert cid == '2' and headers['sku-id'] == '50'
            data = {'course_chapter': [{'section_leaf_list': [
                {'id': 11, 'name': 'Video', 'leaf_type': 0},
            ]}]}
        elif '/course/schedule' in url:
            assert cid == '2' and headers['sku-id'] == '50'
            data = {'leaf_schedules': {'11': 1}}
        else:
            pytest.fail(f'unexpected request: {url}')
        return SimpleNamespace(status_code=200, json=lambda: {'data': data})

    monkeypatch.setattr(yuketang.requests.Session, 'get', get)
    with yuketang.requests.Session() as session:
        result = yuketang.sync(
            [{'name': 'sessionid', 'value': 'mock'}],
            activity_session=session if inject_session else None,
        )
    assert sum('courses/list' in url for url in calls) == 1
    assert all('score_detail' not in url and 'score_statistic' not in url for url in calls)
    assert {(task['type'], task['title']) for task in result['tasks']} == {
        ('course', 'No Mooc'), ('course', 'With Mooc'), ('course', 'Timeout'),
        ('exam', 'Exam'), ('homework', 'Todo'), ('notice', 'Notice'),
    }
    course, = result['online_courses']
    assert (course['name'], course['items_total'], course['items_done']) == ('With Mooc', 1, 1)
    assert result['online_courses_complete'] is False
    assert result['scores'] == [] and result['scores_complete'] is True
    assert 'private' not in json.dumps(result)

    _, sync = api
    db.replace_scores('yuketang', [{'course': 'Old', 'score': 72}])
    db.replace_scores('jw', [{'course': 'Official', 'score': 93}])
    assert sync(result).status_code == 200
    assert [r['source'] for r in db.list_scores()] == ['jw']


def test_yuketang_unreadable_course_list_requires_reauth(monkeypatch, tmp_path, capsys):
    cookie_path = tmp_path / 'cookies.json'
    cookie_path.write_text(json.dumps([{'name': 'sessionid', 'value': 'mock'}]))
    monkeypatch.setattr(yuketang.sys, 'argv', ['yuketang.py', '--cookies', str(cookie_path)])
    monkeypatch.setattr(yuketang, '_get', lambda jar, path: None)
    assert yuketang.main() == 2
    assert 'NEEDS_REAUTH' in capsys.readouterr().err

    monkeypatch.setattr(yuketang, '_get', lambda jar, path: {'data': {'list': []}})
    assert yuketang.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result['scores'] == [] and result['scores_complete'] is True

def test_score_ignore_is_private_to_grades_edit_mode(api, db):
    client, _ = api
    db.replace_scores('jw', [{'course': 'A|课程', 'score': 90}, {'course': 'B', 'score': 80}])
    assert client.post('/api/ignore', json={'source': 'jw', 'course': 'B'}).status_code == 200
    assert client.post('/api/ignore', json={'task_id': 'demo-task'}).status_code == 200
    assert len(client.get('/api/grades').json()) == 2
    params = {'kind': 'score', 'source': 'jw', 'course': 'A|课程'}
    assert client.post('/api/ignore', json=dict(params, source='mooc')).status_code == 400
    assert client.post('/api/ignore', json=params).json() == {'ignored': 2}
    assert ('score', 'jw|A|课程') in db.ignored()
    rows = client.get('/api/grades', params={'include_ignored': '1'}).json()
    assert {row['course']: row['ignored'] for row in rows} == {'A|课程': True, 'B': False}
    visible, = client.get('/api/grades').json()
    assert visible['course'] == 'B' and 'ignored' not in visible
    assert {row['kind'] for row in client.get('/api/ignore').json()['items']} == {'course', 'task'}
    assert len(client.get('/api/agent/v2/grades').json()['grades']) == 2
    assert client.delete('/api/ignore', params=params).json() == {'removed': 1}
    assert len(client.get('/api/grades').json()) == 2
    assert not any(row['ignored'] for row in client.get('/api/grades?include_ignored=1').json())
