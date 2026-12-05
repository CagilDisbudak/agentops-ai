"""Service-to-service HTTP: correlation propagation, retries for idempotent calls, service tokens."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from agentops.common.backoff import backoff_delay
from agentops.common.context import CORRELATION_ID_HEADER, get_correlation_id
from agentops.common.errors import AuthenticationError, DependencyUnavailableError, UpstreamError
from agentops.common.logging import get_logger

logger = get_logger(__name__)

_IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_RETRYABLE_STATUS = frozenset({502, 503, 504})


class ServiceTokenProvider:
    """Obtains and caches a client-credentials token from the auth service."""

    def __init__(
        self,
        *,
        auth_url: str,
        client_id: str,
        client_secret: str,
        scopes: list[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._auth_url = auth_url.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._scopes = scopes
        self._transport = transport
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get_token(self) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        async with self._lock:
            if self._token and time.time() < self._expires_at - 60:
                return self._token
            payload: dict[str, Any] = {"client_id": self._client_id, "client_secret": self._client_secret}
            if self._scopes:
                payload["scopes"] = self._scopes
            async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
                try:
                    response = await client.post(f"{self._auth_url}/api/v1/auth/service-token", json=payload)
                except httpx.HTTPError as exc:
                    raise DependencyUnavailableError(f"Auth service unreachable: {exc}") from exc
            if response.status_code != 200:
                raise AuthenticationError(f"Service token request failed with HTTP {response.status_code}")
            body = response.json()
            self._token = str(body["access_token"])
            self._expires_at = time.time() + int(body.get("expires_in", 300))
            return self._token

    def invalidate(self) -> None:
        self._token = None
        self._expires_at = 0.0


class ServiceClient:
    """Thin ``httpx.AsyncClient`` wrapper used for calls between AgentOps services."""

    def __init__(
        self,
        base_url: str,
        *,
        token_provider: ServiceTokenProvider | None = None,
        timeout: float = 10.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)
        self._token_provider = token_provider
        self._max_retries = max_retries

    async def request(
        self,
        method: str,
        url: str,
        *,
        bearer_token: str | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        method = method.upper()
        headers: dict[str, str] = dict(kwargs.pop("headers", {}) or {})
        if cid := get_correlation_id():
            headers.setdefault(CORRELATION_ID_HEADER, cid)
        attempts = self._max_retries + 1 if method in _IDEMPOTENT else 1
        for attempt in range(attempts):
            token = bearer_token or (await self._token_provider.get_token() if self._token_provider else None)
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                response = await self._client.request(method, url, headers=headers, **kwargs)
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                if attempt == attempts - 1:
                    raise DependencyUnavailableError(f"{self._client.base_url} unreachable: {exc}") from exc
                await asyncio.sleep(backoff_delay(attempt, base=0.2, maximum=2.0))
                continue
            if response.status_code == 401 and self._token_provider and not bearer_token and attempt < attempts - 1:
                self._token_provider.invalidate()
                continue
            if response.status_code in _RETRYABLE_STATUS and attempt < attempts - 1:
                await asyncio.sleep(backoff_delay(attempt, base=0.2, maximum=2.0))
                continue
            return response
        raise UpstreamError("Exhausted retries")  # pragma: no cover

    async def get_json(self, url: str, **kwargs: Any) -> Any:
        response = await self.request("GET", url, **kwargs)
        if response.status_code >= 400:
            raise UpstreamError(f"GET {url} failed with HTTP {response.status_code}")
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
