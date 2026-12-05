"""Runtime, GitHub and report tools. Write tools that change running systems or reach outside the platform
require an approval; the executor validates it before the handler runs, so handlers never see unapproved calls.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field

from agentops.common.http import ServiceClient
from agentops.mcp.catalog import McpTool, ToolContext
from agentops.mcp.github import GitHubClient
from agentops.mcp.runtime import RuntimeAdapter
from agentops.mcp.tools.platform import INCIDENT_REF, SERVICE_NAME
from agentops.tools.registry import ToolAccess, ToolExecutionError

POD_NAME = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,252}$"
REPO = r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}$"


class PodsInput(BaseModel):
    service: str | None = Field(default=None, pattern=SERVICE_NAME, description="Only pods of this service")


class PodLogsInput(BaseModel):
    pod: str = Field(
        pattern=POD_NAME, description="Pod (Kubernetes) or container (Docker) name from get_kubernetes_pods"
    )
    tail: int = Field(default=100, ge=1, le=1000)
    since_seconds: int | None = Field(default=None, ge=1, le=86_400)


class CommitsInput(BaseModel):
    repo: str | None = Field(default=None, pattern=REPO, description="owner/name; defaults to the first configured")
    since: str | None = Field(default=None, max_length=40, description="ISO 8601 timestamp")
    path: str | None = Field(default=None, max_length=300, description="Only commits touching this path")
    limit: int = Field(default=10, ge=1, le=50)


class RestartInput(BaseModel):
    service: str = Field(pattern=SERVICE_NAME, description="Allowlisted demo service")
    approval_id: uuid.UUID


class ScaleInput(BaseModel):
    service: str = Field(pattern=SERVICE_NAME)
    replicas: int = Field(ge=1, le=50)
    approval_id: uuid.UUID


class IssueInput(BaseModel):
    title: str = Field(min_length=5, max_length=200)
    body: str = Field(default="", max_length=10_000)
    repo: str | None = Field(default=None, pattern=REPO)
    approval_id: uuid.UUID


class ReportInput(BaseModel):
    incident: str = Field(pattern=INCIDENT_REF, description="Incident UUID, number or INC-key")


def build_action_tools(
    *,
    runtime: RuntimeAdapter,
    github: GitHubClient,
    incidents: ServiceClient,
    max_log_lines: int,
    max_replicas: int,
    action_timeout: float,
) -> list[McpTool]:
    async def get_kubernetes_pods(args: PodsInput, ctx: ToolContext) -> dict[str, Any]:
        pods = await runtime.list_pods(args.service)
        return {"runtime": runtime.name, "count": len(pods), "pods": pods}

    async def get_pod_logs(args: PodLogsInput, ctx: ToolContext) -> dict[str, Any]:
        return await runtime.pod_logs(args.pod, tail=min(args.tail, max_log_lines), since_seconds=args.since_seconds)

    async def get_github_commits(args: CommitsInput, ctx: ToolContext) -> dict[str, Any]:
        return await github.commits(args.repo, since=args.since, path=args.path, limit=args.limit)

    async def restart_demo_service(args: RestartInput, ctx: ToolContext) -> dict[str, Any]:
        return await runtime.restart(args.service)

    async def scale_deployment(args: ScaleInput, ctx: ToolContext) -> dict[str, Any]:
        if args.replicas > max_replicas:
            raise ToolExecutionError(f"replicas must not exceed {max_replicas}")
        return await runtime.scale(args.service, args.replicas)

    async def create_github_issue(args: IssueInput, ctx: ToolContext) -> dict[str, Any]:
        approval = ctx.approval or {}
        footer = (
            f"Created by AgentOps for incident {approval.get('incident_id')} "
            f"(approval {approval.get('id')}, approved by {approval.get('decided_by')})."
        )
        return await github.create_issue(args.repo, title=args.title, body=args.body, footer=footer)

    async def create_incident_report(args: ReportInput, ctx: ToolContext) -> dict[str, Any]:
        response = await incidents.request("POST", f"/api/v1/reports/{args.incident}", bearer_token=ctx.bearer)
        if response.status_code == 404:
            raise ToolExecutionError(f"Incident {args.incident} not found")
        if response.status_code in (401, 403):
            raise ToolExecutionError(f"The caller may not create reports (HTTP {response.status_code})")
        if response.status_code >= 400:
            raise ToolExecutionError(f"Report generation returned HTTP {response.status_code}")
        report = response.json()
        return {
            "incident_id": report["incident_id"],
            "version": report["version"],
            "generated_at": report["generated_at"],
            "executive_summary": report["structured"].get("executive_summary"),
            "markdown": report["content_markdown"],
        }

    read, write = ToolAccess.READ, ToolAccess.WRITE
    return [
        McpTool(
            "get_kubernetes_pods",
            "List pods",
            "Pods of the platform with state, readiness and restart counts. On Docker Compose each container is "
            "reported as a pod.",
            PodsInput,
            read,
            get_kubernetes_pods,
        ),
        McpTool(
            "get_pod_logs",
            "Pod logs",
            "Recent stdout/stderr lines of a demo-service pod (or Compose container) in the remediation allowlist.",
            PodLogsInput,
            read,
            get_pod_logs,
        ),
        McpTool(
            "get_github_commits",
            "Recent commits",
            "Recent commits of a configured GitHub repository, optionally since a time or for a path.",
            CommitsInput,
            read,
            get_github_commits,
            open_world=True,
        ),
        McpTool(
            "restart_demo_service",
            "Restart demo service",
            "Restart an allowlisted demo service (container restart on Docker, rollout restart on Kubernetes).",
            RestartInput,
            write,
            restart_demo_service,
            requires_approval=True,
            timeout_seconds=action_timeout,
        ),
        McpTool(
            "scale_deployment",
            "Scale deployment",
            "Set the replica count of an allowlisted demo service (Kubernetes runtime).",
            ScaleInput,
            write,
            scale_deployment,
            requires_approval=True,
            timeout_seconds=action_timeout,
        ),
        McpTool(
            "create_github_issue",
            "Create GitHub issue",
            "Open an issue in a configured GitHub repository.",
            IssueInput,
            write,
            create_github_issue,
            requires_approval=True,
            open_world=True,
        ),
        McpTool(
            "create_incident_report",
            "Create incident report",
            "Generate a new incident report version from the stored incident data (Markdown + structured).",
            ReportInput,
            write,
            create_incident_report,
        ),
    ]
