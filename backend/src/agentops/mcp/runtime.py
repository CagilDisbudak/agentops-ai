"""Container runtime adapters for the pod and remediation tools.

Blast radius is limited in code *and* in infrastructure:

* Docker: only containers of the Compose project are visible; only allowlisted services can be restarted; the
  Docker API is reached through a socket proxy that permits container listing, logs and restarts - no create,
  exec or image operations exist in this module or are allowed by the proxy.
* Kubernetes: one namespace, a label selector for pods, and only ``patch`` on allowlisted Deployments (the
  ServiceAccount's Role has the same limits).
"""

from __future__ import annotations

import json
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from agentops.common.logging import get_logger
from agentops.tools.registry import ToolExecutionError

logger = get_logger(__name__)


class RuntimeAdapter(Protocol):
    name: str

    async def list_pods(self, service: str | None) -> list[dict[str, Any]]: ...

    async def pod_logs(self, pod: str, *, tail: int, since_seconds: int | None) -> dict[str, Any]: ...

    async def restart(self, service: str) -> dict[str, Any]: ...

    async def scale(self, service: str, replicas: int) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def _require_logs_allowed(service: str | None, allowlist: frozenset[str]) -> None:
    """Raw container output of platform services and datastores is not exposed: only the demo environment."""
    if service not in allowlist:
        raise ToolExecutionError(
            f"Logs of {service or 'this pod'} are not available: get_pod_logs only reads the demo services in "
            "REMEDIATION_ALLOWLIST (platform logs are in the log service)"
        )


def _require_allowed(service: str, allowlist: frozenset[str]) -> None:
    if service not in allowlist:
        raise ToolExecutionError(f"{service} is not in the remediation allowlist ({', '.join(sorted(allowlist))})")


def _lines(text: str, tail: int) -> tuple[list[str], bool]:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-tail:], len(lines) > tail


def demux_docker_logs(raw: bytes) -> str:
    """Decode Docker's multiplexed log stream (8-byte frame headers) or a raw TTY stream."""
    if len(raw) < 8 or raw[0] not in (0, 1, 2) or raw[1:4] != b"\x00\x00\x00":
        return raw.decode("utf-8", errors="replace")
    chunks, offset = [], 0
    while offset + 8 <= len(raw):
        (size,) = struct.unpack(">I", raw[offset + 4 : offset + 8])
        chunks.append(raw[offset + 8 : offset + 8 + size])
        offset += 8 + size
    return b"".join(chunks).decode("utf-8", errors="replace")


class NoRuntime:
    name = "none"

    def _fail(self) -> ToolExecutionError:
        return ToolExecutionError("No container runtime is configured for the MCP server (RUNTIME=none)")

    async def list_pods(self, service: str | None) -> list[dict[str, Any]]:
        raise self._fail()

    async def pod_logs(self, pod: str, *, tail: int, since_seconds: int | None) -> dict[str, Any]:
        raise self._fail()

    async def restart(self, service: str) -> dict[str, Any]:
        raise self._fail()

    async def scale(self, service: str, replicas: int) -> dict[str, Any]:
        raise self._fail()

    async def aclose(self) -> None:
        return None


