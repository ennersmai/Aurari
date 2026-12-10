"""BH-04: background tasks are held in a module-level set while running."""

from __future__ import annotations

import asyncio
import logging
import sys
import types

from aura.orchestrator import coordinator
from aura.tools import request_pursuit as rp


async def test_post_response_task_held_then_released():
    gate = asyncio.Event()

    async def chain():
        await gate.wait()

    task = coordinator._hold_post_response_task(asyncio.create_task(chain()))
    assert task in coordinator._POST_RESPONSE_TASKS
    gate.set()
    await task
    await asyncio.sleep(0)
    assert task not in coordinator._POST_RESPONSE_TASKS


async def test_post_response_failure_is_logged(caplog):
    async def chain():
        raise RuntimeError("boom")

    with caplog.at_level(logging.WARNING, logger=coordinator.logger.name):
        task = coordinator._hold_post_response_task(asyncio.create_task(chain()))
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
    assert task not in coordinator._POST_RESPONSE_TASKS
    assert "boom" in caplog.text


async def test_read_pursuit_held_then_released_and_failure_logged(monkeypatch, caplog):
    gate = asyncio.Event()
    fail = {"v": False}

    class Engine:
        async def pursue_goal_autonomously(self, goal_id, **kw):
            await gate.wait()
            if fail["v"]:
                raise RuntimeError("pursuit-boom")

    monkeypatch.setattr("aura.api.routes.goal.get_goal_engine", lambda: Engine())
    monkeypatch.setattr("aura.main.orchestrator", object(), raising=False)

    assert await rp._start_read_pursuit("goal:a", {}) == "started"
    assert len(rp._PURSUIT_TASKS) == 1
    held = next(iter(rp._PURSUIT_TASKS))
    gate.set()
    await held
    await asyncio.sleep(0)
    assert held not in rp._PURSUIT_TASKS

    gate.clear()
    fail["v"] = True
    with caplog.at_level(logging.WARNING, logger=rp.logger.name):
        await rp._start_read_pursuit("goal:b", {})
        held = next(iter(rp._PURSUIT_TASKS))
        gate.set()
        await asyncio.gather(held, return_exceptions=True)
        await asyncio.sleep(0)
    assert held not in rp._PURSUIT_TASKS
    assert "pursuit-boom" in caplog.text
