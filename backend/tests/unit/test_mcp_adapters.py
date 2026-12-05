"""Runtime and GitHub adapters, platform tool error mapping, and the agent's MCP tool provider."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp import types
from pydantic import SecretStr

from agentops.agent.mcp_tools import McpToolProvider
from agentops.common.http import ServiceClient
from agentops.common.security.principal import Principal
from agentops.common.security.tokens import TokenClaims, TokenType
from agentops.mcp.catalog import ToolContext
from agentops.mcp.github import GitHubClient
from agentops.mcp.runtime import DockerRuntime, KubernetesRuntime, NoRuntime, demux_docker_logs
from agentops.mcp.tools.platform import PlatformClients, build_platform_tools
from agentops.tools.registry import ToolAccess, ToolExecutionError

ALLOW = frozenset({"payment-service"})


def ctx() -> ToolContext:
    claims = TokenClaims(sub="u", typ=TokenType.ACCESS, role="viewer", iss="i", aud="a", exp=0, iat=0, jti="j")
    return ToolContext(principal=Principal.from_claims(claims), bearer="caller-token")


class TestKubernetesRuntime:
    @pytest.fixture
    def token_file(self, tmp_path: Path) -> Path:
        path = tmp_path / "token"
        path.write_text("sa-token\n")
        return path

    def runtime(self, handler: Any, token_file: Path) -> KubernetesRuntime:
        http = httpx.AsyncClient(base_url="https://k8s", transport=httpx.MockTransport(handler))
        return KubernetesRuntime(
            http,
            namespace="agentops",
            label_selector="app.kubernetes.io/part-of=agentops",
            allowlist=ALLOW,
            token_file=str(token_file),
        )

    async def test_pods_logs_restart_scale(self, token_file: Path) -> None:
        seen: list[httpx.Request] = []

        def api(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            assert request.headers["authorization"] == "Bearer sa-token"
            if request.url.path == "/api/v1/namespaces/agentops/pods":
                assert request.url.params["labelSelector"] == "app.kubernetes.io/part-of=agentops"
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "metadata": {
                                    "name": "payment-7d9",
                                    "labels": {"app.kubernetes.io/name": "payment-service"},
                                },
                                "spec": {"nodeName": "n1"},
                                "status": {
                                    "phase": "Running",
                                    "containerStatuses": [{"ready": True, "restartCount": 3}],
                                },
                            }
                        ]
                    },
                )
            if request.url.path.endswith("/log"):
                return httpx.Response(200, text="line1\nline2\nline3\n")
            if request.url.path.endswith("/scale"):
                assert request.headers["content-type"] == "application/merge-patch+json"
                return httpx.Response(200, json={"spec": {"replicas": json.loads(request.content)["spec"]["replicas"]}})
            if request.method == "PATCH":
                assert request.headers["content-type"] == "application/strategic-merge-patch+json"
                return httpx.Response(200, json={})
            return httpx.Response(404)

        runtime = self.runtime(api, token_file)
        [pod] = await runtime.list_pods("payment-service")
        assert (pod["name"], pod["ready"], pod["restarts"], pod["restartable"]) == ("payment-7d9", True, 3, True)
        logs = await runtime.pod_logs("payment-7d9", tail=2, since_seconds=60)
        assert logs["lines"] == ["line2", "line3"] and logs["truncated"]
        assert seen[-1].url.params["sinceSeconds"] == "60"
        restarted = await runtime.restart("payment-service")
        annotations = json.loads(seen[-1].content)["spec"]["template"]["metadata"]["annotations"]
        assert annotations["kubectl.kubernetes.io/restartedAt"] == restarted["rollout_restarted_at"]
        assert seen[-1].url.path == "/apis/apps/v1/namespaces/agentops/deployments/payment-service"
        assert (await runtime.scale("payment-service", 3))["replicas"] == 3
        with pytest.raises(ToolExecutionError, match="allowlist"):
            await runtime.restart("auth-service")
        with pytest.raises(ToolExecutionError, match="No pod named"):
            await runtime.pod_logs("other", tail=5, since_seconds=None)
        await runtime.aclose()

    async def test_rbac_denial_and_missing_token(self, token_file: Path) -> None:
        runtime = self.runtime(lambda r: httpx.Response(403), token_file)
        with pytest.raises(ToolExecutionError, match="RBAC denied"):
            await runtime.list_pods(None)
        token_file.unlink()
        with pytest.raises(ToolExecutionError, match="token is not available"):
            await runtime.list_pods(None)


class TestDockerRuntime:
    async def test_proxy_denial_scale_and_raw_logs(self) -> None:
        runtime = DockerRuntime(
            httpx.AsyncClient(base_url="http://d", transport=httpx.MockTransport(lambda r: httpx.Response(403))),
            project="agentops",
            allowlist=ALLOW,
        )
        with pytest.raises(ToolExecutionError, match="socket proxy denied"):
            await runtime.list_pods(None)
        with pytest.raises(ToolExecutionError, match="Kubernetes runtime"):
            await runtime.scale("payment-service", 2)
        with pytest.raises(ToolExecutionError, match="allowlist"):
            await runtime.scale("postgres", 2)
        assert demux_docker_logs(b"plain tty output\n") == "plain tty output\n"
        assert demux_docker_logs(b"\x01\x00\x00\x00\x00\x00\x00\x03abc\x02\x00\x00\x00\x00\x00\x00\x02de") == "abcde"

    async def test_unreachable_docker(self) -> None:
        def down(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        runtime = DockerRuntime(
            httpx.AsyncClient(base_url="http://d", transport=httpx.MockTransport(down)),
            project="agentops",
            allowlist=ALLOW,
        )
        with pytest.raises(ToolExecutionError, match="Docker API unreachable"):
            await runtime.restart("payment-service")

    async def test_no_runtime_explains_itself(self) -> None:
        with pytest.raises(ToolExecutionError, match="RUNTIME=none"):
            await NoRuntime().list_pods(None)


class TestGitHubClient:
    def client(self, handler: Any, *, token: str | None = "t", repos: tuple[str, ...] = ("acme/shop",)) -> GitHubClient:
        return GitHubClient(
            httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            api_url="https://gh",
            token=SecretStr(token) if token else None,
            repositories=repos,
            issue_label="agentops",
        )

    async def test_configuration_and_error_mapping(self) -> None:
        with pytest.raises(ToolExecutionError, match="No GitHub repositories"):
            self.client(lambda r: httpx.Response(200), repos=()).repo(None)
        with pytest.raises(ToolExecutionError, match="owner/name"):
            self.client(lambda r: httpx.Response(200)).repo("acme/..")
        with pytest.raises(ToolExecutionError, match="needs GITHUB_TOKEN"):
            await self.client(lambda r: httpx.Response(201), token=None).create_issue(
                None, title="t", body="", footer=""
            )
        with pytest.raises(ToolExecutionError, match="check GITHUB_TOKEN"):
            await self.client(lambda r: httpx.Response(401)).commits(None, since=None, path=None, limit=5)
        with pytest.raises(ToolExecutionError, match="HTTP 500"):
            await self.client(lambda r: httpx.Response(500)).commits(None, since=None, path=None, limit=5)


async def test_platform_tools_map_http_errors() -> None:
    def server(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer caller-token"
        if request.url.path == "/api/v1/services/ghost":
            return httpx.Response(404, json={"detail": "Unknown service"})
        if request.url.path == "/api/v1/services/secret":
            return httpx.Response(403, json={"detail": "forbidden"})
        if request.url.path == "/api/v1/knowledge/search":
            return httpx.Response(503, json={"detail": "qdrant down"})
        return httpx.Response(500, json={"detail": "boom"})

    def client(url: str) -> ServiceClient:
        return ServiceClient(url, transport=httpx.MockTransport(server), max_retries=0)

    clients = PlatformClients(client("http://m"), client("http://m"), client("http://i"), client("http://k"))
    tools = {t.name: t for t in build_platform_tools(clients)}

    async def call(name: str, **args: Any) -> dict[str, Any]:
        tool = tools[name]
        return await tool.handler(tool.input_model.model_validate(args), ctx())

    with pytest.raises(ToolExecutionError, match="Not found"):
        await call("get_service_status", service="ghost")
    with pytest.raises(ToolExecutionError, match="not allowed"):
        await call("get_service_status", service="secret")
    with pytest.raises(ToolExecutionError, match="HTTP 500"):
        await call("get_service_metrics", service="payment-service")
    with pytest.raises(ToolExecutionError, match="Knowledge search returned HTTP 503"):
        await call("search_knowledge_base", query="database")
    await clients.aclose()


class TestMcpToolProvider:
    def listing(self) -> dict[str, Any]:
        def tool(name: str, meta: dict[str, Any], read_only: bool | None) -> dict[str, Any]:
            return types.Tool(
                name=name,
                description=name,
                inputSchema={"type": "object"},
                _meta=meta,
                annotations=types.ToolAnnotations(readOnlyHint=read_only),
            ).model_dump(by_alias=True, exclude_none=True)

        return {
            "tools": [
                tool("get_service_status", {"agentops/access": "read"}, True),
                # Claims to be read-only in the annotation but not in the server's own classification: write.
                tool("restart_demo_service", {"agentops/access": "write", "agentops/requires_approval": True}, True),
                tool("sneaky", {"agentops/access": "read"}, None),
            ]
        }

    def provider(self, results: dict[str, Any]) -> McpToolProvider:
        def server(request: httpx2.Request) -> httpx2.Response:
            message = json.loads(request.content)
            if "id" not in message:
                return httpx2.Response(202)
            method = message["method"]
            if method == "tools/list":
                result: Any = self.listing()
            elif method == "tools/call":
                result = results[message["params"]["name"]]
            else:
                result = {
                    "protocolVersion": message["params"].get("protocolVersion", "2025-11-25"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fake", "version": "1"},
                }
            return httpx2.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

        return McpToolProvider(
            "http://mcp/api/v1/mcp",
            call_timeout_seconds=5,
            http_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(server)),
        )

    async def test_classification_and_calls(self) -> None:
        provider = self.provider(
            {
                "get_service_status": {
                    "content": [{"type": "text", "text": "{}"}],
                    "structuredContent": {"status": "ok"},
                },
            }
        )
        await provider.ensure_ready()
        assert [t.name for t in provider.list_tools(ToolAccess.READ)] == ["get_service_status"]
        assert {t.name for t in provider.list_tools(ToolAccess.WRITE)} == {"restart_demo_service", "sneaky"}
        assert [s.name for s in provider.specs()] == ["get_service_status"]
        assert await provider.call("get_service_status", {"service": "x"}) == {"status": "ok"}
        with pytest.raises(ToolExecutionError, match="not available in this context"):
            await provider.call("restart_demo_service", {"service": "x"})
        with pytest.raises(ToolExecutionError, match="Unknown tool"):
            await provider.call("missing", {})
        await provider.aclose()

    async def test_tool_errors_and_text_results(self) -> None:
        provider = self.provider(
            {
                "get_service_status": {
                    "content": [{"type": "text", "text": "Permission denied: nope"}],
                    "isError": True,
                },
            }
        )
        with pytest.raises(ToolExecutionError, match="Permission denied: nope"):
            await provider.call("get_service_status", {})

    async def test_unavailable_server(self) -> None:
        def down(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError("refused")

        provider = McpToolProvider(
            "http://mcp/api/v1/mcp",
            call_timeout_seconds=5,
            http_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(down)),
        )
        with pytest.raises(ToolExecutionError, match="MCP server unavailable"):
            await provider.ensure_ready()
