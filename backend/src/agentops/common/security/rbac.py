"""Role-based access control: roles, permissions and the role -> permission matrix."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    ENGINEER = "engineer"
    VIEWER = "viewer"


class Permission(StrEnum):
    # Read
    INCIDENTS_READ = "incidents:read"
    LOGS_READ = "logs:read"
    SERVICES_READ = "services:read"
    METRICS_READ = "metrics:read"
    AGENT_READ = "agent:read"
    KNOWLEDGE_READ = "knowledge:read"
    MCP_READ = "mcp:read"
    # Engineer
    INCIDENTS_WRITE = "incidents:write"
    APPROVALS_DECIDE = "approvals:decide"
    AGENT_RUN = "agent:run"
    KNOWLEDGE_WRITE = "knowledge:write"
    DEMO_FAULTS = "demo:faults"
    # Admin
    AUDIT_READ = "audit:read"
    SETTINGS_WRITE = "settings:write"
    USERS_MANAGE = "users:manage"
    # Service scopes (client credentials only)
    LOGS_INGEST = "logs:ingest"
    APPROVALS_VALIDATE = "approvals:validate"
    MCP_WRITE = "mcp:write"
    INTERNAL_READ = "internal:read"
    INTERNAL_WRITE = "internal:write"


_VIEWER: frozenset[Permission] = frozenset(
    {
        Permission.INCIDENTS_READ,
        Permission.LOGS_READ,
        Permission.SERVICES_READ,
        Permission.METRICS_READ,
        Permission.AGENT_READ,
        Permission.KNOWLEDGE_READ,
        Permission.MCP_READ,
    }
)
_ENGINEER: frozenset[Permission] = _VIEWER | {
    Permission.INCIDENTS_WRITE,
    Permission.APPROVALS_DECIDE,
    Permission.AGENT_RUN,
    Permission.KNOWLEDGE_WRITE,
    Permission.DEMO_FAULTS,
}
_ADMIN: frozenset[Permission] = _ENGINEER | {
    Permission.AUDIT_READ,
    Permission.SETTINGS_WRITE,
    Permission.USERS_MANAGE,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: _VIEWER,
    Role.ENGINEER: _ENGINEER,
    Role.ADMIN: _ADMIN,
}

#: Scopes that may only be granted to service clients, never derived from a human role.
SERVICE_ONLY_SCOPES: frozenset[Permission] = frozenset(
    {
        Permission.LOGS_INGEST,
        Permission.APPROVALS_VALIDATE,
        Permission.MCP_WRITE,
        Permission.INTERNAL_READ,
        Permission.INTERNAL_WRITE,
    }
)


#: Audience ordering: a notification for ``engineer`` is also for ``admin``.
ROLE_RANK: dict[Role, int] = {Role.VIEWER: 0, Role.ENGINEER: 1, Role.ADMIN: 2}


def roles_at_or_below(role: Role | str) -> frozenset[str]:
    rank = ROLE_RANK[Role(role)]
    return frozenset(r.value for r, value in ROLE_RANK.items() if value <= rank)


def permissions_for_role(role: Role | str) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[Role(role)]


def parse_scopes(values: list[str] | tuple[str, ...] | str | None) -> frozenset[Permission]:
    """Parse scopes from a list or space-separated string, ignoring unknown values."""
    if values is None:
        return frozenset()
    items = values.split() if isinstance(values, str) else list(values)
    valid = {p.value for p in Permission}
    return frozenset(Permission(item) for item in items if item in valid)
