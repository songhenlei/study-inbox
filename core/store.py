import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
import re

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

class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS tasks (' + ', '.join(f'{k} TEXT' + (' PRIMARY KEY' if k == 'id' else '') for k in FIELDS) + ')')
            if 'due_date_hint' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute('ALTER TABLE tasks ADD COLUMN due_date_hint TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS ignored (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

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
        """删掉「已完成且已过期」的条目；已完成但还没到期的保留。"""
        cutoff = now()
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM tasks WHERE status='done' AND due_at IS NOT NULL AND due_at < ?",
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
