"""Built-in knowledge sources: packaged runbooks and resolved incidents."""

from __future__ import annotations

import re
from importlib import resources
from typing import Any

from agentops.common.backoff import NonRetryableError
from agentops.common.events import EventEnvelope
from agentops.common.http import ServiceClient
from agentops.common.logging import get_logger
from agentops.contracts.events import IncidentResolved
from agentops.rag.processing import SourceType
from agentops.rag.service import KnowledgeService

logger = get_logger(__name__)

_META = re.compile(r"^(Services|Tags):\s*(.+)$", re.M)


def _metadata(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    services: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    for key, value in _META.findall(text):
        items = tuple(v.strip() for v in value.split(",") if v.strip())
        if key == "Services":
            services = items
        else:
            tags = items
    return services, tags


async def load_seed_documents(service: KnowledgeService) -> int:
    """Index the packaged runbooks (idempotent: unchanged files are skipped)."""
    loaded = 0
    for entry in sorted(resources.files("agentops.rag.seed").iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".md"):
            continue
        text = entry.read_text(encoding="utf-8")
        services, tags = _metadata(text)
        source_type = SourceType.ARCHITECTURE if entry.name.startswith("architecture") else SourceType.RUNBOOK
        title = text.splitlines()[0].lstrip("# ").strip()
        await service.upsert_text(
            source_uri=f"seed://{entry.name}",
            filename=entry.name,
            text=text,
            source_type=source_type,
            title=title,
            tags=tags,
            services=services,
            actor="system",
        )
        loaded += 1
    return loaded


def render_incident(incident: dict[str, Any], timeline: list[dict[str, Any]]) -> str:
    analysis = incident.get("ai_analysis") or {}
    remediation = incident.get("suggested_remediation") or {}
    lines = [
        f"# {incident['key']}: {incident['title']}",
        "",
        f"Services: {', '.join(incident.get('affected_services') or [])}",
        f"Tags: incident, {incident.get('rule_id') or 'manual'}, {incident['severity']}",
        "",
        "## Summary",
        incident.get("description") or "",
        "",
        f"- Severity: {incident['severity']}",
        f"- Detected by: {incident.get('rule_id') or 'manual report'}",
        f"- Created: {incident['created_at']}  Resolved: {incident.get('resolved_at')}",
    ]
    if analysis:
        primary = analysis.get("primary_hypothesis") or {}
        lines += [
            "",
            "## Root cause",
            str(analysis.get("summary", "")),
            f"Primary hypothesis: {primary.get('title', '')} — {primary.get('description', '')}",
        ]
    if remediation:
        lines += ["", "## Remediation"]
        lines += [
            f"- {a.get('action')} {a.get('parameters')}: {a.get('rationale', '')}"
            for a in remediation.get("actions", [])
        ]
    if incident.get("resolution_summary"):
        lines += ["", "## Resolution", incident["resolution_summary"]]
    lines += ["", "## Timeline"] + [f"- {e['occurred_at']} [{e['type']}] {e['message']}" for e in timeline[-30:]]
    return "\n".join(lines) + "\n"


class IncidentIndexer:
    """Indexes resolved incidents so the agent can learn from history."""

    def __init__(self, service: KnowledgeService, incidents: ServiceClient) -> None:
        self._service = service
        self._incidents = incidents

    async def handle(self, envelope: EventEnvelope) -> None:
        if envelope.event_type != IncidentResolved.EVENT_TYPE:
            return  # other incident events are not relevant here
        try:
            event = envelope.payload(IncidentResolved)
        except ValueError as exc:
            raise NonRetryableError(str(exc)) from exc
        incident = await self._incidents.get_json(f"/api/v1/incidents/{event.incident_id}")
        timeline = await self._incidents.get_json(f"/api/v1/incidents/{event.incident_id}/timeline")
        document = await self._service.upsert_text(
            source_uri=f"incident://{event.incident_id}",
            filename=f"{incident['key']}.md",
            text=render_incident(incident, timeline),
            source_type=SourceType.INCIDENT,
            title=f"{incident['key']}: {incident['title']}",
            tags=("incident", str(incident.get("rule_id") or "manual")),
            services=tuple(incident.get("affected_services") or ()),
            actor="system",
        )
        logger.info("incident_indexed", incident=incident["key"], document_id=str(document.id))
