"""Incident reports (FR-RPT-1): composed only from stored facts - incident, timeline, evidence, AI analysis,
approvals - so a report can never contain events or results that did not happen. Versioned per incident.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.audit import AuditEmitter
from agentops.common.db import utcnow
from agentops.common.errors import NotFoundError
from agentops.common.events.bus import EventBus
from agentops.common.security.principal import Principal
from agentops.incidents.domain import incident_key
from agentops.incidents.models import ApprovalRequest, Incident, IncidentEvent, IncidentEvidence, IncidentReport
from agentops.incidents.service import IncidentService

MAX_TIMELINE_ROWS = 200
MAX_EVIDENCE_ROWS = 25
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>()#+!|~])")


def md(text: Any, limit: int = 1000) -> str:
    """Escape untrusted text (log lines, titles) for inline Markdown: no markup, links or HTML, one line."""
    value = " ".join(str(text if text is not None else "").split())
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return _MD_SPECIAL.sub(r"\\\1", value)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _duration(start: datetime | None, end: datetime | None) -> float | None:
    return round((end - start).total_seconds(), 1) if start and end else None


def _human(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m {secs}s" if hours else f"{minutes}m {secs}s"


def _action_text(action: str, parameters: dict[str, Any]) -> str:
    """An approved action as a short sentence ("Restart payment-service")."""
    service = parameters.get("service", "?")
    if action == "restart_demo_service":
        return f"Restart {service}"
    if action == "scale_deployment":
        return f"Scale {service} to {parameters.get('replicas', '?')} replicas"
    if action == "create_github_issue":
        return f"Open a GitHub issue in {parameters.get('repo', 'GitHub')}"
    return action.replace("_", " ")


_VERIFIED = re.compile(r"Recovery verified: (.+) healthy\.$")


def fix_steps(incident: Incident, approvals: list[ApprovalRequest]) -> list[str]:
    """How the incident was fixed, from the recorded decisions and executions only."""
    steps: list[str] = []
    for a in approvals:
        action = _action_text(a.action, a.parameters or {})
        by = a.decided_by or "?"
        note = f' ("{a.decision_comment}")' if a.decision_comment else ""
        if a.status == "executed":
            steps.append(f"{action}: approved by {by}{note}, executed {_iso(a.executed_at)}, succeeded.")
        elif a.status == "failed":
            error = str((a.execution_result or {}).get("error", "")).strip()
            steps.append(
                f"{action}: approved by {by}{note}, executed {_iso(a.executed_at)}, failed: {error or 'no detail'}."
            )
        elif a.status == "rejected":
            steps.append(f"{action}: rejected by {by}{note}; not executed.")
        elif a.status == "expired":
            steps.append(f"{action}: the approval expired without being used.")
        elif a.status in ("approved", "executing"):
            steps.append(f"{action}: approved by {by}{note}, not executed yet.")
        else:
            steps.append(f"{action}: waiting for a decision.")
    if incident.status == "RESOLVED":
        verified = _VERIFIED.search(incident.resolution_summary or "")
        if verified:
            steps.append(f"Recovery verified: {verified.group(1)} healthy.")
        elif not any(a.status == "executed" for a in approvals):
            steps.append(f"Resolved by hand: {incident.resolution_summary or 'no summary recorded'}")
    return steps


def build_structured(
    incident: Incident,
    timeline: list[IncidentEvent],
    evidence: list[IncidentEvidence],
    approvals: list[ApprovalRequest],
) -> dict[str, Any]:
    analysis = incident.ai_analysis or {}
    remediation = incident.suggested_remediation or {}
    primary = analysis.get("primary_hypothesis") or {}
    detected_after = _duration(incident.first_signal_at, incident.created_at)
    resolved_after = _duration(incident.created_at, incident.resolved_at)
    if analysis:
        root_cause = (
            f"{analysis.get('summary', '')} (AI analysis, confidence {analysis.get('confidence', 'n/a')}, "
            f"{analysis.get('confidence_level', 'unknown')})"
        )
    else:
        root_cause = "No AI root cause analysis is attached to this incident."
    outcome = (
        f"Resolved after {_human(resolved_after)}: {incident.resolution_summary or 'no resolution summary recorded'}"
        if incident.status == "RESOLVED"
        else f"Not resolved (status {incident.status})."
    )
    summary = (
        f"{incident.severity.capitalize()} incident affecting {', '.join(incident.affected_services) or 'no service'}"
        f", {'detected by rule ' + incident.rule_id if incident.rule_id else 'reported manually'}"
        f" at {_iso(incident.created_at)}. Root cause: {root_cause} Outcome: {outcome}"
    )
    return {
        "key": incident_key(incident.number),
        "title": incident.title,
        "severity": incident.severity,
        "status": incident.status,
        "affected_services": list(incident.affected_services),
        "rule_id": incident.rule_id,
        "created_at": _iso(incident.created_at),
        "resolved_at": _iso(incident.resolved_at),
        "time_to_detect_seconds": detected_after,
        "time_to_resolve_seconds": resolved_after,
        "executive_summary": summary,
        "root_cause": {
            "summary": analysis.get("summary"),
            "root_cause_service": analysis.get("root_cause_service"),
            "primary_hypothesis": primary or None,
            "alternative_hypotheses": analysis.get("alternative_hypotheses", []),
            "confidence": analysis.get("confidence"),
            "confidence_level": analysis.get("confidence_level"),
            "prompt_injection_detected": bool(analysis.get("prompt_injection_detected")),
        },
        "supporting_evidence": [
            {"evidence_id": e.get("evidence_id"), "relevance": e.get("relevance")} for e in analysis.get("evidence", [])
        ]
        + [
            {"evidence_id": f"incident_evidence:{e.id}", "kind": e.kind, "service": e.service, "summary": e.summary}
            for e in evidence[:MAX_EVIDENCE_ROWS]
        ],
        "remediation": {
            "proposed": remediation.get("actions", []),
            "approvals": [
                {
                    "approval_id": str(a.id),
                    "action": a.action,
                    "parameters": a.parameters,
                    "status": a.status,
                    "requested_by": a.requested_by,
                    "decided_by": a.decided_by,
                    "decided_at": _iso(a.decided_at),
                    "comment": a.decision_comment,
                    "executed_at": _iso(a.executed_at),
                    "result": a.execution_result,
                }
                for a in approvals
            ],
        },
        "resolution_outcome": outcome,
        "resolution_summary": incident.resolution_summary,
        "how_it_was_fixed": fix_steps(incident, approvals),
        "preventive_recommendations": list(analysis.get("recommended_next_steps", [])),
        "timeline": [
            {"occurred_at": _iso(e.occurred_at), "type": e.type, "actor": e.actor, "message": e.message}
            for e in timeline[-MAX_TIMELINE_ROWS:]
        ],
    }


def render_markdown(report: dict[str, Any], *, version: int, generated_at: datetime, generated_by: str) -> str:
    rc = report["root_cause"]
    lines = [
        f"# {report['key']}: {md(report['title'], 300)}",
        "",
        f"*Report version {version}, generated {generated_at.isoformat()} by {md(generated_by, 320)}.*",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Severity | {md(report['severity'])} |",
        f"| Status | {md(report['status'])} |",
        f"| Affected services | {md(', '.join(report['affected_services']) or '-')} |",
        f"| Detected by | {md(report['rule_id'] or 'manual report')} |",
        f"| Created | {report['created_at']} |",
        f"| Resolved | {report['resolved_at'] or '-'} |",
        f"| Time to detect | {_human(report['time_to_detect_seconds'])} |",
        f"| Time to resolve | {_human(report['time_to_resolve_seconds'])} |",
        "",
        "## Executive summary",
        "",
        md(report["executive_summary"], 3000),
        "",
        "## Affected services",
        "",
    ]
    lines += [f"- {md(s)}" for s in report["affected_services"]] or ["- none recorded"]
    lines += ["", "## Root cause analysis", ""]
    if rc["summary"]:
        primary = rc["primary_hypothesis"] or {}
        lines += [
            f"**Summary:** {md(rc['summary'], 2000)}",
            "",
            f"**Root cause service:** {md(rc['root_cause_service'] or 'undetermined')} · "
            f"**Confidence:** {rc['confidence']} ({md(rc['confidence_level'])})",
            "",
            f"**Primary hypothesis:** {md(primary.get('title'))} — {md(primary.get('description'), 2000)}",
            "",
        ]
        if rc["alternative_hypotheses"]:
            lines.append("**Alternative explanations:**")
            lines += [
                f"- {md(h.get('title'))} (likelihood {h.get('likelihood', 'n/a')}): {md(h.get('description'), 1000)}"
                for h in rc["alternative_hypotheses"]
            ]
            lines.append("")
        if rc["prompt_injection_detected"]:
            lines += ["> Warning: possible prompt-injection content was detected in the analysed data.", ""]
    else:
        lines += ["No AI root cause analysis is attached to this incident.", ""]
    lines += ["## Supporting evidence", ""]
    lines += [
        f"- `{md(e['evidence_id'], 200)}` {md(e.get('relevance') or e.get('summary'), 500)}"
        for e in report["supporting_evidence"]
    ] or ["- none recorded"]
    lines += ["", "## Remediation steps", ""]
    proposed = report["remediation"]["proposed"]
    approvals = report["remediation"]["approvals"]
    if proposed:
        lines.append("**Proposed by the AI agent (approval required):**")
        lines += [f"- {md(a.get('action'))} {md(a.get('parameters'))}: {md(a.get('rationale'), 500)}" for a in proposed]
        lines.append("")
    if approvals:
        lines += [
            "| Action | Parameters | Status | Requested by | Decided by | Executed |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {md(a['action'])} | {md(a['parameters'])} | {md(a['status'])} | {md(a['requested_by'])} "
            f"| {md(a['decided_by'] or '-')} | {a['executed_at'] or '-'} |"
            for a in approvals
        ]
        lines.append("")
    if not proposed and not approvals:
        lines += ["No remediation was proposed or executed.", ""]
    lines += ["## How it was fixed", ""]
    lines += [f"- {md(step, 600)}" for step in report.get("how_it_was_fixed", [])] or ["- No fix was recorded."]
    lines += [
        "",
        "## Resolution outcome",
        "",
        md(report["resolution_outcome"], 2000),
        "",
        "## Preventive recommendations",
        "",
    ]
    lines += [f"- {md(r, 500)}" for r in report["preventive_recommendations"]] or ["- No recommendations recorded."]
    lines += ["", "## Timeline", "", "| Time | Event | Actor | Details |", "|---|---|---|---|"]
    lines += [
        f"| {e['occurred_at']} | {md(e['type'])} | {md(e['actor'], 100)} | {md(e['message'], 300)} |"
        for e in report["timeline"]
    ]
    return "\n".join(lines) + "\n"


class ReportService:
    def __init__(
        self, session: AsyncSession, *, bus: EventBus, audit: AuditEmitter, clock: Callable[[], datetime] = utcnow
    ) -> None:
        self._session = session
        self._audit = audit
        self._clock = clock
        self._incidents = IncidentService(session, bus=bus, audit=audit, clock=clock)

    async def generate(self, actor: Principal, reference: str) -> IncidentReport:
        incident = await self._incidents.resolve(reference)
        repo = self._incidents.repository
        approvals = list(
            (
                await self._session.execute(
                    select(ApprovalRequest)
                    .where(ApprovalRequest.incident_id == incident.id)
                    .order_by(ApprovalRequest.requested_at)
                )
            ).scalars()
        )
        structured = build_structured(
            incident, await repo.timeline(incident.id), await repo.evidence(incident.id), approvals
        )
        version = (
            int(
                await self._session.scalar(
                    select(func.coalesce(func.max(IncidentReport.version), 0)).where(
                        IncidentReport.incident_id == incident.id
                    )
                )
                or 0
            )
            + 1
        )
        now = self._clock()
        report = IncidentReport(
            incident_id=incident.id,
            version=version,
            structured=structured,
            content_markdown=render_markdown(
                structured, version=version, generated_at=now, generated_by=actor.display_name
            ),
            generated_at=now,
            generated_by=actor.display_name,
        )
        self._session.add(report)
        repo.add_event(
            incident.id,
            "report_generated",
            actor.display_name,
            f"Incident report v{version} generated",
            {"version": version},
            occurred_at=now,
        )
        await self._audit.emit(
            "report.generate", principal=actor, resource_type="incident_report", resource_id=f"{incident.id}:v{version}"
        )
        await self._session.flush()
        return report

    async def versions(self, reference: str) -> list[IncidentReport]:
        incident = await self._incidents.resolve(reference)
        rows = await self._session.execute(
            select(IncidentReport)
            .where(IncidentReport.incident_id == incident.id)
            .order_by(IncidentReport.version.desc())
        )
        return list(rows.scalars())

    async def analysis(self, reference: str) -> dict[str, Any] | None:
        """The incident's current AI analysis (with its translations), for reports in another language."""
        return (await self._incidents.resolve(reference)).ai_analysis

    async def get(self, reference: str, version: int | None = None) -> IncidentReport:
        reports = await self.versions(reference)
        for report in reports:
            if version is None or report.version == version:
                return report
        raise NotFoundError(
            "No report has been generated for this incident" if version is None else "Report version not found"
        )


