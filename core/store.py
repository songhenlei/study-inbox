from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from core.timetable import _day, _entry, _field, _weeks, fingerprint, parse_json

BEIJING_TZ = timezone(timedelta(hours=8))
FIELDS = ('id', 'source', 'native_id', 'type', 'title', 'course', 'start_at', 'due_at', 'due_date_hint', 'status', 'url', 'url_kind', 'source_state', 'last_synced_at', 'confirmed_at', 'created_at', 'updated_at')
TIMETABLE_FIELDS = ('day', 'start', 'end', 'name', 'weeks', 'room', 'teacher', 'kch', 'credit', 'note')
TIMETABLE_WRITABLE_SET = frozenset(TIMETABLE_FIELDS)
TIMETABLE_MATCH_SET = (TIMETABLE_WRITABLE_SET - {'note'}) | {'source'}
MAX_AGENT_OPERATIONS = 500
META_STORE_REVISION = 'store_revision'
META_TERM_SETTINGS = 'term_settings'
DEFAULT_TERM_TIMES = (
    '08:00', '08:55', '09:55', '10:50', '11:45', '13:30',
    '14:25', '15:20', '16:15', '18:30', '19:25', '20:20',
)
DEFAULT_TERM_DURATION = 45
TERM_FIELDS = frozenset({'manual', 'start', 'weeks', 'times', 'duration'})
_TIME_HHMM_RE = re.compile(r'^(\d{2}):(\d{2})$')
TASK_TYPES = frozenset({'homework', 'exam', 'course', 'notice'})
TASK_STATUSES = frozenset({'todo', 'done', 'unknown'})
TASK_SOURCES = frozenset({'chaoxing', 'yiban', 'yuketang', 'jw', 'mooc', 'manual'})
TASK_URL_KINDS = frozenset({'detail', 'course', 'notice', 'none'})
TASK_WRITABLE_SET = frozenset({'title', 'type', 'course', 'start_at', 'due_at', 'due_date_hint', 'status', 'url', 'url_kind'})
TASK_MATCH_SET = frozenset({'source', 'type', 'title', 'course', 'native_id'})
IGNORE_KINDS = frozenset({'task', 'course', 'timetable', 'score'})
DELETED_KINDS = frozenset({'task', 'course'})
TIMETABLE_COLUMNS = ', '.join((*TIMETABLE_FIELDS, 'source', 'updated_at'))
TIMETABLE_INSERT = (
    f'INSERT INTO timetable ({TIMETABLE_COLUMNS}, source_ref) '
    'VALUES (:day, :start, :end, :name, :weeks, :room, :teacher, :kch, :credit, :note, :source, :updated_at, :source_ref)'
)
SCHEDULE_SOURCES = frozenset({'manual', 'agent'})
SCHEDULE_WRITABLE = frozenset({'title', 'start_at', 'end_at', 'location', 'note'})
SCHEDULE_TITLE_MAX = 200
SCHEDULE_TEXT_MAX = 1000
SCHEDULE_MAX_SPAN = timedelta(days=31)
SCHEDULE_COLUMNS = ('id', 'title', 'start_at', 'end_at', 'location', 'note', 'source', 'created_at', 'updated_at')
SCHEDULE_SELECT = ', '.join(SCHEDULE_COLUMNS)
SCHEDULE_INSERT = (
    'INSERT INTO schedule_events (title, start_at, end_at, location, note, source, created_at, updated_at) '
    'VALUES (:title, :start_at, :end_at, :location, :note, :source, :created_at, :updated_at) '
    f'RETURNING {SCHEDULE_SELECT}'
)
SCHEDULE_UPDATE = (
    'UPDATE schedule_events SET title=:title, start_at=:start_at, end_at=:end_at, '
    'location=:location, note=:note, updated_at=:updated_at '
    f'WHERE id=:id RETURNING {SCHEDULE_SELECT}'
)


def _timetable_ref(row):
    return fingerprint(row['day'], row['start'], row['end'], row['name'], row['weeks'],
                       row['room'], row['teacher'], row['kch'])


def _timetable_slot(row):
    weeks = (row['weeks'] or '').strip()
    try:
        week_key = tuple(_weeks(weeks))
    except ValueError:
        week_key = weeks
    return (
        int(row['day']),
        int(row['start']),
        int(row['end']),
        (row['name'] or '').strip(),
        week_key,
        (row['room'] or '').strip(),
        (row['teacher'] or '').strip(),
    )


