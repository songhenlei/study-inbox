"""Offline unit tests for adapters.zstu_net."""
from __future__ import annotations

import pytest
import requests

from adapters import zstu_net


class _FakeResp:
    def __init__(self, status_code: int = 200, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("invalid json")
        return self._payload


class _FakeSession:
    def __init__(self, responses: list):
        self._responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self._responses.pop(0) if self._responses else _FakeResp(500, {})
        if isinstance(item, Exception):
            raise item
        return item


def test_builtin_zstu_hosts_coverage():
    required = {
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
    for host, ip in required.items():
        assert zstu_net.ZSTU_HOSTS[host] == ip
    for host, ip in zstu_net.ZSTU_HOSTS.items():
        assert zstu_net.is_public_ipv4(ip), f"{host} has non-public builtin ip {ip}"


@pytest.mark.parametrize(
    ("ip", "expected"),
    [
        ("115.236.14.218", True),
        ("115.236.14.204", True),
        ("1.1.1.1", True),
        ("10.12.4.100", False),
        ("10.0.0.1", False),
        ("172.16.0.1", False),
        ("172.31.255.254", False),
        ("192.168.1.1", False),
        ("127.0.0.1", False),
        ("169.254.1.1", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("2001:db8::1", False),
        ("not-an-ip", False),
        ("", False),
    ],
)
def test_is_public_ipv4(ip: str, expected: bool):
    assert zstu_net.is_public_ipv4(ip) is expected


def test_resolve_public_doh_parses_a_record_and_skips_cname():
    sess = _FakeSession(
        [
            _FakeResp(
                200,
                {
                    "Status": 0,
                    "Answer": [
                        {"name": "jwc.zstu.edu.cn.", "type": 5, "data": "portal.zstu.edu.cn."},
                        {"name": "portal.zstu.edu.cn.", "type": 1, "data": "115.236.14.218"},
                    ],
                },
            )
        ]
    )
    ip = zstu_net.resolve_public("JWC.ZSTU.EDU.CN.", session=sess, fallback=False)
    assert ip == "115.236.14.218"
    assert len(sess.calls) == 1
    url, kwargs = sess.calls[0]
    assert url == zstu_net.ALIDNS_DOH_URL
    assert kwargs["params"] == {"name": "jwc.zstu.edu.cn", "type": "A"}


def test_resolve_public_rejects_private_ip_from_doh():
    # Unknown host returning 10.x -> None
    sess_unknown = _FakeSession(
        [_FakeResp(200, {"Status": 0, "Answer": [{"type": 1, "data": "10.12.4.100"}]})]
    )
    assert zstu_net.resolve_public("internal.zstu.edu.cn", session=sess_unknown) is None

    # Known host returning 10.x with fallback=False -> None
    sess_no_fb = _FakeSession(
        [_FakeResp(200, {"Status": 0, "Answer": [{"type": 1, "data": "10.12.4.100"}]})]
    )
    assert zstu_net.resolve_public("jwc.zstu.edu.cn", session=sess_no_fb, fallback=False) is None

    # Known host returning 10.x with fallback=True -> builtin public IP
    sess_fb = _FakeSession(
        [_FakeResp(200, {"Status": 0, "Answer": [{"type": 1, "data": "10.12.4.100"}]})]
    )
    assert zstu_net.resolve_public("jwc.zstu.edu.cn", session=sess_fb, fallback=True) == "115.236.14.218"

    # Mixed private + public in Answer -> picks public IP
    sess_mixed = _FakeSession(
        [
            _FakeResp(
                200,
                {
                    "Status": 0,
                    "Answer": [
                        {"type": 1, "data": "10.12.4.100"},
                        {"type": 1, "data": "172.16.10.2"},
                        {"type": 1, "data": "115.236.14.204"},
                    ],
                },
            )
        ]
    )
    assert zstu_net.resolve_public("tygl.zstu.edu.cn", session=sess_mixed, fallback=False) == "115.236.14.204"


def test_resolve_public_retries_then_succeeds_or_falls_back():
    sess_retry_ok = _FakeSession(
        [
            requests.Timeout("timeout 1"),
            _FakeResp(503, {}),
            _FakeResp(200, {"Status": 0, "Answer": [{"type": 1, "data": "115.236.14.219"}]}),
        ]
    )
    assert zstu_net.resolve_public("jwc.zstu.edu.cn", session=sess_retry_ok, retries=2, fallback=True) == "115.236.14.219"
    assert len(sess_retry_ok.calls) == 3

    sess_fail_all = _FakeSession([requests.ConnectionError("offline"), _FakeResp(200, json_error=True)])
    assert zstu_net.resolve_public("tygl.zstu.edu.cn", session=sess_fail_all, retries=1, fallback=True) == "115.236.14.204"
    assert zstu_net.resolve_public("tygl.zstu.edu.cn", session=_FakeSession([requests.Timeout("x")]), retries=0, fallback=False) is None


def test_playwright_host_rules_and_hosts_block():
    rule = zstu_net.playwright_host_rules()
    assert rule.startswith("--host-resolver-rules=")
    for host, ip in zstu_net.ZSTU_HOSTS.items():
        assert f"MAP {host} {ip}" in rule

    custom = zstu_net.playwright_host_rules(
        mapping={
            "jwc.zstu.edu.cn": "115.236.14.218",
            "bad.zstu.edu.cn": "10.12.4.100",
        }
    )
    assert custom == "--host-resolver-rules=MAP jwc.zstu.edu.cn 115.236.14.218"

    with pytest.raises(ValueError):
        zstu_net.playwright_host_rules(mapping={"bad.zstu.edu.cn": "10.12.4.100"})

    block = zstu_net.hosts_block(
        mapping={
            "jwc.zstu.edu.cn": "115.236.14.218",
            "bad.zstu.edu.cn": "192.168.1.2",
        }
    )
    assert "115.236.14.218" in block
    assert "jwc.zstu.edu.cn" in block
    assert "bad.zstu.edu.cn" not in block


def test_resolve_hosts_refresh_with_mock_session():
    sess = _FakeSession(
        [
            _FakeResp(200, {"Status": 0, "Answer": [{"type": 1, "data": "115.236.14.222"}]}),
            requests.Timeout("doh timeout"),
        ]
    )
    mapping = zstu_net.resolve_hosts(
        ["jwc.zstu.edu.cn", "tygl.zstu.edu.cn"],
        refresh=True,
        session=sess,
        retries=0,
    )
    assert mapping == {
        "jwc.zstu.edu.cn": "115.236.14.222",  # refreshed from DoH
        "tygl.zstu.edu.cn": "115.236.14.204",  # fell back to builtin
    }


def test_pinned_host_adapter_and_make_session():
    sess = zstu_net.make_session(
        host_map={
            "jwc.zstu.edu.cn": "115.236.14.218",
            "bad.zstu.edu.cn": "10.12.4.100",
        }
    )
    try:
        assert sess.trust_env is False
        adapter = sess.get_adapter("https://jwc.zstu.edu.cn/")
        assert isinstance(adapter, zstu_net.PinnedHostAdapter)
        assert adapter.host_map == {"jwc.zstu.edu.cn": "115.236.14.218"}
        pools = adapter.poolmanager.pool_classes_by_scheme
        assert pools["https"].ConnectionCls.__name__ == "PinnedHTTPSConnection"
        assert pools["http"].ConnectionCls.__name__ == "PinnedHTTPConnection"
    finally:
        sess.close()


def test_extract_title_and_cli_outputs(monkeypatch, capsys):
    assert zstu_net.extract_title("<html><head><TITLE> 学生公告 &amp; 教务处\n </TITLE></head></html>") == "学生公告 & 教务处"
    assert zstu_net.extract_title("<html><body>no title</body></html>") == ""

    rc = zstu_net.main(["--playwright-rules"])
    assert rc == 0
    assert "--host-resolver-rules=MAP www.zstu.edu.cn 115.236.14.218" in capsys.readouterr().out

    rc = zstu_net.main(["--hosts-block"])
    assert rc == 0
    assert "115.236.14.204" in capsys.readouterr().out

    monkeypatch.setattr(
        zstu_net,
        "check_hosts",
        lambda targets, refresh=False: [
            {
                "host": "jwc.zstu.edu.cn",
                "url": "https://jwc.zstu.edu.cn/",
                "ip": "115.236.14.218",
                "status": 200,
                "final_url": "https://jwc.zstu.edu.cn/",
                "location": None,
                "title": "浙江理工大学教务处",
                "error": None,
            }
        ],
    )
    rc = zstu_net.main(["--check"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[OK] jwc.zstu.edu.cn (115.236.14.218) 200 | title=浙江理工大学教务处" in out
    assert "Summary: 1/1 reachable via public IP" in out
