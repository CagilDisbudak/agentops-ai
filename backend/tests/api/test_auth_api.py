"""Auth service API tests (FR-AUTH-1..5)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from agentops.auth.config import BootstrapServiceClient, BootstrapUser
from agentops.auth.service import AuditService, BootstrapService
from agentops.common.events import EventEnvelope
from agentops.contracts.events import AuditOutcome, AuditRecorded
from tests.conftest import ADMIN, AGENT_CLIENT, ENGINEER, VIEWER, bearer, login


class TestLogin:
    async def test_login_returns_token_pair_and_user(self, auth_client: httpx.AsyncClient) -> None:
        body = await login(auth_client, ADMIN)
        assert body["token_type"] == "bearer"
        assert body["expires_in"] == 900
        assert body["user"]["email"] == ADMIN[0]
        assert body["user"]["role"] == "admin"
        assert "password_hash" not in body["user"]

    async def test_email_is_case_insensitive(self, auth_client: httpx.AsyncClient) -> None:
        await login(auth_client, (ADMIN[0].upper(), ADMIN[1]))

    async def test_wrong_password_and_unknown_user_share_the_same_error(self, auth_client: httpx.AsyncClient) -> None:
        bad_password = await auth_client.post("/api/v1/auth/login", json={"email": ADMIN[0], "password": "nope"})
        unknown = await auth_client.post("/api/v1/auth/login", json={"email": "ghost@x.io", "password": "nope"})
        assert bad_password.status_code == unknown.status_code == 401
        assert bad_password.json()["detail"] == unknown.json()["detail"] == "Invalid email or password"
        assert bad_password.headers["content-type"].startswith("application/problem+json")
        assert bad_password.headers["www-authenticate"] == "Bearer"

    async def test_account_locks_after_repeated_failures(self, auth_client: httpx.AsyncClient) -> None:
        for _ in range(3):  # login_max_failed_attempts=3 in test settings
            response = await auth_client.post("/api/v1/auth/login", json={"email": VIEWER[0], "password": "bad"})
            assert response.status_code == 401
        # Correct password is now refused while the lock is active.
        locked = await auth_client.post("/api/v1/auth/login", json={"email": VIEWER[0], "password": VIEWER[1]})
        assert locked.status_code == 401

    async def test_login_rate_limit_per_account(self, auth_app: FastAPI, auth_client: httpx.AsyncClient) -> None:
        auth_app.state.container.settings.login_rate_limit_per_account = 2
        statuses = [
            (await auth_client.post("/api/v1/auth/login", json={"email": ENGINEER[0], "password": "x"})).status_code
            for _ in range(3)
        ]
        assert statuses == [401, 401, 429]
        limited = await auth_client.post("/api/v1/auth/login", json={"email": ENGINEER[0], "password": "x"})
        assert int(limited.headers["retry-after"]) >= 1
        auth_app.state.container.settings.login_rate_limit_per_account = 50

    async def test_validation_errors_are_problem_json(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.post("/api/v1/auth/login", json={"email": "a@b.co"})
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "validation_error"
        assert body["errors"][0]["loc"][-1] == "password"


class TestRefreshTokens:
    async def test_refresh_rotates_tokens(self, auth_client: httpx.AsyncClient) -> None:
        first = await login(auth_client, ENGINEER)
        response = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
        assert response.status_code == 200
        second = response.json()
        assert second["refresh_token"] != first["refresh_token"]
        me = await auth_client.get("/api/v1/auth/me", headers=bearer(second["access_token"]))
        assert me.status_code == 200

    async def test_reusing_a_rotated_token_revokes_the_whole_family(self, auth_client: httpx.AsyncClient) -> None:
        first = await login(auth_client, ENGINEER)
        rotated = (
            await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
        ).json()
        # Attacker replays the old token -> reuse detected.
        replay = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
        assert replay.status_code == 401
        assert "reuse" in replay.json()["detail"]
        # The legitimate, newer token is revoked as well.
        legit = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": rotated["refresh_token"]})
        assert legit.status_code == 401

    async def test_logout_revokes_refresh_token(self, auth_client: httpx.AsyncClient) -> None:
        tokens = await login(auth_client, VIEWER)
        assert (
            await auth_client.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
        ).status_code == 204
        response = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        assert response.status_code == 401
        # Logout is idempotent.
        assert (
            await auth_client.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
        ).status_code == 204

    async def test_unknown_refresh_token(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": "x" * 40})
        assert response.status_code == 401


class TestMeAndRbac:
    async def test_me_includes_effective_permissions(self, auth_client: httpx.AsyncClient) -> None:
        tokens = await login(auth_client, VIEWER)
        me = (await auth_client.get("/api/v1/auth/me", headers=bearer(tokens["access_token"]))).json()
        assert "incidents:read" in me["permissions"]
        assert "approvals:decide" not in me["permissions"]

    async def test_missing_and_invalid_tokens(self, auth_client: httpx.AsyncClient) -> None:
        assert (await auth_client.get("/api/v1/auth/me")).status_code == 401
        assert (await auth_client.get("/api/v1/auth/me", headers=bearer("garbage"))).status_code == 401

    async def test_user_management_requires_admin(self, auth_client: httpx.AsyncClient) -> None:
        for credentials, expected in ((VIEWER, 403), (ENGINEER, 403), (ADMIN, 200)):
            tokens = await login(auth_client, credentials)
            response = await auth_client.get("/api/v1/users", headers=bearer(tokens["access_token"]))
            assert response.status_code == expected, credentials

    async def test_admin_creates_and_updates_users(self, auth_client: httpx.AsyncClient) -> None:
        admin = bearer((await login(auth_client, ADMIN))["access_token"])
        created = await auth_client.post(
            "/api/v1/users",
            headers=admin,
            json={"email": "new@agentops.test", "password": "New-User-Password-1", "role": "engineer"},
        )
        assert created.status_code == 201, created.text
        user_id = created.json()["id"]
        duplicate = await auth_client.post(
            "/api/v1/users",
            headers=admin,
            json={"email": "NEW@agentops.test", "password": "New-User-Password-1"},
        )
        assert duplicate.status_code == 409
        weak = await auth_client.post(
            "/api/v1/users", headers=admin, json={"email": "weak@agentops.test", "password": "weak"}
        )
        assert weak.status_code == 422

        await login(auth_client, ("new@agentops.test", "New-User-Password-1"))
        updated = await auth_client.patch(f"/api/v1/users/{user_id}", headers=admin, json={"is_active": False})
        assert updated.json()["is_active"] is False
        refused = await auth_client.post(
            "/api/v1/auth/login", json={"email": "new@agentops.test", "password": "New-User-Password-1"}
        )
        assert refused.status_code == 401

    async def test_last_admin_cannot_be_demoted(self, auth_client: httpx.AsyncClient) -> None:
        tokens = await login(auth_client, ADMIN)
        response = await auth_client.patch(
            f"/api/v1/users/{tokens['user']['id']}",
            headers=bearer(tokens["access_token"]),
            json={"role": "viewer"},
        )
        assert response.status_code == 409

    async def test_password_change_requires_current_password(self, auth_client: httpx.AsyncClient) -> None:
        tokens = await login(auth_client, ENGINEER)
        url = f"/api/v1/users/{tokens['user']['id']}/password"
        headers = bearer(tokens["access_token"])
        wrong = await auth_client.post(
            url, headers=headers, json={"current_password": "bad", "new_password": "Brand-New-Pass-2"}
        )
        assert wrong.status_code == 401
        ok = await auth_client.post(
            url, headers=headers, json={"current_password": ENGINEER[1], "new_password": "Brand-New-Pass-2"}
        )
        assert ok.status_code == 204
        # Existing refresh tokens are revoked after a password change.
        refresh = await auth_client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        assert refresh.status_code == 401
        await login(auth_client, (ENGINEER[0], "Brand-New-Pass-2"))

    async def test_users_cannot_change_others_passwords(self, auth_client: httpx.AsyncClient) -> None:
        admin = await login(auth_client, ADMIN)
        engineer = await login(auth_client, ENGINEER)
        response = await auth_client.post(
            f"/api/v1/users/{admin['user']['id']}/password",
            headers=bearer(engineer["access_token"]),
            json={"new_password": "Hijacked-Password-1"},
        )
        assert response.status_code == 403


class TestServiceTokens:
    async def test_client_credentials_flow(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/auth/service-token",
            json={"client_id": AGENT_CLIENT[0], "client_secret": AGENT_CLIENT[1], "scopes": ["mcp:read"]},
        )
        assert response.status_code == 200
        assert response.json()["scopes"] == ["mcp:read"]

    async def test_scope_escalation_is_denied(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/auth/service-token",
            json={"client_id": AGENT_CLIENT[0], "client_secret": AGENT_CLIENT[1], "scopes": ["users:manage"]},
        )
        assert response.status_code == 403

    async def test_bad_secret(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/auth/service-token", json={"client_id": AGENT_CLIENT[0], "client_secret": "wrong-secret"}
        )
        assert response.status_code == 401

    async def test_service_tokens_cannot_use_user_only_endpoints(self, auth_client: httpx.AsyncClient) -> None:
        token = (
            await auth_client.post(
                "/api/v1/auth/service-token",
                json={"client_id": AGENT_CLIENT[0], "client_secret": AGENT_CLIENT[1]},
            )
        ).json()["access_token"]
        assert (await auth_client.get("/api/v1/auth/me", headers=bearer(token))).status_code == 403


class TestAuditTrail:
    async def test_security_events_are_audited_and_admin_only(self, auth_client: httpx.AsyncClient) -> None:
        await auth_client.post(
            "/api/v1/auth/login",
            json={"email": VIEWER[0], "password": "bad"},
            headers={"X-Forwarded-For": "203.0.113.7"},
        )
        viewer = await login(auth_client, VIEWER)
        assert (await auth_client.get("/api/v1/audit", headers=bearer(viewer["access_token"]))).status_code == 403

        admin = await login(auth_client, ADMIN)
        response = await auth_client.get(
            "/api/v1/audit",
            headers=bearer(admin["access_token"]),
            params={"action": "auth.login", "outcome": "failure"},
        )
        assert response.status_code == 200
        [entry] = response.json()["items"]
        assert entry["actor_name"] == VIEWER[0]
        assert entry["details"]["reason"] == "bad_password"
        assert entry["ip_address"] == "203.0.113.7"
        assert entry["correlation_id"]

    async def test_audit_events_from_other_services_are_ingested_idempotently(
        self, auth_app: FastAPI, auth_client: httpx.AsyncClient
    ) -> None:
        event = AuditRecorded(
            occurred_at=datetime.now(UTC),
            actor_type="agent",
            actor_id="agent-service",
            action="mcp.tool.call",
            resource_type="mcp_tool",
            resource_id="search_application_logs",
            outcome=AuditOutcome.SUCCESS,
            details={"arguments": {"service": "payment-service"}, "api_key": "leak"},
            source_service="mcp-server",
        )
        envelope = EventEnvelope.wrap(event, producer="mcp-server")
        db = auth_app.state.container.db
        async with db.session() as session:
            assert await AuditService(session).ingest(envelope) is True
        async with db.session() as session:
            assert await AuditService(session).ingest(envelope) is False

        admin = await login(auth_client, ADMIN)
        items = (
            await auth_client.get(
                "/api/v1/audit", headers=bearer(admin["access_token"]), params={"action_prefix": "mcp."}
            )
        ).json()["items"]
        assert len(items) == 1
        assert items[0]["details"]["api_key"] == "***"


class TestOperationalEndpoints:
    async def test_health_and_correlation(self, auth_client: httpx.AsyncClient) -> None:
        live = await auth_client.get("/health/live")
        assert live.json() == {"status": "ok", "service": "auth-service"}
        ready = await auth_client.get("/health/ready", headers={"X-Correlation-ID": "abc-123"})
        assert ready.status_code == 200
        assert ready.json()["checks"] == {"database": "ok", "redis": "ok"}
        assert ready.headers["x-correlation-id"] == "abc-123"
        assert ready.headers["x-content-type-options"] == "nosniff"

    async def test_metrics_and_openapi(self, auth_client: httpx.AsyncClient) -> None:
        await auth_client.get("/health/live")
        metrics = await auth_client.get("/metrics")
        assert "agentops_http_requests_total" in metrics.text
        spec = (await auth_client.get("/openapi.json")).json()
        assert "/api/v1/auth/login" in spec["paths"]

    async def test_unknown_route_is_problem_json(self, auth_client: httpx.AsyncClient) -> None:
        response = await auth_client.get("/nope")
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"


class TestBootstrap:
    async def test_file_based_bootstrap_resolves_secrets_from_environment(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        auth_app: FastAPI,
        auth_client: httpx.AsyncClient,
    ) -> None:
        config = {
            "users": [{"email": "ops@agentops.test", "password_env": "OPS_PASSWORD", "role": "engineer"}],
            "service_clients": [
                {"client_id": "rag-service", "client_secret_env": "RAG_SECRET", "scopes": ["internal:read"]}
            ],
        }
        path = tmp_path / "bootstrap.json"
        path.write_text(json.dumps(config))
        monkeypatch.setenv("OPS_PASSWORD", "Ops-Password-123")
        monkeypatch.setenv("RAG_SECRET", "rag-secret-value-1")
        settings = auth_app.state.container.settings.model_copy(update={"bootstrap_config_file": path})
        container = auth_app.state.container
        async with container.db.session() as session:
            summary = await BootstrapService(session=session, settings=settings, hasher=container.hasher).run()
        assert summary == {"users_created": 1, "clients_synced": 1}
        await login(auth_client, ("ops@agentops.test", "Ops-Password-123"))
        token = await auth_client.post(
            "/api/v1/auth/service-token",
            json={"client_id": "rag-service", "client_secret": "rag-secret-value-1"},
        )
        assert token.status_code == 200
        # Running again is idempotent.
        async with container.db.session() as session:
            again = await BootstrapService(session=session, settings=settings, hasher=container.hasher).run()
        assert again == {"users_created": 0, "clients_synced": 0}

    def test_missing_secret_source_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="password"):
            BootstrapUser(email="x@y.io")
        with pytest.raises(ValueError, match="RAG_MISSING"):
            BootstrapServiceClient(client_id="abc", client_secret_env="RAG_MISSING").resolved_secret()
