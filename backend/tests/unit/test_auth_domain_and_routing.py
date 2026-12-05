from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from starlette.requests import Request

from agentops.auth.domain import (
    LockoutPolicy,
    hash_refresh_token,
    normalize_email,
    validate_password_strength,
)
from agentops.common.audit import redact
from agentops.common.errors import DomainValidationError
from agentops.common.net import client_ip
from agentops.gateway.config import GatewaySettings
from agentops.gateway.routing import RouteTable


class TestAuthDomain:
    def test_normalize_email(self) -> None:
        assert normalize_email("  Alice@Example.COM ") == "alice@example.com"
        with pytest.raises(DomainValidationError):
            normalize_email("not-an-email")

    @pytest.mark.parametrize("password", ["short1!", "alllowercaseletters", "NoDigitsOrSymbolsHere"])
    def test_weak_passwords_rejected(self, password: str) -> None:
        with pytest.raises(DomainValidationError):
            validate_password_strength(password, min_length=10)

    def test_strong_password_accepted(self) -> None:
        validate_password_strength("Correct-Horse-Battery-9", min_length=10)

    def test_lockout_policy(self) -> None:
        policy = LockoutPolicy(max_failed_attempts=3, lockout_seconds=60)
        now = datetime.now(UTC)
        attempts, locked = policy.register_failure(0, now)
        assert (attempts, locked) == (1, None)
        attempts, locked = policy.register_failure(2, now)
        assert attempts == 0
        assert locked == now + timedelta(seconds=60)
        assert policy.is_locked(locked, now)
        assert not policy.is_locked(locked, now + timedelta(seconds=61))

    def test_refresh_token_hash_is_deterministic(self) -> None:
        assert hash_refresh_token("abc") == hash_refresh_token("abc")
        assert hash_refresh_token("abc") != hash_refresh_token("abd")

    def test_redact_removes_secrets_recursively(self) -> None:
        clean = redact({"password": "x", "nested": {"client_secret": "y", "ok": 1}, "service": "s"})
        assert clean == {"password": "***", "nested": {"client_secret": "***", "ok": 1}, "service": "s"}


class TestRouteTable:
    table = RouteTable.from_settings(GatewaySettings(kafka_enabled=False))

    @pytest.mark.parametrize(
        ("path", "service"),
        [
            ("/api/v1/auth/me", "auth-service"),
            ("/api/v1/audit", "auth-service"),
            ("/api/v1/incidents/123/timeline", "incident-service"),
            ("/api/v1/approvals", "incident-service"),
            ("/api/v1/knowledge/search", "rag-service"),
            ("/api/v1/mcp/tools", "mcp-server"),
        ],
    )
    def test_resolves_owning_service(self, path: str, service: str) -> None:
        resolved = self.table.resolve(path)
        assert resolved is not None
        assert resolved.name == service
        assert resolved.url.endswith(path)

    def test_public_paths(self) -> None:
        login = self.table.resolve("/api/v1/auth/login")
        me = self.table.resolve("/api/v1/auth/me")
        assert login is not None and login.public
        assert me is not None and not me.public

    def test_prefix_matching_respects_segments(self) -> None:
        assert self.table.resolve("/api/v1/authx/login") is None
        assert self.table.resolve("/api/v1/unknown") is None

    def test_demo_routes_rewrite_to_admin_api(self) -> None:
        resolved = self.table.resolve("/api/v1/demo/payment-service/faults")
        assert resolved is not None
        assert resolved.url == "http://payment-service:9003/admin/faults"
        assert self.table.resolve("/api/v1/demo/unknown-service/faults") is None
        assert self.table.resolve("/api/v1/demo/payment-service") is None

    def test_path_traversal_is_rejected(self) -> None:
        assert self.table.resolve("/api/v1/demo/payment-service/../../etc") is None


def _request(client: str, xff: str | None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (client, 1234)})


class TestClientIp:
    def test_direct_connection_ignores_forwarded_header(self) -> None:
        assert client_ip(_request("10.0.0.1", "1.2.3.4"), trusted_proxy_hops=0) == "10.0.0.1"

    def test_one_trusted_hop_uses_last_entry(self) -> None:
        # A client-injected "6.6.6.6" before the gateway-appended address must be ignored.
        assert client_ip(_request("10.0.0.2", "6.6.6.6, 203.0.113.9"), trusted_proxy_hops=1) == "203.0.113.9"

    def test_missing_header_falls_back_to_peer(self) -> None:
        assert client_ip(_request("10.0.0.3", None), trusted_proxy_hops=1) == "10.0.0.3"
