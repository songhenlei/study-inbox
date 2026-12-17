import contextlib
import hashlib
import json
import math
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from core.timetable import _day, _entry, _field, _weeks, fingerprint

BEIJING_TZ = timezone(timedelta(hours=8))
FIELDS = ('id', 'source', 'native_id', 'type', 'title', 'course', 'start_at', 'due_at', 'due_date_hint', 'status', 'url', 'url_kind', 'source_state', 'last_synced_at', 'confirmed_at', 'created_at', 'updated_at')
TIMETABLE_FIELDS = ('day', 'start', 'end', 'name', 'weeks', 'room', 'teacher', 'kch', 'credit')
TIMETABLE_WRITABLE_SET = frozenset(TIMETABLE_FIELDS)
TIMETABLE_MATCH_SET = frozenset((*TIMETABLE_FIELDS, 'source'))
MAX_AGENT_OPERATIONS = 500
TIMETABLE_COLUMNS = ', '.join((*TIMETABLE_FIELDS, 'source', 'updated_at'))
TIMETABLE_INSERT = (
    f'INSERT INTO timetable ({TIMETABLE_COLUMNS}, source_ref) '
    'VALUES (:day, :start, :end, :name, :weeks, :room, :teacher, :kch, :credit, :source, :updated_at, :source_ref)'
)


def _timetable_ref(row):
    return fingerprint(row['day'], row['start'], row['end'], row['name'], row['weeks'],
                       row['room'], row['teacher'], row['kch'])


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
    return date.fromisoformat(value).isoformat()


class ManualDeadlineConflict(Exception):
    def __init__(self, due_at, due_date_hint):
        super().__init__('The saved manual deadline differs')
        self.due_at = due_at
        self.due_date_hint = due_date_hint


