"""Incidents schema: incidents (partial unique index on active fingerprint), timeline, evidence, rules.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05 07:52:34.517533+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE SCHEMA IF NOT EXISTS "incidents"')
    op.execute("CREATE SEQUENCE IF NOT EXISTS incidents.incident_number_seq")
    op.create_table('detection_rules',
    sa.Column('id', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('kind', sa.String(length=50), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('severity', sa.String(length=20), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('cooldown_seconds', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.String(length=320), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_detection_rules')),
    schema='incidents'
    )
    op.create_table('incidents',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('severity', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('rule_id', sa.String(length=100), nullable=True),
    sa.Column('fingerprint', sa.String(length=300), nullable=True),
    sa.Column('related_fingerprints', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('affected_services', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('occurrence_count', sa.Integer(), nullable=False),
    sa.Column('first_signal_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_occurrence_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.String(length=320), nullable=True),
    sa.Column('ai_analysis', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('suggested_remediation', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('resolution_summary', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_incidents')),
    sa.UniqueConstraint('number', name=op.f('uq_incidents_number')),
    schema='incidents'
    )
    op.create_index('ix_incidents_created_at', 'incidents', ['created_at'], unique=False, schema='incidents')
    op.create_index('ix_incidents_status', 'incidents', ['status'], unique=False, schema='incidents')
    op.create_index('uq_incidents_active_fingerprint', 'incidents', ['fingerprint'], unique=True, schema='incidents', postgresql_where=sa.text("status <> 'RESOLVED'"), sqlite_where=sa.text("status <> 'RESOLVED'"))
    op.create_table('incident_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('incident_id', sa.Uuid(), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('type', sa.String(length=50), nullable=False),
    sa.Column('actor', sa.String(length=320), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.ForeignKeyConstraint(['incident_id'], ['incidents.incidents.id'], name=op.f('fk_incident_events_incident_id_incidents'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_incident_events')),
    schema='incidents'
    )
    op.create_index('ix_incident_events_incident', 'incident_events', ['incident_id', 'occurred_at'], unique=False, schema='incidents')
    op.create_table('incident_evidence',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('incident_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('ref_id', sa.String(length=100), nullable=True),
    sa.Column('service', sa.String(length=100), nullable=False),
    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['incident_id'], ['incidents.incidents.id'], name=op.f('fk_incident_evidence_incident_id_incidents'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_incident_evidence')),
    schema='incidents'
    )
    op.create_index('ix_incident_evidence_incident', 'incident_evidence', ['incident_id', 'observed_at'], unique=False, schema='incidents')


def downgrade() -> None:
    op.drop_index('ix_incident_evidence_incident', table_name='incident_evidence', schema='incidents')
    op.drop_table('incident_evidence', schema='incidents')
    op.drop_index('ix_incident_events_incident', table_name='incident_events', schema='incidents')
    op.drop_table('incident_events', schema='incidents')
    op.drop_index('uq_incidents_active_fingerprint', table_name='incidents', schema='incidents', postgresql_where=sa.text("status <> 'RESOLVED'"), sqlite_where=sa.text("status <> 'RESOLVED'"))
    op.drop_index('ix_incidents_status', table_name='incidents', schema='incidents')
    op.drop_index('ix_incidents_created_at', table_name='incidents', schema='incidents')
    op.drop_table('incidents', schema='incidents')
    op.drop_table('detection_rules', schema='incidents')
    op.execute("DROP SEQUENCE IF EXISTS incidents.incident_number_seq")
    op.execute('DROP SCHEMA IF EXISTS "incidents"')
