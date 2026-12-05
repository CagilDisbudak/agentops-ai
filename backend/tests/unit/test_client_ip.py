"""Client IP resolution: X-Forwarded-For is honoured only from trusted proxies (no spoofing by direct clients)."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from agentops.common.net import client_ip, parse_networks, peer_is_trusted


def request(peer: str, forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1234), "headers": headers, "method": "GET", "path": "/"})


DASHBOARD = parse_networks("172.30.250.250/32")


@pytest.mark.parametrize(
    ("peer", "forwarded", "hops", "networks", "expected"),
    [
        ("10.0.0.9", "1.2.3.4", 0, (), "10.0.0.9"),  # no trusted proxies at all
        ("10.0.0.9", "6.6.6.6, 1.2.3.4", 1, (), "1.2.3.4"),  # any peer trusted (legacy behaviour)
        ("172.30.250.250", "203.0.113.7", 1, DASHBOARD, "203.0.113.7"),  # the dashboard proxy
        ("172.30.250.1", "203.0.113.7", 1, DASHBOARD, "172.30.250.1"),  # a direct client trying to spoof
        ("172.30.250.250", None, 1, DASHBOARD, "172.30.250.250"),
    ],
)
def test_client_ip(peer: str, forwarded: str | None, hops: int, networks: tuple, expected: str) -> None:
    assert client_ip(request(peer, forwarded), trusted_proxy_hops=hops, trusted_networks=networks) == expected


def test_network_parsing() -> None:
    networks = parse_networks(" 10.0.0.0/8, 192.168.1.5 ,::1")
    assert peer_is_trusted("10.20.30.40", networks)
    assert peer_is_trusted("192.168.1.5", networks)
    assert peer_is_trusted("::1", networks)
    assert not peer_is_trusted("192.168.1.6", networks)
    assert not peer_is_trusted("not-an-ip", networks)
    assert peer_is_trusted("anything", ())
