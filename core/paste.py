import re
from datetime import date, datetime, timedelta
from core.store import prepare

DATE = re.compile(r'\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}日|今天|明天|后天|(?:下)?周[一二三四五六日天]')
TIME = re.compile(r'\s*(\d{1,2}):(\d{2})(?::(\d{2}))?')

def parse(text, today=None):
    today = today or date.today()
    match = DATE.search(text)
    due = None
    if match:
        word = match.group()
        try:
            if '-' in word:
                day = date(*map(int, word.split('-')))
            elif '月' in word:
                month, daynum = map(int, re.findall(r'\d+', word))
                day = date(today.year, month, daynum)
            elif word in ('今天', '明天', '后天'):
                day = today + timedelta(days={'今天': 0, '明天': 1, '后天': 2}[word])
            else:
                weekday = '一二三四五六日'.index('日' if word[-1] == '天' else word[-1])
                day = today - timedelta(days=today.weekday()) + timedelta(days=weekday + (7 if word.startswith('下') else 0))
            time_match = TIME.match(text, match.end())
            hour, minute, second = (map(int, (time_match.group(1), time_match.group(2), time_match.group(3) or '0')) if time_match else (0, 0, 0))
            due = datetime(day.year, day.month, day.day, hour, minute, second).isoformat(timespec='seconds')
        except ValueError:
            pass
    kind = 'exam' if '考试' in text else 'homework' if '作业' in text else 'notice'
    course = re.search(r'《([^》]+)》', text) or re.search(r'课程[：:]\s*([^\n，,；;]+)', text)
    first = text.splitlines()[0] if text.splitlines() else ''
    title = DATE.sub('', first, count=1)
    title = re.sub(r'\b\d{1,2}:\d{2}(?::\d{2})?\b', '', title)
    title = re.sub(r'考试|作业|通知', '', title).strip(' ：:，,；;\t') or '未命名事项'
    return prepare({'source': 'manual', 'type': kind, 'title': title, 'course': course.group(1).strip() if course else None, 'due_at': due, 'status': 'unknown', 'url_kind': 'none', 'source_state': 'manual'})
