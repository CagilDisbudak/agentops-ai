"""The incident report in Turkish, for the Markdown and PDF downloads.

The stored report is the English record. Its structured facts (severity, services, rule, times, decisions,
executions, resolution) are enough to write every section in Turkish; the AI's own text (root cause, hypotheses,
evidence relevance, recommendations) comes from the Turkish translation stored with the analysis, and stays English
when there is none. The wording follows the dashboard's Turkish catalog.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

SEVERITY = {"low": "Düşük", "medium": "Orta", "high": "Yüksek", "critical": "Kritik"}
STATUS = {
    "OPEN": "Açık",
    "INVESTIGATING": "Yapay zekâ inceliyor",
    "AWAITING_APPROVAL": "Karar bekleniyor",
    "RESOLVING": "Düzeltme uygulanıyor",
    "RESOLVED": "Çözüldü",
    "FAILED": "Mühendis gerekiyor",
}
RULES = {
    "http_5xx_rate": "Yüksek HTTP 5xx hata oranı",
    "service_unavailable": "Servis erişilemiyor",
    "db_connection_failure": "Veritabanı bağlantı hataları",
    "high_cpu": "Yüksek CPU kullanımı",
    "high_memory": "Yüksek bellek kullanımı",
    "high_latency": "Aşırı yanıt gecikmesi",
    "kafka_consumer_lag": "Kafka tüketici gecikmesi",
    "repeated_exceptions": "Tekrarlayan uygulama istisnaları",
}
_TITLES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^High HTTP 5xx error rate on ([a-z0-9-]+)$"), "{0} üzerinde yüksek HTTP 5xx hata oranı"),
    (re.compile(r"^([a-z0-9-]+) is unavailable$"), "{0} erişilemiyor"),
    (re.compile(r"^Database connection failures in ([a-z0-9-]+)$"), "{0} veritabanı bağlantı hataları"),
    (re.compile(r"^High CPU usage on ([a-z0-9-]+)$"), "{0} yüksek CPU kullanımı"),
    (re.compile(r"^High memory usage on ([a-z0-9-]+)$"), "{0} yüksek bellek kullanımı"),
    (re.compile(r"^Excessive response latency on ([a-z0-9-]+)$"), "{0} aşırı yanıt gecikmesi"),
    (re.compile(r"^Kafka consumer lag on ([a-z0-9-]+)$"), "{0} Kafka tüketici gecikmesi"),
]
_REPEATED = re.compile(r"^Repeated (\S+) in ([a-z0-9-]+)$")
ACTORS = {
    "detector": "dedektör",
    "system": "sistem",
    "AI Agent Service": "yapay zekâ ajanı",
    "MCP Server (approval checks)": "MCP sunucusu (onay denetimi)",
}
_VERIFIED = re.compile(r"Recovery verified: (.+) healthy\.$")
_AI_RESOLUTION = re.compile(
    r"^Resolved by the AI agent after human approval: (.+)\. Recovery verified: (.+) healthy\.$"
)


def title(text: str) -> str:
    """A detection rule's incident title in Turkish; manual titles are kept."""
    for pattern, template in _TITLES:
        if match := pattern.match(text):
            return template.format(match.group(1))
    if match := _REPEATED.match(text):
        return f"{match.group(2)} içinde tekrarlayan {match.group(1)}"
    return text


def action(name: str, parameters: dict[str, Any]) -> str:
    service = parameters.get("service", "?")
    if name == "restart_demo_service":
        return f"{service} servisini yeniden başlat"
    if name == "scale_deployment":
        return f"{service} servisini {parameters.get('replicas', '?')} kopya ile çalıştır"
    if name == "create_github_issue":
        return f"{parameters.get('repo', 'GitHub')} deposunda GitHub issue aç"
    return name.replace("_", " ")


def actor(name: str | None) -> str:
    return ACTORS.get(name or "", name or "?")


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 1:
        return "<1 sn"
    total = round(seconds)
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} sa {minutes} dk"
    return f"{minutes} dk {secs} sn" if minutes else f"{secs} sn"


def when(iso: str | None) -> str:
    if not iso:
        return "-"
    try:
        # Stored in UTC; said so, since readers are in other time zones.
        return datetime.fromisoformat(iso).astimezone(UTC).strftime("%d.%m.%Y %H:%M:%S UTC")
    except ValueError:
        return iso


def confidence_words(value: float) -> str:
    if value >= 0.85:
        return "Çok olası"
    if value >= 0.65:
        return "Olası"
    if value >= 0.4:
        return "Mümkün"
    return "Belirsiz"


def resolution(summary: str | None) -> str:
    """The AI agent's resolution summary in Turkish; a person's own summary is kept as written."""
    if not summary:
        return ""
    match = _AI_RESOLUTION.match(summary)
    if not match:
        return summary
    parts = []
    for part in match.group(1).split("; "):
        one = re.match(r"^([a-z_]+) (\{.*?\}) succeeded \(approved by (.+)\)$", part)
        if not one:
            parts.append(part)
            continue
        try:
            params = json.loads(one.group(2))
        except ValueError:
            parts.append(part)
            continue
        parts.append(f"{action(one.group(1), params)} ({one.group(3)} onayladı)")
    return (
        f"Yapay zekâ ajanı, insan onayından sonra çözdü: {'; '.join(parts)}. "
        f"Toparlanma doğrulandı: {match.group(2)} sağlıklı."
    )


