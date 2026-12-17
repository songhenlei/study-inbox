"""Agent 全量可编辑接口（/api/agent/v2）。

设计目标：
- 保留 /api/agent/v1 完全不变，新增 /api/agent/v2 覆盖课表/课程/日程/任务/忽略/永久屏蔽/学期设置全量编辑面；
- 成绩、网课章节进度、平台凭据与同步状态严格只读；
- 自描述（GET /api/agent/v2/manifest），永不泄露 token；
- 统一跨资源原子批处理（POST /api/agent/v2/apply）：默认 dry_run=true、单事务 BEGIN IMMEDIATE、
  持久化 revision 乐观并发控制（409）、落盘前自动备份快照、回环免 token / 非回环强鉴权。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from core.paste import parse as parse_paste_text
from core.store import (
    DEFAULT_TERM_DURATION,
    DEFAULT_TERM_TIMES,
    MAX_AGENT_OPERATIONS,
    AgentRevisionConflict,
    AgentValidationError,
    public_timetable_row,
)
from server.agent_api import (
    AGENT_API_NAME,
    BACKUP_REL_DIR,
    MAX_APPLY_BODY_BYTES,
    TOKEN_ENV_VAR,
    TOKEN_HEADER,
    TOKEN_REL_PATH,
    _build_courses,
    _require_agent_write_auth,
)

AGENT_V2_VERSION = 'v2'
AGENT_V2_BASE_PATH = '/api/agent/v2'


def build_v2_manifest() -> dict:
    return {
        'api': AGENT_API_NAME,
        'version': AGENT_V2_VERSION,
        'base_path': AGENT_V2_BASE_PATH,
        'description': (
            'Study Inbox Agent v2 全量可编辑接口：覆盖课表、课程、日程事件、作业/考试/通知任务、忽略列表（含课表指纹和成绩显隐偏好）、'
            '永久屏蔽与学期/节次设置；成绩、创新创业/二课学分、网课章节进度、平台登录与同步严格只读。'
        ),
        'auth': {
            'read': {
                'mode': 'host_middleware',
                'token_required': False,
                'note': 'GET 接口与纯计算 POST /tasks/parse 沿用现有 Host 中间件策略（默认仅本机，STUDY_INBOX_LAN=1 时放行私网与 Tailscale）。',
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
            'source': 'meta.store_revision (synced with store.version)',
            'persistent': True,
            'also_available_at': '/api/revision (store_version)',
            'semantics': (
                'revision 持久化保存在 SQLite meta.store_revision，worker 重启不归零。'
                '每次成功写入递增 1；dry_run=true 或校验失败不递增 revision、不建备份、不推 SSE。'
                '调用 POST /api/agent/v2/apply 时传入 expected_revision，冲突返回 HTTP 409 并附带当前 revision。'
            ),
            'sse_endpoint': '/api/events',
        },
        'sync_semantics': {
            'manual_timetable': 'timetable.add / timetable.upsert(新建) / timetable.replace_with_manual / timetable.import_text(append_manual) 写入 source=manual，同步时持久保留。',
            'synced_timetable': '非 manual 排课直接 update 会在结果中标记 sync_overwrite_risk=true，下次同步可能覆盖；永久自定义请使用 timetable.replace_with_manual。删除非 manual 排课会写 ignored(kind=timetable) 防复活，可用 ignore.remove 恢复指纹。',
            'manual_task': 'task.add / task.upsert(新建) 写入 source=manual，平台同步不会覆盖（但到期已完成的 homework/notice 与超 7 天考试仍受常规 prune 规则约束）。',
            'synced_task': (
                '允许修改非 manual 任务的全部可写字段；结果中会标记 sync_overwrite_risk=true。'
                '注意：下次同平台同步可能覆盖 title/course/start_at/due_at/due_date_hint 等平台字段；'
                '仅 status=done（系统自动记录 confirmed_at）会被同步保留。'
                '如需长期保留自定义内容，建议先 task.ignore（或 ignore.add）隐藏原条，再 task.add 新建一条 manual 任务。'
            ),
            'term_settings': '学期/节次设置存在 meta.term_settings，与 jw 同步的 calendar_start/end/weeks 分离，互不覆盖。',
            'schedule': 'HTTP /api/schedule 写入 source=manual；schedule.add 写入 source=agent。日程不参与平台同步，时间重叠不禁止。',
        },
        'readonly_resources': [
            {'resource': 'grades (course_scores)', 'endpoint': f'{AGENT_V2_BASE_PATH}/grades', 'reason': '官方客观成绩记录，禁止 Agent 写入；kind=score 仅修改显隐偏好'},
            {'resource': 'innovation_credits', 'endpoint': f'{AGENT_V2_BASE_PATH}/innovation-credits', 'reason': '教务创新创业/二课学分同步快照，禁止 Agent 写入'},
            {'resource': 'online_courses progress', 'endpoint': f'{AGENT_V2_BASE_PATH}/online-courses', 'reason': '平台网课章节与完成进度，守住不代刷底线；仅可通过 ignore/deleted 控制整门课显隐'},
            {'resource': 'adapters / cookies / login / open / sync', 'endpoint': f'{AGENT_V2_BASE_PATH}/adapters', 'reason': '仅暴露登录布尔与同步状态，绝不暴露 cookie/token 或触发外部浏览器/同步'},
        ],
        'defaults': {
            'dry_run': True,
            'max_operations': MAX_AGENT_OPERATIONS,
            'max_body_bytes': MAX_APPLY_BODY_BYTES,
            'backup_dir': BACKUP_REL_DIR,
            'backup_enabled': True,
            'term_times': list(DEFAULT_TERM_TIMES),
            'term_duration': DEFAULT_TERM_DURATION,
        },
        'endpoints': {
            'manifest': {'method': 'GET', 'path': f'{AGENT_V2_BASE_PATH}/manifest', 'writable': False, 'description': '返回 v2 自描述契约（永不泄露 token）。'},
            'state': {'method': 'GET', 'path': f'{AGENT_V2_BASE_PATH}/state', 'writable': False, 'description': '返回当前 revision、各表计数（含 schedule_count）与 calendar/term 概览。'},
            'timetable': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/timetable',
                'writable': False,
                'query': {'name': '按课程名精确过滤', 'kch': '按课程代码精确过滤', 'source': '按来源过滤', 'day': '按星期 1–7 过滤', 'include_ignored': 'bool，为 true 时附带 ignored_fingerprints'},
                'response': {'revision': 'int', 'count': 'int', 'entries': '扁平课表行数组'},
            },
            'schedule': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/schedule',
                'writable': False,
                'response': {'revision': 'int', 'count': 'int', 'events': '日程事件数组（按 start_at、id 排序）'},
            },
            'schedule_ics': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/schedule.ics',
                'writable': False,
                'description': '导出整学期排课、日程事件与固定时间考试。缺学期或节次配置时返回 409，detail 为中文字符串。',
                'response': {'content_type': 'text/calendar; charset=utf-8', 'filename': 'study-inbox-schedule.ics'},
            },
            'courses': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/courses',
                'writable': False,
                'query': {'name': '按课程名精确过滤', 'kch': '按课程代码精确过滤'},
                'response': {'revision': 'int', 'count': 'int', 'courses': '按 (name, kch) 聚合的课程数组'},
            },
            'tasks': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/tasks',
                'writable': False,
                'query': {'type': 'homework|exam|course|notice', 'source': '来源过滤', 'status': 'todo|done|unknown', 'course': '课程名精确过滤', 'include_ignored': 'bool，默认 false'},
                'response': {'revision': 'int', 'count': 'int', 'tasks': '扁平任务数组（每行含 ignored 布尔标记）'},
            },
            'ignore': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/ignore',
                'writable': False,
                'query': {'kind': '可选过滤：task|course|timetable|score'},
                'response': {'revision': 'int', 'ignored_count': 'int', 'deleted_count': 'int', 'ignored': '已忽略列表（成绩的 ref 为 jw|课程名）', 'deleted': '永久屏蔽列表（task/course）'},
            },
            'settings': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/settings',
                'writable': False,
                'response': {'revision': 'int', 'calendar': '教务同步校历', 'term': '学期与 12 节作息设置'},
            },
            'online_courses': {'method': 'GET', 'path': f'{AGENT_V2_BASE_PATH}/online-courses', 'writable': False, 'description': '严格只读：返回未隐藏网课列表与章节进度。'},
            'grades': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/grades',
                'writable': False,
                'description': '严格只读：返回教务官方课程成绩。',
                'query': {'include_ignored': 'bool，默认 true；为 false 时过滤已忽略成绩'},
                'response': {'revision': 'int', 'count': 'int，当前返回行数', 'grades': '教务成绩数组（每行含 ignored 布尔标记）'},
            },
            'innovation_credits': {
                'method': 'GET',
                'path': f'{AGENT_V2_BASE_PATH}/innovation-credits',
                'writable': False,
                'description': '严格只读：返回教务创新创业/二课学分，与 /api/innovation-credits 同结构并附带 revision。',
                'response': {'revision': 'int', 'source': 'jw', 'items': '学分项目数组（category、required、earned、returned）', 'fetched_at': 'string | null', 'status': '同步状态'},
            },
            'adapters': {'method': 'GET', 'path': f'{AGENT_V2_BASE_PATH}/adapters', 'writable': False, 'description': '严格只读：返回各平台登录布尔与同步状态（绝不返回 cookie/token）。'},
            'tasks_parse': {
                'method': 'POST',
                'path': f'{AGENT_V2_BASE_PATH}/tasks/parse',
                'writable': False,
                'request_body': {'text': '自然语言作业/考试/通知文本'},
                'response': {'draft': '由 core.paste.parse 解析的任务草稿（不落库）'},
            },
            'apply': {
                'method': 'POST',
                'path': f'{AGENT_V2_BASE_PATH}/apply',
                'writable': True,
                'request_body': {
                    'dry_run': 'bool，默认 true；显式传 false 才原子提交',
                    'expected_revision': 'int | null，乐观锁版本号，冲突返回 409',
                    'operations': f'1–{MAX_AGENT_OPERATIONS} 条跨资源操作数组（请求体上限 2 MB）',
                },
                'response': {
                    'ok': 'bool',
                    'dry_run': 'bool',
                    'applied': 'bool',
                    'revision': 'int',
                    'previous_revision': 'int',
                    'backup_path': 'string | null（仅 dry_run=false 时生成快照）',
                    'summary': '操作计数汇总与 affected_resources',
                    'results': '逐条操作执行结果（index/client_ref/op/status/id/ids/before/after/...）',
                },
            },
        },
        'fields': {
            'timetable': {
                'id': {'type': 'int', 'writable': False},
                'day': {'type': 'int | string', 'writable': True, 'required_on_add': True, 'description': '1–7 或 周一..周日'},
                'start': {'type': 'int', 'writable': True, 'required_on_add': True, 'range': [1, 12]},
                'end': {'type': 'int', 'writable': True, 'required_on_add': False, 'range': [1, 12]},
                'name': {'type': 'string', 'writable': True, 'required_on_add': True, 'max_length': 256},
                'weeks': {'type': 'string', 'writable': True, 'required_on_add': True, 'examples': ['1-16周', '3-14周,18周', '1-16周(双)', '1-15周(单)', '第5周', '每周']},
                'room': {'type': 'string', 'writable': True, 'default': ''},
                'teacher': {'type': 'string', 'writable': True, 'default': ''},
                'kch': {'type': 'string | null', 'writable': True, 'default': None},
                'credit': {'type': 'string | number | null', 'writable': True, 'default': None},
                'source': {'type': 'string', 'writable': False},
                'updated_at': {'type': 'string | null', 'writable': False},
                'week_numbers': {'type': 'list[int]', 'writable': False},
            },
            'schedule': {
                'id': {'type': 'int', 'writable': False},
                'title': {'type': 'string', 'writable': True, 'required_on_add': True, 'max_length': 200, 'description': 'trim 后 1–200 字'},
                'start_at': {'type': 'iso_datetime', 'writable': True, 'required_on_add': True, 'description': '本地北京时间 YYYY-MM-DDTHH:MM:SS，经 normalize_due'},
                'end_at': {'type': 'iso_datetime', 'writable': True, 'required_on_add': True, 'description': '必须晚于 start_at，且时长不超过 31 天'},
                'location': {'type': 'string | null', 'writable': True, 'default': None, 'max_length': 1000},
                'note': {'type': 'string | null', 'writable': True, 'default': None, 'max_length': 1000},
                'source': {'type': 'enum', 'writable': False, 'values': ['manual', 'agent'], 'description': 'schedule.add 固定为 agent'},
                'created_at': {'type': 'string', 'writable': False},
                'updated_at': {'type': 'string', 'writable': False},
            },
            'task': {
                'id': {'type': 'string', 'writable': False, 'description': '任务主键 ID（不可通过 update 修改）'},
                'source': {'type': 'string', 'writable': False, 'description': '来源（manual/chaoxing/yiban/yuketang/jw/mooc，不可改）'},
                'native_id': {'type': 'string | null', 'writable': False, 'description': '原平台 ID（不可改）'},
                'title': {'type': 'string', 'writable': True, 'required_on_add': True, 'max_length': 512},
                'type': {'type': 'enum', 'writable': True, 'required_on_add': True, 'values': ['homework', 'exam', 'course', 'notice']},
                'course': {'type': 'string | null', 'writable': True, 'default': None, 'max_length': 256},
                'start_at': {'type': 'iso_datetime | null', 'writable': True, 'description': '北京时间 YYYY-MM-DDTHH:MM:SS（带时区自动转北京时间）'},
                'due_at': {'type': 'iso_datetime | null', 'writable': True, 'description': '截止时间，与 due_date_hint 互斥'},
                'due_date_hint': {'type': 'iso_date | null', 'writable': True, 'description': '仅日期提示 YYYY-MM-DD，与 due_at 互斥'},
                'status': {'type': 'enum', 'writable': True, 'default': 'todo', 'values': ['todo', 'done', 'unknown'], 'description': '置 done 自动填 confirmed_at，置其他清空'},
                'url': {'type': 'http_url | null', 'writable': True, 'default': None},
                'url_kind': {'type': 'enum', 'writable': True, 'values': ['detail', 'course', 'notice', 'none']},
                'confirmed_at': {'type': 'iso_datetime | null', 'writable': False, 'description': '由 status 自动维护'},
            },
            'term_settings': {
                'manual': {'type': 'bool', 'default': True, 'description': 'true=手动学期，false=跟随教务校历'},
                'start': {'type': 'iso_date | null', 'description': 'manual=true 时必填且必须为周一（YYYY-MM-DD）'},
                'weeks': {'type': 'int | null', 'range': [1, 53], 'description': '学期总周数或 null'},
                'times': {'type': 'list[string]', 'length': 12, 'description': '恰好 12 个严格递增不重叠的 HH:MM，且末节 minutes+duration <= 1440'},
                'duration': {'type': 'int', 'range': [1, 180], 'description': '每节时长（分钟）'},
            },
        },
        'operations': [
            {'op': 'timetable.add', 'schema': {'op': 'timetable.add', 'entry': '{day, start, end?, name, weeks, room?, teacher?, kch?, credit?}', 'client_ref?': 'string'}, 'description': '新增一条 manual 课表记录。'},
            {'op': 'timetable.update', 'schema': {'op': 'timetable.update', 'id': 'int', 'fields': '{可写课表字段}', 'client_ref?': 'string'}, 'description': '按 id 局部更新课表记录（非 manual 标记 sync_overwrite_risk=true）。'},
            {'op': 'timetable.delete', 'schema': {'op': 'timetable.delete', 'id': 'int', 'client_ref?': 'string'}, 'description': '按 id 删除课表记录（非 manual 自动写 ignored(kind=timetable) 指纹）。'},
            {'op': 'timetable.upsert', 'schema': {'op': 'timetable.upsert', 'match': '{匹配条件}', 'entry': '{可写课表字段}', 'client_ref?': 'string'}, 'description': '按 match 幂等新增或更新（>1 条报 422 ambiguous_match）。'},
            {'op': 'timetable.update_course', 'schema': {'op': 'timetable.update_course', 'name': 'string', 'kch?': 'string|null', 'fields': '{可写课表字段}', 'client_ref?': 'string'}, 'description': '按课程名（+可选 kch）批量更新整门课所有排课行。'},
            {'op': 'timetable.delete_course', 'schema': {'op': 'timetable.delete_course', 'name': 'string', 'kch?': 'string|null', 'client_ref?': 'string'}, 'description': '按课程名（+可选 kch）批量删除整门课（非 manual 自动记录 ignored 指纹）。'},
            {'op': 'timetable.replace_with_manual', 'schema': {'op': 'timetable.replace_with_manual', 'id': 'int', 'fields?': '{覆盖字段}', 'client_ref?': 'string'}, 'description': '一步原子操作：删除指定非 manual 课表行 + 写 ignored 指纹防复活 + 按合并字段新增 manual 行。'},
            {'op': 'timetable.import_text', 'schema': {'op': 'timetable.import_text', 'text': 'string(文本或JSON)', 'day?': 'int|string', 'mode?': 'append_manual(默认)|replace_import', 'client_ref?': 'string'}, 'description': '通过 core.timetable 解析文本/JSON 并批量导入课表（1–1000 条）。'},
            {'op': 'timetable.clear', 'schema': {'op': 'timetable.clear', 'confirm': True, 'client_ref?': 'string'}, 'description': '高危：清空全部 timetable 与 ignored(kind=timetable) 指纹（必须传 confirm: true）。'},
            {'op': 'task.add', 'schema': {'op': 'task.add', 'entry': '{title, type, course?, start_at?, due_at?, due_date_hint?, status?, url?, url_kind?}', 'client_ref?': 'string'}, 'description': '新增 manual 任务（due_at 与 due_date_hint 互斥）。'},
            {'op': 'task.update', 'schema': {'op': 'task.update', 'id': 'string', 'fields': '{可写任务字段}', 'client_ref?': 'string'}, 'description': '按 id 更新任务（允许改非 manual 任务并标记 sync_overwrite_risk=true；不可改 id/source/native_id）。'},
            {'op': 'task.upsert', 'schema': {'op': 'task.upsert', 'id?': 'string', 'match?': '{source?, type?, title?, course?, native_id?}', 'entry': '{可写任务字段}', 'client_ref?': 'string'}, 'description': '按 id 或 match 幂等新增（0 条）或更新（1 条）；命中多条报 422 ambiguous_match。'},
            {'op': 'task.delete', 'schema': {'op': 'task.delete', 'id': 'string', 'client_ref?': 'string'}, 'description': '彻底删除单条任务（删 tasks 行 + 清 ignored + 写 deleted(kind=task) 永久屏蔽）。'},
            {'op': 'task.ignore', 'schema': {'op': 'task.ignore', 'id': 'string', 'client_ref?': 'string'}, 'description': '快捷忽略单条任务（写 ignored(kind=task)）。'},
            {'op': 'task.unignore', 'schema': {'op': 'task.unignore', 'id': 'string', 'client_ref?': 'string'}, 'description': '快捷取消忽略单条任务。'},
            {'op': 'ignore.add', 'schema': {'op': 'ignore.add', 'kind?': 'task|course|timetable|score', 'ref?': 'string', 'task_id?': 'string', 'source?': 'string', 'course?': 'string', 'client_ref?': 'string'}, 'description': '通用忽略：支持 task、course、timetable 指纹、score。成绩仅接受 source=jw 与 course，或 ref=jw|课程名。'},
            {'op': 'ignore.remove', 'schema': {'op': 'ignore.remove', 'kind?': 'task|course|timetable|score', 'ref?': 'string', 'task_id?': 'string', 'source?': 'string', 'course?': 'string', 'client_ref?': 'string'}, 'description': '通用取消忽略：支持恢复 task、course、timetable 指纹、score。成绩仅接受 source=jw 与 course，或 ref=jw|课程名。'},
            {'op': 'deleted.add_course', 'schema': {'op': 'deleted.add_course', 'source': 'string', 'course': 'string', 'confirm': True, 'client_ref?': 'string'}, 'description': '高危：彻底删除整门课的 tasks 与 online_courses，清 ignored 并写 deleted(kind=course)（必须传 confirm: true）。'},
            {'op': 'deleted.remove', 'schema': {'op': 'deleted.remove', 'kind?': 'task|course', 'ref?': 'string', 'task_id?': 'string', 'source?': 'string', 'course?': 'string', 'client_ref?': 'string'}, 'description': '解除 deleted 永久屏蔽（下次平台同步时对应记录可能重新出现）。'},
            {'op': 'settings.update_term', 'schema': {'op': 'settings.update_term', 'term': '{manual?, start?, weeks?, times?, duration?}', 'client_ref?': 'string'}, 'description': '更新学期与 12 节上课时间（写 meta.term_settings，不动 jw 校历）。'},
            {'op': 'settings.use_calendar', 'schema': {'op': 'settings.use_calendar', 'client_ref?': 'string'}, 'description': '切回跟随教务校历（置 manual=false，保留 times 与 duration）。'},
            {'op': 'schedule.add', 'schema': {'op': 'schedule.add', 'title': 'string', 'start_at': 'iso_datetime', 'end_at': 'iso_datetime', 'location?': 'string|null', 'note?': 'string|null', 'client_ref?': 'string'}, 'description': '新增一条 source=agent 的日程。时间重叠不禁止。'},
            {'op': 'schedule.update', 'schema': {'op': 'schedule.update', 'id': 'int', 'title?': 'string', 'start_at?': 'iso_datetime', 'end_at?': 'iso_datetime', 'location?': 'string|null', 'note?': 'string|null', 'client_ref?': 'string'}, 'description': '按 id 局部更新日程（不改 source）。'},
            {'op': 'schedule.delete', 'schema': {'op': 'schedule.delete', 'id': 'int', 'client_ref?': 'string'}, 'description': '按 id 删除日程。'},
        ],
        'error_codes': {
            'unauthorized': {'status': 401, 'description': '非回环写请求缺少 Agent Token'},
            'forbidden': {'status': 403, 'description': '非回环写请求的 Agent Token 无效'},
            'revision_conflict': {'status': 409, 'description': 'expected_revision 与当前 revision 不一致（响应含 current_revision / revision）'},
            'payload_too_large': {'status': 413, 'description': '请求体超过 2 MB 上限'},
            'invalid_request': {'status': 422, 'description': 'JSON 解析失败或请求/操作结构不合法'},
            'empty_operations': {'status': 422, 'description': 'operations 为空数组'},
            'too_many_operations': {'status': 422, 'description': f'operations 数量超过上限（{MAX_AGENT_OPERATIONS}）'},
            'unknown_op': {'status': 422, 'description': '不支持的 op 名称'},
            'unknown_fields': {'status': 422, 'description': '存在未定义或不可写字段'},
            'empty_fields': {'status': 422, 'description': 'fields 为空对象'},
            'validation_error': {'status': 422, 'description': '字段值不合法（星期/节次/周次/日期/学期设置/URL 等）'},
            'confirmation_required': {'status': 422, 'description': '高危操作缺少 confirm: true'},
            'not_found': {'status': 422, 'description': '指定的 id、课程、忽略项或屏蔽项不存在'},
            'ambiguous_match': {'status': 422, 'description': 'upsert 匹配到多条记录（响应含 matched_ids）'},
            'already_exists': {'status': 422, 'description': 'task.add 目标任务 ID 已存在'},
            'permanently_deleted': {'status': 422, 'description': '目标任务或课程处于 deleted 永久屏蔽列表'},
            'db_error': {'status': 503, 'description': 'SQLite 写入异常（已整批回滚）'},
        },
        'examples': {
            'read_state': 'curl -s http://127.0.0.1:8789/api/agent/v2/state',
            'read_schedule': 'curl -s http://127.0.0.1:8789/api/agent/v2/schedule',
            'read_tasks': 'curl -s "http://127.0.0.1:8789/api/agent/v2/tasks?type=homework&status=todo"',
            'dry_run_apply': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v2/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":true,"expected_revision":0,"operations":[{"op":"task.add","entry":{"title":"高数习题3","type":"homework","course":"高等数学","due_at":"2026-12-20T23:59:00"}}]}\''
            ),
            'commit_apply': (
                'curl -s -X POST http://127.0.0.1:8789/api/agent/v2/apply '
                '-H "Content-Type: application/json" '
                '-d \'{"dry_run":false,"expected_revision":0,"operations":[{"op":"settings.update_term","term":{"manual":true,"start":"2026-09-07","weeks":18}}]}\''
            ),
            'cli_dry_run': 'python scripts/study-inbox-agent.py apply plan.json',
            'cli_commit': 'python scripts/study-inbox-agent.py apply plan.json --commit',
        },
    }


def create_agent_v2_router(
    *,
    get_store: Callable[[], object],
    get_root: Callable[[], Path],
    notify_change: Callable[[str], int],
    get_adapters: Callable[[], list[dict]],
    get_innovation_credits: Callable[[], dict],
    export_schedule_ics: Callable[[], Response],
) -> APIRouter:
    router = APIRouter(prefix=AGENT_V2_BASE_PATH, tags=['agent-v2'])

    @router.get('/manifest')
    def v2_manifest():
        return JSONResponse(build_v2_manifest(), headers={'Cache-Control': 'no-store'})

    @router.get('/state')
    def v2_state():
        st = get_store()
        return JSONResponse(st.get_state_summary(), headers={'Cache-Control': 'no-store'})

    @router.get('/timetable')
    def v2_timetable(
        name: str | None = None,
        kch: str | None = None,
        source: str | None = None,
        day: int | None = None,
        include_ignored: bool = False,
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
        payload: dict = {'revision': revision, 'count': len(entries), 'entries': entries}
        if include_ignored:
            payload['ignored_fingerprints'] = st.list_timetable_ignored()
        return JSONResponse(payload, headers={'Cache-Control': 'no-store'})

    @router.get('/schedule')
    def v2_schedule():
        st = get_store()
        revision = getattr(st, 'version', 0)
        events = st.list_schedule_events()
        return JSONResponse(
            {'revision': revision, 'count': len(events), 'events': events},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/schedule.ics')
    def v2_schedule_ics():
        response = export_schedule_ics()
        response.headers['Cache-Control'] = 'no-store'
        return response

    @router.get('/courses')
    def v2_courses(name: str | None = None, kch: str | None = None):
        st = get_store()
        revision = getattr(st, 'version', 0)
        entries = [public_timetable_row(r) for r in st.list_timetable()]
        courses = _build_courses(entries, name=name, kch=kch)
        return JSONResponse(
            {'revision': revision, 'count': len(courses), 'courses': courses},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/tasks')
    def v2_tasks(
        type: str | None = None,
        source: str | None = None,
        status: str | None = None,
        course: str | None = None,
        include_ignored: bool = False,
    ):
        st = get_store()
        revision = getattr(st, 'version', 0)
        tasks = st.list_tasks_agent(include_ignored=include_ignored)
        if type is not None and type.strip():
            target_type = type.strip()
            tasks = [t for t in tasks if t.get('type') == target_type]
        if source is not None and source.strip():
            target_source = source.strip()
            tasks = [t for t in tasks if t.get('source') == target_source]
        if status is not None and status.strip():
            target_status = status.strip()
            tasks = [t for t in tasks if t.get('status') == target_status]
        if course is not None and course.strip():
            target_course = course.strip()
            tasks = [t for t in tasks if (t.get('course') or '') == target_course]
        return JSONResponse(
            {'revision': revision, 'count': len(tasks), 'tasks': tasks},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/ignore')
    def v2_ignore(kind: str | None = None):
        st = get_store()
        revision = getattr(st, 'version', 0)
        ignored = st.ignored_list()
        deleted = st.list_deleted()
        if kind is not None and kind.strip():
            target_kind = kind.strip()
            ignored = [item for item in ignored if item.get('kind') == target_kind]
            deleted = [item for item in deleted if item.get('kind') == target_kind]
        return JSONResponse(
            {
                'revision': revision,
                'ignored_count': len(ignored),
                'deleted_count': len(deleted),
                'ignored': ignored,
                'deleted': deleted,
            },
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/settings')
    def v2_settings():
        st = get_store()
        revision = getattr(st, 'version', 0)
        return JSONResponse(
            {
                'revision': revision,
                'calendar': st.get_calendar(),
                'term': st.get_term_settings(),
            },
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/online-courses')
    def v2_online_courses():
        st = get_store()
        revision = getattr(st, 'version', 0)
        courses, generated_at = st.list_online_courses()
        return JSONResponse(
            {
                'revision': revision,
                'count': len(courses),
                'generated_at': generated_at,
                'courses': courses,
            },
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/grades')
    def v2_grades(include_ignored: bool = True):
        st = get_store()
        revision = getattr(st, 'version', 0)
        hidden = st.ignored()
        grades = [
            dict(row, ignored=('score', f"jw|{row['course']}") in hidden)
            for row in st.list_scores(source='jw')
        ]
        if not include_ignored:
            grades = [row for row in grades if not row['ignored']]
        return JSONResponse(
            {'revision': revision, 'count': len(grades), 'grades': grades},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/innovation-credits')
    def v2_innovation_credits():
        revision = get_store().version
        return JSONResponse(
            {**get_innovation_credits(), 'revision': revision},
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/adapters')
    def v2_adapters():
        st = get_store()
        revision = getattr(st, 'version', 0)
        adapters = get_adapters()
        return JSONResponse(
            {'revision': revision, 'count': len(adapters), 'adapters': adapters},
            headers={'Cache-Control': 'no-store'},
        )

    @router.post('/tasks/parse')
    async def v2_tasks_parse(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 256 * 1024:
                raise HTTPException(413, detail={'code': 'payload_too_large', 'message': '解析文本过大（上限 256 KB）'})
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body)) if body else None
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            raise HTTPException(422, detail={'code': 'invalid_request', 'message': '请求体不是合法 JSON'}) from None
        if not isinstance(payload, dict) or not isinstance(payload.get('text'), str) or not payload['text'].strip():
            raise HTTPException(422, detail={'code': 'validation_error', 'message': 'text 必须是非空字符串'})
        draft = parse_paste_text(payload['text'])
        return JSONResponse({'draft': draft}, headers={'Cache-Control': 'no-store'})

    @router.post('/apply')
    async def v2_apply(request: Request):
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
        except (json.JSONDecodeError, UnicodeError, RecursionError):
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
                st.apply_v2_operations,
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
                detail={'code': 'db_error', 'message': '数据库写入失败，已整批回滚，请稍后重试'},
            ) from None

        if result.get('applied'):
            for reason in result.get('summary', {}).get('affected_resources') or ['agent']:
                notify_change(reason)
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    return router
