"""Agent: runtime LLM provider settings (single row, encrypted API key).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05 12:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('llm_settings',
    sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('provider', sa.String(length=30), nullable=False),
    sa.Column('base_url', sa.String(length=500), nullable=True),
    sa.Column('model', sa.String(length=200), nullable=True),
    sa.Column('structured_method', sa.String(length=30), nullable=False),
    sa.Column('temperature', sa.Float(), nullable=False),
    sa.Column('api_key_encrypted', sa.Text(), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('updated_by', sa.String(length=320), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_settings')),
    schema='agent'
    )


def downgrade() -> None:
    op.drop_table('llm_settings', schema='agent')
