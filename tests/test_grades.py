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

    with TestClient(app.app, base_url='http://127.0.0.1:8788') as client:
        yield client, sync


def test_grades_api_without_tasks(api, db):
    client, sync = api
    assert client.get('/api/grades').json() == []
    row = dict(course='高数', score=91.5, class_avg=72, token='private', cookies=['private'])
    response = sync({'tasks': [], 'scores': [row]})
    assert response.status_code == 200
    assert response.json() == {'platform': 'yuketang', 'synced': 0}
    assert db.list() == []
    grades = client.get('/api/grades')
    assert grades.status_code == 200
    assert grades.headers['cache-control'] == 'no-store'
    grade, = grades.json()
    assert grade.pop('updated_at')
    assert grade == dict(source='yuketang', course='高数', score='91.5',
                         max_score=None, class_avg='72', attendance=None,
                         gpa=None, gpa_credit=None, credit=None)
    assert 'private' not in response.text + grades.text


def test_grades_do_not_echo_legacy_metadata(api, db):
    client, _ = api
    with db.connect() as conn:
        conn.execute(
            'INSERT INTO course_scores (source, course, score, class_avg, attendance) VALUES (?,?,?,?,?)',
            ('yuketang', 'A', '82', 'token=private', 'cookie=private'),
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
    grades = client.get('/api/grades')
    assert [(r['course'], r['score']) for r in grades.json()] == [('A', '78'), ('B', '92')]
    assert 'private' not in grades.text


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


def test_yuketang_fetches_courses_once_and_isolates_timeouts(monkeypatch):
    rows = [
        {'classroom_id': 1, 'name': 'No sku'},
        {'classroom_id': 2, 'name': 'Class A', 'course': {'name': 'Math'}},
        {'classroom_id': 3, 'name': 'Timeout'},
        {'classroom_id': 4, 'name': 'Malformed'},
        {'classroom_id': 5, 'course': {'name': 'Math'}},
    ]
    calls = []

    def get(self, url, **kwargs):
        calls.append(url)
        headers = kwargs.get('headers') or {}
        cid = headers.get('classroom-id')
        if 'courses/list?identity=2' in url:
            data = {'list': rows}
        elif 'upcoming-exam' in url:
            data = {'upcomingExam': []}
        elif 'sku_list' in url:
            if cid == '3':
                raise yuketang.requests.Timeout('private')
            data = {'data_list': [] if cid == '1' else [None, {}, {'sku_id': 50}]}
        elif 'score_detail' in url:
            assert cid in {'2', '4', '5'} and headers['sku-id'] == '50'
            data = ['malformed'] if cid == '4' else {'user_final_score': int(cid) + 80}
        else:
            assert 'score_statistic' in url and cid in {'2', '5'}
            if cid == '5':
                raise yuketang.requests.Timeout('private')
            data = {'data': {'average_score': '70.5', 'max_score': 100, 'token': 'private'}}
        return SimpleNamespace(status_code=200, json=lambda: {'data': data})

    monkeypatch.setattr(yuketang.requests.Session, 'get', get)
    result = yuketang.sync([{'name': 'session', 'value': 'private'}])
    assert sum('courses/list' in url for url in calls) == 1
    assert len(result['tasks']) == 5
    assert result['scores_complete'] is False
    first, last = result['scores']
    assert first['course'] != last['course'] and all('Math' in r['course'] for r in (first, last))
    assert (first['score'], first['max_score'], first['class_avg']) == ('82', '100', '70.5')
    assert last['score'] == '85' and last['class_avg'] is last['attendance'] is None
    assert 'private' not in json.dumps(result)


def test_course_scores_skip_nonpositive_and_nonfinite(monkeypatch):
    values = [0, -1, 'NaN', 'Infinity', True, '89.50']
    rows = [{'classroom_id': i + 1, 'name': str(i)} for i in range(len(values))]
    monkeypatch.setattr(yuketang, 'courses', lambda jar: rows)

    def fetch(jar, path, cid, sku=None):
        if 'sku_list' in path:
            return {'data': {'data_list': [{'sku_id': 42}]}}
        if 'score_detail' in path:
            return {'data': {'user_final_score': values[int(cid) - 1]}}
        assert cid == '6'
        return None

    monkeypatch.setattr(yuketang, '_get_c', fetch)
    assert [r['score'] for r in yuketang.course_scores({})] == ['89.50']


def test_yuketang_budget_exhausted_preserves_tasks(monkeypatch):
    monkeypatch.setattr(yuketang, 'courses', lambda jar: [{'classroom_id': 1, 'name': 'A'}])
    monkeypatch.setattr(yuketang, 'upcoming_exams', lambda jar: [])
    monkeypatch.setattr(yuketang, 'SCORE_BUDGET', 0)
    monkeypatch.setattr(yuketang, '_get_c', lambda *args: pytest.fail('budget exhausted'))
    result = yuketang.sync([])
    assert len(result['tasks']) == 1
    assert result['scores'] == [] and result['scores_complete'] is False


def test_yuketang_failed_course_list_is_not_an_empty_snapshot(monkeypatch, api, db):
    _, sync = api
    db.replace_scores('yuketang', [{'course': 'A', 'score': 72}])
    monkeypatch.setattr(yuketang, '_get', lambda jar, path: None)
    assert sync(yuketang.sync([])).status_code == 200
    assert [r['course'] for r in db.list_scores()] == ['A']
    monkeypatch.setattr(yuketang, '_get', lambda jar, path: {'data': {'list': []}})
    assert sync(yuketang.sync([])).status_code == 200
    assert db.list_scores() == []
