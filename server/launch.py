"""Run the page and API in one foreground server (loopback by default, optional LAN)."""

import argparse
import ipaddress
import os
import socket
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path
from threading import Thread

import uvicorn


PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
LAN_HOST = "0.0.0.0"
_TAILSCALE_NET = ipaddress.IPv4Network("100.64.0.0/10")


def _is_usable_lan_ipv4(addr: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return False
    return ip.is_private and ip not in _TAILSCALE_NET


def detect_lan_ipv4s() -> list[str]:
    """枚举本机可用的局域网 IPv4（首选默认出网网卡地址）。"""
    found: list[str] = []

    def add(addr: str) -> None:
        if _is_usable_lan_ipv4(addr) and addr not in found:
            found.append(addr)

    # 先通过 UDP connect（不发包）拿默认路由接口的本地地址
    for target in (("223.5.5.5", 80), ("192.0.2.1", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(target)
            add(sock.getsockname()[0])
        except OSError:
            pass
        finally:
            sock.close()

    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        for info in infos:
            add(info[4][0])
    except OSError:
        pass
    return found


def detect_tailscale_ipv4() -> str | None:
    """如果本机安装了 Tailscale 且在线，返回其 IPv4；否则返回 None。"""
    try:
        proc = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        candidate = line.strip()
        try:
            ip = ipaddress.IPv4Address(candidate)
            if not ip.is_loopback:
                return candidate
        except ValueError:
            continue
    return None


def is_lan_enabled(cli_lan: bool = False) -> bool:
    return bool(cli_lan or os.environ.get("STUDY_INBOX_LAN") == "1")


def lan_banner_lines(
    port: int,
    lan_ips: list[str],
    tailscale_ip: str | None,
    *,
    lan_token: str | None = None,
    agent_token: str | None = None,
) -> list[str]:
    suffix = f"?pair={lan_token}" if lan_token else ""
    lines = [f"CourseSail 课帆 (本机): http://{HOST}:{port}/web/ (Ctrl+C to stop)"]
    if lan_ips:
        for ip in lan_ips:
            if lan_token:
                lines.append(f"CourseSail 课帆 (局域网配对链接): http://{ip}:{port}/web/{suffix}")
            else:
                lines.append(f"CourseSail 课帆 (局域网/iPhone): http://{ip}:{port}/web/")
    else:
        lines.append(
            f"CourseSail 课帆 (局域网): 未检测到私网 IPv4，请在本机运行 ipconfig 查看后访问 http://<本机IP>:{port}/web/{suffix}"
        )
    if tailscale_ip:
        if lan_token:
            lines.append(f"CourseSail 课帆 (Tailscale 配对链接): http://{tailscale_ip}:{port}/web/{suffix}")
        else:
            lines.append(f"CourseSail 课帆 (Tailscale): http://{tailscale_ip}:{port}/web/")
    if lan_token:
        lines.append(f"局域网访问码（手动输入用）: {lan_token}")
    if agent_token:
        lines.append(f"手机 App / Agent 同步令牌: {agent_token}")
    lines.append(
        "[安全提示] 已开启局域网访问模式。非本机设备需通过配对链接/访问码或同步令牌授权后才能读取或修改本机数据，请勿将链接或令牌发给他人；用完请按 Ctrl+C 关闭。"
    )
    return lines


def _launch_browser(exe: Path, args: list[str]) -> None:
    """Start the browser like Explorer would (ShellExecute); direct CreateProcess from Python can make Chrome exit immediately."""
    if sys.platform == "win32":
        import ctypes

        result = ctypes.windll.shell32.ShellExecuteW(
            None, "open", str(exe), subprocess.list2cmdline(args), None, 1
        )
        if result <= 32:
            raise OSError(f"ShellExecuteW failed: {result}")
        return
    subprocess.Popen(
        [str(exe), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def open_in_isolated_edge(url: str) -> bool:
    """Start a dedicated Chrome/Edge app window so a user's elevated browser is never touched."""
    if sys.platform != "win32":
        return False

    candidates = (
        ("Google/Chrome/Application/chrome.exe", "ui-chrome"),
        ("Microsoft/Edge/Application/msedge.exe", "ui-edge"),
    )
    for relative, profile_name in candidates:
        for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(name)
            if not base:
                continue
            exe = Path(base) / relative
            try:
                if not exe.is_file():
                    continue
                args = [
                    f"--user-data-dir={PROJECT_ROOT / '.cache' / profile_name}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--app={url}",
                    "--window-size=1200,880",
                ]
                _launch_browser(exe, args)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            return True
    return False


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
        # 通过 ShellExecute（cmd start）以普通权限打开默认浏览器：直接 spawn explorer.exe
        # 在隐藏启动器下会报 0xC0000142，直接起 msedge 会撞上提权 Edge 实例弹窗。
        if sys.platform == "win32":
            try:
                subprocess.Popen(["cmd.exe", "/c", "start", "", self.url], close_fds=True)
                return
            except OSError:
                pass
        try:
            if webbrowser.open(self.url):
                return
        except (OSError, webbrowser.Error):
            pass
        print(f"Open {self.url} in your browser.", file=sys.stderr, flush=True)


def already_running(port: int) -> bool:
    """True only when our own server answers on the port."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=1.5) as response:
            return response.status == 200
    except (OSError, ValueError, urllib.error.URLError):
        return False


def serve(port, *, open_browser=False, lan=None):
    use_lan = is_lan_enabled(bool(lan)) if lan is not None else is_lan_enabled(False)
    url = f"http://{HOST}:{port}/web/"
    if already_running(port):
        # 双击多次时不要起第二个服务（第二个会绑端口失败或让页面空白）。
        print(f"Study Inbox 已在运行：{url}", flush=True)
        if open_browser:
            if not open_in_isolated_edge(url):
                webbrowser.open(url)
        return 0
    prev_lan_env = os.environ.get("STUDY_INBOX_LAN")
    if use_lan:
        from server.agent_api import _resolve_agent_token, resolve_lan_token

        os.environ["STUDY_INBOX_LAN"] = "1"
        bind_host = LAN_HOST
        lan_token = resolve_lan_token(PROJECT_ROOT)
        agent_token = _resolve_agent_token(PROJECT_ROOT)
        for line in lan_banner_lines(
            port,
            detect_lan_ipv4s(),
            detect_tailscale_ipv4(),
            lan_token=lan_token,
            agent_token=agent_token,
        ):
            print(line, flush=True)
    else:
        bind_host = HOST
        print(f"CourseSail 课帆: {url} (Ctrl+C to stop)", flush=True)
    config = uvicorn.Config("server.app:app", host=bind_host, port=port, proxy_headers=False)
    server = LocalServer(config, url=url, open_browser=open_browser)
    try:
        server.run()
    except KeyboardInterrupt:
        return 0
    finally:
        if use_lan and prev_lan_env is None:
            os.environ.pop("STUDY_INBOX_LAN", None)
    return 0 if server.started else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--demo", action="store_true", help="temporary synthetic data only")
    parser.add_argument("--lan", action="store_true", help="bind 0.0.0.0 for same-Wi-Fi / Tailscale phone access")
    parser.add_argument("--port", type=int, default=8789)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.demo:
        from server.demo import main as demo_main
        return demo_main(open_browser=args.open_browser)
    return serve(args.port, open_browser=args.open_browser, lan=args.lan)


if __name__ == "__main__":
    raise SystemExit(main())
