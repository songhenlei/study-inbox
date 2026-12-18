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


def test_launch_parse_args_and_lan_binding(tmp_path, monkeypatch, capsys):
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
    monkeypatch.delenv("STUDY_INBOX_LAN_TOKEN", raising=False)
    monkeypatch.delenv("STUDY_INBOX_AGENT_TOKEN", raising=False)
    monkeypatch.setattr(launch, "PROJECT_ROOT", tmp_path)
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
    lan_token = (tmp_path / ".cache" / "lan-token").read_text(encoding="utf-8").strip()
    agent_token = (tmp_path / ".cache" / "agent-token").read_text(encoding="utf-8").strip()
    assert len(lan_token) >= 24
    assert len(agent_token) >= 32
    assert lan_token != agent_token
    out = capsys.readouterr().out
    assert f"http://192.168.1.42:8789/web/?pair={lan_token}" in out
    assert f"http://100.64.0.9:8789/web/?pair={lan_token}" in out
    assert agent_token in out
    assert "安全提示" in out


def test_launch_env_var_enables_lan(tmp_path, monkeypatch):
    captured = {}

    def fake_run(server):
        captured["host"] = server.config.host
        server.started = True

    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setenv("STUDY_INBOX_LAN_TOKEN", "env-lan-token")
    monkeypatch.setenv("STUDY_INBOX_AGENT_TOKEN", "env-agent-token")
    monkeypatch.setattr(launch, "PROJECT_ROOT", tmp_path)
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

    # 匿名读同样被拒（401），带 token 后可读可删
    with TestClient(module.app, base_url="http://192.168.1.8:8789", client=phone) as remote:
        assert remote.get("/api/tasks", headers=host).status_code == 401
        task_id = remote.get("/api/tasks", headers={**host, "X-Study-Inbox-Agent-Token": token}).json()[0]["id"]
        assert remote.delete(f"/api/tasks/{task_id}", headers=host).status_code == 401
        assert remote.delete(
            f"/api/tasks/{task_id}",
            headers={**host, "Authorization": f"Bearer {token}"},
        ).status_code == 200


