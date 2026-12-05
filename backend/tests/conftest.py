"""Shared fixtures. The default suite needs no infrastructure: SQLite, fakeredis and the in-memory bus.

Set ``TEST_DATABASE_URL`` / ``TEST_REDIS_URL`` to run the same tests against real PostgreSQL / Redis
(integration mode, used in CI).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from typing import Any

import fakeredis
import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text

import agentops.models_registry  # noqa: F401 - all ORM models for create_all
from agentops.auth.config import AuthSettings, BootstrapServiceClient, BootstrapUser
from agentops.auth.main import AuthContainer, create_auth_app
from agentops.common.config import Environment
from agentops.common.db import SCHEMAS, Database
from agentops.common.events import InMemoryEventBus
from agentops.common.redis import RateLimiter
from agentops.common.security.passwords import PasswordHasher
from agentops.common.security.rbac import Role
from agentops.common.security.tokens import TokenCodec, TokenType

TEST_JWT_SECRET = "test-secret-with-at-least-thirty-two-characters!"
ADMIN = ("admin@agentops.test", "Admin-Password-1")
ENGINEER = ("engineer@agentops.test", "Engineer-Password-1")
VIEWER = ("viewer@agentops.test", "Viewer-Password-1")
AGENT_CLIENT = ("agent-service", "agent-client-secret-123", ["mcp:read", "mcp:write", "internal:read"])

DATABASE_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
REDIS_URL = os.getenv("TEST_REDIS_URL")


def fast_hasher() -> PasswordHasher:
    # Low cost keeps the suite fast; production uses argon2 defaults (time_cost=3, 64 MiB).
    return PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)


@pytest.fixture
def auth_settings() -> AuthSettings:
    return AuthSettings(
        environment=Environment.TEST,
        database_url=DATABASE_URL,
        kafka_enabled=False,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        log_json=False,
        log_level="WARNING",
        trusted_proxy_hops=1,
        login_max_failed_attempts=3,
        login_rate_limit_per_account=50,
        login_rate_limit_per_ip=50,
        bootstrap_users=[
            BootstrapUser(email=ADMIN[0], password=SecretStr(ADMIN[1]), role=Role.ADMIN, full_name="Ada Admin"),
            BootstrapUser(email=ENGINEER[0], password=SecretStr(ENGINEER[1]), role=Role.ENGINEER),
            BootstrapUser(email=VIEWER[0], password=SecretStr(VIEWER[1]), role=Role.VIEWER),
        ],
        service_clients=[
            BootstrapServiceClient(
                client_id=AGENT_CLIENT[0], client_secret=SecretStr(AGENT_CLIENT[1]), scopes=AGENT_CLIENT[2]
            )
        ],
    )


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    if REDIS_URL:
        client: Redis = Redis.from_url(REDIS_URL, decode_responses=True)
        await client.flushdb()
    else:
        client = fakeredis.FakeAsyncRedis(decode_responses=True)
    yield client
    await client.flushdb()
    await client.aclose()


async def reset_database(db: Database) -> None:
    if db.url.startswith("sqlite"):
        await db.create_all()
        return
    async with db.engine.begin() as conn:
        for schema in SCHEMAS:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    await db.create_all()


@pytest.fixture
async def auth_db(auth_settings: AuthSettings) -> AsyncIterator[Database]:
    db = Database(auth_settings.database_url)
    await reset_database(db)
    yield db
    await db.dispose()


@pytest.fixture
def make_auth_container(redis: Redis, auth_db: Database) -> Callable[[AuthSettings], AuthContainer]:
    def factory(settings: AuthSettings) -> AuthContainer:
        return AuthContainer(
            settings=settings,
            db=auth_db,
            redis=redis,
            bus=InMemoryEventBus(settings.service_name),
            hasher=fast_hasher(),
            codec=TokenCodec.from_settings(settings),
            rate_limiter=RateLimiter(redis),
        )

    return factory


@pytest.fixture
def auth_app(auth_settings: AuthSettings, make_auth_container: Callable[[AuthSettings], AuthContainer]) -> FastAPI:
    return create_auth_app(auth_settings, container_factory=make_auth_container)


@pytest.fixture
async def auth_client(auth_app: FastAPI, auth_settings: AuthSettings) -> AsyncIterator[httpx.AsyncClient]:
    async with LifespanManager(auth_app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://auth") as client:
            yield client


async def login(client: httpx.AsyncClient, credentials: tuple[str, str]) -> dict[str, Any]:
    response = await client.post("/api/v1/auth/login", json={"email": credentials[0], "password": credentials[1]})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def codec() -> TokenCodec:
    return TokenCodec(
        "HS256",
        verify_key=TEST_JWT_SECRET,
        signing_key=TEST_JWT_SECRET,
        issuer="agentops-auth",
        audience="agentops",
    )


@pytest.fixture
def make_token(codec: TokenCodec) -> Callable[..., str]:
    def factory(
        role: str = "engineer",
        subject: str = "00000000-0000-0000-0000-000000000001",
        token_type: TokenType = TokenType.ACCESS,
        scopes: list[str] | None = None,
        ttl: int = 600,
    ) -> str:
        token, _ = codec.encode(
            subject=subject,
            token_type=token_type,
            ttl_seconds=ttl,
            role=role if token_type == TokenType.ACCESS else None,
            scopes=scopes,
            email=f"{role}@agentops.test",
        )
        return token

    return factory


class SharedDatabase(Database):
    """The services share one test database; only the fixture disposes it."""

    def __init__(self, inner: Database) -> None:
        self.__dict__.update(inner.__dict__)

    async def dispose(self) -> None:
        return None


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """A freshly created database with every service's tables."""
    db = Database(DATABASE_URL)
    await reset_database(db)
    yield db
    await db.dispose()


@pytest.fixture
def memory_bus() -> InMemoryEventBus:
    return InMemoryEventBus("tests")
