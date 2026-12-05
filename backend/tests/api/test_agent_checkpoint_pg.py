"""A run paused for approval survives an agent restart with the PostgreSQL checkpointer (FR-AGT-7).

Runs only against real PostgreSQL (``TEST_DATABASE_URL``), as in CI's integration job.
"""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from redis.asyncio import Redis

from agentops.agent.main import _checkpointer_conninfo
from agentops.agent.runs import RunService
from agentops.common.db import Database
from agentops.common.events import InMemoryEventBus
from tests.api import test_agent_workflow as wf
from tests.api.test_agent_workflow import INCIDENT_ID, Harness
from tests.conftest import DATABASE_URL

pytestmark = pytest.mark.skipif(not DATABASE_URL.startswith("postgresql"), reason="needs PostgreSQL")
make_harness = wf.make_harness


async def test_paused_run_resumes_after_restart(make_harness: Any, database: Database, redis: Redis) -> None:
    harness: Harness = make_harness(request_approvals=True, verify_interval_seconds=0.01)
    workflow = harness.runs._workflow

    async with AsyncPostgresSaver.from_conn_string(_checkpointer_conninfo(DATABASE_URL)) as saver:
        await saver.setup()
        before = RunService(
            settings=workflow.settings,
            db=database,
            bus=InMemoryEventBus("a"),
            redis=redis,
            workflow=workflow,
            graph=workflow.compile(saver),
        )
        run = await before.start(await harness.incidents.get(INCIDENT_ID), trigger="manual", actor="t")
        await before.wait(run.id)
        stored, _ = await before.get(run.id)
        assert stored.status == "awaiting_approval"
        [approval] = harness.incidents.approvals.values()

    # "Restart": a new connection, a new graph, a new run service; nothing shared in memory but the database.
    async with AsyncPostgresSaver.from_conn_string(_checkpointer_conninfo(DATABASE_URL)) as saver:
        after = RunService(
            settings=workflow.settings,
            db=database,
            bus=InMemoryEventBus("b"),
            redis=redis,
            workflow=workflow,
            graph=workflow.compile(saver),
        )
        assert await after.mark_interrupted() == 0  # paused runs are kept with a persistent checkpointer
        assert await after.resume(run.id, harness.incidents.decide(approval["id"], "approved"))
        await after.wait(run.id)
        done, steps = await after.get(run.id)
    assert (done.status, done.result["outcome"]) == ("completed", "resolved"), done.error
    assert harness.scenario.restarted
    assert [s.seq for s in steps] == list(range(1, len(steps) + 1))
