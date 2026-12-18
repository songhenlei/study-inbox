"""LAN / iPhone 访问模式（STUDY_INBOX_LAN=1）的 Host、Origin 与启动参数测试。"""

import importlib
import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from core.store import Store
from server import launch

MANUAL = {
    "source": "manual",
    "title": "LAN 测试作业",
    "course": "合成课程",
    "type": "homework",
    "status": "unknown",
    "url_kind": "none",
    "source_state": "manual",
}


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    db_path = tmp_path / "lan.db"
    monkeypatch.setenv("STUDY_INBOX_DB", str(db_path))
    monkeypatch.delenv("STUDY_INBOX_LAN", raising=False)
    module = importlib.import_module("server.app")
    monkeypatch.setattr(module, "store", Store(db_path))
    monkeypatch.setattr(module, "DEMO_MODE", False)
    with TestClient(module.app, base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50000)) as client:
        yield module, client


def test_default_mode_blocks_lan_host_and_origin(app_client):
    _, client = app_client
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health", headers={"Host": "192.168.0.100:8789"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "my-pc.tail1234.ts.net:8789"}).status_code == 400
    denied = client.post("/api/tasks", json=MANUAL, headers={"Origin": "http://192.168.0.100:8789"})
    assert denied.status_code == 403


@pytest.mark.parametrize("lan_host", [
    "127.0.0.1:8789",
    "localhost:8789",
    "192.168.0.100:8789",
    "10.12.34.56:8789",
    "172.16.0.1:8789",
    "172.31.255.254:8789",
    "100.64.10.20:8789",
    "my-laptop.tail9a1b.ts.net:8789",
])
def test_lan_mode_allows_private_and_tailscale_hosts(app_client, monkeypatch, lan_host):
    _, client = app_client
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    r = client.get("/api/health", headers={"Host": lan_host})
    assert r.status_code == 200
    assert r.json() == {"ok": True}


@pytest.mark.parametrize("bad_host", [
    "evil.example:8789",
    "8.8.8.8:8789",
    "172.32.0.1:8789",
    "172.15.255.255:8789",
    "100.128.0.1:8789",
    "evil.ts.net.attacker.com:8789",
    "192.168.0.100:99999",
    "bad host:8789",
])
def test_lan_mode_still_rejects_public_and_invalid_hosts(app_client, monkeypatch, bad_host):
    _, client = app_client
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    r = client.get("/api/health", headers={"Host": bad_host})
    assert r.status_code == 400


@pytest.mark.parametrize("lan_origin", [
    "http://192.168.0.100:8789",
    "http://10.0.0.8:8789",
    "http://172.20.10.2:8789",
    "http://100.80.1.2:8789",
    "http://my-pc.tail9a1b.ts.net:8789",
    "https://my-pc.tail9a1b.ts.net",
])
def test_lan_mode_allows_private_and_tailscale_write_origins(app_client, monkeypatch, lan_origin):
    _, client = app_client
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    r = client.post("/api/tasks", json=MANUAL, headers={"Origin": lan_origin})
    assert r.status_code == 201


@pytest.mark.parametrize("bad_origin", [
    "https://evil.example",
    "http://evil.example:8789",
    "http://8.8.8.8:8789",
    "http://192.168.0.100:9999",
    "https://192.168.0.100",
    "http://192.168.0.100:8789/extra",
    "http://[invalid",
    "http://@192.168.0.100:8789",
])
def test_lan_mode_rejects_public_and_wrong_port_write_origins(app_client, monkeypatch, bad_origin):
    _, client = app_client
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    r = client.post("/api/tasks", json=MANUAL, headers={"Origin": bad_origin})
    assert r.status_code == 403


def test_exam_start_and_end_share_beijing_clock(app_client):
    _, client = app_client
    exam = dict(MANUAL, type="exam", start_at="2026-12-15T20:00:00-05:00", due_at="2026-12-16T03:00Z")
    result = client.post("/api/tasks", json=exam)
    assert result.status_code == 201
    assert result.json()["start_at"] == "2026-12-16T09:00:00"
    assert result.json()["due_at"] == "2026-12-16T11:00:00"
    assert client.post("/api/tasks", json=dict(exam, start_at="2026-02-30T09:00")).status_code == 422
    assert client.get("/api/tasks").json() == [result.json()]


