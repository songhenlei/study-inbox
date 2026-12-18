import asyncio
import html as html_lib
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlencode, urlparse
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel
from core.paste import parse
from core.store import (
    DEVICE_TASK_TYPES,
    FIELDS,
    QUIZ_FILTER_SOURCES,
    ManualDeadlineConflict,
    ScheduleValidationError,
    Store,
    is_chapter_quiz_or_exercise,
    normalize_date_hint,
    normalize_due,
)
from core.timetable import _weeks, parse_json, parse_pdf, timetable_entries
from adapters.registry import ADAPTERS, describe as describe_adapters, is_platform_url
from server.agent_api import (
    LAN_PAIR_COOKIE,
    LAN_TOKEN_ENV_VAR,
    LAN_TOKEN_REL_PATH,
    TOKEN_ENV_VAR,
    TOKEN_HEADER,
    TOKEN_REL_PATH,
    _extract_request_token,
    _require_agent_write_auth,
    _resolve_agent_token,
    create_agent_router,
    has_valid_lan_cookie,
    is_https_request,
    is_loopback_request,
    lan_cookie_value,
    resolve_lan_token,
    verify_lan_token,
)
from server.agent_api_v2 import create_agent_v2_router
from server.device_sync import create_device_router

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / 'web'
DEMO_MODE = os.environ.get('STUDY_INBOX_DEMO') == '1'
db_path = os.environ.get('STUDY_INBOX_DB')
if DEMO_MODE and not db_path:
    raise RuntimeError('Use python -m server.demo to create an isolated demo database')
store = Store(db_path or ROOT / 'server' / 'tasks.sqlite3')
store.prune_non_homework_quizzes()
LOCAL_BROWSER_ORIGINS = (
    'http://127.0.0.1:8788',
    'http://localhost:8788',
    'http://127.0.0.1:8789',
    'http://localhost:8789',
)
LOCAL_HOSTS = frozenset({'127.0.0.1', 'localhost'})
_LAN_NETS = (
    ipaddress.IPv4Network('10.0.0.0/8'),
    ipaddress.IPv4Network('172.16.0.0/12'),
    ipaddress.IPv4Network('192.168.0.0/16'),
    ipaddress.IPv4Network('100.64.0.0/10'),  # Tailscale CGNAT
)
_TS_NET_RE = re.compile(
    r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.ts\.net$'
)
_HOST_HEADER_RE = re.compile(r'^([a-z0-9.-]+)(?::(\d{1,5}))?$')


def is_lan_mode() -> bool:
    return os.environ.get('STUDY_INBOX_LAN') == '1'


def is_private_or_tailscale_host(hostname: str) -> bool:
    host = (hostname or '').strip().lower()
    if not host:
        return False
    if host in LOCAL_HOSTS:
        return True
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        return bool(_TS_NET_RE.fullmatch(host))
    return any(ip in net for net in _LAN_NETS)


def is_allowed_host_header(host_header: str, *, lan_mode: bool) -> bool:
    raw = (host_header or '').strip().lower()
    if not raw:
        return False
    match = _HOST_HEADER_RE.fullmatch(raw)
    if not match:
        return False
    host, port_str = match.group(1), match.group(2)
    if port_str is not None:
        port = int(port_str)
        if not 1 <= port <= 65535:
            return False
    if not lan_mode:
        return host in LOCAL_HOSTS
    return is_private_or_tailscale_host(host)


def is_allowed_origin(origin: str, request_url, *, lan_mode: bool) -> bool:
    expected = f'{request_url.scheme}://{request_url.netloc}'
    if origin == expected or origin in LOCAL_BROWSER_ORIGINS:
        return True
    if not lan_mode:
        return False
    try:
        parsed = urlparse(origin)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {'http', 'https'}:
        return False
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        return False
    if not is_allowed_host_header(parsed.netloc, lan_mode=lan_mode):
        return False
    hostname = (parsed.hostname or '').lower()
    allowed_ports = {8788, 8789}
    if request_url.port is not None:
        allowed_ports.add(request_url.port)
    if port in allowed_ports:
        return True
    # Tailscale HTTPS Serve（默认 443 省略端口）
    return parsed.scheme == 'https' and port is None and hostname.endswith('.ts.net')


class LocalOrLanHostMiddleware:
    """默认仅放行 127.0.0.1/localhost；STUDY_INBOX_LAN=1 时额外放行私网 IPv4 与 Tailscale。"""

    def __init__(self, asgi_app):
        self.app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope['type'] in {'http', 'websocket'}:
            hosts = [v.decode('latin-1') for k, v in scope.get('headers', ()) if k.lower() == b'host']
            if len(hosts) != 1 or not is_allowed_host_header(hosts[0], lan_mode=is_lan_mode()):
                if scope['type'] == 'websocket':
                    await send({'type': 'websocket.close', 'code': 1008})
                    return
                response = PlainTextResponse('Invalid host header', status_code=400)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


app = FastAPI()


def _check_non_loopback_api_auth(request: Request, root: Path, *, lan_mode: bool) -> JSONResponse | None:
    # 首次非回环请求即确保本机 agent-token 文件生成，避免首用配对找不到令牌。
    expected_agent = _resolve_agent_token(root)
    provided_agent = _extract_request_token(request)
    if provided_agent is not None:
        if secrets.compare_digest(provided_agent.encode('utf-8'), expected_agent.encode('utf-8')):
            return None
        return JSONResponse(
            {'detail': {'code': 'forbidden', 'message': '同步令牌无效'}},
            status_code=403,
            headers={'Cache-Control': 'no-store'},
        )
    if lan_mode:
        cookie = (request.cookies.get(LAN_PAIR_COOKIE) or '').strip()
        if cookie:
            if has_valid_lan_cookie(request, root):
                return None
            return JSONResponse(
                {'detail': {'code': 'unauthorized', 'message': '局域网配对已失效，请重新打开配对链接或输入访问码'}},
                status_code=401,
                headers={'Cache-Control': 'no-store'},
            )
    return JSONResponse(
        {
            'detail': {
                'code': 'unauthorized',
                'message': f'非本机请求需要先完成局域网配对，或提供 {TOKEN_HEADER} / Authorization: Bearer <token>',
            }
        },
        status_code=401,
        headers={'Cache-Control': 'no-store'},
    )


