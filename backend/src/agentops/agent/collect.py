"""Turn tool results into evidence items with stable IDs."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agentops.agent.evidence import Evidence


def _fmt(value: Any, digits: int = 3) -> str:
    """A measurement as people write it: 10000, 1500, 0.052 (never 1e+04)."""
    if not isinstance(value, float):
        return str(value)
    if abs(value) >= 100:
        return f"{value:.0f}"
    return f"{value:.{digits}g}"


def evidence_from_tool(tool: str, arguments: dict[str, Any], result: dict[str, Any]) -> list[Evidence]:
    if tool == "search_application_logs":
        return [
            Evidence(
                id=f"log:{e['id']}",
                kind="log",
                service=e.get("service"),
                observed_at=e.get("timestamp"),
                summary=f"[{e.get('level')}] {e.get('service')}"
                + (f" ({e['exception_type']})" if e.get("exception_type") else ""),
                content=str(e.get("message", "")),
                source=f"log:{e['id']}",
                data={
                    "trace_id": e.get("trace_id"),
                    "exception_type": e.get("exception_type"),
                    "level": e.get("level"),
                },
            )
            for e in result.get("entries", [])
        ]
    if tool == "get_service_status":
        latest = result.get("latest_metrics") or {}
        metrics = ", ".join(f"{k}={_fmt(v)}" for k, v in latest.items() if v is not None)
        service = result.get("name") or arguments.get("service")
        return [
            Evidence(
                id=f"status:{service}",
                kind="status",
                service=service,
                observed_at=result.get("latest_metrics_at"),
                summary=f"{service} status={result.get('status')}",
                content=(
                    f"reason={result.get('status_reason') or '-'}; dependencies={result.get('dependencies')}; {metrics}"
                ),
                source=f"status:{service}",
                data={
                    "status": result.get("status"),
                    "latest": latest,
                    "dependencies": result.get("dependencies") or [],
                },
            )
        ]
    if tool == "get_service_metrics":
        service, metric = result.get("service"), result.get("metric")
        if result.get("latest") is None:
            return []
        return [
            Evidence(
                id=f"metric:{service}:{metric}",
                kind="metric",
                service=service,
                observed_at=(result.get("points") or [{}])[-1].get("timestamp"),
                summary=f"{metric} for {service}: latest={_fmt(result.get('latest'))} max={_fmt(result.get('max'))}",
                content=json.dumps(result.get("points", [])[-10:]),
                source=f"metric:{service}:{metric}",
                data={"metric": metric, "latest": result.get("latest"), "max": result.get("max")},
            )
        ]
    if tool == "search_historical_incidents":
        return [
            Evidence(
                id=f"history:{i['key']}",
                kind="history",
                service=(i.get("affected_services") or [None])[0],
                observed_at=i.get("resolved_at"),
                summary=f"Past incident {i['key']}: {i.get('title')}",
                content=f"root cause: {i.get('root_cause') or '-'}; resolution: {i.get('resolution_summary') or '-'}",
                source=f"history:{i['key']}",
                data={"rule_id": i.get("rule_id")},
            )
            for i in result.get("incidents", [])
        ]
    if tool == "search_knowledge_base":
        return [
            Evidence(
                id=f"doc:{h['document_id']}:{hashlib.sha256(h['text'].encode()).hexdigest()[:8]}",
                kind="document",
                summary=_document_summary(h),
                content=str(h.get("text", "")),
                source=f"doc:{h['document_id']}",
                data={"title": h.get("title"), "source_type": h.get("source_type"), "score": h.get("score")},
            )
            for h in result.get("results", [])
        ]
    if tool == "get_incident":
        return [
            Evidence(
                id=f"incident_evidence:{e['id']}",
                kind="incident",
                service=e.get("service"),
                observed_at=e.get("observed_at"),
                # What the detector saw (the log line or measurement), so the reason reads as evidence.
                summary=str(e.get("summary") or f"Detection evidence ({e.get('kind')})")[:200],
                content=str(e.get("summary", "")),
                source=f"incident_evidence:{e['id']}",
                data=e.get("data") or {},
            )
            for e in result.get("evidence", [])
        ]
    return []


#: How each knowledge-base source is named in an evidence summary.
_SOURCE_LABELS = {"incident": "Past incident", "runbook": "Runbook", "architecture": "Architecture note"}


def _document_summary(hit: dict[str, Any]) -> str:
    """A document hit as `Runbook: Database outage — Recovery steps`; a section that repeats the title is left out."""
    source = str(hit.get("source_type") or "document")
    title = str(hit.get("title") or "").strip()
    section = str(hit.get("section") or "").strip()
    label = _SOURCE_LABELS.get(source, source)
    text = f"{title} — {section}" if section and section != title else title
    return f"{label}: {text}" if text else label
