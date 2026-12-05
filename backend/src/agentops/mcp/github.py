"""GitHub adapter: recent commits (read) and issue creation (write, approval-gated).

Only repositories listed in ``GITHUB_REPOSITORIES`` are reachable, so the platform cannot be used as a
general GitHub proxy. Commit messages and authors are untrusted text and are returned as data.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import SecretStr

from agentops.common.errors import DomainValidationError
from agentops.common.github import validate_repo
from agentops.tools.registry import ToolExecutionError


class GitHubClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        api_url: str,
        token: SecretStr | None,
        repositories: tuple[str, ...],
        issue_label: str,
    ) -> None:
        self._http = http
        self._api = api_url.rstrip("/")
        self._token = token
        self._repositories = repositories
        self._label = issue_label

    def repo(self, requested: str | None) -> str:
        if not self._repositories:
            raise ToolExecutionError("No GitHub repositories are configured (GITHUB_REPOSITORIES)")
        repo = requested or self._repositories[0]
        try:
            validate_repo(repo)
        except DomainValidationError as exc:
            raise ToolExecutionError(str(exc.detail)) from exc
        if repo not in self._repositories:
            raise ToolExecutionError(f"{repo} is not an allowed repository ({', '.join(self._repositories)})")
        return repo

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"
        return headers

    async def _call(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, f"{self._api}{url}", headers=self._headers(), **kwargs)
        except httpx.HTTPError as exc:
            raise ToolExecutionError(f"GitHub unreachable: {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise ToolExecutionError(f"GitHub refused the request (HTTP {response.status_code}); check GITHUB_TOKEN")
        if response.status_code == 404:
            raise ToolExecutionError("GitHub repository or object not found")
        if response.status_code >= 400:
            raise ToolExecutionError(f"GitHub returned HTTP {response.status_code}")
        return response.json()

    async def commits(self, repo: str | None, *, since: str | None, path: str | None, limit: int) -> dict[str, Any]:
        name = self.repo(repo)
        params: dict[str, Any] = {"per_page": limit}
        if since:
            params["since"] = since
        if path:
            params["path"] = path
        items = await self._call("GET", f"/repos/{name}/commits", params=params)
        commits = [
            {
                "sha": c["sha"][:12],
                "message": (c.get("commit") or {}).get("message", "").splitlines()[0][:300] if c.get("commit") else "",
                "author": ((c.get("commit") or {}).get("author") or {}).get("name"),
                "date": ((c.get("commit") or {}).get("author") or {}).get("date"),
                "url": c.get("html_url"),
            }
            for c in items[:limit]
        ]
        return {"repo": name, "count": len(commits), "commits": commits}

    async def create_issue(self, repo: str | None, *, title: str, body: str, footer: str) -> dict[str, Any]:
        if not self._token:
            raise ToolExecutionError("Creating issues needs GITHUB_TOKEN with issues:write on the repository")
        name = self.repo(repo)
        issue = await self._call(
            "POST",
            f"/repos/{name}/issues",
            json={"title": title, "body": f"{body}\n\n---\n{footer}".strip(), "labels": [self._label]},
        )
        return {"repo": name, "number": issue.get("number"), "url": issue.get("html_url")}

    async def aclose(self) -> None:
        await self._http.aclose()
