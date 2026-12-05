"""Tool access classes, the agent-side ``ToolProvider`` protocol and an in-process registry.

The agent talks to tools only through ``ToolProvider``: in production that is the MCP client (tools discovered
from the MCP server at runtime); tests use the in-process ``ToolRegistry``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from agentops.common.errors import AppError
from agentops.llm.base import ToolSpec


class ToolAccess(StrEnum):
    READ = "read"
    WRITE = "write"


class ToolExecutionError(Exception):
    """A tool failed; the message is safe to show to the model and to users."""


class ToolProvider(Protocol):
    async def ensure_ready(self) -> None:
        """Discover tools if needed (raise if the tool source is unavailable)."""
        ...

    def list_tools(self, access: ToolAccess | None = None) -> list[Any]: ...

    def specs(self, access: ToolAccess | None = ToolAccess.READ) -> list[ToolSpec]: ...

    async def call(
        self, name: str, arguments: dict[str, Any], *, allowed: ToolAccess | None = ToolAccess.READ
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[BaseModel]
    access: ToolAccess
    handler: Callable[[Any], Awaitable[dict[str, Any]]]

    def spec(self) -> ToolSpec:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return ToolSpec(self.name, self.description, schema)


class ToolRegistry:
    def __init__(self, tools: list[ToolDefinition] | None = None, *, timeout_seconds: float = 20.0) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._timeout = timeout_seconds
        for tool in tools or []:
            self.register(tool)

    async def ensure_ready(self) -> None:
        return None

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self, access: ToolAccess | None = None) -> list[ToolDefinition]:
        return [t for t in self._tools.values() if access is None or t.access == access]

    def specs(self, access: ToolAccess | None = ToolAccess.READ) -> list[ToolSpec]:
        return [t.spec() for t in self.list_tools(access)]

    async def call(
        self, name: str, arguments: dict[str, Any], *, allowed: ToolAccess | None = ToolAccess.READ
    ) -> dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolExecutionError(f"Unknown tool {name}")
        if allowed is not None and tool.access != allowed:
            raise ToolExecutionError(f"Tool {name} is not available in this context")
        try:
            args = tool.input_model.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
            raise ToolExecutionError(f"Invalid arguments for {name}: {problems}") from exc
        try:
            return await asyncio.wait_for(tool.handler(args), timeout=self._timeout)
        except TimeoutError as exc:
            raise ToolExecutionError(f"{name} timed out after {self._timeout:.0f}s") from exc
        except AppError as exc:
            raise ToolExecutionError(f"{name} failed: {exc.detail}") from exc
