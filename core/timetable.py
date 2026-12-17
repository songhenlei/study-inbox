"""教务课表的文本、JSON 和带文字层的 PDF 导入。星期一为 1。"""
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
import unicodedata
from pathlib import Path


MAX_WEEK = 53
MAX_PERIOD = 12
DAYS = '一二三四五六日'
DAY = re.compile(r'(?:星期|礼拜|周)\s*([一二三四五六日天1-7])')
PERIOD = re.compile(r'\(\s*(?:第\s*)?(\d{1,2})(?:\s*[-~至—–]\s*(\d{1,2}))?\s*节\s*\)')
WEEK = re.compile(r'第?(\d{1,2})(?:[-~至—–](\d{1,2}))?周?(?:\(([单双])周?\)|([单双])周?)?')
WEEK_FRAGMENT = re.compile(r'[\d\s第每周单双(),、;~至—–-]+')
ROOM_KEYS = ('场地', '教室', '地点', '上课地点')
TEACHER_KEYS = ('教师', '任课教师', '老师')
FIELD_LABEL = re.compile(
    r'(?:/\s*|(?<=\s))(' + '|'.join(r'\s*'.join(k) for k in ROOM_KEYS + TEACHER_KEYS) + r')\s*:')


def fingerprint(day, start, end, name, weeks, room, teacher, kch) -> str:
    """删除标记只匹配同一段排课，学分、来源和本地 ID 的变化不影响匹配。"""
    parts = [str(v).strip() if v is not None else ''
             for v in (day, start, end, name, weeks, room, teacher, kch)]
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:12]


def _weeks(value: str) -> list[int]:
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', value))
    numbers = set()
    for item in re.split('[,、;]', text):
        if item in ('每周', '单周', '双周'):
            item = f'1-{MAX_WEEK}周' + (item[0] if item != '每周' else '')
        match = WEEK.fullmatch(item)
        if not match:
            raise ValueError('周次格式有误，请使用 3-14周,18周 或 1-16周(双) 等格式')
        first, last, bracket, suffix = match.groups()
        start, end = int(first), int(last or first)
        if not 1 <= start <= end <= MAX_WEEK:
            raise ValueError(f'周次范围应在 1 到 {MAX_WEEK} 之间')
        parity = {None: None, '单': 1, '双': 0}[bracket or suffix]
        numbers.update(w for w in range(start, end + 1) if parity is None or w % 2 == parity)
    if not numbers:
        raise ValueError('所选周次没有符合条件的上课周')
    return sorted(numbers)


def weeks_contain(weeks: str, week: int) -> bool:
    try:
        return isinstance(weeks, str) and week in _weeks(weeks)
    except ValueError:
        return False


def _day(value) -> int:
    text = str(value).strip()
    match = DAY.fullmatch(text)
    if match:
        text = match[1]
    if len(text) == 1 and text in DAYS + '天':
        return DAYS.index(text.replace('天', '日')) + 1
    if re.fullmatch('[1-7]', text):
        return int(text)
    raise ValueError('请在课程前标明星期（如周一），或选择未标星期的上课日')


def _field(value, label: str, *, limit: int = 256) -> str:
    if value is None:
        return ''
    if not isinstance(value, str) or len(value) > limit or re.search(r'[\x00\ud800-\udfff]', value):
        raise ValueError(f'{label}内容无效或过长')
    return value.strip()


def _entry(row: dict) -> dict:
    name = _field(row.get('name'), '课程名').rstrip('★☆◇◆●○ \t')
    if not name:
        raise ValueError('缺少课程名')
    start, end = row.get('start'), row.get('end', row.get('start'))
    if (not all(re.fullmatch(r'\d{1,2}', str(i)) for i in (start, end))
            or not 1 <= int(start) <= int(end) <= MAX_PERIOD):
        raise ValueError(f'请检查「{name}」的节次（1–{MAX_PERIOD} 节）')
    weeks = _field(row.get('weeks'), '周次')
    _weeks(weeks)
    room = row.get('room') or next((row[k] for k in ROOM_KEYS if row.get(k)), '')
    entry = dict(day=_day(row.get('day')), start=int(start), end=int(end), name=name,
                 weeks=weeks, room=_field(room, '场地'),
                 teacher=_field(row.get('teacher', row.get('教师')), '教师'))
    for key, label in (('kch', '课程代码'), ('credit', '学分')):
        if key in row:
            value = row[key]
            if type(value) is int or (type(value) is float and math.isfinite(value)):
                value = str(value)
            entry[key] = _field(value, label) or None
    if 'note' in row:
        entry['note'] = _field(row['note'], '备注', limit=1000) or None
    return entry


