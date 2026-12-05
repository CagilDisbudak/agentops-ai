"""Single enforcement point for every MCP tool call, whatever the transport (FR-MCP-3, FR-MCP-4).

Order: tool lookup -> scope (``mcp:read`` / ``mcp:write``) -> argument validation -> approval claim (write tools
that change systems) -> handler with timeout -> approval completion -> audit. Every outcome, including denials
and invalid calls, produces exactly one ``mcp.tool.call`` audit event.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import replace
from typing import Any

from prometheus_client import Counter, Histogram
from pydantic import ValidationError

from agentops.common.audit import AuditEmitter
from agentops.common.errors import AppError
from agentops.common.http import ServiceClient
from agentops.common.logging import get_logger
from agentops.contracts.events import AuditOutcome
from agentops.mcp.catalog import McpTool, ToolContext, ToolDenied
from agentops.tools.registry import ToolExecutionError

logger = get_logger(__name__)
TOOL_CALLS = Counter("agentops_mcp_tool_calls_total", "MCP tool calls by outcome", ["tool", "outcome"])
TOOL_DURATION = Histogram(
    "agentops_mcp_tool_call_duration_seconds",
    "MCP tool call duration",
    ["tool"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
_MAX_AUDIT_VALUE = 500


def _summarize(value: Any) -> Any:
    """Keep audit details small: long strings are cut, nested values are kept shallow."""
    if isinstance(value, str):
        return value if len(value) <= _MAX_AUDIT_VALUE else value[:_MAX_AUDIT_VALUE] + "…"
    if isinstance(value, dict):
        return {k: _summarize(v) for k, v in list(value.items())[:20]}
    if isinstance(value, list):
        return [_summarize(v) for v in value[:10]]
    return value


class ApprovalClient:
    """Claims and completes approvals at the incident service with the MCP server's own service identity."""

    def __init__(self, client: ServiceClient) -> None:
        self._client = client

    async def claim(self, approval_id: uuid.UUID, action: str, parameters: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.request(
            "POST",
            f"/api/v1/approvals/{approval_id}/validate",
            json={"action": action, "parameters": parameters},
        )
        if response.status_code == 404:
            raise ToolDenied(f"approval {approval_id} does not exist")
        if response.status_code == 409:
            raise ToolDenied(str(response.json().get("detail", "approval cannot be used")))
        if response.status_code == 422:
            raise ToolDenied("approval parameters are not valid for this action")
        if response.status_code >= 400:
            raise ToolExecutionError(f"Approval check failed with HTTP {response.status_code}")
        approval: dict[str, Any] = response.json()
        return approval

    async def complete(self, approval_id: str, *, success: bool, result: dict[str, Any]) -> None:
        try:
            response = await self._client.request(
                "POST", f"/api/v1/approvals/{approval_id}/complete", json={"success": success, "result": result}
            )
            if response.status_code >= 400:
                logger.error("approval_complete_failed", approval_id=approval_id, status=response.status_code)
        except AppError as exc:
            # The approval stays "executing" and can never be reused; the failure is visible in the logs.
            logger.error("approval_complete_failed", approval_id=approval_id, error=str(exc))

    async def aclose(self) -> None:
        await self._client.aclose()


class ToolExecutor:
    def __init__(
        self,
        tools: list[McpTool],
        *,
        audit: AuditEmitter,
        approvals: ApprovalClient | None,
        timeout_seconds: float,
    ) -> None:
        self._tools = {t.name: t for t in tools}
        if len(self._tools) != len(tools):
            raise ValueError("Duplicate tool names")
        self._audit = audit
        self._approvals = approvals
        # Known series start at 0, so increase()/rate() also count the first call after a restart.
        for name in self._tools:
            for outcome in AuditOutcome:
                TOOL_CALLS.labels(name, outcome.value)
        self._timeout = timeout_seconds

    def list_tools(self) -> list[McpTool]:
        return list(self._tools.values())

    def get(self, name: str) -> McpTool | None:
        return self._tools.get(name)

    async def _record(
        self,
        ctx: ToolContext,
        name: str,
        outcome: AuditOutcome,
        *,
        started: float,
        arguments: dict[str, Any],
        tool: McpTool | None = None,
        reason: str | None = None,
        approval_id: str | None = None,
    ) -> None:
        details: dict[str, Any] = {
            "tool": name,
            "access": tool.access.value if tool else None,
            "arguments": _summarize(arguments),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
        if reason:
            details["reason"] = reason[:1000]
        if approval_id:
            details["approval_id"] = approval_id
        TOOL_CALLS.labels(name if tool else "unknown", outcome.value).inc()
        TOOL_DURATION.labels(name if tool else "unknown").observe(time.monotonic() - started)
        await self._audit.emit(
            "mcp.tool.call",
            outcome=outcome,
            principal=ctx.principal,
            resource_type="mcp_tool",
            resource_id=name,
            details=details,
        )

    async def call(self, ctx: ToolContext, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        tool = self._tools.get(name)
        if tool is None:
            await self._record(
                ctx, name, AuditOutcome.FAILURE, started=started, arguments=arguments, reason="unknown tool"
            )
            raise ToolExecutionError(f"Unknown tool {name}")
        if not ctx.principal.has(tool.required_scope):
            reason = f"{name} requires the {tool.required_scope.value} scope"
            await self._record(
                ctx, name, AuditOutcome.DENIED, started=started, arguments=arguments, tool=tool, reason=reason
            )
            raise ToolDenied(reason)
        try:
            args = tool.input_model.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
            await self._record(
                ctx,
                name,
                AuditOutcome.FAILURE,
                started=started,
                arguments=arguments,
                tool=tool,
                reason=f"invalid arguments: {problems}",
            )
            raise ToolExecutionError(f"Invalid arguments for {name}: {problems}") from exc

        approval: dict[str, Any] | None = None
        if tool.requires_approval:
            approval_id = args.approval_id  # type: ignore[attr-defined]
            parameters = args.model_dump(mode="json", exclude_unset=True, exclude={"approval_id"})
            try:
                if self._approvals is None:
                    raise ToolDenied("approval checks are not configured on this MCP server")
                approval = await self._approvals.claim(approval_id, tool.name, parameters)
            except ToolDenied as exc:
                await self._record(
                    ctx,
                    name,
                    AuditOutcome.DENIED,
                    started=started,
                    arguments=arguments,
                    tool=tool,
                    reason=f"approval refused: {exc}",
                    approval_id=str(approval_id),
                )
                raise
            except (ToolExecutionError, AppError) as exc:
                await self._record(
                    ctx,
                    name,
                    AuditOutcome.FAILURE,
                    started=started,
                    arguments=arguments,
                    tool=tool,
                    reason=f"approval check failed: {exc}",
                    approval_id=str(approval_id),
                )
                raise ToolExecutionError(f"Approval check failed: {exc}") from exc

        approval_ref = str(approval["id"]) if approval else None
        timeout = tool.timeout_seconds or self._timeout
        try:
            result = await asyncio.wait_for(tool.handler(args, replace(ctx, approval=approval)), timeout=timeout)
        except (TimeoutError, ToolExecutionError, AppError) as exc:
            message = (
                f"{name} timed out after {timeout:.0f}s"
                if isinstance(exc, TimeoutError)
                else str(exc.detail if isinstance(exc, AppError) else exc)
            )
            if approval_ref and self._approvals:
                await self._approvals.complete(approval_ref, success=False, result={"error": message})
            await self._record(
                ctx,
                name,
                AuditOutcome.FAILURE,
                started=started,
                arguments=arguments,
                tool=tool,
                reason=message,
                approval_id=approval_ref,
            )
            raise ToolExecutionError(message) from exc
        if approval_ref and self._approvals:
            await self._approvals.complete(approval_ref, success=True, result=_summarize(result))
        await self._record(
            ctx, name, AuditOutcome.SUCCESS, started=started, arguments=arguments, tool=tool, approval_id=approval_ref
        )
        return result
