import re
from datetime import date, timedelta

from core.store import normalize_due, prepare

DEADLINE = re.compile(
    r'(?P<label>(?:截止(?:时间|日期)?[为至到]?|请于)[ \t：:]*)?'
    r'(?P<day>\d{4}-\d{1,2}-\d{1,2}|(?:\d{4}年)?\d{1,2}月\d{1,2}日|今天|明天|后天|下?周[一二三四五六日天])'
    r'(?:(?:T|[ \t]*)(?P<hour>\d{1,2})[:：](?P<minute>\d{2})'
    r'(?::(?P<second>\d{2})(?:\.\d+)?)?(?P<zone>Z|[+-]\d{2}:\d{2})?)?'
    r'(?P<action>[ \t]*[（(]?(?:之前|前)?[ \t]*(?:提交|完成|截止|交(?=\s|$))[)）]?)?'
)
COURSE = re.compile(
    r'(?:课程[：:][ \t]*)?《([^》\n]+)》'
    r'|课程[：:][ \t]*([^，,；;\r\n]+(?=[，,；;\r\n])|[^\s，,；;]+)'
)
RELATIVE_DAYS = {'今天': 0, '明天': 1, '后天': 2}


def _day(word, today):
    if '-' in word:
        return date(*map(int, word.split('-')))
    if '月' in word:
        parts = list(map(int, re.findall(r'\d+', word)))
        return date(*parts) if len(parts) == 3 else date(today.year, *parts)
    if word in RELATIVE_DAYS:
        return today + timedelta(days=RELATIVE_DAYS[word])
    weekday = '一二三四五六日'.index('日' if word[-1] == '天' else word[-1])
    return today + timedelta(days=weekday - today.weekday(), weeks=int(word.startswith('下')))


def parse(text, today=None):
    course = None
    if label := COURSE.search(text):
        course = (label[1] or label[2]).strip()
        text = text[:label.start()] + ' ' + text[label.end():]

    kind = 'notice'
    if '考试' in text:
        kind = 'exam'
    elif re.search(r'作业|练习|习题|提交\s*实验报告', text):
        kind = 'homework'

    # 一条通知可能还有发布日期，优先选带截止或提交提示的日期。
    match = next((m for m in DEADLINE.finditer(text) if m['label'] or m['action']), None)
    match = match or DEADLINE.search(text)
    due = None
    date_hint = None
    if match:
        try:
            day = _day(match['day'], today or date.today())
            date_hint = day.isoformat()
            if match['hour']:
                hour, minute, second = (int(match[key] or 0) for key in ('hour', 'minute', 'second'))
                due = normalize_due(f'{day}T{hour:02}:{minute:02}:{second:02}{match["zone"] or ""}')
        except (ValueError, OverflowError):
            pass

        # 仅移除紧挨日期的提示词，标题可能在「前提交」之后。
        before = text[:match.start()].rstrip()
        after = text[match.end():].lstrip()
        if before.endswith(('（', '(')):
            before = before[:-1]
            after = after.lstrip('）)')
        text = before + ' ' + after

    lines = (re.sub(r'\s+', ' ', line).strip(' ，,；;。-—/') for line in text.splitlines())
    first = next((line for line in lines if line), '')
    title = re.sub(r'(?:作业|考试|通知)\s*[：:]', ' ', first).strip(' ：:')
    title = title or first.strip(' ：:') or '未命名事项'
    return prepare({
        'source': 'manual', 'type': kind, 'title': title, 'course': course, 'due_at': due, 'due_date_hint': date_hint,
        'status': 'unknown', 'url_kind': 'none', 'source_state': 'manual',
    })
