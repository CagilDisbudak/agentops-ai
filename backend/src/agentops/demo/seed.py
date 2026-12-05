"""Deterministic seed data for the demo environment."""

from __future__ import annotations

import random

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.demo.models import DemoUser, Product

_FIRST = [
    "Ava",
    "Liam",
    "Mia",
    "Noah",
    "Zoe",
    "Ethan",
    "Lena",
    "Omar",
    "Iris",
    "Kai",
    "Nora",
    "Ravi",
    "Sara",
    "Theo",
]
_LAST = [
    "Smith",
    "Kaya",
    "Garcia",
    "Chen",
    "Novak",
    "Okafor",
    "Silva",
    "Müller",
    "Rossi",
    "Tanaka",
    "Dubois",
    "Ali",
]
_PRODUCTS = [
    ("Mechanical Keyboard", 8900),
    ("Wireless Mouse", 3900),
    ("27-inch Monitor", 27900),
    ("USB-C Hub", 4900),
    ("Noise-Cancelling Headphones", 19900),
    ("Webcam 1080p", 5900),
    ("Laptop Stand", 3400),
    ("Desk Lamp", 2900),
    ("External SSD 1TB", 10900),
    ("Ergonomic Chair", 34900),
    ("Standing Desk", 49900),
    ("Microphone", 12900),
    ("Docking Station", 21900),
    ("Smart Speaker", 7900),
    ("Portable Charger", 4500),
]


async def seed_users(session: AsyncSession, count: int) -> int:
    if (await session.scalar(select(func.count()).select_from(DemoUser))) or 0:
        return 0
    rng = random.Random(42)  # noqa: S311 - deterministic demo data
    for i in range(count):
        first, last = rng.choice(_FIRST), rng.choice(_LAST)
        session.add(
            DemoUser(
                email=f"{first.lower()}.{last.lower()}{i:02d}@example.com",
                name=f"{first} {last}",
                tier=rng.choice(["standard", "standard", "premium"]),
            )
        )
    return count


async def seed_products(session: AsyncSession, count: int) -> int:
    if (await session.scalar(select(func.count()).select_from(Product))) or 0:
        return 0
    rng = random.Random(7)  # noqa: S311 - deterministic demo data
    for i in range(count):
        name, price = _PRODUCTS[i % len(_PRODUCTS)]
        variant = i // len(_PRODUCTS)
        session.add(
            Product(
                sku=f"SKU-{1000 + i}",
                name=name if variant == 0 else f"{name} (Gen {variant + 1})",
                price_cents=price + variant * 1000,
                stock=rng.randint(40, 200),
            )
        )
    return count
