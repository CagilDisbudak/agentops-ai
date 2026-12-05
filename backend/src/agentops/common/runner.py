"""Uniform uvicorn entrypoint: ``python -m agentops.<service>``."""

from __future__ import annotations

import os

import uvicorn


def run(factory: str, *, default_port: int) -> None:
    uvicorn.run(
        factory,
        factory=True,
        host=os.getenv("HOST", "0.0.0.0"),  # noqa: S104 - containers must bind all interfaces
        port=int(os.getenv("PORT", str(default_port))),
        proxy_headers=False,  # client IPs are resolved explicitly via trusted_proxy_hops
        timeout_graceful_shutdown=int(os.getenv("SHUTDOWN_GRACE_SECONDS", "10")),
        log_config=None,  # structlog configures logging in the app factory
        access_log=False,
    )
