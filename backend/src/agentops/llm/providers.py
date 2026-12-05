"""LLM providers: deterministic mock and OpenAI-compatible (OpenAI, LM Studio, Ollama, vLLM, ...)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal, TypeVar

import httpx
import openai
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from agentops.llm.base import (
    ChatMessage,
    ChatResult,
    LLMOutputError,
    LLMProvider,
    LLMTransientError,
    ReasoningContext,
    StructuredResult,
    TokenUsage,
    ToolCall,
    ToolSpec,
    estimate_tokens,
)

T = TypeVar("T", bound=BaseModel)

#: A deterministic reasoner returns either a structured value (``structured``) or a ChatResult (``chat``).
Reasoner = Callable[[ReasoningContext, list[ChatMessage], "type[BaseModel] | None", "list[ToolSpec] | None"], Any]


class MockProvider(LLMProvider):
    """Deterministic, offline provider. Each task has a reasoner that works from ``ReasoningContext.data``.

    Reasoners are pure functions over collected evidence, so they cannot invent facts that were not
    collected. Token usage is estimated from prompt and output sizes and marked ``estimated``.
    """

    name = "mock"

    def __init__(self, model: str = "agentops-deterministic-v1") -> None:
        self.model = model
        self._reasoners: dict[str, Reasoner] = {"ping": lambda *_: ChatResult("pong", [], TokenUsage())}

    def register(self, task: str, reasoner: Reasoner) -> None:
        self._reasoners[task] = reasoner

    def _reasoner(self, context: ReasoningContext | None) -> Reasoner:
        if context is None or context.task not in self._reasoners:
            raise LLMOutputError(f"Mock provider has no reasoner for task {context.task if context else None!r}")
        return self._reasoners[context.task]

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        context: ReasoningContext | None = None,
    ) -> ChatResult:
        result = self._reasoner(context)(context, messages, None, tools)  # type: ignore[arg-type]
        if not isinstance(result, ChatResult):
            raise LLMOutputError("Mock reasoner returned an unexpected type for chat()")
        payload = result.content + json.dumps([c.arguments for c in result.tool_calls])
        result.usage = TokenUsage(estimate_tokens(*(m.content for m in messages)), estimate_tokens(payload), True)
        return result

    async def structured(
        self, messages: list[ChatMessage], schema: type[T], *, context: ReasoningContext | None = None
    ) -> StructuredResult[T]:
        value = self._reasoner(context)(context, messages, schema, None)  # type: ignore[arg-type]
        if not isinstance(value, schema):
            try:
                value = schema.model_validate(value)
            except ValidationError as exc:
                raise LLMOutputError(f"Mock reasoner produced invalid {schema.__name__}: {exc}") from exc
        usage = TokenUsage(
            estimate_tokens(*(m.content for m in messages)), estimate_tokens(value.model_dump_json()), True
        )
        return StructuredResult(value, usage)


def _to_langchain(messages: list[ChatMessage]) -> list[BaseMessage]:
    converted: list[BaseMessage] = []
    for m in messages:
        if m.role == "system":
            converted.append(SystemMessage(m.content))
        elif m.role == "user":
            converted.append(HumanMessage(m.content))
        elif m.role == "assistant":
            converted.append(
                AIMessage(
                    m.content,
                    tool_calls=[
                        {"id": c.id, "name": c.name, "args": c.arguments, "type": "tool_call"} for c in m.tool_calls
                    ],
                )
            )
        else:
            converted.append(ToolMessage(m.content, tool_call_id=m.tool_call_id or "", name=m.name))
    return converted


def _usage(message: Any) -> TokenUsage:
    meta = getattr(message, "usage_metadata", None) or {}
    if meta:
        return TokenUsage(int(meta.get("input_tokens", 0)), int(meta.get("output_tokens", 0)))
    return TokenUsage(0, estimate_tokens(str(getattr(message, "content", ""))), True)


_TRANSIENT = (
    openai.APIConnectionError,
    openai.APITimeoutError,
    openai.RateLimitError,
    openai.InternalServerError,
    httpx.TransportError,
    TimeoutError,
)


class OpenAICompatibleProvider(LLMProvider):
    """Any server implementing the OpenAI Chat Completions API, through LangChain's ChatOpenAI."""

    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr | None,
        temperature: float = 0.0,
        timeout_seconds: float = 60.0,
        structured_method: Literal["function_calling", "json_schema", "json_mode"] = "function_calling",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url
        self._structured_method = structured_method
        self._llm = ChatOpenAI(
            model=model,
            base_url=base_url,
            # Local servers (LM Studio, Ollama) accept any key; the SDK requires a non-empty value.
            api_key=api_key or SecretStr("not-needed"),
            temperature=temperature,
            timeout=timeout_seconds,
            max_retries=0,  # retries are applied by the caller with exponential backoff
            http_async_client=http_client,
        )

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        context: ReasoningContext | None = None,
    ) -> ChatResult:
        runnable: Any = self._llm
        if tools:
            runnable = self._llm.bind_tools(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.parameters,
                        },
                    }
                    for t in tools
                ]
            )
        try:
            reply = await runnable.ainvoke(_to_langchain(messages))
        except _TRANSIENT as exc:
            raise LLMTransientError(f"{type(exc).__name__}: {exc}") from exc
        except openai.APIStatusError as exc:
            raise LLMOutputError(f"Provider rejected the request: HTTP {exc.status_code}") from exc
        calls = [
            ToolCall(id=c.get("id") or f"call_{i}", name=c["name"], arguments=dict(c.get("args") or {}))
            for i, c in enumerate(getattr(reply, "tool_calls", []) or [])
        ]
        content = reply.content if isinstance(reply.content, str) else json.dumps(reply.content)
        return ChatResult(content, calls, _usage(reply))

    async def structured(
        self, messages: list[ChatMessage], schema: type[T], *, context: ReasoningContext | None = None
    ) -> StructuredResult[T]:
        runnable = self._llm.with_structured_output(schema, method=self._structured_method, include_raw=True)
        try:
            output: dict[str, Any] = await runnable.ainvoke(_to_langchain(messages))  # type: ignore[assignment]
        except _TRANSIENT as exc:
            raise LLMTransientError(f"{type(exc).__name__}: {exc}") from exc
        except openai.APIStatusError as exc:
            raise LLMOutputError(f"Provider rejected the request: HTTP {exc.status_code}") from exc
        usage = _usage(output.get("raw"))
        parsed = output.get("parsed")
        if output.get("parsing_error") is not None or parsed is None:
            raise LLMOutputError(f"Model output did not match {schema.__name__}: {output.get('parsing_error')}")
        value = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
        return StructuredResult(value, usage)
