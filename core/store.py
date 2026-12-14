import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

FIELDS = ('id', 'source', 'native_id', 'type', 'title', 'course', 'start_at', 'due_at', 'status', 'url', 'url_kind', 'source_state', 'last_synced_at', 'confirmed_at', 'created_at', 'updated_at')

def now():
    return datetime.now().isoformat(timespec='seconds')

def make_id(task):
    if task.get('native_id') is not None:
        return f"{task['source']}:{task['native_id']}"
    value = '|'.join(str(task.get(k) or '') for k in ('source', 'title', 'course', 'due_at'))
    return hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]

def prepare(data):
    task = {k: data.get(k) for k in FIELDS}
    task['id'] = data.get('id') or make_id(task)
    task['created_at'] = data.get('created_at') or now()
    task['updated_at'] = data.get('updated_at') or now()
    return task

class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks (' + ', '.join(f'{k} TEXT' + (' PRIMARY KEY' if k == 'id' else '') for k in FIELDS) + ')')

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def upsert(self, data):
        task = prepare(data)
        with self.connect() as db:
            previous = db.execute('SELECT created_at FROM tasks WHERE id = ?', (task['id'],)).fetchone()
            if previous:
                task['created_at'] = previous['created_at']
                task['updated_at'] = now()
            db.execute('INSERT INTO tasks (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ') ON CONFLICT(id) DO UPDATE SET ' + ','.join(f'{k}=excluded.{k}' for k in FIELDS if k != 'id'), tuple(task[k] for k in FIELDS))
        return task

    def list(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM tasks ORDER BY due_at IS NULL, due_at ASC, id ASC')]

    def patch(self, task_id, updates):
        with self.connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
            if row is None:
                return None
            task = dict(row)
            task.update(updates)
            task['updated_at'] = now()
            db.execute('UPDATE tasks SET status=?, due_at=?, confirmed_at=?, updated_at=? WHERE id=?', (task['status'], task['due_at'], task['confirmed_at'], task['updated_at'], task_id))
            return task
