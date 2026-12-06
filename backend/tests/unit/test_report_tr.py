"""The Turkish report download: wording from the recorded facts, the analysis translation, and a PDF either way."""

from __future__ import annotations

from datetime import UTC, datetime

from agentops.incidents import report_tr
from agentops.incidents.reports import render_markdown_view, render_pdf_view

REPORT = {
    "key": "INC-0059",
    "title": "Database connection failures in payment-service",
    "severity": "high",
    "status": "RESOLVED",
    "affected_services": ["payment-service"],
    "rule_id": "db_connection_failure",
    "created_at": "2026-12-06T02:33:53+00:00",
    "resolved_at": "2026-12-06T02:34:26+00:00",
    "time_to_detect_seconds": 2.0,
    "time_to_resolve_seconds": 33.0,
    "root_cause": {
        "summary": "payment-service cannot reach its database.",
        "confidence": 0.95,
        "primary_hypothesis": {"title": "DB down", "description": "d"},
    },
    "supporting_evidence": [{"evidence_id": "log:1", "relevance": "[ERROR] payment-service"}],
    "remediation": {
        "approvals": [
            {
                "action": "restart_demo_service",
                "parameters": {"service": "payment-service"},
                "status": "executed",
                "decided_by": "admin@agentops.local",
                "comment": None,
                "executed_at": "2026-12-06T02:34:15+00:00",
            }
        ]
    },
    "resolution_summary": 'Resolved by the AI agent after human approval: restart_demo_service {"service": "payment-service"} '
    "succeeded (approved by admin@agentops.local). Recovery verified: payment-service healthy.",
    "preventive_recommendations": ["Check the pool"],
    "timeline": [
        {
            "occurred_at": "2026-12-06T02:33:53+00:00",
            "type": "status_changed",
            "actor": "AI Agent Service",
            "message": "Status changed from OPEN to INVESTIGATING: AI investigation started",
        }
    ],
}
ANALYSIS = {
    "summary": "payment-service cannot reach its database.",
    "translations": {
        "tr": {
            "summary": "payment-service veritabanına ulaşamıyor.",
            "primary_hypothesis": {"title": "Veritabanı kapalı", "description": "a"},
            "recommended_next_steps": ["Havuzu kontrol edin"],
            "evidence": [{"relevance": "[ERROR] payment-service"}],
        }
    },
}
AT = datetime(2026, 12, 6, 2, 35, tzinfo=UTC)


def test_the_view_is_written_in_turkish() -> None:
    v = report_tr.view(REPORT, ANALYSIS, version=1, generated_at=AT, generated_by="AI Agent Service")
    sections = {heading: content for heading, _, content in v["sections"]}
    assert v["title"] == "INC-0059: payment-service veritabanı bağlantı hataları"
    assert sections["Özet"].startswith("payment-service servisini etkileyen yüksek önemde bir olay;")
    assert "Kök neden: payment-service veritabanına ulaşamıyor (yapay zekânın güveni %95)." in sections["Özet"]
    assert sections["Nasıl çözüldü"][0].startswith(
        "payment-service servisini yeniden başlat: admin@agentops.local onayladı"
    )
    assert sections["Nasıl çözüldü"][1] == "Toparlanma doğrulandı: payment-service sağlıklı."
    assert sections["Sonuç"].startswith("Tespitten 33 sn sonra çözüldü. Yapay zekâ ajanı, insan onayından sonra çözdü:")
    assert sections["Tekrarlanmaması için"] == ["Havuzu kontrol edin"]
    assert v["timeline"][0][1:] == ["Durum değişti", "yapay zekâ ajanı", "Açık → Yapay zekâ inceliyor"]
    assert "## Nasıl çözüldü" in render_markdown_view(v)


def test_the_pdf_falls_back_to_latin_letters_without_a_unicode_font() -> None:
    v = report_tr.view(REPORT, None, version=1, generated_at=AT, generated_by="AI Agent Service")
    assert render_pdf_view(v, fonts=(("/nonexistent.ttf", "/nonexistent-bold.ttf"),)).startswith(b"%PDF")
