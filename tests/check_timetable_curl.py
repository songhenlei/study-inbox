"""用 curl.exe 复跑课表接口。只访问随机本机端口，数据库和教务响应均为测试数据。"""
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from check_timetable_ui import ROOT, isolated_server


def check(base):
    from server import app
    app.ROOT = Path(app.store.path).parent
    cookie = app.ROOT / 'example.json'
    cookie.write_text('[]', encoding='utf-8')
    os.environ['STUDY_INBOX_COOKIES'] = str(cookie)
    run = subprocess.run

    def fake_jw(cmd, **kwargs):
        assert cmd[-2] == '--out'
        row = dict(name='Math', day=3, start=3, end=4, weeks='1-2', credit='3.0', kch='01001')
        Path(cmd[-1]).write_text(json.dumps({'timetable': [row]}), encoding='utf-8')
        return subprocess.CompletedProcess(cmd, 0)

    def curl(method, path, body=None, expected=200):
        args = ['curl.exe', '--noproxy', '*', '-sS', '-X', method, base + path]
        data = json.dumps(body, separators=(',', ':')) if body is not None else ''
        if data:
            args.extend(['--json', '@-'])
        print((f"'{data}' | " if data else '') + ' '.join(f"'{a}'" if a in ('*', '@-') else a for a in args))
        result = run([*args, '-w', r'\n%{http_code}'], input=data.encode(),
                     capture_output=True, check=True, timeout=10)
        response, code = result.stdout.decode().rsplit('\n', 1)
        print(code, response)
        assert int(code) == expected
        return json.loads(response)

    tt = '/api/timetable'
    with patch.object(subprocess, 'run', fake_jw):
        manual = curl('POST', tt, dict(name='Lab', day=1, start=1, end=2, weeks='1-2',
                                       credit='2.5', kch='00123'), 201)
        assert manual['source'] == 'manual'
        assert curl('GET', tt) == [dict(manual, week_numbers=[1, 2])]
        item = f"{tt}/{manual['id']}"
        changed = curl('PATCH', item, {'room': 'A205'})
        assert changed['room'] == 'A205'
        for name in ('Old', 'Art'):
            curl('POST', tt + '/import', [dict(name=name, day=2, start=2, weeks='2')])
            curl('POST', '/api/sync/jw')
        rows = curl('GET', tt)
        assert rows[0] == dict(changed, week_numbers=[1, 2])
        assert [r['source'] for r in rows] == ['manual', 'import', 'jw']
        assert rows[1]['name'] == 'Art' and rows[2]['credit'] == '3.0'
        curl('DELETE', item)
        curl('DELETE', item, expected=404)
        curl('DELETE', f"{tt}/{rows[2]['id']}")
        curl('POST', '/api/sync/jw')
        assert curl('GET', tt) == [rows[1]]
        curl('DELETE', tt)
        curl('POST', '/api/sync/jw')
        assert [r['source'] for r in curl('GET', tt)] == ['jw']


if __name__ == '__main__':
    tmp = ROOT / '.cache' / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    with isolated_server(tmp) as url:
        check(url)
