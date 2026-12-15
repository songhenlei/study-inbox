import hashlib
import json
import math
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

FIELDS = ('id', 'source', 'native_id', 'type', 'title', 'course', 'start_at', 'due_at', 'due_date_hint', 'status', 'url', 'url_kind', 'source_state', 'last_synced_at', 'confirmed_at', 'created_at', 'updated_at')

def normalize_due(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?', value
    ):
        raise ValueError('Expected ISO date and time')
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo:
        try:
            dt = dt.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        except OverflowError as exc:
            raise ValueError('Date out of range') from exc
    return dt.isoformat(timespec='seconds')


def normalize_date_hint(value):
    if value is None or value == '':
        return None
    return date.fromisoformat(value).isoformat()


class ManualDeadlineConflict(Exception):
    def __init__(self, due_at, due_date_hint):
        super().__init__('The saved manual deadline differs')
        self.due_at = due_at
        self.due_date_hint = due_date_hint


def now():
    return datetime.now().isoformat(timespec='seconds')

def make_id(task):
    if task.get('native_id') is not None and str(task['native_id']).strip():
        return f"{task['source']}:{task['native_id']}"
    value = json.dumps([task.get(k) or '' for k in ('source', 'title', 'course', 'type')])
    return hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]

def prepare(data):
    task = {k: data.get(k) for k in FIELDS}
    task['due_at'] = normalize_due(task['due_at'])
    task['due_date_hint'] = None if task['due_at'] else normalize_date_hint(task['due_date_hint'])
    task['id'] = data.get('id') or make_id(task)
    task['created_at'] = data.get('created_at') or now()
    task['updated_at'] = data.get('updated_at') or now()
    return task


def _score_text(value, *, percent=False) -> str | None:
    """保留平台的小数位，不把任意文本或嵌套对象当作成绩返回。"""
    if type(value) not in (str, int, float):
        return None
    try:
        text = str(value).strip()
        number = text.removesuffix('%') if percent else text
        if number.isascii() and '_' not in number and math.isfinite(float(number)):
            return text
    except ValueError:
        pass
    return None


