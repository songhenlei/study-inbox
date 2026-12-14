import json
import os
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from core.paste import parse
from core.store import Store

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
