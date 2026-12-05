"""In-process tool registry access control (the agent-side ``ToolProvider`` used by tests)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import BaseModel, Field

from agentops.common.errors import UpstreamError
from agentops.tools.registry import ToolAccess, ToolDefinition, ToolExecutionError, ToolRegistry


class Target(BaseModel):
    service: str = Field(min_length=1, max_length=20)


def registry(**handlers: Any) -> ToolRegistry:
    async def ok(args: Target) -> dict[str, Any]:
        return {"service": args.service}

    async def slow(args: Target) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    async def upstream(args: Target) -> dict[str, Any]:
        raise UpstreamError("metrics-service returned HTTP 500")

    return ToolRegistry(
        [
            ToolDefinition("status", "Read status", Target, ToolAccess.READ, ok),
            ToolDefinition("slow", "Slow read", Target, ToolAccess.READ, slow),
            ToolDefinition("broken", "Upstream failure", Target, ToolAccess.READ, upstream),
            ToolDefinition("restart", "Restart a service", Target, ToolAccess.WRITE, ok),
        ],
        timeout_seconds=0.05,
    )


class TestRegistry:
    async def test_read_tools_are_exposed_and_callable(self) -> None:
        tools = registry()
        assert [s.name for s in tools.specs()] == ["status", "slow", "broken"]
        assert "title" not in tools.specs()[0].parameters
        assert [t.name for t in tools.list_tools(ToolAccess.WRITE)] == ["restart"]
        assert await tools.call("status", {"service": "payment-service"}) == {"service": "payment-service"}

    async def test_write_tools_are_refused_unless_explicitly_allowed(self) -> None:
        tools = registry()
        with pytest.raises(ToolExecutionError, match="not available"):
            await tools.call("restart", {"service": "payment-service"})
        assert await tools.call("restart", {"service": "x"}, allowed=ToolAccess.WRITE) == {"service": "x"}
        with pytest.raises(ToolExecutionError, match="not available"):
            await tools.call("status", {"service": "x"}, allowed=ToolAccess.WRITE)

    @pytest.mark.parametrize(
        ("name", "arguments", "message"),
        [
            ("nope", {}, "Unknown tool"),
            ("status", {"service": ""}, "Invalid arguments for status: service"),
            ("status", {}, "Invalid arguments"),
            ("slow", {"service": "a"}, "timed out"),
            ("broken", {"service": "a"}, "broken failed: metrics-service returned HTTP 500"),
        ],
    )
    async def test_failures_become_safe_tool_errors(self, name: str, arguments: dict[str, Any], message: str) -> None:
        with pytest.raises(ToolExecutionError, match=message):
            await registry().call(name, arguments)

    def test_duplicate_names_are_rejected(self) -> None:
        tools = registry()
        with pytest.raises(ValueError, match="Duplicate"):
            tools.register(tools.get("status"))  # type: ignore[arg-type]
