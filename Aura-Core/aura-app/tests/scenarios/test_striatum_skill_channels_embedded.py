"""FU-11: skills and library cards as Striatum channels, with the real store and schema.

Embedded SurrealDB carrying the app schema, the real Striatum model and store, the
real skill and card stores, the real autonomy gate, a FakeClock and scripted fake
LLMs. Covers: a skill used across turns rises, an unused card falls, a skill loaded
from a stub is a miss, guests never shape the channels, on mode ranks a learned skill
into the full slot through the real turn pipeline, shadow logs both selectors' skills,
the ablation with skill presence off, and the imagination warm-up for new and changed
skills and cards through the same gate and per-dream cap.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.autonomy import agenda as agenda_mod
from aura.autonomy import controls, trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.learning.skill_store import SkillStore
from aura.engines.library.store import CardStore
from aura.engines.striatum import dream, examples, learn
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.features import TurnContext, descriptor_for_tool, featurize
from aura.engines.striatum.model import StriatumModel
from aura.executor.tool_presence import SkillOffer, ToolPresence
from aura.executor.tool_registry import ToolHealth, ToolRecord, get_tool_registry, reset_tool_registry
from aura.llm.tool_calls import ModelTurn
from aura.orchestrator.coordinator import Orchestrator
from aura.tiers import reset_tier_cache
from tests.scenarios.runner import EmbeddedSurrealDB

_NOON = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
WEATHER = "what is the weather in paris today"
DEPLOY = "please deploy the site to production"
TOOLS = ("weather_lookup", "write_poem", "read_file", "web_search", "find_capability")
SKILL_FLAGS = ("skill_presence_enabled", "skills_v2_enabled", "skill_selection_enabled")


def _rec(name: str) -> ToolRecord:
    return ToolRecord(
        name=name, description=f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"),
    )


def _offer(name: str, score: float = 0.1, body: str = "BODY", tools: tuple[str, ...] = ()) -> SkillOffer:
    doc = f"concept_card:{name[6:]}" if name.startswith("card: ") else f"skill_doc:{name}"
    return SkillOffer(name, f"when {name}", doc, 0 if name.startswith("card: ") else 1, score, body, (), tools)


def _x(message: str) -> dict[int, float]:
    return featurize(TurnContext(message=message, requester_role="owner", now=get_clock().now())).values


@pytest.fixture
async def db(monkeypatch, tmp_path):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOON))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    for mod in (agenda_mod, controls, trace):
        monkeypatch.setattr(mod, "get_db_client", lambda d=d: d)
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    monkeypatch.setattr(settings, "striatum_sample", False)
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    for flag in SKILL_FLAGS:
        monkeypatch.setattr(settings, flag, True)
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "layer_l2_enabled", False)
    monkeypatch.setattr(settings, "layer_l4_enabled", False)
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", False)
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "sage_model", "test/sage-model")
    monkeypatch.setattr(settings, "model_stack_index", 0)
    monkeypatch.setattr(striatum_store, "_model", None)
    monkeypatch.setattr(striatum_store, "_store", None)
    reset_tier_cache()
    controls.reset_cache()
    learn.reset()
    reset_tool_registry()
    for name in TOOLS:
        get_tool_registry().register(_rec(name))
    await controls.set_level(2, d)
    yield d
    learn.reset()
    reset_tool_registry()
    controls.reset_cache()
    reset_tier_cache()
    set_clock(Clock())
    await d.close()


def _begin(presence: ToolPresence, offers: list, message: str, role: str = "owner"):
    return learn.begin_turn(
        message=message, offered_tools=list(presence.full), presence=presence, goal_context=None,
        route=None, stakes=None, emotional_state=None, venue="app", requester_role=role,
        conversation_id="c1", user_id="u1", skill_offers=offers,
    )


def _presence(full: list, stubs: list = ()) -> ToolPresence:
    return ToolPresence(skills_full=list(full), skill_stubs=list(stubs))


async def _p(channel: str, message: str) -> float:
    model, _ = await learn._model_and_store()
    return model.score(_x(message), [channel], sample=False)[channel].p_mean


async def _channel_rows(db) -> dict[str, int]:
    rows = extract_rows(await db.query("SELECT channel, n_updates FROM striatum_channel"))
    return {r["channel"]: r["n_updates"] for r in rows}


# ---------------------------------------------------------------------------- learning


async def test_a_skill_used_across_turns_rises(db):
    offer = _offer("deploy-site", tools=("web_search",))
    model, _ = await learn._model_and_store()
    model.ensure_channel("skill:deploy-site", learn.offer_descriptor(offer), _NOON)
    ps = [await _p("skill:deploy-site", DEPLOY)]
    for i in range(4):
        get_clock().advance(60)
        presence = _presence([offer])
        turn = _begin(presence, [offer], DEPLOY)
        assert turn.skill_levels == {"skill:deploy-site": "full"}
        if i % 2 == 0:
            presence.skills_requested.append("deploy-site")      # load_skill on the full skill
        else:
            turn.calls.append(("web_search", True))              # a tool the skill needs
        rec = await learn.learn_turn(turn, experience_id=f"experience:e{i}")
        labels = {lb["tool"]: lb["outcome"] for lb in rec["labels"]}
        assert labels["skill:deploy-site"] == "success"
        ps.append(await _p("skill:deploy-site", DEPLOY))
    assert all(b > a for a, b in zip(ps, ps[1:])), ps
    # Saved in the real tables, prefixed, next to the tool channel.
    rows = await _channel_rows(db)
    assert rows["skill:deploy-site"] == 4 and "web_search" in rows
    reloaded = await striatum_store.StriatumStore(db).load()
    assert reloaded.channels["skill:deploy-site"].n_updates == 4
    # The example rows carry the skill labels, so the dream replays them.
    ex = extract_rows(await db.query("SELECT * FROM striatum_example"))
    assert len(ex) == 4 and all(any(lb["tool"] == "skill:deploy-site" for lb in r["labels"]) for r in ex)


async def test_an_unused_card_falls(db):
    card = _offer("card: Sourdough baking", body="Feed the starter.")
    msg = "how long should the sourdough proof"
    model, _ = await learn._model_and_store()
    model.ensure_channel("card:Sourdough baking", learn.offer_descriptor(card), _NOON)
    ps = [await _p("card:Sourdough baking", msg)]
    for i in range(4):
        get_clock().advance(60)
        turn = _begin(_presence([card]), [card], msg)
        rec = await learn.learn_turn(turn)
        assert [(lb["tool"], lb["outcome"], lb["label"]) for lb in rec["labels"]] == [
            ("card:Sourdough baking", "unused", settings.striatum_label_unused)]
        ps.append(await _p("card:Sourdough baking", msg))
    assert all(b < a for a, b in zip(ps, ps[1:])), ps
    assert (await _channel_rows(db))["card:Sourdough baking"] == 4


async def test_loading_a_stub_is_a_miss_and_a_negative_outcome_relabels_it(db):
    stub = _offer("deploy-site", body="")
    presence = _presence([], [stub])
    turn = _begin(presence, [stub], DEPLOY)
    assert turn.skill_levels == {"skill:deploy-site": "stub"}
    presence.load_skill(_offer("deploy-site", body="DEPLOY BODY"))  # what load_skill does
    turn.calls.append(("load_skill", True))
    rec = await learn.learn_turn(turn, experience_id="experience:m1")
    [lb] = rec["labels"]
    assert (lb["tool"], lb["level"], lb["outcome"], lb["lr"], lb["via"]) == (
        "skill:deploy-site", "stub", "miss", settings.striatum_miss_lr_scale, "load_skill")
    await learn.on_outcome("experience:m1", "negative")
    row = extract_rows(await db.query("SELECT * FROM striatum_example"))[0]
    assert row["labels"][0]["outcome"] == "corrected"


async def test_guests_never_shape_skill_channels(db):
    offer = _offer("deploy-site")
    presence = _presence([offer])
    presence.skills_requested.append("deploy-site")
    assert _begin(presence, [offer], DEPLOY, role="guest") is None
    assert await learn.learn_turn(None) is None
    turn = _begin(presence, [offer], DEPLOY)
    turn.requester_role = "guest"
    assert await learn.learn_turn(turn) is None
    assert await _channel_rows(db) == {}


async def test_ablation_skill_presence_off_has_no_skill_channels(db, monkeypatch):
    monkeypatch.setattr(settings, "skill_presence_enabled", False)
    presence = ToolPresence(full=[get_tool_registry().get("web_search")])  # skills_full None
    turn = _begin(presence, None, DEPLOY)
    assert turn.skill_levels == {} and turn.skill_offers is None
    turn.calls.append(("web_search", True))
    rec = await learn.learn_turn(turn)
    assert [lb["tool"] for lb in rec["labels"]] == ["web_search"]
    assert list(await _channel_rows(db)) == ["web_search"]


# ---------------------------------------------------------------------------- the turn pipeline


def _trained_model() -> StriatumModel:
    """Tools learned on weather turns; the skill weather-brief used on them too."""
    model = StriatumModel(seed=1)
    reg = get_tool_registry()
    for n in TOOLS:
        if n != "find_capability":
            model.ensure_channel(n, descriptor_for_tool(reg.get(n)), _NOON)
    model.ensure_channel("skill:weather-brief", learn.offer_descriptor(_offer("weather-brief")), _NOON)
    xw = _x(WEATHER)
    plan = [("weather_lookup", xw, 1.0, 1.0), ("write_poem", xw, 0.0, 1.0), ("web_search", xw, 0.0, 1.0),
            ("skill:weather-brief", xw, 1.0, 1.0)] * 20
    model.update_batch(plan, now=_NOON)
    return model


def _script(orch, offers: list[SkillOffer]) -> None:
    orch._post_response_chain = Orchestrator._post_response_chain.__get__(orch)
    reg = get_tool_registry()
    orch._fake_tool_registry.all = MagicMock(side_effect=lambda: reg.all())
    orch._fake_tool_registry.select_tools = AsyncMock(return_value=[reg.get("web_search"), reg.get("write_poem")])
    orch._skill_offers = AsyncMock(return_value=list(offers))
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(side_effect=[
        ModelTurn("", [{"tool": "weather_lookup", "arguments": {"city": "paris"}}]),
        ModelTurn("final answer", []),
    ])
    orch.tool_executor.execute_and_feedback = AsyncMock(return_value="✅ Tool weather_lookup succeeded\nR1")
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])


async def _turn(orch) -> list:
    get_clock().advance(60)
    return [ev async for ev in orch._turn_pipeline(
        WEATHER, "u1", None, stream=False, context_limit=None,
        conversation_id="c1", session_id=None, context_mode="deep_work", requester_role="owner",
    )]


async def _settle(db, rows: int) -> list[dict]:
    for _ in range(400):
        await asyncio.sleep(0.005)
        if turn_trace._WRITES:
            await asyncio.gather(*list(turn_trace._WRITES))
        found = extract_rows(await db.query("SELECT * FROM turn_trace ORDER BY started_at"))
        if len(found) >= rows:
            return found
    raise AssertionError("post-response chain did not finish")


def _first_context(orch):
    return orch.llm_layers.l3_synthesis.call_args_list[0].args[0]


async def test_on_mode_ranks_the_learned_skill_with_real_scores(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "on")
    monkeypatch.setattr(settings, "striatum_on_min_updates", 1)
    monkeypatch.setattr(settings, "striatum_value_tokens", 100000.0)
    monkeypatch.setattr(striatum_store, "_model", _trained_model())
    offer = _offer("weather-brief", score=0.1, body="WEATHER-BRIEF")
    orch = turn_orchestrator
    _script(orch, [offer])
    events = await _turn(orch)
    assert events[-1].text == "final answer"
    rows = await _settle(db, 1)

    orch._fake_tool_registry.select_tools.assert_not_called()
    ctx = _first_context(orch)
    # Its own score 0.1 is below every unscored tool (0.7); Striatum's p puts it in a full slot.
    assert ("weather-brief", "WEATHER-BRIEF") in ctx.skills_in_use
    turn = await turn_trace.get_turn(rows[0]["turn_id"])
    pres = turn["striatum"]["presence"]
    assert pres["source"] == "striatum"
    assert "skill:weather-brief" in pres["scores"] and "skill:weather-brief" in pres["why"]
    assert pres["skills"] == {"striatum": {"full": ["skill:weather-brief"], "stub": []}}
    labels = {lb["tool"]: lb["outcome"] for lb in turn["striatum"]["labels"]}
    assert labels["weather_lookup"] == "success" and labels["skill:weather-brief"] == "unused"


async def test_shadow_logs_both_selectors_skills_after_the_reply(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_value_tokens", 100000.0)
    monkeypatch.setattr(striatum_store, "_model", _trained_model())
    offers = [_offer("weather-brief", score=0.1, body="WEATHER-BRIEF")]
    orch = turn_orchestrator
    _script(orch, offers)
    await _turn(orch)
    rows = await _settle(db, 1)
    orch._fake_tool_registry.select_tools.assert_called_once()
    pres = (await turn_trace.get_turn(rows[0]["turn_id"]))["striatum"]["presence"]
    assert pres["source"] == "select_tools"
    assert set(pres["skills"]) == {"selector", "striatum"}
    assert "skill:weather-brief" in pres["skills"]["striatum"]["full"]
    assert "skill:weather-brief" in pres["scores"]


async def test_ablation_pipeline_with_skill_presence_off(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "skill_presence_enabled", False)
    monkeypatch.setattr(settings, "striatum_mode", "on")
    monkeypatch.setattr(settings, "striatum_on_min_updates", 1)
    monkeypatch.setattr(striatum_store, "_model", _trained_model())
    orch = turn_orchestrator
    _script(orch, [_offer("weather-brief", body="WEATHER-BRIEF")])
    await _turn(orch)
    rows = await _settle(db, 1)
    orch._skill_offers.assert_not_called()
    assert _first_context(orch).skills_in_use is None
    st = (await turn_trace.get_turn(rows[0]["turn_id"]))["striatum"]
    assert "skills" not in st["presence"]
    assert not any(learn.is_skill_channel(lb["tool"]) for lb in st["labels"])
    assert not any(learn.is_skill_channel(ch) for ch in st["presence"]["scores"])


# ---------------------------------------------------------------------------- imagination


NEEDED = ["deploy the site now", "push the website live", "ship the new homepage"]
NEAR = ["what is the weather", "write a poem", "read my notes"]


class FakeSage:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def plain_call_with_usage(self, model, system, user, max_tokens, temperature):
        self.calls.append({"model": model, "system": system, "user": user})
        return json.dumps({"needed": NEEDED, "near_misses": NEAR}), None


async def _live_skill(db, name: str, when: str) -> str:
    store = SkillStore(db)
    doc = await store.create_doc(name, when)
    await store.add_version(doc.id, "BODY", "taught", approved=True)
    await store.set_active(doc.id, 1)
    return doc.id


async def test_new_and_changed_skills_and_cards_are_imagined_through_the_gate(db, monkeypatch):
    monkeypatch.setattr(settings, "library_enabled", True)
    model, store = await learn._model_and_store()
    sage = FakeSage()
    sid = await _live_skill(db, "deploy-site", "when the owner deploys the site")
    await CardStore(db).save("Sourdough baking", summary="starter and proofing", domain_tags=["baking"])

    # First dream: a baseline of tools, skills and cards, no call.
    first = await dream.imagine(model, store, sage, now=_NOON, db=db)
    assert first == {"tools": {}, "waiting": 0} and sage.calls == []
    chans = {r["channel"] for r in extract_rows(await db.query("SELECT channel FROM striatum_imagined"))}
    assert {"skill:deploy-site", "card:Sourdough baking", "baseline:skills", "baseline:cards"} <= chans

    # A new skill and a changed card: imagined, gated with the channel as ref.
    await _live_skill(db, "plant-care", "when the owner asks about house plants")
    await CardStore(db).save("Sourdough baking", summary="starter, proofing and scoring", domain_tags=["baking"])
    out = await dream.imagine(model, store, sage, now=_NOON + timedelta(days=1), db=db)
    assert set(out["tools"]) == {"skill:plant-care", "card:Sourdough baking"}
    assert all(isinstance(v, dict) and v["updates"] == 6 for v in out["tools"].values())
    assert len(sage.calls) == 2 and "skill:plant-care" in sage.calls[1]["user"] + sage.calls[0]["user"]
    refs = [r["refs"] for r in extract_rows(await db.query(
        "SELECT refs FROM autonomy_trace WHERE action = 'initiate:sage_call'"))]
    assert sorted(r[0] for r in refs) == ["card:Sourdough baking", "skill:plant-care"]
    assert model.channels["skill:plant-care"].n_updates == 6
    assert "dt:kind:skill" in model.channels["skill:plant-care"].desc_names.values()
    assert len(await examples.imagined_examples("skill:plant-care", db=db)) == 6

    # Unchanged next dream: no call. A changed skill: one call.
    await dream.imagine(model, store, sage, now=_NOON + timedelta(days=2), db=db)
    assert len(sage.calls) == 2
    await SkillStore(db)._update(sid, {"when_to_use": "when the owner deploys or rolls back the site"})
    out = await dream.imagine(model, store, sage, now=_NOON + timedelta(days=3), db=db)
    assert list(out["tools"]) == ["skill:deploy-site"] and len(sage.calls) == 3


async def test_skill_imagination_shares_the_cap_and_waits_when_refused(db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_imagine_max_per_dream", 1)
    model, store = await learn._model_and_store()
    sage = FakeSage()
    await dream.imagine(model, store, sage, now=_NOON, db=db)  # baseline (no skills yet)
    get_tool_registry().register(_rec("pet_care"))
    await _live_skill(db, "deploy-site", "when the owner deploys the site")
    out = await dream.imagine(model, store, sage, now=_NOON, db=db)
    assert list(out["tools"]) == ["pet_care"] and out["waiting"] == 1 and len(sage.calls) == 1

    monkeypatch.setattr(settings, "autonomy_enabled", False)
    out = await dream.imagine(model, store, sage, now=_NOON, db=db)
    assert out["tools"] == {"skill:deploy-site": "refused:autonomy_disabled"} and len(sage.calls) == 1
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    out = await dream.imagine(model, store, sage, now=_NOON, db=db)
    assert isinstance(out["tools"]["skill:deploy-site"], dict) and len(sage.calls) == 2


async def test_skill_presence_off_leaves_skills_out_of_imagination(db, monkeypatch):
    monkeypatch.setattr(settings, "skill_presence_enabled", False)
    model, store = await learn._model_and_store()
    sage = FakeSage()
    await _live_skill(db, "deploy-site", "when the owner deploys the site")
    await dream.imagine(model, store, sage, now=_NOON, db=db)
    chans = {r["channel"] for r in extract_rows(await db.query("SELECT channel FROM striatum_imagined"))}
    assert chans == {n for n in TOOLS if n != "find_capability"}
    await _live_skill(db, "plant-care", "when the owner asks about house plants")
    out = await dream.imagine(model, store, sage, now=_NOON, db=db)
    assert out == {"tools": {}, "waiting": 0} and sage.calls == []
