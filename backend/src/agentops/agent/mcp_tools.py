"""MCP client tool provider: the agent discovers and calls the MCP server's tools at runtime (FR-AGT-2).

A tool counts as read-only only when the server marks it ``agentops/access = read`` *and* annotates it
``readOnlyHint``; anything else is treated as a write tool and is never offered to the model. The MCP server
enforces scopes and approvals independently, so this is defence in depth, not the only control.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from agentops.common.http import ServiceTokenProvider
from agentops.common.logging import get_logger
from agentops.llm.base import ToolSpec
from agentops.tools.registry import ToolAccess, ToolExecutionError

logger = get_logger(__name__)
META_ACCESS = "agentops/access"


@dataclass(frozen=True)
class RemoteTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    access: ToolAccess
    requires_approval: bool

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.input_schema)


class ServiceTokenAuth(httpx2.Auth):
    """Adds a fresh client-credentials token to every MCP request."""

    def __init__(self, tokens: ServiceTokenProvider) -> None:
        self._tokens = tokens

    async def async_auth_flow(self, request: httpx2.Request) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {await self._tokens.get_token()}"
        yield request


class McpToolProvider:
    def __init__(
        self,
        url: str,
        *,
        http_factory: Callable[[], httpx2.AsyncClient],
        call_timeout_seconds: float,
        refresh_seconds: float = 300.0,
    ) -> None:
        self._url = url
        self._http = http_factory()
        self._timeout = call_timeout_seconds
        self._refresh = refresh_seconds
        self._tools: dict[str, RemoteTool] = {}
        self._discovered_at = 0.0
        self._lock = asyncio.Lock()

    @classmethod
    def with_service_token(
        cls, url: str, tokens: ServiceTokenProvider, *, call_timeout_seconds: float
    ) -> McpToolProvider:
        return cls(
            url,
            http_factory=lambda: httpx2.AsyncClient(auth=ServiceTokenAuth(tokens), timeout=call_timeout_seconds + 5),
            call_timeout_seconds=call_timeout_seconds,
        )

    def _client(self) -> Client:
        return Client(streamable_http_client(self._url, http_client=self._http))

    async def ensure_ready(self) -> None:
        if self._tools and time.monotonic() - self._discovered_at < self._refresh:
            return
        async with self._lock:
            if self._tools and time.monotonic() - self._discovered_at < self._refresh:
                return
            try:
                async with self._client() as client:
                    listed = await client.list_tools()
            except Exception as exc:
                raise ToolExecutionError(f"MCP server unavailable at {self._url}: {type(exc).__name__}: {exc}") from exc
            tools = {}
            for tool in listed.tools:
                meta = tool.meta or {}
                read = meta.get(META_ACCESS) == "read" and bool(tool.annotations and tool.annotations.read_only_hint)
                tools[tool.name] = RemoteTool(
                    name=tool.name,
                    description=tool.description or tool.name,
                    input_schema=dict(tool.input_schema),
                    access=ToolAccess.READ if read else ToolAccess.WRITE,
                    requires_approval=bool(meta.get("agentops/requires_approval")),
                )
            self._tools, self._discovered_at = tools, time.monotonic()
            logger.info(
                "mcp_tools_discovered",
                url=self._url,
                read=sorted(n for n, t in tools.items() if t.access == ToolAccess.READ),
                write=sorted(n for n, t in tools.items() if t.access == ToolAccess.WRITE),
            )

    def list_tools(self, access: ToolAccess | None = None) -> list[RemoteTool]:
        return [t for t in self._tools.values() if access is None or t.access == access]

    def specs(self, access: ToolAccess | None = ToolAccess.READ) -> list[ToolSpec]:
        return [t.spec() for t in self.list_tools(access)]

    async def call(
        self, name: str, arguments: dict[str, Any], *, allowed: ToolAccess | None = ToolAccess.READ
    ) -> dict[str, Any]:
        await self.ensure_ready()
        tool = self._tools.get(name)
        if tool is None:
            raise ToolExecutionError(f"Unknown tool {name} (not offered by the MCP server)")
        if allowed is not None and tool.access != allowed:
            raise ToolExecutionError(f"Tool {name} is not available in this context")
        try:
            async with self._client() as client:
                result = await client.call_tool(name, arguments, read_timeout_seconds=self._timeout)
        except Exception as exc:
            raise ToolExecutionError(f"MCP call {name} failed: {type(exc).__name__}: {exc}") from exc
        text = " ".join(getattr(block, "text", "") for block in result.content).strip()
        if result.is_error:
            raise ToolExecutionError(text or f"{name} failed")
        if isinstance(result.structured_content, dict):
            return result.structured_content
        try:
            parsed = json.loads(text)
        except ValueError:
            return {"text": text}
        return parsed if isinstance(parsed, dict) else {"result": parsed}

    async def aclose(self) -> None:
        await self._http.aclose()
