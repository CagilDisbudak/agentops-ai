from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from agentops.common.config import BaseServiceSettings, Environment
from agentops.common.errors import AuthenticationError
from agentops.common.security.passwords import PasswordHasher
from agentops.common.security.principal import Principal, PrincipalKind
from agentops.common.security.rbac import (
    ROLE_PERMISSIONS,
    SERVICE_ONLY_SCOPES,
    Permission,
    Role,
    parse_scopes,
    permissions_for_role,
)
from agentops.common.security.tokens import TokenCodec, TokenType
from tests.conftest import TEST_JWT_SECRET


class TestTokenCodec:
    def test_roundtrip_access_token(self, codec: TokenCodec) -> None:
        token, claims = codec.encode(
            subject="u1", token_type=TokenType.ACCESS, ttl_seconds=60, role="admin", email="a@b.co"
        )
        decoded = codec.decode(token)
        assert decoded.sub == "u1"
        assert decoded.role == "admin"
        assert decoded.jti == claims.jti

    def test_expired_token_is_rejected(self, codec: TokenCodec) -> None:
        past = TokenCodec(
            "HS256",
            verify_key=TEST_JWT_SECRET,
            signing_key=TEST_JWT_SECRET,
            issuer="agentops-auth",
            audience="agentops",
            clock=lambda: datetime.now(UTC) - timedelta(hours=1),
        )
        token, _ = past.encode(subject="u1", token_type=TokenType.ACCESS, ttl_seconds=60, role="viewer")
        with pytest.raises(AuthenticationError, match="expired"):
            codec.decode(token)

    def test_wrong_signature_audience_and_issuer_are_rejected(self, codec: TokenCodec) -> None:
        for kwargs in (
            {
                "verify_key": "x" * 40,
                "signing_key": "x" * 40,
                "issuer": "agentops-auth",
                "audience": "agentops",
            },
            {
                "verify_key": TEST_JWT_SECRET,
                "signing_key": TEST_JWT_SECRET,
                "issuer": "evil",
                "audience": "agentops",
            },
            {
                "verify_key": TEST_JWT_SECRET,
                "signing_key": TEST_JWT_SECRET,
                "issuer": "agentops-auth",
                "audience": "other",
            },
        ):
            other = TokenCodec("HS256", **kwargs)
            token, _ = other.encode(subject="u1", token_type=TokenType.ACCESS, ttl_seconds=60, role="admin")
            with pytest.raises(AuthenticationError):
                codec.decode(token)

    def test_none_algorithm_is_rejected(self, codec: TokenCodec) -> None:
        import jwt

        token = jwt.encode({"sub": "u1", "typ": "access", "role": "admin"}, key=None, algorithm="none")
        with pytest.raises(AuthenticationError):
            codec.decode(token)

    def test_token_type_restriction(self, codec: TokenCodec) -> None:
        token, _ = codec.encode(subject="service:x", token_type=TokenType.SERVICE, ttl_seconds=60, scopes=["mcp:read"])
        with pytest.raises(AuthenticationError, match="type"):
            codec.decode(token, allowed_types={TokenType.ACCESS})

    def test_verify_only_codec_cannot_sign(self) -> None:
        codec = TokenCodec("HS256", verify_key="k" * 40, issuer="i", audience="a")
        with pytest.raises(RuntimeError):
            codec.encode(subject="u", token_type=TokenType.ACCESS, ttl_seconds=60)


class TestRbac:
    def test_role_hierarchy_is_strictly_increasing(self) -> None:
        viewer, engineer, admin = (ROLE_PERMISSIONS[r] for r in (Role.VIEWER, Role.ENGINEER, Role.ADMIN))
        assert viewer < engineer < admin

    @pytest.mark.parametrize(
        ("role", "permission", "allowed"),
        [
            (Role.VIEWER, Permission.INCIDENTS_READ, True),
            (Role.VIEWER, Permission.APPROVALS_DECIDE, False),
            (Role.ENGINEER, Permission.APPROVALS_DECIDE, True),
            (Role.ENGINEER, Permission.USERS_MANAGE, False),
            (Role.ENGINEER, Permission.AUDIT_READ, False),
            (Role.ADMIN, Permission.AUDIT_READ, True),
        ],
    )
    def test_matrix(self, role: Role, permission: Permission, allowed: bool) -> None:
        assert (permission in permissions_for_role(role)) is allowed

    def test_service_only_scopes_are_never_granted_to_humans(self) -> None:
        for permissions in ROLE_PERMISSIONS.values():
            assert not permissions & SERVICE_ONLY_SCOPES

    def test_parse_scopes_ignores_unknown(self) -> None:
        assert parse_scopes("mcp:read bogus logs:ingest") == {Permission.MCP_READ, Permission.LOGS_INGEST}


class TestPrincipal:
    def test_service_principal_uses_scopes(self, codec: TokenCodec) -> None:
        token, _ = codec.encode(
            subject="service:agent", token_type=TokenType.SERVICE, ttl_seconds=60, scopes=["mcp:write"]
        )
        principal = Principal.from_claims(codec.decode(token))
        assert principal.kind == PrincipalKind.SERVICE
        assert principal.has(Permission.MCP_WRITE)
        assert not principal.has(Permission.INCIDENTS_READ)

    def test_unknown_role_rejected(self, codec: TokenCodec) -> None:
        token, _ = codec.encode(subject="u", token_type=TokenType.ACCESS, ttl_seconds=60, role="superuser")
        with pytest.raises(AuthenticationError):
            Principal.from_claims(codec.decode(token))


class TestPasswordHasher:
    def test_hash_and_verify(self) -> None:
        hasher = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
        digest = hasher.hash("Correct-Horse-1")
        assert digest.startswith("$argon2id$")
        assert hasher.verify(digest, "Correct-Horse-1")
        assert not hasher.verify(digest, "wrong")
        assert not hasher.verify("not-a-hash", "whatever")

    def test_rehash_when_parameters_change(self) -> None:
        weak = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
        strong = PasswordHasher(time_cost=2, memory_cost=2048, parallelism=1)
        assert strong.needs_rehash(weak.hash("Correct-Horse-1"))


class TestProductionSafety:
    def test_default_secret_rejected_in_production(self) -> None:
        with pytest.raises(ValueError, match="JWT_SECRET"):
            BaseServiceSettings(environment=Environment.PRODUCTION)

    def test_wildcard_cors_rejected_in_production(self) -> None:
        with pytest.raises(ValueError, match="CORS"):
            BaseServiceSettings(environment=Environment.PRODUCTION, jwt_secret=SecretStr("s" * 40), cors_origins="*")

    def test_rs256_requires_public_key(self) -> None:
        with pytest.raises(ValueError, match="PUBLIC_KEY"):
            BaseServiceSettings(environment=Environment.PRODUCTION, jwt_algorithm="RS256")

    def test_valid_production_settings(self) -> None:
        settings = BaseServiceSettings(environment=Environment.PRODUCTION, jwt_secret=SecretStr("s" * 40))
        assert settings.is_production
