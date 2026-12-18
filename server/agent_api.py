"""Agent 可编辑课表/课程接口（/api/agent/v1）。

设计目标：
- 自描述（GET /api/agent/v1/manifest），不泄露 token；
- 扁平稳定 ID（GET /api/agent/v1/timetable）与课程聚合视图（GET /api/agent/v1/courses）；
- 默认预演（dry_run=true）、单事务原子提交（BEGIN IMMEDIATE）、乐观并发（expected_revision -> 409）；
- 本机回环免 token，非回环写请求强制 Bearer / X-Study-Inbox-Agent-Token 鉴权。
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
from pathlib import Path
from threading import Lock
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from core.store import (
    MAX_AGENT_OPERATIONS,
    AgentRevisionConflict,
    AgentValidationError,
    public_timetable_row,
)

AGENT_API_NAME = 'study-inbox-agent'
AGENT_API_VERSION = 'v1'
AGENT_BASE_PATH = '/api/agent/v1'
TOKEN_ENV_VAR = 'STUDY_INBOX_AGENT_TOKEN'
TOKEN_HEADER = 'X-Study-Inbox-Agent-Token'
TOKEN_REL_PATH = '.cache/agent-token'
LAN_TOKEN_ENV_VAR = 'STUDY_INBOX_LAN_TOKEN'
LAN_TOKEN_REL_PATH = '.cache/lan-token'
LAN_PAIR_COOKIE = 'coursesail_lan_pair'
BACKUP_REL_DIR = '.cache/tmp/agent-backups'
MAX_APPLY_BODY_BYTES = 2 * 1024 * 1024

_token_file_lock = Lock()
_lan_token_lock = Lock()


def _is_loopback_ip(raw: str) -> bool:
    host = (raw or '').strip()
    if host.startswith('[') and host.endswith(']'):
        host = host[1:-1]
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_loopback
    return ip.is_loopback


def _extract_host_without_port(host_header: str) -> str:
    raw = (host_header or '').strip().lower()
    if not raw:
        return ''
    if raw.startswith('['):
        end = raw.find(']')
        return raw[1:end] if end != -1 else ''
    return raw.split(':', 1)[0]


def is_loopback_request(request: Request) -> bool:
    """仅当 peer IP 与 Host 头均为本机回环（且无非回环转发头）时免 token。"""
    peer = request.client.host if request.client else ''
    if not _is_loopback_ip(peer):
        return False
    host = _extract_host_without_port(request.headers.get('host', ''))
    if host != 'localhost' and not _is_loopback_ip(host):
        return False
    if 'forwarded' in request.headers or 'x-forwarded-host' in request.headers:
        return False
    for value in request.headers.getlist('x-forwarded-for'):
        if not all(_is_loopback_ip(hop) for hop in value.split(',')):
            return False
    return True


def _resolve_agent_token(root: Path) -> str:
    env_token = os.environ.get(TOKEN_ENV_VAR, '').strip()
    if env_token:
        return env_token
    token_path = root / '.cache' / 'agent-token'
    with _token_file_lock:
        if token_path.is_file():
            existing = token_path.read_text(encoding='utf-8').strip()
            if existing:
                return existing
        token_path.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(32)
        token_path.write_text(generated + '\n', encoding='utf-8')
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
        return generated


def resolve_lan_token(root: Path) -> str:
    env_token = os.environ.get(LAN_TOKEN_ENV_VAR, '').strip()
    if env_token:
        return env_token
    token_path = root / '.cache' / 'lan-token'
    with _lan_token_lock:
        if token_path.is_file():
            existing = token_path.read_text(encoding='utf-8').strip()
            if existing:
                return existing
        token_path.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(24)
        token_path.write_text(generated + '\n', encoding='utf-8')
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
        return generated


def lan_cookie_value(lan_token: str) -> str:
    return hmac.new(lan_token.encode('utf-8'), b'coursesail-lan-pair-v1', hashlib.sha256).hexdigest()


def verify_lan_token(candidate: str, root: Path) -> tuple[bool, str]:
    expected = resolve_lan_token(root)
    token = (candidate or '').strip()
    if not token:
        return False, expected
    return secrets.compare_digest(token.encode('utf-8'), expected.encode('utf-8')), expected


def has_valid_lan_cookie(request: Request, root: Path) -> bool:
    cookie = (request.cookies.get(LAN_PAIR_COOKIE) or '').strip()
    if not cookie:
        return False
    expected = lan_cookie_value(resolve_lan_token(root))
    return secrets.compare_digest(cookie.encode('utf-8'), expected.encode('utf-8'))


def is_https_request(request: Request) -> bool:
    if request.url.scheme == 'https':
        return True
    proto = request.headers.get('x-forwarded-proto', '')
    return proto.split(',', 1)[0].strip().lower() == 'https'


def _extract_request_token(request: Request) -> str | None:
    direct = request.headers.get(TOKEN_HEADER)
    if direct is not None and direct.strip():
        return direct.strip()
    auth = request.headers.get('authorization')
    if auth:
        scheme, _, value = auth.strip().partition(' ')
        if scheme.lower() == 'bearer' and value.strip():
            return value.strip()
    return None


def _require_agent_write_auth(request: Request, root: Path) -> None:
    if is_loopback_request(request):
        return
    # 首次非回环请求时即确保本地 token 文件已生成，避免首次配对时文件不存在。
    expected = _resolve_agent_token(root)
    provided = _extract_request_token(request)
    if not provided:
        raise HTTPException(
            401,
            detail={
                'code': 'unauthorized',
                'message': f'非本机回环请求需要提供 {TOKEN_HEADER} 或 Authorization: Bearer <token>',
            },
        )
    if not secrets.compare_digest(provided.encode('utf-8'), expected.encode('utf-8')):
        raise HTTPException(
            403,
            detail={
                'code': 'forbidden',
                'message': 'Agent Token 无效',
            },
        )


def _build_courses(entries: list[dict], *, name: str | None = None, kch: str | None = None) -> list[dict]:
    name_filter = name.strip() if isinstance(name, str) and name.strip() else None
    kch_filter = kch.strip() if isinstance(kch, str) and kch.strip() else None
    grouped: dict[tuple[str, str | None], list[dict]] = {}
    for entry in entries:
        entry_kch = entry.get('kch') or None
        if name_filter is not None and entry['name'] != name_filter:
            continue
        if kch_filter is not None and entry_kch != kch_filter:
            continue
        key = (entry['name'], entry_kch)
        grouped.setdefault(key, []).append(entry)

    courses: list[dict] = []
    for (course_name, course_kch) in sorted(grouped.keys(), key=lambda item: (item[0], item[1] or '')):
        group_rows = grouped[(course_name, course_kch)]
        teachers: list[str] = []
        sources: list[str] = []
        credit: str | None = None
        slots: list[dict] = []
        for row in group_rows:
            teacher = (row.get('teacher') or '').strip()
            if teacher and teacher not in teachers:
                teachers.append(teacher)
            src = row.get('source') or ''
            if src and src not in sources:
                sources.append(src)
            if credit is None and row.get('credit') not in (None, ''):
                credit = row['credit']
            slots.append({
                'id': row['id'],
                'day': row['day'],
                'start': row['start'],
                'end': row['end'],
                'weeks': row['weeks'],
                'week_numbers': row['week_numbers'],
                'room': row['room'],
                'teacher': row['teacher'],
                'source': row['source'],
                'credit': row['credit'],
            })
        courses.append({
            'name': course_name,
            'kch': course_kch,
            'credit': credit,
            'teachers': teachers,
            'sources': sources,
            'entry_ids': [row['id'] for row in group_rows],
            'entry_count': len(group_rows),
            'slots': slots,
        })
    return courses


def build_manifest() -> dict:
    return {
        'api': AGENT_API_NAME,
        'version': AGENT_API_VERSION,
        'base_path': AGENT_BASE_PATH,
        'description': 'Study Inbox Agent 可编辑课表与课程接口：自描述、默认预演、单事务原子提交、乐观并发控制。',
        'auth': {
            'read': {
                'mode': 'loopback_or_token_or_lan_cookie',
                'loopback_exempt': True,
                'token_required_remote': True,
                'note': '本机回环免 token；非回环读取需要有效 Agent Token 或局域网配对 Cookie。',
            },
            'write': {
                'loopback_exempt': True,
                'loopback_rule': '仅当请求 peer IP 与 Host 头均为回环地址（127.0.0.1 / ::1 / localhost）且无非回环 X-Forwarded-For 时免 token。',
                'headers': [TOKEN_HEADER, 'Authorization: Bearer <token>'],
                'token_env': TOKEN_ENV_VAR,
                'token_file': TOKEN_REL_PATH,
                'token_precedence': [TOKEN_ENV_VAR, TOKEN_REL_PATH],
                'auto_generate_file': True,
                'error_statuses': {'missing_token': 401, 'invalid_token': 403},
            },
        },
        'revision': {
            'source': 'store.version',
            'also_available_at': '/api/revision (store_version)',
            'semantics': (
                '每次成功写入（含现有 /api/timetable 与 /api/agent/v1/timetable/apply）后 revision 递增；'
                'dry_run=true 或校验失败不会修改 revision，也不会触发 SSE。'
                '提交 apply 时传入 expected_revision，若与当前 revision 不一致将返回 HTTP 409 并附带当前 revision。'
            ),
            'sse_event': {'endpoint': '/api/events', 'reason': 'timetable'},
        },
        'source_semantics': {
            'manual': '通过 add / upsert(新建) 添加的记录 source 固定为 manual，在教务同步或 PDF/JSON 导入时持久保留。',
            'synced_or_imported': (
                'source 为 jw / import 等非 manual 记录：直接 update 后仍可能被下一次同步/导入覆盖；'
                'delete 或 delete_course 删除非 manual 记录时会写入 ignored(kind=timetable) 指纹，防止后续同步复活。'
                '若要长期保留修改结果，建议在同一批次中 delete 原记录并 add 一条 manual 记录。'
            ),
        },
        'defaults': {
            'dry_run': True,
            'max_operations': MAX_AGENT_OPERATIONS,
            'backup_dir': BACKUP_REL_DIR,
            'backup_enabled': True,
        },
        'endpoints': {
            'manifest': {
                'method': 'GET',
                'path': f'{AGENT_BASE_PATH}/manifest',
                'description': '返回本接口契约、字段规范、操作列表、错误码与 curl 示例（永不返回 token）。',
            },
            'timetable': {
                'method': 'GET',
                'path': f'{AGENT_BASE_PATH}/timetable',
                'query': {
                    'name': '可选，按课程名精确过滤',
                    'kch': '可选，按课程代码精确过滤',
                    'source': '可选，按来源（manual/jw/import）过滤',
                    'day': '可选，按星期（1–7）过滤',
                },
                'response': {'revision': 'int', 'count': 'int', 'entries': '扁平数据库行数组（每行含稳定 id 与 week_numbers）'},
            },
            'courses': {
                'method': 'GET',
                'path': f'{AGENT_BASE_PATH}/courses',
                'query': {
                    'name': '可选，按课程名精确过滤',
                    'kch': '可选，按课程代码精确过滤',
                },
                'response': {
                    'revision': 'int',
                    'count': 'int',
                    'courses': '按 (name, kch) 聚合的课程数组（含 credit/teachers/sources/entry_ids/entry_count/slots）；无匹配返回空数组',
                },
            },
            'apply': {
                'method': 'POST',
                'path': f'{AGENT_BASE_PATH}/timetable/apply',
                'request_body': {
                    'dry_run': 'bool，默认 true（只校验并返回预计变更，不写库）；显式传 false 才原子提交',
                    'expected_revision': 'int | null，可选；与当前 revision 不一致时返回 409',
                    'operations': f'非空操作数组（1–{MAX_AGENT_OPERATIONS} 条），按顺序校验与执行',
                },
                'response': {
                    'ok': 'bool',
                    'dry_run': 'bool',
                    'applied': 'bool',
                    'revision': 'int',
                    'previous_revision': 'int',
                    'backup_path': 'string | null（仅 dry_run=false 时生成快照路径）',
                    'summary': {'operations': 'int', 'added': 'int', 'updated': 'int', 'deleted': 'int', 'ignored_recorded': 'int'},
                    'results': '每条操作的执行结果（index/client_ref/op/status/id/ids/before/after）',
                },
            },
        },
        'fields': {
            'id': {'type': 'int', 'writable': False, 'description': '数据库稳定主键 ID'},
            'day': {'type': 'int | string', 'writable': True, 'required_on_add': True, 'description': '星期 1–7（1=周一），也接受 周一..周日 / 星期一..星期天'},
            'start': {'type': 'int', 'writable': True, 'required_on_add': True, 'range': [1, 12], 'description': '开始节次（1–12）'},
            'end': {'type': 'int', 'writable': True, 'required_on_add': False, 'range': [1, 12], 'description': '结束节次（1–12，>= start；add 省略时默认等于 start）'},
            'name': {'type': 'string', 'writable': True, 'required_on_add': True, 'max_length': 256, 'description': '课程名（会自动去除末尾装饰符 ★☆◇◆●○）'},
            'weeks': {
                'type': 'string',
                'writable': True,
                'required_on_add': True,
                'description': '上课周次表达式（1–53 周）',
                'examples': ['1-16周', '3-14周,18周', '1-16周(双)', '1-15周(单)', '第5周', '每周', '单周', '双周'],
            },
            'room': {'type': 'string', 'writable': True, 'required_on_add': False, 'default': '', 'description': '教室/地点'},
            'teacher': {'type': 'string', 'writable': True, 'required_on_add': False, 'default': '', 'description': '任课教师'},
            'kch': {'type': 'string | null', 'writable': True, 'required_on_add': False, 'default': None, 'description': '课程代码（空串归一化为 null）'},
            'credit': {'type': 'string | number | null', 'writable': True, 'required_on_add': False, 'default': None, 'description': '学分（数字自动转为字符串存储）'},
            'source': {'type': 'string', 'writable': False, 'description': '来源标记（manual / jw / import 等）'},
            'updated_at': {'type': 'string | null', 'writable': False, 'description': '北京时间 ISO 时间戳'},
            'week_numbers': {'type': 'list[int]', 'writable': False, 'description': '由 weeks 解析出的上课周数字数组'},
        },
        'operations': [
            {
                'op': 'add',
                'description': '新增一条人工课表记录（source 固定为 manual，同步时持久保留）。',
                'schema': {'op': 'add', 'entry': '{day, start, end?, name, weeks, room?, teacher?, kch?, credit?}', 'client_ref?': 'string'},
                'dry_run_status': 'would_add',
                'apply_status': 'added',
            },
            {
                'op': 'update',
                'description': '按稳定 id 局部更新单条课表记录。',
                'schema': {'op': 'update', 'id': 'int (>0)', 'fields': '{至少一个可写字段}', 'client_ref?': 'string'},
                'dry_run_status': 'would_update',
                'apply_status': 'updated',
            },
            {
                'op': 'delete',
                'description': '按稳定 id 删除单条记录；非 manual 记录自动写入 ignored 指纹，防止后续同步复活。',
                'schema': {'op': 'delete', 'id': 'int (>0)', 'client_ref?': 'string'},
                'dry_run_status': 'would_delete',
                'apply_status': 'deleted',
            },
            {
                'op': 'upsert',
                'description': '按 match 条件匹配唯一记录：0 条匹配则新增 manual 行；1 条匹配则更新；多条匹配报 422 ambiguous_match（拒绝猜测）。',
                'schema': {'op': 'upsert', 'match': '{day/start/end/name/weeks/room/teacher/kch/credit/source}', 'entry': '{...}', 'client_ref?': 'string'},
                'dry_run_status': 'would_add | would_update',
                'apply_status': 'added | updated',
            },
            {
                'op': 'update_course',
                'description': '更新指定课程的所有行（按 name 匹配；提供非空 kch 时同时限定 kch）。无匹配报 422 not_found。',
                'schema': {'op': 'update_course', 'name': 'string', 'kch?': 'string | null', 'fields': '{至少一个可写字段}', 'client_ref?': 'string'},
                'dry_run_status': 'would_update',
                'apply_status': 'updated',
            },
            {
                'op': 'delete_course',
                'description': '删除指定课程的所有行（按 name 匹配；提供非空 kch 时同时限定 kch）；非 manual 行自动写入 ignored 指纹。无匹配报 422 not_found。',
                'schema': {'op': 'delete_course', 'name': 'string', 'kch?': 'string | null', 'client_ref?': 'string'},
                'dry_run_status': 'would_delete',
                'apply_status': 'deleted',
            },
        ],
        'error_codes': {
            'unauthorized': {'status': 401, 'description': '非回环写请求缺少 Agent Token'},
            'forbidden': {'status': 403, 'description': '非回环写请求提供的 Agent Token 无效'},
            'revision_conflict': {'status': 409, 'description': 'expected_revision 与当前 revision 不一致'},
            'invalid_request': {'status': 422, 'description': '请求体或操作结构不合法'},
            'empty_operations': {'status': 422, 'description': 'operations 为空数组'},
            'too_many_operations': {'status': 422, 'description': f'operations 数量超过上限（{MAX_AGENT_OPERATIONS}）'},
            'unknown_op': {'status': 422, 'description': '不支持的 op 名称'},
            'unknown_fields': {'status': 422, 'description': '包含未定义或不可写字段'},
            'empty_fields': {'status': 422, 'description': 'fields 为空对象'},
            'validation_error': {'status': 422, 'description': '字段值校验失败（星期/节次/周次/课程名等）'},
            'not_found': {'status': 422, 'description': '指定的 id 或课程不存在'},
            'ambiguous_match': {'status': 422, 'description': 'upsert 的 match 条件匹配到多条记录'},
            'db_error': {'status': 503, 'description': 'SQLite 写入异常（已整批回滚）'},
        },
        'examples': {
            'read_timetable': 'curl -s http://127.0.0.1:8789/api/agent/v1/timetable',
            'read_courses': 'curl -s http://127.0.0.1:8789/api/agent/v1/courses',
            'dry_run': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":true,"expected_revision":0,"operations":[{"op":"add","client_ref":"new-1",'
                '"entry":{"day":1,"start":1,"end":2,"name":"离散数学","weeks":"1-16周","room":"2-N201","teacher":"王老师","credit":"3.0"}}]}\''
            ),
            'add': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":false,"expected_revision":0,"operations":[{"op":"add","client_ref":"add-math",'
                '"entry":{"day":1,"start":1,"end":2,"name":"离散数学","weeks":"1-16周","room":"2-N201","teacher":"王老师","credit":"3.0"}}]}\''
            ),
            'update': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":false,"expected_revision":1,"operations":[{"op":"update","id":1,"fields":{"room":"2-N305","weeks":"1-14周"}}]}\''
            ),
            'delete': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v1/timetable/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":false,"expected_revision":2,"operations":[{"op":"delete","id":1}]}\''
            ),
            'remote_with_token': (
                'curl -s -X POST http://<LAN_OR_TAILSCALE_HOST>:8789/api/agent/v1/timetable/apply '
                f'-H "Content-Type: application/json" -H "{TOKEN_HEADER}: <TOKEN>" '
                '-d \'{"dry_run":true,"operations":[{"op":"update_course","name":"线性代数","fields":{"teacher":"李老师"}}]}\''
            ),
        },
    }


def create_agent_router(
    *,
    get_store: Callable[[], object],
    get_root: Callable[[], Path],
    notify_change: Callable[[str], int],
) -> APIRouter:
    router = APIRouter(prefix=AGENT_BASE_PATH, tags=['agent-v1'])

    @router.get('/manifest')
    def agent_manifest():
        return JSONResponse(build_manifest(), headers={'Cache-Control': 'no-store'})

    @router.get('/timetable')
    def agent_timetable(
        name: str | None = None,
        kch: str | None = None,
        source: str | None = None,
        day: int | None = None,
    ):
        st = get_store()
        revision = getattr(st, 'version', 0)
        entries = [public_timetable_row(r) for r in st.list_timetable()]
        if name is not None and name.strip():
            target_name = name.strip()
            entries = [e for e in entries if e['name'] == target_name]
        if kch is not None and kch.strip():
            target_kch = kch.strip()
            entries = [e for e in entries if (e.get('kch') or None) == target_kch]
        if source is not None and source.strip():
            target_source = source.strip()
            entries = [e for e in entries if e.get('source') == target_source]
        if day is not None:
            entries = [e for e in entries if e.get('day') == day]
        return JSONResponse(
            {'revision': revision, 'count': len(entries), 'entries': entries},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/courses')
    def agent_courses(name: str | None = None, kch: str | None = None):
        st = get_store()
        revision = getattr(st, 'version', 0)
        entries = [public_timetable_row(r) for r in st.list_timetable()]
        courses = _build_courses(entries, name=name, kch=kch)
        return JSONResponse(
            {'revision': revision, 'count': len(courses), 'courses': courses},
            headers={'Cache-Control': 'no-store'},
        )

    @router.post('/timetable/apply')
    async def agent_timetable_apply(request: Request):
        root = get_root()
        _require_agent_write_auth(request, root)

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_APPLY_BODY_BYTES:
                raise HTTPException(
                    413,
                    detail={'code': 'payload_too_large', 'message': '请求体过大（上限 2 MB）'},
                )
            body.extend(chunk)

        try:
            payload = json.loads(bytes(body)) if body else None
        except (ValueError, RecursionError):
            raise HTTPException(
                422,
                detail={'code': 'invalid_request', 'message': '请求体不是合法 JSON'},
            ) from None

        if not isinstance(payload, dict):
            raise HTTPException(
                422,
                detail={'code': 'invalid_request', 'message': '请求体必须是 JSON 对象'},
            )

        unknown_top = sorted(set(payload.keys()) - {'dry_run', 'expected_revision', 'operations'})
        if unknown_top:
            raise HTTPException(
                422,
                detail={
                    'code': 'unknown_fields',
                    'message': f'请求体包含不支持的字段：{", ".join(unknown_top)}',
                    'unknown_fields': unknown_top,
                },
            )

        dry_run = payload.get('dry_run', True)
        if not isinstance(dry_run, bool):
            raise HTTPException(
                422,
                detail={'code': 'invalid_request', 'message': 'dry_run 必须是布尔值 true 或 false'},
            )

        expected_revision = payload.get('expected_revision', None)
        if expected_revision is not None:
            if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
                raise HTTPException(
                    422,
                    detail={'code': 'invalid_request', 'message': 'expected_revision 必须是非负整数或 null'},
                )

        if 'operations' not in payload:
            raise HTTPException(
                422,
                detail={'code': 'invalid_request', 'message': '缺少必填字段 operations'},
            )
        operations = payload['operations']

        st = get_store()
        backup_dir = root / '.cache' / 'tmp' / 'agent-backups'
        try:
            result = await run_in_threadpool(
                st.apply_timetable_operations,
                operations,
                dry_run=dry_run,
                expected_revision=expected_revision,
                backup_dir=backup_dir,
                root_dir=root,
            )
        except AgentRevisionConflict as exc:
            raise HTTPException(
                409,
                detail={
                    'code': 'revision_conflict',
                    'message': str(exc),
                    'expected_revision': exc.expected_revision,
                    'current_revision': exc.current_revision,
                    'revision': exc.current_revision,
                },
            ) from None
        except AgentValidationError as exc:
            raise HTTPException(422, detail=exc.to_detail()) from None
        except sqlite3.Error:
            raise HTTPException(
                503,
                detail={'code': 'db_error', 'message': '课表写入失败，已回滚，请稍后重试'},
            ) from None

        if result.get('applied'):
            notify_change('timetable')
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    return router
