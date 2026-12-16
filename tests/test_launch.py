import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest
import uvicorn

from server import launch


def test_launch_honors_one_loopback_origin(monkeypatch):
    def run(server):
        cfg = server.config
        assert (cfg.app, cfg.host, cfg.port, cfg.proxy_headers) == (
            "server.app:app", "127.0.0.1", 8789, False
        )
        assert server.url == "http://127.0.0.1:8789/web/"
        assert server.open_browser is True
        server.started = True

    monkeypatch.setattr(launch.LocalServer, "run", run)
    monkeypatch.setattr(launch, "already_running", lambda port: False)
    assert launch.serve(8789, open_browser=True) == 0


@pytest.fixture
def default_open(monkeypatch):
    browser = Mock(return_value=True)
    monkeypatch.setattr(launch.webbrowser, "open", browser)
    return browser


@pytest.mark.parametrize("started, enabled, opens", [
    (True, True, 1), (False, True, 0), (True, False, 0),
])
def test_page_does_not_open_until_server_is_listening(monkeypatch, default_open, started, enabled, opens):
    class InlineThread:
        def __init__(self, target, *, daemon):
            assert daemon
            self.target = target

        def start(self):
            self.target()

    async def startup(server, sockets=None):
        server.started = started

    urls = []
    monkeypatch.setattr(uvicorn.Server, "startup", startup)
    monkeypatch.setattr(launch, "Thread", InlineThread)
    monkeypatch.setattr(launch, "open_in_isolated_edge", lambda url: urls.append(url) or True)
    server = launch.LocalServer(
        uvicorn.Config("server.app:app"), url="http://127.0.0.1:8789/web/", open_browser=enabled
    )
    asyncio.run(server.startup())
    assert urls == [server.url] * opens
    default_open.assert_not_called()


@pytest.fixture
def edge_popen(monkeypatch, tmp_path):
    # Simulate Windows installations without launching a real browser on any host.
    monkeypatch.setattr(launch.sys, "platform", "win32")
    monkeypatch.setattr(launch.subprocess, "DETACHED_PROCESS", 0x00000008, raising=False)
    monkeypatch.setattr(launch.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / name))
    popen = Mock(return_value=None)
    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    return popen


@pytest.mark.parametrize("location", ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"])
def test_open_page_launches_isolated_edge(tmp_path, edge_popen, default_open, location):
    exe = tmp_path / location / "Microsoft/Edge/Application/msedge.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    server = launch.LocalServer(uvicorn.Config("server.app:app"), url="http://127.0.0.1:8790/web/")
    server.open_page()

    profile = Path(__file__).resolve().parents[1] / ".cache" / "ui-edge"
    edge_popen.assert_called_once_with(
        [
            str(exe), f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--new-window", server.url,
        ],
        creationflags=launch.subprocess.DETACHED_PROCESS | launch.subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
    default_open.assert_not_called()


@pytest.mark.parametrize("installed", [False, True], ids=["missing", "popen-failed"])
def test_open_page_falls_back_to_default_browser(tmp_path, edge_popen, default_open, installed):
    if installed:
        exe = tmp_path / "ProgramFiles" / "Microsoft/Edge/Application/msedge.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        edge_popen.side_effect = PermissionError("cannot start Edge")

    server = launch.LocalServer(uvicorn.Config("server.app:app"), url="http://127.0.0.1:8789/web/")
    server.open_page()

    assert edge_popen.call_count == int(installed)
    default_open.assert_called_once_with(server.url)