def fix_steps(report: dict[str, Any]) -> list[str]:
    """How the incident was fixed, from the recorded decisions and executions (the Turkish "Nasıl çözüldü")."""
    steps: list[str] = []
    approvals = report.get("remediation", {}).get("approvals", [])
    for a in approvals:
        text = action(a.get("action", ""), a.get("parameters") or {})
        by = actor(a.get("decided_by"))
        comment = a.get("comment")
        note = f" (“{comment}”)" if comment and "@" in str(a.get("decided_by") or "") else ""
        status = a.get("status")
        if status == "executed":
            steps.append(
                f"{text}: {by} onayladı{note}, {when(a.get('executed_at'))} tarihinde çalıştırıldı, başarılı oldu."
            )
        elif status == "failed":
            error = str((a.get("result") or {}).get("error", "") or "ayrıntı yok")
            ran = f"{when(a.get('executed_at'))} tarihinde çalıştırıldı"
            steps.append(f"{text}: {by} onayladı{note}, {ran}, başarısız oldu: {error}.")
        elif status == "rejected":
            steps.append(f"{text}: {by} reddetti{note}; çalıştırılmadı.")
        elif status == "expired":
            steps.append(f"{text}: onay kullanılmadan süresi doldu.")
        elif status in ("approved", "executing"):
            steps.append(f"{text}: {by} onayladı{note}, henüz çalıştırılmadı.")
        else:
            steps.append(f"{text}: karar bekleniyor.")
    if report.get("status") == "RESOLVED":
        summary = report.get("resolution_summary") or ""
        verified = _VERIFIED.search(summary)
        if verified:
            steps.append(f"Toparlanma doğrulandı: {verified.group(1)} sağlıklı.")
        elif not any(a.get("status") == "executed" for a in approvals):
            steps.append(f"Elle çözüldü: {summary or 'özet kaydedilmemiş'}")
    return steps


_EVENTS = {
    "created": "Tespit edildi",
    "status_changed": "Durum değişti",
    "analysis_ready": "Yapay zekâ analizi hazır",
    "approval_requested": "Onay istendi",
    "approval_approved": "Düzeltme onaylandı",
    "approval_rejected": "Düzeltme reddedildi",
    "approval_expired": "Onayın süresi doldu",
    "approval_cancelled": "Onay iptal edildi",
    "remediation_started": "Düzeltme çalıştırılıyor",
    "remediation_executed": "Düzeltme başarılı",
    "remediation_failed": "Düzeltme başarısız",
    "signal_correlated": "İlgili sinyal",
    "signal_repeated": "Sinyal tekrarlandı",
    "severity_changed": "Önem derecesi yükseldi",
    "condition_cleared": "Normale döndü",
    "report_generated": "Rapor oluşturuldu",
    "comment": "Yorum",
}


def event_detail(event: dict[str, Any]) -> str:
    """The detail column of a timeline row: a person's words as written, the platform's English messages replaced by
    what the event type already says."""
    kind, message, who = event.get("type", ""), str(event.get("message", "")), str(event.get("actor", ""))
    if kind == "comment" or (kind in ("approval_approved", "approval_rejected", "status_changed") and "@" in who):
        return message.split(": ", 1)[1] if ": " in message and kind != "comment" else message
    if kind == "status_changed":
        moved = re.match(r"^Status changed from (\w+) to (\w+)", message)
        if moved:
            return f"{STATUS.get(moved.group(1), moved.group(1))} → {STATUS.get(moved.group(2), moved.group(2))}"
    if kind == "created":
        rule = re.match(r"^Incident detected by rule (\w+)", message)
        return RULES.get(rule.group(1), rule.group(1)) if rule else ""
    if kind in ("approval_requested", "remediation_started"):
        found = re.search(r"([a-z_]+) (\{.*\})", message)
        if found:
            try:
                return action(found.group(1), json.loads(found.group(2)))
            except ValueError:
                return ""
    if kind == "remediation_failed":
        return message.split(": ", 1)[1] if ": " in message else ""
    return ""


