import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import AfterValidator, BaseModel
from core.paste import parse
from core.store import FIELDS, Store, normalize_due
from core.timetable import parse_json, parse_pdf, timetable_entries
from adapters.registry import ADAPTERS, describe as describe_adapters

ROOT = Path(__file__).resolve().parent.parent
store = Store(os.environ.get('STUDY_INBOX_DB', str(ROOT / 'server' / 'tasks.sqlite3')))
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

Due = Annotated[str | None, AfterValidator(normalize_due)]

class TaskInput(BaseModel):
    id: str | None = None
    source: Literal['chaoxing', 'yiban', 'yuketang', 'jw', 'manual']
    native_id: str | None = None
    type: Literal['homework', 'exam', 'course', 'notice']
    title: str
    course: str | None = None
    start_at: str | None = None
    due_at: Due = None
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
    due_at: Due = None
    confirmed_at: str | None = None

class PasteInput(BaseModel):
    text: str

@app.get('/api/health')
def health():
    return {'ok': True}

@app.get('/api/tasks')
def tasks():
    return store.list()


@app.get('/api/grades')
def grades(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return store.list_scores()


@app.get('/api/timetable')
def timetable(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return timetable_entries(store.list_timetable())


@app.delete('/api/timetable')
def clear_timetable():
    store.replace_timetable([])
    return {'count': 0}


def _import_timetable(content_type: str, body: bytes):
    media_type = content_type.partition(';')[0].strip().lower()
    try:
        if media_type == 'multipart/form-data':
            # 只接收单个文件，用标准库解析 MIME 边界，不将原始文件写入磁盘。
            headers = f'Content-Type: {content_type}\r\n\r\n'.encode('latin-1')
            message = BytesParser(policy=policy.default).parsebytes(headers + body)
            files = [part for part in message.iter_parts() if part.get_filename() is not None]
            if message.defects or len(files) != 1:
                raise ValueError('请上传一份课表 PDF')
            rows = parse_pdf(files[0].get_payload(decode=True) or b'')
        elif media_type == 'application/json':
            rows = parse_json(json.loads(body))
        else:
            raise HTTPException(415, '请上传 PDF 或以 JSON 提交课表文本')
        if not 1 <= len(rows) <= 1000:
            raise ValueError('请提供 1–1000 条课表记录')
        count = len(timetable_entries(rows))
        store.replace_timetable(rows)
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        raise HTTPException(422, '课表 JSON 格式有误') from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '课表导入失败，请稍后重试') from None
    return {'count': count}


@app.post('/api/timetable/import')
async def import_timetable(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 10 * 1024 * 1024:
            raise HTTPException(413, '导入内容过大，请使用小于 10 MB 的课表')
        body.extend(chunk)
    return await run_in_threadpool(_import_timetable, request.headers.get('content-type', ''), bytes(body))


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

@app.get('/api/export/ics')
def export_ics():
    """导出为 iCalendar，可直接导入手机日历/Outlook。只导出有截止时间的条目。"""
    def esc(text: str | None) -> str:
        return (text or '').replace('\r\n', '\n').replace('\r', '\n').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')

    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//Study Inbox//CN',
        'CALSCALE:GREGORIAN',
        'X-WR-CALNAME:Study Inbox',
    ]
    now_stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for task in store.list():
        try:
            due = normalize_due(task.get('due_at'))
        except ValueError:
            continue
        if not due or task.get('status') == 'done':
            continue
        stamp = due.replace('-', '').replace(':', '')
        summary = esc(task.get('title'))
        course = task.get('course')
        if course:
            summary = f'{summary}（{esc(course)}）'
        lines += [
            'BEGIN:VEVENT',
            f"UID:{esc(task['id'])}@study-inbox.local",
            f'DTSTAMP:{now_stamp}',
            f'DTSTART;TZID=Asia/Shanghai:{stamp}',
            f'SUMMARY:{summary}',
            f"DESCRIPTION:{esc(task.get('source'))} · {esc(task.get('url'))}",
        ]
        if task.get('url') and not any(c in task['url'] for c in '\r\n'):
            lines.append(f"URL:{task['url']}")
        lines += [
            'BEGIN:VALARM',
            'TRIGGER:-PT24H',
            'ACTION:DISPLAY',
            f'DESCRIPTION:{summary}',
            'END:VALARM',
            'END:VEVENT',
        ]
    lines.append('END:VCALENDAR')
    body = '\r\n'.join(lines) + '\r\n'
    return Response(
        content=body,
        media_type='text/calendar; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="study-inbox.ics"'},
    )

@app.get('/api/adapters')
def adapters_list():
    return describe_adapters()

