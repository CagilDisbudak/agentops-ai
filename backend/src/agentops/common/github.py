"""GitHub name validation shared by every GitHub integration.

Owner, repository and ref values end up in GitHub API URL paths; dot-only segments ("." / "..") are rejected
explicitly so a crafted value cannot traverse to another API endpoint.
"""

from __future__ import annotations

import re

from agentops.common.errors import DomainValidationError

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_REF = re.compile(r"^[A-Za-z0-9_.\-/]{1,200}$")


def validate_repo(repo: str) -> str:
    owner, _, name = repo.partition("/")
    if not _OWNER.match(owner) or not _REPO.match(name) or set(name) <= {"."}:
        raise DomainValidationError("repo must look like owner/name")
    return repo


def validate_ref(ref: str | None) -> str | None:
    if ref is not None and (not _REF.match(ref) or any(part in {"", ".", ".."} for part in ref.split("/"))):
        raise DomainValidationError("ref is not a valid branch, tag or commit")
    return ref


def safe_path(path: str) -> bool:
    """True for repository paths without empty, "." or ".." segments."""
    return not any(part in {"", ".", ".."} for part in path.split("/"))