def _check_browser_write_origin(request: Request) -> JSONResponse | None:
    origins = request.headers.getlist('origin')
    if origins:
        if len(origins) != 1 or not is_allowed_origin(origins[0], request.url, lan_mode=is_lan_mode()):
            return JSONResponse({'detail': '请从课帆的本机页面操作'}, status_code=403)
    else:
        site = request.headers.get('sec-fetch-site')
        if site not in {None, 'same-origin', 'none'}:
            return JSONResponse({'detail': '请从课帆的本机页面操作'}, status_code=403)
    return None


@app.middleware('http')
async def require_local_browser_origin(request: Request, call_next):
    path = request.url.path
    norm_path = path.rstrip('/')
    if DEMO_MODE and (norm_path == '/api/open' or path.startswith(('/api/login/', '/api/sync/'))):
        return JSONResponse({'detail': '演示模式不访问学习平台'}, status_code=403)
    if path.startswith('/api/') and request.method != 'OPTIONS':
        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            origin_err = _check_browser_write_origin(request)
            if origin_err is not None:
                return origin_err
        if norm_path != '/api/health' and not is_loopback_request(request):
            auth_resp = await run_in_threadpool(
                _check_non_loopback_api_auth, request, ROOT, lan_mode=is_lan_mode()
            )
            if auth_resp is not None:
                return auth_resp
            if norm_path == '/api/open' or path.startswith('/api/login/') or norm_path == '/api/agent/pairing':
                return JSONResponse({'detail': '该操作仅限电脑本机使用'}, status_code=403)
    response = await call_next(request)
    if path.startswith('/api/'):
        if DEMO_MODE:
            response.headers['X-Study-Inbox-Demo'] = '1'
        if is_lan_mode():
            response.headers['X-Study-Inbox-Assistant'] = '0'
    if path.startswith('/web/'):
        if request.query_params.get('v') and path.endswith(('.js', '.css')):
            response.headers.setdefault('Cache-Control', 'public, max-age=86400')
        elif path in ('/web/', '/web/index.html'):
            response.headers.setdefault('Cache-Control', 'no-cache')
    return response


app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(LOCAL_BROWSER_ORIGINS),
    allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    allow_headers=['Content-Type'],
)
app.add_middleware(LocalOrLanHostMiddleware)

Due = Annotated[str | None, AfterValidator(normalize_due)]
DueDateHint = Annotated[str | None, AfterValidator(normalize_date_hint)]
sync_lock = Lock()
sync_state: dict[str, dict] = {}

# 轻量只读响应缓存（按 Store 实例 + 写版本号 + SQLite/WAL 文件签名自动失效）
_read_cache_lock = Lock()
_read_cache: dict[str, tuple[tuple, bytes]] = {}

# 轻量 SSE 实时事件广播（本机/局域网多端同步完成或编辑后自动刷新，无需手动 F5）
_events_lock = Lock()
_event_rev = 0
_event_subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
MAX_SSE_SUBSCRIBERS = 32


def _db_file_sig(path_str: str) -> tuple[int, int, int, int]:
    try:
        st = os.stat(path_str)
        db_sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        db_sig = (0, 0)
    try:
        wst = os.stat(path_str + '-wal')
        wal_sig = (wst.st_mtime_ns, wst.st_size)
    except OSError:
        wal_sig = (0, 0)
    return db_sig + wal_sig


def _cached_json_bytes(name: str, builder, *, extra_key=None) -> tuple[bytes, int]:
    ver = getattr(store, 'version', 0)
    key = (id(store), ver, _db_file_sig(store.path), extra_key)
    with _read_cache_lock:
        hit = _read_cache.get(name)
        if hit is not None and hit[0] == key:
            return hit[1], ver
    data = builder()
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    with _read_cache_lock:
        _read_cache[name] = (key, raw)
    return raw, ver


