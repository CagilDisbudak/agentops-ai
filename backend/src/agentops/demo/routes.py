"""Business APIs of the four demo services and the order workflow that spans them."""

from __future__ import annotations

import random
import uuid
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Query, Request, status
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.backoff import NonRetryableError
from agentops.common.db import utcnow
from agentops.common.errors import (
    AppError,
    ConflictError,
    DomainValidationError,
    NotFoundError,
    UpstreamError,
)
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.common.tracing import propagation_headers
from agentops.contracts.events import OrderCreated, OrderItem
from agentops.contracts.topics import DEMO_ORDERS
from agentops.demo.config import DemoSettings
from agentops.demo.database import FaultAwareDatabase
from agentops.demo.models import DemoUser, Order, Payment, Product, Reservation

logger = get_logger("agentops.demo.app")

ORDERS = Counter("demo_orders_total", "Orders by outcome", ["status"])
PAYMENTS = Counter("demo_payments_total", "Payments by outcome", ["status"])
RESERVATIONS = Counter("demo_reservations_total", "Stock reservations by outcome", ["status"])


async def get_session(request: Request) -> Any:
    db: FaultAwareDatabase = request.app.state.container.db
    async with db.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


class PaymentRequiredError(AppError):
    status_code, code, title = 402, "payment_declined", "Payment Required"


class UpstreamDependencyError(UpstreamError):
    code = "upstream_failure"


# ---------------------------------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------------------------------
class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    name: str
    tier: str
    created_at: datetime