def test_launch_parse_args_and_lan_binding(monkeypatch, capsys):
    args = launch.parse_args(["--lan", "--open-browser", "--port", "8789"])
    assert args.lan is True
    assert args.open_browser is True
    assert args.port == 8789

    captured = {}

    def fake_run(server):
        captured["host"] = server.config.host
        captured["port"] = server.config.port
        captured["url"] = server.url
        captured["env_lan"] = launch.os.environ.get("STUDY_INBOX_LAN")
        server.started = True

    monkeypatch.delenv("STUDY_INBOX_LAN", raising=False)
    monkeypatch.setattr(launch.LocalServer, "run", fake_run)
    monkeypatch.setattr(launch, "already_running", lambda port: False)
    monkeypatch.setattr(launch, "detect_lan_ipv4s", lambda: ["192.168.1.42"])
    monkeypatch.setattr(launch, "detect_tailscale_ipv4", lambda: "100.64.0.9")

    assert launch.serve(8789, open_browser=False, lan=True) == 0
    assert captured == {
        "host": "0.0.0.0",
        "port": 8789,
        "url": "http://127.0.0.1:8789/web/",
        "env_lan": "1",
    }
    out = capsys.readouterr().out
    assert "http://192.168.1.42:8789/web/" in out
    assert "http://100.64.0.9:8789/web/" in out
    assert "安全提示" in out


def test_launch_env_var_enables_lan(monkeypatch):
    captured = {}

    def fake_run(server):
        captured["host"] = server.config.host
        server.started = True

    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setattr(launch.LocalServer, "run", fake_run)
    monkeypatch.setattr(launch, "already_running", lambda port: False)
    monkeypatch.setattr(launch, "detect_lan_ipv4s", lambda: ["10.0.0.12"])
    monkeypatch.setattr(launch, "detect_tailscale_ipv4", lambda: None)
    assert launch.serve(8789, open_browser=False) == 0
    assert captured["host"] == "0.0.0.0"


def test_detect_tailscale_missing_binary_returns_none(monkeypatch):
    def raise_not_found(*args, **kwargs):
        raise FileNotFoundError("tailscale not found")

    monkeypatch.setattr(launch.subprocess, "run", raise_not_found)
    assert launch.detect_tailscale_ipv4() is None


def test_frontend_is_local_hostname_detection():
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function isLocalHostname(")
    end = app_js.index("const isRemoteViewer =")
    snippet = app_js[start:end]
    script = (
        snippet
        + """
console.log(JSON.stringify({
  loopback: isLocalHostname("127.0.0.1"),
  localhost: isLocalHostname("localhost"),
  lan: isLocalHostname("192.168.1.10"),
  ts: isLocalHostname("my-pc.tail123.ts.net"),
}));
"""
    )
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout.strip())
    assert res == {"loopback": True, "localhost": True, "lan": False, "ts": False}


def test_frontend_remote_external_control_uses_real_anchor_and_local_keeps_button():
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    # 远程模式下 openExternalUrl 不再调用 window.open（防 iOS Safari 拦截）
    open_fn = app_js[app_js.index("async function openExternalUrl("):app_js.index("function renderOnlineCoursesPanel(")]
    remote_branch = open_fn[open_fn.index("if (isRemoteViewer)"):open_fn.index("try {")]
    assert "window.open(" not in remote_branch
    assert 'anchor.rel = "noopener noreferrer"' in remote_branch
    assert 'anchor.target = "_blank"' in remote_branch
    assert "复制链接" not in app_js
    assert "登录态保存在电脑上，不会带到手机" in app_js

    # 用最小 DOM mock 实测 makeExternalControl 在远程 vs 本地两种模式的输出
    fn_start = app_js.index("function makeExternalControl(")
    fn_end = app_js.index("function makeCard(")
    fn_src = app_js[fn_start:fn_end]
    script = (
        """
function element(tag, text, cls) {
  return { tag, textContent: text || "", className: cls || "", dataset: {}, listeners: {},
    addEventListener(ev, fn) { this.listeners[ev] = fn; } };
}
function httpUrl(v) {
  try { const u = new URL(v); return (u.protocol === "http:" || u.protocol === "https:") ? u.href : ""; } catch { return ""; }
}
let isRemoteViewer = true;
"""
        + fn_src
        + """
const remoteEl = makeExternalControl({ label: "去完成", url: "https://mooc1.chaoxing.com/a", platform: "chaoxing", className: "primary online-go-btn" });
isRemoteViewer = false;
const localEl = makeExternalControl({ label: "去完成", url: "https://mooc1.chaoxing.com/a", platform: "chaoxing", className: "primary online-go-btn" });
console.log(JSON.stringify({ remoteEl, localEl }));
"""
    )
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout.strip())
    assert res["remoteEl"]["tag"] == "a"
    assert res["remoteEl"]["href"] == "https://mooc1.chaoxing.com/a"
    assert res["remoteEl"]["target"] == "_blank"
    assert res["remoteEl"]["rel"] == "noopener noreferrer"
    assert "openUrl" not in res["remoteEl"]["dataset"]

    assert res["localEl"]["tag"] == "button"
    assert res["localEl"]["dataset"]["openUrl"] == "https://mooc1.chaoxing.com/a"
    assert res["localEl"]["dataset"]["openPlatform"] == "chaoxing"



