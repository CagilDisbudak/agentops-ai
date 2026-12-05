"""Agent and RAG schemas: investigation runs and steps, knowledge base documents and their content.

The LangGraph checkpoint tables (checkpoints, checkpoint_blobs, checkpoint_writes, checkpoint_migrations)
also live in the ``agent`` schema; the agent service creates and migrates them on startup through
``AsyncPostgresSaver.setup()``, so they are not part of this revision. Vectors live in Qdrant.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05 08:34:55.479526+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE SCHEMA IF NOT EXISTS "agent"')
    op.execute('CREATE SCHEMA IF NOT EXISTS "rag"')
    op.create_table('agent_runs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('incident_id', sa.Uuid(), nullable=False),
    sa.Column('incident_key', sa.String(length=20), nullable=True),
    sa.Column('trigger', sa.String(length=20), nullable=False),
    sa.Column('triggered_by', sa.String(length=320), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('model', sa.String(length=200), nullable=False),
    sa.Column('iterations', sa.Integer(), nullable=False),
    sa.Column('tool_calls', sa.Integer(), nullable=False),
    sa.Column('prompt_tokens', sa.Integer(), nullable=False),
    sa.Column('completion_tokens', sa.Integer(), nullable=False),
    sa.Column('tokens_estimated', sa.Boolean(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_runs')),
    schema='agent'
    )
    op.create_index('ix_agent_runs_incident', 'agent_runs', ['incident_id'], unique=False, schema='agent')
    op.create_index('ix_agent_runs_started_at', 'agent_runs', ['started_at'], unique=False, schema='agent')
    op.create_index('ix_agent_runs_status', 'agent_runs', ['status'], unique=False, schema='agent')
    op.create_table('documents',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('source_type', sa.String(length=30), nullable=False),
    sa.Column('source_uri', sa.String(length=1000), nullable=True),
    sa.Column('mime_type', sa.String(length=100), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('services', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('chunk_count', sa.Integer(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('indexed_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_documents')),
    schema='rag'
    )
    op.create_index('ix_documents_source_type', 'documents', ['source_type'], unique=False, schema='rag')
    op.create_index('ix_documents_source_uri', 'documents', ['source_uri'], unique=False, schema='rag')
    op.create_table('agent_steps',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('node', sa.String(length=50), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('input', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('output', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('prompt_tokens', sa.Integer(), nullable=False),
    sa.Column('completion_tokens', sa.Integer(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['agent.agent_runs.id'], name=op.f('fk_agent_steps_run_id_agent_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_steps')),
    schema='agent'
    )
    op.create_index('ix_agent_steps_run', 'agent_steps', ['run_id', 'seq'], unique=False, schema='agent')
    op.create_table('document_blobs',
    sa.Column('document_id', sa.Uuid(), nullable=False),
    sa.Column('content', sa.LargeBinary(), nullable=False),
    sa.Column('extracted_text', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['document_id'], ['rag.documents.id'], name=op.f('fk_document_blobs_document_id_documents'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('document_id', name=op.f('pk_document_blobs')),
    schema='rag'
    )


def downgrade() -> None:
    op.drop_table('document_blobs', schema='rag')
    op.drop_index('ix_agent_steps_run', table_name='agent_steps', schema='agent')
    op.drop_table('agent_steps', schema='agent')
    op.drop_index('ix_documents_source_uri', table_name='documents', schema='rag')
    op.drop_index('ix_documents_source_type', table_name='documents', schema='rag')
    op.drop_table('documents', schema='rag')
    op.drop_index('ix_agent_runs_status', table_name='agent_runs', schema='agent')
    op.drop_index('ix_agent_runs_started_at', table_name='agent_runs', schema='agent')
    op.drop_index('ix_agent_runs_incident', table_name='agent_runs', schema='agent')
    op.drop_table('agent_runs', schema='agent')
    op.execute('DROP SCHEMA IF EXISTS "rag"')
    # CASCADE also removes the LangGraph checkpoint tables created at runtime by the agent service.
    op.execute('DROP SCHEMA IF EXISTS "agent" CASCADE')
