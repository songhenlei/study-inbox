"""浙江理工大学（*.zstu.edu.cn）免 VPN 公网直连解析模块。

背景：
- 本机开启 aTrust 零信任 VPN 时，系统 DNS 会将部分 `*.zstu.edu.cn` 域名解析为 `10.x` 内网 IP，
  导致未走 VPN 隧道的 Python requests / 普通客户端直连超时。
- 这些校园站点本身暴露在公网 IP（`115.236.14.x`），通过公共 DoH（阿里云 DNS）可拿到真实公网 A 记录，
  并在连接层固定公网 IP（保留原域名 Host / TLS SNI 与证书校验），即可不依赖 VPN/代理直接只读访问。

用法：
- 模块 API：
  - `resolve_public(host)`：查 alidns DoH 并过滤内网/保留 IP
  - `playwright_host_rules()`：生成 Chromium `--host-resolver-rules=MAP ...` 启动参数
  - `make_session()` / `requests_get(url)`：requests 直连（连接层固定公网 IP，保留 Host + SNI）
  - `hosts_block()`：生成可写入系统 hosts 的文本片段
- CLI 自检：
  - `python adapters/zstu_net.py --check`
"""
from __future__ import annotations

import argparse
import html
import ipaddress
import re
import socket
import sys
from typing import Iterable, Mapping
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError
from urllib3.util import connection as urllib3_connection

ALIDNS_DOH_URL = "https://dns.alidns.com/resolve"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/141.0 Safari/537.36"

# 已实测确认的公网 IPv4（DoH 失败时回退）
ZSTU_HOSTS: dict[str, str] = {
    "www.zstu.edu.cn": "115.236.14.218",
    "jwc.zstu.edu.cn": "115.236.14.218",
    "s.zstu.edu.cn": "115.236.14.218",
    "jwglxt.zstu.edu.cn": "115.236.14.218",
    "sso.zstu.edu.cn": "115.236.14.218",
    "tygl.zstu.edu.cn": "115.236.14.204",
    "webvpn.zstu.edu.cn": "115.236.14.171",
    "sslvpn.zstu.edu.cn": "115.236.14.200",
    "jxgl.zstu.edu.cn": "115.236.14.200",
}

# 默认自检的 6 个核心站（scheme + host + path）
CHECK_TARGETS: list[tuple[str, str]] = [
    ("www.zstu.edu.cn", "https://www.zstu.edu.cn/"),
    ("jwc.zstu.edu.cn", "https://jwc.zstu.edu.cn/"),
    ("s.zstu.edu.cn", "https://s.zstu.edu.cn/"),
    ("jwglxt.zstu.edu.cn", "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/login_slogin.html"),
    ("sso.zstu.edu.cn", "https://sso.zstu.edu.cn/"),
    ("tygl.zstu.edu.cn", "http://tygl.zstu.edu.cn/"),
]

EXTRA_CHECK_TARGETS: list[tuple[str, str]] = [
    ("webvpn.zstu.edu.cn", "https://webvpn.zstu.edu.cn/"),
    ("sslvpn.zstu.edu.cn", "https://sslvpn.zstu.edu.cn/"),
    ("jxgl.zstu.edu.cn", "https://jxgl.zstu.edu.cn/"),
]

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def is_public_ipv4(value: str) -> bool:
    """仅接受合法公网 IPv4，拒绝 10./172.16-31./192.168./127./169.254. 等非公网地址。"""
    if not isinstance(value, str):
        return False
    text = value.strip()
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    return bool(addr.is_global)


def _normalize_host(host: str) -> str:
    return host.strip().lower().rstrip(".")


def _make_direct_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # 忽略 HTTP(S)_PROXY/ALL_PROXY，不走 Clash/代理
    return session