def test_lan_write_without_origin_requires_agent_token(app_client, monkeypatch, tmp_path):
    """安全回归：LAN 里无 Origin 的写请求（curl/脚本/原生客户端）必须带 Agent Token。

    旧实现只在 peer 非回环且路径是 ignore/schedule 三类时才查 token，其余写接口
    （tasks/timetable/term/import/login/sync/open...）在局域网内可无 token 改数据。
    """
    module, client = app_client
    token = "lan-write-secret"
    monkeypatch.setenv("STUDY_INBOX_AGENT_TOKEN", token)
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DEMO_MODE", False)
    phone = ("192.168.1.9", 50000)
    host = {"Host": "192.168.1.8:8789"}

    manual = dict(MANUAL)
    with TestClient(module.app, base_url="http://192.168.1.8:8789", client=phone) as remote:
        for method, path, body in [
            ("POST", "/api/tasks", manual),
            ("POST", "/api/timetable", {"day": 1, "start": 1, "end": 2, "name": "LAN 课", "weeks": "1-16周"}),
            ("PUT", "/api/term", {"manual": True, "start": "2026-09-07", "weeks": 18}),
            ("POST", "/api/import/paste", {"text": "作业 明天 20:00"}),
            ("POST", "/api/delete", {"task_id": "x"}),
            ("POST", "/api/open", {"platform": "jw", "url": "https://jwglxt.zstu.edu.cn/"}),
            ("POST", "/api/login/chaoxing", None),
            ("POST", "/api/sync/chaoxing", None),
        ]:
            r = remote.request(method, path, headers=host, json=body)
            assert r.status_code == 401, (method, path, r.status_code, r.text)

        # 带正确 token 可以写
        ok = remote.post("/api/tasks", headers={**host, "X-Study-Inbox-Agent-Token": token}, json=manual)
        assert ok.status_code == 201
        # 带错误 token 被拒
        bad = remote.post("/api/tasks", headers={**host, "X-Study-Inbox-Agent-Token": "wrong"}, json=manual)
        assert bad.status_code == 403

    # 本机回环（真实浏览器/本机脚本）无 Origin 写请求仍免 token
    with TestClient(module.app, base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50000)) as local:
        r = local.post("/api/tasks", json=manual)
        assert r.status_code == 201

    # 删除类写同样要求 token
    with TestClient(module.app, base_url="http://192.168.1.8:8789", client=phone) as remote:
        task_id = remote.get("/api/tasks", headers=host).json()[0]["id"]
        assert remote.delete(f"/api/tasks/{task_id}", headers=host).status_code == 401
        assert remote.delete(
            f"/api/tasks/{task_id}",
            headers={**host, "Authorization": f"Bearer {token}"},
        ).status_code == 200


def test_lan_write_with_valid_browser_origin_still_works(app_client, monkeypatch):
    """带合法同源 Origin 的手机浏览器页面仍可写（设备同步 token 机制之外的第二条路）。"""
    module, client = app_client
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    with TestClient(module.app, base_url="http://192.168.1.8:8789", client=("192.168.1.9", 50000)) as remote:
        r = remote.post(
            "/api/tasks",
            json=MANUAL,
            headers={"Host": "192.168.1.8:8789", "Origin": "http://192.168.1.8:8789"},
        )
        assert r.status_code == 201