def _score_fields(row) -> dict | None:
    if not isinstance(row, dict) or not isinstance(row.get('course'), str):
        return None
    course = row['course'].strip()
    score = _score_text(row.get('score'))
    if not course or re.search(r'[\x00\ud800-\udfff]', course):
        return None
    if score is None or float(score) <= 0:
        return None
    gpa_raw = row.get('gpa') if row.get('gpa') is not None else row.get('jd')
    gpa_credit_raw = row.get('gpa_credit') if row.get('gpa_credit') is not None else row.get('xfjd')
    credit_raw = row.get('credit') if row.get('credit') is not None else row.get('xf')
    return {
        'course': course,
        'score': score,
        'max_score': _score_text(row.get('max_score')),
        'class_avg': _score_text(row.get('class_avg')),
        'attendance': _score_text(row.get('attendance'), percent=True),
        'gpa': _score_text(gpa_raw),
        'gpa_credit': _score_text(gpa_credit_raw),
        'credit': _score_text(credit_raw),
    }


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS tasks (' + ', '.join(f'{k} TEXT' + (' PRIMARY KEY' if k == 'id' else '') for k in FIELDS) + ')')
            if 'due_date_hint' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute('ALTER TABLE tasks ADD COLUMN due_date_hint TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS ignored (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')
            db.execute('CREATE TABLE IF NOT EXISTS course_scores (source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT, class_avg TEXT, attendance TEXT, gpa TEXT, gpa_credit TEXT, credit TEXT, updated_at TEXT, PRIMARY KEY (source, course))')
            score_cols = {r['name'] for r in db.execute('PRAGMA table_info(course_scores)')}
            for col in ('gpa', 'gpa_credit', 'credit'):
                if col not in score_cols:
                    db.execute(f'ALTER TABLE course_scores ADD COLUMN {col} TEXT')
            db.execute('''CREATE TABLE IF NOT EXISTS timetable (
                day INTEGER NOT NULL CHECK(day BETWEEN 1 AND 7),
                start INTEGER NOT NULL, end INTEGER NOT NULL,
                name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL,
                teacher TEXT NOT NULL, updated_at TEXT NOT NULL,
                CHECK(1 <= start AND start <= end AND end <= 12)
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def list_timetable(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                'SELECT day, start, end, name, weeks, room, teacher, updated_at '
                'FROM timetable ORDER BY day, start, end, rowid'
            )]

    def replace_timetable(self, rows: list[dict]) -> None:
        stamp = now()
        with self.connect() as db:
            db.execute('DELETE FROM timetable')
            db.executemany(
                'INSERT INTO timetable (day, start, end, name, weeks, room, teacher, updated_at) '
                'VALUES (:day, :start, :end, :name, :weeks, :room, :teacher, :updated_at)',
                (dict(row, updated_at=stamp) for row in rows),
            )

    def set_meta(self, key: str, value: str) -> None:
        with self.connect() as db:
            db.execute(
                'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                (key, str(value), now()),
            )

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key = ?', (key,)).fetchone()
            return row['value'] if row is not None else default

    def set_calendar(self, calendar: dict) -> dict:
        if not isinstance(calendar, dict):
            raise ValueError('calendar must be a dict')
        start = normalize_date_hint(calendar.get('start'))
        if not start:
            raise ValueError('calendar.start is required')
        end = normalize_date_hint(calendar.get('end')) if calendar.get('end') else None
        raw_weeks = calendar.get('weeks')
        if raw_weeks is None or isinstance(raw_weeks, bool):
            raise ValueError('calendar.weeks is required')
        weeks = int(raw_weeks)
        if not 1 <= weeks <= 53:
            raise ValueError('calendar.weeks out of range')
        stamp = now()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for k, v in (
                ('calendar_start', start),
                ('calendar_end', end or ''),
                ('calendar_weeks', str(weeks)),
            ):
                db.execute(
                    'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
                    'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                    (k, v, stamp),
                )
        return {'start': start, 'end': end, 'weeks': weeks}

    def get_calendar(self, *, today: date | None = None) -> dict:
        with self.connect() as db:
            rows = {
                r['key']: r['value']
                for r in db.execute(
                    "SELECT key, value FROM meta WHERE key IN ('calendar_start', 'calendar_end', 'calendar_weeks')"
                )
            }
        start_str = rows.get('calendar_start') or None
        end_str = rows.get('calendar_end') or None
        weeks_str = rows.get('calendar_weeks') or None
        weeks = int(weeks_str) if weeks_str and weeks_str.isdigit() else None
        current_week: int | None = None
        if start_str:
            try:
                start_d = date.fromisoformat(start_str)
                week1_monday = start_d - timedelta(days=start_d.weekday())
                today_d = today or date.today()
                delta_days = (today_d - week1_monday).days
                current_week = (delta_days // 7) + 1 if delta_days >= 0 else 0
            except ValueError:
                start_str = None
        return {
            'start': start_str,
            'end': end_str,
            'weeks': weeks,
            'current_week': current_week,
        }

    def upsert(self, data, *, protect_manual_deadline=False, expected_deadline=None):
        return self.upsert_many(
            [data], protect_manual_deadline=protect_manual_deadline, expected_deadline=expected_deadline
        )[0]

    def upsert_many(self, items, *, protect_manual_deadline=False, expected_deadline=None):
        tasks = [prepare(item) for item in items]
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for index, task in enumerate(tasks):
                previous = db.execute('SELECT * FROM tasks WHERE id = ?', (task['id'],)).fetchone()
                if previous:
                    if protect_manual_deadline and task['source'] == previous['source'] == 'manual':
                        saved = previous['due_at'], previous['due_date_hint']
                        incoming = task['due_at'], task['due_date_hint']
                        if saved == incoming:
                            tasks[index] = dict(previous)
                            continue
                        if saved != expected_deadline:
                            raise ManualDeadlineConflict(*saved)
                        task['status'], task['confirmed_at'] = previous['status'], previous['confirmed_at']
                    task['created_at'] = previous['created_at']
                    task['updated_at'] = now()
                    # 本地确认过的「已完成」优先于平台状态：用户勾了就不再被同步改回未交
                    if previous['confirmed_at'] and previous['status'] == 'done' and task['status'] != 'done':
                        task['status'] = 'done'
                        task['confirmed_at'] = previous['confirmed_at']
                db.execute('INSERT INTO tasks (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ') ON CONFLICT(id) DO UPDATE SET ' + ','.join(f'{k}=excluded.{k}' for k in FIELDS if k not in ('id', 'created_at')), tuple(task[k] for k in FIELDS))
        return tasks

    def prune_completed(self) -> int:
        """删掉「已完成且已过期」的作业/通知条目；考试历史与未到期条目保留。"""
        cutoff = now()
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM tasks WHERE status='done' AND type IN ('homework', 'notice') AND due_at IS NOT NULL AND due_at < ?",
                (cutoff,),
            )
            return cur.rowcount

    def ignore(self, kind: str, ref: str) -> None:
        with self.connect() as db:
            db.execute(
                'INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES (?, ?, ?)',
                (kind, ref, now()),
            )

    def unignore(self, kind: str, ref: str) -> int:
        with self.connect() as db:
            cur = db.execute('DELETE FROM ignored WHERE kind = ? AND ref = ?', (kind, ref))
            return cur.rowcount

    def ignored(self) -> set[tuple[str, str]]:
        with self.connect() as db:
            return {(row['kind'], row['ref']) for row in db.execute('SELECT kind, ref FROM ignored')}

    def ignored_list(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT kind, ref, created_at FROM ignored ORDER BY created_at DESC')]

    def replace_scores(self, source: str, rows: list[dict], *, complete: bool = True) -> None:
        """完整快照只替换本平台。缺行或坏行时仅更新有效成绩，同名以最后一条有效值为准。"""
        stamp = now()
        valid = []
        for row in rows:
            fields = _score_fields(row)
            if fields is None:
                complete = False
                continue
            valid.append(dict(source=source, updated_at=stamp, **fields))
        if not complete and not valid:
            return
        with self.connect() as db:
            if complete:
                db.execute('DELETE FROM course_scores WHERE source = ?', (source,))
            db.executemany(
                'INSERT OR REPLACE INTO course_scores '
                '(source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at) '
                'VALUES (:source, :course, :score, :max_score, :class_avg, :attendance, :gpa, :gpa_credit, :credit, :updated_at)',
                valid,
            )

    def list_scores(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                'SELECT source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at '
                'FROM course_scores ORDER BY course, source'
            )
            # 旧库可能已写入未经校验的字段，同样只返回成绩白名单。
            return [
                dict(source=row['source'], updated_at=row['updated_at'], **fields)
                for row in rows if (fields := _score_fields(dict(row))) is not None
            ]

    def list(self):
        ignored = self.ignored()
        with self.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM tasks ORDER BY due_at IS NULL, due_at ASC, id ASC')]
        if not ignored:
            return rows
        return [
            t for t in rows
            if ('task', t['id']) not in ignored
            and ('course', f"{t['source']}|{t['course']}") not in ignored
        ]

    def patch(self, task_id, updates):
        with self.connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
            if row is None:
                return None
            task = dict(row)
            task.update(updates)
            task['due_at'] = normalize_due(task['due_at'])
            if task['due_at']:
                task['due_date_hint'] = None
            if task['status'] == 'done' and not task.get('confirmed_at'):
                task['confirmed_at'] = now()
            elif task['status'] == 'todo':
                task['confirmed_at'] = None
            task['updated_at'] = now()
            db.execute(
                'UPDATE tasks SET status=?, due_at=?, due_date_hint=?, confirmed_at=?, updated_at=? WHERE id=?',
                (task['status'], task['due_at'], task['due_date_hint'], task['confirmed_at'], task['updated_at'], task_id),
            )
            return task
