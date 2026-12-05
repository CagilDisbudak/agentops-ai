from __future__ import annotations

import httpx

from agentops.common.http import ServiceClient
from agentops.incidents.topology import MetricsServiceTopology, StaticTopology

GRAPH = {
    "nodes": [
        {"id": "order-service", "kind": "demo"},
        {"id": "payment-service", "kind": "demo"},
        {"id": "user-service", "kind": "demo"},
        {"id": "postgres", "kind": "infrastructure"},
    ],
    "edges": [
        {"source": "order-service", "target": "payment-service"},
        {"source": "order-service", "target": "user-service"},
        {"source": "payment-service", "target": "postgres"},
    ],
}


async def test_static_topology_is_bidirectional() -> None:
    topology = StaticTopology([("order-service", "payment-service")])
    assert await topology.related("payment-service") == {"order-service"}
    assert await topology.related("order-service") == {"payment-service"}


async def test_metrics_topology_excludes_infrastructure_and_caches() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == "/api/v1/services/topology"
        return httpx.Response(200, json=GRAPH)

    topology = MetricsServiceTopology(
        ServiceClient("http://metrics", transport=httpx.MockTransport(handler)), cache_seconds=60
    )
    assert await topology.related("payment-service") == {"order-service"}  # postgres is infrastructure
    assert await topology.related("order-service") == {"payment-service", "user-service"}
    assert calls == 1
    await topology.aclose()


async def test_metrics_topology_degrades_to_no_correlation_when_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    topology = MetricsServiceTopology(
        ServiceClient("http://metrics", transport=httpx.MockTransport(handler), max_retries=0),
        cache_seconds=0,
    )
    assert await topology.related("payment-service") == set()
    await topology.aclose()
