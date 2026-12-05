"""External delivery: signed webhooks (FR-NOT-2), Slack incoming webhooks and SMTP email (FR-NOT-3).

Secrets (webhook signing keys, Slack webhook URLs, SMTP password) come from the environment; a channel only names
the variable. Webhook targets must resolve to public addresses unless explicitly allowed, so a channel cannot be
used to reach internal services (SSRF).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
import smtplib
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from agentops.notifications.config import NotificationSettings

SIGNATURE_HEADER = "X-AgentOps-Signature"
TIMESTAMP_HEADER = "X-AgentOps-Timestamp"
EVENT_HEADER = "X-AgentOps-Event"
DELIVERY_HEADER = "X-AgentOps-Delivery"
SLACK_HOST = "hooks.slack.com"


class DeliveryError(Exception):
    def __init__(self, message: str, *, retryable: bool, status: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status


@dataclass(frozen=True)
class Message:
    delivery_id: str
    notification_id: str
    type: str
    severity: str
    title: str
    body: str
    incident_id: str | None
    link: str | None
    created_at: str

    def payload(self) -> dict[str, Any]:
        return {
            "id": self.notification_id,
            "delivery_id": self.delivery_id,
            "type": self.type,
            "severity": self.severity,
            "title": self.title,
            "body": self.body,
            "incident_id": self.incident_id,
            "link": self.link,
            "created_at": self.created_at,
        }


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """``sha256=<hex HMAC-SHA256(secret, "<timestamp>." + body)>``; the timestamp is signed to prevent replays."""
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, timestamp: str, body: bytes, signature: str, *, tolerance_seconds: int = 300) -> bool:
    """Reference verification for webhook receivers (also used by the tests)."""
    if abs(time.time() - int(timestamp)) > tolerance_seconds:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


_ALLOWED_ENV = re.compile(r"^(NOTIFY|SLACK)_[A-Z0-9_]{1,58}$")


def env_secret(name: str | None, purpose: str) -> str | None:
    if not name:
        return None
    if not _ALLOWED_ENV.match(name):  # also guards channels stored before the API rule existed
        raise DeliveryError(f"{purpose}: {name} is not a NOTIFY_* or SLACK_* variable", retryable=False)
    value = os.environ.get(name)
    if not value:
        raise DeliveryError(f"{purpose}: environment variable {name} is not set", retryable=False)
    return value


Resolver = Callable[[str], list[str]]


def _resolve(host: str) -> list[str]:
    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None)})


async def ensure_public_target(url: str, allowed_private: frozenset[str], resolver: Resolver = _resolve) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise DeliveryError("Webhook URL must be an absolute http(s) URL", retryable=False)
    host = parts.hostname.lower()
    if host in allowed_private:
        return
    try:
        addresses = await asyncio.to_thread(resolver, host)
    except OSError as exc:
        raise DeliveryError(f"Cannot resolve {host}: {exc}", retryable=True) from exc
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise DeliveryError(
                f"{host} resolves to a non-public address ({address}); add it to WEBHOOK_ALLOWED_PRIVATE_HOSTS "
                "if this is intended",
                retryable=False,
            )


class Sender(Protocol):
    async def send(self, config: dict[str, Any], message: Message) -> int | None: ...


def _http_result(response: httpx.Response, target: str) -> int:
    if response.is_success:
        return response.status_code
    retryable = response.status_code in (408, 425, 429) or response.status_code >= 500
    raise DeliveryError(
        f"{target} returned HTTP {response.status_code}", retryable=retryable, status=response.status_code
    )


class WebhookSender:
    def __init__(self, http: httpx.AsyncClient, settings: NotificationSettings, resolver: Resolver = _resolve) -> None:
        self._http = http
        self._settings = settings
        self._resolver = resolver

    async def send(self, config: dict[str, Any], message: Message) -> int | None:
        url = str(config["url"])
        await ensure_public_target(url, self._settings.allowed_private_hosts, self._resolver)
        body = json.dumps(message.payload(), separators=(",", ":")).encode()
        headers = {"Content-Type": "application/json", EVENT_HEADER: message.type, DELIVERY_HEADER: message.delivery_id}
        secret = env_secret(config.get("secret_env"), "Webhook signing secret")
        if secret:
            timestamp = str(int(time.time()))
            headers[TIMESTAMP_HEADER] = timestamp
            headers[SIGNATURE_HEADER] = sign(secret, timestamp, body)
        try:
            response = await self._http.post(
                url, content=body, headers=headers, timeout=self._settings.delivery_timeout_seconds
            )
        except httpx.HTTPError as exc:
            raise DeliveryError(f"Webhook unreachable: {type(exc).__name__}", retryable=True) from exc
        return _http_result(response, "Webhook")


class SlackSender:
    def __init__(self, http: httpx.AsyncClient, settings: NotificationSettings) -> None:
        self._http = http
        self._settings = settings

    async def send(self, config: dict[str, Any], message: Message) -> int | None:
        url = env_secret(config.get("webhook_url_env"), "Slack webhook URL")
        if not url or urlsplit(url).scheme != "https" or urlsplit(url).hostname != SLACK_HOST:
            raise DeliveryError(f"Slack webhook URLs must be https://{SLACK_HOST}/...", retryable=False)
        link = f"\n<{message.link}|Open in AgentOps>" if message.link else ""
        text = f"*[{message.severity.upper()}] {message.title}*\n{message.body}{link}"
        try:
            response = await self._http.post(url, json={"text": text}, timeout=self._settings.delivery_timeout_seconds)
        except httpx.HTTPError as exc:
            raise DeliveryError(f"Slack unreachable: {type(exc).__name__}", retryable=True) from exc
        return _http_result(response, "Slack")


class EmailSender:
    def __init__(self, settings: NotificationSettings) -> None:
        self._settings = settings

    def _send_sync(self, recipients: list[str], message: Message) -> None:
        s = self._settings
        assert s.smtp_host is not None
        email = EmailMessage()
        email["Subject"] = f"[AgentOps {message.severity.upper()}] {message.title}"[:250]
        email["From"] = s.smtp_from
        email["To"] = ", ".join(recipients)
        email.set_content(f"{message.body}\n\n{message.link or ''}\n\n-- AgentOps ({message.type})")
        smtp_cls = smtplib.SMTP_SSL if s.smtp_ssl else smtplib.SMTP
        with smtp_cls(s.smtp_host, s.smtp_port, timeout=s.delivery_timeout_seconds) as smtp:
            if s.smtp_starttls and not s.smtp_ssl:
                smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(email)

    async def send(self, config: dict[str, Any], message: Message) -> int | None:
        if not self._settings.smtp_host:
            raise DeliveryError("Email is not configured (SMTP_HOST)", retryable=False)
        recipients = list(config.get("recipients") or [])
        try:
            await asyncio.to_thread(self._send_sync, recipients, message)
        except smtplib.SMTPRecipientsRefused as exc:
            raise DeliveryError(f"SMTP refused recipients: {sorted(exc.recipients)}", retryable=False) from exc
        except smtplib.SMTPAuthenticationError as exc:
            raise DeliveryError("SMTP authentication failed", retryable=False) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise DeliveryError(f"SMTP delivery failed: {type(exc).__name__}: {exc}", retryable=True) from exc
        return None


def readiness_problems(kind: str, config: dict[str, Any], settings: NotificationSettings) -> list[str]:
    """What prevents a channel from delivering right now (shown in the API, checked again at send time)."""
    problems = []
    for key in ("secret_env", "webhook_url_env"):
        name = config.get(key)
        if name and not _ALLOWED_ENV.match(name):
            problems.append(f"{key} must name a NOTIFY_* or SLACK_* variable")
            continue
        if name and not os.environ.get(name):
            problems.append(f"environment variable {name} is not set")
    if kind == "email" and not settings.smtp_host:
        problems.append("SMTP_HOST is not configured")
    return problems
