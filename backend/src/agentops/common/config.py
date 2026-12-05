"""Environment-based configuration shared by every service.

Each service subclasses :class:`BaseServiceSettings` and adds its own fields. Values come from
environment variables (case-insensitive) and an optional ``.env`` file. Production deployments
refuse to start with insecure defaults.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentops.common.secrets_policy import database_password, weak_secret_reason

INSECURE_DEV_JWT_SECRET = "insecure-development-secret-change-me-0123456789"  # noqa: S105


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class BaseServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # `KEY=` (e.g. from docker compose `${KEY:-}`) means "not set": defaults apply, secrets stay None.
        env_ignore_empty=True,
    )

    # --- Service identity -------------------------------------------------------------------------
    service_name: str = "agentops"
    environment: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"
    log_json: bool = True

    # --- PostgreSQL -------------------------------------------------------------------------------
    database_url: str = "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops"
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=5, ge=0, le=100)
    database_echo: bool = False

    # --- Redis ------------------------------------------------------------------------------------
    redis_url: str = "redis://localhost:6379/0"

    # --- Kafka ------------------------------------------------------------------------------------
    kafka_enabled: bool = True
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_max_retries: int = Field(default=5, ge=0, le=20)
    kafka_retry_base_delay_seconds: float = Field(default=0.5, gt=0)
    kafka_retry_max_delay_seconds: float = Field(default=30.0, gt=0)
    kafka_idempotency_ttl_seconds: int = Field(default=7 * 24 * 3600, gt=0)

    # --- JWT (verification in every service, signing in auth-service) ------------------------------
    jwt_algorithm: Literal["HS256", "RS256"] = "HS256"
    jwt_secret: SecretStr = SecretStr(INSECURE_DEV_JWT_SECRET)
    jwt_private_key: SecretStr | None = None
    jwt_public_key: str | None = None
    #: PEM files (RS256): the private key is mounted into the auth service only, the public key everywhere.
    jwt_private_key_file: Path | None = None
    jwt_public_key_file: Path | None = None
    jwt_issuer: str = "agentops-auth"
    jwt_audience: str = "agentops"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=24 * 3600)
    service_token_ttl_seconds: int = Field(default=900, ge=60, le=24 * 3600)

    # --- HTTP -------------------------------------------------------------------------------------
    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    shutdown_grace_seconds: float = Field(default=10.0, ge=0)
    #: Number of reverse proxies we control in front of this service (gateway = 1 for internal services).
    trusted_proxy_hops: int = Field(default=1, ge=0, le=5)

    # --- Service-to-service authentication (client credentials) -----------------------------------
    auth_service_url: str = "http://auth-service:8001"
    service_client_id: str | None = None
    service_client_secret: SecretStr | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == Environment.PRODUCTION

    @model_validator(mode="after")
    def _load_key_files(self) -> BaseServiceSettings:
        if self.jwt_public_key_file is not None and not self.jwt_public_key:
            self.jwt_public_key = self.jwt_public_key_file.read_text()
        if self.jwt_private_key_file is not None and self.jwt_private_key is None:
            self.jwt_private_key = SecretStr(self.jwt_private_key_file.read_text())
        return self

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> BaseServiceSettings:
        if not self.is_production:
            return self
        # A shared HMAC secret would let every service (including the intentionally breakable demo services)
        # mint tokens; production signs with a private key held by the auth service alone.
        if self.jwt_algorithm != "RS256":
            raise ValueError("JWT_ALGORITHM must be RS256 in production (see SECURITY.md)")
        if not self.jwt_public_key:
            raise ValueError("JWT_PUBLIC_KEY or JWT_PUBLIC_KEY_FILE is required in production")
        if "*" in self.cors_origin_list:
            raise ValueError("Wildcard CORS origins are not allowed in production")
        if self.service_client_secret is not None:
            reason = weak_secret_reason(self.service_client_secret.get_secret_value())
            if reason:
                raise ValueError(f"SERVICE_CLIENT_SECRET {reason}")
        password = database_password(self.database_url)
        if password is not None:
            reason = weak_secret_reason(password, min_length=12)
            if reason:
                raise ValueError(f"The database password in DATABASE_URL {reason}")
        return self