def view(
    report: dict[str, Any], analysis: dict[str, Any] | None, *, version: int, generated_at: datetime, generated_by: str
) -> dict[str, Any]:
    """Every part of the report in Turkish, ready for the Markdown and PDF renderers."""
    translation = ((analysis or {}).get("translations") or {}).get("tr") or {}
    rc = report.get("root_cause") or {}
    # Use the translation only for the analysis the report quotes.
    same = bool(translation) and (analysis or {}).get("summary") == rc.get("summary")
    cause = (translation.get("summary") if same else None) or rc.get("summary")
    primary_tr = (translation.get("primary_hypothesis") if same else None) or rc.get("primary_hypothesis") or {}
    alternatives_tr = translation.get("alternative_hypotheses") if same else None
    alternatives = rc.get("alternative_hypotheses") or []
    recommendations = report.get("preventive_recommendations") or []
    if same and len(translation.get("recommended_next_steps") or []) == len(recommendations):
        recommendations = translation["recommended_next_steps"]
    evidence_tr = translation.get("evidence") or [] if same else []

    services = report.get("affected_services") or []
    severity = SEVERITY.get(str(report.get("severity")), str(report.get("severity")))
    rule = report.get("rule_id")
    detection = f"“{RULES.get(rule, rule)}” kuralıyla tespit edildi" if rule else "elle bildirildi"
    confidence = rc.get("confidence")
    confidence_text = f"yapay zekânın güveni %{round(confidence * 100)}" if isinstance(confidence, int | float) else ""
    noun = "servisini" if len(services) == 1 else "servislerini"
    summary = (
        f"{', '.join(services) or 'hiçbir'} {noun} etkileyen {severity.lower()} önemde bir olay; "
        f"{when(report.get('created_at'))} tarihinde {detection}. "
        + (
            f"Kök neden: {str(cause).rstrip('.')} ({confidence_text})."
            if cause
            else "Yapay zekâ kök neden analizi eklenmemiş."
        )
    )
    if report.get("status") == "RESOLVED":
        took = duration(report.get("time_to_resolve_seconds"))
        outcome = f"Tespitten {took} sonra çözüldü. {resolution(report.get('resolution_summary'))}".strip()
    else:
        outcome = f"Henüz çözülmedi (durum: {STATUS.get(str(report.get('status')), report.get('status'))})."

    evidence_rows = []
    analysis_evidence = [e for e in report.get("supporting_evidence", []) if "relevance" in e]
    for i, e in enumerate(analysis_evidence):
        text = (evidence_tr[i].get("relevance") if i < len(evidence_tr) else None) or e.get("relevance")
        evidence_rows.append(f"{e.get('evidence_id')}: {text}")
    evidence_rows += [
        f"{e.get('evidence_id')}: {e.get('summary')}"
        for e in report.get("supporting_evidence", [])
        if "relevance" not in e
    ]

    root: list[str] = []
    if rc.get("summary"):
        root = [
            f"Özet: {cause}",
            f"Kök neden servisi: {rc.get('root_cause_service') or 'belirlenemedi'} · "
            f"Güven: %{round((confidence or 0) * 100)} ({confidence_words(confidence or 0)})",
            f"Ana hipotez: {primary_tr.get('title')} — {primary_tr.get('description')}",
        ]
        for i, h in enumerate(alternatives):
            tr_h = alternatives_tr[i] if alternatives_tr and i < len(alternatives_tr) else h
            likelihood = h.get("likelihood")
            root.append(
                f"Diğer olası açıklama: {tr_h.get('title')}"
                + (f" (olasılık %{round(likelihood * 100)})" if isinstance(likelihood, int | float) else "")
                + f": {tr_h.get('description')}"
            )
        if rc.get("prompt_injection_detected"):
            root.append("Uyarı: incelenen veride olası prompt injection içeriği tespit edildi.")
    else:
        root = ["Bu olaya yapay zekâ kök neden analizi eklenmemiş."]

    return {
        "title": f"{report.get('key')}: {title(str(report.get('title', '')))}",
        "meta": (
            f"Rapor sürümü {version}; {generated_at.astimezone(UTC):%d.%m.%Y %H:%M} UTC tarihinde "
            f"{actor(generated_by)} oluşturdu."
        ),
        "fields": [
            ("Önem", severity),
            ("Durum", STATUS.get(str(report.get("status")), str(report.get("status")))),
            ("Etkilenen servisler", ", ".join(services) or "-"),
            ("Tespit eden", RULES.get(rule, rule) if rule else "elle bildirildi"),
            ("Açılış", when(report.get("created_at"))),
            ("Çözüm", when(report.get("resolved_at"))),
            ("Tespit süresi", duration(report.get("time_to_detect_seconds"))),
            ("Çözüm süresi", duration(report.get("time_to_resolve_seconds"))),
        ],
        "sections": [
            ("Özet", "paragraph", summary),
            ("Nasıl çözüldü", "bullets", fix_steps(report) or ["Kayıtlı bir düzeltme yok."]),
            ("Sonuç", "paragraph", outcome),
            ("Kök neden analizi", "bullets", root),
            ("Destekleyici kanıtlar", "bullets", evidence_rows or ["Kayıtlı kanıt yok."]),
            ("Tekrarlanmaması için", "bullets", recommendations or ["Kayıtlı öneri yok."]),
        ],
        "timeline": [
            [
                when(e.get("occurred_at")),
                _EVENTS.get(str(e.get("type")), str(e.get("type"))),
                actor(e.get("actor")),
                event_detail(e),
            ]
            for e in report.get("timeline", [])
        ],
    }