class AgentRevisionConflict(Exception):
    def __init__(self, current_revision: int, expected_revision: int):
        super().__init__(
            f'课表已被修改（期望 revision={expected_revision}，当前 revision={current_revision}），请重新读取后重试'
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
    return {'kch': None, 'credit': None, **parsed}


def now():
    return datetime.now(BEIJING_TZ).replace(tzinfo=None).isoformat(timespec='seconds')

def make_id(task):
    if task.get('native_id') is not None and str(task['native_id']).strip():
        return f"{task['source']}:{task['native_id']}"
    value = json.dumps([task.get(k) or '' for k in ('source', 'title', 'course', 'type')])
    return hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]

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
            if 'due_date_hint' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute('ALTER TABLE tasks ADD COLUMN due_date_hint TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS ignored (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')
            db.execute('CREATE TABLE IF NOT EXISTS deleted (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY (kind, ref))')
            db.execute('CREATE TABLE IF NOT EXISTS course_scores (source TEXT NOT NULL, course TEXT NOT NULL, score TEXT, max_score TEXT, class_avg TEXT, attendance TEXT, gpa TEXT, gpa_credit TEXT, credit TEXT, updated_at TEXT, PRIMARY KEY (source, course))')
            score_cols = {r['name'] for r in db.execute('PRAGMA table_info(course_scores)')}
            for col in ('gpa', 'gpa_credit', 'credit'):
                if col not in score_cols:
                    db.execute(f'ALTER TABLE course_scores ADD COLUMN {col} TEXT')
            timetable_schema = '''CREATE TABLE IF NOT EXISTS timetable (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day INTEGER NOT NULL CHECK(day BETWEEN 1 AND 7),
                start INTEGER NOT NULL, end INTEGER NOT NULL,
                name TEXT NOT NULL, weeks TEXT NOT NULL, room TEXT NOT NULL,
                teacher TEXT NOT NULL, updated_at TEXT NOT NULL,
                kch TEXT, credit TEXT, source TEXT NOT NULL DEFAULT 'import', source_ref TEXT,
                CHECK(1 <= start AND start <= end AND end <= 12)
            )'''
            db.execute(timetable_schema)
            tt_cols = {r['name'] for r in db.execute('PRAGMA table_info(timetable)')}
            for col, definition in (('kch', 'TEXT'), ('credit', 'TEXT'),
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

    @property
    def version(self) -> int:
        return self._version

    def _bump(self) -> None:
        self._version += 1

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
        values = {'kch': None, 'credit': None, **_entry(row),
                  'source': 'manual', 'updated_at': now(), 'source_ref': None}
        with self.connect() as db:
            res = dict(db.execute(
                TIMETABLE_INSERT + f' RETURNING id, {TIMETABLE_COLUMNS}', values
            ).fetchone())
        self._bump()
        return res

    def update_timetable_entry(self, entry_id: int, fields: dict) -> dict | None:
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM timetable WHERE id = ?', (entry_id,)).fetchone()
            if row is None:
                return None
            values = _entry({k: fields.get(k, row[k]) for k in TIMETABLE_FIELDS})
            # 分段编辑后再删除时，仍要拦住来源中的原始排课。老库记录在首次编辑时补指纹。
            ref = row['source_ref']
            if row['source'] != 'manual' and not ref:
                ref = _timetable_ref(row)
            assignments = ', '.join(f'{k}=:{k}' for k in TIMETABLE_FIELDS)
            res = dict(db.execute(
                f'UPDATE timetable SET {assignments}, updated_at=:updated_at, source_ref=:source_ref '
                f'WHERE id=:id RETURNING id, {TIMETABLE_COLUMNS}',
                dict(values, id=entry_id, updated_at=now(), source_ref=ref),
            ).fetchone())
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
            deleted = {r['ref'] for r in db.execute("SELECT ref FROM ignored WHERE kind = 'timetable'")}
            for row in rows:
                values = {'room': '', 'teacher': '', 'kch': None, 'credit': None, **row,
                          'source': source, 'updated_at': stamp}
                values['source_ref'] = _timetable_ref(values)
                if values['source_ref'] not in deleted:
                    accepted.append(values)
            db.execute('DELETE FROM timetable WHERE source = ?', (source,))
            # 同一门课可能既来自教务同步又来自 PDF/粘贴导入：自动来源之间按
            # (星期,起止节,课名,周次,教室,教师) 去重（忽略课程代码/学分的差异），
            # 手工添加（source='manual'）永远保留。
            def loose(row):
                return (int(row['day']), int(row['start']), int(row['end']), row['name'],
                        row['weeks'] or '', row['room'] or '', row['teacher'] or '')
            incoming = {loose(v) for v in accepted}
            if incoming:
                for existing in db.execute(
                        "SELECT id, day, start, end, name, weeks, room, teacher FROM timetable "
                        "WHERE source <> 'manual'").fetchall():
                    if loose(existing) in incoming:
                        db.execute('DELETE FROM timetable WHERE id = ?', (existing['id'],))
            db.executemany(TIMETABLE_INSERT, accepted)
        self._bump()
        return accepted

    def clear_timetable(self) -> None:
        with self.connect() as db:
            db.execute('DELETE FROM timetable')
            db.execute("DELETE FROM ignored WHERE kind = 'timetable'")
        self._bump()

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
            current_rev = self._version
            if expected_revision is not None and expected_revision != current_rev:
                raise AgentRevisionConflict(current_rev, expected_revision)

            with contextlib.closing(self.connect()) as db:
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

            # 阶段 3：单事务 BEGIN IMMEDIATE 原子提交。
            with contextlib.closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    live_rows = [
                        dict(r)
                        for r in db.execute(
                            f'SELECT id, {TIMETABLE_COLUMNS}, source_ref FROM timetable ORDER BY day, start, end, id'
                        )
                    ]
                    real_results, real_summary = self._run_timetable_batch(operations, rows=live_rows, db=db)

            self._bump()
            return {
                'ok': True,
                'dry_run': False,
                'applied': True,
                'revision': self._version,
                'previous_revision': current_rev,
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

    def upsert(self, data, *, protect_manual_deadline=False, expected_deadline=None):
        written = self.upsert_many(
            [data], protect_manual_deadline=protect_manual_deadline, expected_deadline=expected_deadline
        )
        return written[0] if written else None

    def upsert_many(self, items, *, protect_manual_deadline=False, expected_deadline=None):
        tasks = [prepare(item) for item in items]
        written: list[dict] = []
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            # 仅跳过「彻底删除」表中的永久屏蔽项；「已忽略」条目照常入库以便展示标题和随时恢复。
            permanently_deleted = {(r['kind'], r['ref']) for r in db.execute('SELECT kind, ref FROM deleted')}
            for task in tasks:
                if ('task', task['id']) in permanently_deleted or (
                    'course', f"{task['source']}|{task.get('course') or ''}"
                ) in permanently_deleted:
                    continue
                previous = db.execute('SELECT * FROM tasks WHERE id = ?', (task['id'],)).fetchone()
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
                    # 平台也报 done 时仍保留历史本地确认，后续同步才不会覆盖它。
                    if previous['confirmed_at'] and previous['status'] == 'done':
                        task['status'] = 'done'
                        task['confirmed_at'] = previous['confirmed_at']
                db.execute('INSERT INTO tasks (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ') ON CONFLICT(id) DO UPDATE SET ' + ','.join(f'{k}=excluded.{k}' for k in FIELDS if k not in ('id', 'created_at')), tuple(task[k] for k in FIELDS))
                written.append(task)
        if written:
            self._bump()
        return written

    def prune_completed(self) -> int:
        """清理已完成的作业和通知：截止时间已过，或没有截止时间。

        保留考试与课程历史、截止时间仍在未来的已完成项（提前交）、
        未完成任务（含已过期未交），以及可恢复的忽略项。
        """
        cutoff = now()
        with self.connect() as db:
            cur = db.execute(
                """DELETE FROM tasks WHERE status='done' AND type IN ('homework', 'notice')
                   AND (due_at IS NULL OR due_at < ?)
                   AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='task' AND ref=tasks.id)
                   AND NOT EXISTS (SELECT 1 FROM ignored WHERE kind='course' AND ref=tasks.source || '|' || tasks.course)""",
                (cutoff,),
            )
            removed = cur.rowcount
        if removed:
            self._bump()
        return removed

    def prune_expired_exams(self, retention_days: int = 7) -> int:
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
        with self.connect() as db:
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
        if removed:
            self._bump()
        return removed

    def prune_non_homework_quizzes(self, source: str | None = None) -> int:
        """清理学习通/雨课堂历史库中误落入 homework 的章节测验/练习条目。"""
        sources = (source,) if source in QUIZ_FILTER_SOURCES else tuple(sorted(QUIZ_FILTER_SOURCES))
        if not sources:
            return 0
        placeholders = ','.join('?' for _ in sources)
        with self.connect() as db:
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
        self._bump()
        return removed

    def delete_task(self, task_id: str) -> int:
        """彻底删除单条任务：删 tasks 行、移除 ignored 记录、写入 deleted 永久屏蔽键。"""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            cur = db.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
            db.execute("DELETE FROM ignored WHERE kind = 'task' AND ref = ?", (task_id,))
            db.execute(
                "INSERT OR IGNORE INTO deleted (kind, ref, created_at) VALUES ('task', ?, ?)",
                (task_id, now()),
            )
            removed = cur.rowcount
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

    def ignore(self, kind: str, ref: str) -> bool:
        """可撤销隐藏。已彻底删除的项不能重新进入恢复列表。"""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM deleted WHERE kind = ? AND ref = ?', (kind, ref)).fetchone():
                return False
            db.execute(
                'INSERT OR IGNORE INTO ignored (kind, ref, created_at) VALUES (?, ?, ?)',
                (kind, ref, now()),
            )
        self._bump()
        return True

    def unignore(self, kind: str, ref: str) -> int:
        with self.connect() as db:
            cur = db.execute('DELETE FROM ignored WHERE kind = ? AND ref = ?', (kind, ref))
            removed = cur.rowcount
        if removed:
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

    def list_scores(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                'SELECT source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at '
                'FROM course_scores ORDER BY course, source'
            )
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
            if updates.get('status') == 'done' and not task.get('confirmed_at'):
                task['confirmed_at'] = now()
            elif task['status'] != 'done':
                task['confirmed_at'] = None
            task['updated_at'] = now()
            db.execute(
                'UPDATE tasks SET status=?, due_at=?, due_date_hint=?, confirmed_at=?, updated_at=? WHERE id=?',
                (task['status'], task['due_at'], task['due_date_hint'], task['confirmed_at'], task['updated_at'], task_id),
            )
        self._bump()
        return task
