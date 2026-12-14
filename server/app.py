import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel
from core.paste import parse
from core.store import FIELDS, ManualDeadlineConflict, Store, normalize_date_hint, normalize_due
from adapters.registry import ADAPTERS, describe as describe_adapters

ROOT = Path(__file__).resolve().parent.parent
DEMO_MODE = os.environ.get('STUDY_INBOX_DEMO') == '1'
db_path = os.environ.get('STUDY_INBOX_DB')
if DEMO_MODE and not db_path:
    raise RuntimeError('Use python -m server.demo to create an isolated demo database')
store = Store(db_path or ROOT / 'server' / 'tasks.sqlite3')
app = FastAPI()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'], www_redirect=False)


@app.middleware('http')
async def require_local_browser_origin(request: Request, call_next):
    path = request.url.path
    if DEMO_MODE and (path == '/api/open' or path.startswith(('/api/login/', '/api/sync/'))):
        return JSONResponse({'detail': '演示模式不访问学习平台'}, status_code=403)
    if path.startswith('/api/') and request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        origin = request.headers.get('origin')
        expected = f'{request.url.scheme}://{request.url.netloc}'
        cross_site = request.headers.get('sec-fetch-site') not in {None, 'same-origin', 'none'}
        if (origin is not None and origin != expected) or cross_site:
            return JSONResponse({'detail': '请从学习事务收件箱的本机页面操作'}, status_code=403)
    response = await call_next(request)
    if DEMO_MODE and path.startswith('/api/'):
        response.headers['X-Study-Inbox-Demo'] = '1'
    return response

Due = Annotated[str | None, AfterValidator(normalize_due)]
DueDateHint = Annotated[str | None, AfterValidator(normalize_date_hint)]
sync_lock = Lock()
sync_state: dict[str, dict] = {}

class TaskInput(BaseModel):
    id: str | None = None
    source: Literal['chaoxing', 'yiban', 'yuketang', 'jw', 'manual']
    native_id: str | None = None
    type: Literal['homework', 'exam', 'course', 'notice']
    title: str
    course: str | None = None
    start_at: str | None = None
    due_at: Due = None
    due_date_hint: DueDateHint = None
    status: Literal['todo', 'done', 'unknown']
    url: str | None = None
    url_kind: Literal['detail', 'course', 'notice', 'none']
    source_state: Literal['ok', 'stale', 'needs_reauth', 'manual']
    last_synced_at: str | None = None
    confirmed_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

class PreviousDeadline(BaseModel):
    due_at: Due
    due_date_hint: DueDateHint


class TaskCreateInput(TaskInput):
    replace_manual_deadline: PreviousDeadline | None = None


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

@app.post('/api/tasks', status_code=201)
def create(task: TaskCreateInput):
    approval = task.replace_manual_deadline
    try:
        return store.upsert(
            task.model_dump(exclude={'replace_manual_deadline'}),
            protect_manual_deadline=True,
            expected_deadline=(approval.due_at, approval.due_date_hint) if approval else None,
        )
    except ManualDeadlineConflict as exc:
        raise HTTPException(409, detail={
            'code': 'manual_deadline_conflict', 'due_at': exc.due_at, 'due_date_hint': exc.due_date_hint,
        }) from None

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
    from fastapi import Response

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
    if DEMO_MODE:
        return []
    with sync_lock:
        return [
            dict(item, sync=sync_state.get(item['platform'], {'state': 'idle'}))
            for item in describe_adapters()
        ]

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
    with sync_lock:
        previous = sync_state.get(platform, {})
        if previous.get('state') == 'running':
            raise HTTPException(409, f'{cfg["label"]} 已在同步，请稍等')
        state = {
            'state': 'running',
            'last_attempt_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'last_success_at': previous.get('last_success_at'),
        }
        sync_state[platform] = state
    try:
        result = _sync_platform_data(platform, cfg)
    except HTTPException as exc:
        with sync_lock:
            sync_state[platform] = dict(
                state, state='needs_reauth' if exc.status_code in (400, 401) else 'error'
            )
        raise
    except Exception:
        with sync_lock:
            sync_state[platform] = dict(state, state='error')
        raise
    with sync_lock:
        sync_state[platform] = dict(
            state, state='ok', last_success_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
            count=result['synced'],
        )
    return result


def _sync_platform_data(platform, cfg):
    candidates = [
        Path(os.environ.get('STUDY_INBOX_COOKIES', '')),
        ROOT / cfg['cookies'],
    ]
    cookies = next((p for p in candidates if str(p) and p.is_file()), None)
    if cookies is None:
        raise HTTPException(400, f'{cfg["label"]} 未登录：缺少本地 cookie 文件')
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
        store.upsert_many(items)
        store.prune_completed()
    except sqlite3.Error:
        raise HTTPException(503, '同步写入失败，请稍后重试') from None
    return {'synced': len(items), 'platform': platform}



@app.get('/', include_in_schema=False)
def home():
    return RedirectResponse('/web/')


app.mount('/web', StaticFiles(directory=ROOT / 'web', html=True), name='web')
