"""Service dependency knowledge used for cross-service incident correlation."""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Protocol

from agentops.common.http import ServiceClient
from agentops.common.logging import get_logger

logger = get_logger(__name__)


class TopologyProvider(Protocol):
    async def related(self, service: str) -> set[str]:
        """Services that ``service`` depends on or that depend on it (direct edges only)."""
        ...


class StaticTopology:
    def __init__(self, edges: Iterable[tuple[str, str]] = ()) -> None:
        self._edges = set(edges)

    async def related(self, service: str) -> set[str]:
        return {t for s, t in self._edges if s == service} | {s for s, t in self._edges if t == service}


class MetricsServiceTopology:
    """Reads the dependency graph from the metrics service (service token with ``services:read``)."""

    def __init__(self, client: ServiceClient, *, cache_seconds: float = 60.0) -> None:
        self._client = client
        self._cache_seconds = cache_seconds
        self._edges: set[tuple[str, str]] = set()
        self._services: set[str] = set()
        self._fetched_at = 0.0
        self._warned = False

    async def _refresh(self) -> None:
        if time.monotonic() - self._fetched_at < self._cache_seconds and self._fetched_at:
            return
        try:
            graph = await self._client.get_json("/api/v1/services/topology")
        except Exception as exc:
            if not self._warned:
                logger.warning("topology_unavailable", error=str(exc))
                self._warned = True
            return
        self._services = {n["id"] for n in graph.get("nodes", []) if n.get("kind") != "infrastructure"}
        self._edges = {(e["source"], e["target"]) for e in graph.get("edges", [])}
        self._fetched_at = time.monotonic()
        self._warned = False

    async def related(self, service: str) -> set[str]:
        await self._refresh()
        related = {t for s, t in self._edges if s == service} | {s for s, t in self._edges if t == service}
        return related & self._services

    async def aclose(self) -> None:
        await self._client.aclose()