def test_open_for_jw_platform_is_supported(app_client, tmp_path, monkeypatch):
    """回归：教务打开（open.py）必须接受 jw；缺 cookie 时返回 409 让前端回退默认浏览器。"""
    module, client = app_client
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DEMO_MODE", False)
    jw_url = "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html"

    # 没有 cookie：明确 409，而不是 200 + 子进程秒崩
    r = client.post("/api/open", json={"platform": "jw", "url": jw_url})
    assert r.status_code == 409
    assert "登录" in r.json()["detail"]

    # open.py 的参数解析与 host 白名单必须认识 jw
    from adapters import open as open_adapter

    assert "jw" in open_adapter.COOKIES
    assert open_adapter.allowed("jw", jw_url)
    assert open_adapter.allowed("jw", "https://sso.zstu.edu.cn/sso/jasiglogin")
    assert not open_adapter.allowed("jw", "https://evil.example/")
    assert "jw" in open_adapter.COOKIES and "jw" in open_adapter.ALLOWED_HOSTS
    # argparse choices 覆盖 5 个平台（含 jw）
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=sorted(open_adapter.COOKIES))
    assert ap.parse_args(["--platform", "jw"]) is not None
    assert set(open_adapter.COOKIES) == {"chaoxing", "yiban", "mooc", "yuketang", "jw"}


@pytest.mark.parametrize(("headers", "expected"), [
    ([("Host", "localhost:8789"), ("Host", "127.0.0.1:8789")], 400),
    ([("Origin", "http://127.0.0.1:8789"), ("Origin", "null")], 403),
    ({"Origin": "null"}, 403),
    ({"Forwarded": "for=192.168.1.9"}, 401),
    ({"X-Forwarded-Host": "192.168.1.8:8789"}, 401),
    ({"X-Forwarded-For": "127.0.0.1, 192.168.1.9"}, 401),
])
def test_write_header_validation(app_client, headers, expected):
    _, client = app_client
    assert client.post("/api/tasks", json=MANUAL, headers=headers).status_code == expected
    assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("url", [
    "ftp://jwglxt.zstu.edu.cn/",
    "https://notjwglxt.zstu.edu.cn/",
    "https://[invalid",
    "https://jwglxt.zstu.edu.cn:65536/",
    "https://user@jwglxt.zstu.edu.cn/",
])
def test_open_rejects_invalid_platform_url(app_client, url):
    from adapters.open import allowed

    _, client = app_client
    assert not allowed("jw", url)
    assert client.post("/api/open", json={"platform": "jw", "url": url}).status_code == 400


def test_browser_process_errors_are_sanitized(app_client, tmp_path, monkeypatch):
    from unittest.mock import Mock

    module, client = app_client
    monkeypatch.setattr(module, "ROOT", tmp_path)
    cookie = tmp_path / module.ADAPTERS["jw"]["cookies"]
    cookie.parent.mkdir()
    cookie.write_text("[]", encoding="utf-8")
    start = Mock(return_value=Mock(wait=Mock(return_value=1)))
    monkeypatch.setattr(module.subprocess, "Popen", start)
    response = client.post("/api/open", json={"platform": "jw", "url": "https://jwglxt.zstu.edu.cn/"})
    assert response.status_code == 502
    assert start.call_args.kwargs["stderr"] == subprocess.DEVNULL

    start.side_effect = OSError("synthetic private path")
    response = client.post("/api/login/jw")
    assert response.status_code == 502
    assert "synthetic private path" not in response.text


@pytest.mark.parametrize("path", [
    "/api/agent/v1/timetable/apply", "/api/agent/v2/apply",
    "/api/agent/v2/tasks/parse", "/api/timetable/import",
])
def test_oversized_json_integer_is_invalid(app_client, path):
    import sys

    if not hasattr(sys, "get_int_max_str_digits") or not sys.get_int_max_str_digits():
        pytest.skip("Python has no active integer conversion limit")
    _, client = app_client
    payload = '{"value":' + '9' * (sys.get_int_max_str_digits() + 1) + '}'
    response = client.post(path, content=payload, headers={"Content-Type": "application/json"})
    assert response.status_code == 422


def test_legacy_ics_folds_utf8_and_filters_urls(app_client):
    _, client = app_client
    task = dict(MANUAL, title="作业" * 50, due_at="2026-12-20T12:00:00", url="file:///example")
    assert client.post("/api/tasks", json=task).status_code == 201
    calendar = client.get("/api/export/ics")
    assert calendar.status_code == 200
    assert "TZID:Asia/Shanghai" in calendar.text
    assert "URL:" not in calendar.text
    assert "SUMMARY:" + task["title"] in calendar.text.replace("\r\n ", "")
    assert all(len(line) <= 75 for line in calendar.content.split(b"\r\n"))
