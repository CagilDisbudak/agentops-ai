"""Notification service (FR-NOT-1..3): in-app inbox with audiences, signed webhooks with retries, Slack, email,
channel management, SSRF protection."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from redis.asyncio import Redis

from agentops.common.db import Database, utcnow
from agentops.common.events import InMemoryEventBus
from agentops.common.security.tokens import TokenType
from agentops.contracts.events import (
    ApprovalDecided,
    ApprovalExecuted,
    ApprovalRequested,
    ApprovalStatus,
    IncidentCreated,
    IncidentStatus,
    IncidentStatusChanged,
    IncidentUpdated,
    RiskLevel,
    Severity,
)
from agentops.contracts.topics import APPROVALS_EVENTS, INCIDENTS_EVENTS, NOTIFICATIONS_EVENTS
from agentops.notifications.config import NotificationSettings
from agentops.notifications.main import NotificationContainer, build_container, create_notification_app
from agentops.notifications.models import Delivery
from agentops.notifications.senders import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature
from tests.api.test_detection_e2e import common
from tests.conftest import SharedDatabase, bearer

INCIDENT_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
USERS = {
    "viewer": "00000000-0000-0000-0000-00000000000a",
    "engineer": "00000000-0000-0000-0000-00000000000b",
    "admin": "00000000-0000-0000-0000-00000000000c",
}
HOSTS = {"hooks.example.com": ["93.184.216.34"], "internal.example.com": ["10.0.0.5"], "receiver.test": ["127.0.0.1"]}


@dataclass
class Receiver:
    responses: list[int] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.responses.pop(0) if self.responses else 200)


class FakeSmtp:
    """Just enough SMTP for smtplib: records the DATA of each message."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.port = 0
        self._server: asyncio.base_events.Server | None = None

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def reply(line: str) -> None:
            writer.write(f"{line}\r\n".encode())
            await writer.drain()

        await reply("220 fake ESMTP")
        while line := (await reader.readline()).decode().strip():
            verb = line.split(" ", 1)[0].upper()
            if verb in ("EHLO", "HELO"):
                await reply("250 fake")
            elif verb in ("MAIL", "RCPT", "RSET", "NOOP"):
                await reply("250 OK")
            elif verb == "DATA":
                await reply("354 go ahead")
                data = []
                while (chunk := (await reader.readline()).decode()) not in (".\r\n", ""):
                    data.append(chunk)
                self.messages.append("".join(data))
                await reply("250 queued")
            elif verb == "QUIT":
                await reply("221 bye")
                break
        writer.close()

    async def __aenter__(self) -> FakeSmtp:
        self._server = await asyncio.start_server(self._session, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self._server is not None
        self._server.close()


@dataclass
class Env:
    app: FastAPI
    client: httpx.AsyncClient
    bus: InMemoryEventBus
    receiver: Receiver
    smtp: FakeSmtp
    database: Database

    @property
    def container(self) -> NotificationContainer:
        container: NotificationContainer = self.app.state.container
        return container

    async def inbox(self, headers: dict[str, str], **params: Any) -> dict[str, Any]:
        response = await self.client.get("/api/v1/notifications", headers=headers, params=params)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body


@pytest.fixture
def users(make_token: Callable[..., str]) -> dict[str, dict[str, str]]:
    return {role: bearer(make_token(role, subject=subject)) for role, subject in USERS.items()}


@pytest.fixture
async def env(database: Database, redis: Redis, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Env]:
    monkeypatch.setenv("NOTIFY_TEST_WEBHOOK_SECRET", "whsec-test-123")
    async with FakeSmtp() as smtp:
        bus, receiver = InMemoryEventBus("notifications"), Receiver()
        settings = NotificationSettings(
            **common(
                dashboard_url="https://agentops.example",
                smtp_host="127.0.0.1",
                smtp_port=smtp.port,
                smtp_starttls=False,
                smtp_from="alerts@agentops.example",
                delivery_retry_base_seconds=0.01,
                delivery_max_attempts=3,
                webhook_allowed_private_hosts="receiver.test",
            )
        )

        def factory(s: NotificationSettings) -> NotificationContainer:
            return build_container(
                s,
                redis=redis,
                bus=bus,
                db=SharedDatabase(database),
                http=httpx.AsyncClient(transport=httpx.MockTransport(receiver)),
                resolver=lambda host: HOSTS[host],
            )

        app = create_notification_app(settings, container_factory=factory, run_worker=False)
        async with (
            LifespanManager(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://n") as client,
        ):
            yield Env(app, client, bus, receiver, smtp, database)


def incident(cls: Any = IncidentCreated, **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "incident_id": INCIDENT_ID,
        "number": 12,
        "title": "Payment database down",
        "severity": Severity.HIGH,
        "status": IncidentStatus.OPEN,
        "affected_services": ["payment-service"],
        "rule_id": "db_connection_failure",
        "created_at": utcnow(),
    }
    values.update(overrides)
    return cls(**values)


def approval(cls: Any = ApprovalRequested, **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "approval_id": uuid.uuid4(),
        "incident_id": INCIDENT_ID,
        "action": "restart_demo_service",
        "parameters": {"service": "payment-service"},
        "risk_level": RiskLevel.MEDIUM,
        "status": ApprovalStatus.PENDING,
    }
    if cls is ApprovalRequested:
        values |= {"reasoning": "Process exited", "expected_impact": "Short downtime"}
    values.update(overrides)
    return cls(**values)


async def channel(env: Env, users: dict[str, dict[str, str]], **body: Any) -> dict[str, Any]:
    response = await env.client.post("/api/v1/notifications/channels", headers=users["admin"], json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


class TestInbox:
    async def test_incident_lifecycle_notifies_everyone_once(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        envelope = await env.bus.publish(INCIDENTS_EVENTS, incident())
        await env.bus.publish_envelope(INCIDENTS_EVENTS, envelope)  # redelivery
        await env.bus.publish(INCIDENTS_EVENTS, incident(IncidentStatusChanged, status=IncidentStatus.INVESTIGATING))
        for role in USERS:
            page = await env.inbox(users[role])
            assert [(n["type"], n["read"]) for n in page["items"]] == [("incident.created", False)]
        [item] = (await env.inbox(users["viewer"]))["items"]
        assert item["title"] == "INC-0012 opened: Payment database down"
        assert item["link"] == f"https://agentops.example/incidents/{INCIDENT_ID}" and item["severity"] == "high"
        [announced] = [e.data for e in env.bus.envelopes(NOTIFICATIONS_EVENTS, "notification.created")]
        assert announced["audience_role"] is None and announced["notification_id"] == item["id"]

        assert (
            await env.client.post(f"/api/v1/notifications/{item['id']}/read", headers=users["viewer"])
        ).status_code == 204
        assert (await env.inbox(users["viewer"]))["unread"] == 0
        assert (await env.inbox(users["engineer"]))["unread"] == 1  # read state is per user
        assert (await env.inbox(users["viewer"], unread_only=True))["items"] == []

    async def test_audiences_escalation_failure_resolution(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        await env.bus.publish(APPROVALS_EVENTS, approval())
        await env.bus.publish(
            APPROVALS_EVENTS,
            approval(ApprovalDecided, status=ApprovalStatus.APPROVED, decided_by="alice@example.com", comment="ok"),
        )
        await env.bus.publish(
            APPROVALS_EVENTS,
            approval(
                ApprovalExecuted,
                status=ApprovalStatus.FAILED,
                executed_by="mcp-server",
                success=False,
                result={"error": "container missing"},
            ),
        )
        await env.bus.publish(
            INCIDENTS_EVENTS, incident(IncidentUpdated, severity=Severity.CRITICAL, previous_severity=Severity.HIGH)
        )
        await env.bus.publish(
            INCIDENTS_EVENTS, incident(IncidentUpdated, severity=Severity.HIGH, previous_severity=Severity.CRITICAL)
        )  # de-escalation
        await env.bus.publish(INCIDENTS_EVENTS, incident(IncidentStatusChanged, status=IncidentStatus.FAILED))
        assert [n["type"] for n in (await env.inbox(users["viewer"]))["items"]] == [
            "incident.failed",
            "incident.escalated",
        ]
        engineer = [n["type"] for n in (await env.inbox(users["engineer"]))["items"]]
        assert engineer == [
            "incident.failed",
            "incident.escalated",
            "remediation.failed",
            "approval.decided",
            "approval.requested",
        ]
        admin = await env.inbox(users["admin"])
        assert [n["type"] for n in admin["items"]] == engineer  # engineer audience includes admins
        failed = next(n for n in admin["items"] if n["type"] == "remediation.failed")
        assert failed["severity"] == "high" and "container missing" in failed["body"]

        hidden = next(n for n in admin["items"] if n["type"] == "approval.requested")
        missing = await env.client.post(f"/api/v1/notifications/{hidden['id']}/read", headers=users["viewer"])
        assert missing.status_code == 404
        marked = await env.client.post("/api/v1/notifications/read-all", headers=users["engineer"])
        assert marked.json() == {"marked": 5}
        count = await env.client.get("/api/v1/notifications/unread-count", headers=users["engineer"])
        assert count.json() == {"unread": 0}

    async def test_inbox_requires_a_user(self, env: Env, make_token: Callable[..., str]) -> None:
        assert (await env.client.get("/api/v1/notifications")).status_code == 401
        service = make_token(subject="agent-service", token_type=TokenType.SERVICE, scopes=["incidents:read"])
        assert (await env.client.get("/api/v1/notifications", headers=bearer(service))).status_code == 403


class TestChannels:
    async def test_signed_webhook_with_filters_and_retries(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        hook = await channel(
            env,
            users,
            kind="webhook",
            name="ops-hook",
            min_severity="high",
            events=["incident.created", "approval.requested"],
            config={"url": "https://hooks.example.com/agentops", "secret_env": "NOTIFY_TEST_WEBHOOK_SECRET"},
        )
        assert hook["problems"] == [] and hook["config"]["url"] == "https://hooks.example.com/agentops"
        env.receiver.responses = [503, 200]
        await env.bus.publish(INCIDENTS_EVENTS, incident())  # high -> delivered
        await env.bus.publish(INCIDENTS_EVENTS, incident(severity=Severity.LOW, number=13))  # below min severity
        await env.bus.publish(APPROVALS_EVENTS, approval())  # medium -> filtered out
        await env.bus.publish(INCIDENTS_EVENTS, incident(IncidentStatusChanged, status=IncidentStatus.FAILED))

        assert await env.container.worker.run_once() == 0  # 503: retried later
        [delivery] = (
            await env.client.get(f"/api/v1/notifications/channels/{hook['id']}/deliveries", headers=users["admin"])
        ).json()
        assert (delivery["status"], delivery["attempts"], delivery["response_status"]) == ("pending", 1, 503)
        await asyncio.sleep(0.05)
        assert await env.container.worker.run_once() == 1
        [delivery] = (
            await env.client.get(f"/api/v1/notifications/channels/{hook['id']}/deliveries", headers=users["admin"])
        ).json()
        assert (delivery["status"], delivery["attempts"], delivery["response_status"]) == ("delivered", 2, 200)

        request = env.receiver.requests[-1]
        assert verify_signature(
            "whsec-test-123", request.headers[TIMESTAMP_HEADER], request.content, request.headers[SIGNATURE_HEADER]
        )
        assert not verify_signature(
            "wrong-secret", request.headers[TIMESTAMP_HEADER], request.content, request.headers[SIGNATURE_HEADER]
        )
        payload = json.loads(request.content)
        assert payload["type"] == "incident.created" and payload["delivery_id"] == delivery["id"]
        assert request.headers["X-AgentOps-Event"] == "incident.created"

    async def test_permanent_failures_and_stuck_deliveries(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        hook = await channel(env, users, kind="webhook", name="strict", config={"url": "https://hooks.example.com/x"})
        env.receiver.responses = [410]
        await env.bus.publish(INCIDENTS_EVENTS, incident())
        await env.container.worker.run_once()
        [delivery] = (
            await env.client.get(f"/api/v1/notifications/channels/{hook['id']}/deliveries", headers=users["admin"])
        ).json()
        assert (delivery["status"], delivery["attempts"]) == ("failed", 1)

        async with env.database.session() as session:
            row = await session.get(Delivery, uuid.UUID(delivery["id"]))
            assert row is not None
            row.status, row.updated_at = "sending", utcnow() - timedelta(hours=1)  # a worker crashed mid-send
        assert await env.container.worker.run_once() == 1
        [delivery] = (
            await env.client.get(f"/api/v1/notifications/channels/{hook['id']}/deliveries", headers=users["admin"])
        ).json()
        assert delivery["status"] == "delivered"

    async def test_webhooks_cannot_target_internal_addresses(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        internal = await channel(
            env, users, kind="webhook", name="internal", config={"url": "http://internal.example.com/hook"}
        )
        allowed = await channel(
            env, users, kind="webhook", name="local-receiver", config={"url": "http://receiver.test:9000/hook"}
        )
        refused = await env.client.post(f"/api/v1/notifications/channels/{internal['id']}/test", headers=users["admin"])
        assert refused.json()["delivered"] is False and "non-public address" in refused.json()["error"]
        ok = await env.client.post(f"/api/v1/notifications/channels/{allowed['id']}/test", headers=users["admin"])
        assert ok.json() == {"delivered": True, "status": 200, "error": None, "retryable": False}
        assert [r.url.host for r in env.receiver.requests] == ["receiver.test"]

    async def test_slack(self, env: Env, users: dict[str, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
        slack = await channel(env, users, kind="slack", name="slack", config={"webhook_url_env": "SLACK_TEST_URL"})
        assert slack["problems"] == ["environment variable SLACK_TEST_URL is not set"]
        result = (
            await env.client.post(f"/api/v1/notifications/channels/{slack['id']}/test", headers=users["admin"])
        ).json()
        assert result["delivered"] is False and "SLACK_TEST_URL" in result["error"]
        monkeypatch.setenv("SLACK_TEST_URL", "https://evil.example.com/steal")
        result = (
            await env.client.post(f"/api/v1/notifications/channels/{slack['id']}/test", headers=users["admin"])
        ).json()
        assert result["delivered"] is False and "hooks.slack.com" in result["error"]
        monkeypatch.setenv("SLACK_TEST_URL", "https://hooks.slack.com/services/T/B/X")
        await env.bus.publish(INCIDENTS_EVENTS, incident())
        assert await env.container.worker.run_once() == 1
        text = json.loads(env.receiver.requests[-1].content)["text"]
        assert text.startswith("*[HIGH] INC-0012 opened") and "Open in AgentOps" in text

    async def test_email(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        mail = await channel(
            env,
            users,
            kind="email",
            name="oncall-mail",
            events=["incident.created"],
            config={"recipients": ["oncall@example.com"]},
        )
        await env.bus.publish(INCIDENTS_EVENTS, incident())
        assert await env.container.worker.run_once() == 1
        [message] = env.smtp.messages
        assert "Subject: [AgentOps HIGH] INC-0012 opened: Payment database down" in message
        assert "To: oncall@example.com" in message and "https://agentops.example/incidents/" in message
        tested = await env.client.post(f"/api/v1/notifications/channels/{mail['id']}/test", headers=users["admin"])
        assert tested.json()["delivered"] is True and len(env.smtp.messages) == 2

    async def test_channel_management_and_validation(self, env: Env, users: dict[str, dict[str, str]]) -> None:
        url = "/api/v1/notifications/channels"
        base = {"kind": "webhook", "name": "hook", "config": {"url": "https://hooks.example.com/a"}}
        assert (await env.client.post(url, headers=users["engineer"], json=base)).status_code == 403
        for bad in (
            {**base, "config": {"url": "ftp://x"}},
            {**base, "config": {"url": "https://a", "secret_env": "lower"}},
            {**base, "config": {"url": "https://a", "secret_env": "JWT_SECRET"}},  # not a notification variable
            {**base, "events": ["user.deleted"]},
            {"kind": "email", "name": "m", "config": {"recipients": ["no"]}},
            {"kind": "pager", "name": "p", "config": {}},
        ):
            assert (await env.client.post(url, headers=users["admin"], json=bad)).status_code == 422, bad
        created = await channel(env, users, **base)
        assert (await env.client.post(url, headers=users["admin"], json=base)).status_code == 409
        patched = await env.client.patch(
            f"{url}/{created['id']}",
            headers=users["admin"],
            json={"enabled": False, "config": {"url": "https://hooks.example.com/b"}},
        )
        assert patched.status_code == 200 and patched.json()["enabled"] is False
        bad_patch = await env.client.patch(f"{url}/{created['id']}", headers=users["admin"], json={"config": {}})
        assert bad_patch.status_code == 422
        await env.bus.publish(INCIDENTS_EVENTS, incident())  # disabled channel: no delivery
        assert (await env.client.get(f"{url}/{created['id']}/deliveries", headers=users["admin"])).json() == []
        assert (await env.client.delete(f"{url}/{created['id']}", headers=users["admin"])).status_code == 204
        assert (await env.client.get(f"{url}/{created['id']}/deliveries", headers=users["admin"])).status_code == 404
        listed = (await env.client.get(url, headers=users["admin"])).json()
        assert listed == []
