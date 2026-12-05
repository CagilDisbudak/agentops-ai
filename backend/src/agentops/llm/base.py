"""Provider-agnostic LLM port used by the agent and RAG services."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
Role = Literal["system", "user", "assistant", "tool"]


class LLMError(Exception):
    """Base class for provider errors."""


class LLMTransientError(LLMError):
    """Timeouts, rate limits, connection problems: safe to retry with backoff."""


class LLMOutputError(LLMError):
    """The model answered, but not in the required structure: retry with feedback, then fail."""


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.estimated or other.estimated,
        )


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatMessage:
    role: Role
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call, described with a JSON schema."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall]
    usage: TokenUsage


@dataclass
class StructuredResult(Generic[T]):
    value: T
    usage: TokenUsage


@dataclass(frozen=True)
class ReasoningContext:
    """Structured inputs that accompany a prompt.

    Real models only see the prompt; the deterministic mock provider reasons over ``data`` directly so
    that demos and tests are reproducible without network access.
    """

    task: str
    data: dict[str, Any] = field(default_factory=dict)


def estimate_tokens(*texts: str) -> int:
    """Rough token estimate (≈4 characters per token) used when a provider reports no usage."""
    return sum(math.ceil(len(t) / 4) for t in texts if t)


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        context: ReasoningContext | None = None,
    ) -> ChatResult: ...

    @abstractmethod
    async def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        context: ReasoningContext | None = None,
    ) -> StructuredResult[T]: ...

    async def health(self) -> dict[str, Any]:
        """Connectivity check used by the settings page."""
        result = await self.chat(
            [ChatMessage("user", "Reply with the single word: pong")], context=ReasoningContext("ping")
        )
        return {
            "provider": self.name,
            "model": self.model,
            "reply": result.content[:50],
            "tokens": result.usage.total_tokens,
        }
