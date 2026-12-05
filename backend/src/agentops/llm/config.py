"""Settings shared by services that call an LLM, and the provider factory."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr

from agentops.common.config import BaseServiceSettings
from agentops.llm.base import LLMProvider
from agentops.llm.providers import MockProvider, OpenAICompatibleProvider


class AIServiceSettings(BaseServiceSettings):
    #: ``mock`` runs fully offline and deterministically; ``openai_compatible`` covers OpenAI, Azure-compatible
    #: gateways, LM Studio (http://host.docker.internal:1234/v1), Ollama (http://ollama:11434/v1), vLLM, ...
    llm_provider: Literal["mock", "openai_compatible"] = "mock"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = Field(default=0.0, ge=0, le=2)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_structured_method: Literal["function_calling", "json_schema", "json_mode"] = "function_calling"


def build_provider(settings: AIServiceSettings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockProvider()
    return OpenAICompatibleProvider(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        temperature=settings.llm_temperature,
        timeout_seconds=settings.llm_timeout_seconds,
        structured_method=settings.llm_structured_method,
    )