def _cell_lines(text: str) -> list[str]:
    """只合并节次和字段名内的空白，保留课名、地点和姓名中的空格。"""
    text = unicodedata.normalize('NFKC', text)
    text = PERIOD.sub(lambda m: ''.join(m[0].split()), text)
    # 教务系统可能用空格或换行代替字段前的斜杠。
    text = FIELD_LABEL.sub(lambda m: '/' + ''.join(m[1].split()) + ':', text)
    return [s.strip() for s in text.splitlines() if s.strip()]


def _cell(day, text: str) -> dict:
    match = PERIOD.search(text)
    if not match:
        raise ValueError('未识别到节次，请使用「课程名 (1-2节)5-8周/场地:教室/教师:老师」')
    if PERIOD.search(text, match.end()):
        raise ValueError('同一行有多组节次，请将每门课单独写一行')
    weeks, *fields = text[match.end():].split('/')
    row = dict(day=day, name=text[:match.start()], start=match[1],
               end=match[2] or match[1], weeks=''.join(weeks.split()))
    for field in fields:
        key, _, value = field.partition(':')
        if key in ROOM_KEYS and value.strip():
            row['room'] = value
        if key in TEACHER_KEYS:
            row['teacher'] = value
    return _entry(row)


def parse_text(text: str, day=None) -> list[dict]:
    """支持每行带星期、按星期分组、或为单元格文本单独传 day。"""
    lines = _cell_lines(text)
    cells = []
    current = None
    pending_name = []
    for i, line in enumerate(lines):
        heading = DAY.match(line)
        if heading:
            if pending_name:
                raise ValueError('请在课程名后标明节次和周次')
            day = _day(heading[1])
            current = None
            line = line[heading.end():].lstrip(' :|/\t')
        if not line:
            continue
        if PERIOD.search(line):
            current = [*pending_name, line]
            cells.append((day, current))
            pending_name = []
            continue
        if current and not pending_name:
            # 节次独占下一行时，先为它保留课名，尤其是上一门课的教师为空时。
            before_period = i + 1 < len(lines) and PERIOD.match(lines[i + 1])
            previous = current[-1]
            last_key = previous.rpartition('/')[2].partition(':')[0]
            if ('/' in line or line.startswith(':') or WEEK_FRAGMENT.fullmatch(line)
                    or (not before_period and (previous.endswith(('/', ':'))
                                               or last_key in ROOM_KEYS + TEACHER_KEYS))):
                current.append(line)
                continue
        pending_name.append(line)
    if pending_name or not cells:
        raise ValueError('未识别到完整课程，请检查课程名、节次和周次')
    return [_cell(weekday, ''.join(parts)) for weekday, parts in cells]


def parse_json(data) -> list[dict]:
    if isinstance(data, dict) and 'text' in data:
        text = data['text']
        if not isinstance(text, str):
            raise ValueError('请粘贴课表文本')
        if not text.lstrip().startswith(('[', '{')):
            return parse_text(text, data.get('day'))
        data = json.loads(text)
    if isinstance(data, str):
        return parse_text(data)
    if isinstance(data, dict):
        data = data.get('items', [data])
    if not isinstance(data, list) or not data or len(data) > 1000:
        raise ValueError('请提供 1–1000 条课表记录')
    rows = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get('alternates', []), list):
            raise ValueError('课表记录格式有误')
        rows.append(_entry(item))
        for alt in item.get('alternates', []):
            if not isinstance(alt, dict):
                raise ValueError('分周授课记录格式有误')
            rows.append(_entry(dict(item, weeks=alt.get('weeks'), teacher=alt.get('teacher'))))
    return rows


def timetable_entries(rows: list[dict]) -> list[dict]:
    """同一课程、节次及场地可能按周换教师。数据库逐段存，界面按时段计数。"""
    result = {}
    for row in rows:
        key = tuple(row.get(k) for k in ('day', 'start', 'end', 'name', 'room',
                                         'source', 'kch', 'credit'))
        numbers = _weeks(row['weeks'])
        if key not in result:
            result[key] = dict(row, week_numbers=numbers)
        else:
            alt = dict(weeks=row['weeks'], teacher=row['teacher'], week_numbers=numbers)
            if 'note' in row:
                alt['note'] = row['note']
            result[key].setdefault('alternates', []).append(alt)
            # 保留旧的 alternates 格式，分周操作按相同下标找到对应的数据库记录。
            if 'id' in row:
                result[key].setdefault('alternate_ids', []).append(row['id'])
    return list(result.values())


