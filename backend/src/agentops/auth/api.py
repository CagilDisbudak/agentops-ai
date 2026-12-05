"""HTTP adapter for the auth service."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.auth.repository import AuditFilter
from agentops.auth.schemas import (
    AuditEntryOut,
    AuditPage,
    LoginRequest,
    MeResponse,
    PasswordChange,
    RefreshRequest,
    ServiceTokenRequest,
    ServiceTokenResponse,
    TokenResponse,
    UserCreate,
    UserOut,
    UserPage,
    UserUpdate,
)
from agentops.auth.service import AuditService, AuthService, RequestMeta, TokenPair, UserService
from agentops.common.net import client_ip
from agentops.common.security.principal import Principal, require_permissions, require_user
from agentops.common.security.rbac import Permission, permissions_for_role


# -- dependencies ------------------------------------------------------------------------------------
async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.container.db.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def request_meta(request: Request) -> RequestMeta:
    settings = request.app.state.settings
    return RequestMeta(
        ip_address=client_ip(request, trusted_proxy_hops=settings.trusted_proxy_hops),
        user_agent=request.headers.get("user-agent"),
    )


MetaDep = Annotated[RequestMeta, Depends(request_meta)]


def get_auth_service(request: Request, session: SessionDep) -> AuthService:
    c = request.app.state.container
    return AuthService(
        session=session, settings=c.settings, hasher=c.hasher, codec=c.codec, rate_limiter=c.rate_limiter
    )


def get_user_service(request: Request, session: SessionDep) -> UserService:
    c = request.app.state.container
    return UserService(session=session, settings=c.settings, hasher=c.hasher)


def get_audit_service(session: SessionDep) -> AuditService:
    return AuditService(session)


def _token_response(pair: TokenPair) -> TokenResponse:
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
        user=UserOut.model_validate(pair.user),
    )


# -- /auth -------------------------------------------------------------------------------------------
auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@auth_router.post("/login", response_model=TokenResponse, summary="Authenticate with email and password")
async def login(body: LoginRequest, meta: MetaDep, service: AuthService = Depends(get_auth_service)) -> TokenResponse:
    return _token_response(await service.login(body.email, body.password, meta))


@auth_router.post("/refresh", response_model=TokenResponse, summary="Rotate a refresh token")
async def refresh(
    body: RefreshRequest, meta: MetaDep, service: AuthService = Depends(get_auth_service)
) -> TokenResponse:
    return _token_response(await service.refresh(body.refresh_token, meta))


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke a refresh token family")
async def logout(body: RefreshRequest, meta: MetaDep, service: AuthService = Depends(get_auth_service)) -> Response:
    await service.logout(body.refresh_token, meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.get("/me", response_model=MeResponse, summary="Current user and effective permissions")
async def me(
    principal: Principal = Depends(require_user), service: UserService = Depends(get_user_service)
) -> MeResponse:
    user = await service.get_active(principal.subject)
    permissions = sorted(p.value for p in permissions_for_role(user.role))
    return MeResponse(**UserOut.model_validate(user).model_dump(), permissions=permissions)


@auth_router.post(
    "/service-token",
    response_model=ServiceTokenResponse,
    summary="Client-credentials token for service-to-service calls",
)
async def service_token(
    body: ServiceTokenRequest, meta: MetaDep, service: AuthService = Depends(get_auth_service)
) -> ServiceTokenResponse:
    token, claims = await service.issue_service_token(body.client_id, body.client_secret, body.scopes, meta)
    return ServiceTokenResponse(access_token=token, expires_in=claims.exp - claims.iat, scopes=claims.scopes)


# -- /users ------------------------------------------------------------------------------------------
users_router = APIRouter(prefix="/api/v1/users", tags=["users"])
ManageUsers = Depends(require_permissions(Permission.USERS_MANAGE))


@users_router.get("", response_model=UserPage)
async def list_users(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = ManageUsers,
    service: UserService = Depends(get_user_service),
) -> UserPage:
    users, total = await service.list(limit=limit, offset=offset)
    return UserPage(items=[UserOut.model_validate(u) for u in users], total=total, limit=limit, offset=offset)


@users_router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate, actor: Principal = ManageUsers, service: UserService = Depends(get_user_service)
) -> UserOut:
    user = await service.create(
        actor=actor, email=body.email, password=body.password, role=body.role, full_name=body.full_name
    )
    return UserOut.model_validate(user)


@users_router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    actor: Principal = ManageUsers,
    service: UserService = Depends(get_user_service),
) -> UserOut:
    user = await service.update(
        actor=actor, user_id=user_id, full_name=body.full_name, role=body.role, is_active=body.is_active
    )
    return UserOut.model_validate(user)


@users_router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    user_id: uuid.UUID,
    body: PasswordChange,
    actor: Principal = Depends(require_user),
    service: UserService = Depends(get_user_service),
) -> Response:
    await service.change_password(
        actor=actor, user_id=user_id, current_password=body.current_password, new_password=body.new_password
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- /audit ------------------------------------------------------------------------------------------
audit_router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@audit_router.get("", response_model=AuditPage, summary="Search the audit trail")
async def search_audit(
    actor_id: str | None = None,
    action: str | None = None,
    action_prefix: str | None = Query(None, description="e.g. 'mcp.' for all MCP tool calls"),
    resource_type: str | None = None,
    resource_id: str | None = None,
    outcome: str | None = Query(None, pattern="^(success|failure|denied)$"),
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = Depends(require_permissions(Permission.AUDIT_READ)),
    service: AuditService = Depends(get_audit_service),
) -> AuditPage:
    filters = AuditFilter(
        actor_id=actor_id,
        action=action,
        action_prefix=action_prefix,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        start=start,
        end=end,
    )
    items, total = await service.search(filters, limit=limit, offset=offset)
    return AuditPage(items=[AuditEntryOut.model_validate(i) for i in items], total=total, limit=limit, offset=offset)
