"""Runtime LLM provider settings: stored in ``agent.llm_settings``, API key encrypted, hot-swapped without restart.

The environment configuration stays the baseline. An administrator may override it from the dashboard; the
override is persisted, so it survives restarts and reaches every replica (each replica compares the stored
``version`` before starting a run and rebuilds its provider when it changed).

Security rules:

* The API key is write-only: it is encrypted with a key derived from ``SETTINGS_ENCRYPTION_KEY`` and is never
  returned. In development the JWT secret is used when no dedicated key is set; in production a key is required
  before an API key can be stored.
* A stored key is only reused for the same provider origin: changing the address requires entering the key
  again, so a key cannot be redirected to another server by someone who cannot read it.
* The base URL must be an absolute http(s) URL without credentials, query or fragment; link-local and cloud
  metadata addresses are always refused, and ``LLM_ALLOWED_HOSTS`` can restrict the hosts further. Private
  addresses stay allowed because local model servers (LM Studio, Ollama, vLLM) are legitimate targets.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import BaseModel, Field, SecretStr, model_validator
from sqlalchemy import select

from agentops.agent import reasoning
from agentops.agent.config import AgentSettings
from agentops.agent.models import LLMProviderSettings
from agentops.common.db import Database, utcnow
from agentops.common.errors import DomainValidationError
from agentops.common.logging import get_logger
from agentops.llm.base import ChatMessage, ChatResult, LLMProvider, ReasoningContext, StructuredResult, T, ToolSpec
from agentops.llm.providers import MockProvider, OpenAICompatibleProvider

logger = get_logger(__name__)

ROW_ID = 1
ENVIRONMENT = "environment"
StructuredMethod = Literal["function_calling", "json_schema", "json_mode"]
Resolver = Callable[[str], list[str]]
_METADATA_HOSTS = frozenset({"metadata", "metadata.google.internal", "metadata.azure.internal"})


# ---------------------------------------------------------------------------------------------------- encryption


class SecretBox:
    """Fernet encryption with a key derived (HKDF-SHA256) from arbitrary secret material."""

    def __init__(self, material: str) -> None:
        derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"agentops", info=b"agentops.llm-settings.v1").derive(
            material.encode()
        )
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()


def secret_box_for(settings: AgentSettings) -> SecretBox | None:
    if settings.settings_encryption_key is not None:
        return SecretBox(settings.settings_encryption_key.get_secret_value())
    if not settings.is_production:
        return SecretBox(settings.jwt_secret.get_secret_value())
    return None


# ------------------------------------------------------------------------------------------------ URL validation


def _resolve(host: str) -> list[str]:
    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None)})


async def validate_base_url(url: str, allowed_hosts: frozenset[str], resolver: Resolver = _resolve) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise DomainValidationError("The provider URL must be an absolute http(s) URL")
    if parts.username or parts.password:
        raise DomainValidationError("The provider URL must not contain credentials; use the API key field")
    if parts.query or parts.fragment:
        raise DomainValidationError("The provider URL must not contain a query string or fragment")
    host = parts.hostname.lower()
    if allowed_hosts and host not in allowed_hosts:
        raise DomainValidationError(f"{host} is not in LLM_ALLOWED_HOSTS")
    if host in _METADATA_HOSTS:
        raise DomainValidationError(f"{host} is a cloud metadata endpoint")
    try:
        addresses = [host] if _is_ip(host) else await asyncio.to_thread(resolver, host)
    except OSError as exc:
        raise DomainValidationError(f"Cannot resolve {host}: {exc}") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise DomainValidationError(f"{host} resolves to a disallowed address ({address})")
    return parts.geturl().rstrip("/")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _origin(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{(parts.hostname or '').lower()}:{parts.port or (443 if parts.scheme == 'https' else 80)}"


# ------------------------------------------------------------------------------------------------- provider swap


class SwitchableProvider(LLMProvider):
    """Delegates to the active provider; :meth:`swap` replaces it for every following call.

    A call already in progress finishes on the provider it started with; every LLM step records the provider
    and model it used, so a run spanning a change stays truthful.
    """

    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = inner.model

    @property
    def inner(self) -> LLMProvider:
        return self._inner

    def swap(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = inner.model

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        context: ReasoningContext | None = None,
    ) -> ChatResult:
        return await self._inner.chat(messages, tools=tools, context=context)

    async def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        context: ReasoningContext | None = None,
    ) -> StructuredResult[T]:
        return await self._inner.structured(messages, schema, context=context)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


# ------------------------------------------------------------------------------------------------------- config


class ProviderUpdate(BaseModel):
    """Body of ``PUT /agent/settings`` and of a candidate check (``POST /agent/settings/test``)."""

    provider: Literal["mock", "openai_compatible"]
    base_url: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    structured_method: StructuredMethod = "function_calling"
    temperature: float = Field(default=0.0, ge=0, le=2)
    #: Write-only. Omit to keep the stored key (same origin only); ``clear_api_key`` removes it.
    api_key: SecretStr | None = Field(default=None, max_length=500)
    clear_api_key: bool = False

    @model_validator(mode="after")
    def _check(self) -> ProviderUpdate:
        if self.provider == "openai_compatible" and not (self.base_url and self.model):
            raise ValueError("base_url and model are required for an OpenAI-compatible provider")
        if self.api_key is not None and self.clear_api_key:
            raise ValueError("Give either api_key or clear_api_key, not both")
        if self.api_key is not None and not self.api_key.get_secret_value().strip():
            raise ValueError("api_key must not be empty; use clear_api_key to remove the key")
        return self


@dataclass(frozen=True)
class ResolvedConfig:
    provider: str
    base_url: str | None
    model: str | None
    structured_method: StructuredMethod
    temperature: float
    api_key: SecretStr | None


def build_provider_from(config: ResolvedConfig, settings: AgentSettings) -> LLMProvider:
    if config.provider == "mock":
        provider = MockProvider()
        reasoning.register(provider)
        return provider
    if not (config.base_url and config.model):
        raise DomainValidationError("base_url and model are required for an OpenAI-compatible provider")
    return OpenAICompatibleProvider(
        base_url=config.base_url,
        model=config.model,
        api_key=config.api_key,
        temperature=config.temperature,
        timeout_seconds=settings.llm_timeout_seconds,
        structured_method=config.structured_method,
    )


class ProviderSettingsStore:
    """Loads, validates, persists and applies the provider override."""

    def __init__(
        self,
        settings: AgentSettings,
        db: Database,
        switch: SwitchableProvider,
        *,
        box: SecretBox | None = None,
        resolver: Resolver = _resolve,
    ) -> None:
        self._settings = settings
        self._db = db
        self._switch = switch
        self._box = box
        self._resolver = resolver
        self._lock = asyncio.Lock()
        self.version = 0
        self.source = ENVIRONMENT
        self.updated_by: str | None = None
        self.updated_at: datetime | None = None
        self.error: str | None = None
        self._effective = self._environment_config()

    # -- loading ---------------------------------------------------------------------------------------------

    def _environment_config(self) -> ResolvedConfig:
        s = self._settings
        if s.llm_provider == "mock":
            return ResolvedConfig("mock", None, None, s.llm_structured_method, s.llm_temperature, None)
        return ResolvedConfig(
            "openai_compatible", s.llm_base_url, s.llm_model, s.llm_structured_method, s.llm_temperature, s.llm_api_key
        )

    async def _row(self) -> LLMProviderSettings | None:
        async with self._db.session() as session:
            return await session.get(LLMProviderSettings, ROW_ID)

    async def load(self) -> None:
        """Apply the stored override (or the environment baseline). Never raises: errors fall back to env."""
        async with self._lock:
            try:
                row = await self._row()
            except Exception as exc:
                logger.warning("llm_settings_load_failed", error=str(exc))
                return
            self._apply_row(row)

    async def refresh(self) -> None:
        """Cheap version check before a run; rebuilds the provider only when another replica changed it."""
        try:
            async with self._db.session() as session:
                version = await session.scalar(
                    select(LLMProviderSettings.version).where(LLMProviderSettings.id == ROW_ID)
                )
        except Exception as exc:
            logger.warning("llm_settings_refresh_failed", error=str(exc))
            return
        if (version or 0) != self.version:
            await self.load()

    def _apply_row(self, row: LLMProviderSettings | None) -> None:
        self.version = row.version if row else 0
        self.updated_by = row.updated_by if row else None
        self.updated_at = row.updated_at if row else None
        self.error = None
        config = self._environment_config()
        source = ENVIRONMENT
        if row is not None and row.provider != ENVIRONMENT:
            try:
                config = self._row_config(row)
                source = "dashboard"
            except InvalidToken:
                self.error = (
                    "The stored API key cannot be decrypted (SETTINGS_ENCRYPTION_KEY changed?); "
                    "using the environment configuration until the settings are saved again"
                )
                logger.error("llm_settings_undecryptable")
        self._effective = config
        self.source = source
        self._switch.swap(build_provider_from(config, self._settings))
        logger.info("llm_provider_applied", source=source, provider=config.provider, model=config.model)

    def _row_config(self, row: LLMProviderSettings) -> ResolvedConfig:
        key: SecretStr | None = None
        if row.api_key_encrypted:
            if self._box is None:
                raise InvalidToken
            key = SecretStr(self._box.decrypt(row.api_key_encrypted))
        return ResolvedConfig(
            row.provider,
            row.base_url,
            row.model,
            row.structured_method,  # type: ignore[arg-type]
            row.temperature,
            key,
        )

    # -- changes ---------------------------------------------------------------------------------------------

    async def resolve(self, update: ProviderUpdate) -> ResolvedConfig:
        """Validate an update against the current state; returns the configuration it would produce."""
        if update.provider == "mock":
            return ResolvedConfig("mock", None, None, update.structured_method, update.temperature, None)
        base_url = await validate_base_url(update.base_url or "", self._settings.llm_allowed_host_set, self._resolver)
        if update.api_key is not None:
            key: SecretStr | None = SecretStr(update.api_key.get_secret_value().strip())
        elif update.clear_api_key:
            key = None
        else:
            current = self._effective
            key = current.api_key
            moved = current.provider != "openai_compatible" or _origin(current.base_url) != _origin(base_url)
            if key is not None and moved:
                raise DomainValidationError(
                    "The provider address changed: enter the API key again (or clear it) so the stored key is "
                    "never sent to a different server"
                )
        return ResolvedConfig(
            "openai_compatible", base_url, update.model, update.structured_method, update.temperature, key
        )

    async def update(self, update: ProviderUpdate, *, actor: str) -> ResolvedConfig:
        config = await self.resolve(update)
        encrypted: str | None = None
        if config.api_key is not None:
            if self._box is None:
                raise DomainValidationError(
                    "SETTINGS_ENCRYPTION_KEY is not configured: an API key cannot be stored. Set it, or configure "
                    "the key through LLM_API_KEY"
                )
            encrypted = self._box.encrypt(config.api_key.get_secret_value())
        await self._save(
            actor=actor,
            provider=config.provider,
            base_url=config.base_url,
            model=config.model,
            structured_method=config.structured_method,
            temperature=config.temperature,
            api_key_encrypted=encrypted,
        )
        return config

    async def reset(self, *, actor: str) -> None:
        await self._save(
            actor=actor,
            provider=ENVIRONMENT,
            base_url=None,
            model=None,
            structured_method=self._settings.llm_structured_method,
            temperature=self._settings.llm_temperature,
            api_key_encrypted=None,
        )

    async def _save(self, *, actor: str, **values: Any) -> None:
        async with self._lock:
            async with self._db.session() as session:
                row = await session.get(LLMProviderSettings, ROW_ID, with_for_update=True)
                if row is None:
                    row = LLMProviderSettings(id=ROW_ID, version=1, updated_by=actor, **values)
                    session.add(row)
                else:
                    for name, value in values.items():
                        setattr(row, name, value)
                    row.version += 1
                    row.updated_by = actor
                    row.updated_at = utcnow()
            self._apply_row(row)

    # -- presentation ----------------------------------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        c = self._effective
        return {
            "provider": c.provider,
            "model": c.model if c.provider != "mock" else self._switch.model,
            "base_url": c.base_url if c.provider != "mock" else None,
            "api_key_configured": c.api_key is not None,
            "structured_method": c.structured_method,
            "temperature": c.temperature,
            "source": self.source,
            "version": self.version,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at,
            "error": self.error,
            "can_store_api_key": self._box is not None,
            "allowed_hosts": sorted(self._settings.llm_allowed_host_set),
        }