# -- PDF ---------------------------------------------------------------------------------------------
_PUNCTUATION = str.maketrans(
    {
        "\u2026": "...",  # ellipsis
        "\u2014": "-",  # em dash
        "\u2013": "-",  # en dash
        "\u201c": '"',
        "\u201d": '"',
        "\u2018": "'",
        "\u2019": "'",
        "\u00b7": "-",  # middle dot
        "\u2022": "-",  # bullet
        "\u2192": "->",
        "\u2265": ">=",
        "\u2264": "<=",
        "\u00a0": " ",  # no-break space
    }
)


def _pdf_text(value: Any, limit: int = 2000) -> str:
    """Core PDF fonts cover Latin-1 only: map common punctuation, replace anything else with '?'."""
    text = " ".join(str(value if value is not None else "").split()).translate(_PUNCTUATION)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text.encode("latin-1", "replace").decode("latin-1")


def render_pdf(report: dict[str, Any], *, version: int, generated_at: datetime, generated_by: str) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import WrapMode, XPos, YPos

    pdf = FPDF(format="A4")
    pdf.set_title(_pdf_text(f"{report['key']} incident report v{version}"))
    pdf.set_author("AgentOps")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    def heading(text: str, size: int = 13) -> None:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", size)
        pdf.multi_cell(0, 7, _pdf_text(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 10)

    def paragraph(text: Any, limit: int = 3000) -> None:
        pdf.multi_cell(0, 5, _pdf_text(text, limit), new_x=XPos.LMARGIN, new_y=YPos.NEXT, wrapmode=WrapMode.CHAR)

    def bullets(items: list[str]) -> None:
        for item in items:
            paragraph(f"- {item}", 1000)

    def table(rows: list[list[Any]], widths: tuple[int, ...], size: int = 9) -> None:
        pdf.set_font("Helvetica", "", size)
        with pdf.table(col_widths=widths, text_align="LEFT", wrapmode=WrapMode.CHAR) as grid:
            for row in rows:
                cells = grid.row()
                for value in row:
                    cells.cell(_pdf_text(value, 400))
        pdf.set_font("Helvetica", "", 10)

    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 8, _pdf_text(f"{report['key']}: {report['title']}", 300), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "I", 9)
    paragraph(f"Report version {version}, generated {generated_at.isoformat()} by {generated_by}.")
    pdf.set_font("Helvetica", "", 10)
    pdf.ln(2)
    table(
        [
            ["Field", "Value"],
            ["Severity", report["severity"]],
            ["Status", report["status"]],
            ["Affected services", ", ".join(report["affected_services"]) or "-"],
            ["Detected by", report["rule_id"] or "manual report"],
            ["Created", report["created_at"]],
            ["Resolved", report["resolved_at"] or "-"],
            ["Time to detect", _human(report["time_to_detect_seconds"])],
            ["Time to resolve", _human(report["time_to_resolve_seconds"])],
        ],
        (40, 140),
    )
    heading("Executive summary")
    paragraph(report["executive_summary"])
    heading("Affected services")
    bullets(report["affected_services"] or ["none recorded"])
    heading("Root cause analysis")
    rc = report["root_cause"]
    if rc["summary"]:
        primary = rc["primary_hypothesis"] or {}
        paragraph(f"Summary: {rc['summary']}")
        paragraph(
            f"Root cause service: {rc['root_cause_service'] or 'undetermined'}; "
            f"confidence {rc['confidence']} ({rc['confidence_level']})"
        )
        paragraph(f"Primary hypothesis: {primary.get('title')} - {primary.get('description')}")
        if rc["alternative_hypotheses"]:
            paragraph("Alternative explanations:")
            bullets(
                [
                    f"{h.get('title')} (likelihood {h.get('likelihood', 'n/a')}): {h.get('description')}"
                    for h in rc["alternative_hypotheses"]
                ]
            )
        if rc["prompt_injection_detected"]:
            paragraph("Warning: possible prompt-injection content was detected in the analysed data.")
    else:
        paragraph("No AI root cause analysis is attached to this incident.")
    heading("Supporting evidence")
    bullets(
        [f"{e['evidence_id']}: {e.get('relevance') or e.get('summary')}" for e in report["supporting_evidence"]]
        or ["none recorded"]
    )
    heading("Remediation steps")
    proposed, approvals = report["remediation"]["proposed"], report["remediation"]["approvals"]
    if proposed:
        paragraph("Proposed by the AI agent (approval required):")
        bullets([f"{a.get('action')} {a.get('parameters')}: {a.get('rationale', '')}" for a in proposed])
    if approvals:
        table(
            [["Action", "Parameters", "Status", "Decided by", "Executed"]]
            + [
                [a["action"], a["parameters"], a["status"], a["decided_by"] or "-", a["executed_at"] or "-"]
                for a in approvals
            ],
            (35, 50, 25, 35, 35),
        )
    if not proposed and not approvals:
        paragraph("No remediation was proposed or executed.")
    heading("How it was fixed")
    bullets(report.get("how_it_was_fixed") or ["No fix was recorded."])
    heading("Resolution outcome")
    paragraph(report["resolution_outcome"])
    heading("Preventive recommendations")
    bullets(report["preventive_recommendations"] or ["No recommendations recorded."])
    heading("Timeline")
    table(
        [["Time", "Event", "Actor", "Details"]]
        + [[e["occurred_at"], e["type"], e["actor"], e["message"]] for e in report["timeline"]],
        (38, 32, 30, 80),
        size=8,
    )
    return bytes(pdf.output())