class DockerRuntime:
    """Docker Engine API (through a socket proxy). In Compose each container is reported as a pod."""

    name = "docker"
    SERVICE_LABEL = "com.docker.compose.service"
    PROJECT_LABEL = "com.docker.compose.project"

    def __init__(self, http: httpx.AsyncClient, *, project: str, allowlist: frozenset[str]) -> None:
        self._http = http
        self._project = project
        self._allowlist = allowlist

    async def _call(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise ToolExecutionError(f"Docker API unreachable: {type(exc).__name__}") from exc
        if response.status_code == 403:
            raise ToolExecutionError(f"Docker socket proxy denied {method} {url.split('?')[0]}")
        if response.status_code == 404:
            raise ToolExecutionError("Container not found")
        if response.status_code >= 400:
            raise ToolExecutionError(f"Docker API returned HTTP {response.status_code}")
        return response

    async def _containers(self) -> list[dict[str, Any]]:
        filters = json.dumps({"label": [f"{self.PROJECT_LABEL}={self._project}"]})
        response = await self._call("GET", "/containers/json", params={"all": "1", "filters": filters})
        containers: list[dict[str, Any]] = response.json()
        # Defence in depth: never trust the filter alone.
        return [c for c in containers if (c.get("Labels") or {}).get(self.PROJECT_LABEL) == self._project]

    def _pod(self, container: dict[str, Any]) -> dict[str, Any]:
        labels = container.get("Labels") or {}
        service = labels.get(self.SERVICE_LABEL)
        return {
            "name": (container.get("Names") or ["?"])[0].lstrip("/"),
            "service": service,
            "state": container.get("State"),
            "status": container.get("Status"),
            "image": container.get("Image"),
            "created_at": datetime.fromtimestamp(container.get("Created", 0), UTC).isoformat(),
            "restartable": service in self._allowlist,
            "runtime": self.name,
        }

    async def list_pods(self, service: str | None) -> list[dict[str, Any]]:
        pods = [self._pod(c) for c in await self._containers()]
        return sorted((p for p in pods if service is None or p["service"] == service), key=lambda p: p["name"])

    async def pod_logs(self, pod: str, *, tail: int, since_seconds: int | None) -> dict[str, Any]:
        match = next((c for c in await self._containers() if self._pod(c)["name"] == pod), None)
        if match is None:
            raise ToolExecutionError(f"No container named {pod} in project {self._project}")
        _require_logs_allowed(self._pod(match)["service"], self._allowlist)
        params: dict[str, Any] = {"stdout": "1", "stderr": "1", "tail": str(tail), "timestamps": "1"}
        if since_seconds:
            params["since"] = str(int(datetime.now(UTC).timestamp()) - since_seconds)
        response = await self._call("GET", f"/containers/{match['Id']}/logs", params=params)
        lines, truncated = _lines(demux_docker_logs(response.content), tail)
        return {
            "pod": pod,
            "service": self._pod(match)["service"],
            "runtime": self.name,
            "lines": lines,
            "truncated": truncated,
        }

    async def restart(self, service: str) -> dict[str, Any]:
        _require_allowed(service, self._allowlist)
        targets = [c for c in await self._containers() if (c.get("Labels") or {}).get(self.SERVICE_LABEL) == service]
        if not targets:
            raise ToolExecutionError(f"No container for service {service} in project {self._project}")
        restarted = []
        for container in targets:
            await self._call("POST", f"/containers/{container['Id']}/restart", params={"t": "10"})
            inspect = (await self._call("GET", f"/containers/{container['Id']}/json")).json()
            state = inspect.get("State") or {}
            restarted.append(
                {
                    "name": self._pod(container)["name"],
                    "state": state.get("Status"),
                    "running": bool(state.get("Running")),
                    "started_at": state.get("StartedAt"),
                }
            )
        logger.info("container_restarted", service=service, containers=[r["name"] for r in restarted])
        return {
            "service": service,
            "runtime": self.name,
            "containers": restarted,
            "running": all(r["running"] for r in restarted),
        }

    async def scale(self, service: str, replicas: int) -> dict[str, Any]:
        _require_allowed(service, self._allowlist)
        raise ToolExecutionError(
            "Scaling needs the Kubernetes runtime; Docker Compose runs one container per demo service"
        )

    async def aclose(self) -> None:
        await self._http.aclose()


class KubernetesRuntime:
    """Kubernetes API with the pod's ServiceAccount token (namespaced Role: pods get/list/log, deployments patch)."""

    name = "kubernetes"
    SERVICE_LABEL = "app.kubernetes.io/name"

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        namespace: str,
        label_selector: str,
        allowlist: frozenset[str],
        token_file: str,
    ) -> None:
        self._http = http
        self._namespace = namespace
        self._selector = label_selector
        self._allowlist = allowlist
        self._token_file = Path(token_file)

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        try:
            token = self._token_file.read_text().strip()  # re-read: projected tokens rotate
        except OSError as exc:
            raise ToolExecutionError("Kubernetes ServiceAccount token is not available") from exc
        headers = {"Authorization": f"Bearer {token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    async def _call(self, method: str, url: str, *, content_type: str | None = None, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, url, headers=self._headers(content_type), **kwargs)
        except httpx.HTTPError as exc:
            raise ToolExecutionError(f"Kubernetes API unreachable: {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise ToolExecutionError(f"Kubernetes RBAC denied {method} {url.split('?')[0]}")
        if response.status_code == 404:
            raise ToolExecutionError("Kubernetes object not found")
        if response.status_code >= 400:
            raise ToolExecutionError(f"Kubernetes API returned HTTP {response.status_code}")
        return response

    def _pod(self, item: dict[str, Any]) -> dict[str, Any]:
        meta, status = item.get("metadata") or {}, item.get("status") or {}
        containers = status.get("containerStatuses") or []
        service = (meta.get("labels") or {}).get(self.SERVICE_LABEL)
        return {
            "name": meta.get("name"),
            "service": service,
            "state": status.get("phase"),
            "ready": bool(containers) and all(c.get("ready") for c in containers),
            "restarts": sum(int(c.get("restartCount", 0)) for c in containers),
            "node": (item.get("spec") or {}).get("nodeName"),
            "created_at": meta.get("creationTimestamp"),
            "restartable": service in self._allowlist,
            "runtime": self.name,
        }

    async def _pods(self) -> list[dict[str, Any]]:
        response = await self._call(
            "GET", f"/api/v1/namespaces/{self._namespace}/pods", params={"labelSelector": self._selector}
        )
        return [self._pod(item) for item in response.json().get("items", [])]

    async def list_pods(self, service: str | None) -> list[dict[str, Any]]:
        return sorted(
            (p for p in await self._pods() if service is None or p["service"] == service), key=lambda p: str(p["name"])
        )

    async def pod_logs(self, pod: str, *, tail: int, since_seconds: int | None) -> dict[str, Any]:
        match = next((p for p in await self._pods() if p["name"] == pod), None)
        if match is None:
            raise ToolExecutionError(f"No pod named {pod} matching {self._selector} in {self._namespace}")
        _require_logs_allowed(match["service"], self._allowlist)
        params: dict[str, Any] = {"tailLines": str(tail), "timestamps": "true"}
        if since_seconds:
            params["sinceSeconds"] = str(since_seconds)
        response = await self._call("GET", f"/api/v1/namespaces/{self._namespace}/pods/{pod}/log", params=params)
        lines, truncated = _lines(response.text, tail)
        return {"pod": pod, "service": match["service"], "runtime": self.name, "lines": lines, "truncated": truncated}

    async def restart(self, service: str) -> dict[str, Any]:
        _require_allowed(service, self._allowlist)
        restarted_at = datetime.now(UTC).isoformat()
        patch = {
            "spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": restarted_at}}}}
        }
        await self._call(
            "PATCH",
            f"/apis/apps/v1/namespaces/{self._namespace}/deployments/{service}",
            content_type="application/strategic-merge-patch+json",
            content=json.dumps(patch),
        )
        return {"service": service, "runtime": self.name, "rollout_restarted_at": restarted_at}

    async def scale(self, service: str, replicas: int) -> dict[str, Any]:
        _require_allowed(service, self._allowlist)
        response = await self._call(
            "PATCH",
            f"/apis/apps/v1/namespaces/{self._namespace}/deployments/{service}/scale",
            content_type="application/merge-patch+json",
            content=json.dumps({"spec": {"replicas": replicas}}),
        )
        body = response.json()
        return {"service": service, "runtime": self.name, "replicas": (body.get("spec") or {}).get("replicas")}

    async def aclose(self) -> None:
        await self._http.aclose()
