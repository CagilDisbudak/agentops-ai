"""Client address resolution behind trusted reverse proxies."""

from __future__ import annotations

from starlette.requests import HTTPConnection


def client_ip(connection: HTTPConnection, *, trusted_proxy_hops: int) -> str | None:
    """Resolve the client IP.

    ``trusted_proxy_hops`` is the number of proxies we control in front of this service. Each proxy
    appends the address it saw to ``X-Forwarded-For``; we take the entry added by the outermost
    trusted proxy and ignore anything a client may have injected before it.
    """
    direct = connection.client.host if connection.client else None
    if trusted_proxy_hops <= 0:
        return direct
    forwarded = connection.headers.get("x-forwarded-for")
    if not forwarded:
        return direct
    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    if len(hops) < trusted_proxy_hops:
        return hops[0] if hops else direct
    return hops[-trusted_proxy_hops]
