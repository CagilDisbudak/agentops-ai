"""FastAPI application factory with shared middleware, error handling and health endpoints."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agentops import __version__
from agentops.common.config import BaseServiceSettings
from agentops.common.errors import install_exception_handlers
from agentops.common.health import router as health_router
from agentops.common.logging import configure_logging
from agentops.common.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from agentops.common.security.tokens import TokenCodec

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(
    settings: BaseServiceSettings,
    *,
    title: str,
    description: str,
    lifespan: Lifespan | None = None,
    cors: bool = False,
    configure_logs: bool = True,
    middleware: Sequence[tuple[type[Any], dict[str, Any]]] = (),
) -> FastAPI:
    """Build a service app.

    ``middleware`` entries are applied inside the request-context middleware (innermost first), so
    they run with correlation IDs bound.
    """
    if configure_logs:
        configure_logging(settings.service_name, settings.log_level, json=settings.log_json)

    app = FastAPI(
        title=title,
        description=description,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.settings = settings
    app.state.health_checks = {}
    app.state.shutting_down = False
    app.state.token_codec = TokenCodec.from_settings(settings)

    install_exception_handlers(app)
    app.add_middleware(SecurityHeadersMiddleware)
    if cors:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
            expose_headers=["X-Correlation-ID", "Retry-After", "Content-Disposition"],
        )
    for middleware_class, options in middleware:
        app.add_middleware(middleware_class, **options)  # type: ignore[arg-type]
    app.add_middleware(RequestContextMiddleware, service_name=settings.service_name)
    app.include_router(health_router)
    return app
