import asyncio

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
    assert launch.serve(8789, open_browser=True) == 0


@pytest.mark.parametrize("started, enabled, opens", [
    (True, True, 1), (False, True, 0), (True, False, 0),
])
def test_page_does_not_open_until_server_is_listening(monkeypatch, started, enabled, opens):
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
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: urls.append(url) or True)
    server = launch.LocalServer(
        uvicorn.Config("server.app:app"), url="http://127.0.0.1:8789/web/", open_browser=enabled
    )
    asyncio.run(server.startup())
    assert urls == [server.url] * opens
