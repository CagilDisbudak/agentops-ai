"""Auth application services (use cases). HTTP-agnostic; orchestrate domain rules and repositories."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NoReturn

from sqlalchemy.ext.asyncio import AsyncSession

from agentops.auth.config import AuthSettings
from agentops.auth.domain import (
    LockoutPolicy,
    generate_refresh_token,
    hash_refresh_token,
    normalize_email,
    validate_password_strength,
)
from agentops.auth.models import AuditEntry, RefreshToken, ServiceClient, User
from agentops.auth.repository import (
    AuditFilter,
    AuditRepository,
    RefreshTokenRepository,
    ServiceClientRepository,
    UserRepository,
)
from agentops.common.audit import redact
from agentops.common.backoff import NonRetryableError
from agentops.common.context import get_correlation_id
from agentops.common.db import utcnow
from agentops.common.errors import (
    AuthenticationError,
    ConflictError,
    DomainValidationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitExceededError,
)
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.common.redis import RateLimiter
from agentops.common.security.passwords import PasswordHasher
from agentops.common.security.principal import Principal
from agentops.common.security.rbac import Permission, Role, parse_scopes
from agentops.common.security.tokens import TokenClaims, TokenCodec, TokenType
from agentops.contracts.events import AuditOutcome, AuditRecorded

logger = get_logger(__name__)
Clock = Callable[[], datetime]
INVALID_CREDENTIALS = "Invalid email or password"


@dataclass(frozen=True, slots=True)
class RequestMeta:
    ip_address: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    user: User


class AuditRecorder:
    """Writes the auth service's own audit entries in the same transaction as the action."""

    def __init__(self, session: AsyncSession, *, source_service: str, clock: Clock = utcnow) -> None:
        self._repo = AuditRepository(session)
        self._source = source_service
        self._clock = clock

    async def record(
        self,
        action: str,
        outcome: AuditOutcome,
        *,
        actor_type: str = "user",
        actor_id: str | None = None,
        actor_name: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> None:
        await self._repo.insert_if_absent(
            AuditEntry(
                id=uuid.uuid4(),
                occurred_at=self._clock(),
                actor_type=actor_type,
                actor_id=actor_id,
                actor_name=actor_name,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome.value,
                details=redact(details or {}),
                correlation_id=get_correlation_id(),
                ip_address=ip_address,
                source_service=self._source,
            )
        )


class AuthService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: AuthSettings,
        hasher: PasswordHasher,
        codec: TokenCodec,
        rate_limiter: RateLimiter,
        clock: Clock = utcnow,
    ) -> None:
        self._session = session
        self._settings = settings
        self._hasher = hasher
        self._codec = codec
        self._limiter = rate_limiter
        self._clock = clock
        self._users = UserRepository(session)
        self._tokens = RefreshTokenRepository(session)
        self._clients = ServiceClientRepository(session)
        self._audit = AuditRecorder(session, source_service=settings.service_name, clock=clock)
        self._lockout = LockoutPolicy(settings.login_max_failed_attempts, settings.login_lockout_seconds)

    # -- helpers -----------------------------------------------------------------------------------
    async def _fail(self, exc: Exception) -> NoReturn:
        """Persist failure bookkeeping (counters, audit) before surfacing the error."""
        await self._session.commit()
        raise exc

    async def _enforce_login_rate_limit(self, email: str, meta: RequestMeta) -> None:
        window = self._settings.login_rate_window_seconds
        checks = [(f"login:account:{email}", self._settings.login_rate_limit_per_account)]
        if meta.ip_address:
            checks.append((f"login:ip:{meta.ip_address}", self._settings.login_rate_limit_per_ip))
        for key, limit in checks:
            result = await self._limiter.hit(key, limit=limit, window_seconds=window)
            if not result.allowed:
                await self._audit.record(
                    "auth.login",
                    AuditOutcome.DENIED,
                    actor_name=email,
                    details={"reason": "rate_limited", "key": key.split(":")[1]},
                    ip_address=meta.ip_address,
                )
                await self._fail(RateLimitExceededError(result.retry_after, "Too many login attempts"))

    def _access_token_for(self, user: User) -> str:
        token, _ = self._codec.encode(
            subject=str(user.id),
            token_type=TokenType.ACCESS,
            ttl_seconds=self._settings.access_token_ttl_seconds,
            role=user.role,
            email=user.email,
            name=user.full_name or None,
        )
        return token

    async def _new_refresh_token(
        self, user: User, meta: RequestMeta, family_id: uuid.UUID | None
    ) -> tuple[str, RefreshToken]:
        raw = generate_refresh_token()
        record = RefreshToken(
            user_id=user.id,
            family_id=family_id or uuid.uuid4(),
            token_hash=hash_refresh_token(raw),
            expires_at=self._clock() + timedelta(seconds=self._settings.refresh_token_ttl_seconds),
            user_agent=(meta.user_agent or "")[:500] or None,
            ip_address=meta.ip_address,
        )
        await self._tokens.add(record)
        return raw, record

    # -- use cases ---------------------------------------------------------------------------------
    async def login(self, email: str, password: str, meta: RequestMeta) -> TokenPair:
        try:
            email = normalize_email(email)
        except DomainValidationError:
            self._hasher.verify_dummy(password)
            raise AuthenticationError(INVALID_CREDENTIALS) from None
        await self._enforce_login_rate_limit(email, meta)
        now = self._clock()
        user = await self._users.get_by_email(email)

        if user is None:
            self._hasher.verify_dummy(password)
            await self._audit.record(
                "auth.login",
                AuditOutcome.FAILURE,
                actor_name=email,
                details={"reason": "unknown_user"},
                ip_address=meta.ip_address,
            )
            await self._fail(AuthenticationError(INVALID_CREDENTIALS))

        audit_actor: dict[str, Any] = {
            "actor_id": str(user.id),
            "actor_name": user.email,
            "ip_address": meta.ip_address,
        }
        if not user.is_active:
            self._hasher.verify_dummy(password)
            await self._audit.record("auth.login", AuditOutcome.DENIED, details={"reason": "inactive"}, **audit_actor)
            await self._fail(AuthenticationError(INVALID_CREDENTIALS))
        if self._lockout.is_locked(user.locked_until, now):
            self._hasher.verify_dummy(password)
            await self._audit.record("auth.login", AuditOutcome.DENIED, details={"reason": "locked"}, **audit_actor)
            await self._fail(AuthenticationError(INVALID_CREDENTIALS))
        if not self._hasher.verify(user.password_hash, password):
            user.failed_login_attempts, locked_until = self._lockout.register_failure(user.failed_login_attempts, now)
            if locked_until is not None:
                user.locked_until = locked_until
            await self._audit.record(
                "auth.login",
                AuditOutcome.FAILURE,
                details={"reason": "bad_password", "locked": locked_until is not None},
                **audit_actor,
            )
            await self._fail(AuthenticationError(INVALID_CREDENTIALS))

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        if self._hasher.needs_rehash(user.password_hash):
            user.password_hash = self._hasher.hash(password)
        raw_refresh, _ = await self._new_refresh_token(user, meta, family_id=None)
        await self._audit.record("auth.login", AuditOutcome.SUCCESS, **audit_actor)
        return TokenPair(self._access_token_for(user), raw_refresh, self._settings.access_token_ttl_seconds, user)

    async def refresh(self, refresh_token: str, meta: RequestMeta) -> TokenPair:
        now = self._clock()
        record = await self._tokens.get_by_hash_for_update(hash_refresh_token(refresh_token))
        if record is None:
            raise AuthenticationError("Invalid refresh token")
        if record.revoked_at is not None:
            revoked = await self._tokens.revoke_family(record.family_id, now)
            await self._audit.record(
                "auth.refresh_token_reuse",
                AuditOutcome.DENIED,
                actor_id=str(record.user_id),
                resource_type="refresh_token_family",
                resource_id=str(record.family_id),
                details={"revoked_tokens": revoked},
                ip_address=meta.ip_address,
            )
            await self._fail(AuthenticationError("Refresh token reuse detected; session revoked"))
        if record.expires_at <= now:
            raise AuthenticationError("Refresh token has expired")
        user = await self._users.get(record.user_id)
        if user is None or not user.is_active:
            await self._tokens.revoke_family(record.family_id, now)
            await self._fail(AuthenticationError("Invalid refresh token"))

        raw_refresh, replacement = await self._new_refresh_token(user, meta, family_id=record.family_id)
        record.revoked_at = now
        record.replaced_by = replacement.id
        return TokenPair(self._access_token_for(user), raw_refresh, self._settings.access_token_ttl_seconds, user)

    async def logout(self, refresh_token: str, meta: RequestMeta) -> None:
        record = await self._tokens.get_by_hash_for_update(hash_refresh_token(refresh_token))
        if record is None:
            return  # idempotent: unknown tokens are already "logged out"
        await self._tokens.revoke_family(record.family_id, self._clock())
        await self._audit.record(
            "auth.logout", AuditOutcome.SUCCESS, actor_id=str(record.user_id), ip_address=meta.ip_address
        )

    async def issue_service_token(
        self, client_id: str, client_secret: str, scopes: list[str] | None, meta: RequestMeta
    ) -> tuple[str, TokenClaims]:
        client = await self._clients.get_by_client_id(client_id)
        if client is None or not client.is_active:
            self._hasher.verify_dummy(client_secret)
            await self._audit.record(
                "auth.service_token",
                AuditOutcome.FAILURE,
                actor_type="service",
                actor_id=client_id,
                details={"reason": "unknown_client"},
                ip_address=meta.ip_address,
            )
            await self._fail(AuthenticationError("Invalid client credentials"))
        if not self._hasher.verify(client.secret_hash, client_secret):
            await self._audit.record(
                "auth.service_token",
                AuditOutcome.FAILURE,
                actor_type="service",
                actor_id=client_id,
                details={"reason": "bad_secret"},
                ip_address=meta.ip_address,
            )
            await self._fail(AuthenticationError("Invalid client credentials"))
        granted = set(client.scopes)
        requested = set(scopes) if scopes else granted
        if not requested <= granted:
            await self._audit.record(
                "auth.service_token",
                AuditOutcome.DENIED,
                actor_type="service",
                actor_id=client_id,
                details={"requested": sorted(requested - granted)},
                ip_address=meta.ip_address,
            )
            await self._fail(PermissionDeniedError("Requested scopes exceed the client's grant"))
        token, claims = self._codec.encode(
            subject=f"service:{client.client_id}",
            token_type=TokenType.SERVICE,
            ttl_seconds=self._settings.service_token_ttl_seconds,
            scopes=sorted(requested),
            name=client.name or client.client_id,
        )
        await self._audit.record(
            "auth.service_token",
            AuditOutcome.SUCCESS,
            actor_type="service",
            actor_id=client_id,
            details={"scopes": sorted(requested)},
            ip_address=meta.ip_address,
        )
        return token, claims


