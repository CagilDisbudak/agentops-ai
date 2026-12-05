"""Logs, metrics and demo schemas: log storage with full-text index, service registry, demo data.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04 21:32:31.497202+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


SCHEMAS = ("logs", "metrics", "demo")


def upgrade() -> None:
    for schema in SCHEMAS:
        op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    op.create_table('orders',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('total_cents', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('payment_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_orders')),
    schema='demo'
    )
    op.create_index(op.f('ix_demo_orders_created_at'), 'orders', ['created_at'], unique=False, schema='demo')
    op.create_index(op.f('ix_demo_orders_status'), 'orders', ['status'], unique=False, schema='demo')
    op.create_index(op.f('ix_demo_orders_user_id'), 'orders', ['user_id'], unique=False, schema='demo')
    op.create_table('payments',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('amount_cents', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('decline_reason', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payments')),
    sa.UniqueConstraint('order_id', name=op.f('uq_payments_order_id')),
    schema='demo'
    )
    op.create_table('products',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('sku', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('price_cents', sa.Integer(), nullable=False),
    sa.Column('stock', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_products')),
    sa.UniqueConstraint('sku', name=op.f('uq_products_sku')),
    schema='demo'
    )
    op.create_table('reservations',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('order_id', name=op.f('pk_reservations')),
    schema='demo'
    )
    op.create_table('users',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('tier', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email')),
    schema='demo'
    )
    op.create_table('log_entries',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('event_id', sa.Uuid(), nullable=False),
    sa.Column('timestamp', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ingested_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('service', sa.String(length=100), nullable=False),
    sa.Column('level', sa.String(length=10), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('logger', sa.String(length=200), nullable=True),
    sa.Column('request_id', sa.String(length=128), nullable=True),
    sa.Column('trace_id', sa.String(length=128), nullable=True),
    sa.Column('span_id', sa.String(length=128), nullable=True),
    sa.Column('exception_type', sa.String(length=200), nullable=True),
    sa.Column('stacktrace', sa.Text(), nullable=True),
    sa.Column('host', sa.String(length=200), nullable=True),
    sa.Column('attributes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_log_entries')),
    sa.UniqueConstraint('event_id', name=op.f('uq_log_entries_event_id')),
    schema='logs'
    )
    op.create_index('ix_log_entries_level_timestamp', 'log_entries', ['level', 'timestamp'], unique=False, schema='logs')
    op.create_index('ix_log_entries_message_fts', 'log_entries', [sa.literal_column("to_tsvector('simple', message)")], unique=False, schema='logs', postgresql_using='gin')
    op.create_index('ix_log_entries_request_id', 'log_entries', ['request_id'], unique=False, schema='logs')
    op.create_index('ix_log_entries_service_timestamp', 'log_entries', ['service', 'timestamp'], unique=False, schema='logs')
    op.create_index('ix_log_entries_timestamp', 'log_entries', ['timestamp'], unique=False, schema='logs')
    op.create_index('ix_log_entries_trace_id', 'log_entries', ['trace_id'], unique=False, schema='logs')
    op.create_table('metric_samples',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('service', sa.String(length=100), nullable=False),
    sa.Column('metric', sa.String(length=50), nullable=False),
    sa.Column('value', sa.Float(), nullable=False),
    sa.Column('timestamp', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_metric_samples')),
    schema='metrics'
    )
    op.create_index('ix_metric_samples_service_metric_timestamp', 'metric_samples', ['service', 'metric', 'timestamp'], unique=False, schema='metrics')
    op.create_index('ix_metric_samples_timestamp', 'metric_samples', ['timestamp'], unique=False, schema='metrics')
    op.create_table('services',
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('display_name', sa.String(length=200), nullable=False),
    sa.Column('base_url', sa.String(length=500), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('version', sa.String(length=50), nullable=True),
    sa.Column('dependencies', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('status_reason', sa.String(length=500), nullable=True),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_status_change_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('latest_metrics', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('latest_metrics_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('name', name=op.f('pk_services')),
    schema='metrics'
    )


def downgrade() -> None:
    op.drop_table('services', schema='metrics')
    op.drop_index('ix_metric_samples_timestamp', table_name='metric_samples', schema='metrics')
    op.drop_index('ix_metric_samples_service_metric_timestamp', table_name='metric_samples', schema='metrics')
    op.drop_table('metric_samples', schema='metrics')
    op.drop_index('ix_log_entries_trace_id', table_name='log_entries', schema='logs')
    op.drop_index('ix_log_entries_timestamp', table_name='log_entries', schema='logs')
    op.drop_index('ix_log_entries_service_timestamp', table_name='log_entries', schema='logs')
    op.drop_index('ix_log_entries_request_id', table_name='log_entries', schema='logs')
    op.drop_index('ix_log_entries_message_fts', table_name='log_entries', schema='logs', postgresql_using='gin')
    op.drop_index('ix_log_entries_level_timestamp', table_name='log_entries', schema='logs')
    op.drop_table('log_entries', schema='logs')
    op.drop_table('users', schema='demo')
    op.drop_table('reservations', schema='demo')
    op.drop_table('products', schema='demo')
    op.drop_table('payments', schema='demo')
    op.drop_index(op.f('ix_demo_orders_user_id'), table_name='orders', schema='demo')
    op.drop_index(op.f('ix_demo_orders_status'), table_name='orders', schema='demo')
    op.drop_index(op.f('ix_demo_orders_created_at'), table_name='orders', schema='demo')
    op.drop_table('orders', schema='demo')
    for schema in reversed(SCHEMAS):
        op.execute(f'DROP SCHEMA IF EXISTS "{schema}"')