def _notify_change(reason: str) -> int:
    global _event_rev
    payload = {'reason': reason, 'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
    with _events_lock:
        _event_rev += 1
        rev = _event_rev
        payload['rev'] = rev
        subs = list(_event_subscribers)
    for loop, queue in subs:
        def _push(q=queue, msg=payload):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass
        try:
            loop.call_soon_threadsafe(_push)
        except RuntimeError:
            pass
    return rev

class TaskInput(BaseModel):
    id: str | None = None
    source: Literal['chaoxing', 'yiban', 'yuketang', 'jw', 'mooc', 'manual']
    native_id: str | None = None
    type: Literal['homework', 'exam', 'course', 'notice']
    title: str
    course: str | None = None
    start_at: Due = None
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


@app.get('/api/revision')
def revision():
    with _events_lock:
        rev = _event_rev
    return {'rev': rev, 'store_version': getattr(store, 'version', 0)}


@app.get('/api/events')
async def events(request: Request, once: int = 0):
    """Server-Sent Events：任一平台同步或任务变更后即刻推送修订号给所有已打开页面（含局域网手机）。"""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue(maxsize=16)

    async def stream():
        with _events_lock:
            init_rev = _event_rev
            if not once and len(_event_subscribers) < MAX_SSE_SUBSCRIBERS:
                _event_subscribers.add((loop, queue))
        try:
            last_version = await run_in_threadpool(lambda: store.version)
            yield f'event: ready\ndata: {json.dumps({"rev": init_rev})}\n\n'
            if once:
                return
            idle = 0
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=1.0)
                    idle = 0
                    yield f'event: update\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n'
                except asyncio.TimeoutError:
                    idle += 1
                    # 同库的另一个实例（例如 LAN Python 与桌面网关，或两个 worker）
                    # 写入了数据：它们不会进入本进程的订阅队列，用持久化 revision 补发刷新。
                    current = await run_in_threadpool(lambda: store.version)
                    if current != last_version:
                        last_version = current
                        idle = 0
                        yield 'event: update\ndata: ' + json.dumps(
                            {"reason": "revision", "rev": current}, ensure_ascii=False
                        ) + '\n\n'
                    elif idle >= 25:
                        idle = 0
                        yield ': keepalive\n\n'
        finally:
            with _events_lock:
                _event_subscribers.discard((loop, queue))

    return StreamingResponse(
        stream(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no'},
    )


@app.get('/api/tasks')
def tasks(request: Request):
    raw, ver = _cached_json_bytes('tasks', store.list)
    etag = f'"t-{ver}-{len(raw)}"'
    if request.headers.get('if-none-match') == etag:
        return Response(status_code=304, headers={'ETag': etag})
    return Response(content=raw, media_type='application/json', headers={'ETag': etag})


def _grades_payload(*, include_ignored: bool):
    hidden = store.ignored()
    rows = store.list_scores(source='jw')

    def ignored(row):
        return ('score', f"jw|{row['course']}") in hidden

    if include_ignored:
        return [dict(row, ignored=ignored(row)) for row in rows]
    return [row for row in rows if not ignored(row)]


@app.get('/api/grades')
def grades(include_ignored: str | None = None):
    editing = include_ignored == '1'
    raw, _ = _cached_json_bytes(
        'grades', lambda: _grades_payload(include_ignored=editing), extra_key=editing,
    )
    return Response(content=raw, media_type='application/json', headers={'Cache-Control': 'no-store'})


@app.get('/api/academic-summary')
def academic_summary(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {
        'source': 'jw',
        'source_label': '教务官方',
        'summary': store.get_academic_summary('jw'),
    }


@app.get('/api/innovation-credits')
def innovation_credits(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return _innovation_credits_payload()


def _innovation_credits_payload():
    snapshot = store.list_innovation()
    state = sync_state.get('jw', {}).get('state')
    if state in ('needs_reauth', 'needs_vpn', 'error'):
        snapshot['status'] = state
    if snapshot['status'] == 'needs_reauth' and _sync_cookie_path(ADAPTERS['jw']) is None:
        snapshot['status'] = 'idle'
    return {'source': 'jw', **snapshot}


def _online_courses_payload():
    courses, generated_at = store.list_online_courses()
    return {'courses': courses, 'generated_at': generated_at}


@app.get('/api/online-courses')
def online_courses():
    raw, _ = _cached_json_bytes('online_courses', _online_courses_payload)
    return Response(content=raw, media_type='application/json', headers={'Cache-Control': 'no-store'})


@app.get('/api/timetable')
def timetable():
    raw, _ = _cached_json_bytes('timetable', lambda: timetable_entries(store.list_timetable()))
    return Response(content=raw, media_type='application/json', headers={'Cache-Control': 'no-store'})


@app.post('/api/timetable', status_code=201)
def add_timetable_entry(row: dict):
    try:
        res = store.add_timetable_entry(row)
        _notify_change('timetable')
        return res
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.patch('/api/timetable/{entry_id}')
def update_timetable_entry(entry_id: int, fields: dict):
    try:
        row = store.update_timetable_entry(entry_id, fields)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if row is None:
        raise HTTPException(404, '未找到这条课程记录')
    _notify_change('timetable')
    return row


@app.delete('/api/timetable/{entry_id}')
def delete_timetable_entry(entry_id: int):
    if not store.delete_timetable_entry(entry_id):
        raise HTTPException(404, '未找到这条课程记录')
    _notify_change('timetable')
    return {'deleted': True}


@app.get('/api/schedule')
def list_schedule(
    response: Response,
    date_from: Annotated[str | None, Query(alias='from')] = None,
    date_to: Annotated[str | None, Query(alias='to')] = None,
):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return store.list_schedule_events(date_from=date_from, date_to=date_to)
    except ScheduleValidationError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/schedule', status_code=201)
def create_schedule(payload: dict, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        saved = store.create_schedule_event(payload, source='manual')
    except ScheduleValidationError as exc:
        raise HTTPException(422, str(exc)) from None
    except sqlite3.Error:
        raise HTTPException(503, '日程保存失败，请稍后重试') from None
    _notify_change('schedule')
    return saved


@app.patch('/api/schedule/{event_id}')
def update_schedule(event_id: int, payload: dict, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        saved = store.update_schedule_event(event_id, payload)
    except ScheduleValidationError as exc:
        raise HTTPException(422, str(exc)) from None
    except sqlite3.Error:
        raise HTTPException(503, '日程保存失败，请稍后重试') from None
    if saved is None:
        raise HTTPException(404, '未找到这条日程')
    _notify_change('schedule')
    return saved


@app.delete('/api/schedule/{event_id}')
def delete_schedule(event_id: int, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        deleted = store.delete_schedule_event(event_id)
    except sqlite3.Error:
        raise HTTPException(503, '日程保存失败，请稍后重试') from None
    if not deleted:
        raise HTTPException(404, '未找到这条日程')
    _notify_change('schedule')
    return {'deleted': True}


@app.get('/api/calendar')
def calendar():
    today_key = datetime.now().date().isoformat()
    raw, _ = _cached_json_bytes('calendar', store.get_calendar, extra_key=today_key)
    return Response(content=raw, media_type='application/json', headers={'Cache-Control': 'no-store'})


@app.get('/api/term')
def get_term():
    return JSONResponse(store.get_term_with_calendar(), headers={'Cache-Control': 'no-store'})


@app.get('/api/device/overview')
def device_overview(request: Request, response: Response):
    _require_agent_write_auth(request, ROOT)
    response.headers['Cache-Control'] = 'no-store'
    exam_fields = ('id', 'title', 'course', 'start_at', 'due_at', 'status', 'url')
    try:
        with closing(store.connect()) as db:
            revision = store._read_db_revision(db)
        return {
            'ok': True,
            'revision': revision,
            'generated_at': datetime.now().isoformat(timespec='seconds'),
            'term': store.get_term_with_calendar(),
            'timetable': timetable_entries(store.list_timetable()),
            'schedule': store.list_schedule_events(),
            'exams': [
                {field: task[field] for field in exam_fields}
                for task in store.list() if task['type'] == 'exam' and task['start_at']
            ],
            'grades': _grades_payload(include_ignored=True),
            'academic_summary': academic_summary(response),
            'innovation_credits': innovation_credits(response),
            'online_courses': _online_courses_payload(),
        }
    except (sqlite3.Error, json.JSONDecodeError):
        raise HTTPException(503, '设备总览暂时无法读取，请稍后重试') from None


@app.put('/api/term')
def put_term(payload: dict):
    try:
        saved = store.set_term_settings(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except sqlite3.Error:
        raise HTTPException(503, '学期设置保存失败，请稍后重试') from None
    _notify_change('term')
    return JSONResponse(saved, headers={'Cache-Control': 'no-store'})


@app.delete('/api/timetable')
def clear_timetable():
    store.clear_timetable()
    _notify_change('timetable')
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
            try:
                data = json.loads(body)
            except (ValueError, RecursionError):
                raise HTTPException(422, '课表 JSON 格式有误') from None
            rows = parse_json(data)
        else:
            raise HTTPException(415, '请上传 PDF 或以 JSON 提交课表文本')
        if not 1 <= len(rows) <= 1000:
            raise ValueError('请提供 1–1000 条课表记录')
        imported = store.replace_timetable(rows, source='import')
        count = len(timetable_entries(imported))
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
    res = await run_in_threadpool(_import_timetable, request.headers.get('content-type', ''), bytes(body))
    _notify_change('timetable')
    return res


@app.post('/api/tasks', status_code=201)
def create(task: TaskCreateInput):
    approval = task.replace_manual_deadline
    try:
        saved = store.upsert(
            task.model_dump(exclude={'replace_manual_deadline'}),
            protect_manual_deadline=True,
            expected_deadline=(approval.due_at, approval.due_date_hint) if approval else None,
        )
        if saved is None:
            raise HTTPException(409, detail={'code': 'permanently_deleted'})
        _notify_change('tasks')
        return saved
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
    _notify_change('tasks')
    return result


@app.delete('/api/tasks/{task_id}')
def delete_task(task_id: str):
    removed = store.delete_task(task_id)
    _notify_change('tasks')
    return {'deleted': True, 'removed': removed}

@app.post('/api/import/paste')
def paste(body: PasteInput):
    return {'draft': parse(body.text)}

def _ics_text(text: str | None) -> str:
    return (text or '').replace('\r\n', '\n').replace('\r', '\n').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')


def _ics_fold(line: str) -> str:
    parts = []
    start = size = 0
    for i, char in enumerate(line):
        width = len(char.encode('utf-8'))
        if size + width > 75:
            parts.append(line[start:i])
            start, size = i, 1  # Continuation lines begin with one space.
        size += width
    parts.append(line[start:])
    return '\r\n '.join(parts)


_ICS_SHANGHAI_ZONE = (
    'BEGIN:VTIMEZONE', 'TZID:Asia/Shanghai', 'BEGIN:STANDARD',
    'DTSTART:19910915T020000', 'TZOFFSETFROM:+0800', 'TZOFFSETTO:+0800',
    'END:STANDARD', 'END:VTIMEZONE',
)


def _ics_url(url: str | None) -> str | None:
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parsed = urlparse(url)
        if parsed.scheme in ('http', 'https') and parsed.hostname:
            return url
    except ValueError:
        pass
    return None


@app.get('/api/export/schedule.ics')
def export_schedule():
    return _build_schedule_ics(store)


def _build_schedule_ics(store: Store) -> Response:
    timetable_rows = store.list_timetable()
    schedule_rows = store.list_schedule_events()
    fixed_exams: list[tuple[dict, datetime, datetime]] = []
    for row in store.list():
        if row['type'] != 'exam' or not row['start_at']:
            continue
        try:
            start_at = datetime.fromisoformat(normalize_due(row['start_at']))
        except ValueError:
            continue
        try:
            due = normalize_due(row['due_at'])
        except ValueError:
            due = None
        end_at = datetime.fromisoformat(due) if due else start_at
        if end_at <= start_at:
            end_at = start_at + timedelta(hours=2)
        fixed_exams.append((row, start_at, end_at))

    term = store.get_term_with_calendar()
    start = term['start'] if term['manual'] else term['calendar']['start'] or term['start']
    first = None
    times: list[time] = []
    duration = timedelta()
    if start:
        first = date.fromisoformat(start)
        first -= timedelta(days=first.weekday())
        try:
            times = [time.fromisoformat(value) for value in term['times']]
            duration = timedelta(minutes=term['duration'])
            if not times or duration <= timedelta():
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(409, '请先在学期设置里填写有效的上课时间和节次时长') from None
    elif timetable_rows or not (schedule_rows or fixed_exams):
        # 有课程需要按周展开、或当前没有任何可导出的日程/定时考试时，仍提示先配置学期起点。
        raise HTTPException(409, '请先在学期设置里填写开学第一周周一')

    lines = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Study Inbox//CN',
        'CALSCALE:GREGORIAN', 'X-WR-CALNAME:Study Inbox 日程表',
        *_ICS_SHANGHAI_ZONE,
    ]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')

    def event(uid, title, start_at, end_at, *, location=None, note=None, url=None, alarm=False):
        summary = _ics_text(title)
        lines.extend([
            'BEGIN:VEVENT', f'UID:{_ics_text(uid)}@study-inbox.local', f'DTSTAMP:{stamp}',
            f'DTSTART;TZID=Asia/Shanghai:{start_at:%Y%m%dT%H%M%S}',
            f'DTEND;TZID=Asia/Shanghai:{end_at:%Y%m%dT%H%M%S}', f'SUMMARY:{summary}',
        ])
        if location:
            lines.append(f'LOCATION:{_ics_text(location)}')
        if note:
            lines.append(f'DESCRIPTION:{_ics_text(note)}')
        safe_url = _ics_url(url)
        if safe_url:
            lines.append(f'URL:{safe_url}')
        if alarm:
            lines.extend(['BEGIN:VALARM', 'TRIGGER:-PT24H', 'ACTION:DISPLAY', f'DESCRIPTION:{summary}', 'END:VALARM'])
        lines.append('END:VEVENT')

    if first is not None:
        for row in timetable_rows:
            try:
                weeks = _weeks(row['weeks'])
            except ValueError:
                continue
            if row['end'] > len(times):
                raise HTTPException(409, '请先在学期设置里补全课程使用的节次时间')
            for week in weeks:
                day = first + timedelta(days=(week - 1) * 7 + row['day'] - 1)
                event(f"course-{row['id']}-{day:%Y%m%d}", row['name'],
                      datetime.combine(day, times[row['start'] - 1]),
                      datetime.combine(day, times[row['end'] - 1]) + duration,
                      location=row['room'], note='\n'.join(filter(None, (row['teacher'], row['note']))))

    for row in schedule_rows:
        event(f"schedule-{row['id']}", row['title'], datetime.fromisoformat(row['start_at']),
              datetime.fromisoformat(row['end_at']), location=row['location'], note=row['note'], alarm=True)

    for row, start_at, end_at in fixed_exams:
        event(f"task-{row['id']}", row['title'], start_at, end_at,
              note='\n'.join(filter(None, (row['course'], row['source'], row['url']))),
              url=row['url'], alarm=True)

    lines.append('END:VCALENDAR')
    return Response(
        content='\r\n'.join(map(_ics_fold, lines)) + '\r\n',
        media_type='text/calendar; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="study-inbox-schedule.ics"'},
    )


@app.get('/api/export/ics')
def export_ics():
    """导出为 iCalendar，可直接导入手机日历/Outlook。只导出有截止时间的条目。"""
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//Study Inbox//CN',
        'CALSCALE:GREGORIAN',
        'X-WR-CALNAME:Study Inbox',
        *_ICS_SHANGHAI_ZONE,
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
        summary = _ics_text(task.get('title'))
        course = task.get('course')
        if course:
            summary = f'{summary}（{_ics_text(course)}）'
        lines += [
            'BEGIN:VEVENT',
            f"UID:{_ics_text(task['id'])}@study-inbox.local",
            f'DTSTAMP:{now_stamp}',
            f'DTSTART;TZID=Asia/Shanghai:{stamp}',
            f'SUMMARY:{summary}',
            f"DESCRIPTION:{_ics_text(task.get('source'))} · {_ics_text(task.get('url'))}",
        ]
        safe_url = _ics_url(task.get('url'))
        if safe_url:
            lines.append(f'URL:{safe_url}')
        lines += [
            'BEGIN:VALARM',
            'TRIGGER:-PT24H',
            'ACTION:DISPLAY',
            f'DESCRIPTION:{summary}',
            'END:VALARM',
            'END:VEVENT',
        ]
    lines.append('END:VCALENDAR')
    body = '\r\n'.join(map(_ics_fold, lines)) + '\r\n'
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
            dict(item, owner=store.platform_owner(item['platform']), sync=sync_state.get(item['platform'], {'state': 'idle'}))
            for item in describe_adapters()
        ]

class IgnoreInput(BaseModel):
    kind: str | None = None
    task_id: str | None = None
    course: str | None = None
    source: str | None = None


@app.post('/api/delete')
def delete_item(body: IgnoreInput):
    """彻底删除单条任务或整门课程：删除数据行、移除已忽略条目并写入永久屏蔽。"""
    if body.task_id:
        removed = store.delete_task(body.task_id)
        _notify_change('delete')
        return {'deleted': True, 'removed': removed}
    if body.course and body.source:
        counts = store.delete_course(body.source, body.course)
        _notify_change('delete')
        return {'deleted': True, **counts}
    raise HTTPException(400, '需要 task_id，或 course 与 source')


def _visible_ignored():
    # 「已忽略」面板只支持恢复作业和课程，不能把课表指纹显示为单条作业。
    return [item for item in store.ignored_list() if item['kind'] not in ('timetable', 'score')]


@app.get('/api/ignore')
def list_ignored():
    return {'items': _visible_ignored()}


@app.post('/api/ignore')
def add_ignored(body: IgnoreInput):
    if body.kind == 'score':
        accepted = store.ignore('score', _score_ignore_ref(body.source, body.course))
    elif body.task_id:
        accepted = store.ignore('task', body.task_id)
    elif body.course and body.source:
        accepted = store.ignore('course', f'{body.source}|{body.course}')
    else:
        raise HTTPException(400, '需要 task_id，或 course 与 source')
    if not accepted:
        raise HTTPException(409, detail={'code': 'permanently_deleted'})
    _notify_change('ignore')
    return {'ignored': len(_visible_ignored())}


def _score_ignore_ref(source: str | None, course: str | None) -> str:
    if source != 'jw' or not course or not course.strip() or '\x00' in course:
        raise HTTPException(400, '忽略成绩需要教务来源和课程名')
    return f'jw|{course.strip()}'


@app.delete('/api/ignore')
def drop_ignored(task_id: str | None = None, course: str | None = None, source: str | None = None,
                 kind: str | None = None):
    if kind == 'score':
        removed = store.unignore('score', _score_ignore_ref(source, course))
    elif task_id:
        removed = store.unignore('task', task_id)
    elif course and source:
        removed = store.unignore('course', f'{source}|{course}')
    else:
        raise HTTPException(400, '需要 task_id，或 course 与 source')
    _notify_change('ignore')
    return {'removed': removed}


class OpenInput(BaseModel):
    platform: str
    url: str


@app.post('/api/open')
def open_in_app_browser(body: OpenInput):
    if body.platform not in ADAPTERS:
        raise HTTPException(404, '未知平台')
    if not is_platform_url(body.platform, body.url):
        raise HTTPException(400, '链接与平台不匹配')
    cookie_path = ROOT / ADAPTERS[body.platform]['cookies']
    if not cookie_path.is_file():
        raise HTTPException(409, '尚未登录该平台，请先在「设置」里完成登录')
    tmp = ROOT / '.cache' / 'tmp'
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / 'adapters' / 'open.py'), '--platform', body.platform, '--url', body.url],
            cwd=str(ROOT), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise HTTPException(502, '无法启动浏览器进程') from None
    try:
        code = proc.wait(timeout=0.8)
    except subprocess.TimeoutExpired:
        code = None
    if code is not None and code != 0:
        raise HTTPException(502, f'浏览器窗口没能打开（退出码 {code}）')
    return {'started': True, 'platform': body.platform}


_login_lock = Lock()
_login_processes: dict[str, subprocess.Popen] = {}
_login_errors = {
    2: '登录窗口已关闭，请重新打开并完成登录',
    3: '登录超时，请重新打开窗口并完成登录',
}


def _login_error(code: int) -> str:
    return _login_errors.get(
        code, f'登录窗口运行失败（退出码 {code}），请检查 Edge、安装依赖和平台网络后重试',
    )


@app.get('/api/login/{platform}/status')
def login_status(platform: str, attempt: int):
    with _login_lock:
        process = _login_processes.get(platform)
        if process is None or process.pid != attempt:
            raise HTTPException(404, '登录进程已失效，请重新登录')
        code = process.poll()
    if code is None:
        return {'state': 'waiting'}
    if code == 0:
        return {'state': 'succeeded'}
    return {'state': 'failed', 'detail': _login_error(code)}


@app.post('/api/login/{platform}')
def login_platform(platform: str):
    """启动本机登录窗口，短暂观察早退，之后由状态接口跟踪。"""
    cfg = ADAPTERS.get(platform)
    if cfg is None:
        raise HTTPException(404, f'unknown platform: {platform}')
    tmp = ROOT / '.cache' / 'tmp'
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    with _login_lock:
        previous = _login_processes.get(platform)
        if previous is not None and previous.poll() is None:
            return {'started': True, 'platform': platform, 'attempt': previous.pid}
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            process = subprocess.Popen(
                [sys.executable, str(ROOT / 'adapters' / 'login.py'), '--platform', platform,
                 '--minutes', '4'],
                cwd=str(ROOT), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            raise HTTPException(502, '无法启动登录窗口，请检查 Python 安装和目录权限') from None
        _login_processes[platform] = process
    try:
        code = process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        code = None
    if code not in (None, 0):
        raise HTTPException(502, _login_error(code))
    return {'started': True, 'platform': platform, 'attempt': process.pid}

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
            detail = str(exc.detail or '')
            if exc.status_code in (400, 401):
                err_state = 'needs_reauth'
            elif exc.status_code == 503 and ('校园网' in detail or '零信任' in detail):
                err_state = 'needs_vpn'
            else:
                err_state = 'error'
            sync_state[platform] = dict(state, state=err_state, error=detail)
        raise
    except Exception:
        with sync_lock:
            sync_state[platform] = dict(state, state='error')
        raise
    with sync_lock:
        sync_state[platform] = dict(
            state, state='ok', last_success_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
            count=result['synced'], skipped=result.get('skipped'),
        )
    _notify_change(f'sync:{platform}')
    return result


def _sync_cookie_path(cfg):
    candidates = [
        Path(os.environ.get('STUDY_INBOX_COOKIES', '')),
        ROOT / cfg['cookies'],
    ]
    return next((p for p in candidates if str(p) and p.is_file()), None)


def _sync_platform_data(platform, cfg):
    cookies = _sync_cookie_path(cfg)
    if cookies is None:
        raise HTTPException(400, f'{cfg["label"]}尚未连接，请点击该平台的「登录」，登录成功后会自动同步。')
    tmp = ROOT / '.cache' / 'tmp'
    env = os.environ.copy()
    env['TMP'] = env['TEMP'] = str(tmp)
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp) as directory:
            out = Path(directory) / 'tasks.json'
            err_path = Path(directory) / 'stderr.txt'
            # 不要把子进程的 stdout/stderr 接到管道：从桌面快捷方式启动的 pythonw worker
            # 下，子 Python 在初始化阶段 flush 管道会卡在 NtQueryInformationFile（已实测）。
            # 输出走文件，stdin 给 DEVNULL，避免继承 worker 的管道句柄。
            with open(err_path, 'wb') as err_file:
                proc = subprocess.run(
                    [sys.executable, str(ROOT / cfg['script']), '--cookies', str(cookies.resolve()), '--out', str(out)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_file,
                    timeout=900, cwd=str(ROOT), env=env,
                )
            if proc.returncode != 0:
                err = err_path.read_bytes().decode('utf-8', 'replace') if err_path.is_file() else ''
                if not err and getattr(proc, 'stderr', None):
                    raw_err = proc.stderr
                    err = raw_err.decode('utf-8', 'replace') if isinstance(raw_err, bytes) else str(raw_err)
                if 'NEEDS_REAUTH' in err:
                    raise HTTPException(401, f'{cfg["label"]} 登录已失效，请重新登录')
                if 'NEEDS_VPN' in err:
                    raise HTTPException(503, f'{cfg["label"]} 需要连接校园网或开启零信任（aTrust）后重试')
                if platform == 'chaoxing' and 'INCOMPLETE' in err:
                    raise HTTPException(503, '学习通同步不完整，已保留上次数据，请稍后重试')
                raise HTTPException(502, '适配器执行失败，请检查登录状态后重试')
            rows = json.loads(out.read_text(encoding='utf-8'))
        scores = None
        scores_complete = True
        online_courses_rows = None
        online_courses_complete = True
        timetable_rows = None
        calendar_data = None
        academic_summary_data = None
        innovation_data = None
        if isinstance(rows, dict):
            if platform == 'jw':
                academic_summary_data = rows.get('academic_summary')
                if 'innovation_complete' in rows:
                    raw_innovation = rows.get('innovation')
                    complete = (
                        rows['innovation_complete'] is True
                        and isinstance(raw_innovation, list)
                        and all(isinstance(row, dict) for row in raw_innovation)
                    )
                    status = rows.get('innovation_status')
                    innovation_data = {
                        'rows': raw_innovation if complete else [],
                        'complete': complete,
                        'fetched_at': rows.get('innovation_fetched_at'),
                        'status': status if status in ('needs_reauth', 'needs_vpn') else 'error',
                    }
            scores = rows.get('scores')
            scores_complete = rows.get('scores_complete', True) is True
            raw_online = rows.get('online_courses')
            online_courses_complete = rows.get('online_courses_complete', True) is True
            if raw_online is not None:
                if not isinstance(raw_online, list):
                    raise ValueError
                online_courses_rows = raw_online
            raw_tt = rows.get('timetable')
            if raw_tt is not None:
                if not isinstance(raw_tt, list):
                    raise ValueError
                if raw_tt:
                    timetable_rows = parse_json(raw_tt)
            raw_cal = rows.get('calendar')
            if raw_cal is not None:
                if not isinstance(raw_cal, dict):
                    raise ValueError
                if raw_cal.get('start'):
                    calendar_data = raw_cal
            # 允许只返回成绩/网课/课表/校历，但显式给出的 tasks 必须是列表。
            has_side_payload = (
                isinstance(scores, list)
                or isinstance(raw_online, list)
                or isinstance(raw_tt, list)
                or isinstance(raw_cal, dict)
                or innovation_data is not None
            )
            rows = rows.get('tasks', [] if has_side_payload else None)
        if not isinstance(rows, list):
            raise ValueError
        items = []
        for row in rows:
            if not isinstance(row, dict) or row.get('source') != platform or not row.keys() <= set(FIELDS):
                raise ValueError
            item = TaskInput.model_validate(row).model_dump()
            if (
                platform in QUIZ_FILTER_SOURCES
                and item['type'] == 'homework'
                and is_chapter_quiz_or_exercise(item.get('title'), item.get('due_at'))
            ):
                continue
            items.append(item)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, '同步超时（900 秒）') from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HTTPException(502, '适配器启动失败或输出无效') from None
    try:
        phone_owned = store.platform_owner(platform) == 'phone'
        if phone_owned:
            items = [item for item in items if item['type'] not in DEVICE_TASK_TYPES]
        if items:
            store.upsert_many(items)
            store.prune_completed()
        store.prune_expired_exams()
        if platform in QUIZ_FILTER_SOURCES:
            store.prune_non_homework_quizzes(platform)
        # 旧式列表、缺失或损坏的成绩块不覆盖缓存。完整的空列表可以清空本平台。
        if isinstance(scores, list):
            store.replace_scores(platform, scores, complete=scores_complete)
        if isinstance(online_courses_rows, list):
            store.replace_online_courses(platform, online_courses_rows, complete=online_courses_complete)
        if timetable_rows:
            store.replace_timetable(timetable_rows, source=platform)
        if calendar_data:
            store.set_calendar(calendar_data)
        if academic_summary_data is not None:
            store.save_academic_summary(platform, academic_summary_data)
        if innovation_data is not None:
            store.replace_innovation(platform, **innovation_data)
    except ValueError:
        raise HTTPException(502, '适配器输出无效') from None
    except sqlite3.Error:
        raise HTTPException(503, '同步写入失败，请稍后重试') from None
    result = {'synced': len(items), 'platform': platform}
    if phone_owned:
        result['skipped'] = 'phone_owned'
    return result



app.include_router(
    create_agent_router(
        get_store=lambda: store,
        get_root=lambda: ROOT,
        notify_change=lambda reason: _notify_change(reason),
    )
)
app.include_router(
    create_agent_v2_router(
        get_store=lambda: store,
        get_root=lambda: ROOT,
        notify_change=lambda reason: _notify_change(reason),
        get_innovation_credits=_innovation_credits_payload,
        export_schedule_ics=lambda: _build_schedule_ics(store),
        get_adapters=lambda: [
            {key: value for key, value in item.items() if key != 'owner'}
            for item in adapters_list()
        ],
    )
)


app.include_router(create_device_router(
    get_store=lambda: store, get_root=lambda: ROOT,
    notify_change=lambda reason: _notify_change(reason), task_model=TaskInput,
))


@app.get('/api/agent/pairing')
def agent_pairing(request: Request):
    """仅限电脑本机回环查看/复制同步令牌与局域网配对信息。"""
    if not is_loopback_request(request):
        raise HTTPException(403, '仅限电脑本机查看配对与同步令牌')
    agent_token = _resolve_agent_token(ROOT)
    agent_source = 'env' if os.environ.get(TOKEN_ENV_VAR, '').strip() else 'file'
    lan = is_lan_mode()
    lan_token = None
    lan_token_source = None
    lan_pair_urls: list[str] = []
    if lan:
        lan_token = resolve_lan_token(ROOT)
        lan_token_source = 'env' if os.environ.get(LAN_TOKEN_ENV_VAR, '').strip() else 'file'
        from server.launch import detect_lan_ipv4s

        port = request.url.port or 8789
        lan_pair_urls = [f'http://{ip}:{port}/web/?pair={lan_token}' for ip in detect_lan_ipv4s()]
    return JSONResponse(
        {
            'agent_token': agent_token,
            'agent_token_source': agent_source,
            'agent_token_file': TOKEN_REL_PATH,
            'lan_mode': lan,
            'lan_token': lan_token,
            'lan_token_source': lan_token_source,
            'lan_token_file': LAN_TOKEN_REL_PATH,
            'lan_pair_urls': lan_pair_urls,
        },
        headers={'Cache-Control': 'no-store'},
    )


@app.api_route('/api/assistant/{rest:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
def assistant_unavailable(rest: str):
    """纯 Python 服务不包含 Rust 网关内置 Agent，明确返回 501 避免前端把 404 误判为会话不存在。"""
    return JSONResponse(
        {
            'detail': {
                'code': 'assistant_unavailable',
                'message': '内置 Agent 仅在桌面网关可用',
            }
        },
        status_code=501,
        headers={'Cache-Control': 'no-store'},
    )


def _set_lan_pair_cookie(response: Response, request: Request, lan_token: str) -> None:
    response.set_cookie(
        key=LAN_PAIR_COOKIE,
        value=lan_cookie_value(lan_token),
        httponly=True,
        samesite='lax',
        secure=is_https_request(request),
        path='/',
    )


def _render_lan_pair_page(error: str | None = None, *, status_code: int = 401) -> HTMLResponse:
    error_html = (
        f'<p class="err" role="alert">{html_lib.escape(error)}</p>' if error else ''
    )
    body = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>课帆 CourseSail · 局域网配对</title>
  <style>
    :root {{ color-scheme: light dark; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif;
      background: #f5f6fa; color: #1c1c1e; min-height: 100vh; display: grid; place-items: center; padding: 20px; }}
    .card {{ width: min(420px, 100%); background: #fff; border-radius: 16px; padding: 24px;
      box-shadow: 0 8px 30px rgba(0,0,0,.08); box-sizing: border-box; }}
    h1 {{ margin: 0 0 8px; font-size: 20px; }}
    p {{ margin: 0 0 14px; font-size: 14px; line-height: 1.6; color: #525866; }}
    .err {{ background: #fff1f0; color: #b42318; border: 1px solid #fecdca; border-radius: 10px; padding: 10px 12px; }}
    label {{ display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; }}
    input {{ width: 100%; box-sizing: border-box; font-size: 15px; padding: 10px 12px; border: 1px solid #d0d5dd;
      border-radius: 10px; margin-bottom: 12px; background: #fff; color: #1c1c1e; }}
    button {{ width: 100%; border: 0; border-radius: 10px; padding: 11px 16px; font-size: 15px; font-weight: 600;
      background: #007aff; color: #fff; cursor: pointer; }}
    @media (prefers-color-scheme: dark) {{
      body {{ background: #111318; color: #f2f4f7; }}
      .card {{ background: #1c1f26; box-shadow: none; }}
      p {{ color: #98a2b3; }}
      input {{ background: #111318; color: #f2f4f7; border-color: #344054; }}
    }}
  </style>
</head>
<body>
  <main class="card">
    <h1>课帆 CourseSail · 需要配对</h1>
    <p>非本机设备访问电脑上的课程、作业与成绩前需要完成配对。请直接使用电脑端启动窗口显示的配对链接，或在下方输入访问码。</p>
    {error_html}
    <form method="post" action="/web/pair">
      <label for="pair-code">局域网访问码</label>
      <input id="pair-code" name="code" type="password" required autocomplete="off" placeholder="输入电脑端显示的访问码" autofocus>
      <button type="submit">完成配对</button>
    </form>
  </main>
</body>
</html>
"""
    return HTMLResponse(
        content=body,
        status_code=status_code,
        headers={
            'Cache-Control': 'no-store',
            'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff',
        },
    )


def _serve_web_entry(request: Request):
    if 'pair' in request.query_params:
        if not is_lan_mode() and not is_loopback_request(request):
            return _render_lan_pair_page('当前未开启局域网配对模式。', status_code=403)
        ok, expected = verify_lan_token(request.query_params.get('pair', ''), ROOT)
        if ok:
            resp = RedirectResponse('/web/', status_code=302)
            _set_lan_pair_cookie(resp, request, expected)
            resp.headers['Cache-Control'] = 'no-store'
            resp.headers['Referrer-Policy'] = 'no-referrer'
            return resp
        return _render_lan_pair_page('配对链接无效或已过期，请核对电脑端提示或手动输入访问码。', status_code=401)

    if is_loopback_request(request):
        return FileResponse(WEB_DIR / 'index.html', headers={'Cache-Control': 'no-cache'})

    provided_agent = _extract_request_token(request)
    if provided_agent is not None:
        expected_agent = _resolve_agent_token(ROOT)
        if secrets.compare_digest(provided_agent.encode('utf-8'), expected_agent.encode('utf-8')):
            return FileResponse(WEB_DIR / 'index.html', headers={'Cache-Control': 'no-cache'})
        return _render_lan_pair_page('同步令牌无效，请核对电脑端设置或启动窗口显示的令牌。', status_code=403)

    if is_lan_mode() and has_valid_lan_cookie(request, ROOT):
        return FileResponse(WEB_DIR / 'index.html', headers={'Cache-Control': 'no-cache'})

    if is_lan_mode():
        resolve_lan_token(ROOT)
    return _render_lan_pair_page(status_code=401)


@app.get('/', include_in_schema=False)
def home(request: Request):
    if 'pair' in request.query_params:
        return RedirectResponse('/web/?' + urlencode({'pair': request.query_params['pair']}), status_code=302)
    return RedirectResponse('/web/')


@app.get('/web', include_in_schema=False)
def web_redirect(request: Request):
    if 'pair' in request.query_params:
        return RedirectResponse('/web/?' + urlencode({'pair': request.query_params['pair']}), status_code=302)
    return RedirectResponse('/web/', status_code=302)


@app.get('/web/', include_in_schema=False)
def web_index(request: Request):
    return _serve_web_entry(request)


@app.get('/web/index.html', include_in_schema=False)
def web_index_html(request: Request):
    return _serve_web_entry(request)


@app.post('/web/pair', include_in_schema=False)
async def web_pair(request: Request):
    origin_err = _check_browser_write_origin(request)
    if origin_err is not None:
        return origin_err
    content_type = request.headers.get('content-type', '').partition(';')[0].strip().lower()
    wants_json = content_type == 'application/json'
    if not is_lan_mode() and not is_loopback_request(request):
        if wants_json:
            return JSONResponse({'detail': '当前未开启局域网配对模式'}, status_code=403, headers={'Cache-Control': 'no-store'})
        return _render_lan_pair_page('当前未开启局域网配对模式。', status_code=403)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 4096:
            return JSONResponse({'detail': '请求体过大'}, status_code=413)
        raw.extend(chunk)
    code = ''
    if wants_json:
        try:
            payload = json.loads(bytes(raw))
        except (ValueError, UnicodeError, RecursionError):
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get('code'), str):
            code = payload['code']
    else:
        parsed = parse_qs(bytes(raw).decode('utf-8', 'replace'), keep_blank_values=False)
        values = parsed.get('code') or parsed.get('pair') or []
        if values:
            code = values[0]
    ok, expected = await run_in_threadpool(verify_lan_token, code, ROOT)
    if ok:
        resp: Response = JSONResponse({'ok': True}) if wants_json else RedirectResponse('/web/', status_code=302)
        _set_lan_pair_cookie(resp, request, expected)
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['Referrer-Policy'] = 'no-referrer'
        return resp
    if wants_json:
        return JSONResponse(
            {'detail': '访问码不正确，请核对电脑端显示的配对链接或访问码'},
            status_code=401,
            headers={'Cache-Control': 'no-store'},
        )
    return _render_lan_pair_page('访问码不正确，请核对电脑端显示的配对链接或访问码。', status_code=401)


app.mount('/web', StaticFiles(directory=WEB_DIR, html=True), name='web')