# -- the report in another language (Markdown and PDF downloads) --------------------------------------------------
#: Unicode fonts looked up for PDFs in languages beyond Latin-1 (Turkish ğ, ş, ı). The incident-service image installs
#: DejaVu; without it the text falls back to the core font with those letters written in their closest Latin form.
UNICODE_FONTS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
)
_TURKISH_TO_LATIN = str.maketrans({"ğ": "g", "Ğ": "G", "ş": "s", "Ş": "S", "ı": "i", "İ": "I", "â": "a"})


def render_markdown_view(v: dict[str, Any]) -> str:
    lines = [f"# {md(v['title'], 300)}", "", f"*{md(v['meta'], 400)}*", "", "| Alan | Değer |", "|---|---|"]
    lines += [f"| {md(label)} | {md(value, 300)} |" for label, value in v["fields"]]
    for heading, kind, content in v["sections"]:
        lines += ["", f"## {heading}", ""]
        lines += [md(content, 3000)] if kind == "paragraph" else [f"- {md(item, 1000)}" for item in content]
    lines += ["", "## Zaman çizelgesi", "", "| Zaman | Olay | Kim | Ayrıntı |", "|---|---|---|---|"]
    lines += [f"| {md(a)} | {md(b)} | {md(c, 100)} | {md(d, 300)} |" for a, b, c, d in v["timeline"]]
    return "\n".join(lines) + "\n"


