"""Runtime LLM provider settings: PUT/DELETE /agent/settings, encrypted key, hot swap, URL and key safety."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from cryptography.fernet import InvalidToken
from pydantic import SecretStr
from sqlalchemy import select

from agentops.agent.config import AgentSettings
from agentops.agent.models import LLMProviderSettings
from agentops.agent.provider_settings import (
    ProviderSettingsStore,
    SecretBox,
    SwitchableProvider,
    secret_box_for,
    validate_base_url,
)
from agentops.common.config import Environment
from agentops.common.errors import DomainValidationError
from agentops.contracts.topics import AUDIT_EVENTS
from agentops.llm.providers import MockProvider, OpenAICompatibleProvider
from tests.api.test_agent_service import Env, agent_settings, make_env, tokens  # noqa: F401 - fixtures
from tests.api.test_agent_workflow import mock_provider

SETTINGS = "/api/v1/agent/settings"
LOCAL = {"provider": "openai_compatible", "base_url": "http://127.0.0.1:1234/v1", "model": "qwen2.5-7b-instruct"}


def public_resolver(host: str) -> list[str]:
    return {"api.openai.com": ["162.159.140.245"], "metadata.evil.test": ["169.254.169.254"]}.get(host, ["10.0.0.5"])


@pytest.fixture
def make_switchable(make_env: Callable[..., Any]) -> Callable[..., Any]:
    def factory(**overrides: Any) -> Any:
        return make_env(llm=SwitchableProvider(mock_provider()), auto_investigate=False, **overrides)

    return factory


def store(env: Env) -> ProviderSettingsStore:
    assert env.container.provider_settings is not None
    return env.container.provider_settings


def audit_actions(env: Env) -> list[tuple[str, str]]:
    return [(e.data["action"], e.data["outcome"]) for e in env.bus.envelopes(AUDIT_EVENTS)]


class TestProviderSettingsApi:
    async def test_defaults_come_from_the_environment(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            body = (await env.client.get(SETTINGS, headers=tokens["viewer"])).json()
            assert body["provider"] == "mock" and body["source"] == "environment" and body["version"] == 0
            assert body["can_store_api_key"] is True and body["error"] is None

    async def test_admin_switches_provider_without_restart_and_key_is_encrypted(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]], database: Any
    ) -> None:
        async with make_switchable() as env:
            response = await env.client.put(
                SETTINGS, headers=tokens["admin"], json={**LOCAL, "api_key": "sk-local-secret", "temperature": 0.2}
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["provider"] == "openai_compatible" and body["model"] == "qwen2.5-7b-instruct"
            assert body["base_url"] == "http://127.0.0.1:1234/v1" and body["api_key_configured"] is True
            assert body["source"] == "dashboard" and body["version"] == 1 and body["updated_by"]
            assert "sk-local-secret" not in response.text

            # The running workflow now uses the new provider: no restart.
            llm = env.container.llm
            assert isinstance(llm, SwitchableProvider) and isinstance(llm.inner, OpenAICompatibleProvider)
            assert env.container.workflow.llm.model == "qwen2.5-7b-instruct"

            async with database.session() as session:
                row = (await session.execute(select(LLMProviderSettings))).scalar_one()
            assert row.api_key_encrypted and "sk-local-secret" not in row.api_key_encrypted
            assert ("agent.settings.update", "success") in audit_actions(env)
            assert all("sk-local-secret" not in str(e.data) for e in env.bus.envelopes(AUDIT_EVENTS))

            reset = await env.client.delete(SETTINGS, headers=tokens["admin"])
            assert reset.status_code == 200
            assert reset.json()["provider"] == "mock" and reset.json()["source"] == "environment"
            assert reset.json()["version"] == 2
            assert isinstance(env.container.llm, SwitchableProvider)
            assert isinstance(env.container.llm.inner, MockProvider)

    async def test_only_settings_writers_may_change_the_provider(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            assert (await env.client.put(SETTINGS, json=LOCAL)).status_code == 401
            for role in ("viewer", "engineer"):
                assert (await env.client.put(SETTINGS, headers=tokens[role], json=LOCAL)).status_code == 403
                assert (await env.client.delete(SETTINGS, headers=tokens[role])).status_code == 403
            assert store(env).version == 0

    @pytest.mark.parametrize(
        ("body", "fragment"),
        [
            ({"provider": "openai_compatible", "model": "m"}, "base_url and model"),
            ({**LOCAL, "base_url": "ftp://host/v1"}, "http(s)"),
            ({**LOCAL, "base_url": "http://user:pw@host/v1"}, "credentials"),
            ({**LOCAL, "base_url": "http://host/v1?x=1"}, "query"),
            ({**LOCAL, "base_url": "http://169.254.169.254/latest"}, "disallowed address"),
            ({**LOCAL, "base_url": "http://metadata.google.internal/v1"}, "metadata"),
            ({**LOCAL, "api_key": "k", "clear_api_key": True}, "either"),
            ({**LOCAL, "api_key": "   "}, "must not be empty"),
        ],
    )
    async def test_invalid_updates_are_rejected(
        self,
        make_switchable: Callable[..., Any],
        tokens: dict[str, dict[str, str]],
        body: dict[str, Any],
        fragment: str,
    ) -> None:
        async with make_switchable() as env:
            response = await env.client.put(SETTINGS, headers=tokens["admin"], json=body)
            assert response.status_code == 422, response.text
            assert fragment in response.text
            assert store(env).version == 0 and isinstance(env.container.llm.inner, MockProvider)  # type: ignore[attr-defined]

    async def test_stored_key_is_never_sent_to_another_origin(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            admin = tokens["admin"]
            assert (await env.client.put(SETTINGS, headers=admin, json={**LOCAL, "api_key": "sk-1"})).status_code == 200
            # Same origin, different model: the key is kept.
            same = await env.client.put(SETTINGS, headers=admin, json={**LOCAL, "model": "llama3.1:8b"})
            assert same.status_code == 200 and same.json()["api_key_configured"] is True
            # Different host without re-entering the key: refused, nothing changes.
            moved = {**LOCAL, "base_url": "http://127.0.0.2:1234/v1"}
            refused = await env.client.put(SETTINGS, headers=admin, json=moved)
            assert refused.status_code == 422 and "enter the API key again" in refused.json()["detail"]
            assert store(env).version == 2
            assert ("agent.settings.update", "failure") in audit_actions(env)
            # Explicitly clearing the key, or giving a new one, is accepted.
            cleared = await env.client.put(SETTINGS, headers=admin, json={**moved, "clear_api_key": True})
            assert cleared.status_code == 200 and cleared.json()["api_key_configured"] is False

    async def test_environment_key_is_not_redirected_either(
        self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        overrides = {
            "llm_provider": "openai_compatible",
            "llm_base_url": "http://127.0.0.1:1234/v1",
            "llm_api_key": SecretStr("sk-env"),
        }
        async with make_env(llm=SwitchableProvider(mock_provider()), auto_investigate=False, **overrides) as env:
            moved = {**LOCAL, "base_url": "http://127.0.0.9:9999/v1"}
            assert (await env.client.put(SETTINGS, headers=tokens["admin"], json=moved)).status_code == 422
            kept = await env.client.put(SETTINGS, headers=tokens["admin"], json=LOCAL)
            assert kept.status_code == 200 and kept.json()["api_key_configured"] is True

    async def test_candidate_check_does_not_persist(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            response = await env.client.post(f"{SETTINGS}/test", headers=tokens["admin"], json={"provider": "mock"})
            assert response.status_code == 200 and response.json()["reply"] == "pong"
            down = await env.client.post(
                f"{SETTINGS}/test",
                headers=tokens["admin"],
                json={**LOCAL, "base_url": "http://127.0.0.1:9/v1"},  # discard port: nothing listens
            )
            assert down.status_code == 503 and "LLM provider check failed" in down.json()["detail"]
            assert store(env).version == 0
            assert (
                await env.client.post(f"{SETTINGS}/test", headers=tokens["engineer"], json={"provider": "mock"})
            ).status_code == 403

    async def test_production_without_encryption_key_refuses_to_store_keys(
        self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_env(
            llm=SwitchableProvider(mock_provider()), auto_investigate=False, environment=Environment.TEST
        ) as env:
            store(env)._box = None  # what production without SETTINGS_ENCRYPTION_KEY looks like
            response = await env.client.put(SETTINGS, headers=tokens["admin"], json={**LOCAL, "api_key": "sk"})
            assert response.status_code == 422 and "SETTINGS_ENCRYPTION_KEY" in response.json()["detail"]
            # Without a key the change is allowed (local servers need none).
            assert (await env.client.put(SETTINGS, headers=tokens["admin"], json=LOCAL)).status_code == 200


class TestReplicasAndRecovery:
    async def test_other_replica_picks_up_the_change_before_its_next_run(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            replica_llm = SwitchableProvider(mock_provider())
            settings: AgentSettings = env.app.state.settings
            replica = ProviderSettingsStore(settings, env.container.db, replica_llm, box=secret_box_for(settings))
            await replica.load()
            assert replica.version == 0

            await env.client.put(SETTINGS, headers=tokens["admin"], json={**LOCAL, "api_key": "sk-shared"})
            await replica.refresh()
            assert replica.version == 1 and isinstance(replica_llm.inner, OpenAICompatibleProvider)
            assert replica.describe()["api_key_configured"] is True

    async def test_undecryptable_key_falls_back_to_environment(
        self, make_switchable: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_switchable() as env:
            await env.client.put(SETTINGS, headers=tokens["admin"], json={**LOCAL, "api_key": "sk-old"})
            settings: AgentSettings = env.app.state.settings
            rotated = ProviderSettingsStore(
                settings, env.container.db, SwitchableProvider(mock_provider()), box=SecretBox("x" * 40)
            )
            await rotated.load()
            described = rotated.describe()
            assert described["source"] == "environment" and described["provider"] == "mock"
            assert "cannot be decrypted" in (described["error"] or "")


class TestUnits:
    def test_secret_box_round_trip_and_key_separation(self) -> None:
        box = SecretBox("a" * 32)
        token = box.encrypt("sk-123")
        assert token != "sk-123" and box.decrypt(token) == "sk-123"
        with pytest.raises(InvalidToken):
            SecretBox("b" * 32).decrypt(token)

    def test_secret_box_selection(self) -> None:
        assert secret_box_for(agent_settings()) is not None  # dev/test: derived from the JWT secret
        explicit = agent_settings(settings_encryption_key=SecretStr("k" * 40))
        token = secret_box_for(explicit).encrypt("v")  # type: ignore[union-attr]
        assert SecretBox("k" * 40).decrypt(token) == "v"

    async def test_url_validation(self) -> None:
        assert await validate_base_url("https://api.openai.com/v1/", frozenset(), public_resolver) == (
            "https://api.openai.com/v1"
        )
        # Private addresses are allowed: local model servers are legitimate.
        assert await validate_base_url("http://ollama:11434/v1", frozenset(), public_resolver)
        with pytest.raises(DomainValidationError, match="disallowed"):
            await validate_base_url("http://metadata.evil.test/v1", frozenset(), public_resolver)
        with pytest.raises(DomainValidationError, match="LLM_ALLOWED_HOSTS"):
            await validate_base_url("http://ollama:11434/v1", frozenset({"api.openai.com"}), public_resolver)
        with pytest.raises(DomainValidationError, match="disallowed"):
            await validate_base_url("http://[fe80::1]/v1", frozenset(), public_resolver)

        def failing(host: str) -> list[str]:
            raise OSError("no such host")

        with pytest.raises(DomainValidationError, match="Cannot resolve"):
            await validate_base_url("http://nowhere.invalid/v1", frozenset(), failing)
