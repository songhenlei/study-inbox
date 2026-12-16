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
    monkeypatch.setattr(launch.subprocess, "Popen", lambda args, **kw: urls.append(args[-1]) or Mock())
    server = launch.LocalServer(
        uvicorn.Config("server.app:app"), url="http://127.0.0.1:8789/web/", open_browser=enabled
    )
    asyncio.run(server.startup())
    assert urls == [server.url] * opens
    default_open.assert_not_called()


@pytest.fixture
def explorer_popen(monkeypatch):
    monkeypatch.setattr(launch.sys, "platform", "win32")
    popen = Mock(return_value=None)
    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    return popen


def test_open_page_launches_via_explorer(explorer_popen, default_open):
    server = launch.LocalServer(uvicorn.Config("server.app:app"), url="http://127.0.0.1:8790/web/")
    server.open_page()

    explorer_popen.assert_called_once_with(
        ["cmd.exe", "/c", "start", "", server.url], close_fds=True
    )
    default_open.assert_not_called()


def test_open_page_falls_back_to_default_browser(explorer_popen, default_open):
    explorer_popen.side_effect = OSError("cannot start explorer")
    server = launch.LocalServer(uvicorn.Config("server.app:app"), url="http://127.0.0.1:8789/web/")
    server.open_page()

    explorer_popen.assert_called_once()
    default_open.assert_called_once_with(server.url)