def render_pdf_view(v: dict[str, Any], *, fonts: tuple[tuple[str, str], ...] = UNICODE_FONTS) -> bytes:
    import os

    from fpdf import FPDF
    from fpdf.enums import WrapMode, XPos, YPos

    pdf = FPDF(format="A4")
    font = next(((regular, bold) for regular, bold in fonts if os.path.exists(regular) and os.path.exists(bold)), None)
    if font:
        pdf.add_font("Report", "", font[0])
        pdf.add_font("Report", "B", font[1])
        pdf.add_font("Report", "I", font[0])
        family = "Report"

        def text(value: Any, limit: int = 2000) -> str:
            plain = " ".join(str(value if value is not None else "").split())
            return plain if len(plain) <= limit else plain[: limit - 1] + "…"
    else:
        family = "Helvetica"

        def text(value: Any, limit: int = 2000) -> str:
            return _pdf_text(str(value if value is not None else "").translate(_TURKISH_TO_LATIN), limit)

    pdf.set_title(text(v["title"]))
    pdf.set_author("AgentOps")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    def paragraph(value: Any, limit: int = 3000) -> None:
        pdf.multi_cell(0, 5, text(value, limit), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT, wrapmode=WrapMode.WORD)

    def table(rows: list[list[Any]], widths: tuple[int, ...], size: int = 9) -> None:
        pdf.set_font(family, "", size)
        with pdf.table(col_widths=widths, text_align="LEFT", wrapmode=WrapMode.WORD) as grid:
            for row in rows:
                cells = grid.row()
                for value in row:
                    cells.cell(text(value, 400))
        pdf.set_font(family, "", 10)

    pdf.set_font(family, "B", 16)
    pdf.multi_cell(0, 8, text(v["title"], 300), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(family, "I", 9)
    paragraph(v["meta"])
    pdf.set_font(family, "", 10)
    pdf.ln(2)
    table([["Alan", "Değer"], *[[label, value] for label, value in v["fields"]]], (40, 140))
    for heading, kind, content in v["sections"]:
        pdf.ln(3)
        pdf.set_font(family, "B", 13)
        pdf.multi_cell(0, 7, text(heading), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font(family, "", 10)
        if kind == "paragraph":
            paragraph(content)
        else:
            for item in content:
                paragraph(f"- {item}", 1000)
    pdf.ln(3)
    pdf.set_font(family, "B", 13)
    pdf.multi_cell(0, 7, text("Zaman çizelgesi"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    table([["Zaman", "Olay", "Kim", "Ayrıntı"], *v["timeline"]], (38, 38, 34, 70))
    return bytes(pdf.output())
