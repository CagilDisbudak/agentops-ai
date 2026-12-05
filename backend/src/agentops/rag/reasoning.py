"""Deterministic reasoner for grounded answers (used by the mock LLM provider)."""

from __future__ import annotations

import re
from typing import Any

from agentops.llm.base import ChatMessage, ReasoningContext, ToolSpec
from agentops.rag.service import NOT_ANSWERED, GroundedAnswer

_WORD = re.compile(r"[a-z0-9]+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "is",
        "are",
        "was",
        "be",
        "by",
        "at",
        "as",
        "it",
        "this",
        "that",
        "from",
        "how",
        "what",
        "why",
        "when",
        "which",
        "who",
        "do",
        "does",
        "should",
        "i",
        "we",
        "can",
    ]
)


def _terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


_ACTION_INTENT = re.compile(r"\b(fix|resolve|remediat\w*|recover|mitigat\w*|how|should|steps?)\b", re.I)
_METADATA = re.compile(r"^(services|tags)\s*:", re.I)


def extractive_answer(
    context: ReasoningContext, _: list[ChatMessage], schema: type | None, __: list[ToolSpec] | None
) -> GroundedAnswer:
    """Pick the source sentences that best match the question and cite their sources.

    Headings and metadata lines are skipped; for "how do I fix ..." questions sentences from remediation
    sections are preferred. The quoted sentences stay in the language of the source documents.
    """
    question = str(context.data.get("question", ""))
    question_terms = _terms(question)
    wants_action = bool(_ACTION_INTENT.search(question))
    scored: list[tuple[int, int, str]] = []
    sources: list[dict[str, Any]] = context.data.get("sources", [])
    for source in sources:
        title = str(source.get("title", "")).strip().lower()
        section = str(source.get("section") or "")
        in_remediation = "remediation" in section.lower()
        # Drop headings and metadata lines, then join hard-wrapped lines (list items stay separate).
        body = "\n".join(
            line
            for line in str(source.get("text", "")).splitlines()
            if not line.lstrip().startswith("#") and not _METADATA.match(line.strip())
        )
        text = re.sub(r"\n(?!\s*(?:[-*]|\d+\.|\n))\s*", " ", body)
        for sentence in _SENTENCE.split(text):
            clean = sentence.strip(" -*#>\t")
            lowered = clean.lower()
            if len(clean) <= 20 or _METADATA.match(clean) or lowered == title or lowered in section.lower():
                continue
            overlap = len(question_terms & _terms(clean))
            if not overlap:
                continue
            score = overlap + (3 if wants_action and in_remediation else 0)
            scored.append((score, int(source["index"]), clean))
    if not scored:
        language = str(context.data.get("language", "en"))
        return GroundedAnswer(
            answer=NOT_ANSWERED.get(language, NOT_ANSWERED["en"]),
            cited_sources=[],
            insufficient_context=True,
        )
    best = sorted(scored, key=lambda s: (-s[0], s[1]))[:3]
    lines = [f"{text} [{index}]" for _, index, text in best]
    return GroundedAnswer(
        answer=" ".join(lines), cited_sources=sorted({i for _, i, _ in best}), insufficient_context=False
    )