def _column(day: int, lines: list[str]) -> list[dict]:
    # 先拼接同一列的各页。课程名通常独占一行，节次是每段课程的稳定标记。
    lines = _cell_lines('\n'.join(lines))
    starts = []
    for i, line in enumerate(lines):
        period = PERIOD.search(line)
        if not period:
            continue
        first = i
        if not line[:period.start()].strip():
            first -= 1
            while first > 0 and not re.search(r'[/：:]|\d+\.\d+$', lines[first - 1]):
                if PERIOD.search(lines[first - 1]) or WEEK_FRAGMENT.fullmatch(lines[first - 1]):
                    break
                first -= 1
        if first < 0 or (starts and first <= starts[-1]):
            raise ValueError('无法识别 PDF 中的课程名，请改用粘贴文本')
        starts.append(first)
    return [_cell(day, ''.join(lines[start:end]))
            for start, end in zip(starts, starts[1:] + [len(lines)])]


def _pdf_rows(doc) -> list[dict]:
    import pymupdf

    if doc.needs_pass or not 1 <= len(doc) <= 20:
        raise ValueError('请上传未加密且不超过 20 页的课表 PDF')
    columns = {d: [] for d in range(1, 8)}
    centers = {}
    for page in doc:
        lines = []
        for block in page.get_text('dict', flags=0)['blocks']:
            for line in block.get('lines', []):
                text = ''.join(s['text'] for s in line['spans']).strip()
                if not text:
                    continue
                # PDF 可能带 /Rotate，必须用显示坐标划分星期列。
                rect = pymupdf.Rect(line['bbox']) * page.rotation_matrix
                x = (rect.x0 + rect.x1) / (2 * page.rect.width)
                lines.append((rect.y0, x, unicodedata.normalize('NFKC', text)))
        headers = [(y, x, _day(t)) for y, x, t in lines if DAY.fullmatch(t)]
        if len({d for _, _, d in headers}) == 7:
            centers = {d: x for _, x, d in headers}
            top = max(y for y, _, _ in headers)
        elif centers:
            top = -1  # 教务系统的续页可能不重复表头
        else:
            raise ValueError('未找到周一至周日的表头，请使用可复制文字的课表 PDF 或粘贴文本')
        half = (centers[7] - centers[1]) / 12
        for y, x, text in sorted(lines):
            if y <= top:
                continue
            if text.startswith(('实践课程:', '其他课程:', '打印时间:')):
                break
            day = min(centers, key=lambda d: abs(centers[d] - x))
            if abs(centers[day] - x) <= half:
                columns[day].append(text)
    rows = [row for day, lines in columns.items() for row in _column(day, lines)]
    if not rows:
        raise ValueError('没有识别到带节次和周次的课程，请检查 PDF 或使用粘贴文本')
    return rows


def parse_pdf(content: bytes) -> list[dict]:
    """隔离 PyMuPDF 的原生解析，限制耗时。虚拟环境未装时复用基础 Python。"""
    if b'%PDF-' not in content[:1024]:
        raise ValueError('文件不是有效的 PDF')
    python = sys.executable if importlib.util.find_spec('pymupdf') else sys._base_executable
    try:
        proc = subprocess.run(
            [python, '-I', '-B', str(Path(__file__).resolve())],
            input=content, capture_output=True, timeout=20,
        )
    except subprocess.TimeoutExpired:
        raise ValueError('PDF 解析超时，请精简文件或粘贴文本') from None
    if proc.returncode == 2:
        raise RuntimeError('本机 Python 缺少 PyMuPDF，请安装后再上传或使用粘贴文本')
    if proc.returncode:
        raise ValueError('PDF 无法读取，请重新导出课表或使用粘贴文本')
    try:
        result = json.loads(proc.stdout)
    except (ValueError, UnicodeError):
        raise ValueError('PDF 解析结果无效，请重新导出课表或粘贴文本') from None
    if 'error' in result:
        raise ValueError(result['error'])
    return result['rows']


if __name__ == '__main__':
    try:
        import pymupdf
    except ImportError:
        sys.exit(2)
    try:
        with pymupdf.open(stream=sys.stdin.buffer.read(), filetype='pdf') as pdf:
            print(json.dumps({'rows': _pdf_rows(pdf)}))
    except ValueError as exc:
        print(json.dumps({'error': str(exc)}))