def resolve_public(
    host: str,
    *,
    session: requests.Session | None = None,
    timeout: float = 5.0,
    retries: int = 2,
    fallback: bool = True,
    doh_url: str = ALIDNS_DOH_URL,
) -> str | None:
    """通过阿里云 DoH 解析 host 的公网 IPv4。

    - 仅接受通过 `is_public_ipv4` 校验的 A 记录（type == 1）。
    - 若 DoH 全部重试失败或无有效公网 IP：
      - `fallback=True` 时回退内置表 `ZSTU_HOSTS`（仅当该表项也是公网 IPv4）；
      - `fallback=False` 时返回 `None`。
    """
    norm = _normalize_host(host)
    if not norm:
        return None

    own_session = session is None
    sess = _make_direct_session() if own_session else session
    attempts = max(1, int(retries) + 1)

    try:
        for _ in range(attempts):
            try:
                resp = sess.get(
                    doh_url,
                    params={"name": norm, "type": "A"},
                    headers={"Accept": "application/dns-json", "User-Agent": UA},
                    timeout=timeout,
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
            except (requests.RequestException, ValueError):
                continue

            if not isinstance(payload, dict) or payload.get("Status") != 0:
                continue
            answers = payload.get("Answer")
            if not isinstance(answers, list):
                continue
            for item in answers:
                if not isinstance(item, dict):
                    continue
                if item.get("type") not in (1, "A"):
                    continue
                candidate = str(item.get("data", "")).strip()
                if is_public_ipv4(candidate):
                    return candidate
            # DoH 明确返回了 200 + Status 0，但没有公网 A 记录，不再无意义重试
            break
    finally:
        if own_session:
            sess.close()

    if fallback:
        cached = ZSTU_HOSTS.get(norm)
        if cached and is_public_ipv4(cached):
            return cached
    return None


def resolve_hosts(
    hosts: Iterable[str] | None = None,
    *,
    refresh: bool = False,
    session: requests.Session | None = None,
    timeout: float = 5.0,
    retries: int = 2,
    doh_url: str = ALIDNS_DOH_URL,
) -> dict[str, str]:
    """获取 host -> 公网 IP 映射。默认使用内置表，refresh=True 时走 DoH 动态刷新并回退内置表。"""
    target_hosts = [_normalize_host(h) for h in (ZSTU_HOSTS.keys() if hosts is None else hosts)]
    result: dict[str, str] = {}
    own_session = refresh and session is None
    sess = _make_direct_session() if own_session else session
    try:
        for host in target_hosts:
            if not host:
                continue
            if refresh or host not in ZSTU_HOSTS:
                ip = resolve_public(
                    host,
                    session=sess,
                    timeout=timeout,
                    retries=retries,
                    fallback=True,
                    doh_url=doh_url,
                )
            else:
                ip = ZSTU_HOSTS[host]
            if ip and is_public_ipv4(ip):
                result[host] = ip
    finally:
        if own_session and sess is not None:
            sess.close()
    return result


def playwright_host_rules(
    hosts: Iterable[str] | None = None,
    *,
    mapping: Mapping[str, str] | None = None,
    refresh: bool = False,
    session: requests.Session | None = None,
) -> str:
    """生成 Chromium 启动参数：`--host-resolver-rules=MAP <host> <ip>, ...`。"""
    resolved = (
        {_normalize_host(k): v.strip() for k, v in mapping.items() if is_public_ipv4(v)}
        if mapping is not None
        else resolve_hosts(hosts, refresh=refresh, session=session)
    )
    if not resolved:
        raise ValueError("No valid public IPv4 host mappings available")
    rules = ", ".join(f"MAP {host} {ip}" for host, ip in resolved.items())
    return f"--host-resolver-rules={rules}"


def hosts_block(
    hosts: Iterable[str] | None = None,
    *,
    mapping: Mapping[str, str] | None = None,
    refresh: bool = False,
    session: requests.Session | None = None,
) -> str:
    """生成可写入系统 hosts 文件的 `IP host` 文本块。"""
    resolved = (
        {_normalize_host(k): v.strip() for k, v in mapping.items() if is_public_ipv4(v)}
        if mapping is not None
        else resolve_hosts(hosts, refresh=refresh, session=session)
    )
    lines = ["# Study Inbox - ZSTU public IPs (direct, bypass VPN split-DNS)"]
    for host, ip in resolved.items():
        lines.append(f"{ip:<16} {host}")
    lines.append("# End ZSTU public IPs")
    return "\n".join(lines) + "\n"


def _make_pinned_pool_classes(host_map: dict[str, str]):
    """构造绑定固定 IP 表的 urllib3 Connection/Pool 子类。

    TCP 连接目标改用公网 IP，但 `self.host` 保持原始域名，因此：
    - HTTP 请求自动带正确的 `Host:` 头；
    - HTTPS 握手自动带正确的 TLS SNI (`server_hostname=self.host`)；
    - 证书主机名校验 (`verify=True`) 完整生效。
    """

    def _connect_pinned(conn) -> socket.socket:
        target = host_map.get(_normalize_host(conn.host), conn._dns_host)
        try:
            sock = urllib3_connection.create_connection(
                (target, conn.port),
                conn.timeout,
                source_address=conn.source_address,
                socket_options=conn.socket_options,
            )
        except socket.gaierror as e:
            raise NameResolutionError(conn.host, conn, e) from e
        except socket.timeout as e:
            raise ConnectTimeoutError(
                conn,
                f"Connection to {conn.host} ({target}) timed out. (connect timeout={conn.timeout})",
            ) from e
        except OSError as e:
            raise NewConnectionError(
                conn,
                f"Failed to establish a new connection to {conn.host} ({target}): {e}",
            ) from e
        return sock

    class PinnedHTTPConnection(HTTPConnection):
        def _new_conn(self) -> socket.socket:
            return _connect_pinned(self)

    class PinnedHTTPSConnection(HTTPSConnection):
        def _new_conn(self) -> socket.socket:
            return _connect_pinned(self)

    class PinnedHTTPConnectionPool(HTTPConnectionPool):
        ConnectionCls = PinnedHTTPConnection

    class PinnedHTTPSConnectionPool(HTTPSConnectionPool):
        ConnectionCls = PinnedHTTPSConnection

    return {"http": PinnedHTTPConnectionPool, "https": PinnedHTTPSConnectionPool}


class PinnedHostAdapter(HTTPAdapter):
    """在连接层将指定域名固定到公网 IP 的 requests HTTPAdapter（保留 Host/SNI/TLS 校验）。"""

    def __init__(self, host_map: Mapping[str, str], **kwargs):
        self.host_map = {
            _normalize_host(k): v.strip()
            for k, v in host_map.items()
            if _normalize_host(k) and is_public_ipv4(v)
        }
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
        self.poolmanager.pool_classes_by_scheme = _make_pinned_pool_classes(self.host_map)


def make_session(
    host_map: Mapping[str, str] | None = None,
    *,
    refresh: bool = False,
) -> requests.Session:
    """创建一个忽略系统代理、且对 ZSTU 域名固定公网 IP 的 requests.Session。"""
    resolved = (
        dict(host_map)
        if host_map is not None
        else resolve_hosts(refresh=refresh)
    )
    sess = _make_direct_session()
    adapter = PinnedHostAdapter(resolved)
    sess.mount("http://", adapter)
    sess.mount("https://", adapter)
    return sess


def requests_get(
    url: str,
    *,
    host_map: Mapping[str, str] | None = None,
    refresh: bool = False,
    timeout: float = 15.0,
    headers: Mapping[str, str] | None = None,
    allow_redirects: bool = True,
    verify: bool = True,
    **kwargs,
) -> requests.Response:
    """用固定公网 IP 的直连方式发起只读 GET 请求（自动保留 Host、TLS SNI 与证书校验）。"""
    parsed = urlparse(url)
    host = _normalize_host(parsed.hostname or "")
    resolved = dict(host_map) if host_map is not None else resolve_hosts(refresh=refresh)
    if host and host not in resolved:
        ip = resolve_public(host, fallback=True)
        if ip:
            resolved[host] = ip

    req_headers = {"User-Agent": UA}
    if headers:
        req_headers.update(headers)

    with make_session(resolved) as sess:
        return sess.get(
            url,
            headers=req_headers,
            timeout=timeout,
            allow_redirects=allow_redirects,
            verify=verify,
            **kwargs,
        )


def extract_title(html_text: str) -> str:
    """从 HTML 中提取 `<title>` 文本并归一化空白。"""
    m = _TITLE_RE.search(html_text or "")
    if not m:
        return ""
    raw = html.unescape(m.group(1))
    return re.sub(r"\s+", " ", raw).strip()


def _decode_response(resp: requests.Response) -> str:
    raw = resp.content or b""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "charset=" in ctype:
        enc = ctype.split("charset=", 1)[1].split(";", 1)[0].strip().strip("\"'")
        if enc:
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def check_hosts(
    targets: list[tuple[str, str]] | None = None,
    *,
    refresh: bool = False,
    timeout: float = 15.0,
) -> list[dict]:
    """对目标站点各发一次只读 GET /，收集状态码、重定向、title 和解析到的公网 IP。"""
    items = targets or CHECK_TARGETS
    host_map = resolve_hosts(refresh=refresh)
    results: list[dict] = []

    with make_session(host_map) as sess:
        for host, url in items:
            ip = host_map.get(host) or resolve_public(host, fallback=True)
            entry = {
                "host": host,
                "url": url,
                "ip": ip,
                "status": None,
                "final_url": None,
                "location": None,
                "title": "",
                "error": None,
            }
            try:
                # 先看首跳状态（保留 302 现场），若为 301/302 且无 title 再跟一次拿目标页 title 辅助判断
                r = sess.get(url, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=False)
                entry["status"] = r.status_code
                entry["final_url"] = r.url
                entry["location"] = r.headers.get("Location")
                text = _decode_response(r)
                entry["title"] = extract_title(text)
                if r.status_code in (301, 302, 303, 307, 308) and not entry["title"]:
                    try:
                        r2 = sess.get(url, headers={"User-Agent": UA}, timeout=timeout, allow_redirects=True)
                        entry["final_url"] = r2.url
                        entry["title"] = extract_title(_decode_response(r2))
                    except requests.RequestException:
                        pass
            except requests.RequestException as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            results.append(entry)

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ZSTU 校园站免 VPN 公网直连解析与自检工具")
    parser.add_argument("--check", action="store_true", help="对 6 个核心校园站发 GET / 验证公网直连")
    parser.add_argument("--all", action="store_true", help="配合 --check 额外检测 webvpn/sslvpn/jxgl")
    parser.add_argument("--refresh", action="store_true", help="通过 alidns DoH 实时刷新公网 IP")
    parser.add_argument("--playwright-rules", action="store_true", help="打印 Chromium --host-resolver-rules 参数")
    parser.add_argument("--hosts-block", action="store_true", help="打印系统 hosts 文件片段")
    args = parser.parse_args(argv)

    if args.playwright_rules:
        print(playwright_host_rules(refresh=args.refresh))
        return 0

    if args.hosts_block:
        print(hosts_block(refresh=args.refresh), end="")
        return 0

    if args.check:
        targets = list(CHECK_TARGETS) + (list(EXTRA_CHECK_TARGETS) if args.all else [])
        rows = check_hosts(targets, refresh=args.refresh)
        ok_count = 0
        for row in rows:
            status = row["status"]
            ok = status in (200, 301, 302, 303, 307, 308)
            if ok:
                ok_count += 1
            flag = "OK" if ok else "FAIL"
            extra = ""
            if row["location"]:
                extra += f" -> {row['location']}"
            if row["title"]:
                extra += f" | title={row['title']}"
            if row["error"]:
                extra += f" | err={row['error']}"
            print(f"[{flag}] {row['host']} ({row['ip']}) {status}{extra}")
        print(f"Summary: {ok_count}/{len(rows)} reachable via public IP")
        return 0 if ok_count == len(rows) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
