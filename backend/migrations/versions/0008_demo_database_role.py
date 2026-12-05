"""Demo database role: the intentionally breakable demo services get a login limited to the ``demo`` schema.

The role is created (or its password updated) when ``DEMO_DATABASE_PASSWORD`` is set in the migration
environment; without it the step is skipped and the demo services keep using the platform login. Revoked on
downgrade.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-05 13:30:00.000000+00:00
"""

import os
from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "agentops_demo"


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    password = os.environ.get("DEMO_DATABASE_PASSWORD")
    if not password:
        print(f"DEMO_DATABASE_PASSWORD not set: skipping the {ROLE} role")  # noqa: T201
        return
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} LOGIN PASSWORD {_literal(password)};
            ELSE
                ALTER ROLE {ROLE} LOGIN PASSWORD {_literal(password)};
            END IF;
        END $$
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA demo TO {ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA demo TO {ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA demo TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA demo GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA demo GRANT USAGE, SELECT ON SEQUENCES TO {ROLE}")
    # The init containers check the migration state with this login.
    op.execute(f"GRANT SELECT ON public.alembic_version TO {ROLE}")


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                REVOKE ALL ON ALL TABLES IN SCHEMA demo FROM {ROLE};
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA demo FROM {ROLE};
                REVOKE ALL ON SCHEMA demo FROM {ROLE};
                REVOKE ALL ON public.alembic_version FROM {ROLE};
                ALTER DEFAULT PRIVILEGES IN SCHEMA demo REVOKE ALL ON TABLES FROM {ROLE};
                ALTER DEFAULT PRIVILEGES IN SCHEMA demo REVOKE ALL ON SEQUENCES FROM {ROLE};
                DROP ROLE {ROLE};
            END IF;
        END $$
        """
    )