def test_lan_unpaired_browser_rejected_even_with_same_origin_and_pairing_gate_works(app_client, tmp_path, monkeypatch):
    """安全回归（GB #3）：未配对 LAN 浏览器即使伪造同源 Origin 也不能读写；配对 Cookie 后可读写且受 Origin 保护。"""
    module, local_client = app_client
    lan_token = "lan-pair-code-xyz"
    agent_token = "agent-secret-token-abc"
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setenv("STUDY_INBOX_LAN_TOKEN", lan_token)
    monkeypatch.setenv("STUDY_INBOX_AGENT_TOKEN", agent_token)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DEMO_MODE", False)

    # 先在回环写入合成数据（含成绩、课表、任务），验证未配对远端零泄露
    assert local_client.post("/api/tasks", json=MANUAL).status_code == 201
    module.store.replace_scores("jw", [{"course": "高等数学", "score": "95"}])
    module.store.add_timetable_entry({"day": 1, "start": 1, "end": 2, "name": "高等数学", "weeks": "1-16周"})

    lan_origin = "http://192.168.1.8:8789"
    same_origin_headers = {"Host": "192.168.1.8:8789", "Origin": lan_origin, "Sec-Fetch-Site": "same-origin"}

    with TestClient(module.app, base_url=lan_origin, client=("192.168.1.9", 50000)) as remote:
        # 1) /api/health 与静态资源公开，但业务 GET / POST 全部 401
        assert remote.get("/api/health").status_code == 200
        assert remote.get("/web/style.css").status_code == 200
        for ro_path in (
            "/api/tasks", "/api/grades", "/api/schedule", "/api/timetable",
            "/api/events?once=1", "/api/export/ics", "/api/revision",
            "/api/agent/v2/grades", "/api/agent/v2/state", "/api/agent/pairing",
        ):
            r = remote.get(ro_path)
            assert r.status_code == 401, (ro_path, r.status_code)
            assert "高等数学" not in r.text
            assert lan_token not in r.text
            assert agent_token not in r.text

        # 未配对即使带合法同源 Origin 也不能写（修掉 Origin 绕过）
        unpaired_write = remote.post("/api/tasks", json=MANUAL, headers=same_origin_headers)
        assert unpaired_write.status_code == 401

        # 未配对访问 /web/ 返回最小配对页（401、不含业务数据与 app.js）
        gate = remote.get("/web/")
        assert gate.status_code == 401
        assert 'action="/web/pair"' in gate.text
        assert "app.js" not in gate.text
        assert "高等数学" not in gate.text

        # 错误配对链接 -> 401 且不设 cookie
        bad_pair = remote.get("/web/?pair=wrong-code", follow_redirects=False)
        assert bad_pair.status_code == 401
        assert "coursesail_lan_pair" not in (bad_pair.headers.get("set-cookie") or "")

        # 2) 正确配对链接 -> 302 到 /web/ 并下发 HttpOnly; SameSite=Lax cookie
        ok_pair = remote.get(f"/web/?pair={lan_token}", follow_redirects=False)
        assert ok_pair.status_code == 302
        assert ok_pair.headers["location"] == "/web/"
        set_cookie = ok_pair.headers.get("set-cookie", "")
        assert "coursesail_lan_pair=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        assert lan_token not in set_cookie

        # 配对后可访问 /web/ 与业务读写接口
        web_ok = remote.get("/web/")
        assert web_ok.status_code == 200
        assert "app.js?v=" in web_ok.text
        tasks_resp = remote.get("/api/tasks")
        assert tasks_resp.status_code == 200
        assert tasks_resp.headers.get("X-Study-Inbox-Assistant") == "0"
        assert remote.get("/api/grades").json()[0]["course"] == "高等数学"
        assert remote.get("/api/events?once=1").status_code == 200
        assert remote.get("/api/export/ics").status_code == 200

        # 同源 + 已配对可写
        created = remote.post("/api/tasks", json=dict(MANUAL, title="配对后作业"), headers=same_origin_headers)
        assert created.status_code == 201

        # 已配对但外部 Origin 或跨站 Sec-Fetch-Site 仍被 403 拦截
        evil_write = remote.post("/api/tasks", json=MANUAL, headers={"Origin": "https://evil.example"})
        assert evil_write.status_code == 403
        cross_site = remote.post("/api/tasks", json=MANUAL, headers={"Sec-Fetch-Site": "cross-site"})
        assert cross_site.status_code == 403

        # 电脑本机敏感操作（开窗 / 登录 / 查看配对令牌）即使已配对也 403 禁止远端调用
        assert remote.post("/api/open", json={"platform": "jw", "url": "https://jwglxt.zstu.edu.cn/"}, headers=same_origin_headers).status_code == 403
        assert remote.post("/api/login/jw", headers=same_origin_headers).status_code == 403
        assert remote.get("/api/agent/pairing").status_code == 403

        # 原生设备/外部 Agent 接口仍要求 Agent Token（仅靠浏览器 LAN Cookie 返回 401）
        assert remote.get("/api/device/overview").status_code == 401
        assert remote.post("/api/agent/v2/apply", json={"dry_run": True, "operations": [{"op": "task.add", "entry": {"title": "x", "type": "homework"}}]}, headers=same_origin_headers).status_code == 401

        # 带 HTTPS 反代头时配对 Cookie 带 Secure 标志
        https_pair = remote.get(
            f"/web/?pair={lan_token}",
            headers={"X-Forwarded-Proto": "https"},
            follow_redirects=False,
        )
        assert https_pair.status_code == 302
        assert "secure" in https_pair.headers.get("set-cookie", "").lower()


