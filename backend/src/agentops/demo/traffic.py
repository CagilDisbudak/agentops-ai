"""Synthetic traffic for the demo environment: ``python -m agentops.demo.traffic``.

Generates a realistic mix of order placements and reads so that metrics, logs and failures are
continuously visible. Failed requests are counted, never retried, so injected faults show up.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import signal
import time
from collections import Counter

import httpx
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentops.common.logging import configure_logging, get_logger

logger = get_logger("agentops.demo.traffic")


class TrafficSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRAFFIC_", extra="ignore")

    order_service_url: str = "http://order-service:9002"
    user_service_url: str = "http://user-service:9001"
    inventory_service_url: str = "http://inventory-service:9004"
    requests_per_second: float = Field(default=3.0, gt=0, le=200)
    concurrency: int = Field(default=8, ge=1, le=100)
    timeout_seconds: float = Field(default=10.0, gt=0)
    report_interval_seconds: float = Field(default=30.0, gt=0)
    log_level: str = "INFO"


class TrafficGenerator:
    def __init__(
        self,
        settings: TrafficSettings,
        *,
        client: httpx.AsyncClient | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(timeout=settings.timeout_seconds)
        self.rng = rng or random.Random()  # noqa: S311 - synthetic traffic
        self.user_ids: list[str] = []
        self.products: list[dict[str, object]] = []
        self.order_ids: list[str] = []
        self.stats: Counter[str] = Counter()
        self._semaphore = asyncio.Semaphore(settings.concurrency)
        self._stop = asyncio.Event()

    async def load_catalog(self) -> bool:
        try:
            users = await self.client.get(f"{self.settings.user_service_url}/api/users", params={"limit": 200})
            products = await self.client.get(f"{self.settings.inventory_service_url}/api/products")
        except httpx.HTTPError as exc:
            logger.warning("catalog_unavailable", error=str(exc))
            return False
        if users.status_code != 200 or products.status_code != 200:
            logger.warning("catalog_unavailable", users=users.status_code, products=products.status_code)
            return False
        self.user_ids = [u["id"] for u in users.json()]
        self.products = products.json()
        return bool(self.user_ids and self.products)

    def _order_payload(self) -> dict[str, object]:
        picks = self.rng.sample(self.products, k=min(len(self.products), self.rng.randint(1, 3)))
        return {
            "user_id": self.rng.choice(self.user_ids),
            "items": [{"product_id": p["id"], "quantity": self.rng.randint(1, 3)} for p in picks],
        }

    async def one_request(self) -> str:
        action = self.rng.choices(["create_order", "get_order", "list_products", "get_user"], weights=[55, 20, 15, 10])[
            0
        ]
        s = self.settings
        try:
            if action == "create_order":
                response = await self.client.post(f"{s.order_service_url}/api/orders", json=self._order_payload())
                if response.status_code == 201:
                    self.order_ids = [*self.order_ids[-199:], response.json()["id"]]
            elif action == "get_order" and self.order_ids:
                response = await self.client.get(f"{s.order_service_url}/api/orders/{self.rng.choice(self.order_ids)}")
            elif action == "get_user":
                response = await self.client.get(f"{s.user_service_url}/api/users/{self.rng.choice(self.user_ids)}")
            else:
                response = await self.client.get(f"{s.inventory_service_url}/api/products")
        except httpx.HTTPError as exc:
            outcome = f"{action}:error:{type(exc).__name__}"
        else:
            outcome = f"{action}:{response.status_code}"
        self.stats[outcome] += 1
        return outcome

    async def _guarded(self) -> None:
        async with self._semaphore:
            await self.one_request()

    async def run(self) -> None:
        while not self._stop.is_set() and not await self.load_catalog():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=5)
        logger.info(
            "traffic_started",
            users=len(self.user_ids),
            products=len(self.products),
            rps=self.settings.requests_per_second,
        )
        interval = 1 / self.settings.requests_per_second
        last_report = time.monotonic()
        tasks: set[asyncio.Task[None]] = set()
        while not self._stop.is_set():
            task = asyncio.create_task(self._guarded())
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            if time.monotonic() - last_report >= self.settings.report_interval_seconds:
                logger.info("traffic_report", **{k.replace(":", "_"): v for k, v in self.stats.items()})
                self.stats.clear()
                last_report = time.monotonic()
            await asyncio.sleep(interval * self.rng.uniform(0.5, 1.5))
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.client.aclose()

    def stop(self) -> None:
        self._stop.set()


async def _main() -> None:
    settings = TrafficSettings()
    configure_logging("traffic-generator", settings.log_level)
    generator = TrafficGenerator(settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, generator.stop)
    await generator.run()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
