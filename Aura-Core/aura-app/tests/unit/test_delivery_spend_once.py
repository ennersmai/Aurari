"""BH-03 (audit A3, A4): a delivered item spends one budget unit even when
delivery passes overlap, and the first spends of a day never raise.

Embedded SurrealDB with the real schema; the races run under asyncio.gather.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from aura.autonomy import agenda as agenda_mod
from aura.autonomy import budget as curiosity_budget
from aura.autonomy import channel, controls, delivery, trace
from aura.autonomy.agenda import AgendaService, _rid
from aura.autonomy.controls import may_initiate
from aura.autonomy.delivery import AgendaDeliverer
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from tests.scenarios.runner import EmbeddedSurrealDB

_START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_START))
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    monkeypatch.setattr(settings, "aura_ws_aura_enabled", True)
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    monkeypatch.setattr(settings, "quiet_hours_start", "22:00")
    monkeypatch.setattr(settings, "quiet_hours_end", "08:00")
    monkeypatch.setattr(settings, "interruptibility_model_enabled", False)
    monkeypatch.setattr(settings, "tier_profiles_enabled", False)
    for mod in (agenda_mod, controls, trace):
        monkeypatch.setattr(mod, "get_db_client", lambda d=d: d)
    controls.reset_cache()
    channel.reset()
    monkeypatch.setattr(delivery, "_deliverer", None)
    yield d
    set_clock(Clock())
    controls.reset_cache()
    channel.reset()
    await d.close()


async def _messages_used(db) -> int:
    return (await controls.budget_state(db=db))["resources"]["messages"]["used"]


async def _row(db, item_id):
    return extract_rows(await db.query("SELECT * FROM $rid", {"rid": _rid(item_id)}))[0]


# -- A3: one delivered item, one unit ------------------------------------------------
async def test_concurrent_passes_on_one_deliverer_spend_one_unit(db):
    await controls.set_level(1, db)
    assert (await may_initiate("task_done", db=db)).allowed  # pre-spend one unit
    svc = AgendaService(db)
    await svc.create("task_done", "done", ["task:1"], 0.9)
    dv = AgendaDeliverer(svc)
    out = await asyncio.gather(dv.deliver_due(), dv.deliver_due())
    assert sum(len(x) for x in out) == 1
    assert await _messages_used(db) == 2  # 1 pre-spent + 1 for the one delivery


async def test_concurrent_passes_on_two_deliverers_spend_one_unit(db):
    """The lock is per deliverer; the claim protects across deliverers too."""
    await controls.set_level(1, db)
    svc = AgendaService(db)
    it = await svc.create("task_done", "done", ["task:1"], 0.9)
    out = await asyncio.gather(*(AgendaDeliverer(AgendaService(db)).deliver_due() for _ in range(3)))
    assert sum(len(x) for x in out) == 1
    assert await _messages_used(db) == 1
    row = await _row(db, it.id)
    assert row["state"] == "delivered"
    assert row.get("delivery_claim") is None and row.get("delivery_claimed_at") is None


async def test_refused_gate_returns_the_item_to_pending_unclaimed(db, monkeypatch):
    monkeypatch.setattr(settings, "autonomy_budget_messages_level1", 1)
    await controls.set_level(1, db)
    assert (await may_initiate("task_done", db=db)).allowed  # budget now exhausted
    svc = AgendaService(db)
    it = await svc.create("task_done", "done", ["task:1"], 0.9)
    dv = AgendaDeliverer(svc)
    assert await dv.deliver_due() == []
    row = await _row(db, it.id)
    assert row["state"] == "pending"
    assert row.get("delivery_claim") is None and row.get("delivery_claimed_at") is None
    get_clock().advance(86400)  # next day: budget resets, the item is deliverable
    assert [i.id for i in await dv.deliver_due()] == [it.id]


async def test_live_claim_is_skipped_and_a_stale_claim_is_taken_over(db):
    await controls.set_level(1, db)
    svc = AgendaService(db)
    it = await svc.create("task_done", "done", ["task:1"], 0.9)
    now = get_clock().now()
    await db.query(
        "UPDATE $rid SET delivery_claim = 'other', delivery_claimed_at = $at",
        {"rid": _rid(it.id), "at": now - timedelta(seconds=10)},
    )
    dv = AgendaDeliverer(svc)
    assert await dv.deliver_due() == []  # another pass holds it: no delivery, no spend
    assert await _messages_used(db) == 0
    assert (await _row(db, it.id))["delivery_claim"] == "other"
    await db.query(
        "UPDATE $rid SET delivery_claimed_at = $at",
        {"rid": _rid(it.id), "at": now - timedelta(seconds=delivery.CLAIM_STALE_SECONDS + 1)},
    )
    assert [i.id for i in await dv.deliver_due()] == [it.id]  # that pass died
    assert await _messages_used(db) == 1


async def test_gate_error_releases_the_claim(db, monkeypatch):
    await controls.set_level(1, db)
    svc = AgendaService(db)
    it = await svc.create("task_done", "done", ["task:1"], 0.9)

    async def boom(*a, **k):
        raise RuntimeError("gate down")

    monkeypatch.setattr(delivery, "may_initiate", boom)
    with pytest.raises(RuntimeError):
        await AgendaDeliverer(svc).deliver_due()
    row = await _row(db, it.id)
    assert row["state"] == "pending" and row.get("delivery_claim") is None


# -- A4: first spends of a day -----------------------------------------------------------
async def test_concurrent_first_may_initiate_of_a_day_all_return_decisions(db):
    await controls.set_level(3, db)
    out = await asyncio.gather(*(may_initiate("sage_call", db=db) for _ in range(3)), return_exceptions=True)
    assert all(isinstance(d, controls.Decision) and d.allowed for d in out), out
    state = await controls.budget_state(db=db)
    assert state["resources"]["sage_calls"]["used"] == 3


async def test_existing_day_row_keeps_its_counters(db):
    await controls.set_level(3, db)
    for _ in range(2):
        assert (await may_initiate("sage_call", db=db)).allowed
    state = await controls.budget_state(db=db)
    assert state["resources"]["sage_calls"]["used"] == 2


async def test_concurrent_record_spend_on_a_fresh_day_sums(db):
    out = await asyncio.gather(
        *(curiosity_budget.record_spend(investigations=1, tokens=10, spend_usd=0.01, db=db) for _ in range(4)),
        return_exceptions=True,
    )
    assert not [o for o in out if isinstance(o, BaseException)], out
    rem = await curiosity_budget.get_remaining(db=db)
    assert rem["investigations_used"] == 4
    assert rem["tokens_used"] == 40
    assert rem["spend_usd_used"] == pytest.approx(0.04)


async def test_concurrent_first_load_budget_does_not_raise(db):
    out = await asyncio.gather(*(curiosity_budget.load_budget(db=db) for _ in range(3)), return_exceptions=True)
    assert all(isinstance(b, curiosity_budget.Budget) for b in out), out
