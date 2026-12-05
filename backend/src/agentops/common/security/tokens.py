"""JWT access/service tokens. Refresh tokens are opaque random strings handled by the auth service."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from pydantic import BaseModel, Field

from agentops.common.config import BaseServiceSettings
from agentops.common.errors import AuthenticationError


class TokenType(StrEnum):
    ACCESS = "access"
    SERVICE = "service"


class TokenClaims(BaseModel):
    sub: str
    typ: TokenType
    role: str | None = None
    scopes: list[str] = Field(default_factory=list)
    email: str | None = None
    name: str | None = None
    iat: int
    exp: int
    iss: str
    aud: str
    jti: str


@dataclass(slots=True)
class TokenCodec:
    """Encodes and verifies JWTs. Services without the signing key can still verify."""

    algorithm: str
    verify_key: str
    issuer: str
    audience: str
    signing_key: str | None = None
    leeway_seconds: int = 10
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC), repr=False)

    @classmethod
    def from_settings(cls, settings: BaseServiceSettings) -> TokenCodec:
        if settings.jwt_algorithm == "HS256":
            secret = settings.jwt_secret.get_secret_value()
            return cls(
                "HS256",
                verify_key=secret,
                signing_key=secret,
                issuer=settings.jwt_issuer,
                audience=settings.jwt_audience,
            )
        if not settings.jwt_public_key:
            raise ValueError("JWT_PUBLIC_KEY is required for RS256")
        private = settings.jwt_private_key.get_secret_value() if settings.jwt_private_key else None
        return cls(
            "RS256",
            verify_key=settings.jwt_public_key,
            signing_key=private,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )

    def encode(
        self,
        *,
        subject: str,
        token_type: TokenType,
        ttl_seconds: int,
        role: str | None = None,
        scopes: list[str] | None = None,
        email: str | None = None,
        name: str | None = None,
    ) -> tuple[str, TokenClaims]:
        if not self.signing_key:
            raise RuntimeError("This service cannot sign tokens (no signing key configured)")
        now = self.clock()
        claims = TokenClaims(
            sub=subject,
            typ=token_type,
            role=role,
            scopes=sorted(scopes or []),
            email=email,
            name=name,
            iat=int(now.timestamp()),
            exp=int((now + timedelta(seconds=ttl_seconds)).timestamp()),
            iss=self.issuer,
            aud=self.audience,
            jti=uuid.uuid4().hex,
        )
        token = jwt.encode(
            claims.model_dump(mode="json", exclude_none=True), self.signing_key, algorithm=self.algorithm
        )
        return token, claims

    def decode(self, token: str, *, allowed_types: set[TokenType] | None = None) -> TokenClaims:
        try:
            payload = jwt.decode(
                token,
                self.verify_key,
                algorithms=[self.algorithm],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway_seconds,
                options={"require": ["exp", "iat", "sub", "iss", "aud", "jti"]},
            )
            claims = TokenClaims.model_validate(payload)
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("Token has expired") from exc
        except (jwt.InvalidTokenError, ValueError) as exc:
            raise AuthenticationError("Invalid token") from exc
        if allowed_types is not None and claims.typ not in allowed_types:
            raise AuthenticationError("Token type not allowed for this endpoint")
        return claims
