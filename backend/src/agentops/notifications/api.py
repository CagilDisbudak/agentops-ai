"""HTTP API of the notification service: per-user inbox and (admin) delivery channels."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, ValidationError, model_validator

from agentops.common.errors import DomainValidationError
from agentops.common.security.principal import Principal, require_permissions, require_user
from agentops.common.security.rbac import Permission
from agentops.notifications.senders import readiness_problems
from agentops.notifications.service import ChannelService, NotificationService

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])
ManageChannels = Depends(require_permissions(Permission.SETTINGS_WRITE))
User = Depends(require_user)
#: Channels may only reference variables meant for notifications, so a channel cannot turn another secret
#: (JWT key, database password, API keys) into an HMAC key or probe whether it is set.
ENV_NAME = r"^(NOTIFY|SLACK)_[A-Z0-9_]{1,58}$"
Severity = Literal["low", "medium", "high", "critical"]
NOTIFICATION_TYPES = (
    "incident.created",
    "incident.escalated",
    "incident.failed",
    "incident.resolved",
    "approval.requested",
    "approval.decided",
    "remediation.executed",
    "remediation.failed",
)
NotificationType = Literal[
    "incident.created",
    "incident.escalated",
    "incident.failed",
    "incident.resolved",
    "approval.requested",
    "approval.decided",
    "remediation.executed",
    "remediation.failed",
]


async def notification_service(request: Request) -> AsyncIterator[NotificationService]:
    container = request.app.state.container
    async with container.db.session() as session:
        yield NotificationService(session, settings=container.settings)


async def channel_service(request: Request) -> AsyncIterator[ChannelService]:
    async with request.app.state.container.db.session() as session:
        yield ChannelService(session)


Inbox = Annotated[NotificationService, Depends(notification_service)]
Channels = Annotated[ChannelService, Depends(channel_service)]


class NotificationOut(BaseModel):
    id: uuid.UUID
    type: str
    severity: str
    title: str
    body: str
    incident_id: uuid.UUID | None
    link: str | None
    audience_role: str | None
    created_at: datetime
    read: bool


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    total: int
    unread: int
    limit: int
    offset: int


class WebhookConfig(BaseModel):
    url: HttpUrl
    secret_env: str | None = Field(default=None, pattern=ENV_NAME, description="Env var holding the signing key")


class SlackConfig(BaseModel):
    webhook_url_env: str = Field(pattern=ENV_NAME, description="Env var holding the Slack incoming-webhook URL")


class EmailConfig(BaseModel):
    recipients: list[EmailStr] = Field(min_length=1, max_length=20)


_CONFIGS: dict[str, type[BaseModel]] = {"webhook": WebhookConfig, "slack": SlackConfig, "email": EmailConfig}


class ChannelIn(BaseModel):
    kind: Literal["webhook", "slack", "email"]
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any]
    events: list[NotificationType] = Field(default_factory=list, description="Empty = every notification type")
    min_severity: Severity = "low"
    enabled: bool = True

    @model_validator(mode="after")
    def _valid_config(self) -> ChannelIn:
        self.config = _CONFIGS[self.kind].model_validate(self.config).model_dump(mode="json")
        return self


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    config: dict[str, Any] | None = None
    events: list[NotificationType] | None = None
    min_severity: Severity | None = None
    enabled: bool | None = None


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    name: str
    config: dict[str, Any]
    events: list[str]
    min_severity: str
    enabled: bool
    created_by: str
    created_at: datetime
    updated_at: datetime
    problems: list[str] = Field(default_factory=list, description="What currently prevents delivery")


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    notification_id: uuid.UUID
    status: str
    attempts: int
    next_attempt_at: datetime
    last_error: str | None
    response_status: int | None
    delivered_at: datetime | None
    created_at: datetime


def _channel_out(request: Request, channel: Any) -> ChannelOut:
    out = ChannelOut.model_validate(channel)
    out.problems = readiness_problems(channel.kind, channel.config, request.app.state.container.settings)
    return out


@router.get("", response_model=NotificationPage, summary="My notifications (direct, my role and above, broadcast)")
async def inbox(
    service: Inbox,
    unread_only: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = User,
) -> NotificationPage:
    items, total, unread = await service.inbox(principal, unread_only=unread_only, limit=limit, offset=offset)
    return NotificationPage(
        items=[
            NotificationOut(
                id=n.id,
                type=n.type,
                severity=n.severity,
                title=n.title,
                body=n.body,
                incident_id=n.incident_id,
                link=n.link,
                audience_role=n.audience_role,
                created_at=n.created_at,
                read=read,
            )
            for n, read in items
        ],
        total=total,
        unread=unread,
        limit=limit,
        offset=offset,
    )


@router.get("/unread-count")
async def unread_count(service: Inbox, principal: Principal = User) -> dict[str, int]:
    _, _, unread = await service.inbox(principal, unread_only=True, limit=1, offset=0)
    return {"unread": unread}


@router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(notification_id: uuid.UUID, service: Inbox, principal: Principal = User) -> Response:
    await service.mark_read(principal, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/read-all")
async def mark_all_read(service: Inbox, principal: Principal = User) -> dict[str, int]:
    return {"marked": await service.mark_all_read(principal)}


@router.get("/channels", response_model=list[ChannelOut])
async def list_channels(request: Request, service: Channels, _: Principal = ManageChannels) -> list[ChannelOut]:
    return [_channel_out(request, c) for c in await service.list_channels()]


@router.post("/channels", response_model=ChannelOut, status_code=status.HTTP_201_CREATED)
async def create_channel(
    request: Request, body: ChannelIn, service: Channels, actor: Principal = ManageChannels
) -> ChannelOut:
    channel = await service.create(
        kind=body.kind,
        name=body.name,
        config=body.config,
        events=list(body.events),
        min_severity=body.min_severity,
        enabled=body.enabled,
        actor=actor.display_name,
    )
    await request.app.state.container.audit.emit(
        "notification_channel.create",
        principal=actor,
        resource_type="notification_channel",
        resource_id=str(channel.id),
        details={"kind": body.kind, "name": body.name},
    )
    return _channel_out(request, channel)


@router.patch("/channels/{channel_id}", response_model=ChannelOut)
async def update_channel(
    request: Request, channel_id: uuid.UUID, body: ChannelPatch, service: Channels, actor: Principal = ManageChannels
) -> ChannelOut:
    changes = body.model_dump(exclude_unset=True)
    if "config" in changes:
        kind = (await service.get(channel_id)).kind
        try:
            changes["config"] = _CONFIGS[kind].model_validate(changes["config"]).model_dump(mode="json")
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
            raise DomainValidationError(f"Invalid {kind} config: {problems}") from exc
    channel = await service.update(channel_id, changes)
    await request.app.state.container.audit.emit(
        "notification_channel.update",
        principal=actor,
        resource_type="notification_channel",
        resource_id=str(channel_id),
        details={"fields": sorted(changes)},
    )
    return _channel_out(request, channel)


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    request: Request, channel_id: uuid.UUID, service: Channels, actor: Principal = ManageChannels
) -> Response:
    await service.delete(channel_id)
    await request.app.state.container.audit.emit(
        "notification_channel.delete",
        principal=actor,
        resource_type="notification_channel",
        resource_id=str(channel_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/channels/{channel_id}/test", summary="Send a test message through the channel now")
async def send_test_message(
    request: Request, channel_id: uuid.UUID, service: Channels, actor: Principal = ManageChannels
) -> dict[str, Any]:
    channel = await service.get(channel_id)
    result: dict[str, Any] = await request.app.state.container.worker.send_test(channel)
    await request.app.state.container.audit.emit(
        "notification_channel.test",
        principal=actor,
        resource_type="notification_channel",
        resource_id=str(channel_id),
        details={"delivered": result["delivered"], "error": result["error"]},
    )
    return result


@router.get("/channels/{channel_id}/deliveries", response_model=list[DeliveryOut])
async def channel_deliveries(
    channel_id: uuid.UUID, service: Channels, limit: int = Query(50, ge=1, le=200), _: Principal = ManageChannels
) -> list[DeliveryOut]:
    return [DeliveryOut.model_validate(d) for d in await service.deliveries(channel_id, limit)]
