"""Embedded-DB test for GET /inspector/cost (card P2-14b): cost by tier and layer from stored traces."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aura.api.routes import inspector
from tests.scenarios.runner import EmbeddedSurrealDB


@pytest.fixture
async def db(monkeypatch):
    database = EmbeddedSurrealDB()
    await database.connect()
    monkeypatch.setattr(inspector, "_db", lambda: database)
    yield database
    await database.close()


def _span(name, cost):
    return {"name": name, "kind": "llm", "start_ms": 0, "cost_usd": cost}


async def _turn(db, key, started, tier, spans, consult=None):
    from aura.db.query_utils import to_record_id
    await db.query("CREATE $rid CONTENT $d", {"rid": to_record_id(f"turn_trace:{key}"), "d": {
        "turn_id": key, "started_at": started, "tier": tier, "cost_complete": True,
        "spans": spans, "consult": consult or []}})


async def test_cost_by_tier_and_layer(db):
    d = lambda day, hour: datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc)
    await _turn(db, "aaaaaaaa", d(10, 9), "core", [_span("l1", 0.001), _span("l3_round", 0.05), _span("post.l2", 0.01)])
    await _turn(db, "bbbbbbbb", d(10, 11), "titan", [_span("l3_round", 0.3)],
                consult=[{"tier": "sage", "cost_usd": 0.02}])
    await _turn(db, "cccccccc", d(7, 11), "lean", [_span("l3_round", 0.02)])
    await _turn(db, "dddddddd", d(1, 11), "lean", [_span("l3_round", 9.0)])  # older than the window
    out = await inspector.get_cost(today="2026-12-10T00:00:00+00:00", since="2026-12-05T00:00:00+00:00")
    assert out["today"]["turns"] == 2
    assert out["today"]["total_usd"] == pytest.approx(0.381)
    assert out["today"]["by_tier"] == {"core": pytest.approx(0.061), "titan": pytest.approx(0.32)}
    assert out["today"]["by_layer"]["L3"] == pytest.approx(0.35)
    assert out["today"]["by_layer"]["consult"] == pytest.approx(0.02)
    assert out["week"]["turns"] == 3
    assert out["week"]["total_usd"] == pytest.approx(0.401)
    assert out["week"]["by_tier"]["lean"] == pytest.approx(0.02)
    assert out["truncated"] is False


async def test_cost_bad_date_is_400(db):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await inspector.get_cost(today="nope")
    assert exc.value.status_code == 400
