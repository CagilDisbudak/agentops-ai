from __future__ import annotations

from functools import lru_cache
from typing import Literal

import httpx
from pydantic import Field, field_validator

from agentops.common.config import BaseServiceSettings

DemoRole = Literal["user", "order", "payment", "inventory"]

#: Dependencies each demo service declares via ``/service-info`` (used for the topology graph).
ROLE_DEPENDENCIES: dict[str, list[str]] = {
    "user": ["postgres"],
    "payment": ["postgres"],
    "inventory": ["postgres", "kafka"],
    "order": ["user-service", "inventory-service", "payment-service", "postgres", "kafka"],
}

ROLE_DISPLAY_NAMES: dict[str, str] = {
    "user": "User Service",
    "order": "Order Service",
    "payment": "Payment Service",
    "inventory": "Inventory Service",
}


class DemoSettings(BaseServiceSettings):
    service_name: str = "user-service"
    demo_role: DemoRole = "user"

    user_service_url: str = "http://user-service:9001"
    inventory_service_url: str = "http://inventory-service:9004"
    payment_service_url: str = "http://payment-service:9003"
    peer_timeout_seconds: float = Field(default=5.0, gt=0)

    #: Unreachable database used while the ``db_failure`` fault is active (produces genuine errors).
    db_failure_url: str = "postgresql+asyncpg://agentops:unreachable@127.0.0.1:1/agentops"
    payment_decline_above_cents: int = Field(default=200_000, gt=0)
    #: Share of payments declined at random ("card_declined") for realistic business noise.
    payment_random_decline_rate: float = Field(default=0.02, ge=0, le=1)
    seed_users: int = Field(default=25, ge=1, le=1000)
    seed_products: int = Field(default=30, ge=1, le=1000)
    restock_threshold: int = Field(default=10, ge=0)
    restock_amount: int = Field(default=100, ge=1)

    inventory_consumer_group: str = "demo-inventory"
    log_shipping_enabled: bool = True

    @field_validator("user_service_url", "inventory_service_url", "payment_service_url")
    @classmethod
    def _valid_peer_url(cls, value: str) -> str:
        """Fail fast at startup instead of returning 500s on every request."""
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL as exc:
            raise ValueError(f"Invalid service URL {value!r}: {exc}") from exc
        if url.scheme not in ("http", "https") or not url.host:
            raise ValueError(f"Service URL must be an absolute http(s) URL: {value!r}")
        return value

    #: Exit code used by the ``crash`` fault.
    crash_exit_code: int = 1


@lru_cache
def get_settings() -> DemoSettings:
    return DemoSettings()
