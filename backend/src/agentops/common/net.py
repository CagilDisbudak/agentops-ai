"""Client address resolution behind trusted reverse proxies."""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence

from starlette.requests import HTTPConnection

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(value: str) -> tuple[Network, ...]:
    """Comma-separated CIDRs or addresses (``10.0.0.5`` means ``10.0.0.5/32``)."""
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in value.split(",") if part.strip())


def peer_is_trusted(peer: str | None, trusted_networks: Sequence[Network]) -> bool:
    """With no networks configured every peer counts as a trusted proxy (the hop count alone decides)."""
    if not trusted_networks:
        return True
    try:
        address = ipaddress.ip_address(peer or "")
    except ValueError:
        return False
    return any(address in network for network in trusted_networks)


def client_ip(
    connection: HTTPConnection, *, trusted_proxy_hops: int, trusted_networks: Sequence[Network] = ()
) -> str | None:
    """Resolve the client IP.

    ``trusted_proxy_hops`` is the number of proxies we control in front of this service. Each proxy
    appends the address it saw to ``X-Forwarded-For``; we take the entry added by the outermost
    trusted proxy and ignore anything a client may have injected before it. When ``trusted_networks`` is set,
    ``X-Forwarded-For`` is only honoured on connections coming from those networks, so a client connecting
    directly cannot spoof its address.
    """
    direct = connection.client.host if connection.client else None
    if trusted_proxy_hops <= 0 or not peer_is_trusted(direct, trusted_networks):
        return direct
    forwarded = connection.headers.get("x-forwarded-for")
    if not forwarded:
        return direct
    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    if len(hops) < trusted_proxy_hops:
        return hops[0] if hops else direct
    return hops[-trusted_proxy_hops]
