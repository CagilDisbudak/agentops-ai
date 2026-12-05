"""Demo business data (schema ``demo``). Each demo service only touches its own tables."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from agentops.common.db import Base, JSONType, utcnow


class DemoUser(Base):  # owned by user-service
    __tablename__ = "users"
    __table_args__ = {"schema": "demo"}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    tier: Mapped[str] = mapped_column(String(20), default="standard")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Product(Base):  # owned by inventory-service
    __tablename__ = "products"
    __table_args__ = {"schema": "demo"}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sku: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    price_cents: Mapped[int]
    stock: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Reservation(Base):  # owned by inventory-service
    __tablename__ = "reservations"
    __table_args__ = {"schema": "demo"}

    order_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Payment(Base):  # owned by payment-service
    __tablename__ = "payments"
    __table_args__ = {"schema": "demo"}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    user_id: Mapped[uuid.UUID]
    amount_cents: Mapped[int]
    status: Mapped[str] = mapped_column(String(20))
    decline_reason: Mapped[str | None] = mapped_column(String(100), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Order(Base):  # owned by order-service
    __tablename__ = "orders"
    __table_args__ = {"schema": "demo"}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONType)
    total_cents: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), index=True)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
