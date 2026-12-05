"""Alembic environment (async). Run with: ``DATABASE_URL=... alembic upgrade head``."""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import JSON, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import agentops.models_registry  # noqa: F401 - registers every service's ORM models
from agentops.common.db import SCHEMAS, Base, UTCDateTime

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops")


#: Tables managed outside Alembic: LangGraph's checkpointer creates and migrates these itself.
EXTERNALLY_MANAGED = {
    ("agent", "checkpoints"),
    ("agent", "checkpoint_blobs"),
    ("agent", "checkpoint_writes"),
    ("agent", "checkpoint_migrations"),
}


def include_name(name: str | None, type_: str, parent_names: dict[str, str | None]) -> bool:
    if type_ == "schema":
        return name in SCHEMAS
    if type_ == "table":
        return (parent_names.get("schema_name"), name) not in EXTERNALLY_MANAGED
    return True


def render_item(type_: str, obj: object, autogen_context: object) -> str | bool:
    """Render application column types as plain SQLAlchemy types so migrations stay self-contained."""
    if type_ != "type":
        return False
    if isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    if isinstance(obj, JSON):
        autogen_context.imports.add("from sqlalchemy.dialects import postgresql")  # type: ignore[attr-defined]
        return "postgresql.JSONB(astext_type=sa.Text())"
    return False


def _configure(**kwargs: object) -> None:
    context.configure(
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema="public",
        compare_type=True,
        render_item=render_item,
        **kwargs,  # type: ignore[arg-type]
    )


def run_migrations_offline() -> None:
    _configure(url=DATABASE_URL, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(DATABASE_URL, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
