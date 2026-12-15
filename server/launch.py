"""Run the page and API in one foreground loopback server."""

import argparse
import sys
import webbrowser
from threading import Thread

import uvicorn


HOST = "127.0.0.1"


class LocalServer(uvicorn.Server):
    def __init__(self, config, *, url, open_browser=False):
        super().__init__(config)
        self.url = url
        self.open_browser = open_browser

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started and self.open_browser:
            Thread(target=self.open_page, daemon=True).start()

    def open_page(self):
        try:
            if webbrowser.open(self.url):
                return
        except (OSError, webbrowser.Error):
            pass
        print(f"Open {self.url} in your browser.", file=sys.stderr, flush=True)


def serve(port, *, open_browser=False):
    url = f"http://{HOST}:{port}/web/"
    print(f"Study Inbox: {url} (Ctrl+C to stop)", flush=True)
    config = uvicorn.Config("server.app:app", host=HOST, port=port, proxy_headers=False)
    server = LocalServer(config, url=url, open_browser=open_browser)
    try:
        server.run()
    except KeyboardInterrupt:
        return 0
    return 0 if server.started else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--demo", action="store_true", help="temporary synthetic data only")
    args = parser.parse_args()
    if args.demo:
        from server.demo import main as demo_main
        return demo_main(open_browser=args.open_browser)
    return serve(8789, open_browser=args.open_browser)


if __name__ == "__main__":
    raise SystemExit(main())
