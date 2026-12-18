import importlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from adapters import login, registry


@pytest.mark.parametrize("entry", ["script", "module"])
def test_clean_entry_imports_campus_network(tmp_path, entry):
    root = Path(login.__file__).resolve().parents[1]
    load = (
        f"runpy.run_path({str(root / 'adapters/login.py')!r})"
        if entry == "script" else
        f"sys.path.insert(0, {str(root)!r}); runpy.run_module('adapters.login')"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c",
         f"import runpy, sys; {load}; from adapters.zstu_net import playwright_host_rules"],
        cwd=tmp_path, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


@pytest.mark.parametrize(("cookies", "ready"), [
    ([], False),
    ([{"name": "YBUID", "value": "fixture", "domain": ".yiban.cn"}], False),
    ([{"name": "yiban_user_token", "value": "", "domain": ".yiban.cn"}], False),
    ([{"name": "yiban_user_token", "value": "fixture", "domain": ".yiban.cn", "expires": 1}], False),
    ([{"name": "yiban_user_token", "value": "fixture", "domain": ".yiban.cn"}], True),
    ([{"name": "sessionid", "value": "fixture", "domain": ".yooc.me"}], True),
])
def test_yiban_login_page_requires_session(tmp_path, monkeypatch, cookies, ready):
    assert login._session_ready("yiban", "https://www.yiban.cn/login/?next=home#qr", cookies) is ready
    monkeypatch.setattr(registry, "ROOT", tmp_path)
    path = tmp_path / registry.ADAPTERS["yiban"]["cookies"]
    path.parent.mkdir()
    path.write_text(json.dumps(cookies), encoding="utf-8")
    row = next(item for item in registry.describe() if item["platform"] == "yiban")
    assert row["logged_in"] is ready


@pytest.mark.parametrize("early_exit", [True, False])
def test_login_endpoint_reports_child_result(tmp_path, monkeypatch, early_exit):
    server = importlib.import_module("server.app")
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setattr(server, "_login_processes", {})
    monkeypatch.setattr(server, "DEMO_MODE", False)
    script = tmp_path / "adapters" / "login.py"
    script.parent.mkdir()
    script.write_text(
        "raise SystemExit(7)" if early_exit else
        "from pathlib import Path\nimport time\n"
        "while not Path('cancel').exists(): time.sleep(.05)\nraise SystemExit(2)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", "")
    with TestClient(server.app, base_url="http://127.0.0.1:18944", client=("127.0.0.1", 12345)) as client:
        try:
            response = client.post("/api/login/jw")
            if early_exit:
                assert response.status_code == 502
                assert "7" in response.json()["detail"]
                return
            assert response.status_code == 200
            assert response.json()["started"] is True
            url = f'/api/login/jw/status?attempt={response.json()["attempt"]}'
            assert client.get(url).json() == {"state": "waiting"}
            (tmp_path / "cancel").touch()
            assert server._login_processes["jw"].wait(timeout=5) == 2
            result = client.get(url).json()
            assert result["state"] == "failed"
            assert "窗口已关闭" in result["detail"]
        finally:
            process = server._login_processes.get("jw")
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