def _timetable_slot_key(row) -> str:
    slot = _timetable_slot(row)
    payload = [
        slot[0], slot[1], slot[2], slot[3],
        list(slot[4]) if isinstance(slot[4], tuple) else slot[4],
        slot[5], slot[6],
    ]
    return 'slot:' + hashlib.sha1(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()[:16]


def _timetable_ref_key(ref: str) -> str:
    return 'ref:' + ref


def _timetable_note_keys(row: dict, *, ref: str | None = None) -> list[str]:
    keys: list[str] = []
    actual_ref = ref or row.get('source_ref') or _timetable_ref(row)
    if actual_ref:
        keys.append(_timetable_ref_key(actual_ref))
    keys.append(_timetable_slot_key(row))
    return keys


def _timetable_notes(rows, persisted: dict[str, str] | None = None):
    by_ref: dict[str, str] = {}
    by_slot: dict[str, str] = {}
    if persisted:
        for key, note in persisted.items():
            if not note:
                continue
            if key.startswith('ref:'):
                by_ref[key[4:]] = note
            elif key.startswith('slot:'):
                by_slot[key] = note
    for row in rows:
        if row['note']:
            by_ref[row.get('source_ref') or _timetable_ref(row)] = row['note']
            by_slot[_timetable_slot_key(row)] = row['note']
    return by_ref, by_slot


def _load_persisted_timetable_notes(db: sqlite3.Connection) -> dict[str, str]:
    return {
        r['key']: r['note']
        for r in db.execute('SELECT key, note FROM timetable_notes')
        if r['note']
    }


def _sync_timetable_note(
    db: sqlite3.Connection,
    row: dict,
    stamp: str,
    *,
    previous: dict | None = None,
    ref: str | None = None,
) -> None:
    """持久化非 manual 排课的用户备注；清空备注时同步清理关联键。"""
    if row.get('source') == 'manual':
        return
    actual_ref = ref or row.get('source_ref') or (previous.get('source_ref') if previous else None) or _timetable_ref(row)
    keys: list[str] = []
    for key in _timetable_note_keys(row, ref=actual_ref):
        if key not in keys:
            keys.append(key)
    if previous is not None:
        for key in _timetable_note_keys(previous, ref=previous.get('source_ref') or actual_ref):
            if key not in keys:
                keys.append(key)
    note = row.get('note')
    if note:
        db.executemany(
            'INSERT INTO timetable_notes (key, ref, note, updated_at) VALUES (?, ?, ?, ?) '
            'ON CONFLICT(key) DO UPDATE SET ref=excluded.ref, note=excluded.note, updated_at=excluded.updated_at',
            ((key, actual_ref, note, stamp) for key in keys),
        )
    else:
        db.executemany('DELETE FROM timetable_notes WHERE key = ?', ((key,) for key in keys))
        if actual_ref:
            db.execute('DELETE FROM timetable_notes WHERE ref = ?', (actual_ref,))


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
            dt = dt.astimezone(BEIJING_TZ).replace(tzinfo=None)
        except OverflowError as exc:
            raise ValueError('Date out of range') from exc
    return dt.isoformat(timespec='seconds')


def normalize_date_hint(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise ValueError('Expected ISO date YYYY-MM-DD')
    return date.fromisoformat(value).isoformat()


def validate_term_settings(payload: dict, *, existing: dict | None = None) -> dict:
    """校验并归一化学期/节次设置（与 web/timetable.js 校验口径一致）。"""
    if not isinstance(payload, dict):
        raise ValueError('学期设置必须是 JSON 对象')
    unknown = sorted(set(payload.keys()) - TERM_FIELDS)
    if unknown:
        raise ValueError(f'学期设置包含不支持的字段：{", ".join(unknown)}')

    base_times = list(existing['times']) if existing and existing.get('times') else list(DEFAULT_TERM_TIMES)
    base_duration = existing['duration'] if existing and existing.get('duration') is not None else DEFAULT_TERM_DURATION
    base_start = existing.get('start') if existing else None
    base_weeks = existing.get('weeks') if existing else None

    if 'manual' in payload:
        manual = payload['manual']
        if not isinstance(manual, bool):
            raise ValueError('manual 必须是布尔值 true 或 false')
    else:
        manual = True

    raw_duration = payload['duration'] if 'duration' in payload else base_duration
    if isinstance(raw_duration, bool) or not isinstance(raw_duration, int) or not 1 <= raw_duration <= 180:
        raise ValueError('每节时长 duration 必须是 1–180 之间的整数（分钟）')
    duration = raw_duration

    raw_times = payload['times'] if 'times' in payload else base_times
    if not isinstance(raw_times, list) or len(raw_times) != 12:
        raise ValueError('times 必须包含恰好 12 个 HH:MM 上课开始时间')
    times: list[str] = []
    mins: list[int] = []
    for idx, item in enumerate(raw_times):
        if not isinstance(item, str):
            raise ValueError(f'第 {idx + 1} 节时间格式无效，请使用 HH:MM')
        m = _TIME_HHMM_RE.fullmatch(item)
        if not m:
            raise ValueError(f'第 {idx + 1} 节时间格式无效，请使用 HH:MM')
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError(f'第 {idx + 1} 节时间超出有效范围（00:00–23:59）')
        times.append(item)
        mins.append(hh * 60 + mm)
    for i in range(11):
        if mins[i] >= mins[i + 1] or mins[i] + duration > mins[i + 1]:
            raise ValueError('请按先后顺序设置 12 节上课时间，确保各节课严格递增且没有重叠')
    if mins[11] + duration > 1440:
        raise ValueError('最后一节结束时间不能超过当天 24:00（minutes + duration <= 1440）')

    if manual:
        raw_start = payload['start'] if 'start' in payload else base_start
        if not isinstance(raw_start, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_start):
            raise ValueError('手动学期设置必须提供 YYYY-MM-DD 格式的开学第一周周一（start）')
        try:
            start_date = date.fromisoformat(raw_start)
        except ValueError:
            raise ValueError('开学日期 start 不是有效日期') from None
        if start_date.weekday() != 0:
            raise ValueError('请选择第一周的周一（start 必须为周一），以便准确计算教学周')
        start: str | None = start_date.isoformat()

        raw_weeks = payload['weeks'] if 'weeks' in payload else base_weeks
        if raw_weeks is None or raw_weeks == '':
            weeks: int | None = None
        elif isinstance(raw_weeks, bool) or not isinstance(raw_weeks, int) or not 1 <= raw_weeks <= 53:
            raise ValueError('学期总周数 weeks 必须是 1–53 之间的整数或 null')
        else:
            weeks = raw_weeks
    else:
        raw_start = payload.get('start')
        if raw_start is None or raw_start == '':
            start = None
        else:
            if not isinstance(raw_start, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_start):
                raise ValueError('start 格式无效，请使用 YYYY-MM-DD 或 null')
            try:
                start_date = date.fromisoformat(raw_start)
            except ValueError:
                raise ValueError('start 不是有效日期') from None
            if start_date.weekday() != 0:
                raise ValueError('start 必须为周一或 null')
            start = start_date.isoformat()

        raw_weeks = payload.get('weeks')
        if raw_weeks is None or raw_weeks == '':
            weeks = None
        elif isinstance(raw_weeks, bool) or not isinstance(raw_weeks, int) or not 1 <= raw_weeks <= 53:
            raise ValueError('学期总周数 weeks 必须是 1–53 之间的整数或 null')
        else:
            weeks = raw_weeks

    return {
        'manual': manual,
        'start': start,
        'weeks': weeks,
        'times': times,
        'duration': duration,
    }


class ManualDeadlineConflict(Exception):
    def __init__(self, due_at, due_date_hint):
        super().__init__('The saved manual deadline differs')
        self.due_at = due_at
        self.due_date_hint = due_date_hint


class AgentRevisionConflict(Exception):
    def __init__(self, current_revision: int, expected_revision: int):
        super().__init__(
            f'数据已被修改（期望 revision={expected_revision}，当前 revision={current_revision}），请重新读取后重试'
        )
        self.current_revision = current_revision
        self.expected_revision = expected_revision


class AgentValidationError(Exception):
    def __init__(self, code: str, message: str, *, index: int | None = None, extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.index = index
        self.extra = dict(extra or {})

    def to_detail(self) -> dict:
        detail: dict = {'code': self.code, 'message': self.message}
        if self.index is not None:
            detail['index'] = self.index
        detail.update(self.extra)
        return detail


class ScheduleValidationError(ValueError):
    """日程字段不合法。HTTP 层转 422 字符串 detail，Agent 层转 validation_error。"""


def public_schedule_row(row: dict) -> dict:
    return {
        'id': int(row['id']) if row.get('id') is not None else None,
        'title': row['title'],
        'start_at': row['start_at'],
        'end_at': row['end_at'],
        'location': row.get('location') or None,
        'note': row.get('note') or None,
        'source': row['source'],
        'created_at': row['created_at'],
        'updated_at': row.get('updated_at'),
    }


def _schedule_text(value, label: str, *, required: bool, max_len: int) -> str | None:
    if value is None:
        if required:
            raise ScheduleValidationError(f'{label}不能为空')
        return None
    if not isinstance(value, str) or re.search(r'[\x00\ud800-\udfff]', value):
        raise ScheduleValidationError(f'{label}内容无效')
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ScheduleValidationError(f'{label}不能为空')
        return None
    if len(cleaned) > max_len:
        raise ScheduleValidationError(f'{label}过长（最多 {max_len} 字）')
    return cleaned


def _schedule_instant(value, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ScheduleValidationError(f'{label}必须是本地时间')
    try:
        normalized = normalize_due(value.strip())
    except ValueError:
        raise ScheduleValidationError(f'{label}不是合法的本地时间') from None
    if not normalized:
        raise ScheduleValidationError(f'{label}必须是本地时间')
    return normalized


def _schedule_day(value, label: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value.strip()):
        raise ScheduleValidationError(f'{label} 必须是 YYYY-MM-DD')
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ScheduleValidationError(f'{label} 不是有效日期') from None


def validate_schedule_fields(payload: dict, *, existing: dict | None = None) -> dict:
    """校验新建或局部更新。缺省、null 与空白的 location/note 统一为 null。"""
    if not isinstance(payload, dict):
        raise ScheduleValidationError('请求体必须是 JSON 对象')
    unknown = sorted(set(payload) - SCHEDULE_WRITABLE)
    if unknown:
        raise ScheduleValidationError('包含不支持的字段：' + '、'.join(unknown))
    if existing is not None and not any(key in payload for key in SCHEDULE_WRITABLE):
        raise ScheduleValidationError('没有要更新的字段')

    if existing is None or 'title' in payload:
        title = _schedule_text(payload.get('title'), '标题', required=True, max_len=SCHEDULE_TITLE_MAX)
    else:
        title = existing['title']

    if existing is None or 'start_at' in payload:
        start_at = _schedule_instant(payload.get('start_at'), '开始时间')
    else:
        start_at = existing['start_at']

    if existing is None or 'end_at' in payload:
        end_at = _schedule_instant(payload.get('end_at'), '结束时间')
    else:
        end_at = existing['end_at']

    if existing is None or 'location' in payload:
        location = _schedule_text(payload.get('location'), '地点', required=False, max_len=SCHEDULE_TEXT_MAX)
    else:
        location = existing.get('location') or None

    if existing is None or 'note' in payload:
        note = _schedule_text(payload.get('note'), '备注', required=False, max_len=SCHEDULE_TEXT_MAX)
    else:
        note = existing.get('note') or None

    start_dt = datetime.fromisoformat(start_at)
    end_dt = datetime.fromisoformat(end_at)
    if end_dt <= start_dt:
        raise ScheduleValidationError('结束时间必须晚于开始时间')
    # 时长按规范化后的整秒计算：恰好 31 天允许，再长拒绝。
    if end_dt - start_dt > SCHEDULE_MAX_SPAN:
        raise ScheduleValidationError('日程时长不能超过 31 天')
    return {
        'title': title,
        'start_at': start_at,
        'end_at': end_at,
        'location': location,
        'note': note,
    }


def public_timetable_row(row: dict) -> dict:
    try:
        week_numbers = _weeks(row['weeks'])
    except ValueError:
        week_numbers = []
    return {
        'id': row['id'],
        'day': row['day'],
        'start': row['start'],
        'end': row['end'],
        'name': row['name'],
        'weeks': row['weeks'],
        'week_numbers': week_numbers,
        'room': row['room'],
        'teacher': row['teacher'],
        'kch': row['kch'],
        'credit': row['credit'],
        'note': row.get('note'),
        'source': row['source'],
        'updated_at': row['updated_at'],
    }


def _validate_positive_id(value, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AgentValidationError('validation_error', 'id 必须是正整数', index=index, extra={'field': 'id'})
    return value


def _validate_client_ref(op: dict, index: int) -> str | None:
    if 'client_ref' not in op or op['client_ref'] is None:
        return None
    ref = op['client_ref']
    if not isinstance(ref, str) or len(ref) > 128:
        raise AgentValidationError('invalid_request', 'client_ref 必须是长度不超过 128 的字符串', index=index)
    return ref


def _check_op_keys(op: dict, allowed: frozenset[str], index: int) -> None:
    unknown = sorted(set(op.keys()) - allowed)
    if unknown:
        raise AgentValidationError(
            'unknown_fields',
            f'操作包含不支持的顶层字段：{", ".join(unknown)}',
            index=index,
            extra={'unknown_fields': unknown, 'allowed_fields': sorted(allowed)},
        )


def _check_dict_keys(data, allowed: frozenset[str], label: str, index: int, *, non_empty: bool = True) -> dict:
    if not isinstance(data, dict):
        raise AgentValidationError('invalid_request', f'{label} 必须是 JSON 对象', index=index)
    if non_empty and not data:
        code = 'empty_fields' if label == 'fields' else 'invalid_request'
        raise AgentValidationError(code, f'{label} 不能为空', index=index)
    unknown = sorted(set(data.keys()) - allowed)
    if unknown:
        raise AgentValidationError(
            'unknown_fields',
            f'{label} 包含不支持的字段：{", ".join(unknown)}',
            index=index,
            extra={'unknown_fields': unknown, 'allowed_fields': sorted(allowed)},
        )
    return data


def _normalize_optional_code(value, label: str, index: int) -> str | None:
    if value is None:
        return None
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        value = str(value)
    try:
        return _field(value, label) or None
    except ValueError as exc:
        raise AgentValidationError('validation_error', str(exc), index=index) from None


def _normalize_match(match: dict, index: int) -> dict:
    _check_dict_keys(match, TIMETABLE_MATCH_SET, 'match', index, non_empty=True)
    norm: dict = {}
    for key, val in match.items():
        if key == 'day':
            try:
                norm['day'] = _day(val)
            except ValueError as exc:
                raise AgentValidationError('validation_error', str(exc), index=index, extra={'field': 'day'}) from None
        elif key in ('start', 'end'):
            if isinstance(val, bool) or not re.fullmatch(r'\d{1,2}', str(val)) or not 1 <= int(val) <= 12:
                raise AgentValidationError('validation_error', f'match.{key} 必须是 1–12 的节次整数', index=index, extra={'field': key})
            norm[key] = int(val)
        elif key in ('name', 'weeks', 'source'):
            try:
                cleaned = _field(val, key)
            except ValueError as exc:
                raise AgentValidationError('validation_error', str(exc), index=index, extra={'field': key}) from None
            if not cleaned:
                raise AgentValidationError('validation_error', f'match.{key} 不能为空', index=index, extra={'field': key})
            if key == 'name':
                cleaned = cleaned.rstrip('★☆◇◆●○ \t')
            norm[key] = cleaned
        elif key in ('room', 'teacher'):
            try:
                norm[key] = _field(val, key)
            except ValueError as exc:
                raise AgentValidationError('validation_error', str(exc), index=index, extra={'field': key}) from None
        elif key in ('kch', 'credit'):
            norm[key] = _normalize_optional_code(val, '课程代码' if key == 'kch' else '学分', index)
    return norm


def _row_matches(row: dict, norm_match: dict) -> bool:
    for key, expected in norm_match.items():
        if key in ('kch', 'credit'):
            if (row.get(key) or None) != expected:
                return False
        elif key in ('day', 'start', 'end'):
            if int(row[key]) != expected:
                return False
        else:
            if (row.get(key) or '') != expected:
                return False
    return True


def _normalize_course_selector(op: dict, index: int) -> tuple[str, str | None]:
    raw_name = op.get('name')
    try:
        name = _field(raw_name, '课程名').rstrip('★☆◇◆●○ \t')
    except ValueError as exc:
        raise AgentValidationError('validation_error', str(exc), index=index, extra={'field': 'name'}) from None
    if not name:
        raise AgentValidationError('validation_error', '课程名 name 不能为空', index=index, extra={'field': 'name'})
    kch = _normalize_optional_code(op.get('kch'), '课程代码', index)
    return name, kch


def _normalize_validated_entry(payload: dict, index: int) -> dict:
    try:
        parsed = _entry(payload)
    except ValueError as exc:
        raise AgentValidationError('validation_error', str(exc), index=index) from None
    return {'kch': None, 'credit': None, 'note': None, **parsed}


def now():
    return datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec='seconds')

def make_id(task):
    if task.get('native_id') is not None and str(task['native_id']).strip():
        return f"{task['source']}:{task['native_id']}"
    value = json.dumps([task.get(k) or '' for k in ('source', 'title', 'course', 'type')])
    return hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]

DEVICE_TASK_TYPES = frozenset({'homework', 'exam', 'notice'})


def prepare(data):
    task = {k: data.get(k) for k in FIELDS}
    task['start_at'] = normalize_due(task['start_at'])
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


HOMEWORK_KEEP_KEYWORDS = ('作业', '实验', '报告', '论文', '设计', '汇报')
CHAPTER_QUIZ_EXACT_KEYWORDS = (
    '章节测验', '章节测试', '章节练习',
    '随堂测验', '随堂测试', '随堂练习',
    '课堂测验', '课堂测试', '课堂练习',
    '单元测验', '单元测试', '小测验', '小测', '自测',
)
EXERCISE_KEYWORDS = ('练习', '测验', '测试', '习题')
QUIZ_FILTER_SOURCES = frozenset({'chaoxing', 'yuketang'})


def is_chapter_quiz_or_exercise(title: str | None, due_at: str | None = None) -> bool:
    """判断学习通/雨课堂条目是否属于章节测验/课堂练习（不应作为 homework 写入 tasks）。

    规则与边界：
    1. 含「作业/实验/报告/论文/设计/汇报」等明确作业词一律保留（如「社会实践作业」「第二章作业」）。
    2. 含明确章节/随堂/课堂测验或练习词（如「章节测验」「课堂练习」「随堂测验」「单元测验」）直接排除。
    3. 含泛化词「练习/测验/测试/习题」的条目一律排除，有无截止时间都一样
       （如带倒计时的「函数练习」不再当作作业）。
    due_at 只为兼容旧调用保留，不参与判定。
    """
    del due_at
    text = (title or '').strip()
    if not text:
        return False
    if any(k in text for k in HOMEWORK_KEEP_KEYWORDS):
        return False
    if any(k in text for k in CHAPTER_QUIZ_EXACT_KEYWORDS):
        return True
    if any(k in text for k in EXERCISE_KEYWORDS):
        return True
    return False


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def pick_next_online_item(chapters: list[dict]) -> dict | None:
    """按章节序号升序、章内顺序挑选最靠前的未完成视频或章节测验。"""
    ordered = sorted(chapters, key=lambda ch: _safe_int(ch.get('no'), 0))
    fallback_unknown: dict | None = None
    for idx, ch in enumerate(ordered, 1):
        ch_no = _safe_int(ch.get('no'), idx)
        ch_title = str(ch.get('title') or '').strip()
        for item in ch.get('items') or []:
            kind = item.get('kind')
            if kind not in ('video', 'quiz'):
                continue
            status = item.get('status')
            if status == 'todo':
                nxt = {
                    'chapter_no': ch_no,
                    'chapter_title': ch_title,
                    'kind': kind,
                    'title': str(item.get('title') or '').strip(),
                    'status': 'todo',
                    'url': item.get('url') or None,
                }
                if item.get('section_no'):
                    nxt['section_no'] = str(item['section_no'])
                if item.get('section_title'):
                    nxt['section_title'] = str(item['section_title'])
                return nxt
            if status == 'unknown' and fallback_unknown is None:
                fallback_unknown = {
                    'chapter_no': ch_no,
                    'chapter_title': ch_title,
                    'kind': kind,
                    'title': str(item.get('title') or '').strip(),
                    'status': 'unknown',
                    'url': item.get('url') or None,
                }
                if item.get('section_no'):
                    fallback_unknown['section_no'] = str(item['section_no'])
                if item.get('section_title'):
                    fallback_unknown['section_title'] = str(item['section_title'])
    return fallback_unknown


def _normalize_online_course(source: str, row: dict) -> dict | None:
    """校验并规范化一门网课；只保留含视频或章节测验的课程。"""
    if not isinstance(row, dict):
        return None
    course_id = str(row.get('course_id') or '').strip()
    name = str(row.get('name') or '').strip()
    if not course_id or not name:
        return None
    raw_chapters = row.get('chapters')
    if not isinstance(raw_chapters, list):
        return None
    chapters: list[dict] = []
    items_total = 0
    items_done = 0
    for idx, ch in enumerate(raw_chapters, 1):
        if not isinstance(ch, dict):
            continue
        try:
            ch_no = int(ch.get('no')) if ch.get('no') is not None else idx
        except (TypeError, ValueError):
            ch_no = idx
        ch_title = str(ch.get('title') or '').strip() or f'第 {ch_no} 章'
        valid_items: list[dict] = []
        for it in ch.get('items') or []:
            if not isinstance(it, dict):
                continue
            kind = it.get('kind')
            if kind not in ('video', 'quiz'):
                continue
            status = it.get('status') if it.get('status') in ('todo', 'done', 'unknown') else 'unknown'
            title = str(it.get('title') or '').strip() or ('视频' if kind == 'video' else '章节测验')
            url = str(it.get('url') or '').strip() or None
            entry = {'kind': kind, 'title': title, 'status': status, 'url': url}
            if it.get('section_no'):
                entry['section_no'] = str(it['section_no']).strip()
            if it.get('section_title'):
                entry['section_title'] = str(it['section_title']).strip()
            valid_items.append(entry)
            items_total += 1
            if status == 'done':
                items_done += 1
        if valid_items:
            chapters.append({'no': ch_no, 'title': ch_title, 'items': valid_items})
    if items_total == 0:
        return None
    chapters.sort(key=lambda ch: ch['no'])
    # 若平台目录页提供了更精确的任务点总数（如单小节内含多个视频任务点），保留之。
    try:
        raw_total = int(row.get('items_total') or 0)
    except (TypeError, ValueError):
        raw_total = 0
    try:
        raw_done = int(row.get('items_done')) if row.get('items_done') is not None else None
    except (TypeError, ValueError):
        raw_done = None
    if raw_total > 0 and raw_done is not None and 0 <= raw_done <= raw_total:
        items_total = raw_total
        items_done = raw_done
    try:
        raw_ch_count = int(row.get('chapter_count') or 0)
    except (TypeError, ValueError):
        raw_ch_count = 0
    chapter_count = max(raw_ch_count, len(chapters))
    nxt = pick_next_online_item(chapters)
    out = {
        'source': source,
        'course_id': course_id,
        'name': name,
        'clazz_id': str(row.get('clazz_id') or '').strip() or None,
        'enc': str(row.get('enc') or '').strip() or None,
        'open_url': str(row.get('open_url') or '').strip() or None,
        'chapter_count': chapter_count,
        'items_total': items_total,
        'items_done': items_done,
        'next': nxt,
        'chapters': chapters,
    }
    return out


class Store:
    def __init__(self, path):
        self.path = str(path)
        self._version = 0
        self._write_lock = RLock()
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS tasks (' + ', '.join(f'{k} TEXT' + (' PRIMARY KEY' if k == 'id' else '') for k in FIELDS) + ')')
            db.execute('CREATE TABLE IF NOT EXISTS task_status_merge (id TEXT PRIMARY KEY, kind TEXT NOT NULL)')
            db.execute('''CREATE TRIGGER IF NOT EXISTS remove_task_status_merge
                AFTER DELETE ON tasks BEGIN DELETE FROM task_status_merge WHERE id = OLD.id; END''')
            if 'due_date_hint' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute('ALTER TABLE tasks ADD COLUMN due_date_hint TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS ignored (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')
            db.execute('CREATE TABLE IF NOT EXISTS deleted (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')
            db.execute('CREATE TABLE IF NOT EXISTS course_scores (source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT, class_avg TEXT, attendance TEXT, gpa TEXT, gpa_credit TEXT, credit TEXT, updated_at TEXT, PRIMARY KEY (source, course))')
            score_cols = {r['name'] for r in db.execute('PRAGMA table_info(course_scores)')}
            for col in ('gpa', 'gpa_credit', 'credit'):
                if col not in score_cols:
                    db.execute(f'ALTER TABLE course_scores ADD COLUMN {col} TEXT')
            db.execute('''CREATE TABLE IF NOT EXISTS academic_summaries (
                source TEXT PRIMARY KEY,
                gpa TEXT NOT NULL,
                earned_credits TEXT NOT NULL,
                required_credits TEXT NOT NULL,
                missing_credits TEXT NOT NULL,
                scope TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS innovation_credits (
                source TEXT PRIMARY KEY,
                items_json TEXT NOT NULL,
                fetched_at TEXT,
                status TEXT NOT NULL
            )''')
            timetable_schema = '''CREATE TABLE IF NOT EXISTS timetable (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day INTEGER NOT NULL CHECK(day BETWEEN 1 AND 7),
                start INTEGER NOT NULL, end INTEGER NOT NULL,
                name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL,
                teacher TEXT NOT NULL, updated_at TEXT NOT NULL,
                kch TEXT, credit TEXT, note TEXT, source TEXT NOT NULL DEFAULT 'import', source_ref TEXT,
                CHECK(1 <= start AND start <= end AND end <= 12)
            )'''
            db.execute(timetable_schema)
            tt_cols = {r['name'] for r in db.execute('PRAGMA table_info(timetable)')}
            for col, definition in (('kch', 'TEXT'), ('credit', 'TEXT'), ('note', 'TEXT'),
                                    ('source', "TEXT NOT NULL DEFAULT 'import'"), ('source_ref', 'TEXT')):
                if col not in tt_cols:
                    db.execute(f'ALTER TABLE timetable ADD COLUMN {col} {definition}')
            if 'id' not in tt_cols:
                # SQLite 不能直接添加自增主键。保留旧行号，避免刷新后旧弹窗操作到新课程。
                db.execute('ALTER TABLE timetable RENAME TO timetable_without_id')
                db.execute(timetable_schema)
                db.execute(f'INSERT INTO timetable (id, {TIMETABLE_COLUMNS}, source_ref) '
                           f'SELECT rowid, {TIMETABLE_COLUMNS}, source_ref FROM timetable_without_id')
                db.execute('DROP TABLE timetable_without_id')
            db.execute('''CREATE TABLE IF NOT EXISTS timetable_notes (
                key TEXT PRIMARY KEY,
                ref TEXT,
                note TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            tt_note_cols = {r['name'] for r in db.execute('PRAGMA table_info(timetable_notes)')}
            if 'ref' not in tt_note_cols:
                db.execute('ALTER TABLE timetable_notes ADD COLUMN ref TEXT')
            db.execute('''CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS online_courses (
                source TEXT NOT NULL,
                course_id TEXT NOT NULL,
                name TEXT NOT NULL,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (source, course_id)
            )''')
            db.execute('CREATE INDEX IF NOT EXISTS idx_tasks_source_type ON tasks (source, type)')
            db.execute('CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks (status, due_at)')
            db.execute('''CREATE TABLE IF NOT EXISTS schedule_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                start_at TEXT NOT NULL,
                end_at TEXT NOT NULL,
                location TEXT,
                note TEXT,
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            sched_cols = {r['name'] for r in db.execute('PRAGMA table_info(schedule_events)')}
            for col, definition in (
                ('title', 'TEXT'),
                ('start_at', 'TEXT'),
                ('end_at', 'TEXT'),
                ('location', 'TEXT'),
                ('note', 'TEXT'),
                ('source', "TEXT NOT NULL DEFAULT 'manual'"),
                ('created_at', 'TEXT'),
                ('updated_at', 'TEXT'),
            ):
                if col not in sched_cols:
                    db.execute(f'ALTER TABLE schedule_events ADD COLUMN {col} {definition}')
            db.execute(
                'CREATE INDEX IF NOT EXISTS idx_schedule_events_start_end ON schedule_events (start_at, end_at)'
            )
            self._version = self._read_db_revision(db)

    @property
    def version(self) -> int:
        # 持久化 revision 是跨进程真相；同库另一个 worker/LAN 实例写入后，
        # 本进程缓存的 _version 可能已过期。读操作统一从 SQLite 读最新值。
        with self.connect() as db:
            current = self._read_db_revision(db)
        self._version = max(self._version, current)
        return self._version

    @staticmethod
    def _read_db_revision(db: sqlite3.Connection) -> int:
        row = db.execute('SELECT value FROM meta WHERE key = ?', (META_STORE_REVISION,)).fetchone()
        if row is not None:
            try:
                val = int(row['value'])
                if val >= 0:
                    return val
            except (TypeError, ValueError):
                pass
        return 0

    def _write_revision_in_tx(self, db: sqlite3.Connection, stamp: str | None = None) -> int:
        new_ver = max(self._version, self._read_db_revision(db)) + 1
        db.execute(
            'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
            'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
            (META_STORE_REVISION, str(new_ver), stamp or now()),
        )
        return new_ver

    def _bump(self) -> None:
        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    new_ver = self._write_revision_in_tx(db)
            self._version = new_ver

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5.0)
        db.row_factory = sqlite3.Row
        return db

    def list_timetable(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                f'SELECT id, {TIMETABLE_COLUMNS} FROM timetable ORDER BY day, start, end, id'
            )]

    def add_timetable_entry(self, row: dict) -> dict:
        values = {'kch': None, 'credit': None, 'note': None, **_entry(row),
                  'source': 'manual', 'updated_at': now(), 'source_ref': None}
        with self.connect() as db:
            res = dict(db.execute(
                TIMETABLE_INSERT + f' RETURNING id, {TIMETABLE_COLUMNS}', values
            ).fetchone())
        self._bump()
        return res

    def update_timetable_entry(self, entry_id: int, fields: dict) -> dict | None:
        stamp = now()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row_raw = db.execute('SELECT * FROM timetable WHERE id = ?', (entry_id,)).fetchone()
            if row_raw is None:
                return None
            row = dict(row_raw)
            values = _entry({k: fields.get(k, row[k]) for k in TIMETABLE_FIELDS})
            # 分段编辑后再删除时，仍要拦住来源中的原始排课。老库记录在首次编辑时补指纹。
            ref = row['source_ref']
            if row['source'] != 'manual' and not ref:
                ref = _timetable_ref(row)
            assignments = ', '.join(f'{k}=:{k}' for k in TIMETABLE_FIELDS)
            res = dict(db.execute(
                f'UPDATE timetable SET {assignments}, updated_at=:updated_at, source_ref=:source_ref '
                f'WHERE id=:id RETURNING id, {TIMETABLE_COLUMNS}',
                dict(values, id=entry_id, updated_at=stamp, source_ref=ref),
            ).fetchone())
            if row['source'] != 'manual' and ('note' in fields or res.get('note')):
                _sync_timetable_note(db, {**res, 'source_ref': ref}, stamp, previous=row, ref=ref)
        self._bump()
        return res

    def delete_timetable_entry(self, entry_id: int) -> bool:
        with self.connect() as db:
            row = db.execute('DELETE FROM timetable WHERE id = ? RETURNING *', (entry_id,)).fetchone()
            if row is None:
                return False
            if row['source'] != 'manual':
                db.execute(
                    "INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES ('timetable', ?, ?)",
                    (row['source_ref'] or _timetable_ref(row), now()),
                )
        self._bump()
        return True

    def replace_timetable(self, rows: list[dict], source: str = 'import') -> list[dict]:
        stamp = now()
        accepted = []
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            deleted = {r['ref'] for r in db.execute("SELECT ref FROM ignored WHERE kind = 'timetable'")}
            existing = [dict(r) for r in db.execute("SELECT * FROM timetable WHERE source <> 'manual' ORDER BY id")]
            persisted_notes = _load_persisted_timetable_notes(db)
            notes_by_ref, notes_by_slot = _timetable_notes(existing, persisted_notes)
            other_non_manual = [r for r in existing if r['source'] != source]
            other_by_ref = {r['source_ref'] or _timetable_ref(r): r for r in other_non_manual}
            other_by_slot: dict[tuple, dict] = {}
            for r in other_non_manual:
                other_by_slot.setdefault(_timetable_slot(r), r)

            to_insert: list[dict] = []
            incoming_slots: set[tuple] = set()
            matched_other_ids: set[int] = set()
            for row in rows:
                values = {'room': '', 'teacher': '', 'kch': None, 'credit': None, 'note': None, **row,
                          'source': source, 'updated_at': stamp}
                ref = values['source_ref'] = _timetable_ref(values)
                if ref in deleted:
                    continue
                slot = _timetable_slot(values)
                slot_key = _timetable_slot_key(values)
                explicit_note = _field(values.get('note'), '备注', limit=1000) or None
                preserved = notes_by_ref.get(ref) or notes_by_slot.get(slot_key)
                values['note'] = preserved or explicit_note

                if source == 'import':
                    # 导入课表只替换上次 import 行，绝不物理删除教务等已有来源课程；
                    # 同槽位重叠时保留原教务课程（代码/学分/来源/备注），不插入重复幽灵行。
                    kept_other = other_by_ref.get(ref) or other_by_slot.get(slot)
                    if kept_other is not None:
                        kept = dict(kept_other)
                        if not kept.get('note') and values['note']:
                            db.execute(
                                'UPDATE timetable SET note = ?, updated_at = ? WHERE id = ?',
                                (values['note'], stamp, kept['id']),
                            )
                            kept['note'] = values['note']
                            kept['updated_at'] = stamp
                            kept_other['note'] = values['note']
                        if kept.get('note'):
                            _sync_timetable_note(db, kept, stamp, ref=kept.get('source_ref') or _timetable_ref(kept))
                        if kept['id'] not in matched_other_ids:
                            matched_other_ids.add(kept['id'])
                            accepted.append(kept)
                        continue

                to_insert.append(values)
                incoming_slots.add(slot)
                accepted.append(values)

            db.execute('DELETE FROM timetable WHERE source = ?', (source,))
            if source != 'import' and incoming_slots:
                # 教务等权威来源覆盖到曾手动导入的同槽位课程时，移除 import 影子行（备注已继承），避免重复。
                db.executemany(
                    'DELETE FROM timetable WHERE id = ?',
                    ((r['id'],) for r in other_non_manual if r['source'] == 'import' and _timetable_slot(r) in incoming_slots),
                )
            db.executemany(TIMETABLE_INSERT, to_insert)
            for values in to_insert:
                if values.get('note'):
                    _sync_timetable_note(db, values, stamp, ref=values['source_ref'])
        self._bump()
        return accepted

    def clear_timetable(self) -> None:
        with self.connect() as db:
            db.execute('DELETE FROM timetable')
            db.execute("DELETE FROM ignored WHERE kind = 'timetable'")
            db.execute('DELETE FROM timetable_notes')
        self._bump()

    def list_schedule_events(self, *, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
        """按 start_at、id 返回日程。from/to 为 YYYY-MM-DD，取与 [from 00:00, to 次日 00:00) 相交的事件。"""
        window_start = None
        window_end = None
        if isinstance(date_from, str) and not date_from.strip():
            date_from = None
        if isinstance(date_to, str) and not date_to.strip():
            date_to = None
        if date_from is not None:
            window_start = f'{_schedule_day(date_from, "from").isoformat()}T00:00:00'
        if date_to is not None:
            window_end = f'{(_schedule_day(date_to, "to") + timedelta(days=1)).isoformat()}T00:00:00'
        if window_start is not None and window_end is not None and window_start >= window_end:
            raise ScheduleValidationError('from 不能晚于 to')
        sql = f'SELECT {SCHEDULE_SELECT} FROM schedule_events'
        clauses: list[str] = []
        params: list[str] = []
        # 半开窗口：结束恰好落在窗起点、或开始恰好落在窗终点，都不算相交。
        if window_start is not None:
            clauses.append('end_at > ?')
            params.append(window_start)
        if window_end is not None:
            clauses.append('start_at < ?')
            params.append(window_end)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY start_at, id'
        with self.connect() as db:
            return [public_schedule_row(dict(row)) for row in db.execute(sql, params)]

    def create_schedule_event(self, payload: dict, *, source: str = 'manual') -> dict:
        if source not in SCHEDULE_SOURCES:
            raise ScheduleValidationError('来源无效')
        fields = validate_schedule_fields(payload)
        stamp = now()
        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute(
                        SCHEDULE_INSERT,
                        {**fields, 'source': source, 'created_at': stamp, 'updated_at': stamp},
                    ).fetchone()
                    saved = public_schedule_row(dict(row))
                    new_ver = self._write_revision_in_tx(db, stamp)
                self._version = new_ver
        return saved

    def update_schedule_event(self, event_id: int, payload: dict) -> dict | None:
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
            raise ScheduleValidationError('id 必须是正整数')
        if not isinstance(payload, dict):
            raise ScheduleValidationError('请求体必须是 JSON 对象')
        unknown = sorted(set(payload) - SCHEDULE_WRITABLE)
        if unknown:
            raise ScheduleValidationError('包含不支持的字段：' + '、'.join(unknown))
        if not any(key in payload for key in SCHEDULE_WRITABLE):
            raise ScheduleValidationError('没有要更新的字段')
        stamp = now()
        saved = None
        new_ver = None
        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    existing = db.execute(
                        f'SELECT {SCHEDULE_SELECT} FROM schedule_events WHERE id = ?',
                        (event_id,),
                    ).fetchone()
                    if existing is not None:
                        fields = validate_schedule_fields(payload, existing=dict(existing))
                        row = db.execute(
                            SCHEDULE_UPDATE,
                            {**fields, 'id': event_id, 'updated_at': stamp},
                        ).fetchone()
                        saved = public_schedule_row(dict(row))
                        new_ver = self._write_revision_in_tx(db, stamp)
                if new_ver is not None:
                    self._version = new_ver
        return saved

    def delete_schedule_event(self, event_id: int) -> bool:
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
            return False
        new_ver = None
        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute(
                        'DELETE FROM schedule_events WHERE id = ? RETURNING id',
                        (event_id,),
                    ).fetchone()
                    if row is not None:
                        new_ver = self._write_revision_in_tx(db)
                if new_ver is not None:
                    self._version = new_ver
        return new_ver is not None

    def list_timetable_ignored(self) -> list[dict]:
        with contextlib.closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT kind, ref, created_at FROM ignored WHERE kind = 'timetable' ORDER BY created_at ASC, ref ASC"
                )
            ]

    def _run_timetable_batch(
        self,
        operations: list[dict],
        *,
        rows: list[dict],
        db: sqlite3.Connection | None,
    ) -> tuple[list[dict], dict]:
        """按顺序在内存快照（db=None）或 SQLite 事务（db!=None）中执行整批课表操作。"""
        simulate = db is None
        stamp = now()
        rows_by_id: dict[int, dict] = {int(r['id']): dict(r) for r in rows}
        next_virtual_id = -1
        results: list[dict] = []
        summary = {'operations': len(operations), 'added': 0, 'updated': 0, 'deleted': 0, 'ignored_recorded': 0}

        def ordered_rows() -> list[dict]:
            return sorted(rows_by_id.values(), key=lambda r: (int(r['day']), int(r['start']), int(r['end']), int(r['id'])))

        def do_insert(validated: dict) -> dict:
            nonlocal next_virtual_id
            values = {**validated, 'source': 'manual', 'updated_at': stamp, 'source_ref': None}
            if simulate:
                vid = next_virtual_id
                next_virtual_id -= 1
                stored = {**values, 'id': vid}
                rows_by_id[vid] = stored
                return public_timetable_row({**stored, 'id': None, 'updated_at': None})
            assert db is not None
            saved = dict(db.execute(
                TIMETABLE_INSERT + f' RETURNING id, {TIMETABLE_COLUMNS}, source_ref', values
            ).fetchone())
            rows_by_id[int(saved['id'])] = saved
            return public_timetable_row(saved)

        def do_update(existing: dict, fields: dict, index: int) -> tuple[dict, dict]:
            before = public_timetable_row(existing)
            if simulate and int(existing['id']) < 0:
                before = {**before, 'id': None, 'updated_at': None}
            merged = {k: (fields[k] if k in fields else existing[k]) for k in TIMETABLE_FIELDS}
            validated = _normalize_validated_entry(merged, index)
            ref = existing.get('source_ref')
            if existing['source'] != 'manual' and not ref:
                ref = _timetable_ref(existing)
            if simulate:
                updated = {**existing, **validated, 'source_ref': ref}
                rows_by_id[int(existing['id'])] = updated
                after = public_timetable_row(updated)
                if int(existing['id']) < 0:
                    after = {**after, 'id': None, 'updated_at': None}
                return before, after
            assert db is not None
            assignments = ', '.join(f'{k}=:{k}' for k in TIMETABLE_FIELDS)
            saved = dict(db.execute(
                f'UPDATE timetable SET {assignments}, updated_at=:updated_at, source_ref=:source_ref '
                f'WHERE id=:id RETURNING id, {TIMETABLE_COLUMNS}, source_ref',
                dict(validated, id=int(existing['id']), updated_at=stamp, source_ref=ref),
            ).fetchone())
            if existing['source'] != 'manual' and ('note' in fields or saved.get('note')):
                _sync_timetable_note(db, saved, stamp, previous=existing, ref=ref)
            rows_by_id[int(saved['id'])] = saved
            return before, public_timetable_row(saved)

        def do_delete(existing: dict) -> tuple[dict, bool]:
            before = public_timetable_row(existing)
            if simulate and int(existing['id']) < 0:
                before = {**before, 'id': None, 'updated_at': None}
            ignored = existing['source'] != 'manual'
            rows_by_id.pop(int(existing['id']), None)
            if not simulate:
                assert db is not None
                row = db.execute('DELETE FROM timetable WHERE id = ? RETURNING *', (int(existing['id']),)).fetchone()
                if row is not None and row['source'] != 'manual':
                    db.execute(
                        "INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES ('timetable', ?, ?)",
                        (row['source_ref'] or _timetable_ref(row), stamp),
                    )
            return before, ignored

        for idx, op in enumerate(operations):
            if not isinstance(op, dict):
                raise AgentValidationError('invalid_request', '每条操作必须是 JSON 对象', index=idx)
            op_name = op.get('op')
            if not isinstance(op_name, str) or not op_name:
                raise AgentValidationError('unknown_op', '缺少有效的 op 字段', index=idx)
            client_ref = _validate_client_ref(op, idx)

            if op_name == 'add':
                _check_op_keys(op, frozenset({'op', 'entry', 'client_ref'}), idx)
                entry_in = _check_dict_keys(op.get('entry'), TIMETABLE_WRITABLE_SET, 'entry', idx, non_empty=True)
                validated = _normalize_validated_entry(entry_in, idx)
                after = do_insert(validated)
                summary['added'] += 1
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': 'add',
                    'status': 'would_add' if simulate else 'added',
                    'id': after['id'],
                    'before': None,
                    'after': after,
                })

            elif op_name == 'update':
                _check_op_keys(op, frozenset({'op', 'id', 'fields', 'client_ref'}), idx)
                entry_id = _validate_positive_id(op.get('id'), idx)
                fields_in = _check_dict_keys(op.get('fields'), TIMETABLE_WRITABLE_SET, 'fields', idx, non_empty=True)
                existing = rows_by_id.get(entry_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={entry_id} 的课表记录', index=idx, extra={'id': entry_id})
                before, after = do_update(existing, fields_in, idx)
                summary['updated'] += 1
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': 'update',
                    'status': 'would_update' if simulate else 'updated',
                    'id': entry_id,
                    'before': before,
                    'after': after,
                })

            elif op_name == 'delete':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                entry_id = _validate_positive_id(op.get('id'), idx)
                existing = rows_by_id.get(entry_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={entry_id} 的课表记录', index=idx, extra={'id': entry_id})
                before, ignored = do_delete(existing)
                summary['deleted'] += 1
                if ignored:
                    summary['ignored_recorded'] += 1
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': 'delete',
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': entry_id,
                    'ignored_recorded': ignored,
                    'before': before,
                    'after': None,
                })

            elif op_name == 'upsert':
                _check_op_keys(op, frozenset({'op', 'match', 'entry', 'client_ref'}), idx)
                norm_match = _normalize_match(op.get('match'), idx)
                entry_in = _check_dict_keys(op.get('entry'), TIMETABLE_WRITABLE_SET, 'entry', idx, non_empty=True)
                matched = [r for r in ordered_rows() if _row_matches(r, norm_match)]
                if len(matched) > 1:
                    matched_ids = [int(r['id']) if int(r['id']) > 0 else None for r in matched]
                    raise AgentValidationError(
                        'ambiguous_match',
                        f'upsert 匹配到 {len(matched)} 条课表记录，存在歧义，请缩小 match 条件或改用按 id 更新',
                        index=idx,
                        extra={'matched_count': len(matched), 'matched_ids': matched_ids},
                    )
                if not matched:
                    defaults = {k: v for k, v in norm_match.items() if k in TIMETABLE_WRITABLE_SET}
                    validated = _normalize_validated_entry({**defaults, **entry_in}, idx)
                    after = do_insert(validated)
                    summary['added'] += 1
                    results.append({
                        'index': idx,
                        'client_ref': client_ref,
                        'op': 'upsert',
                        'status': 'would_add' if simulate else 'added',
                        'id': after['id'],
                        'before': None,
                        'after': after,
                    })
                else:
                    existing = matched[0]
                    before, after = do_update(existing, entry_in, idx)
                    summary['updated'] += 1
                    results.append({
                        'index': idx,
                        'client_ref': client_ref,
                        'op': 'upsert',
                        'status': 'would_update' if simulate else 'updated',
                        'id': after['id'],
                        'before': before,
                        'after': after,
                    })

            elif op_name == 'update_course':
                _check_op_keys(op, frozenset({'op', 'name', 'kch', 'fields', 'client_ref'}), idx)
                course_name, course_kch = _normalize_course_selector(op, idx)
                fields_in = _check_dict_keys(op.get('fields'), TIMETABLE_WRITABLE_SET, 'fields', idx, non_empty=True)
                matched = [
                    r for r in ordered_rows()
                    if r['name'] == course_name and (course_kch is None or (r.get('kch') or None) == course_kch)
                ]
                if not matched:
                    suffix = f'（kch={course_kch}）' if course_kch else ''
                    raise AgentValidationError(
                        'not_found',
                        f'未找到课程「{course_name}」{suffix}',
                        index=idx,
                        extra={'name': course_name, 'kch': course_kch},
                    )
                befores = []
                afters = []
                ids = []
                for existing in matched:
                    before, after = do_update(existing, fields_in, idx)
                    befores.append(before)
                    afters.append(after)
                    ids.append(after['id'])
                summary['updated'] += len(matched)
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': 'update_course',
                    'status': 'would_update' if simulate else 'updated',
                    'id': None,
                    'ids': ids,
                    'affected_count': len(matched),
                    'before': befores,
                    'after': afters,
                })

            elif op_name == 'delete_course':
                _check_op_keys(op, frozenset({'op', 'name', 'kch', 'client_ref'}), idx)
                course_name, course_kch = _normalize_course_selector(op, idx)
                matched = [
                    r for r in ordered_rows()
                    if r['name'] == course_name and (course_kch is None or (r.get('kch') or None) == course_kch)
                ]
                if not matched:
                    suffix = f'（kch={course_kch}）' if course_kch else ''
                    raise AgentValidationError(
                        'not_found',
                        f'未找到课程「{course_name}」{suffix}',
                        index=idx,
                        extra={'name': course_name, 'kch': course_kch},
                    )
                befores = []
                ids = []
                ignored_count = 0
                for existing in matched:
                    before, ignored = do_delete(existing)
                    befores.append(before)
                    ids.append(before['id'])
                    if ignored:
                        ignored_count += 1
                summary['deleted'] += len(matched)
                summary['ignored_recorded'] += ignored_count
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': 'delete_course',
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': None,
                    'ids': ids,
                    'affected_count': len(matched),
                    'ignored_count': ignored_count,
                    'before': befores,
                    'after': None,
                })

            else:
                raise AgentValidationError(
                    'unknown_op',
                    f'不支持的操作类型：{op_name}',
                    index=idx,
                    extra={'op': op_name},
                )

        return results, summary

    def apply_timetable_operations(
        self,
        operations: list[dict],
        *,
        dry_run: bool = True,
        expected_revision: int | None = None,
        backup_dir: Path | None = None,
        root_dir: Path | None = None,
    ) -> dict:
        if not isinstance(operations, list):
            raise AgentValidationError('invalid_request', 'operations 必须是数组')
        if not operations:
            raise AgentValidationError('empty_operations', 'operations 至少需要包含 1 条操作')
        if len(operations) > MAX_AGENT_OPERATIONS:
            raise AgentValidationError(
                'too_many_operations',
                f'单次最多支持 {MAX_AGENT_OPERATIONS} 条操作',
                extra={'max_operations': MAX_AGENT_OPERATIONS, 'count': len(operations)},
            )

        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                current_rev = max(self._version, self._read_db_revision(db))
                self._version = current_rev
                if expected_revision is not None and expected_revision != current_rev:
                    raise AgentRevisionConflict(current_rev, expected_revision)
                snapshot_rows = [
                    dict(r)
                    for r in db.execute(f'SELECT id, {TIMETABLE_COLUMNS}, source_ref FROM timetable ORDER BY day, start, end, id')
                ]
                ignored_rows = [
                    dict(r)
                    for r in db.execute(
                        "SELECT kind, ref, created_at FROM ignored WHERE kind = 'timetable' ORDER BY created_at ASC, ref ASC"
                    )
                ]

            # 阶段 1：先在内存快照上完整校验与预演，任何错误都不触碰库或备份文件。
            sim_results, sim_summary = self._run_timetable_batch(operations, rows=snapshot_rows, db=None)
            if dry_run:
                return {
                    'ok': True,
                    'dry_run': True,
                    'applied': False,
                    'revision': current_rev,
                    'previous_revision': current_rev,
                    'backup_path': None,
                    'summary': sim_summary,
                    'results': sim_results,
                }

            # 阶段 2：落盘前保存当前课表 + ignored 快照。
            backup_rel: str | None = None
            if backup_dir is not None:
                backup_dir.mkdir(parents=True, exist_ok=True)
                utc_now = datetime.now(timezone.utc)
                fname = f"timetable-{utc_now.strftime('%Y%m%dT%H%M%S_%fZ')}.json"
                backup_file = backup_dir / fname
                backup_payload = {
                    'captured_at': utc_now.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                    'revision': current_rev,
                    'timetable': snapshot_rows,
                    'ignored': ignored_rows,
                }
                backup_file.write_text(json.dumps(backup_payload, ensure_ascii=False, indent=2), encoding='utf-8')
                if root_dir is not None:
                    try:
                        backup_rel = backup_file.resolve().relative_to(root_dir.resolve()).as_posix()
                    except ValueError:
                        backup_rel = backup_file.as_posix()
                else:
                    backup_rel = backup_file.as_posix()

            # 阶段 3：单事务 BEGIN IMMEDIATE 原子提交，同时在事务内推进 store_revision。
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    live_rev = max(self._version, self._read_db_revision(db))
                    if expected_revision is not None and expected_revision != live_rev:
                        raise AgentRevisionConflict(live_rev, expected_revision)
                    live_rows = [
                        dict(r)
                        for r in db.execute(
                            f'SELECT id, {TIMETABLE_COLUMNS}, source_ref FROM timetable ORDER BY day, start, end, id'
                        )
                    ]
                    real_results, real_summary = self._run_timetable_batch(operations, rows=live_rows, db=db)
                    new_rev = self._write_revision_in_tx(db)

            self._version = new_rev
            return {
                'ok': True,
                'dry_run': False,
                'applied': True,
                'revision': new_rev,
                'previous_revision': live_rev,
                'backup_path': backup_rel,
                'summary': real_summary,
                'results': real_results,
            }

    def set_meta(self, key: str, value: str) -> None:
        with self.connect() as db:
            db.execute(
                'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                (key, str(value), now()),
            )
        self._bump()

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
        self._bump()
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

    @staticmethod
    def _parse_stored_term_settings(raw: str | None) -> dict | None:
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        if not isinstance(parsed, dict):
            return None
        try:
            return validate_term_settings(parsed)
        except ValueError:
            return None

    def get_term_settings(self) -> dict:
        with contextlib.closing(self.connect()) as db:
            row = db.execute('SELECT value FROM meta WHERE key = ?', (META_TERM_SETTINGS,)).fetchone()
        stored = self._parse_stored_term_settings(row['value'] if row is not None else None)
        if stored is not None:
            return {'configured': True, **stored}
        return {
            'configured': False,
            'manual': False,
            'start': None,
            'weeks': None,
            'times': list(DEFAULT_TERM_TIMES),
            'duration': DEFAULT_TERM_DURATION,
        }

    def get_term_with_calendar(self, *, today: date | None = None) -> dict:
        return {**self.get_term_settings(), 'calendar': self.get_calendar(today=today)}

    def set_term_settings(self, payload: dict) -> dict:
        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute('SELECT value FROM meta WHERE key = ?', (META_TERM_SETTINGS,)).fetchone()
                    existing = self._parse_stored_term_settings(row['value'] if row is not None else None)
                    validated = validate_term_settings(payload, existing=existing)
                    stamp = now()
                    db.execute(
                        'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
                        'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                        (META_TERM_SETTINGS, json.dumps(validated, ensure_ascii=False), stamp),
                    )
                    new_rev = self._write_revision_in_tx(db, stamp)
            self._version = new_rev
        return {'configured': True, **validated, 'calendar': self.get_calendar()}

    def upsert(self, data, *, protect_manual_deadline=False, expected_deadline=None):
        written = self.upsert_many(
            [data], protect_manual_deadline=protect_manual_deadline, expected_deadline=expected_deadline
        )
        return written[0] if written else None

    def upsert_many(
        self, items, *, protect_manual_deadline=False, expected_deadline=None,
        device_snapshot=False, _db=None,
    ):
        tasks = [prepare(item) for item in items]
        written: list[dict] = []
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            if _db is None:
                db.execute('BEGIN IMMEDIATE')
            # 仅跳过「彻底删除」表中的永久屏蔽项；「已忽略」条目照常入库以便展示标题和随时恢复。
            permanently_deleted = {(r['kind'], r['ref']) for r in db.execute('SELECT kind, ref FROM deleted')}
            for task in tasks:
                if ('task', task['id']) in permanently_deleted or (
                    'course', f"{task['source']}|{task.get('course') or ''}"
                ) in permanently_deleted:
                    continue
                previous = db.execute('SELECT * FROM tasks WHERE id = ?', (task['id'],)).fetchone()
                observed_done = task['status'] == 'done'
                status_merge = db.execute(
                    'SELECT kind FROM task_status_merge WHERE id = ?', (task['id'],)
                ).fetchone() if previous else None
                kind = status_merge['kind'] if status_merge else None
                if previous:
                    if protect_manual_deadline and task['source'] == previous['source'] == 'manual':
                        saved = previous['due_at'], previous['due_date_hint']
                        incoming = task['due_at'], task['due_date_hint']
                        if saved == incoming:
                            written.append(dict(previous))
                            continue
                        if saved != expected_deadline:
                            raise ManualDeadlineConflict(*saved)
                        task['status'], task['confirmed_at'] = previous['status'], previous['confirmed_at']
                    task['created_at'] = previous['created_at']
                    task['updated_at'] = now()
                    keep_done = previous['status'] == 'done' and (
                        previous['confirmed_at'] or kind == 'device_done' or device_snapshot
                    )
                    if kind == 'explicit' or keep_done or (device_snapshot and not observed_done):
                        task['status'], task['confirmed_at'] = previous['status'], previous['confirmed_at']
                if device_snapshot and observed_done and (not previous or previous['status'] != 'done') and kind != 'explicit':
                    # Hold a phone completion until the PC adapter also observes it.
                    db.execute("INSERT OR IGNORE INTO task_status_merge VALUES (?, 'device_done')", (task['id'],))
                elif not device_snapshot and observed_done and kind == 'device_done':
                    db.execute('DELETE FROM task_status_merge WHERE id = ?', (task['id'],))
                db.execute('INSERT INTO tasks (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ') ON CONFLICT(id) DO UPDATE SET ' + ','.join(f'{k}=excluded.{k}' for k in FIELDS if k not in ('id', 'created_at')), tuple(task[k] for k in FIELDS))
                written.append(task)
            hashed = [t for t in written if ':' not in t['id'] and t['source'] != 'manual']
            if hashed:
                row = db.execute("SELECT value FROM meta WHERE key='device_task_platforms'").fetchone()
                mapping = json.loads(row['value']) if row else {}
                mapping.update({t['id']: t['source'] for t in hashed})
                self._device_meta(db, 'device_task_platforms', mapping)
        if written and _db is None:
            self._bump()
        return written

    def prune_completed(self, *, _db=None) -> int:
        """清理已完成的作业和通知：截止时间已过，或没有截止时间。

        保留考试与课程历史、截止时间仍在未来的已完成项（提前交）、
        未完成任务（含已过期未交），以及可恢复的忽略项。
        """
        cutoff = now()
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            cur = db.execute(
                """DELETE FROM tasks WHERE status='done' AND type IN ('homework', 'notice')
                   AND (due_at IS NULL OR due_at < ?)
                   AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='task' AND ref=tasks.id)
                   AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='course' AND ref=tasks.source || '|' || tasks.course)""",
                (cutoff,),
            )
            removed = cur.rowcount
        if removed and _db is None:
            self._bump()
        return removed

    def prune_expired_exams(self, retention_days: int = 7, *, _db=None) -> int:
        """删除已结束超过 retention_days 天的考试（默认 7 天）。

        结束时间与前端 examLifecycle 同口径：
        - start+due 且 due > start：结束 = due；
        - 只有 start（或 due <= start）：结束 = 开考日次日 00:00；
        - 只有 due：结束 = due；
        - 没有任何时间（时间未公布）：无法判断，保留。
        被忽略的单条/整门考试保留；未结束/待考考试不删。
        """
        def parse_iso(value):
            if not value:
                return None
            try:
                parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            except ValueError:
                return None
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(BEIJING_TZ).replace(tzinfo=None)
            return parsed

        cutoff = datetime.fromisoformat(now()) - timedelta(days=retention_days)
        removed = 0
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            rows = db.execute("SELECT id, start_at, due_at FROM tasks WHERE type = 'exam'").fetchall()
            for row in rows:
                start = parse_iso(row['start_at'])
                due = parse_iso(row['due_at'])
                if start and due and due > start:
                    ended = due
                elif start:
                    ended = (start + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                elif due:
                    ended = due
                else:
                    ended = None
                if ended is None or ended >= cutoff:
                    continue
                cur = db.execute(
                    """DELETE FROM tasks WHERE id = ? AND type = 'exam'
                       AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='task' AND ref=tasks.id)
                       AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='course' AND ref=tasks.source || '|' || tasks.course)""",
                    (row['id'],),
                )
                removed += cur.rowcount
        if removed and _db is None:
            self._bump()
        return removed

    def prune_non_homework_quizzes(self, source: str | None = None, *, _db=None) -> int:
        """清理学习通/雨课堂历史库中误落入 homework 的章节测验/练习条目。"""
        sources = (source,) if source in QUIZ_FILTER_SOURCES else tuple(sorted(QUIZ_FILTER_SOURCES))
        if not sources:
            return 0
        placeholders = ','.join('?' for _ in sources)
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            rows = db.execute(
                f"SELECT id, title, due_at FROM tasks WHERE type = 'homework' AND source IN ({placeholders})",
                sources,
            ).fetchall()
            to_delete = [
                (r['id'],)
                for r in rows
                if is_chapter_quiz_or_exercise(r['title'], r['due_at'])
            ]
            if not to_delete:
                return 0
            db.executemany('DELETE FROM tasks WHERE id = ?', to_delete)
            removed = len(to_delete)
        if _db is None:
            self._bump()
        return removed

    def delete_task(self, task_id: str, *, _db=None) -> int:
        """彻底删除单条任务：删 tasks 行、移除 ignored 记录、写入 deleted 永久屏蔽键。"""
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            if _db is None:
                db.execute('BEGIN IMMEDIATE')
            cur = db.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
            db.execute("DELETE FROM ignored WHERE kind = 'task' AND ref = ?", (task_id,))
            db.execute(
                "INSERT OR IGNORE INTO deleted (kind, ref, created_at) VALUES ('task', ?, ?)",
                (task_id, now()),
            )
            removed = cur.rowcount
        if _db is None:
            self._bump()
        return removed

    def delete_course(self, source: str, course: str) -> dict[str, int]:
        """彻底删除整门课：删 tasks/online_courses 行、移除 ignored 记录、写入 deleted 永久屏蔽键。"""
        ref = f'{source}|{course}'
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute(
                "DELETE FROM ignored WHERE kind = 'task' AND ref IN "
                "(SELECT id FROM tasks WHERE source = ? AND course = ?)", (source, course),
            )
            t_cur = db.execute('DELETE FROM tasks WHERE source = ? AND course = ?', (source, course))
            oc_cur = db.execute('DELETE FROM online_courses WHERE source = ? AND name = ?', (source, course))
            db.execute("DELETE FROM ignored WHERE kind = 'course' AND ref = ?", (ref,))
            db.execute(
                "INSERT OR IGNORE INTO deleted (kind, ref, created_at) VALUES ('course', ?, ?)",
                (ref, now()),
            )
            res = {'tasks_deleted': t_cur.rowcount, 'online_courses_deleted': oc_cur.rowcount}
        self._bump()
        return res

    def deleted(self) -> set[tuple[str, str]]:
        with self.connect() as db:
            return {(row['kind'], row['ref']) for row in db.execute('SELECT kind, ref FROM deleted')}

    def ignore(self, kind: str, ref: str, *, _db=None) -> bool:
        """可撤销隐藏。已彻底删除的项不能重新进入恢复列表。"""
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            if _db is None:
                db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM deleted WHERE kind = ? AND ref = ?', (kind, ref)).fetchone():
                return False
            db.execute(
                'INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES (?, ?, ?)',
                (kind, ref, now()),
            )
        if _db is None:
            self._bump()
        return True

    def unignore(self, kind: str, ref: str, *, _db=None) -> int:
        with (contextlib.nullcontext(_db) if _db is not None else self.connect()) as db:
            cur = db.execute('DELETE FROM ignored WHERE kind = ? AND ref = ?', (kind, ref))
            removed = cur.rowcount
        if removed and _db is None:
            self._bump()
        return removed

    def ignored(self) -> set[tuple[str, str]]:
        with self.connect() as db:
            return {(row['kind'], row['ref']) for row in db.execute('SELECT kind, ref FROM ignored')}

    def ignored_list(self) -> list[dict]:
        with self.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT kind, ref, created_at FROM ignored ORDER BY created_at DESC')]
            task_refs = [r['ref'] for r in rows if r['kind'] == 'task']
            titles: dict[str, tuple[str | None, str | None]] = {}
            if task_refs:
                placeholders = ','.join('?' for _ in task_refs)
                for tr in db.execute(f'SELECT id, title, course FROM tasks WHERE id IN ({placeholders})', task_refs):
                    titles[tr['id']] = (tr['title'], tr['course'])
            for r in rows:
                if r['kind'] == 'task' and r['ref'] in titles:
                    title, course = titles[r['ref']]
                    if title:
                        r['title'] = title
                    if course:
                        r['course'] = course
            return rows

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
        self._bump()

    def save_academic_summary(self, source: str, summary: dict | None) -> None:
        """保留最近一次成功获取的官方快照。"""
        if not isinstance(summary, dict) or summary.get('scope') != '当前所有课程':
            return
        fields = ('gpa', 'earned_credits', 'required_credits', 'missing_credits')
        values = [summary.get(field) for field in fields]
        if any(not isinstance(value, str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) for value in values):
            return
        fetched_at = summary.get('fetched_at')
        if not isinstance(fetched_at, str):
            return
        try:
            fetched_at = datetime.fromisoformat(fetched_at)
        except ValueError:
            return
        if fetched_at.tzinfo is not None:
            fetched_at = fetched_at.astimezone(BEIJING_TZ).replace(tzinfo=None)
        with self.connect() as db:
            db.execute(
                '''INSERT INTO academic_summaries
                   (source, gpa, earned_credits, required_credits, missing_credits, scope, fetched_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET
                       gpa = excluded.gpa, earned_credits = excluded.earned_credits,
                       required_credits = excluded.required_credits, missing_credits = excluded.missing_credits,
                       scope = excluded.scope, fetched_at = excluded.fetched_at, updated_at = excluded.updated_at
                   WHERE excluded.fetched_at >= academic_summaries.fetched_at''',
                (source, *values, summary['scope'], fetched_at.isoformat(timespec='seconds'), now()),
            )

    def get_academic_summary(self, source: str) -> dict | None:
        with self.connect() as db:
            row = db.execute('SELECT * FROM academic_summaries WHERE source = ?', (source,)).fetchone()
        return dict(row) if row is not None else None

    def replace_innovation(self, source: str, rows: list[dict], *, complete: bool,
                           fetched_at: str | None = None, status: str = 'error') -> None:
        """记录本次结果，仅在完整时替换上一次成功快照。"""
        with self.connect() as db:
            if complete:
                fields = ('category', 'required', 'earned', 'returned')
                items = [{field: row.get(field) for field in fields} for row in rows]
                db.execute('''INSERT INTO innovation_credits (source, items_json, fetched_at, status)
                              VALUES (?, ?, ?, 'ok')
                              ON CONFLICT(source) DO UPDATE SET
                                  items_json = excluded.items_json, fetched_at = excluded.fetched_at, status = 'ok'
                              WHERE innovation_credits.fetched_at IS NULL
                                 OR excluded.fetched_at >= innovation_credits.fetched_at''',
                           (source, json.dumps(items, ensure_ascii=False), fetched_at or now()))
            else:
                db.execute('''INSERT INTO innovation_credits (source, items_json, fetched_at, status)
                              VALUES (?, '[]', NULL, ?)
                              ON CONFLICT(source) DO UPDATE SET status = excluded.status''',
                           (source, status))

    def list_innovation(self, source: str = 'jw') -> dict:
        with self.connect() as db:
            row = db.execute('SELECT items_json, fetched_at, status FROM innovation_credits WHERE source = ?',
                             (source,)).fetchone()
        if row is None:
            return {'items': [], 'fetched_at': None, 'status': 'idle'}
        return {'items': json.loads(row['items_json']), 'fetched_at': row['fetched_at'], 'status': row['status']}

    def list_scores(self, source: str | None = None) -> list[dict]:
        query = (
            'SELECT source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at '
            'FROM course_scores'
        )
        params = ()
        if source is not None:
            query += ' WHERE source = ?'
            params = (source,)
        with self.connect() as db:
            rows = db.execute(query + ' ORDER BY course, source', params)
            # 旧库可能已写入未经校验的字段，同样只返回成绩白名单。
            return [
                dict(source=row['source'], updated_at=row['updated_at'], **fields)
                for row in rows if (fields := _score_fields(dict(row))) is not None
            ]

    def replace_online_courses(self, source: str, courses: list[dict], *, complete: bool = True) -> list[dict]:
        """按平台写入含视频/章节测验的网课目录；无有效内容课程自动过滤。"""
        stamp = now()
        valid: list[dict] = []
        for row in courses:
            norm = _normalize_online_course(source, row)
            if norm is not None:
                valid.append(norm)
        if not complete and not valid:
            return []
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            deleted_courses = {
                r['ref'] for r in db.execute("SELECT ref FROM deleted WHERE kind = 'course'")
            }
            valid = [c for c in valid if f"{source}|{c['name']}" not in deleted_courses]
            if complete:
                db.execute('DELETE FROM online_courses WHERE source = ?', (source,))
            db.executemany(
                'INSERT OR REPLACE INTO online_courses (source, course_id, name, data, updated_at) '
                'VALUES (?, ?, ?, ?, ?)',
                [
                    (source, c['course_id'], c['name'], json.dumps(c, ensure_ascii=False), stamp)
                    for c in valid
                ],
            )
        self._bump()
        return valid

    def list_online_courses(self) -> tuple[list[dict], str | None]:
        """返回未忽略且未删除、含视频/章节测验的网课列表与最近更新时间（单连接读取）。"""
        courses: list[dict] = []
        latest: str | None = None
        with self.connect() as db:
            hidden = {
                (r['kind'], r['ref'])
                for r in db.execute(
                    "SELECT kind, ref FROM ignored WHERE kind = 'course' "
                    "UNION SELECT kind, ref FROM deleted WHERE kind = 'course'"
                )
            }
            rows = db.execute('SELECT source, course_id, name, data, updated_at FROM online_courses').fetchall()
        for row in rows:
            if ('course', f"{row['source']}|{row['name']}") in hidden:
                continue
            try:
                parsed = json.loads(row['data'])
            except ValueError:
                continue
            norm = _normalize_online_course(row['source'], parsed)
            if norm is None:
                continue
            courses.append(norm)
            upd = row['updated_at']
            if upd and (latest is None or upd > latest):
                latest = upd
        # 未完成课程排前面（按未完成项所在章节号升序、再按课名），全部完成的排后面
        courses.sort(
            key=lambda c: (
                0 if c['next'] is not None else 1,
                c['next']['chapter_no'] if c['next'] is not None else 9999,
                c['name'],
            )
        )
        return courses, latest

    def list(self):
        with self.connect() as db:
            hidden = {
                (r['kind'], r['ref'])
                for r in db.execute(
                    "SELECT kind, ref FROM ignored WHERE kind IN ('task', 'course') "
                    "UNION SELECT kind, ref FROM deleted WHERE kind IN ('task', 'course')"
                )
            }
            rows = [dict(row) for row in db.execute('SELECT * FROM tasks ORDER BY due_at IS NULL, due_at ASC, id ASC')]
        if not hidden:
            return rows
        return [
            t for t in rows
            if ('task', t['id']) not in hidden
            and ('course', f"{t['source']}|{t['course']}") not in hidden
        ]

    def patch(self, task_id, updates, *, _db=None):
        if _db is None:
            with self._write_lock:
                with contextlib.closing(self.connect()) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    task = self.patch(task_id, updates, _db=db)
                    if task is None:
                        return None
                    revision = self._write_revision_in_tx(db)
                self._version = revision
                return task

        db = _db
        row = db.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchone()
        if row is None:
            return None
        task = dict(row)
        task.update(updates)
        task['due_at'] = normalize_due(task['due_at'])
        if task['due_at']:
            task['due_date_hint'] = None
        if updates.get('status') == 'done' and not task.get('confirmed_at'):
            task['confirmed_at'] = now()
        elif task['status'] != 'done':
            task['confirmed_at'] = None
        task['updated_at'] = now()
        db.execute(
            'UPDATE tasks SET status=?, due_at=?, due_date_hint=?, confirmed_at=?, updated_at=? WHERE id=?',
            (task['status'], task['due_at'], task['due_date_hint'], task['confirmed_at'], task['updated_at'], task_id),
        )
        if 'status' in updates and task['source'] != 'manual':
            db.execute("INSERT INTO task_status_merge VALUES (?, 'explicit') "
                       "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind", (task_id,))
        return task

    def list_deleted(self) -> list[dict]:
        with contextlib.closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    'SELECT kind, ref, created_at FROM deleted ORDER BY created_at DESC, kind ASC, ref ASC'
                )
            ]

    def list_tasks_agent(self, *, include_ignored: bool = False) -> list[dict]:
        with contextlib.closing(self.connect()) as db:
            ignored_set = {
                (r['kind'], r['ref'])
                for r in db.execute("SELECT kind, ref FROM ignored WHERE kind IN ('task', 'course')")
            }
            deleted_set = {
                (r['kind'], r['ref'])
                for r in db.execute("SELECT kind, ref FROM deleted WHERE kind IN ('task', 'course')")
            }
            rows = [dict(row) for row in db.execute('SELECT * FROM tasks ORDER BY due_at IS NULL, due_at ASC, id ASC')]
        out: list[dict] = []
        for row in rows:
            if ('task', row['id']) in deleted_set or ('course', f"{row['source']}|{row['course']}") in deleted_set:
                continue
            is_ignored = (
                ('task', row['id']) in ignored_set
                or ('course', f"{row['source']}|{row['course']}") in ignored_set
            )
            if not include_ignored and is_ignored:
                continue
            out.append({**row, 'ignored': is_ignored})
        return out

    def get_state_summary(self, *, today: date | None = None) -> dict:
        with contextlib.closing(self.connect()) as db:
            rev = max(self._version, self._read_db_revision(db))
            self._version = rev
            tasks_total = db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
            tt_rows = [dict(r) for r in db.execute('SELECT name, kch FROM timetable')]
            tt_courses = len({(r['name'], r['kch'] or None) for r in tt_rows})
            scores_total = db.execute('SELECT COUNT(*) FROM course_scores').fetchone()[0]
            schedule_total = db.execute('SELECT COUNT(*) FROM schedule_events').fetchone()[0]
            ignored_rows = [dict(r) for r in db.execute('SELECT kind, ref FROM ignored')]
            deleted_rows = [dict(r) for r in db.execute('SELECT kind, ref FROM deleted')]

        visible_tasks = len(self.list())
        online_courses, _ = self.list_online_courses()
        ignored_by_kind = {'task': 0, 'course': 0, 'timetable': 0, 'score': 0}
        for r in ignored_rows:
            if r['kind'] in ignored_by_kind:
                ignored_by_kind[r['kind']] += 1
        deleted_by_kind = {'task': 0, 'course': 0}
        for r in deleted_rows:
            if r['kind'] in deleted_by_kind:
                deleted_by_kind[r['kind']] += 1
        return {
            'revision': rev,
            'counts': {
                'tasks': tasks_total,
                'tasks_visible': visible_tasks,
                'timetable': len(tt_rows),
                'courses': tt_courses,
                'online_courses': len(online_courses),
                'grades': scores_total,
                'schedule': schedule_total,
                'ignored': {'total': len(ignored_rows), **ignored_by_kind},
                'deleted': {'total': len(deleted_rows), **deleted_by_kind},
            },
            'schedule_count': schedule_total,
            'calendar': self.get_calendar(today=today),
            'term': self.get_term_settings(),
        }

    @staticmethod
    def _validate_task_text(value, label: str, index: int, *, required: bool, max_len: int) -> str | None:
        if value is None:
            if required:
                raise AgentValidationError('validation_error', f'{label} 不能为空', index=index, extra={'field': label})
            return None
        if not isinstance(value, str) or len(value) > max_len or re.search(r'[\x00\ud800-\udfff]', value):
            raise AgentValidationError('validation_error', f'{label} 内容无效或过长', index=index, extra={'field': label})
        cleaned = value.strip()
        if not cleaned:
            if required:
                raise AgentValidationError('validation_error', f'{label} 不能为空', index=index, extra={'field': label})
            return None
        return cleaned

    @staticmethod
    def _validate_task_url(value, index: int) -> str | None:
        if value is None or value == '':
            return None
        if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\r\n\x00\ud800-\udfff]', value):
            raise AgentValidationError('validation_error', 'url 格式无效或过长', index=index, extra={'field': 'url'})
        cleaned = value.strip()
        if not cleaned:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
            raise AgentValidationError('validation_error', 'url 必须是合法的 http/https 链接', index=index, extra={'field': 'url'})
        return cleaned

    def _validate_task_fields(
        self,
        raw: dict,
        index: int,
        *,
        is_add: bool,
        existing: dict | None = None,
        stamp: str,
    ) -> dict:
        out: dict = dict(existing) if existing is not None else {}

        if is_add or 'title' in raw:
            out['title'] = self._validate_task_text(raw.get('title'), 'title', index, required=True, max_len=512)

        if is_add or 'type' in raw:
            t_val = raw.get('type')
            if not isinstance(t_val, str) or t_val not in TASK_TYPES:
                raise AgentValidationError(
                    'validation_error',
                    f'type 必须是 {", ".join(sorted(TASK_TYPES))} 之一',
                    index=index,
                    extra={'field': 'type'},
                )
            out['type'] = t_val

        if is_add or 'course' in raw:
            out['course'] = self._validate_task_text(raw.get('course'), 'course', index, required=False, max_len=256)

        if is_add or 'start_at' in raw:
            try:
                out['start_at'] = normalize_due(raw.get('start_at'))
            except (ValueError, TypeError) as exc:
                raise AgentValidationError('validation_error', f'start_at 无效：{exc}', index=index, extra={'field': 'start_at'}) from None

        has_due_in = 'due_at' in raw
        has_hint_in = 'due_date_hint' in raw
        norm_due_in = None
        norm_hint_in = None
        if has_due_in:
            try:
                norm_due_in = normalize_due(raw.get('due_at'))
            except (ValueError, TypeError) as exc:
                raise AgentValidationError('validation_error', f'due_at 无效：{exc}', index=index, extra={'field': 'due_at'}) from None
        if has_hint_in:
            try:
                norm_hint_in = normalize_date_hint(raw.get('due_date_hint'))
            except (ValueError, TypeError) as exc:
                raise AgentValidationError('validation_error', f'due_date_hint 无效：{exc}', index=index, extra={'field': 'due_date_hint'}) from None

        if norm_due_in is not None and norm_hint_in is not None:
            raise AgentValidationError(
                'validation_error',
                'due_at 与 due_date_hint 互斥，不能同时设置',
                index=index,
                extra={'fields': ['due_at', 'due_date_hint']},
            )

        if is_add:
            out['due_at'] = norm_due_in
            out['due_date_hint'] = norm_hint_in
        else:
            if has_due_in:
                out['due_at'] = norm_due_in
                if norm_due_in is not None:
                    out['due_date_hint'] = None
            if has_hint_in:
                out['due_date_hint'] = norm_hint_in
                if norm_hint_in is not None:
                    out['due_at'] = None

        if is_add or 'url' in raw:
            out['url'] = self._validate_task_url(raw.get('url'), index)

        if 'url_kind' in raw:
            uk = raw.get('url_kind')
            if uk is None:
                uk = 'none'
            if not isinstance(uk, str) or uk not in TASK_URL_KINDS:
                raise AgentValidationError(
                    'validation_error',
                    f'url_kind 必须是 {", ".join(sorted(TASK_URL_KINDS))} 之一',
                    index=index,
                    extra={'field': 'url_kind'},
                )
            out['url_kind'] = uk
        elif is_add:
            out['url_kind'] = 'detail' if out.get('url') else 'none'

        if 'status' in raw:
            st_val = raw.get('status')
            if not isinstance(st_val, str) or st_val not in TASK_STATUSES:
                raise AgentValidationError(
                    'validation_error',
                    f'status 必须是 {", ".join(sorted(TASK_STATUSES))} 之一',
                    index=index,
                    extra={'field': 'status'},
                )
            out['status'] = st_val
        elif is_add:
            out['status'] = 'todo'

        if is_add:
            out['source'] = 'manual'
            out['native_id'] = None
            out['source_state'] = 'manual'
            out['last_synced_at'] = None
            out['confirmed_at'] = stamp if out['status'] == 'done' else None
            out['created_at'] = stamp
            out['updated_at'] = stamp
        else:
            if out['status'] == 'done':
                if not out.get('confirmed_at'):
                    out['confirmed_at'] = stamp
            else:
                out['confirmed_at'] = None
            out['updated_at'] = stamp

        return out

    @staticmethod
    def _resolve_kind_ref(op: dict, allowed_kinds: frozenset[str], index: int) -> tuple[str, str]:
        task_id = op.get('task_id')
        source = op.get('source')
        course = op.get('course')
        kind = op.get('kind')
        ref = op.get('ref')

        if kind == 'score' and kind in allowed_kinds:
            field = 'ref'
            if source is not None or course is not None:
                if ref is not None:
                    raise AgentValidationError('invalid_request', '使用 source/course 时不要同时传 ref', index=index)
                field = 'source' if source != 'jw' else 'course'
            elif isinstance(ref, str):
                source, _, course = ref.partition('|')
            if task_id is not None:
                raise AgentValidationError('invalid_request', 'kind=score 不支持 task_id', index=index)
            if (source != 'jw' or not isinstance(course, str) or not course.strip()
                    or re.search(r'[\x00\ud800-\udfff]', course)):
                raise AgentValidationError('validation_error', '忽略成绩需要教务来源 jw 和课程名',
                                           index=index, extra={'field': field})
            return 'score', f'jw|{course.strip()}'

        if task_id is not None:
            if kind not in (None, 'task') or ref is not None or source is not None or course is not None:
                raise AgentValidationError('invalid_request', '使用 task_id 时不要同时传 ref/source/course 或其他 kind', index=index)
            if not isinstance(task_id, str) or not task_id.strip():
                raise AgentValidationError('validation_error', 'task_id 必须是非空字符串', index=index, extra={'field': 'task_id'})
            kind, ref = 'task', task_id.strip()
        elif source is not None or course is not None:
            if kind not in (None, 'course') or ref is not None:
                raise AgentValidationError('invalid_request', '使用 source/course 时不要同时传 ref 或其他 kind', index=index)
            if not isinstance(source, str) or not source.strip() or not isinstance(course, str) or not course.strip():
                raise AgentValidationError('validation_error', '按课程操作需要非空的 source 与 course', index=index)
            kind, ref = 'course', f'{source.strip()}|{course.strip()}'
        else:
            if not isinstance(kind, str) or kind not in allowed_kinds:
                raise AgentValidationError(
                    'validation_error',
                    f'kind 必须是 {", ".join(sorted(allowed_kinds))} 之一',
                    index=index,
                    extra={'field': 'kind'},
                )
            if not isinstance(ref, str) or not ref.strip():
                raise AgentValidationError('validation_error', 'ref 必须是非空字符串', index=index, extra={'field': 'ref'})
            ref = ref.strip()

        if kind not in allowed_kinds:
            raise AgentValidationError(
                'validation_error',
                f'不支持的 kind：{kind}（允许：{", ".join(sorted(allowed_kinds))}）',
                index=index,
                extra={'field': 'kind'},
            )
        if kind == 'course':
            s_part, sep, c_part = ref.partition('|')
            if not sep or not s_part.strip() or not c_part.strip():
                raise AgentValidationError('validation_error', 'kind=course 时 ref 必须为 "<source>|<course>" 格式', index=index, extra={'field': 'ref'})
        return kind, ref

    def _run_v2_batch(
        self,
        operations: list[dict],
        *,
        state: dict,
        db: sqlite3.Connection | None,
    ) -> tuple[list[dict], dict]:
        """按顺序在内存快照（db=None）或 SQLite 事务（db!=None）中执行 v2 跨资源原子批处理。"""
        simulate = db is None
        stamp = now()
        tt_by_id: dict[int, dict] = {int(r['id']): dict(r) for r in state['timetable']}
        tasks_by_id: dict[str, dict] = {str(r['id']): dict(r) for r in state['tasks']}
        ignored_map: dict[tuple[str, str], dict] = {(r['kind'], r['ref']): dict(r) for r in state['ignored']}
        deleted_map: dict[tuple[str, str], dict] = {(r['kind'], r['ref']): dict(r) for r in state['deleted']}
        online_courses_rows: list[dict] = [dict(r) for r in state['online_courses']]
        term_stored: dict | None = dict(state['term_stored']) if state['term_stored'] is not None else None
        sched_by_id: dict[int, dict] = {int(r['id']): dict(r) for r in state.get('schedule_events', [])}
        tt_persisted_notes: dict[str, str] = dict(state.get('timetable_notes', {}))
        next_virtual_tt_id = -1
        next_virtual_sched_id = -1

        results: list[dict] = []
        affected: set[str] = set()
        summary = {
            'operations': len(operations),
            'added': 0,
            'updated': 0,
            'deleted': 0,
            'ignored': 0,
            'unignored': 0,
            'ignored_recorded': 0,
            'deleted_recorded': 0,
            'restored': 0,
            'affected_resources': [],
        }

        def ordered_tt() -> list[dict]:
            return sorted(tt_by_id.values(), key=lambda r: (int(r['day']), int(r['start']), int(r['end']), int(r['id'])))

        def ordered_tasks() -> list[dict]:
            return sorted(tasks_by_id.values(), key=lambda t: (t.get('due_at') is None, t.get('due_at') or '', t['id']))

        def current_term_public() -> dict:
            if term_stored is not None:
                return {'configured': True, **term_stored}
            return {
                'configured': False,
                'manual': False,
                'start': None,
                'weeks': None,
                'times': list(DEFAULT_TERM_TIMES),
                'duration': DEFAULT_TERM_DURATION,
            }

        def tt_insert(validated: dict, *, source: str = 'manual', source_ref: str | None = None) -> dict:
            nonlocal next_virtual_tt_id
            values = {**validated, 'source': source, 'updated_at': stamp, 'source_ref': source_ref}
            if simulate:
                vid = next_virtual_tt_id
                next_virtual_tt_id -= 1
                stored = {**values, 'id': vid}
                tt_by_id[vid] = stored
                return public_timetable_row({**stored, 'id': None, 'updated_at': None})
            assert db is not None
            saved = dict(db.execute(
                TIMETABLE_INSERT + f' RETURNING id, {TIMETABLE_COLUMNS}, source_ref', values
            ).fetchone())
            tt_by_id[int(saved['id'])] = saved
            return public_timetable_row(saved)

        def tt_update(existing: dict, fields: dict, index: int) -> tuple[dict, dict]:
            before = public_timetable_row(existing)
            if simulate and int(existing['id']) < 0:
                before = {**before, 'id': None, 'updated_at': None}
            merged = {k: (fields[k] if k in fields else existing[k]) for k in TIMETABLE_FIELDS}
            validated = _normalize_validated_entry(merged, index)
            ref = existing.get('source_ref')
            if existing['source'] != 'manual' and not ref:
                ref = _timetable_ref(existing)
            if simulate:
                updated = {**existing, **validated, 'source_ref': ref}
                tt_by_id[int(existing['id'])] = updated
                if existing['source'] != 'manual' and ('note' in fields or updated.get('note')):
                    sync_keys = _timetable_note_keys(updated, ref=ref) + _timetable_note_keys(existing, ref=ref)
                    if updated.get('note'):
                        for k in sync_keys:
                            tt_persisted_notes[k] = updated['note']
                    else:
                        for k in sync_keys:
                            tt_persisted_notes.pop(k, None)
                after = public_timetable_row(updated)
                if int(existing['id']) < 0:
                    after = {**after, 'id': None, 'updated_at': None}
                return before, after
            assert db is not None
            assignments = ', '.join(f'{k}=:{k}' for k in TIMETABLE_FIELDS)
            saved = dict(db.execute(
                f'UPDATE timetable SET {assignments}, updated_at=:updated_at, source_ref=:source_ref '
                f'WHERE id=:id RETURNING id, {TIMETABLE_COLUMNS}, source_ref',
                dict(validated, id=int(existing['id']), updated_at=stamp, source_ref=ref),
            ).fetchone())
            if existing['source'] != 'manual' and ('note' in fields or saved.get('note')):
                _sync_timetable_note(db, saved, stamp, previous=existing, ref=ref)
                sync_keys = _timetable_note_keys(saved, ref=ref) + _timetable_note_keys(existing, ref=ref)
                if saved.get('note'):
                    for k in sync_keys:
                        tt_persisted_notes[k] = saved['note']
                else:
                    for k in sync_keys:
                        tt_persisted_notes.pop(k, None)
            tt_by_id[int(saved['id'])] = saved
            return before, public_timetable_row(saved)

        def tt_delete(existing: dict) -> tuple[dict, bool, str | None]:
            before = public_timetable_row(existing)
            if simulate and int(existing['id']) < 0:
                before = {**before, 'id': None, 'updated_at': None}
            is_non_manual = existing['source'] != 'manual'
            ref = (existing.get('source_ref') or _timetable_ref(existing)) if is_non_manual else None
            tt_by_id.pop(int(existing['id']), None)
            if ref:
                ignored_map.setdefault(('timetable', ref), {'kind': 'timetable', 'ref': ref, 'created_at': stamp})
            if not simulate:
                assert db is not None
                row = db.execute('DELETE FROM timetable WHERE id = ? RETURNING *', (int(existing['id']),)).fetchone()
                if row is not None and row['source'] != 'manual':
                    actual_ref = row['source_ref'] or _timetable_ref(row)
                    db.execute(
                        "INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES ('timetable', ?, ?)",
                        (actual_ref, stamp),
                    )
            return before, is_non_manual, ref

        def task_insert(task_row: dict) -> dict:
            tasks_by_id[task_row['id']] = dict(task_row)
            if not simulate:
                assert db is not None
                db.execute(
                    'INSERT INTO tasks (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ')',
                    tuple(task_row[k] for k in FIELDS),
                )
            return dict(task_row)

        def task_save_update(task_row: dict, fields: dict) -> dict:
            tasks_by_id[task_row['id']] = dict(task_row)
            if not simulate:
                assert db is not None
                cols = [k for k in FIELDS if k not in ('id', 'created_at')]
                db.execute(
                    'UPDATE tasks SET ' + ', '.join(f'{k}=?' for k in cols) + ' WHERE id=?',
                    tuple(task_row[k] for k in cols) + (task_row['id'],),
                )
                if 'status' in fields and task_row['source'] != 'manual':
                    db.execute("INSERT INTO task_status_merge VALUES (?, 'explicit') "
                               "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind", (task_row['id'],))
            return dict(task_row)

        def public_sched(row: dict) -> dict:
            hidden = simulate and int(row['id']) < 0
            published = public_schedule_row(row)
            if hidden:
                published['id'] = None
                published['updated_at'] = None
            return published

        def sched_insert(fields: dict) -> dict:
            nonlocal next_virtual_sched_id
            values = {**fields, 'source': 'agent', 'created_at': stamp, 'updated_at': stamp}
            if simulate:
                vid = next_virtual_sched_id
                next_virtual_sched_id -= 1
                stored = {**values, 'id': vid}
                sched_by_id[vid] = stored
                return public_sched(stored)
            assert db is not None
            saved = dict(db.execute(SCHEDULE_INSERT, values).fetchone())
            sched_by_id[int(saved['id'])] = saved
            return public_schedule_row(saved)

        def sched_update(existing: dict, payload: dict, index: int) -> tuple[dict, dict]:
            before = public_sched(existing)
            try:
                fields = validate_schedule_fields(payload, existing=existing)
            except ScheduleValidationError as exc:
                raise AgentValidationError('validation_error', str(exc), index=index) from None
            updated = {**existing, **fields, 'updated_at': stamp}
            if simulate:
                sched_by_id[int(existing['id'])] = updated
                return before, public_sched(updated)
            assert db is not None
            saved = dict(db.execute(
                SCHEDULE_UPDATE,
                {**fields, 'id': int(existing['id']), 'updated_at': stamp},
            ).fetchone())
            sched_by_id[int(saved['id'])] = saved
            return before, public_schedule_row(saved)

        def sched_delete(existing: dict) -> dict:
            before = public_sched(existing)
            sched_by_id.pop(int(existing['id']), None)
            if not simulate:
                assert db is not None
                db.execute('DELETE FROM schedule_events WHERE id = ?', (int(existing['id']),))
            return before

        def write_term(validated: dict) -> None:
            nonlocal term_stored
            term_stored = dict(validated)
            if not simulate:
                assert db is not None
                db.execute(
                    'INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) '
                    'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                    (META_TERM_SETTINGS, json.dumps(validated, ensure_ascii=False), stamp),
                )

        SYNC_OVERWRITE_NOTE = (
            '该任务来自平台同步：下次同平台同步可能覆盖 title/course/due_at/start_at 等字段；'
            '仅 status=done（附 confirmed_at）会被同步保留。如需长期自定义修改，建议先 ignore 原任务再 task.add 手动条目。'
        )

        for idx, op in enumerate(operations):
            if not isinstance(op, dict):
                raise AgentValidationError('invalid_request', '每条操作必须是 JSON 对象', index=idx)
            op_name = op.get('op')
            if not isinstance(op_name, str) or not op_name:
                raise AgentValidationError('unknown_op', '缺少有效的 op 字段', index=idx)
            client_ref = _validate_client_ref(op, idx)

            # ---- Timetable operations ----
            if op_name == 'timetable.add':
                _check_op_keys(op, frozenset({'op', 'entry', 'client_ref'}), idx)
                entry_in = _check_dict_keys(op.get('entry'), TIMETABLE_WRITABLE_SET, 'entry', idx, non_empty=True)
                validated = _normalize_validated_entry(entry_in, idx)
                after = tt_insert(validated)
                summary['added'] += 1
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_add' if simulate else 'added',
                    'id': after['id'],
                    'before': None,
                    'after': after,
                })

            elif op_name == 'timetable.update':
                _check_op_keys(op, frozenset({'op', 'id', 'fields', 'client_ref'}), idx)
                entry_id = _validate_positive_id(op.get('id'), idx)
                fields_in = _check_dict_keys(op.get('fields'), TIMETABLE_WRITABLE_SET, 'fields', idx, non_empty=True)
                existing = tt_by_id.get(entry_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={entry_id} 的课表记录', index=idx, extra={'id': entry_id})
                risk = existing['source'] != 'manual'
                before, after = tt_update(existing, fields_in, idx)
                summary['updated'] += 1
                affected.add('timetable')
                item = {
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'id': entry_id,
                    'sync_overwrite_risk': risk,
                    'before': before,
                    'after': after,
                }
                if risk:
                    item['sync_overwrite_note'] = '非 manual 排课下次同步/导入可能被覆盖；如需持久自定义请使用 timetable.replace_with_manual。'
                results.append(item)

            elif op_name == 'timetable.delete':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                entry_id = _validate_positive_id(op.get('id'), idx)
                existing = tt_by_id.get(entry_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={entry_id} 的课表记录', index=idx, extra={'id': entry_id})
                before, ignored_rec, ref = tt_delete(existing)
                summary['deleted'] += 1
                if ignored_rec:
                    summary['ignored_recorded'] += 1
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': entry_id,
                    'ignored_recorded': ignored_rec,
                    'ignored_ref': ref,
                    'before': before,
                    'after': None,
                })

            elif op_name == 'timetable.upsert':
                _check_op_keys(op, frozenset({'op', 'match', 'entry', 'client_ref'}), idx)
                norm_match = _normalize_match(op.get('match'), idx)
                entry_in = _check_dict_keys(op.get('entry'), TIMETABLE_WRITABLE_SET, 'entry', idx, non_empty=True)
                matched = [r for r in ordered_tt() if _row_matches(r, norm_match)]
                if len(matched) > 1:
                    matched_ids = [int(r['id']) if int(r['id']) > 0 else None for r in matched]
                    raise AgentValidationError(
                        'ambiguous_match',
                        f'timetable.upsert 匹配到 {len(matched)} 条课表记录，请缩小 match 条件或改用按 id 更新',
                        index=idx,
                        extra={'matched_count': len(matched), 'matched_ids': matched_ids},
                    )
                affected.add('timetable')
                if not matched:
                    defaults = {k: v for k, v in norm_match.items() if k in TIMETABLE_WRITABLE_SET}
                    validated = _normalize_validated_entry({**defaults, **entry_in}, idx)
                    after = tt_insert(validated)
                    summary['added'] += 1
                    results.append({
                        'index': idx,
                        'client_ref': client_ref,
                        'op': op_name,
                        'status': 'would_add' if simulate else 'added',
                        'id': after['id'],
                        'sync_overwrite_risk': False,
                        'before': None,
                        'after': after,
                    })
                else:
                    existing = matched[0]
                    risk = existing['source'] != 'manual'
                    before, after = tt_update(existing, entry_in, idx)
                    summary['updated'] += 1
                    results.append({
                        'index': idx,
                        'client_ref': client_ref,
                        'op': op_name,
                        'status': 'would_update' if simulate else 'updated',
                        'id': after['id'],
                        'sync_overwrite_risk': risk,
                        'before': before,
                        'after': after,
                    })

            elif op_name == 'timetable.update_course':
                _check_op_keys(op, frozenset({'op', 'name', 'kch', 'fields', 'client_ref'}), idx)
                course_name, course_kch = _normalize_course_selector(op, idx)
                fields_in = _check_dict_keys(op.get('fields'), TIMETABLE_WRITABLE_SET, 'fields', idx, non_empty=True)
                matched = [
                    r for r in ordered_tt()
                    if r['name'] == course_name and (course_kch is None or (r.get('kch') or None) == course_kch)
                ]
                if not matched:
                    suffix = f'（kch={course_kch}）' if course_kch else ''
                    raise AgentValidationError(
                        'not_found',
                        f'未找到课程「{course_name}」{suffix}',
                        index=idx,
                        extra={'name': course_name, 'kch': course_kch},
                    )
                risk = any(r['source'] != 'manual' for r in matched)
                befores, afters, ids = [], [], []
                for existing in matched:
                    before, after = tt_update(existing, fields_in, idx)
                    befores.append(before)
                    afters.append(after)
                    ids.append(after['id'])
                summary['updated'] += len(matched)
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'id': None,
                    'ids': ids,
                    'affected_count': len(matched),
                    'sync_overwrite_risk': risk,
                    'before': befores,
                    'after': afters,
                })

            elif op_name == 'timetable.delete_course':
                _check_op_keys(op, frozenset({'op', 'name', 'kch', 'client_ref'}), idx)
                course_name, course_kch = _normalize_course_selector(op, idx)
                matched = [
                    r for r in ordered_tt()
                    if r['name'] == course_name and (course_kch is None or (r.get('kch') or None) == course_kch)
                ]
                if not matched:
                    suffix = f'（kch={course_kch}）' if course_kch else ''
                    raise AgentValidationError(
                        'not_found',
                        f'未找到课程「{course_name}」{suffix}',
                        index=idx,
                        extra={'name': course_name, 'kch': course_kch},
                    )
                befores, ids = [], []
                ignored_count = 0
                for existing in matched:
                    before, ignored_rec, _ = tt_delete(existing)
                    befores.append(before)
                    ids.append(before['id'])
                    if ignored_rec:
                        ignored_count += 1
                summary['deleted'] += len(matched)
                summary['ignored_recorded'] += ignored_count
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': None,
                    'ids': ids,
                    'affected_count': len(matched),
                    'ignored_count': ignored_count,
                    'before': befores,
                    'after': None,
                })

            elif op_name == 'timetable.replace_with_manual':
                _check_op_keys(op, frozenset({'op', 'id', 'fields', 'client_ref'}), idx)
                entry_id = _validate_positive_id(op.get('id'), idx)
                raw_fields = op.get('fields')
                if raw_fields is None:
                    fields_in = {}
                else:
                    fields_in = _check_dict_keys(raw_fields, TIMETABLE_WRITABLE_SET, 'fields', idx, non_empty=False)
                existing = tt_by_id.get(entry_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={entry_id} 的课表记录', index=idx, extra={'id': entry_id})
                if existing['source'] == 'manual':
                    raise AgentValidationError(
                        'validation_error',
                        f'id={entry_id} 已是 manual 课表记录，请直接使用 timetable.update',
                        index=idx,
                        extra={'id': entry_id},
                    )
                merged = {k: (fields_in[k] if k in fields_in else existing[k]) for k in TIMETABLE_FIELDS}
                validated = _normalize_validated_entry(merged, idx)
                before, ignored_rec, ref = tt_delete(existing)
                after = tt_insert(validated, source='manual', source_ref=None)
                summary['deleted'] += 1
                summary['added'] += 1
                if ignored_rec:
                    summary['ignored_recorded'] += 1
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_replace' if simulate else 'replaced',
                    'id': after['id'],
                    'replaced_id': entry_id,
                    'ignored_recorded': ignored_rec,
                    'ignored_ref': ref,
                    'before': before,
                    'after': after,
                })

            elif op_name == 'timetable.import_text':
                _check_op_keys(op, frozenset({'op', 'text', 'day', 'mode', 'client_ref'}), idx)
                text = op.get('text')
                if not isinstance(text, str) or not text.strip():
                    raise AgentValidationError('validation_error', 'text 必须是非空字符串', index=idx, extra={'field': 'text'})
                if len(text) > 1024 * 1024:
                    raise AgentValidationError('validation_error', 'text 长度不能超过 1 MB', index=idx, extra={'field': 'text'})
                mode = op.get('mode', 'append_manual')
                if mode not in ('append_manual', 'replace_import'):
                    raise AgentValidationError(
                        'validation_error',
                        'mode 必须是 append_manual 或 replace_import',
                        index=idx,
                        extra={'field': 'mode'},
                    )
                day_arg = op.get('day')
                if day_arg is not None:
                    try:
                        day_arg = _day(day_arg)
                    except ValueError as exc:
                        raise AgentValidationError('validation_error', str(exc), index=idx, extra={'field': 'day'}) from None
                try:
                    parsed_rows = parse_json({'text': text, 'day': day_arg})
                except (ValueError, json.JSONDecodeError) as exc:
                    raise AgentValidationError('validation_error', f'课表文本/JSON 解析失败：{exc}', index=idx) from None
                if not 1 <= len(parsed_rows) <= 1000:
                    raise AgentValidationError('validation_error', '请提供 1–1000 条课表记录', index=idx)

                afters = []
                ids = []
                skipped_ignored = 0
                deleted_old = 0
                if mode == 'append_manual':
                    for row in parsed_rows:
                        validated = _normalize_validated_entry(row, idx)
                        saved = tt_insert(validated, source='manual', source_ref=None)
                        afters.append(saved)
                        ids.append(saved['id'])
                else:
                    ignored_tt_refs = {ref for (k, ref) in ignored_map.keys() if k == 'timetable'}
                    accepted = []
                    for row in parsed_rows:
                        validated = _normalize_validated_entry(row, idx)
                        sref = _timetable_ref(validated)
                        if sref in ignored_tt_refs:
                            skipped_ignored += 1
                            continue
                        accepted.append((validated, sref))

                    non_manual_existing = [r for r in tt_by_id.values() if r['source'] != 'manual']
                    notes_by_ref, notes_by_slot = _timetable_notes(non_manual_existing, tt_persisted_notes)
                    to_remove = [
                        r for r in list(tt_by_id.values())
                        if r['source'] == 'import'
                    ]
                    for r in to_remove:
                        tt_by_id.pop(int(r['id']), None)
                        deleted_old += 1
                        if not simulate:
                            assert db is not None
                            db.execute('DELETE FROM timetable WHERE id = ?', (int(r['id']),))

                    other_non_manual = [r for r in tt_by_id.values() if r['source'] not in ('manual', 'import')]
                    other_by_ref = {r.get('source_ref') or _timetable_ref(r): r for r in other_non_manual}
                    other_by_slot: dict[tuple, dict] = {}
                    for r in other_non_manual:
                        other_by_slot.setdefault(_timetable_slot(r), r)

                    for validated, sref in accepted:
                        slot = _timetable_slot(validated)
                        slot_key = _timetable_slot_key(validated)
                        validated['note'] = (
                            notes_by_ref.get(sref) or notes_by_slot.get(slot_key) or validated['note']
                        )
                        kept_other = other_by_ref.get(sref) or other_by_slot.get(slot)
                        if kept_other is not None:
                            if not kept_other.get('note') and validated['note']:
                                kept_other['note'] = validated['note']
                                kept_other['updated_at'] = stamp
                                if not simulate:
                                    assert db is not None
                                    db.execute(
                                        'UPDATE timetable SET note = ?, updated_at = ? WHERE id = ?',
                                        (validated['note'], stamp, int(kept_other['id'])),
                                    )
                            if kept_other.get('note'):
                                kref = kept_other.get('source_ref') or _timetable_ref(kept_other)
                                for k in _timetable_note_keys(kept_other, ref=kref):
                                    tt_persisted_notes[k] = kept_other['note']
                                if not simulate:
                                    assert db is not None
                                    _sync_timetable_note(db, kept_other, stamp, ref=kref)
                            continue
                        saved = tt_insert(validated, source='import', source_ref=sref)
                        if saved.get('note'):
                            for k in _timetable_note_keys({**validated, 'source_ref': sref}, ref=sref):
                                tt_persisted_notes[k] = saved['note']
                            if not simulate:
                                assert db is not None
                                _sync_timetable_note(db, {**validated, 'source': 'import', 'source_ref': sref}, stamp, ref=sref)
                        afters.append(saved)
                        ids.append(saved['id'])

                summary['added'] += len(afters)
                summary['deleted'] += deleted_old
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_import' if simulate else 'imported',
                    'mode': mode,
                    'ids': ids,
                    'added_count': len(afters),
                    'deleted_count': deleted_old,
                    'skipped_ignored_count': skipped_ignored,
                    'after': afters,
                })

            elif op_name == 'timetable.clear':
                _check_op_keys(op, frozenset({'op', 'confirm', 'client_ref'}), idx)
                if op.get('confirm') is not True:
                    raise AgentValidationError(
                        'confirmation_required',
                        'timetable.clear 会清空全部课表与课表忽略指纹，必须显式传 confirm: true',
                        index=idx,
                    )
                cleared_entries = len(tt_by_id)
                tt_ignored_keys = [k for k in list(ignored_map.keys()) if k[0] == 'timetable']
                tt_by_id.clear()
                tt_persisted_notes.clear()
                for k in tt_ignored_keys:
                    ignored_map.pop(k, None)
                if not simulate:
                    assert db is not None
                    db.execute('DELETE FROM timetable')
                    db.execute("DELETE FROM ignored WHERE kind = 'timetable'")
                    db.execute('DELETE FROM timetable_notes')
                summary['deleted'] += cleared_entries
                affected.add('timetable')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_clear' if simulate else 'cleared',
                    'cleared_entries': cleared_entries,
                    'cleared_ignored': len(tt_ignored_keys),
                })

            # ---- Task operations ----
            elif op_name == 'task.add':
                _check_op_keys(op, frozenset({'op', 'entry', 'client_ref'}), idx)
                entry_in = _check_dict_keys(op.get('entry'), TASK_WRITABLE_SET, 'entry', idx, non_empty=True)
                validated = self._validate_task_fields(entry_in, idx, is_add=True, stamp=stamp)
                task_id = make_id(validated)
                validated['id'] = task_id
                if ('task', task_id) in deleted_map or (
                    'course', f"manual|{validated.get('course') or ''}"
                ) in deleted_map:
                    raise AgentValidationError(
                        'permanently_deleted',
                        f'任务 id={task_id} 或其所属课程处于永久屏蔽列表，请先通过 deleted.remove 解封',
                        index=idx,
                        extra={'id': task_id},
                    )
                if task_id in tasks_by_id:
                    raise AgentValidationError(
                        'already_exists',
                        f'任务 id={task_id} 已存在，请改用 task.update 或 task.upsert',
                        index=idx,
                        extra={'id': task_id},
                    )
                after = task_insert(validated)
                summary['added'] += 1
                affected.add('tasks')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_add' if simulate else 'added',
                    'id': after['id'],
                    'before': None,
                    'after': after,
                })

            elif op_name == 'task.update':
                _check_op_keys(op, frozenset({'op', 'id', 'fields', 'client_ref'}), idx)
                task_id = op.get('id')
                if not isinstance(task_id, str) or not task_id.strip():
                    raise AgentValidationError('validation_error', 'id 必须是非空字符串', index=idx, extra={'field': 'id'})
                task_id = task_id.strip()
                fields_in = _check_dict_keys(op.get('fields'), TASK_WRITABLE_SET, 'fields', idx, non_empty=True)
                existing = tasks_by_id.get(task_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={task_id} 的任务', index=idx, extra={'id': task_id})
                before = dict(existing)
                updated = self._validate_task_fields(fields_in, idx, is_add=False, existing=existing, stamp=stamp)
                after = task_save_update(updated, fields_in)
                risk = existing['source'] != 'manual'
                summary['updated'] += 1
                affected.add('tasks')
                item = {
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'id': task_id,
                    'sync_overwrite_risk': risk,
                    'before': before,
                    'after': after,
                }
                if risk:
                    item['sync_overwrite_note'] = SYNC_OVERWRITE_NOTE
                results.append(item)

            elif op_name == 'task.upsert':
                _check_op_keys(op, frozenset({'op', 'id', 'match', 'entry', 'client_ref'}), idx)
                has_id = 'id' in op and op['id'] is not None
                has_match = 'match' in op and op['match'] is not None
                if has_id == has_match:
                    raise AgentValidationError('invalid_request', 'task.upsert 必须提供 id 或 match 中的恰好一个', index=idx)
                entry_in = _check_dict_keys(op.get('entry'), TASK_WRITABLE_SET, 'entry', idx, non_empty=True)

                if has_id:
                    task_id = op['id']
                    if not isinstance(task_id, str) or not task_id.strip() or len(task_id.strip()) > 128:
                        raise AgentValidationError('validation_error', 'id 必须是长度 1–128 的非空字符串', index=idx, extra={'field': 'id'})
                    task_id = task_id.strip()
                    existing = tasks_by_id.get(task_id)
                    if existing is not None:
                        before = dict(existing)
                        updated = self._validate_task_fields(entry_in, idx, is_add=False, existing=existing, stamp=stamp)
                        after = task_save_update(updated, entry_in)
                        risk = existing['source'] != 'manual'
                        summary['updated'] += 1
                        affected.add('tasks')
                        item = {
                            'index': idx,
                            'client_ref': client_ref,
                            'op': op_name,
                            'status': 'would_update' if simulate else 'updated',
                            'id': task_id,
                            'sync_overwrite_risk': risk,
                            'before': before,
                            'after': after,
                        }
                        if risk:
                            item['sync_overwrite_note'] = SYNC_OVERWRITE_NOTE
                        results.append(item)
                    else:
                        validated = self._validate_task_fields(entry_in, idx, is_add=True, stamp=stamp)
                        validated['id'] = task_id
                        if ('task', task_id) in deleted_map or (
                            'course', f"manual|{validated.get('course') or ''}"
                        ) in deleted_map:
                            raise AgentValidationError(
                                'permanently_deleted',
                                f'任务 id={task_id} 或其所属课程处于永久屏蔽列表，请先通过 deleted.remove 解封',
                                index=idx,
                                extra={'id': task_id},
                            )
                        after = task_insert(validated)
                        summary['added'] += 1
                        affected.add('tasks')
                        results.append({
                            'index': idx,
                            'client_ref': client_ref,
                            'op': op_name,
                            'status': 'would_add' if simulate else 'added',
                            'id': after['id'],
                            'sync_overwrite_risk': False,
                            'before': None,
                            'after': after,
                        })
                else:
                    match_in = _check_dict_keys(op.get('match'), TASK_MATCH_SET, 'match', idx, non_empty=True)
                    norm_match: dict = {}
                    for mk, mv in match_in.items():
                        if mk == 'source':
                            if not isinstance(mv, str) or mv not in TASK_SOURCES:
                                raise AgentValidationError('validation_error', 'match.source 无效', index=idx, extra={'field': 'source'})
                            norm_match[mk] = mv
                        elif mk == 'type':
                            if not isinstance(mv, str) or mv not in TASK_TYPES:
                                raise AgentValidationError('validation_error', 'match.type 无效', index=idx, extra={'field': 'type'})
                            norm_match[mk] = mv
                        elif mk in ('title', 'course', 'native_id'):
                            if mv is None:
                                norm_match[mk] = None
                            elif isinstance(mv, str):
                                norm_match[mk] = mv.strip() or None
                            else:
                                raise AgentValidationError('validation_error', f'match.{mk} 必须是字符串或 null', index=idx, extra={'field': mk})

                    matched = [
                        t for t in ordered_tasks()
                        if all((t.get(k) or None) == v for k, v in norm_match.items())
                    ]
                    if len(matched) > 1:
                        raise AgentValidationError(
                            'ambiguous_match',
                            f'task.upsert 匹配到 {len(matched)} 条任务，请缩小 match 条件或改用按 id 更新',
                            index=idx,
                            extra={'matched_count': len(matched), 'matched_ids': [t['id'] for t in matched]},
                        )
                    affected.add('tasks')
                    if len(matched) == 1:
                        existing = matched[0]
                        before = dict(existing)
                        updated = self._validate_task_fields(entry_in, idx, is_add=False, existing=existing, stamp=stamp)
                        after = task_save_update(updated, entry_in)
                        risk = existing['source'] != 'manual'
                        summary['updated'] += 1
                        item = {
                            'index': idx,
                            'client_ref': client_ref,
                            'op': op_name,
                            'status': 'would_update' if simulate else 'updated',
                            'id': after['id'],
                            'sync_overwrite_risk': risk,
                            'before': before,
                            'after': after,
                        }
                        if risk:
                            item['sync_overwrite_note'] = SYNC_OVERWRITE_NOTE
                        results.append(item)
                    else:
                        if norm_match.get('source') not in (None, 'manual'):
                            raise AgentValidationError(
                                'validation_error',
                                'task.upsert 新增任务仅支持 source=manual（未匹配到指定的非 manual 任务）',
                                index=idx,
                                extra={'field': 'source'},
                            )
                        defaults = {k: v for k, v in norm_match.items() if k in TASK_WRITABLE_SET and v is not None}
                        validated = self._validate_task_fields({**defaults, **entry_in}, idx, is_add=True, stamp=stamp)
                        task_id = make_id(validated)
                        validated['id'] = task_id
                        if ('task', task_id) in deleted_map or (
                            'course', f"manual|{validated.get('course') or ''}"
                        ) in deleted_map:
                            raise AgentValidationError(
                                'permanently_deleted',
                                f'任务 id={task_id} 或其所属课程处于永久屏蔽列表',
                                index=idx,
                                extra={'id': task_id},
                            )
                        if task_id in tasks_by_id:
                            raise AgentValidationError(
                                'already_exists',
                                f'任务 id={task_id} 已存在',
                                index=idx,
                                extra={'id': task_id},
                            )
                        after = task_insert(validated)
                        summary['added'] += 1
                        results.append({
                            'index': idx,
                            'client_ref': client_ref,
                            'op': op_name,
                            'status': 'would_add' if simulate else 'added',
                            'id': after['id'],
                            'sync_overwrite_risk': False,
                            'before': None,
                            'after': after,
                        })

            elif op_name == 'task.delete':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                task_id = op.get('id')
                if not isinstance(task_id, str) or not task_id.strip():
                    raise AgentValidationError('validation_error', 'id 必须是非空字符串', index=idx, extra={'field': 'id'})
                task_id = task_id.strip()
                existing = tasks_by_id.get(task_id)
                if existing is None:
                    raise AgentValidationError('not_found', f'未找到 id={task_id} 的任务', index=idx, extra={'id': task_id})
                before = dict(existing)
                tasks_by_id.pop(task_id, None)
                ignored_map.pop(('task', task_id), None)
                deleted_map.setdefault(('task', task_id), {'kind': 'task', 'ref': task_id, 'created_at': stamp})
                if not simulate:
                    assert db is not None
                    db.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
                    db.execute("DELETE FROM ignored WHERE kind = 'task' AND ref = ?", (task_id,))
                    db.execute(
                        "INSERT OR IGNORE INTO deleted (kind, ref, created_at) VALUES ('task', ?, ?)",
                        (task_id, stamp),
                    )
                summary['deleted'] += 1
                summary['deleted_recorded'] += 1
                affected.add('tasks')
                affected.add('delete')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': task_id,
                    'permanently_deleted': True,
                    'before': before,
                    'after': None,
                })

            elif op_name == 'task.ignore':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                task_id = op.get('id')
                if not isinstance(task_id, str) or not task_id.strip():
                    raise AgentValidationError('validation_error', 'id 必须是非空字符串', index=idx, extra={'field': 'id'})
                task_id = task_id.strip()
                if task_id not in tasks_by_id:
                    raise AgentValidationError('not_found', f'未找到 id={task_id} 的任务', index=idx, extra={'id': task_id})
                if ('task', task_id) in deleted_map:
                    raise AgentValidationError('permanently_deleted', f'任务 id={task_id} 已彻底删除，不能再忽略', index=idx, extra={'id': task_id})
                already = ('task', task_id) in ignored_map
                ignored_map[('task', task_id)] = {'kind': 'task', 'ref': task_id, 'created_at': stamp}
                if not simulate:
                    assert db is not None
                    db.execute(
                        "INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES ('task', ?, ?)",
                        (task_id, stamp),
                    )
                if not already:
                    summary['ignored'] += 1
                affected.add('ignore')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_ignore' if simulate else 'ignored',
                    'id': task_id,
                    'kind': 'task',
                    'ref': task_id,
                    'already_ignored': already,
                })

            elif op_name == 'task.unignore':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                task_id = op.get('id')
                if not isinstance(task_id, str) or not task_id.strip():
                    raise AgentValidationError('validation_error', 'id 必须是非空字符串', index=idx, extra={'field': 'id'})
                task_id = task_id.strip()
                if ('task', task_id) not in ignored_map:
                    raise AgentValidationError('not_found', f'任务 id={task_id} 不在已忽略列表中', index=idx, extra={'id': task_id})
                ignored_map.pop(('task', task_id), None)
                if not simulate:
                    assert db is not None
                    db.execute("DELETE FROM ignored WHERE kind = 'task' AND ref = ?", (task_id,))
                summary['unignored'] += 1
                affected.add('ignore')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_unignore' if simulate else 'unignored',
                    'id': task_id,
                    'kind': 'task',
                    'ref': task_id,
                })

            # ---- Ignore operations ----
            elif op_name == 'ignore.add':
                _check_op_keys(op, frozenset({'op', 'kind', 'ref', 'task_id', 'source', 'course', 'client_ref'}), idx)
                kind, ref = self._resolve_kind_ref(op, IGNORE_KINDS, idx)
                if (kind, ref) in deleted_map:
                    raise AgentValidationError(
                        'permanently_deleted',
                        f'{kind}:{ref} 已被永久删除，不能重新加入忽略列表',
                        index=idx,
                        extra={'kind': kind, 'ref': ref},
                    )
                already = (kind, ref) in ignored_map
                ignored_map[(kind, ref)] = {'kind': kind, 'ref': ref, 'created_at': stamp}
                if not simulate:
                    assert db is not None
                    db.execute(
                        'INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES (?, ?, ?)',
                        (kind, ref, stamp),
                    )
                if not already:
                    summary['ignored'] += 1
                affected.add('ignore')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_ignore' if simulate else 'ignored',
                    'kind': kind,
                    'ref': ref,
                    'already_ignored': already,
                })

            elif op_name == 'ignore.remove':
                _check_op_keys(op, frozenset({'op', 'kind', 'ref', 'task_id', 'source', 'course', 'client_ref'}), idx)
                kind, ref = self._resolve_kind_ref(op, IGNORE_KINDS, idx)
                if (kind, ref) not in ignored_map:
                    raise AgentValidationError(
                        'not_found',
                        f'已忽略列表中未找到 {kind}:{ref}',
                        index=idx,
                        extra={'kind': kind, 'ref': ref},
                    )
                before = dict(ignored_map.pop((kind, ref)))
                if not simulate:
                    assert db is not None
                    db.execute('DELETE FROM ignored WHERE kind = ? AND ref = ?', (kind, ref))
                summary['unignored'] += 1
                affected.add('ignore')
                if kind == 'timetable':
                    affected.add('timetable')
                item = {
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_unignore' if simulate else 'unignored',
                    'kind': kind,
                    'ref': ref,
                    'before': before,
                    'after': None,
                }
                if kind == 'timetable':
                    item['note'] = '已移除课表忽略指纹；下次同步或重新导入课表时，对应排课可重新出现。'
                results.append(item)

            # ---- Deleted operations ----
            elif op_name == 'deleted.add_course':
                _check_op_keys(op, frozenset({'op', 'source', 'course', 'confirm', 'client_ref'}), idx)
                if op.get('confirm') is not True:
                    raise AgentValidationError(
                        'confirmation_required',
                        'deleted.add_course 会彻底删除该门课的任务与网课并永久屏蔽，必须显式传 confirm: true',
                        index=idx,
                    )
                source = op.get('source')
                course = op.get('course')
                if not isinstance(source, str) or source not in TASK_SOURCES:
                    raise AgentValidationError('validation_error', f'source 必须是 {", ".join(sorted(TASK_SOURCES))} 之一', index=idx, extra={'field': 'source'})
                if not isinstance(course, str) or not course.strip():
                    raise AgentValidationError('validation_error', 'course 必须是非空字符串', index=idx, extra={'field': 'course'})
                course = course.strip()
                ref = f'{source}|{course}'
                matching_task_ids = [
                    tid for tid, t in list(tasks_by_id.items())
                    if t['source'] == source and t.get('course') == course
                ]
                for tid in matching_task_ids:
                    tasks_by_id.pop(tid, None)
                    ignored_map.pop(('task', tid), None)
                kept_oc = []
                oc_deleted = 0
                for oc in online_courses_rows:
                    if oc['source'] == source and oc['name'] == course:
                        oc_deleted += 1
                    else:
                        kept_oc.append(oc)
                online_courses_rows = kept_oc
                ignored_map.pop(('course', ref), None)
                deleted_map.setdefault(('course', ref), {'kind': 'course', 'ref': ref, 'created_at': stamp})
                if not simulate:
                    assert db is not None
                    db.execute(
                        "DELETE FROM ignored WHERE kind = 'task' AND ref IN "
                        '(SELECT id FROM tasks WHERE source = ? AND course = ?)',
                        (source, course),
                    )
                    db.execute('DELETE FROM tasks WHERE source = ? AND course = ?', (source, course))
                    db.execute('DELETE FROM online_courses WHERE source = ? AND name = ?', (source, course))
                    db.execute("DELETE FROM ignored WHERE kind = 'course' AND ref = ?", (ref,))
                    db.execute(
                        "INSERT OR IGNORE INTO deleted (kind, ref, created_at) VALUES ('course', ?, ?)",
                        (ref, stamp),
                    )
                summary['deleted'] += len(matching_task_ids) + oc_deleted
                summary['deleted_recorded'] += 1
                affected.add('delete')
                affected.add('tasks')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_delete' if simulate else 'deleted',
                    'kind': 'course',
                    'ref': ref,
                    'tasks_deleted': len(matching_task_ids),
                    'online_courses_deleted': oc_deleted,
                    'permanently_deleted': True,
                })

            elif op_name == 'deleted.remove':
                _check_op_keys(op, frozenset({'op', 'kind', 'ref', 'task_id', 'source', 'course', 'client_ref'}), idx)
                kind, ref = self._resolve_kind_ref(op, DELETED_KINDS, idx)
                if (kind, ref) not in deleted_map:
                    raise AgentValidationError(
                        'not_found',
                        f'永久屏蔽列表中未找到 {kind}:{ref}',
                        index=idx,
                        extra={'kind': kind, 'ref': ref},
                    )
                before = dict(deleted_map.pop((kind, ref)))
                if not simulate:
                    assert db is not None
                    db.execute('DELETE FROM deleted WHERE kind = ? AND ref = ?', (kind, ref))
                summary['restored'] += 1
                affected.add('delete')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_restore' if simulate else 'restored',
                    'kind': kind,
                    'ref': ref,
                    'before': before,
                    'after': None,
                    'note': '已解除永久屏蔽；下次平台同步时对应记录可能重新出现。',
                })

            # ---- Settings operations ----
            elif op_name == 'settings.update_term':
                _check_op_keys(op, frozenset({'op', 'term', 'client_ref'}), idx)
                term_in = _check_dict_keys(op.get('term'), TERM_FIELDS, 'term', idx, non_empty=True)
                before = current_term_public()
                try:
                    validated = validate_term_settings(term_in, existing=term_stored)
                except ValueError as exc:
                    raise AgentValidationError('validation_error', str(exc), index=idx) from None
                write_term(validated)
                after = current_term_public()
                summary['updated'] += 1
                affected.add('term')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'before': before,
                    'after': after,
                })

            elif op_name == 'settings.use_calendar':
                _check_op_keys(op, frozenset({'op', 'client_ref'}), idx)
                before = current_term_public()
                validated = validate_term_settings(
                    {'manual': False, 'start': None, 'weeks': None},
                    existing=term_stored,
                )
                write_term(validated)
                after = current_term_public()
                summary['updated'] += 1
                affected.add('term')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'before': before,
                    'after': after,
                })

            elif op_name == 'schedule.add':
                _check_op_keys(op, frozenset({'op', 'title', 'start_at', 'end_at', 'location', 'note', 'client_ref'}), idx)
                payload = {key: op[key] for key in SCHEDULE_WRITABLE if key in op}
                try:
                    fields = validate_schedule_fields(payload)
                except ScheduleValidationError as exc:
                    raise AgentValidationError('validation_error', str(exc), index=idx) from None
                after = sched_insert(fields)
                summary['added'] += 1
                affected.add('schedule')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_add' if simulate else 'added',
                    'id': after['id'],
                    'before': None,
                    'after': after,
                })

            elif op_name == 'schedule.update':
                _check_op_keys(
                    op,
                    frozenset({'op', 'id', 'title', 'start_at', 'end_at', 'location', 'note', 'client_ref'}),
                    idx,
                )
                event_id = _validate_positive_id(op.get('id'), idx)
                payload = {key: op[key] for key in SCHEDULE_WRITABLE if key in op}
                if not payload:
                    raise AgentValidationError('empty_fields', '没有要更新的字段', index=idx)
                existing = sched_by_id.get(event_id)
                if existing is None:
                    raise AgentValidationError(
                        'not_found',
                        f'未找到 id={event_id} 的日程',
                        index=idx,
                        extra={'id': event_id},
                    )
                before, after = sched_update(existing, payload, idx)
                summary['updated'] += 1
                affected.add('schedule')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_update' if simulate else 'updated',
                    'id': event_id,
                    'before': before,
                    'after': after,
                })

            elif op_name == 'schedule.delete':
                _check_op_keys(op, frozenset({'op', 'id', 'client_ref'}), idx)
                event_id = _validate_positive_id(op.get('id'), idx)
                existing = sched_by_id.get(event_id)
                if existing is None:
                    raise AgentValidationError(
                        'not_found',
                        f'未找到 id={event_id} 的日程',
                        index=idx,
                        extra={'id': event_id},
                    )
                before = sched_delete(existing)
                summary['deleted'] += 1
                affected.add('schedule')
                results.append({
                    'index': idx,
                    'client_ref': client_ref,
                    'op': op_name,
                    'status': 'would_delete' if simulate else 'deleted',
                    'id': event_id,
                    'before': before,
                    'after': None,
                })

            else:
                raise AgentValidationError(
                    'unknown_op',
                    f'不支持的操作类型：{op_name}',
                    index=idx,
                    extra={'op': op_name},
                )

        summary['affected_resources'] = sorted(affected)
        return results, summary

    def _snapshot_v2_state(self, db: sqlite3.Connection) -> dict:
        tt_rows = [
            dict(r)
            for r in db.execute(f'SELECT id, {TIMETABLE_COLUMNS}, source_ref FROM timetable ORDER BY day, start, end, id')
        ]
        task_rows = [dict(r) for r in db.execute('SELECT * FROM tasks ORDER BY due_at IS NULL, due_at ASC, id ASC')]
        ignored_rows = [
            dict(r)
            for r in db.execute('SELECT kind, ref, created_at FROM ignored ORDER BY created_at ASC, kind ASC, ref ASC')
        ]
        deleted_rows = [
            dict(r)
            for r in db.execute('SELECT kind, ref, created_at FROM deleted ORDER BY created_at ASC, kind ASC, ref ASC')
        ]
        oc_rows = [
            dict(r)
            for r in db.execute('SELECT source, course_id, name FROM online_courses ORDER BY source, course_id')
        ]
        meta_rows = {
            r['key']: r['value']
            for r in db.execute(
                "SELECT key, value FROM meta WHERE key IN (?, 'calendar_start', 'calendar_end', 'calendar_weeks')",
                (META_TERM_SETTINGS,),
            )
        }
        term_stored = self._parse_stored_term_settings(meta_rows.get(META_TERM_SETTINGS))
        schedule_rows = [
            dict(r)
            for r in db.execute(f'SELECT {SCHEDULE_SELECT} FROM schedule_events ORDER BY start_at, id')
        ]
        timetable_notes = _load_persisted_timetable_notes(db)
        return {
            'timetable': tt_rows,
            'timetable_notes': timetable_notes,
            'tasks': task_rows,
            'ignored': ignored_rows,
            'deleted': deleted_rows,
            'online_courses': oc_rows,
            'schedule_events': schedule_rows,
            'meta': meta_rows,
            'term_stored': term_stored,
        }

    def apply_v2_operations(
        self,
        operations: list[dict],
        *,
        dry_run: bool = True,
        expected_revision: int | None = None,
        backup_dir: Path | None = None,
        root_dir: Path | None = None,
    ) -> dict:
        if not isinstance(operations, list):
            raise AgentValidationError('invalid_request', 'operations 必须是数组')
        if not operations:
            raise AgentValidationError('empty_operations', 'operations 至少需要包含 1 条操作')
        if len(operations) > MAX_AGENT_OPERATIONS:
            raise AgentValidationError(
                'too_many_operations',
                f'单次最多支持 {MAX_AGENT_OPERATIONS} 条操作',
                extra={'max_operations': MAX_AGENT_OPERATIONS, 'count': len(operations)},
            )

        with self._write_lock:
            with contextlib.closing(self.connect()) as db:
                current_rev = max(self._version, self._read_db_revision(db))
                self._version = current_rev
                if expected_revision is not None and expected_revision != current_rev:
                    raise AgentRevisionConflict(current_rev, expected_revision)
                snapshot = self._snapshot_v2_state(db)

            # 阶段 1：全量内存预演与校验，失败不写库、不写备份、不推进 revision。
            sim_results, sim_summary = self._run_v2_batch(operations, state=snapshot, db=None)
            if dry_run:
                return {
                    'ok': True,
                    'dry_run': True,
                    'applied': False,
                    'revision': current_rev,
                    'previous_revision': current_rev,
                    'backup_path': None,
                    'summary': sim_summary,
                    'results': sim_results,
                }

            # 阶段 2：落盘前保存完整可编辑状态快照。
            backup_rel: str | None = None
            if backup_dir is not None:
                backup_dir.mkdir(parents=True, exist_ok=True)
                utc_now = datetime.now(timezone.utc)
                fname = f"v2-{utc_now.strftime('%Y%m%dT%H%M%S_%fZ')}.json"
                backup_file = backup_dir / fname
                backup_payload = {
                    'captured_at': utc_now.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                    'revision': current_rev,
                    'timetable': snapshot['timetable'],
                    'tasks': snapshot['tasks'],
                    'ignored': snapshot['ignored'],
                    'deleted': snapshot['deleted'],
                    'schedule_events': snapshot['schedule_events'],
                    'meta': snapshot['meta'],
                }
                backup_file.write_text(json.dumps(backup_payload, ensure_ascii=False, indent=2), encoding='utf-8')
                if root_dir is not None:
                    try:
                        backup_rel = backup_file.resolve().relative_to(root_dir.resolve()).as_posix()
                    except ValueError:
                        backup_rel = backup_file.as_posix()
                else:
                    backup_rel = backup_file.as_posix()

            # 阶段 3：单事务 BEGIN IMMEDIATE 原子提交并持久化递增 store_revision。
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    live_rev = max(self._version, self._read_db_revision(db))
                    if expected_revision is not None and expected_revision != live_rev:
                        raise AgentRevisionConflict(live_rev, expected_revision)
                    live_state = self._snapshot_v2_state(db)
                    real_results, real_summary = self._run_v2_batch(operations, state=live_state, db=db)
                    new_rev = self._write_revision_in_tx(db)

            self._version = new_rev
            return {
                'ok': True,
                'dry_run': False,
                'applied': True,
                'revision': new_rev,
                'previous_revision': live_rev,
                'backup_path': backup_rel,
                'summary': real_summary,
                'results': real_results,
            }

    @staticmethod
    def _platform_owners(db) -> dict:
        row = db.execute("SELECT value FROM meta WHERE key='explicit_platform_owner'").fetchone()
        try:
            value = json.loads(row['value']) if row else {}
        except (ValueError, TypeError):
            return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _active_phone_owner(db, platform: str) -> bool:
        row = db.execute(
            'SELECT updated_at FROM meta WHERE key=?', (f'phone_task_lease.{platform}',)
        ).fetchone()
        cutoff = (datetime.fromisoformat(now()) - timedelta(minutes=15)).isoformat(timespec='seconds')
        return row is not None and row['updated_at'] > cutoff

    def platform_owner(self, platform: str) -> str:
        with contextlib.closing(self.connect()) as db:
            active = self._platform_owners(db).get(platform) == 'phone' and self._active_phone_owner(db, platform)
            return 'phone' if active else 'pc'

    @staticmethod
    def _device_meta(db, key, value):
        db.execute(
            'INSERT INTO meta (key,value,updated_at) VALUES (?,?,?) '
            'ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
            (key, json.dumps(value), now()),
        )

    def set_platform_owner(self, platform: str, owner: str) -> None:
        with self._write_lock:
            with contextlib.closing(self.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                owners = self._platform_owners(db)
                owners[platform] = owner
                self._device_meta(db, 'explicit_platform_owner', owners)
                self._device_meta(db, f'phone_task_lease.{platform}', owner)
                revision = self._write_revision_in_tx(db)
            self._version = revision

    def device_sync(self, platform: str, items: list[dict], ops: list[dict]) -> dict:
        # One connection/transaction for every existing merge, operation and cleanup.
        with self._write_lock:
            with contextlib.closing(self.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                owners = self._platform_owners(db)
                phone_owned = owners.get(platform) == 'phone'
                if phone_owned:
                    self._device_meta(db, f'phone_task_lease.{platform}', 'phone')
                row = db.execute("SELECT value FROM meta WHERE key='device_task_platforms'").fetchone()
                mapping = json.loads(row['value']) if row else {}
                for task in list(db.execute('SELECT id,source FROM tasks')) + items:
                    mapping[task['id']] = task['source']
                self.upsert_many(items, device_snapshot=True, _db=db)
                for index, op in enumerate(ops):
                    task_id = op['id']
                    target = db.execute('SELECT source FROM tasks WHERE id=?', (task_id,)).fetchone()
                    belongs = (target['source'] == platform) if target else (
                        mapping.get(task_id) == platform or task_id.startswith(platform + ':'))
                    if not belongs:
                        raise AgentValidationError('validation_error', 'Operation target belongs to another platform', index=index)
                    # Replay is idempotent; a PC tombstone wins over queued phone status/ignore.
                    dead = db.execute("SELECT 1 FROM deleted WHERE kind='task' AND ref=?", (task_id,)).fetchone()
                    if op['op'] == 'delete':
                        self.delete_task(task_id, _db=db)
                    elif op['op'] == 'unignore':
                        self.unignore('task', task_id, _db=db)
                    elif dead:
                        continue
                    elif op['op'] == 'ignore':
                        self.ignore('task', task_id, _db=db)
                    elif self.patch(task_id, {'status': op['status']}, _db=db) is None:
                        raise AgentValidationError('not_found', 'Status target does not exist', index=index)
                self.prune_completed(_db=db)
                self.prune_expired_exams(_db=db)
                if platform in QUIZ_FILTER_SOURCES:
                    self.prune_non_homework_quizzes(platform, _db=db)
                # Persist provenance for hash IDs even after deletion/pruning.
                self._device_meta(db, 'device_task_platforms', mapping)
                revision = self._write_revision_in_tx(db)
                result = {
                    'ok': True, 'platform': platform,
                    'owner': 'phone' if phone_owned else 'pc',
                    'revision': revision, 'server_time': datetime.now(BEIJING_TZ).isoformat(timespec='seconds'),
                    'items': [dict(r) for r in db.execute(
                        'SELECT * FROM tasks WHERE source=? ORDER BY id', (platform,)
                    ) if r['type'] in DEVICE_TASK_TYPES],
                    'owns_platform': True,
                }
                overridden = {r['id'] for r in db.execute(
                    "SELECT o.id FROM task_status_merge o JOIN tasks t ON t.id=o.id WHERE t.source=? AND o.kind='explicit'",
                    (platform,),
                )}
                result['status_overrides'] = [task['id'] for task in result['items'] if task['id'] in overridden]
                for table in ('ignored', 'deleted'):
                    result[table] = sorted(r['ref'] for r in db.execute(
                        f"SELECT ref FROM {table} WHERE kind='task'"
                    ) if mapping.get(r['ref']) == platform or r['ref'].startswith(platform + ':'))
            self._version = revision
            return result
