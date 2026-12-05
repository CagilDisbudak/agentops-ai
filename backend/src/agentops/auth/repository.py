"""SQLAlchemy repositories for the auth service."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.auth.models import AuditEntry, RefreshToken, ServiceClient, User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        result = await self.session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def add(self, user: User) -> User:
        self.session.add(user)
        await self.session.flush()
        return user

    async def list(self, *, limit: int, offset: int) -> tuple[list[User], int]:
        total = await self.session.scalar(select(func.count()).select_from(User)) or 0
        result = await self.session.execute(select(User).order_by(User.created_at).limit(limit).offset(offset))
        return list(result.scalars()), total

    async def count_active_admins(self) -> int:
        stmt = select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
        return await self.session.scalar(stmt) or 0


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_family(self, family_id: uuid.UUID, now: datetime) -> int:
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def revoke_all_for_user(self, user_id: uuid.UUID, now: datetime) -> int:
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)


class ServiceClientRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_client_id(self, client_id: str) -> ServiceClient | None:
        result = await self.session.execute(select(ServiceClient).where(ServiceClient.client_id == client_id))
        return result.scalar_one_or_none()

    async def add(self, client: ServiceClient) -> ServiceClient:
        self.session.add(client)
        await self.session.flush()
        return client


@dataclass(frozen=True, slots=True)
class AuditFilter:
    actor_id: str | None = None
    action: str | None = None
    action_prefix: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    outcome: str | None = None
    start: datetime | None = None
    end: datetime | None = None


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def insert_if_absent(self, entry: AuditEntry) -> bool:
        """Idempotent insert keyed by the event ID. Returns False if it already existed."""
        if await self.session.get(AuditEntry, entry.id) is not None:
            return False
        try:
            async with self.session.begin_nested():
                self.session.add(entry)
                await self.session.flush()
        except IntegrityError:
            return False
        return True

    async def search(self, filters: AuditFilter, *, limit: int, offset: int) -> tuple[list[AuditEntry], int]:
        conditions = []
        if filters.actor_id:
            conditions.append(AuditEntry.actor_id == filters.actor_id)
        if filters.action:
            conditions.append(AuditEntry.action == filters.action)
        if filters.action_prefix:
            conditions.append(AuditEntry.action.startswith(filters.action_prefix, autoescape=True))
        if filters.resource_type:
            conditions.append(AuditEntry.resource_type == filters.resource_type)
        if filters.resource_id:
            conditions.append(AuditEntry.resource_id == filters.resource_id)
        if filters.outcome:
            conditions.append(AuditEntry.outcome == filters.outcome)
        if filters.start:
            conditions.append(AuditEntry.occurred_at >= filters.start)
        if filters.end:
            conditions.append(AuditEntry.occurred_at <= filters.end)
        total = await self.session.scalar(select(func.count()).select_from(AuditEntry).where(*conditions)) or 0
        stmt = select(AuditEntry).where(*conditions).order_by(AuditEntry.occurred_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars()), total
