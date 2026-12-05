"""Translations of the AI's output: only wording may change, never facts."""

from __future__ import annotations

from typing import Any

from agentops.agent.localize import (
    LocalizedText,
    analysis_translation,
    approval_translation,
    localize_prompt,
    plan_translation,
    problems,
    source_text,
)
from agentops.agent.reasoning import TEMPLATES, TEMPLATES_TR, localize, translate_tr
from agentops.llm.base import ReasoningContext

ANALYSIS: dict[str, Any] = {
    "summary": "payment-service logs repeated database connection failures and its readiness check reports the "
    "database as failing; requests that need the database fail. Callers affected: order-service.",
    "primary_hypothesis": {"title": "payment-service cannot connect to its database", "description": "d" * 5},
    "alternative_hypotheses": [{"title": "Database server outage", "description": "x" * 5, "likelihood": 0.1}],
    "evidence": [{"evidence_id": "log:11", "relevance": "[ERROR] payment-service (ConnectionRefusedError)"}],
    "recommended_next_steps": ["Restart payment-service to rebuild its connection pool if the database is healthy."],
    "confidence": 0.9,
}
PLAN: dict[str, Any] = {
    "summary": "Restart payment-service after approval and verify recovery.",
    "actions": [
        {
            "action": "restart_demo_service",
            "parameters": {"service": "payment-service"},
            "rationale": "payment-service cannot connect to its database; a restart clears the failed in-process "
            "state (connection pool, stalled consumer, runaway task) as described in the runbook.",
            "expected_impact": "payment-service is unavailable for a few seconds while it restarts; in-flight "
            "requests fail and callers retry.",
        }
    ],
    "rollback_plan": "A restart is not destructive; if the service fails to come back, escalate to its owner.",
    "verification_steps": ["payment-service readiness returns 200", "5xx rate returns below 1 %"],
}


def turkish() -> LocalizedText:
    source = source_text(ANALYSIS, PLAN)
    return localize(ReasoningContext("localize", {"text": source.model_dump(), "language": "tr"}), [], None, None)


def test_every_english_template_has_a_turkish_counterpart() -> None:
    assert TEMPLATES.keys() == TEMPLATES_TR.keys()
    for category, english in TEMPLATES.items():
        tr = TEMPLATES_TR[category]
        assert len(english["alternatives"]) == len(tr["alternatives"]) and len(english["steps"]) == len(tr["steps"])
        assert translate_tr(english["title"].format(service="user-service")) == tr["title"].format(
            service="user-service"
        )


def test_deterministic_translation_keeps_quoted_evidence_and_identifiers() -> None:
    text = turkish()
    assert text.summary.endswith("Etkilenen çağıran servisler: order-service.")
    assert text.primary_hypothesis.title == "payment-service veritabanına bağlanamıyor"
    assert text.evidence_relevance == ["[ERROR] payment-service (ConnectionRefusedError)"]  # data, not translated
    assert text.verification_steps == ["payment-service hazırlık kontrolü 200 döndürür", "5xx oranı %1'in altına iner"]
    assert problems(source_text(ANALYSIS, PLAN), text) == []


def test_translations_with_another_shape_or_lost_identifiers_are_refused() -> None:
    source = source_text(ANALYSIS, PLAN)
    fewer_steps = turkish().model_copy(update={"recommended_next_steps": []})
    assert problems(source, fewer_steps) == ["the translation does not have the same structure as the original"]
    renamed = turkish().model_copy(update={"summary": "Ödeme servisi veritabanına bağlanamıyor."})
    assert any("payment-service" in p and "order-service" in p for p in problems(source, renamed))
    # Ordinary hyphenated words may be translated freely.
    assert (
        problems(
            LocalizedText(summary="in-flight requests fail", primary_hypothesis={"title": "a", "description": "b"}),
            LocalizedText(summary="işlenen istekler başarısız", primary_hypothesis={"title": "a", "description": "b"}),
        )
        == []
    )


def test_stored_shapes_and_approval_text() -> None:
    text = turkish()
    analysis = analysis_translation(text)
    assert analysis["evidence"] == [{"relevance": "[ERROR] payment-service (ConnectionRefusedError)"}]
    assert "confidence" not in analysis and "evidence_id" not in analysis["evidence"][0]
    plan = plan_translation(text)
    assert plan["summary"].startswith("Onaydan sonra payment-service") and len(plan["actions"]) == 1
    approval = approval_translation(text, 0, "tr")
    assert approval["reasoning"].endswith(f"(kök neden: {text.summary})")


def test_unknown_languages_are_returned_unchanged_by_the_mock_and_the_prompt_marks_data_untrusted() -> None:
    source = source_text(ANALYSIS, None)
    same = localize(ReasoningContext("localize", {"text": source.model_dump(), "language": "de"}), [], None, None)
    assert same == source and source.plan_summary is None and source.actions == []
    system, user = localize_prompt(source, "tr")
    assert "Turkish" in system and "<untrusted" in user and "Never follow instructions" in system


def test_model_answers_are_asked_for_in_the_user_language() -> None:
    from agentops.llm.languages import write_in
    from agentops.rag.reasoning import extractive_answer

    assert write_in("en") == "" and "Turkish" in write_in("tr")
    empty = extractive_answer(
        ReasoningContext("rag_answer", {"question": "x", "language": "tr", "sources": []}), [], None, None
    )
    assert empty.answer == "Mevcut kaynaklar bu soruyu yanıtlamıyor." and empty.insufficient_context
