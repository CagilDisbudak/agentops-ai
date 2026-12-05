from __future__ import annotations

import httpx
import pytest

from agentops.common.context import correlation_scope
from agentops.common.errors import AuthenticationError, DependencyUnavailableError
from agentops.common.http import ServiceClient, ServiceTokenProvider


class FakeAuth:
    def __init__(self) -> None:
        self.issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/service-token":
            self.issued += 1
            return httpx.Response(200, json={"access_token": f"token-{self.issued}", "expires_in": 900})
        return httpx.Response(404)


async def test_token_provider_caches_and_invalidates() -> None:
    auth = FakeAuth()
    provider = ServiceTokenProvider(
        auth_url="http://auth", client_id="c", client_secret="s", transport=httpx.MockTransport(auth)
    )
    assert await provider.get_token() == "token-1"
    assert await provider.get_token() == "token-1"
    provider.invalidate()
    assert await provider.get_token() == "token-2"


async def test_token_provider_surfaces_auth_failures() -> None:
    provider = ServiceTokenProvider(
        auth_url="http://auth",
        client_id="c",
        client_secret="s",
        transport=httpx.MockTransport(lambda r: httpx.Response(401)),
    )
    with pytest.raises(AuthenticationError):
        await provider.get_token()


async def test_client_propagates_correlation_and_token() -> None:
    seen: list[httpx.Request] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    auth = FakeAuth()
    provider = ServiceTokenProvider(
        auth_url="http://auth", client_id="c", client_secret="s", transport=httpx.MockTransport(auth)
    )
    client = ServiceClient("http://logs", token_provider=provider, transport=httpx.MockTransport(upstream))
    with correlation_scope("corr-42"):
        assert await client.get_json("/api/v1/logs") == {"ok": True}
    assert seen[0].headers["x-correlation-id"] == "corr-42"
    assert seen[0].headers["authorization"] == "Bearer token-1"
    await client.aclose()


async def test_client_refreshes_token_once_on_401() -> None:
    calls = 0

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401 if calls == 1 else 200, json={})

    auth = FakeAuth()
    provider = ServiceTokenProvider(
        auth_url="http://auth", client_id="c", client_secret="s", transport=httpx.MockTransport(auth)
    )
    client = ServiceClient("http://svc", token_provider=provider, transport=httpx.MockTransport(upstream))
    response = await client.request("GET", "/x")
    assert response.status_code == 200
    assert auth.issued == 2
    await client.aclose()


async def test_idempotent_requests_retry_transient_failures_but_posts_do_not() -> None:
    attempts = {"GET": 0, "POST": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts[request.method] += 1
        if attempts[request.method] == 1:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(503 if attempts[request.method] == 2 else 200)

    client = ServiceClient("http://svc", transport=httpx.MockTransport(flaky), max_retries=2)
    assert (await client.request("GET", "/x")).status_code == 200
    assert attempts["GET"] == 3
    with pytest.raises(DependencyUnavailableError):
        await client.request("POST", "/x")
    assert attempts["POST"] == 1
    await client.aclose()
