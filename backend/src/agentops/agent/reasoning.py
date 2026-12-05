"""Deterministic reasoners behind the mock LLM provider.

They read only the evidence the workflow collected (``ReasoningContext.data``) and apply explicit
diagnostic rules, so every hypothesis cites real evidence IDs and results are reproducible.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agentops.agent.localize import LocalizedText
from agentops.agent.schemas import (
    ActionName,
    EvidenceRef,
    Hypothesis,
    ProposedAction,
    RemediationPlan,
    RootCauseAnalysis,
)
from agentops.contracts.events import RiskLevel
from agentops.llm.base import ChatMessage, ChatResult, ReasoningContext, TokenUsage, ToolCall, ToolSpec

_DB = re.compile(
    r"database connection|could not connect to (the )?(server|database)|connection pool|"
    r"too many connections|database=error",
    re.I,
)
_CRASH = re.compile(r"fatal error|terminating unexpectedly|segmentation fault|out of memory", re.I)
_UPSTREAM = re.compile(r"call to ([a-z0-9-]+) (failed|returned http 5\d\d|timed out)", re.I)
_UNHANDLED = re.compile(r"unhandled exception", re.I)


@dataclass
class Finding:
    category: str
    service: str
    evidence_ids: list[str] = field(default_factory=list)
    detail: str = ""


CATEGORY_ORDER = ["crash", "database", "consumer_lag", "cpu", "application_error", "latency", "dependency"]

TEMPLATES: dict[str, dict[str, Any]] = {
    "crash": {
        "title": "{service} process crashed",
        "description": "{service} is unreachable and its last logs show a fatal error, so the process exited "
        "and is no longer serving traffic.",
        "alternatives": [
            (
                "Container stopped or killed by the orchestrator",
                "The process may have been stopped externally (e.g. OOM kill) rather than failing on its own.",
            )
        ],
        "steps": [
            "Restart {service} and confirm readiness returns 200.",
            "Inspect the fatal error preceding the exit before restarting repeatedly.",
        ],
    },
    "database": {
        "title": "{service} cannot connect to its database",
        "description": "{service} logs repeated database connection failures and its readiness check reports "
        "the database as failing; requests that need the database fail.",
        "alternatives": [
            (
                "Database server outage",
                "The PostgreSQL server itself may be down; this would affect every service that uses it.",
            ),
            ("Connection pool exhausted", "Connections may be leaking so the pool cannot open new ones."),
        ],
        "steps": [
            "Check whether other services using the same database are healthy.",
            "Restart {service} to rebuild its connection pool if the database is healthy.",
            "Verify readiness and the 5xx rate after remediation.",
        ],
    },
    "consumer_lag": {
        "title": "{service} Kafka consumer has stalled",
        "description": "The consumer group of {service} is falling behind while the service is otherwise "
        "healthy, which indicates the consumer stopped fetching.",
        "alternatives": [
            (
                "Processing slower than the produce rate",
                "Lag can also grow when each message takes longer to process than messages arrive.",
            )
        ],
        "steps": ["Confirm the lag grows linearly with traffic.", "Restart {service} to resume consumption."],
    },
    "cpu": {
        "title": "CPU saturation in {service}",
        "description": "{service} is using more than its CPU budget; latency and errors follow from CPU starvation.",
        "alternatives": [("Traffic spike", "A surge in requests could saturate CPU without a defect.")],
        "steps": [
            "Compare request rate with CPU usage.",
            "Restart {service} if a runaway task is suspected.",
        ],
    },
    "application_error": {
        "title": "Application defect in {service}",
        "description": "{service} raises the same unhandled exception repeatedly while processing requests.",
        "alternatives": [("Bad input from a client", "A specific request pattern may trigger the defect.")],
        "steps": [
            "Group the exceptions by type and request path.",
            "Open a tracking issue with the stack traces.",
        ],
    },
    "latency": {
        "title": "Latency regression in {service}",
        "description": "{service} responds slower than its p95 latency objective.",
        "alternatives": [("Slow dependency", "A downstream dependency may be slow.")],
        "steps": ["Check dependencies' latency.", "Restart {service} if no resource pressure explains it."],
    },
    "dependency": {
        "title": "Failure propagated from {service}",
        "description": "Callers report failed requests to {service}, so the fault most likely originates there.",
        "alternatives": [("Network problem between services", "Connectivity issues could explain failed calls.")],
        "steps": ["Investigate {service} health and logs."],
    },
}


#: Turkish wording of TEMPLATES, same keys and order. Used by the deterministic translation step (``localize``).
TEMPLATES_TR: dict[str, dict[str, Any]] = {
    "crash": {
        "title": "{service} süreci çöktü",
        "description": "{service} erişilemiyor ve son logları ölümcül bir hata gösteriyor; süreç sonlandı ve artık "
        "istekleri karşılamıyor.",
        "alternatives": [
            (
                "Konteyner orkestratör tarafından durduruldu ya da sonlandırıldı",
                "Süreç kendi kendine çökmek yerine dışarıdan durdurulmuş olabilir (ör. bellek yetersizliği nedeniyle).",
            )
        ],
        "steps": [
            "{service} servisini yeniden başlatın ve hazırlık kontrolünün 200 döndüğünü doğrulayın.",
            "Tekrar tekrar yeniden başlatmadan önce sonlanmadan hemen önceki ölümcül hatayı inceleyin.",
        ],
    },
    "database": {
        "title": "{service} veritabanına bağlanamıyor",
        "description": "{service} art arda veritabanı bağlantı hataları kaydediyor ve hazırlık kontrolü veritabanını "
        "hatalı gösteriyor; veritabanı gerektiren istekler başarısız oluyor.",
        "alternatives": [
            (
                "Veritabanı sunucusu kesintisi",
                "PostgreSQL sunucusunun kendisi çökmüş olabilir; bu durumda onu kullanan bütün servisler etkilenir.",
            ),
            ("Bağlantı havuzu tükendi", "Bağlantılar sızdırılıyor olabilir; bu yüzden havuz yeni bağlantı açamıyor."),
        ],
        "steps": [
            "Aynı veritabanını kullanan diğer servislerin sağlıklı olup olmadığını kontrol edin.",
            "Veritabanı sağlıklıysa bağlantı havuzunu yeniden kurmak için {service} servisini yeniden başlatın.",
            "Düzeltmeden sonra hazırlık kontrolünü ve 5xx oranını doğrulayın.",
        ],
    },
    "consumer_lag": {
        "title": "{service} Kafka tüketicisi takıldı",
        "description": "{service} tüketici grubu geride kalıyor ama servis başka açılardan sağlıklı; bu, tüketicinin "
        "mesaj çekmeyi bıraktığını gösteriyor.",
        "alternatives": [
            (
                "İşleme hızı mesaj üretim hızının altında",
                "Her mesajın işlenmesi mesajların gelme hızından uzun sürdüğünde de gecikme büyüyebilir.",
            )
        ],
        "steps": [
            "Gecikmenin trafikle doğrusal olarak arttığını doğrulayın.",
            "Tüketimi sürdürmek için {service} servisini yeniden başlatın.",
        ],
    },
    "cpu": {
        "title": "{service} için CPU doygunluğu",
        "description": "{service} CPU bütçesinin üzerinde kaynak kullanıyor; gecikme ve hatalar CPU yetersizliğinden "
        "kaynaklanıyor.",
        "alternatives": [("Trafik artışı", "İsteklerdeki ani bir artış, bir hata olmadan da CPU'yu doyurabilir.")],
        "steps": [
            "İstek oranını CPU kullanımıyla karşılaştırın.",
            "Kontrolden çıkmış bir görevden şüpheleniliyorsa {service} servisini yeniden başlatın.",
        ],
    },
    "application_error": {
        "title": "{service} içinde uygulama hatası",
        "description": "{service} istekleri işlerken aynı yakalanmamış istisnayı tekrar tekrar fırlatıyor.",
        "alternatives": [("Bir istemciden gelen hatalı girdi", "Belirli bir istek kalıbı hatayı tetikliyor olabilir.")],
        "steps": [
            "İstisnaları türüne ve istek yoluna göre gruplayın.",
            "Yığın izleriyle bir takip kaydı (issue) açın.",
        ],
    },
    "latency": {
        "title": "{service} için gecikme artışı",
        "description": "{service} p95 gecikme hedefinden daha yavaş yanıt veriyor.",
        "alternatives": [("Yavaş bağımlılık", "Aşağı akıştaki bir bağımlılık yavaş olabilir.")],
        "steps": [
            "Bağımlılıkların gecikmesini kontrol edin.",
            "Kaynak baskısı bunu açıklamıyorsa {service} servisini yeniden başlatın.",
        ],
    },
    "dependency": {
        "title": "{service} kaynaklı yayılan arıza",
        "description": "Çağıran servisler {service} servisine yapılan isteklerin başarısız olduğunu bildiriyor; arıza "
        "büyük olasılıkla orada başlıyor.",
        "alternatives": [("Servisler arasında ağ sorunu", "Bağlantı sorunları başarısız çağrıları açıklayabilir.")],
        "steps": ["{service} servisinin sağlığını ve loglarını inceleyin."],
    },
}

#: Fixed sentences outside TEMPLATES, as (English, Turkish). ``{desc}``, ``{title}`` are translated recursively.
PHRASES_TR: list[tuple[str, str]] = [
    ("{desc} Callers affected: {callers}.", "{desc} Etkilenen çağıran servisler: {callers}."),
    (
        "{title}; a restart clears the failed in-process state (connection pool, stalled consumer, runaway task) "
        "as described in the runbook.",
        "{title}; runbook'ta anlatıldığı gibi yeniden başlatma, süreç içindeki bozulmuş durumu (bağlantı havuzu, "
        "takılmış tüketici, kontrolden çıkmış görev) temizler.",
    ),
    (
        "{service} is unavailable for a few seconds while it restarts; in-flight requests fail and callers retry.",
        "{service} yeniden başlarken birkaç saniye erişilemez; o sırada işlenen istekler başarısız olur ve çağıranlar "
        "yeniden dener.",
    ),
    (
        "Restart {service} after approval and verify recovery.",
        "Onaydan sonra {service} servisini yeniden başlatın ve toparlandığını doğrulayın.",
    ),
    ("No automated action is recommended; investigate manually.", "Otomatik bir eylem önerilmiyor; elle inceleyin."),
    (
        "A restart is not destructive; if the service fails to come back, escalate to its owner.",
        "Yeniden başlatma yıkıcı değildir; servis geri gelmezse sahibine iletin.",
    ),
    ("{service} readiness returns 200", "{service} hazırlık kontrolü 200 döndürür"),
    ("5xx rate returns below 1 %", "5xx oranı %1'in altına iner"),
    ("No new error logs for five minutes", "Beş dakika boyunca yeni hata logu yok"),
    (
        "Track the defect so it is fixed in code, not only mitigated.",
        "Hatanın yalnızca hafifletilmeyip kodda düzeltilmesi için takibe alın.",
    ),
    ("No runtime impact.", "Çalışan sisteme etkisi yok."),
    (
        "The evidence does not identify a root cause for '{quoted}'.",
        "Kanıtlar '{quoted}' için bir kök neden belirlemiyor.",
    ),
    ("Insufficient evidence", "Yetersiz kanıt"),
    (
        "No collected log, status or metric explains the symptoms.",
        "Toplanan hiçbir log, durum ya da metrik belirtileri açıklamıyor.",
    ),
    ("Detection signal", "Tespit sinyali"),
    ("Supporting evidence", "Destekleyici kanıt"),
    ("Detection evidence ({kind})", "Tespit kanıtı ({kind})"),
    ("Collect more logs around the detection time.", "Tespit zamanı civarında daha fazla log toplayın."),
    ("Escalate to the service owner.", "Servis sahibine iletin."),
]


def _findings(evidence: list[dict[str, Any]]) -> list[Finding]:
    found: dict[tuple[str, str], Finding] = {}

    def note(category: str, service: str | None, evidence_id: str, detail: str = "") -> None:
        if not service:
            return
        finding = found.setdefault((category, service), Finding(category, service, detail=detail))
        if evidence_id not in finding.evidence_ids:
            finding.evidence_ids.append(evidence_id)

    for e in evidence:
        text = f"{e.get('summary', '')} {e.get('content', '')}"
        service = e.get("service")
        kind = e.get("kind")
        data = e.get("data") or {}
        if kind in ("log", "incident", "status"):
            if _CRASH.search(text):
                note("crash", service, e["id"])
            if _DB.search(text):
                note("database", service, e["id"])
            if _UNHANDLED.search(text):
                note("application_error", service, e["id"])
            for target, _ in _UPSTREAM.findall(text):
                note("dependency", target.lower(), e["id"])
        if kind == "status":
            latest = data.get("latest") or {}
            if data.get("status") == "down":
                note("crash", service, e["id"])
            if (latest.get("cpu_percent") or 0) > 85:
                note("cpu", service, e["id"])
            if (latest.get("consumer_lag") or 0) > 100:
                note("consumer_lag", service, e["id"])
            if (latest.get("latency_p95_ms") or 0) > 1500:
                note("latency", service, e["id"])
        if kind in ("metric", "incident"):
            metric = data.get("metric") or data.get("rule_id") or ""
            value = data.get("latest", data.get("value")) or 0
            if "cpu" in metric and value > 85:
                note("cpu", service, e["id"])
            if "lag" in metric and value > 100:
                note("consumer_lag", service, e["id"])
            if "latency" in metric and value > 1500:
                note("latency", service, e["id"])
    return list(found.values())


def _rank(findings: list[Finding]) -> list[Finding]:
    direct = {f.service for f in findings if f.category != "dependency"}
    # A dependency finding is only primary when the dependency shows no direct symptom of its own.
    filtered = [f for f in findings if f.category != "dependency" or f.service not in direct]
    return sorted(filtered, key=lambda f: (CATEGORY_ORDER.index(f.category), -len(f.evidence_ids)))


def _hypothesis(finding: Finding, likelihood: float) -> Hypothesis:
    template = TEMPLATES[finding.category]
    return Hypothesis(
        title=template["title"].format(service=finding.service),
        description=template["description"].format(service=finding.service),
        likelihood=round(likelihood, 2),
        supporting_evidence_ids=finding.evidence_ids[:8],
    )


def investigation_step(
    context: ReasoningContext, _: list[ChatMessage], __: type | None, tools: list[ToolSpec] | None
) -> ChatResult:
    """Ask for logs/status of focus services that have no evidence yet; stop when coverage is complete."""
    available = {t.name for t in tools or []}
    have_logs = set(context.data.get("services_with_logs", []))
    have_status = set(context.data.get("services_with_status", []))
    calls: list[ToolCall] = []
    for service in context.data.get("focus_services", []):
        if service not in have_status and "get_service_status" in available:
            calls.append(ToolCall(f"call_status_{service}", "get_service_status", {"service": service}))
        if service not in have_logs and "search_application_logs" in available:
            calls.append(
                ToolCall(
                    f"call_logs_{service}",
                    "search_application_logs",
                    {"service": service, "levels": ["WARNING", "ERROR", "CRITICAL"], "minutes": 30},
                )
            )
    if calls:
        return ChatResult("Collecting missing evidence for the focus services.", calls, TokenUsage())
    return ChatResult("The collected evidence covers all focus services.", [], TokenUsage())


def root_cause(
    context: ReasoningContext, _: list[ChatMessage], __: type | None, ___: list[ToolSpec] | None
) -> RootCauseAnalysis:
    evidence: list[dict[str, Any]] = context.data.get("evidence", [])
    incident: dict[str, Any] = context.data.get("incident", {})
    ranked = _rank(_findings(evidence))
    documents = [e for e in evidence if e.get("kind") == "document"]
    injection = any(e.get("flagged") for e in evidence)
    if not ranked:
        fallback = [e["id"] for e in evidence if e.get("kind") in ("incident", "status")][:5] or [evidence[0]["id"]]
        service = (incident.get("affected_services") or [None])[0]
        return RootCauseAnalysis(
            summary=f"The evidence does not identify a root cause for '{incident.get('title', 'the incident')}'.",
            root_cause_service=service,
            primary_hypothesis=Hypothesis(
                title="Insufficient evidence",
                description="No collected log, status or metric explains the symptoms.",
                likelihood=0.25,
                supporting_evidence_ids=fallback,
            ),
            confidence=0.25,
            evidence=[EvidenceRef(evidence_id=i, relevance="Detection signal") for i in fallback],
            recommended_next_steps=[
                "Collect more logs around the detection time.",
                "Escalate to the service owner.",
            ],
            prompt_injection_detected=injection,
        )
    primary = ranked[0]
    runbook_match = any(
        primary.category.replace("_", " ") in f"{d.get('summary')} {d.get('content')}".lower()
        or TEMPLATES[primary.category]["title"].split()[0].lower() in str(d.get("summary")).lower()
        for d in documents
    )
    corroborated = len({e.get("kind") for e in evidence if e["id"] in primary.evidence_ids})
    confidence = min(
        0.95,
        0.45 + 0.07 * min(len(primary.evidence_ids), 5) + 0.08 * (corroborated - 1) + (0.08 if runbook_match else 0.0),
    )
    alternatives = [_hypothesis(f, max(0.05, round((1 - confidence) * 0.6, 2))) for f in ranked[1:3]]
    for title, description in TEMPLATES[primary.category]["alternatives"]:
        if len(alternatives) >= 3:
            break
        alternatives.append(
            Hypothesis(title=title, description=description, likelihood=max(0.05, round((1 - confidence) * 0.4, 2)))
        )
    cited = primary.evidence_ids[:8] + [d["id"] for d in documents[:2]]
    relevance = {e["id"]: e.get("summary", "") for e in evidence}
    callers = sorted(
        {
            str(e.get("service"))
            for e in evidence
            if e.get("kind") == "log"
            and e.get("service")
            and e.get("service") != primary.service
            and _UPSTREAM.search(str(e.get("content")))
        }
    )
    impact = f" Callers affected: {', '.join(callers)}." if callers else ""
    return RootCauseAnalysis(
        summary=TEMPLATES[primary.category]["description"].format(service=primary.service) + impact,
        root_cause_service=primary.service,
        primary_hypothesis=_hypothesis(primary, confidence),
        alternative_hypotheses=alternatives,
        confidence=round(confidence, 2),
        evidence=[
            EvidenceRef(evidence_id=i, relevance=str(relevance.get(i, ""))[:200] or "Supporting evidence")
            for i in cited
        ],
        recommended_next_steps=[s.format(service=primary.service) for s in TEMPLATES[primary.category]["steps"]],
        prompt_injection_detected=injection,
    )


def remediation(
    context: ReasoningContext, _: list[ChatMessage], __: type | None, ___: list[ToolSpec] | None
) -> RemediationPlan:
    analysis = RootCauseAnalysis.model_validate(context.data["analysis"])
    service = analysis.root_cause_service
    title = analysis.primary_hypothesis.title.lower()
    actions: list[ProposedAction] = []
    if service and analysis.confidence >= 0.4 and "insufficient" not in title:
        actions.append(
            ProposedAction(
                action=ActionName.RESTART_DEMO_SERVICE,
                parameters={"service": service},
                rationale=f"{analysis.primary_hypothesis.title}; a restart clears the failed in-process state "
                "(connection pool, stalled consumer, runaway task) as described in the runbook.",
                expected_impact=(
                    f"{service} is unavailable for a few seconds while it restarts; "
                    "in-flight requests fail and callers retry."
                ),
                risk_level=RiskLevel.MEDIUM,
            )
        )
    if "defect" in title:
        actions.append(
            ProposedAction(
                action=ActionName.CREATE_GITHUB_ISSUE,
                parameters={"title": f"{analysis.primary_hypothesis.title}", "body": analysis.summary[:1000]},
                rationale="Track the defect so it is fixed in code, not only mitigated.",
                expected_impact="No runtime impact.",
                risk_level=RiskLevel.LOW,
            )
        )
    return RemediationPlan(
        summary=(
            f"Restart {service} after approval and verify recovery."
            if actions
            else "No automated action is recommended; investigate manually."
        ),
        actions=actions,
        rollback_plan="A restart is not destructive; if the service fails to come back, escalate to its owner.",
        verification_steps=[
            f"{service} readiness returns 200",
            "5xx rate returns below 1 %",
            "No new error logs for five minutes",
        ]
        if service
        else [],
    )


# -- deterministic translation ----------------------------------------------------------------------------
def _phrase_pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{\w+\})", template)
    regex = ""
    for part in parts:
        if re.fullmatch(r"\{\w+\}", part):
            name = part[1:-1]
            regex += f"(?P<{name}>[a-z0-9-]+)" if name == "service" else f"(?P<{name}>.+?)"
        else:
            regex += re.escape(part)
    return re.compile(regex)


def _phrase_table() -> list[tuple[re.Pattern[str], str]]:
    pairs = list(PHRASES_TR)
    for category, english in TEMPLATES.items():
        turkish = TEMPLATES_TR[category]
        pairs += [(english["title"], turkish["title"]), (english["description"], turkish["description"])]
        for (en_title, en_text), (tr_title, tr_text) in zip(
            english["alternatives"], turkish["alternatives"], strict=True
        ):
            pairs += [(en_title, tr_title), (en_text, tr_text)]
        pairs += list(zip(english["steps"], turkish["steps"], strict=True))
    return [(_phrase_pattern(en), tr) for en, tr in pairs]


_PHRASES_TR = _phrase_table()
#: Placeholders whose captured text is itself a sentence from the tables (translated recursively).
_NESTED = {"desc", "title"}


def translate_tr(text: str) -> str:
    """Turkish for a sentence the deterministic reasoners wrote; anything else (quoted evidence) is unchanged."""
    for pattern, target in _PHRASES_TR:
        match = pattern.fullmatch(text)
        if match:
            values = {k: translate_tr(v) if k in _NESTED else v for k, v in match.groupdict().items()}
            return target.format(**values)
    return text


def localize(
    context: ReasoningContext, _: list[ChatMessage], __: type | None, ___: list[ToolSpec] | None
) -> LocalizedText:
    """Translate the analysis text sentence by sentence. Only Turkish is known; other languages are returned as is,
    which the workflow then stores like any other translation the provider produced."""
    text = LocalizedText.model_validate(context.data["text"])
    if context.data.get("language") != "tr":
        return text

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return translate_tr(value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value

    return LocalizedText.model_validate(walk(text.model_dump()))


def register(provider: Any) -> None:
    provider.register("investigation_step", investigation_step)
    provider.register("root_cause", root_cause)
    provider.register("remediation", remediation)
    provider.register("localize", localize)
