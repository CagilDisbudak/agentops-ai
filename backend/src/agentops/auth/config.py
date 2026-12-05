from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, model_validator

from agentops.common.config import BaseServiceSettings
from agentops.common.secrets_policy import weak_secret_reason
from agentops.common.security.rbac import Role


def _resolve_secret(value: SecretStr | None, env_name: str | None, label: str) -> SecretStr:
    if value is not None:
        return value
    if env_name:
        resolved = os.environ.get(env_name)
        if resolved:
            return SecretStr(resolved)
        raise ValueError(f"Environment variable {env_name} (secret for {label}) is not set")
    raise ValueError(f"No secret configured for {label}")


class BootstrapUser(BaseModel):
    """A user created at startup if missing. Secrets may reference an environment variable."""

    email: str
    password: SecretStr | None = None
    password_env: str | None = None
    role: Role = Role.VIEWER
    full_name: str = ""

    @model_validator(mode="after")
    def _has_secret_source(self) -> BootstrapUser:
        if self.password is None and not self.password_env:
            raise ValueError(f"Bootstrap user {self.email} needs 'password' or 'password_env'")
        return self

    def resolved_password(self) -> SecretStr:
        return _resolve_secret(self.password, self.password_env, self.email)


class BootstrapServiceClient(BaseModel):
    client_id: str = Field(min_length=3, max_length=100)
    client_secret: SecretStr | None = None
    client_secret_env: str | None = None
    scopes: list[str] = Field(default_factory=list)
    name: str = ""

    @model_validator(mode="after")
    def _has_secret_source(self) -> BootstrapServiceClient:
        if self.client_secret is None and not self.client_secret_env:
            raise ValueError(f"Service client {self.client_id} needs 'client_secret' or 'client_secret_env'")
        return self

    def resolved_secret(self) -> SecretStr:
        return _resolve_secret(self.client_secret, self.client_secret_env, self.client_id)


class BootstrapConfig(BaseModel):
    users: list[BootstrapUser] = Field(default_factory=list)
    service_clients: list[BootstrapServiceClient] = Field(default_factory=list)

    @classmethod
    def from_file(cls, path: Path) -> BootstrapConfig:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class AuthSettings(BaseServiceSettings):
    service_name: str = "auth-service"

    refresh_token_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=3600)
    password_min_length: int = Field(default=10, ge=8)

    login_rate_limit_per_ip: int = Field(default=20, ge=1)
    login_rate_limit_per_account: int = Field(default=10, ge=1)
    login_rate_window_seconds: int = Field(default=60, ge=1)
    login_max_failed_attempts: int = Field(default=5, ge=1)
    login_lockout_seconds: int = Field(default=900, ge=1)

    # Bootstrap (idempotent, runs on startup): inline JSON lists and/or a JSON file.
    bootstrap_users: list[BootstrapUser] = Field(default_factory=list)
    service_clients: list[BootstrapServiceClient] = Field(default_factory=list)
    bootstrap_config_file: Path | None = None

    audit_consumer_group: str = "auth-service.audit"

    def bootstrap_config(self) -> BootstrapConfig:
        config = BootstrapConfig(users=list(self.bootstrap_users), service_clients=list(self.service_clients))
        if self.bootstrap_config_file is not None:
            from_file = BootstrapConfig.from_file(self.bootstrap_config_file)
            config.users.extend(from_file.users)
            config.service_clients.extend(from_file.service_clients)
        return config

    @model_validator(mode="after")
    def _enforce_production_secrets(self) -> AuthSettings:
        """The public development defaults (demo passwords, service-client secrets) must not reach production."""
        if not self.is_production:
            return self
        if self.jwt_private_key is None:
            raise ValueError("The auth service needs JWT_PRIVATE_KEY or JWT_PRIVATE_KEY_FILE in production")
        config = self.bootstrap_config()
        for user in config.users:
            reason = weak_secret_reason(user.resolved_password().get_secret_value(), min_length=12)
            if reason:
                raise ValueError(f"The bootstrap password for {user.email} {reason}")
        for client in config.service_clients:
            reason = weak_secret_reason(client.resolved_secret().get_secret_value())
            if reason:
                raise ValueError(f"The secret of service client {client.client_id} {reason}")
        return self


@lru_cache
def get_settings() -> AuthSettings:
    return AuthSettings()
