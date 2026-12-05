"""Incident service gateway used by the workflow (service token with incidents:read/write)."""

from __future__ import annotations

from typing import Any

from agentops.common.errors import UpstreamError
from agentops.common.http import ServiceClient


class HttpIncidentGateway:
    def __init__(self, client: ServiceClient) -> None:
        self._client = client

    async def _json(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        response = await self._client.request(method, url, **kwargs)
        if response.status_code >= 400:
            detail = response.json().get("detail") if response.headers.get("content-type", "").endswith("json") else ""
            raise UpstreamError(f"{method} {url} failed with HTTP {response.status_code}: {detail}")
        body: dict[str, Any] = response.json()
        return body

    async def get(self, reference: str) -> dict[str, Any]:
        return await self._json("GET", f"/api/v1/incidents/{reference}")

    async def set_status(self, reference: str, status: str, comment: str) -> dict[str, Any]:
        return await self._json("PATCH", f"/api/v1/incidents/{reference}", json={"status": status, "comment": comment})

    async def attach_analysis(
        self, reference: str, analysis: dict[str, Any], remediation: dict[str, Any] | None, summary: str
    ) -> dict[str, Any]:
        return await self._json(
            "PUT",
            f"/api/v1/incidents/{reference}/analysis",
            json={"ai_analysis": analysis, "suggested_remediation": remediation, "summary": summary},
        )

    async def resolve(self, reference: str, summary: str) -> dict[str, Any]:
        return await self._json(
            "PATCH",
            f"/api/v1/incidents/{reference}",
            json={"status": "RESOLVED", "resolution_summary": summary[:5000], "comment": "Resolved by the AI agent"},
        )

    async def get_approval(self, approval_id: str) -> dict[str, Any]:
        return await self._json("GET", f"/api/v1/approvals/{approval_id}")

    async def request_approval(self, request: dict[str, Any]) -> dict[str, Any]:
        return await self._json("POST", "/api/v1/approvals", json=request)

    async def aclose(self) -> None:
        await self._client.aclose()
