#!/usr/bin/env python3
"""Study Inbox Agent v2 命令行工具（CLI）。

通过 /api/agent/v2 接口读写本机或局域网 Study Inbox 数据：
- 默认所有 apply 均为预演（dry_run=true），必须显式传 --commit 才真正落盘；
- 绝不在标准输出或错误输出中打印任何 Agent Token；
- 仅依赖 Python 标准库，可直接用仓库 .venv\\Scripts\\python.exe 运行。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_BASE = 'http://127.0.0.1:8789'
DEFAULT_TOKEN_FILE = '.cache/agent-token'
TOKEN_ENV_VAR = 'STUDY_INBOX_AGENT_TOKEN'
TOKEN_HEADER = 'X-Study-Inbox-Agent-Token'
V2_PREFIX = '/api/agent/v2'
DAY_NAMES = {1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日'}


class AgentCliError(Exception):
    def __init__(self, message: str, *, exit_code: int = 1, status_code: int | None = None, detail: Any = None):
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.status_code = status_code
        self.detail = detail


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if callable(reconfigure):
            try:
                reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def _redact(text: str, secret: str | None) -> str:
    if secret and secret in text:
        return text.replace(secret, '***')
    return text


def resolve_token(*, cli_token: str | None, token_file: str | None, env: dict[str, str] | None = None) -> str | None:
    """按 --token > 环境变量 STUDY_INBOX_AGENT_TOKEN > --token-file 顺序读取 token。"""
    if cli_token is not None and cli_token.strip():
        return cli_token.strip()
    source_env = os.environ if env is None else env
    env_val = (source_env.get(TOKEN_ENV_VAR) or '').strip()
    if env_val:
        return env_val
    tf = token_file or DEFAULT_TOKEN_FILE
    candidates = [Path(tf)]
    if not Path(tf).is_absolute():
        repo_root = Path(__file__).resolve().parent.parent
        candidates.append(repo_root / tf)
    for path in candidates:
        try:
            if path.is_file():
                content = path.read_text(encoding='utf-8').strip()
                if content:
                    return content
        except OSError:
            continue
    return None


def _is_loopback_base(base_url: str) -> bool:
    host = (urllib.parse.urlparse(base_url).hostname or '').lower()
    return host in ('127.0.0.1', 'localhost', '::1')


def request_json(
    base_url: str,
    method: str,
    path: str,
    *,
    query: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    base = base_url.rstrip('/')
    url = base + path
    if query:
        filtered = {k: str(v) for k, v in query.items() if v is not None and str(v) != ''}
        if filtered:
            url = f'{url}?{urllib.parse.urlencode(filtered)}'

    headers = {'Accept': 'application/json'}
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json; charset=utf-8'
    if token and (method.upper() != 'GET' or not _is_loopback_base(base)):
        headers[TOKEN_HEADER] = token

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    # 本机或局域网直连，避免系统 HTTP 代理劫持 127.0.0.1 / 私有地址
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw_err = exc.read().decode('utf-8', errors='replace')
        detail: Any = raw_err
        try:
            parsed = json.loads(raw_err) if raw_err else {}
            detail = parsed.get('detail', parsed)
        except ValueError:
            pass
        detail_str = json.dumps(detail, ensure_ascii=False) if isinstance(detail, (dict, list)) else str(detail)
        msg = _redact(f'HTTP {exc.code} 请求失败：{detail_str}', token)
        raise AgentCliError(msg, exit_code=1, status_code=exc.code, detail=detail) from None
    except urllib.error.URLError as exc:
        reason = _redact(str(exc.reason), token)
        raise AgentCliError(f'无法连接 Study Inbox 服务（{base}）：{reason}', exit_code=1) from None
    except (TimeoutError, OSError) as exc:
        raise AgentCliError(_redact(f'网络请求异常：{exc}', token), exit_code=1) from None


def _load_plan_payload(plan_arg: str) -> dict[str, Any]:
    try:
        if plan_arg == '-':
            raw = sys.stdin.read()
        else:
            raw = Path(plan_arg).read_text(encoding='utf-8')
    except OSError as exc:
        raise AgentCliError(f'无法读取计划文件 {plan_arg}：{exc}', exit_code=2) from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AgentCliError(f'计划文件不是合法 JSON：{exc}', exit_code=2) from None

    if isinstance(data, list):
        return {'operations': data}
    if isinstance(data, dict):
        return dict(data)
    raise AgentCliError('计划文件顶层必须是 JSON 对象或操作数组', exit_code=2)


def _format_human(cmd: str, data: dict[str, Any]) -> str:
    lines: list[str] = []
    if cmd == 'manifest':
        lines.append(f"Study Inbox Agent API {data.get('version')} ({data.get('base_path')})")
        lines.append(f"说明：{data.get('description', '')}")
        lines.append(f"端点数量：{len(data.get('endpoints', {}))}，操作数量：{len(data.get('operations', []))}")
        lines.append('支持的操作：' + ', '.join(op['op'] for op in data.get('operations', [])))
        return '\n'.join(lines)

    if cmd == 'state':
        c = data.get('counts', {})
        ig = c.get('ignored', {})
        dl = c.get('deleted', {})
        cal = data.get('calendar', {})
        term = data.get('term', {})
        lines.append(f"当前 revision：{data.get('revision')}")
        lines.append(
            f"数据计数：任务 {c.get('tasks', 0)}（可见 {c.get('tasks_visible', 0)}）｜"
            f"课表 {c.get('timetable', 0)} 条（{c.get('courses', 0)} 门课）｜"
            f"网课 {c.get('online_courses', 0)}｜成绩 {c.get('grades', 0)}"
        )
        lines.append(
            f"已忽略：{ig.get('total', 0)}（任务 {ig.get('task', 0)} / 课程 {ig.get('course', 0)} / 课表指纹 {ig.get('timetable', 0)}）｜"
            f"永久屏蔽：{dl.get('total', 0)}（任务 {dl.get('task', 0)} / 课程 {dl.get('course', 0)}）"
        )
        cal_desc = f"{cal.get('start')} 起，共 {cal.get('weeks')} 周（当前第 {cal.get('current_week')} 周）" if cal.get('start') else '未同步'
        term_mode = '手动设置' if term.get('manual') else '跟随校历'
        term_desc = f"{term_mode}（start={term.get('start')}, weeks={term.get('weeks')}, duration={term.get('duration')}m）"
        lines.append(f"校历：{cal_desc}")
        lines.append(f"学期设置：{term_desc}")
        return '\n'.join(lines)

    if cmd == 'timetable':
        lines.append(f"课表（revision={data.get('revision')}，共 {data.get('count', 0)} 条）")
        for e in data.get('entries', []):
            d = DAY_NAMES.get(e.get('day'), str(e.get('day')))
            slot = f"{e.get('start')}-{e.get('end')}节" if e.get('start') != e.get('end') else f"第{e.get('start')}节"
            lines.append(
                f"  #{e.get('id')} [{e.get('source')}] {d} {slot} · {e.get('name')} "
                f"({e.get('weeks')}) @ {e.get('room') or '-'} / {e.get('teacher') or '-'}"
            )
        if 'ignored_fingerprints' in data:
            lines.append(f"已忽略课表指纹：{len(data['ignored_fingerprints'])} 条")
        return '\n'.join(lines)

    if cmd == 'courses':
        lines.append(f"课程列表（revision={data.get('revision')}，共 {data.get('count', 0)} 门）")
        for c in data.get('courses', []):
            teachers = '、'.join(c.get('teachers') or []) or '-'
            lines.append(
                f"  {c.get('name')} (kch={c.get('kch') or '-'}, 学分={c.get('credit') or '-'}, "
                f"教师={teachers}, 排课={c.get('entry_count', 0)}条)"
            )
        return '\n'.join(lines)

    if cmd == 'tasks':
        lines.append(f"任务列表（revision={data.get('revision')}，共 {data.get('count', 0)} 条）")
        for t in data.get('tasks', []):
            due = t.get('due_at') or t.get('due_date_hint') or '无截止时间'
            ig_tag = ' [已忽略]' if t.get('ignored') else ''
            lines.append(
                f"  [{t.get('id')}] ({t.get('type')}/{t.get('status')}/{t.get('source')}) "
                f"{t.get('course') or '-'} · {t.get('title')} | 截止: {due}{ig_tag}"
            )
        return '\n'.join(lines)

    if cmd == 'ignore':
        lines.append(
            f"忽略与永久屏蔽（revision={data.get('revision')}，"
            f"已忽略 {data.get('ignored_count', 0)} 条，永久屏蔽 {data.get('deleted_count', 0)} 条）"
        )
        for item in data.get('ignored', []):
            extra = f" · {item.get('title')}" if item.get('title') else ''
            lines.append(f"  [忽略/{item.get('kind')}] {item.get('ref')}{extra}")
        for item in data.get('deleted', []):
            lines.append(f"  [永久屏蔽/{item.get('kind')}] {item.get('ref')}")
        return '\n'.join(lines)

    if cmd == 'settings':
        cal = data.get('calendar', {})
        term = data.get('term', {})
        lines.append(f"学期与校历设置（revision={data.get('revision')}）")
        lines.append(f"  教务校历：start={cal.get('start')}, end={cal.get('end')}, weeks={cal.get('weeks')}, current_week={cal.get('current_week')}")
        lines.append(
            f"  学期配置：configured={term.get('configured')}, manual={term.get('manual')}, "
            f"start={term.get('start')}, weeks={term.get('weeks')}, duration={term.get('duration')}分钟"
        )
        lines.append('  节次时间：' + ', '.join(term.get('times', [])))
        return '\n'.join(lines)

    if cmd == 'grades':
        lines.append(f"课程成绩（只读，revision={data.get('revision')}，共 {data.get('count', 0)} 条）")
        for g in data.get('grades', []):
            lines.append(f"  [{g.get('source')}] {g.get('course')}：{g.get('score')}（学分={g.get('credit') or '-'}, 绩点={g.get('gpa') or '-'}）")
        return '\n'.join(lines)

    if cmd == 'online-courses':
        lines.append(f"网课进度（只读，revision={data.get('revision')}，共 {data.get('count', 0)} 门）")
        for c in data.get('courses', []):
            lines.append(f"  [{c.get('source')}] {c.get('name')}：{c.get('items_done', 0)}/{c.get('items_total', 0)}")
        return '\n'.join(lines)

    if cmd == 'adapters':
        lines.append(f"平台连接状态（只读，revision={data.get('revision')}，共 {data.get('count', 0)} 个）")
        for a in data.get('adapters', []):
            login_str = '已登录' if a.get('logged_in') else '未登录'
            sync_st = (a.get('sync') or {}).get('state', 'idle')
            lines.append(f"  {a.get('platform')}（{a.get('label')}）：{login_str} / 同步状态={sync_st}")
        return '\n'.join(lines)

    if cmd == 'parse':
        draft = data.get('draft', {})
        lines.append(f"解析草稿（未落库）：[{draft.get('type')}] {draft.get('title')}")
        lines.append(f"  课程={draft.get('course') or '-'} | due_at={draft.get('due_at') or '-'} | due_date_hint={draft.get('due_date_hint') or '-'}")
        return '\n'.join(lines)

    if cmd == 'apply':
        mode_str = '预演（dry_run=true，未落盘）' if data.get('dry_run') else '正式提交（applied=true）'
        lines.append(f"执行模式：{mode_str}")
        lines.append(f"revision：{data.get('previous_revision')} -> {data.get('revision')}")
        if data.get('backup_path'):
            lines.append(f"写前快照：{data.get('backup_path')}")
        s = data.get('summary', {})
        lines.append(
            f"汇总：共 {s.get('operations', 0)} 条操作（新增 {s.get('added', 0)} / 更新 {s.get('updated', 0)} / "
            f"删除 {s.get('deleted', 0)} / 忽略 {s.get('ignored', 0)} / 取消忽略 {s.get('unignored', 0)} / "
            f"解封 {s.get('restored', 0)}）"
        )
        for r in data.get('results', []):
            ref = f" ({r['client_ref']})" if r.get('client_ref') else ''
            risk = ' [注意: sync_overwrite_risk]' if r.get('sync_overwrite_risk') else ''
            target = r.get('id') if r.get('id') is not None else (r.get('ref') or r.get('ids') or '')
            lines.append(f"  #{r.get('index')}{ref} {r.get('op')} -> {r.get('status')} {target}{risk}".rstrip())
        return '\n'.join(lines)

    return json.dumps(data, ensure_ascii=False, indent=2)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--base', default=argparse.SUPPRESS, help=f'服务基址（默认 {DEFAULT_BASE}）')
    common.add_argument('--token', default=argparse.SUPPRESS, help=f'Agent Token（优先于环境变量 {TOKEN_ENV_VAR} 与 token 文件）')
    common.add_argument('--token-file', default=argparse.SUPPRESS, help=f'Token 文件路径（默认 {DEFAULT_TOKEN_FILE}）')
    common.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='以标准 JSON 格式输出结果')
    common.add_argument('--timeout', type=float, default=argparse.SUPPRESS, help='HTTP 超时秒数（默认 30）')

    parser = argparse.ArgumentParser(
        prog='study-inbox-agent',
        description='Study Inbox Agent v2 命令行客户端（默认安全预演，加 --commit 才真正写入）。',
        parents=[common],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            '常用示例：\n'
            '  study-inbox-agent.py state\n'
            '  study-inbox-agent.py tasks --type homework --status todo\n'
            '  study-inbox-agent.py timetable --source jw --json\n'
            '  study-inbox-agent.py apply plan.json            # 默认 dry_run=true 预演\n'
            '  study-inbox-agent.py apply plan.json --commit   # 正式原子提交\n'
        ),
    )
    sub = parser.add_subparsers(dest='command', title='子命令', metavar='<子命令>')

    sub.add_parser('manifest', parents=[common], help='查看 v2 接口自描述契约')
    sub.add_parser('state', parents=[common], help='查看全局 revision、各表计数与学期/校历概览')

    p_tt = sub.add_parser('timetable', parents=[common], help='查询扁平课表条目')
    p_tt.add_argument('--name', help='按课程名精确过滤')
    p_tt.add_argument('--kch', help='按课程代码精确过滤')
    p_tt.add_argument('--source', help='按来源过滤（manual/jw/import）')
    p_tt.add_argument('--day', type=int, help='按星期（1–7）过滤')
    p_tt.add_argument('--include-ignored', action='store_true', help='附带已忽略课表指纹列表')

    p_courses = sub.add_parser('courses', parents=[common], help='按课程聚合查询课表')
    p_courses.add_argument('--name', help='按课程名精确过滤')
    p_courses.add_argument('--kch', help='按课程代码精确过滤')

    p_tasks = sub.add_parser('tasks', parents=[common], help='查询作业/考试/通知/课程任务')
    p_tasks.add_argument('--type', help='按类型过滤（homework/exam/course/notice）')
    p_tasks.add_argument('--source', help='按来源过滤（manual/chaoxing/yiban/yuketang/jw/mooc）')
    p_tasks.add_argument('--status', help='按状态过滤（todo/done/unknown）')
    p_tasks.add_argument('--course', help='按课程名精确过滤')
    p_tasks.add_argument('--include-ignored', action='store_true', help='包含已忽略任务')

    p_ignore = sub.add_parser('ignore', parents=[common], help='查询已忽略列表（含课表指纹）与永久屏蔽列表')
    p_ignore.add_argument('--kind', choices=['task', 'course', 'timetable'], help='按类别过滤')

    sub.add_parser('settings', parents=[common], help='查询学期/节次设置与教务校历')
    sub.add_parser('grades', parents=[common], help='查询课程成绩（严格只读）')
    sub.add_parser('online-courses', parents=[common], help='查询网课章节进度（严格只读）')
    sub.add_parser('adapters', parents=[common], help='查询各平台登录与同步状态（严格只读）')

    p_parse = sub.add_parser('parse', parents=[common], help='解析自然语言通知为任务草稿（不落库）')
    p_parse.add_argument('text', help='待解析文本，传 - 表示从标准输入读取')

    p_apply = sub.add_parser('apply', parents=[common], help='批量校验、预演或提交变更计划（默认 dry_run=true）')
    p_apply.add_argument('plan', help='计划 JSON 文件路径，传 - 表示从标准输入读取')
    p_apply.add_argument('--commit', action='store_true', help='显式确认落盘（将 dry_run 置为 false）')
    p_apply.add_argument('--expected-revision', type=int, default=None, help='覆盖或指定乐观锁 expected_revision')

    return parser


def run_cli(argv: list[str] | None = None) -> tuple[int, str]:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2, ''

    base = getattr(args, 'base', DEFAULT_BASE)
    cli_token = getattr(args, 'token', None)
    token_file = getattr(args, 'token_file', DEFAULT_TOKEN_FILE)
    as_json = bool(getattr(args, 'json', False))
    timeout = float(getattr(args, 'timeout', 30.0))
    token = resolve_token(cli_token=cli_token, token_file=token_file)

    cmd = args.command
    if cmd == 'manifest':
        data = request_json(base, 'GET', f'{V2_PREFIX}/manifest', token=token, timeout=timeout)
    elif cmd == 'state':
        data = request_json(base, 'GET', f'{V2_PREFIX}/state', token=token, timeout=timeout)
    elif cmd == 'timetable':
        query: dict[str, Any] = {'name': args.name, 'kch': args.kch, 'source': args.source, 'day': args.day}
        if args.include_ignored:
            query['include_ignored'] = 'true'
        data = request_json(base, 'GET', f'{V2_PREFIX}/timetable', query=query, token=token, timeout=timeout)
    elif cmd == 'courses':
        data = request_json(base, 'GET', f'{V2_PREFIX}/courses', query={'name': args.name, 'kch': args.kch}, token=token, timeout=timeout)
    elif cmd == 'tasks':
        query = {'type': args.type, 'source': args.source, 'status': args.status, 'course': args.course}
        if args.include_ignored:
            query['include_ignored'] = 'true'
        data = request_json(base, 'GET', f'{V2_PREFIX}/tasks', query=query, token=token, timeout=timeout)
    elif cmd == 'ignore':
        data = request_json(base, 'GET', f'{V2_PREFIX}/ignore', query={'kind': args.kind}, token=token, timeout=timeout)
    elif cmd == 'settings':
        data = request_json(base, 'GET', f'{V2_PREFIX}/settings', token=token, timeout=timeout)
    elif cmd == 'grades':
        data = request_json(base, 'GET', f'{V2_PREFIX}/grades', token=token, timeout=timeout)
    elif cmd == 'online-courses':
        data = request_json(base, 'GET', f'{V2_PREFIX}/online-courses', token=token, timeout=timeout)
    elif cmd == 'adapters':
        data = request_json(base, 'GET', f'{V2_PREFIX}/adapters', token=token, timeout=timeout)
    elif cmd == 'parse':
        text = sys.stdin.read() if args.text == '-' else args.text
        data = request_json(base, 'POST', f'{V2_PREFIX}/tasks/parse', body={'text': text}, token=token, timeout=timeout)
    elif cmd == 'apply':
        payload = _load_plan_payload(args.plan)
        if args.expected_revision is not None:
            payload['expected_revision'] = args.expected_revision
        # 默认强制预演：未传 --commit 时即使文件里写了 dry_run:false 也不落盘
        payload['dry_run'] = not bool(args.commit)
        data = request_json(base, 'POST', f'{V2_PREFIX}/apply', body=payload, token=token, timeout=timeout)
    else:
        raise AgentCliError(f'未知子命令：{cmd}', exit_code=2)

    output = json.dumps(data, ensure_ascii=False, indent=2) if as_json else _format_human(cmd, data)
    output = _redact(output, token)
    return 0, output


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    try:
        code, output = run_cli(argv)
    except AgentCliError as exc:
        print(exc.message, file=sys.stderr)
        return exc.exit_code
    if output:
        print(output)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
