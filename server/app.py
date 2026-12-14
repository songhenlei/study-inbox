import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from core.paste import parse
from core.store import Store
from adapters.registry import ADAPTERS, describe as describe_adapters

ROOT = Path(__file__).resolve().parent.parent
store = Store(os.environ.get('STUDY_INBOX_DB', str(ROOT / 'server' / 'tasks.sqlite3')))
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

class TaskInput(BaseModel):
    id: str | None = None
    source: Literal['chaoxing', 'jw', 'manual']
    native_id: str | None = None
    type: Literal['homework', 'exam', 'course', 'notice']
    title: str
    course: str | None = None
    start_at: str | None = None
    due_at: str | None = None
    status: Literal['todo', 'done', 'unknown']
    url: str | None = None
    url_kind: Literal['detail', 'course', 'notice', 'none']
    source_state: Literal['ok', 'stale', 'needs_reauth', 'manual']
    last_synced_at: str | None = None
    confirmed_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

class PatchInput(BaseModel):
    status: Literal['todo', 'done', 'unknown'] | None = None
    due_at: str | None = None
    confirmed_at: str | None = None

class PasteInput(BaseModel):
    text: str

@app.get('/api/health')
def health():
    return {'ok': True}

@app.get('/api/tasks')
def tasks():
    return store.list()

@app.post('/api/tasks', status_code=201)
def create(task: TaskInput):
    return store.upsert(task.model_dump())

@app.patch('/api/tasks/{task_id}')
def patch(task_id: str, update: PatchInput):
    values = update.model_dump(exclude_unset=True)
    if 'status' in values and values['status'] is None:
        raise HTTPException(422, 'status cannot be null')
    result = store.patch(task_id, values)
    if result is None:
        raise HTTPException(404, 'Task not found')
    return result

@app.post('/api/import/paste')
def paste(body: PasteInput):
    return {'draft': parse(body.text)}

@app.get('/api/adapters')
def adapters_list():
    return describe_adapters()

@app.post('/api/sync/{platform}')
def sync_platform(platform: str):
    """本地同步：调用 adapters/<platform>.py，把事务写进库。"""
    cfg = ADAPTERS.get(platform)
    if cfg is None:
        raise HTTPException(404, f'unknown platform: {platform}')
    candidates = [
        Path(os.environ.get('STUDY_INBOX_COOKIES', '')),
        ROOT / cfg['cookies'],
    ]
    cookies = next((p for p in candidates if str(p) and p.is_file()), None)
    if cookies is None:
        raise HTTPException(400, f'{cfg["label"]} 未登录：缺少本地 cookie 文件')
    out = Path(tempfile.gettempdir()) / f'study-inbox-{platform}.json'
    tmp = ROOT / '.cache' / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)  # Playwright 的 node driver 只认 TMP/TEMP
    proc = subprocess.run(
        [sys.executable, str(ROOT / cfg['script']), '--cookies', str(cookies), '--out', str(out)],
        capture_output=True, text=True, timeout=900, cwd=str(ROOT), env=env,
    )
    if proc.returncode != 0:
        raise HTTPException(500, (proc.stderr or '')[-500:])
    items = json.loads(out.read_text(encoding='utf-8'))
    for item in items:
        store.upsert(item)
    return {'synced': len(items), 'platform': platform}