class IgnoreInput(BaseModel):
    task_id: str | None = None
    course: str | None = None
    source: str | None = None


@app.get('/api/ignore')
def list_ignored():
    return {'items': store.ignored_list()}


@app.post('/api/ignore')
def add_ignored(body: IgnoreInput):
    if body.task_id:
        store.ignore('task', body.task_id)
    elif body.course and body.source:
        store.ignore('course', f'{body.source}|{body.course}')
    else:
        raise HTTPException(400, '需要 task_id，或 course 与 source')
    return {'ignored': len(store.ignored_list())}


@app.delete('/api/ignore')
def drop_ignored(task_id: str | None = None, course: str | None = None, source: str | None = None):
    if task_id:
        removed = store.unignore('task', task_id)
    elif course and source:
        removed = store.unignore('course', f'{source}|{course}')
    else:
        raise HTTPException(400, '需要 task_id，或 course 与 source')
    return {'removed': removed}


class OpenInput(BaseModel):
    platform: str
    url: str


@app.post('/api/open')
def open_in_app_browser(body: OpenInput):
    """用带登录态的独立浏览器打开链接，避免每次都重新扫码。"""
    if body.platform not in ADAPTERS:
        raise HTTPException(404, f'unknown platform: {body.platform}')
    host = (urlparse(body.url).hostname or '').lower()
    allowed = {
        'chaoxing': ('chaoxing.com',),
        'yiban': ('yooc.me', 'yiban.cn'),
        'mooc': ('icourse163.org',),
    }.get(body.platform, ())
    if not any(host == h or host.endswith('.' + h) for h in allowed):
        raise HTTPException(400, '链接与平台不匹配')
    tmp = ROOT / '.cache' / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    subprocess.Popen(
        [sys.executable, str(ROOT / 'adapters' / 'open.py'), '--platform', body.platform, '--url', body.url],
        cwd=str(ROOT), env=env,
    )
    return {'started': True}


@app.post('/api/login/{platform}')
def login_platform(platform: str):
    """开一个可见浏览器让用户扫码/输密码；进程独立，接口立刻返回。"""
    cfg = ADAPTERS.get(platform)
    if cfg is None:
        raise HTTPException(404, f'unknown platform: {platform}')
    tmp = ROOT / '.cache' / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    subprocess.Popen(
        [sys.executable, str(ROOT / 'adapters' / 'login.py'), '--platform', platform],
        cwd=str(ROOT), env=env,
    )
    return {'started': True, 'platform': platform}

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
        raise HTTPException(400, f'{cfg["label"]}尚未连接，请点击该平台的「登录」，登录成功后会自动同步。')
    tmp = ROOT / '.cache' / 'tmp'
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp) as directory:
            out = Path(directory) / 'tasks.json'
            proc = subprocess.run(
                [sys.executable, str(ROOT / cfg['script']), '--cookies', str(cookies.resolve()), '--out', str(out)],
                capture_output=True, timeout=900, cwd=str(ROOT), env=env,
            )
            if proc.returncode != 0:
                err = (proc.stderr or b'').decode('utf-8', 'replace')
                if 'NEEDS_REAUTH' in err:
                    raise HTTPException(401, f'{cfg["label"]} 登录已失效，请重新登录')
                raise HTTPException(502, '适配器执行失败，请检查登录状态后重试')
            rows = json.loads(out.read_text(encoding='utf-8'))
        scores = None
        scores_complete = True
        if isinstance(rows, dict):
            scores = rows.get('scores')
            scores_complete = rows.get('scores_complete', True) is True
            # 允许只返回成绩，但显式给出的 tasks 必须是列表。
            rows = rows.get('tasks', [] if isinstance(scores, list) else None)
        if not isinstance(rows, list):
            raise ValueError
        items = []
        for row in rows:
            if not isinstance(row, dict) or row.get('source') != platform or not row.keys() <= set(FIELDS):
                raise ValueError
            items.append(TaskInput.model_validate(row).model_dump())
    except subprocess.TimeoutExpired:
        raise HTTPException(504, '同步超时（900 秒）') from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HTTPException(502, '适配器启动失败或输出无效') from None
    try:
        if items:
            store.upsert_many(items)
            store.prune_completed()
        # 旧式列表、缺失或损坏的成绩块不覆盖缓存。完整的空列表可以清空本平台。
        if isinstance(scores, list):
            store.replace_scores(platform, scores, complete=scores_complete)
    except sqlite3.Error:
        raise HTTPException(503, '同步写入失败，请稍后重试') from None
    return {'synced': len(items), 'platform': platform}