class UserCreate(BaseModel):
    email: str = Field(max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(min_length=1, max_length=200)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    sku: str
    name: str
    price_cents: int
    stock: int


class ItemIn(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(gt=0, le=20)


class AvailabilityRequest(BaseModel):
    items: list[ItemIn] = Field(min_length=1, max_length=20)


class AvailabilityResponse(BaseModel):
    available: bool
    total_cents: int
    unavailable: list[dict[str, Any]]


class PaymentCreate(BaseModel):
    order_id: uuid.UUID
    user_id: uuid.UUID
    amount_cents: int = Field(gt=0)


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    order_id: uuid.UUID
    user_id: uuid.UUID
    amount_cents: int
    status: str
    decline_reason: str | None
    created_at: datetime


class OrderCreate(BaseModel):
    user_id: uuid.UUID
    items: list[ItemIn] = Field(min_length=1, max_length=20)


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    user_id: uuid.UUID
    items: list[dict[str, Any]]
    total_cents: int
    status: str
    payment_id: uuid.UUID | None
    created_at: datetime


# ---------------------------------------------------------------------------------------------------
# user-service
# ---------------------------------------------------------------------------------------------------
users_router = APIRouter(prefix="/api/users", tags=["users"])


@users_router.get("", response_model=list[UserOut])
async def list_users(session: SessionDep, limit: int = Query(50, ge=1, le=200)) -> list[DemoUser]:
    result = await session.execute(select(DemoUser).order_by(DemoUser.created_at).limit(limit))
    return list(result.scalars())


@users_router.get("/{user_id}", response_model=UserOut)
async def get_user(user_id: uuid.UUID, session: SessionDep) -> DemoUser:
    user = await session.get(DemoUser, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return user


@users_router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, session: SessionDep) -> DemoUser:
    user = DemoUser(email=body.email.lower(), name=body.name)
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ConflictError("Email already registered") from exc
    logger.info("User registered", user_id=str(user.id))
    return user


# ---------------------------------------------------------------------------------------------------
# inventory-service
# ---------------------------------------------------------------------------------------------------
inventory_router = APIRouter(prefix="/api", tags=["inventory"])


@inventory_router.get("/products", response_model=list[ProductOut])
async def list_products(session: SessionDep, limit: int = Query(100, ge=1, le=500)) -> list[Product]:
    result = await session.execute(select(Product).order_by(Product.sku).limit(limit))
    return list(result.scalars())


@inventory_router.get("/products/{product_id}", response_model=ProductOut)
async def get_product(product_id: uuid.UUID, session: SessionDep) -> Product:
    product = await session.get(Product, product_id)
    if product is None:
        raise NotFoundError("Product not found")
    return product


@inventory_router.post("/inventory/check", response_model=AvailabilityResponse)
async def check_availability(body: AvailabilityRequest, session: SessionDep) -> AvailabilityResponse:
    ids = [item.product_id for item in body.items]
    products = {p.id: p for p in (await session.execute(select(Product).where(Product.id.in_(ids)))).scalars()}
    unavailable: list[dict[str, Any]] = []
    total = 0
    for item in body.items:
        product = products.get(item.product_id)
        if product is None:
            unavailable.append({"product_id": str(item.product_id), "reason": "unknown_product"})
        elif product.stock < item.quantity:
            unavailable.append(
                {
                    "product_id": str(item.product_id),
                    "reason": "insufficient_stock",
                    "requested": item.quantity,
                    "in_stock": product.stock,
                }
            )
        else:
            total += product.price_cents * item.quantity
    return AvailabilityResponse(available=not unavailable, total_cents=total, unavailable=unavailable)


async def reserve_stock(db: FaultAwareDatabase, envelope: EventEnvelope) -> str:
    """Consumer of ``order.created``: reserve stock once per order (idempotent)."""
    if envelope.event_type != OrderCreated.EVENT_TYPE:
        raise NonRetryableError(f"Unexpected event {envelope.event_type}")
    order = envelope.payload(OrderCreated)
    async with db.session() as session:
        if await session.get(Reservation, order.order_id) is not None:
            return "duplicate"
        ids = [item.product_id for item in order.items]
        rows = await session.execute(select(Product).where(Product.id.in_(ids)).with_for_update())
        products = {p.id: p for p in rows.scalars()}
        short = [
            i for i in order.items if products.get(i.product_id) is None or products[i.product_id].stock < i.quantity
        ]
        outcome = "insufficient_stock" if short else "reserved"
        if not short:
            for item in order.items:
                products[item.product_id].stock -= item.quantity
        else:
            logger.warning(
                "Insufficient stock to reserve order",
                order_id=str(order.order_id),
                short_items=[str(i.product_id) for i in short],
            )
        session.add(
            Reservation(
                order_id=order.order_id,
                status=outcome,
                items=[i.model_dump(mode="json") for i in order.items],
            )
        )
    RESERVATIONS.labels(outcome).inc()
    logger.info("Stock reservation processed", order_id=str(order.order_id), outcome=outcome)
    return outcome


async def restock(db: FaultAwareDatabase, *, threshold: int, amount: int) -> int:
    async with db.session() as session:
        rows = await session.execute(select(Product).where(Product.stock < threshold).with_for_update())
        products = list(rows.scalars())
        for product in products:
            product.stock += amount
    if products:
        logger.info("Restocked low-inventory products", products=len(products), amount=amount)
    return len(products)


# ---------------------------------------------------------------------------------------------------
# payment-service
# ---------------------------------------------------------------------------------------------------
payments_router = APIRouter(prefix="/api/payments", tags=["payments"])
_rng = random.Random()  # noqa: S311 - demo behaviour, not security


@payments_router.post("", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
async def create_payment(body: PaymentCreate, request: Request, session: SessionDep) -> Payment:
    settings: DemoSettings = request.app.state.settings
    existing = (await session.execute(select(Payment).where(Payment.order_id == body.order_id))).scalar_one_or_none()
    if existing is not None:
        return existing  # idempotent per order
    decline_reason = None
    if body.amount_cents > settings.payment_decline_above_cents:
        decline_reason = "amount_exceeds_limit"
    elif _rng.random() < settings.payment_random_decline_rate:
        decline_reason = "card_declined"
    payment = Payment(
        order_id=body.order_id,
        user_id=body.user_id,
        amount_cents=body.amount_cents,
        status="declined" if decline_reason else "captured",
        decline_reason=decline_reason,
    )
    session.add(payment)
    await session.flush()
    PAYMENTS.labels(payment.status).inc()
    if decline_reason:
        logger.warning(
            "Payment declined",
            order_id=str(body.order_id),
            reason=decline_reason,
            amount_cents=body.amount_cents,
        )
    else:
        logger.info(
            "Payment captured",
            order_id=str(body.order_id),
            payment_id=str(payment.id),
            amount_cents=body.amount_cents,
        )
    return payment


@payments_router.get("/{payment_id}", response_model=PaymentOut)
async def get_payment(payment_id: uuid.UUID, session: SessionDep) -> Payment:
    payment = await session.get(Payment, payment_id)
    if payment is None:
        raise NotFoundError("Payment not found")
    return payment


# ---------------------------------------------------------------------------------------------------
# order-service
# ---------------------------------------------------------------------------------------------------
class PeerClients:
    """HTTP clients for the services the order service depends on."""

    def __init__(self, settings: DemoSettings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._timeout = settings.peer_timeout_seconds
        self.http = httpx.AsyncClient(timeout=settings.peer_timeout_seconds, transport=transport)
        self.urls = {
            "user-service": settings.user_service_url.rstrip("/"),
            "inventory-service": settings.inventory_service_url.rstrip("/"),
            "payment-service": settings.payment_service_url.rstrip("/"),
        }

    async def call(self, upstream: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self.urls[upstream]}{path}"
        try:
            response = await self.http.request(method, url, headers=propagation_headers(), **kwargs)
        except httpx.TimeoutException as exc:
            logger.error(
                f"Call to {upstream} timed out after {self._timeout:.0f}s",
                upstream=upstream,
                exception_type=type(exc).__name__,
                http_path=path,
            )
            raise UpstreamDependencyError(f"{upstream} timed out") from exc
        except httpx.HTTPError as exc:
            logger.error(
                f"Call to {upstream} failed: {type(exc).__name__}: {exc}",
                upstream=upstream,
                exception_type=type(exc).__name__,
                http_path=path,
            )
            raise UpstreamDependencyError(f"{upstream} is unreachable") from exc
        if response.status_code >= 500:
            logger.error(
                f"Call to {upstream} returned HTTP {response.status_code}",
                upstream=upstream,
                http_status_code=response.status_code,
                http_path=path,
            )
            raise UpstreamDependencyError(f"{upstream} returned HTTP {response.status_code}")
        return response

    async def aclose(self) -> None:
        await self.http.aclose()


orders_router = APIRouter(prefix="/api/orders", tags=["orders"])


@orders_router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def create_order(body: OrderCreate, request: Request, session: SessionDep) -> Order:
    container = request.app.state.container
    peers: PeerClients = container.peers
    items = [i.model_dump(mode="json") for i in body.items]

    user = await peers.call("user-service", "GET", f"/api/users/{body.user_id}")
    if user.status_code == 404:
        raise DomainValidationError("Unknown user")
    availability = await peers.call("inventory-service", "POST", "/api/inventory/check", json={"items": items})
    check = AvailabilityResponse.model_validate(availability.json())
    if not check.available:
        ORDERS.labels("rejected").inc()
        raise ConflictError("Some items are not available", extra={"unavailable": check.unavailable})

    order = Order(user_id=body.user_id, items=items, total_cents=check.total_cents, status="pending")
    session.add(order)
    await session.flush()

    payment_response = await peers.call(
        "payment-service",
        "POST",
        "/api/payments",
        json={"order_id": str(order.id), "user_id": str(body.user_id), "amount_cents": check.total_cents},
    )
    payment = PaymentOut.model_validate(payment_response.json())
    order.payment_id = payment.id
    if payment.status != "captured":
        order.status = "payment_failed"
        ORDERS.labels("payment_failed").inc()
        await session.commit()
        raise PaymentRequiredError(f"Payment declined: {payment.decline_reason}")

    order.status = "confirmed"
    await session.flush()
    await container.bus.publish(
        DEMO_ORDERS,
        OrderCreated(
            order_id=order.id,
            user_id=body.user_id,
            total_cents=order.total_cents,
            created_at=utcnow(),
            items=[OrderItem(product_id=i.product_id, quantity=i.quantity) for i in body.items],
        ),
        key=str(order.id),
    )
    ORDERS.labels("confirmed").inc()
    logger.info("Order confirmed", order_id=str(order.id), total_cents=order.total_cents, items=len(items))
    return order


@orders_router.get("", response_model=list[OrderOut])
async def list_orders(session: SessionDep, limit: int = Query(50, ge=1, le=200)) -> list[Order]:
    result = await session.execute(select(Order).order_by(Order.created_at.desc()).limit(limit))
    return list(result.scalars())


@orders_router.get("/{order_id}", response_model=OrderOut)
async def get_order(order_id: uuid.UUID, session: SessionDep) -> Order:
    order = await session.get(Order, order_id)
    if order is None:
        raise NotFoundError("Order not found")
    return order


ROLE_ROUTERS: dict[str, APIRouter] = {
    "user": users_router,
    "inventory": inventory_router,
    "payment": payments_router,
    "order": orders_router,
}
