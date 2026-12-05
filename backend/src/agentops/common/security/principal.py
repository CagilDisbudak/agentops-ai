"""Authenticated principal and FastAPI dependencies that enforce RBAC in every service."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentops.common.errors import AuthenticationError, PermissionDeniedError
from agentops.common.security.rbac import Permission, Role, parse_scopes, permissions_for_role
from agentops.common.security.tokens import TokenClaims, TokenCodec, TokenType


class PrincipalKind(StrEnum):
    USER = "user"
    SERVICE = "service"


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    kind: PrincipalKind
    permissions: frozenset[Permission]
    role: Role | None = None
    email: str | None = None
    name: str | None = None

    @property
    def display_name(self) -> str:
        return self.email or self.name or self.subject

    @property
    def actor_type(self) -> str:
        return self.kind.value

    def has(self, *permissions: Permission) -> bool:
        return all(p in self.permissions for p in permissions)

    @classmethod
    def from_claims(cls, claims: TokenClaims) -> Principal:
        if claims.typ == TokenType.SERVICE:
            return cls(
                subject=claims.sub,
                kind=PrincipalKind.SERVICE,
                permissions=parse_scopes(claims.scopes),
                name=claims.name,
            )
        if claims.role is None:
            raise AuthenticationError("Access token has no role")
        try:
            role = Role(claims.role)
        except ValueError as exc:
            raise AuthenticationError("Access token has an unknown role") from exc
        return cls(
            subject=claims.sub,
            kind=PrincipalKind.USER,
            permissions=permissions_for_role(role),
            role=role,
            email=claims.email,
            name=claims.name,
        )


_bearer = HTTPBearer(auto_error=False, description="JWT access or service token")


def get_token_codec(request: Request) -> TokenCodec:
    codec: TokenCodec = request.app.state.token_codec
    return codec


async def get_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    codec: TokenCodec = Depends(get_token_codec),
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing bearer token")
    claims = codec.decode(credentials.credentials, allowed_types={TokenType.ACCESS, TokenType.SERVICE})
    principal = Principal.from_claims(claims)
    request.state.principal = principal
    return principal


def require_permissions(*permissions: Permission) -> Callable[..., Awaitable[Principal]]:
    """Dependency factory: ``Depends(require_permissions(Permission.INCIDENTS_READ))``."""

    async def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        missing = [p.value for p in permissions if p not in principal.permissions]
        if missing:
            raise PermissionDeniedError(f"Missing permission: {', '.join(missing)}")
        return principal

    return dependency


def require_user(principal: Principal = Depends(get_principal)) -> Principal:
    if principal.kind != PrincipalKind.USER:
        raise PermissionDeniedError("This endpoint requires a user token")
    return principal