def test_lan_manual_pair_form_and_proxy_read_protection(app_client, tmp_path, monkeypatch):
    """手动输入访问码表单（POST /web/pair）以及反代头对读接口的保护。"""
    module, local_client = app_client
    lan_token = "manual-lan-code-999"
    agent_token = "manual-agent-token-888"
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setenv("STUDY_INBOX_LAN_TOKEN", lan_token)
    monkeypatch.setenv("STUDY_INBOX_AGENT_TOKEN", agent_token)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DEMO_MODE", False)

    lan_origin = "http://192.168.1.8:8789"
    with TestClient(module.app, base_url=lan_origin, client=("192.168.1.9", 50000)) as remote:
        # 外部 Origin 提交配对表单被拒
        assert remote.post("/web/pair", data={"code": lan_token}, headers={"Origin": "https://evil.example"}).status_code == 403
        # 错误访问码 -> 401
        bad = remote.post("/web/pair", content="code=wrong", headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": lan_origin})
        assert bad.status_code == 401
        assert "访问码不正确" in bad.text
        # 正确访问码 -> 302 + cookie -> 业务可读
        ok = remote.post(
            "/web/pair",
            content=f"code={lan_token}",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": lan_origin},
            follow_redirects=False,
        )
        assert ok.status_code == 302
        assert ok.headers["location"] == "/web/"
        assert remote.get("/api/tasks").status_code == 200

    # 即使 peer 为回环 127.0.0.1，只要带非回环反代头，GET/POST 都必须鉴权
    for proxy_headers in (
        {"X-Forwarded-For": "192.168.1.9"},
        {"Forwarded": "for=192.168.1.9"},
        {"X-Forwarded-Host": "192.168.1.8:8789"},
    ):
        assert local_client.get("/api/tasks", headers=proxy_headers).status_code == 401
        assert local_client.get("/api/tasks", headers={**proxy_headers, "X-Study-Inbox-Agent-Token": agent_token}).status_code == 200

    # 原生 Android WebView 携带 Agent Token 访问 /web/ 直接放行
    with TestClient(module.app, base_url=lan_origin, client=("192.168.1.9", 50000)) as webview:
        assert webview.get("/web/", headers={"X-Study-Inbox-Agent-Token": "bad"}).status_code == 403
        ok_doc = webview.get("/web/", headers={"X-Study-Inbox-Agent-Token": agent_token})
        assert ok_doc.status_code == 200
        assert "app.js?v=" in ok_doc.text


def test_pairing_endpoint_loopback_only_auto_generates_token_and_assistant_501(app_client, tmp_path, monkeypatch):
    """回环 /api/agent/pairing 自动生成令牌并仅限本机；纯 Python /api/assistant/* 返回 501。"""
    module, local_client = app_client
    monkeypatch.delenv("STUDY_INBOX_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("STUDY_INBOX_LAN_TOKEN", raising=False)
    monkeypatch.setenv("STUDY_INBOX_LAN", "1")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DEMO_MODE", False)
    monkeypatch.setattr(launch, "detect_lan_ipv4s", lambda: ["192.168.1.42"])

    agent_file = tmp_path / ".cache" / "agent-token"
    lan_file = tmp_path / ".cache" / "lan-token"
    assert not agent_file.exists()
    assert not lan_file.exists()

    # 1) 首次非回环无 token 请求 -> 401 但自动生成 agent-token 文件且不泄露
    with TestClient(module.app, base_url="http://192.168.1.8:8789", client=("192.168.1.9", 50000)) as remote:
        r_first = remote.get("/api/device/overview")
        assert r_first.status_code == 401
        assert agent_file.is_file()
        generated = agent_file.read_text(encoding="utf-8").strip()
        assert len(generated) >= 32
        assert generated not in r_first.text
        # 带上刚生成的 token 访问 /api/agent/pairing 依然 403（仅限本机回环）
        assert remote.get("/api/agent/pairing", headers={"X-Study-Inbox-Agent-Token": generated}).status_code == 403

    # 2) 本机回环调用 /api/agent/pairing 返回 agent_token、lan_token 和配对链接
    pair_res = local_client.get("/api/agent/pairing")
    assert pair_res.status_code == 200
    assert pair_res.headers.get("cache-control") == "no-store"
    body = pair_res.json()
    assert body["agent_token"] == generated
    assert body["agent_token_source"] == "file"
    assert body["lan_mode"] is True
    assert body["lan_token"] == lan_file.read_text(encoding="utf-8").strip()
    assert body["lan_pair_urls"] == [f"http://192.168.1.42:8789/web/?pair={body['lan_token']}"]

    # 3) 纯 Python 服务的 /api/assistant/* 返回 501 assistant_unavailable
    for method, path in (
        ("GET", "/api/assistant/config"),
        ("GET", "/api/assistant/sessions"),
        ("POST", "/api/assistant/sessions"),
        ("POST", "/api/assistant/chat"),
    ):
        resp = local_client.request(method, path, json={} if method == "POST" else None)
        assert resp.status_code == 501, (method, path, resp.status_code)
        detail = resp.json()["detail"]
        assert detail["code"] == "assistant_unavailable"
        assert "桌面网关" in detail["message"]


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
