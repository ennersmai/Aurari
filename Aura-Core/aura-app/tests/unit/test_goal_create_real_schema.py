"""FU-07: goal creation works on the real SCHEMAFULL goal table."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from aura.db.query_utils import extract_rows, to_record_id
from aura.engines.goal import engine as engine_mod
from aura.engines.goal.engine import GoalEngine
from tests.scenarios.runner import EmbeddedSurrealDB


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    monkeypatch.setattr(engine_mod, "get_db_client", lambda: d)
    yield d
    await d.close()


async def _stored(db, goal_id):
    return extract_rows(await db.query("SELECT * FROM $rid", {"rid": to_record_id(f"goal:{goal_id}")}))


async def _reload(goal_id):
    fresh = GoalEngine()
    await fresh.initialize()
    return [g for g in fresh.active_goals if g.goal_id == goal_id]


async def test_formulate_goal_creates_row_matching_id(db):
    eng = GoalEngine()
    goal = await eng.formulate_goal("boredom", {})
    assert goal is not None
    rows = await _stored(db, goal.goal_id)
    assert len(rows) == 1 and rows[0]["name"] == goal.name
    assert len(await _reload(goal.goal_id)) == 1


async def test_generate_goal_on_demand_creates_row_matching_id(db):
    class Client:
        async def complete(self, **kw):
            return json.dumps({"name": "Study tides", "description": "Look at how tides work",
                               "goal_type": "curiosity_driven", "priority": 0.8,
                               "emotional_alignment": {"curiosity": 0.7}, "reasoning": "why"})

    emotion = SimpleNamespace(
        description="calm", vector=SimpleNamespace(model_dump=lambda: {"curiosity": 0.7}))

    class Emo:
        async def get_current_state(self):
            return emotion

    class Learn:
        async def get_learning_context(self, **kw):
            return SimpleNamespace(insights=[], mastery_level=0.0)

    eng = GoalEngine()
    eng._llm_layers = SimpleNamespace(client=Client(), l3_model="fake")
    eng._emotion_engine = Emo()
    eng._learning_engine = Learn()
    goal = await eng.generate_goal_on_demand("user_requested")
    assert goal is not None and goal.name == "Study tides"
    rows = await _stored(db, goal.goal_id)
    assert len(rows) == 1 and rows[0]["name"] == "Study tides"
    assert "goal_id" not in rows[0]
    assert len(await _reload(goal.goal_id)) == 1
