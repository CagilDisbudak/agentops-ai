from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from agentops.auth.keys import ensure_key_pair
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


@pytest.fixture(scope="module")
def jwt_keys(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    directory = tmp_path_factory.mktemp("jwt")
    ensure_key_pair(directory / "private.pem", directory / "public.pem")
    return directory / "private.pem", directory / "public.pem"


class TestProductionSafety:
    STRONG_DB = "postgresql+asyncpg://agentops:Zr8u2pQm7Lx4Vn1sKd9w@db:5432/agentops"

    @pytest.fixture
    def keys(self, jwt_keys: tuple[Path, Path]) -> tuple[Path, Path]:
        return jwt_keys

    def production(self, keys: tuple[Path, Path], **overrides: Any) -> dict[str, Any]:
        return {
            "environment": Environment.PRODUCTION,
            "jwt_algorithm": "RS256",
            "jwt_public_key_file": keys[1],
            "database_url": self.STRONG_DB,
            **overrides,
        }

    def test_shared_hmac_secret_is_refused_in_production(self) -> None:
        with pytest.raises(ValueError, match="RS256"):
            BaseServiceSettings(environment=Environment.PRODUCTION, jwt_secret=SecretStr("s" * 64))

    def test_rs256_requires_public_key(self) -> None:
        with pytest.raises(ValueError, match="PUBLIC_KEY"):
            BaseServiceSettings(environment=Environment.PRODUCTION, jwt_algorithm="RS256")

    def test_wildcard_cors_rejected_in_production(self, keys: tuple[Path, Path]) -> None:
        with pytest.raises(ValueError, match="CORS"):
            BaseServiceSettings(**self.production(keys, cors_origins="*"))

    @pytest.mark.parametrize(
        "secret", ["dev-agent-service-secret", "replace-with-a-long-random-value-of-at-least-32-characters", "short"]
    )
    def test_weak_service_client_secrets_are_refused(self, keys: tuple[Path, Path], secret: str) -> None:
        with pytest.raises(ValueError, match="SERVICE_CLIENT_SECRET"):
            BaseServiceSettings(**self.production(keys, service_client_secret=SecretStr(secret)))

    @pytest.mark.parametrize("password", ["agentops", "change-me", "abc"])
    def test_weak_database_passwords_are_refused(self, keys: tuple[Path, Path], password: str) -> None:
        url = f"postgresql+asyncpg://agentops:{password}@db:5432/agentops"
        with pytest.raises(ValueError, match="database password"):
            BaseServiceSettings(**self.production(keys, database_url=url))

    def test_valid_production_settings_load_keys_from_files(self, keys: tuple[Path, Path]) -> None:
        settings = BaseServiceSettings(
            **self.production(keys, service_client_secret=SecretStr("q" * 8 + "Xk2mP9vR4tL7nB3s"))
        )
        assert settings.is_production
        assert settings.jwt_public_key and "BEGIN PUBLIC KEY" in settings.jwt_public_key
        verifier = TokenCodec.from_settings(settings)
        assert verifier.signing_key is None  # services other than auth cannot mint tokens

    def test_auth_service_needs_private_key_and_strong_bootstrap_secrets(
        self, keys: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentops.auth.config import AuthSettings

        users = [{"email": "admin@example.com", "password_env": "ADMIN_PW", "role": "admin"}]
        clients = [{"client_id": "agent-service", "client_secret_env": "AGENT_SECRET", "scopes": ["mcp:read"]}]
        monkeypatch.setenv("ADMIN_PW", "Admin!Pass2026")
        monkeypatch.setenv("AGENT_SECRET", "Lq7mZ2xV9pR4tK8nW3sB")
        with pytest.raises(ValueError, match="PRIVATE_KEY"):
            AuthSettings(**self.production(keys), bootstrap_users=users, service_clients=clients)
        with pytest.raises(ValueError, match=r"admin@example\.com"):
            AuthSettings(
                **self.production(keys, jwt_private_key_file=keys[0]), bootstrap_users=users, service_clients=clients
            )
        monkeypatch.setenv("ADMIN_PW", "V3ry-Unique!Passphrase")
        monkeypatch.setenv("AGENT_SECRET", "dev-agent-service-secret")
        with pytest.raises(ValueError, match="agent-service"):
            AuthSettings(
                **self.production(keys, jwt_private_key_file=keys[0]), bootstrap_users=users, service_clients=clients
            )
        monkeypatch.setenv("AGENT_SECRET", "Lq7mZ2xV9pR4tK8nW3sB")
        auth = AuthSettings(
            **self.production(keys, jwt_private_key_file=keys[0]), bootstrap_users=users, service_clients=clients
        )
        signer = TokenCodec.from_settings(auth)
        token, _ = signer.encode(subject="u1", token_type=TokenType.ACCESS, ttl_seconds=60, role="admin")
        assert TokenCodec.from_settings(BaseServiceSettings(**self.production(keys))).decode(token).sub == "u1"

    def test_key_generation_is_idempotent(self, tmp_path: Path) -> None:
        private, public = tmp_path / "k" / "private.pem", tmp_path / "public.pem"
        assert ensure_key_pair(private, public) is True
        first = private.read_bytes()
        assert ensure_key_pair(private, public) is False
        assert private.read_bytes() == first
        assert oct(private.stat().st_mode & 0o777) == "0o600"
