"""Notification use cases: ingestion from platform events, per-user inbox, channels and durable delivery."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from prometheus_client import Counter
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.backoff import backoff_delay
from agentops.common.db import Database, utcnow
from agentops.common.errors import ConflictError, NotFoundError
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.common.security.principal import Principal
from agentops.common.security.rbac import roles_at_or_below
from agentops.contracts.events import NotificationCreated
from agentops.notifications.config import NotificationSettings
from agentops.notifications.models import Channel, Delivery, Notification, NotificationRead
from agentops.notifications.rules import notification_for, severity_at_least
from agentops.notifications.senders import DeliveryError, Message, Sender

logger = get_logger(__name__)
DELIVERIES = Counter("agentops_notification_deliveries_total", "Notification delivery attempts", ["channel", "outcome"])
# Known label combinations start at 0, so increase()/rate() also count the first event after a restart.
for _kind in ("webhook", "slack", "email"):
    for _outcome in ("delivered", "retrying", "failed"):
        DELIVERIES.labels(_kind, _outcome)


def _visible_to(principal: Principal) -> Any:
    user_id = uuid.UUID(principal.subject)
    roles = roles_at_or_below(principal.role) if principal.role else frozenset()
    return or_(
        Notification.user_id == user_id,
        and_(
            Notification.user_id.is_(None),
            or_(Notification.audience_role.is_(None), Notification.audience_role.in_(roles)),
        ),
    )


def message_for(notification: Notification, delivery_id: str) -> Message:
    return Message(
        delivery_id=delivery_id,
        notification_id=str(notification.id),
        type=notification.type,
        severity=notification.severity,
        title=notification.title,
        body=notification.body,
        incident_id=str(notification.incident_id) if notification.incident_id else None,
        link=notification.link,
        created_at=notification.created_at.isoformat(),
    )


class NotificationService:
    def __init__(self, session: AsyncSession, *, settings: NotificationSettings) -> None:
        self._session = session
        self._settings = settings

    async def ingest(self, envelope: EventEnvelope) -> NotificationCreated | None:
        """Create the notification for an event (idempotent per event) and queue channel deliveries."""
        spec = notification_for(envelope)
        if spec is None:
            return None
        if await self._session.scalar(select(Notification.id).where(Notification.source_event_id == envelope.event_id)):
            return None
        link = f"{self._settings.dashboard_url.rstrip('/')}/incidents/{spec.incident_id}" if spec.incident_id else None
        notification = Notification(
            source_event_id=envelope.event_id,
            audience_role=spec.audience_role,
            type=spec.type,
            severity=spec.severity,
            title=spec.title[:300],
            body=spec.body[:5000],
            incident_id=spec.incident_id,
            link=link,
            created_at=utcnow(),
        )
        self._session.add(notification)
        try:
            await self._session.flush()
        except IntegrityError:  # a concurrent consumer stored the same event first
            return None
        channels = (await self._session.execute(select(Channel).where(Channel.enabled.is_(True)))).scalars()
        for channel in channels:
            if (not channel.events or spec.type in channel.events) and severity_at_least(
                spec.severity, channel.min_severity
            ):
                self._session.add(Delivery(notification_id=notification.id, channel_id=channel.id))
        return NotificationCreated(
            notification_id=notification.id,
            audience_role=notification.audience_role,
            type=notification.type,
            severity=notification.severity,
            title=notification.title,
            body=notification.body,
            incident_id=notification.incident_id,
            link=notification.link,
            created_at=notification.created_at,
        )

    async def inbox(
        self, principal: Principal, *, unread_only: bool, limit: int, offset: int
    ) -> tuple[list[tuple[Notification, bool]], int, int]:
        user_id = uuid.UUID(principal.subject)
        read = select(NotificationRead.notification_id).where(NotificationRead.user_id == user_id).scalar_subquery()
        visible = _visible_to(principal)
        unread = int(
            await self._session.scalar(
                select(func.count()).select_from(Notification).where(visible, Notification.id.not_in(read))
            )
            or 0
        )
        conditions = [visible] + ([Notification.id.not_in(read)] if unread_only else [])
        total = int(await self._session.scalar(select(func.count()).select_from(Notification).where(*conditions)) or 0)
        rows = list(
            (
                await self._session.execute(
                    select(Notification)
                    .where(*conditions)
                    .order_by(Notification.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars()
        )
        read_ids = set(
            (
                await self._session.execute(
                    select(NotificationRead.notification_id).where(
                        NotificationRead.user_id == user_id, NotificationRead.notification_id.in_([n.id for n in rows])
                    )
                )
            ).scalars()
        )
        return [(n, n.id in read_ids) for n in rows], total, unread

    async def mark_read(self, principal: Principal, notification_id: uuid.UUID) -> None:
        exists = await self._session.scalar(
            select(Notification.id).where(Notification.id == notification_id, _visible_to(principal))
        )
        if exists is None:
            raise NotFoundError("Notification not found")
        user_id = uuid.UUID(principal.subject)
        if await self._session.get(NotificationRead, (notification_id, user_id)) is None:
            self._session.add(NotificationRead(notification_id=notification_id, user_id=user_id))

    async def mark_all_read(self, principal: Principal) -> int:
        items, _, _ = await self.inbox(principal, unread_only=True, limit=10_000, offset=0)
        user_id = uuid.UUID(principal.subject)
        for notification, _ in items:
            self._session.add(NotificationRead(notification_id=notification.id, user_id=user_id))
        return len(items)


class ChannelService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_channels(self) -> list[Channel]:
        return list((await self._session.execute(select(Channel).order_by(Channel.name))).scalars())

    async def get(self, channel_id: uuid.UUID) -> Channel:
        channel = await self._session.get(Channel, channel_id)
        if channel is None:
            raise NotFoundError("Channel not found")
        return channel

    async def create(
        self,
        *,
        kind: str,
        name: str,
        config: dict[str, Any],
        events: list[str],
        min_severity: str,
        enabled: bool,
        actor: str,
    ) -> Channel:
        if await self._session.scalar(select(Channel.id).where(Channel.name == name)):
            raise ConflictError(f"A channel named {name!r} already exists")
        channel = Channel(
            kind=kind,
            name=name,
            config=config,
            events=events,
            min_severity=min_severity,
            enabled=enabled,
            created_by=actor,
        )
        self._session.add(channel)
        await self._session.flush()
        return channel

    async def update(self, channel_id: uuid.UUID, changes: dict[str, Any]) -> Channel:
        channel = await self.get(channel_id)
        if (
            "name" in changes
            and changes["name"] != channel.name
            and await self._session.scalar(select(Channel.id).where(Channel.name == changes["name"]))
        ):
            raise ConflictError(f"A channel named {changes['name']!r} already exists")
        for key, value in changes.items():
            setattr(channel, key, value)
        channel.updated_at = utcnow()
        return channel

    async def delete(self, channel_id: uuid.UUID) -> None:
        await self._session.delete(await self.get(channel_id))

    async def deliveries(self, channel_id: uuid.UUID, limit: int) -> list[Delivery]:
        await self.get(channel_id)
        rows = await self._session.execute(
            select(Delivery).where(Delivery.channel_id == channel_id).order_by(Delivery.created_at.desc()).limit(limit)
        )
        return list(rows.scalars())


class DeliveryWorker:
    """Sends queued deliveries. Any number of replicas can run it: a delivery is claimed with a conditional update
    (``pending -> sending``) before sending, and deliveries left in ``sending`` by a crash are retried."""

    def __init__(self, db: Database, settings: NotificationSettings, senders: dict[str, Sender]) -> None:
        self._db = db
        self._settings = settings
        self._senders = senders

    def _retry_delay(self, attempts: int) -> float:
        return backoff_delay(
            attempts - 1,
            base=self._settings.delivery_retry_base_seconds,
            maximum=self._settings.delivery_retry_max_seconds,
        )

    async def run_once(self) -> int:
        now = utcnow()
        async with self._db.session() as session:
            await session.execute(
                update(Delivery)
                .where(
                    Delivery.status == "sending",
                    Delivery.updated_at < now - timedelta(seconds=self._settings.delivery_stuck_seconds),
                )
                .values(status="pending", updated_at=now)
                .execution_options(synchronize_session=False)
            )
            due = list(
                (
                    await session.execute(
                        select(Delivery.id)
                        .where(Delivery.status == "pending", Delivery.next_attempt_at <= now)
                        .order_by(Delivery.next_attempt_at)
                        .limit(self._settings.delivery_batch_size)
                    )
                ).scalars()
            )
        sent = 0
        for delivery_id in due:
            sent += await self._deliver(delivery_id)
        return sent

    async def _deliver(self, delivery_id: uuid.UUID) -> int:
        async with self._db.session() as session:
            claimed = await session.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id, Delivery.status == "pending")
                .values(status="sending", updated_at=utcnow())
                .execution_options(synchronize_session=False)
            )
            if getattr(claimed, "rowcount", 0) != 1:
                return 0
            delivery = await session.get(Delivery, delivery_id)
            assert delivery is not None
            notification = await session.get(Notification, delivery.notification_id)
            channel = await session.get(Channel, delivery.channel_id)
            assert notification is not None
            assert channel is not None
            message, kind, config = message_for(notification, str(delivery.id)), channel.kind, dict(channel.config)
        status: int | None = None
        error: DeliveryError | None = None
        try:
            status = await self._senders[kind].send(config, message)
        except DeliveryError as exc:
            error = exc
        except Exception as exc:  # an unexpected sender bug must not wedge the queue
            error = DeliveryError(f"{type(exc).__name__}: {exc}", retryable=True)
        async with self._db.session() as session:
            delivery = await session.get(Delivery, delivery_id)
            assert delivery is not None
            delivery.attempts += 1
            delivery.updated_at = utcnow()
            if error is None:
                DELIVERIES.labels(kind, "delivered").inc()
                delivery.status, delivery.delivered_at, delivery.response_status = "delivered", utcnow(), status
                delivery.last_error = None
            else:
                delivery.last_error, delivery.response_status = str(error)[:2000], error.status
                if error.retryable and delivery.attempts < self._settings.delivery_max_attempts:
                    delivery.status = "pending"
                    DELIVERIES.labels(kind, "retrying").inc()
                    delivery.next_attempt_at = utcnow() + timedelta(seconds=self._retry_delay(delivery.attempts))
                else:
                    delivery.status = "failed"
                    DELIVERIES.labels(kind, "failed").inc()
                logger.warning(
                    "notification_delivery_failed",
                    delivery_id=str(delivery_id),
                    channel_kind=kind,
                    attempts=delivery.attempts,
                    retry=delivery.status == "pending",
                    error=str(error),
                )
        return 1 if error is None else 0

    async def send_test(self, channel: Channel) -> dict[str, Any]:
        now = utcnow()
        message = Message(
            delivery_id=f"test-{uuid.uuid4()}",
            notification_id=str(uuid.uuid4()),
            type="test",
            severity="low",
            title=f"AgentOps test message for channel {channel.name}",
            body="If you can read this, the channel is configured correctly.",
            incident_id=None,
            link=self._settings.dashboard_url,
            created_at=now.isoformat(),
        )
        try:
            status = await self._senders[channel.kind].send(dict(channel.config), message)
        except DeliveryError as exc:
            return {"delivered": False, "status": exc.status, "error": str(exc), "retryable": exc.retryable}
        return {"delivered": True, "status": status, "error": None, "retryable": False}
