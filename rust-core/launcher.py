"""Run the existing FastAPI app as a child, or start a standalone Windows mode."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HOST = "127.0.0.1"
DEMO_PORT = 8791


def worker(port: int) -> int:
    import uvicorn

    # The gateway has already checked for an existing listener. Avoid the
    # standalone launcher's second port check and never inherit LAN/demo mode.
    os.environ.pop("STUDY_INBOX_LAN", None)
    os.environ.pop("STUDY_INBOX_DEMO", None)
    server = uvicorn.Server(uvicorn.Config(
        "server.app:app", host=HOST, port=port, proxy_headers=False,
        headers=[("X-Study-Inbox-Worker", "1")], access_log=False,
        timeout_graceful_shutdown=1,
    ))

    def watch_gateway():
        # The write end belongs exclusively to Rust. A crash, stop.cmd or
        # closing the gateway releases it even before our socket is bound.
        try:
            os.read(0, 1)
        finally:
            server.should_exit = True

    threading.Thread(target=watch_gateway, daemon=True).start()
    server.run()
    return 0 if server.started else 1


def open_when_ready(port: int, demo: bool):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        conn = http.client.HTTPConnection(HOST, port, timeout=0.15)
        try:
            conn.request("GET", "/api/health")
            res = conn.getresponse()
            if (res.status == 200 and json.loads(res.read(1024)) == {"ok": True}
                    and (res.getheader("X-Study-Inbox-Demo") == "1") == demo):
                url = f"http://{HOST}:{port}/web/"
                try:
                    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
                    subprocess.Popen([str(explorer), url], close_fds=True)
                except (KeyError, OSError):
                    print(f"Open {url}", flush=True)
            return
        except (OSError, ValueError, http.client.HTTPException):
            time.sleep(0.04)
        finally:
            conn.close()


def standalone(port: int, *, demo: bool, lan: bool, open_browser: bool) -> int:
    from server.launch import serve

    if open_browser:
        opener = threading.Thread(target=open_when_ready, args=(port, demo), daemon=True)
        opener.start()
    result = serve(port, open_browser=False, lan=lan)
    if open_browser:
        opener.join(timeout=1)  # A second launch returns immediately.
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--worker", action="store_true")
    modes.add_argument("--worker-pipe", action="store_true")
    modes.add_argument("--demo", action="store_true")
    modes.add_argument("--lan", action="store_true")
    parser.add_argument("--port", type=int)
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()
    if args.worker_pipe:
        line = sys.stdin.readline().strip()
        if not line:  # Duplicate launch: the existing gateway owns this port.
            return 0
        return worker(int(line))
    if args.worker:
        return worker(args.port or 8790)
    if args.demo:
        from server.demo import Store, seed_demo

        # The legacy standalone demo uses 8790. Never direct the demo shortcut
        # to a worker that may already have the user's real database open.
        with tempfile.TemporaryDirectory(prefix="study-inbox-demo-") as tmp:
            db = Path(tmp) / "demo.sqlite3"
            seed_demo(Store(db))
            os.environ["STUDY_INBOX_DB"] = str(db)
            os.environ["STUDY_INBOX_DEMO"] = "1"
            os.environ.pop("STUDY_INBOX_LAN", None)
            return standalone(args.port or DEMO_PORT, demo=True, lan=False, open_browser=args.open_browser)
    return standalone(args.port or 8789, demo=False, lan=args.lan, open_browser=args.open_browser)


if __name__ == "__main__":
    raise SystemExit(main())
