"""Tool catalogue model: what a tool needs (scope, approval) and how it is described over MCP."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from mcp import types
from pydantic import BaseModel

from agentops.common.security.principal import Principal
from agentops.common.security.rbac import Permission
from agentops.tools.registry import ToolAccess

#: ``_meta`` keys carried in ``tools/list`` so clients (the agent, the dashboard) can classify tools without
#: relying on annotations, which the MCP specification defines as untrusted hints.
META_ACCESS = "agentops/access"
META_APPROVAL = "agentops/requires_approval"


class ToolDenied(Exception):  # noqa: N818 - a refusal, not an error in the tool
    """The caller may not run this tool (missing scope, missing or non-matching approval)."""


@dataclass(frozen=True)
class ToolContext:
    principal: Principal
    #: The caller's own bearer token, forwarded to the platform services so their RBAC applies to the caller.
    bearer: str | None
    #: The validated approval for approval-gated tools (set by the executor, never by the caller).
    approval: dict[str, Any] | None = None


Handler = Callable[[Any, ToolContext], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class McpTool:
    name: str
    title: str
    description: str
    input_model: type[BaseModel]
    access: ToolAccess
    handler: Handler
    requires_approval: bool = False
    #: Reaches systems outside the platform (GitHub).
    open_world: bool = False
    timeout_seconds: float | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def required_scope(self) -> Permission:
        return Permission.MCP_READ if self.access == ToolAccess.READ else Permission.MCP_WRITE

    def input_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return schema

    def to_mcp(self) -> types.Tool:
        read = self.access == ToolAccess.READ
        return types.Tool(
            name=self.name,
            title=self.title,
            description=self.description
            + ("" if read else " State-changing.")
            + (
                " Requires an approved, unused approval_id whose action and parameters match exactly."
                if self.requires_approval
                else ""
            ),
            inputSchema=self.input_schema(),
            annotations=types.ToolAnnotations(
                title=self.title,
                readOnlyHint=read,
                destructiveHint=None if read else self.requires_approval,
                idempotentHint=read,
                openWorldHint=self.open_world,
            ),
            _meta={META_ACCESS: self.access.value, META_APPROVAL: self.requires_approval},
        )

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "access": self.access.value,
            "required_scope": self.required_scope.value,
            "requires_approval": self.requires_approval,
            "open_world": self.open_world,
            "input_schema": self.input_schema(),
        }
