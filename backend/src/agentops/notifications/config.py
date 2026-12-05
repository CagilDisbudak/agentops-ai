from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr

from agentops.common.config import BaseServiceSettings


class NotificationSettings(BaseServiceSettings):
    service_name: str = "notification-service"
    consumer_group: str = "notification-service"
    #: Base URL of the dashboard, used for links in notifications.
    dashboard_url: str = "http://localhost:3000"

    delivery_poll_interval_seconds: float = Field(default=2.0, ge=0.05, le=60)
    delivery_batch_size: int = Field(default=20, ge=1, le=500)
    delivery_max_attempts: int = Field(default=5, ge=1, le=20)
    delivery_retry_base_seconds: float = Field(default=2.0, ge=0.01, le=600)
    delivery_retry_max_seconds: float = Field(default=300.0, ge=0.1, le=86_400)
    delivery_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    #: A delivery stuck in ``sending`` this long (crashed worker) is retried.
    delivery_stuck_seconds: float = Field(default=300.0, ge=10)
    #: Webhook hosts allowed even though they resolve to private addresses (comma-separated). Everything else
    #: must resolve to public addresses, so channels cannot be pointed at internal services.
    webhook_allowed_private_hosts: str = ""

    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65_535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "agentops@localhost"
    smtp_starttls: bool = True
    smtp_ssl: bool = False

    @property
    def allowed_private_hosts(self) -> frozenset[str]:
        return frozenset(h.strip().lower() for h in self.webhook_allowed_private_hosts.split(",") if h.strip())


@lru_cache
def get_settings() -> NotificationSettings:
    return NotificationSettings()