class UserService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: AuthSettings,
        hasher: PasswordHasher,
        clock: Clock = utcnow,
    ) -> None:
        self._session = session
        self._settings = settings
        self._hasher = hasher
        self._clock = clock
        self._users = UserRepository(session)
        self._tokens = RefreshTokenRepository(session)
        self._audit = AuditRecorder(session, source_service=settings.service_name, clock=clock)

    async def get(self, user_id: uuid.UUID) -> User:
        user = await self._users.get(user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    async def get_active(self, user_id: str) -> User:
        try:
            uid = uuid.UUID(user_id)
        except ValueError as exc:
            raise AuthenticationError("Invalid subject") from exc
        user = await self._users.get(uid)
        if user is None or not user.is_active:
            raise AuthenticationError("User is not active")
        return user

    async def list(self, *, limit: int, offset: int) -> tuple[list[User], int]:
        return await self._users.list(limit=limit, offset=offset)

    async def create(self, *, actor: Principal, email: str, password: str, role: Role, full_name: str) -> User:
        email = normalize_email(email)
        validate_password_strength(password, min_length=self._settings.password_min_length)
        if await self._users.get_by_email(email):
            raise ConflictError("A user with this email already exists")
        user = await self._users.add(
            User(email=email, password_hash=self._hasher.hash(password), role=role.value, full_name=full_name)
        )
        await self._audit.record(
            "user.create",
            AuditOutcome.SUCCESS,
            actor_id=actor.subject,
            actor_name=actor.display_name,
            resource_type="user",
            resource_id=str(user.id),
            details={"email": email, "role": role.value},
        )
        return user

    async def update(
        self,
        *,
        actor: Principal,
        user_id: uuid.UUID,
        full_name: str | None,
        role: Role | None,
        is_active: bool | None,
    ) -> User:
        user = await self.get(user_id)
        changes: dict[str, Any] = {}
        demoting_admin = user.role == Role.ADMIN and ((role is not None and role != Role.ADMIN) or is_active is False)
        if demoting_admin and user.is_active and await self._users.count_active_admins() <= 1:
            raise ConflictError("Cannot remove the last active administrator")
        if full_name is not None and full_name != user.full_name:
            changes["full_name"] = full_name
            user.full_name = full_name
        if role is not None and role.value != user.role:
            changes["role"] = {"from": user.role, "to": role.value}
            user.role = role.value
        if is_active is not None and is_active != user.is_active:
            changes["is_active"] = is_active
            user.is_active = is_active
            if not is_active:
                await self._tokens.revoke_all_for_user(user.id, self._clock())
        if changes:
            await self._audit.record(
                "user.update",
                AuditOutcome.SUCCESS,
                actor_id=actor.subject,
                actor_name=actor.display_name,
                resource_type="user",
                resource_id=str(user.id),
                details=changes,
            )
        return user

    async def change_password(
        self, *, actor: Principal, user_id: uuid.UUID, current_password: str | None, new_password: str
    ) -> None:
        user = await self.get(user_id)
        is_self = actor.subject == str(user.id)
        if not is_self and not actor.has(Permission.USERS_MANAGE):
            raise PermissionDeniedError("Not allowed to change this user's password")
        if is_self and (current_password is None or not self._hasher.verify(user.password_hash, current_password)):
            raise AuthenticationError("Current password is incorrect")
        validate_password_strength(new_password, min_length=self._settings.password_min_length)
        user.password_hash = self._hasher.hash(new_password)
        await self._tokens.revoke_all_for_user(user.id, self._clock())
        await self._audit.record(
            "user.password_change",
            AuditOutcome.SUCCESS,
            actor_id=actor.subject,
            actor_name=actor.display_name,
            resource_type="user",
            resource_id=str(user.id),
            details={"by_admin": not is_self},
        )


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = AuditRepository(session)

    async def ingest(self, envelope: EventEnvelope) -> bool:
        """Persist an ``audit.recorded`` event. Idempotent on ``event_id``."""
        if envelope.event_type != AuditRecorded.EVENT_TYPE:
            raise NonRetryableError(f"Unexpected event type {envelope.event_type}")
        event = envelope.payload(AuditRecorded)
        return await self._repo.insert_if_absent(
            AuditEntry(
                id=envelope.event_id,
                occurred_at=event.occurred_at,
                actor_type=event.actor_type,
                actor_id=event.actor_id,
                actor_name=event.actor_name,
                action=event.action,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
                outcome=event.outcome.value,
                details=redact(event.details),
                correlation_id=envelope.correlation_id,
                ip_address=event.ip_address,
                source_service=event.source_service,
            )
        )

    async def search(self, filters: AuditFilter, *, limit: int, offset: int) -> tuple[list[AuditEntry], int]:
        return await self._repo.search(filters, limit=limit, offset=offset)


class BootstrapService:
    """Idempotently creates configured users and service clients at startup."""

    def __init__(self, *, session: AsyncSession, settings: AuthSettings, hasher: PasswordHasher) -> None:
        self._settings = settings
        self._hasher = hasher
        self._users = UserRepository(session)
        self._clients = ServiceClientRepository(session)

    async def run(self) -> dict[str, int]:
        config = self._settings.bootstrap_config()
        created_users = 0
        for user_spec in config.users:
            email = normalize_email(user_spec.email)
            if await self._users.get_by_email(email) is None:
                await self._users.add(
                    User(
                        email=email,
                        password_hash=self._hasher.hash(user_spec.resolved_password().get_secret_value()),
                        role=user_spec.role.value,
                        full_name=user_spec.full_name,
                    )
                )
                created_users += 1
        synced_clients = 0
        for client_spec in config.service_clients:
            scopes = parse_scopes(client_spec.scopes)
            unknown = set(client_spec.scopes) - {s.value for s in scopes}
            if unknown:
                raise ValueError(f"Unknown scopes for client {client_spec.client_id}: {sorted(unknown)}")
            secret = client_spec.resolved_secret().get_secret_value()
            desired = sorted(s.value for s in scopes)
            client = await self._clients.get_by_client_id(client_spec.client_id)
            if client is None:
                await self._clients.add(
                    ServiceClient(
                        client_id=client_spec.client_id,
                        secret_hash=self._hasher.hash(secret),
                        name=client_spec.name or client_spec.client_id,
                        scopes=desired,
                    )
                )
                synced_clients += 1
            elif client.scopes != desired or not self._hasher.verify(client.secret_hash, secret):
                client.scopes = desired
                client.secret_hash = self._hasher.hash(secret)
                synced_clients += 1
        return {"users_created": created_users, "clients_synced": synced_clients}
