"""P2-20: skills at three levels of presence, one shared pool and budget with tools.

Phase 2 plan 7.2 (skills) and D13: presence decides what is visible, never what
is permitted. load_skill brings a stub or absent skill to full for the rest of
the turn, only for skills whose tools pass the executor's own gates.
Skills live in the embedded SurrealDB with the real schema; no model is called.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.learning.skill_index import loadable, presence_offers
from aura.engines.learning.skill_store import SkillStore
from aura.executor import tool_presence
from aura.executor.decisions import DecisionService, set_decision_service
from aura.executor.tool_executor import ToolExecutor
from aura.executor.tool_presence import (
    LOAD_SKILL,
    PreconditionContext,
    SkillOffer,
    build_presence,
    skill_presence_on,
)
from aura.executor.tool_registry import (
    ToolHealth,
    ToolRecord,
    get_tool_registry,
    load_builtin_tools,
    reset_tool_registry,
)
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.llm.tool_calls import ModelTurn
from aura.models.session import SessionContext
from aura.orchestrator.coordinator import Orchestrator
from aura.tiers import LEAN, reset_tier_cache
from aura.tools import find_capability, load_skill
from tests.scenarios.runner import EmbeddedSurrealDB

_START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_PROFILE = SimpleNamespace(full_tools_max=3, stub_tools_max=3)


def _vec(*pairs: tuple[int, float]) -> list[float]:
    v = [0.0] * 768
    for i, x in pairs:
        v[i] = x
    return v


def _rec(name: str) -> ToolRecord:
    return ToolRecord(
        name=name,
        description=f"Does {name}.",
        input_schema={"type": "object", "properties": {}},
        transport="builtin",
        risk="read",
        health=ToolHealth(status="online"),
    )


def _offer(name: str, score: float, chosen: bool = False) -> SkillOffer:
    return SkillOffer(name, f"when {name}", f"skill_doc:{name}", 1, score, "BODY" if chosen else "")


def _ctx() -> PreconditionContext:
    return PreconditionContext(user_input="hi")


def _spans(t, name: str) -> list[dict]:
    return [s for s in t.spans if s["name"] == name]


@pytest.fixture(autouse=True)
def tiers(tmp_path, monkeypatch):
    """The default tier (Lean) without the app's override file."""
    reset_tier_cache()
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "model_stack_index", 0)
    yield
    reset_tier_cache()


@pytest.fixture
def flags(monkeypatch):
    for flag in ("tool_presence_enabled", "skill_presence_enabled", "skills_v2_enabled",
                 "skill_selection_enabled"):
        monkeypatch.setattr(settings, flag, True)


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_START))
    monkeypatch.setattr("aura.engines.learning.skill_store.get_db_client", lambda: d)
    set_decision_service(DecisionService(db=d))
    yield d
    set_decision_service(None)  # type: ignore[arg-type]
    set_clock(Clock())
    await d.close()


async def _skill(d, name, vec, body, tools=None, approved=True):
    store = SkillStore(d)
    doc = await store.create_doc(name, f"when {name}", when_embedding=vec)
    await store.add_version(doc.id, body, "taught", tools=tools, approved=approved)
    if approved:
        await store.set_active(doc.id, 1)
    return doc


@pytest.fixture
def registry(flags):
    reset_tool_registry()
    for record in load_builtin_tools():
        get_tool_registry().register(record)
    yield get_tool_registry()
    reset_tool_registry()


class _NoSkillsDB:
    async def query(self, sql: str, vars: dict | None = None) -> list[dict]:
        return []

    async def merge(self, thing: str, data: dict) -> Any:  # noqa: ARG002
        return []


@pytest.fixture
def executor(registry):
    ex = ToolExecutor.__new__(ToolExecutor)
    ex.logger = logging.getLogger("aura.executor.test")
    ex.db = _NoSkillsDB()
    ex._llm_layers = None
    return ex


@pytest.fixture
def trace(monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    t, token = turn_trace.start(stream=False)
    yield t
    turn_trace.detach(token)


# ------------------------------------------------------------- shared pool and budget

_TOOLS = [_rec(f"t{i}") for i in range(5)]
_SCORES = {"t0": 0.9, "t1": 0.8, "t2": 0.5, "t3": 0.4, "t4": 0.3}


def test_strong_skill_takes_the_full_slot_of_a_weak_tool():
    strong = _offer("deploy", 0.85, chosen=True)
    presence, _ = build_presence(_TOOLS, _TOOLS, _PROFILE, _ctx(), skills=[strong],
                                 tool_scores=_SCORES)
    assert presence.full_names() == ["t0", "t1"]  # t2 lost its full slot to the skill
    assert presence.skill_names() == {"full": ["deploy"], "stub": []}
    assert presence.stub_names() == ["t2", "t3", "t4"]
    assert presence.skills_in_use() == [("deploy", "BODY")]
    assert presence.chosen_skills() == [("skill_doc:deploy", 1)]


def test_weak_skill_never_displaces_a_stronger_tool_and_shares_the_stub_cap():
    weak = _offer("weak", 0.2, chosen=True)
    presence, _ = build_presence(_TOOLS, _TOOLS, _PROFILE, _ctx(), skills=[weak],
                                 tool_scores=_SCORES)
    assert presence.full_names() == ["t0", "t1", "t2"]
    assert presence.stub_names() == ["t3", "t4"]
    assert presence.skill_names() == {"full": [], "stub": ["weak"]}  # third stub slot
    assert presence.skills_in_use() == []
    # A full stub cap leaves the weakest absent, skill or tool alike.
    many = [_rec(f"t{i}") for i in range(7)]
    presence, _ = build_presence(many, many, _PROFILE, _ctx(), skills=[weak], tool_scores={})
    assert len(presence.stubs) + len(presence.skill_stubs) == _PROFILE.stub_tools_max
    assert presence.skill_level("weak") == "absent"


def test_unchosen_skill_is_a_stub_even_when_strong():
    strong = _offer("strong", 0.95)  # not sampled: no body, so never full by itself
    presence, _ = build_presence(_TOOLS, _TOOLS, _PROFILE, _ctx(), skills=[strong],
                                 tool_scores=_SCORES)
    assert presence.full_names() == ["t0", "t1", "t2"]
    assert presence.skill_stubs[0].name == "strong"  # first in the shared stub order
    assert presence.stub_names() == ["t3", "t4"]


def test_unscored_tools_count_as_the_configured_score(monkeypatch):
    monkeypatch.setattr(settings, "skill_presence_unscored_tool_score", 0.7)
    above = build_presence(_TOOLS, _TOOLS, _PROFILE, _ctx(), skills=[_offer("a", 0.71, True)])[0]
    below = build_presence(_TOOLS, _TOOLS, _PROFILE, _ctx(), skills=[_offer("b", 0.7, True)])[0]
    assert above.skill_names()["full"] == ["a"] and above.full_names() == ["t0", "t1"]
    assert below.full_names() == ["t0", "t1", "t2"] and below.skill_names()["stub"] == ["b"]


def test_always_full_tools_keep_their_slot_and_load_skill_is_placed_full(monkeypatch):
    monkeypatch.setattr(settings, "tool_always_full", ["t4"])
    pool = _TOOLS + [_rec("find_capability"), _rec(LOAD_SKILL)]
    presence, _ = build_presence(pool, pool, _PROFILE, _ctx(),
                                 skills=[_offer("s", 5.0, True)], tool_scores=_SCORES)
    assert presence.full_names() == ["t4", "t0", "find_capability", LOAD_SKILL]
    assert presence.skill_names()["full"] == ["s"]


def test_ablation_without_skills_build_presence_is_unchanged():
    pool = _TOOLS + [_rec("find_capability"), _rec(LOAD_SKILL)]
    before, _ = build_presence(_TOOLS, pool, _PROFILE, _ctx())
    assert before.full_names() == ["t0", "t1", "t2", "find_capability"]  # no load_skill
    assert before.stub_names() == ["t3", "t4"]
    assert not before.skills_on and before.skill_index_text() == ""
    assert before.load_skill(_offer("x", 1.0, True)) is False
    # Skills on with no skill this turn: tools as before plus load_skill.
    on, _ = build_presence(_TOOLS, pool, _PROFILE, _ctx(), skills=[], tool_scores=_SCORES)
    assert on.full_names() == before.full_names() + [LOAD_SKILL]
    assert on.stub_names() == before.stub_names()


def test_flag_needs_tool_presence_and_skill_selection(monkeypatch, flags):
    assert skill_presence_on()
    for flag in ("tool_presence_enabled", "skills_v2_enabled", "skill_selection_enabled",
                 "skill_presence_enabled"):
        monkeypatch.setattr(settings, flag, False)
        assert not skill_presence_on()
        monkeypatch.setattr(settings, flag, True)


def test_registry_hides_load_skill_unless_skill_presence_on(monkeypatch):
    reset_tool_registry()
    try:
        for record in load_builtin_tools():
            get_tool_registry().register(record)
        monkeypatch.setattr(settings, "tool_presence_enabled", True)
        assert LOAD_SKILL not in {r.name for r in get_tool_registry().all()}
        for flag in ("skill_presence_enabled", "skills_v2_enabled", "skill_selection_enabled"):
            monkeypatch.setattr(settings, flag, True)
        assert LOAD_SKILL in {r.name for r in get_tool_registry().all()}
    finally:
        reset_tool_registry()


# ------------------------------------------------------------- offers from the real store


async def test_presence_offers_sample_one_full_and_apply_the_tool_filter(db, flags):
    await _skill(db, "ship-site", _vec((0, 1.0)), "SHIP", tools=["delegate_work"])
    await _skill(db, "look-up", _vec((0, 1.0), (1, 0.1)), "LOOK", tools=["web_search"])
    await _skill(db, "far", _vec((1, 1.0)), "FAR")
    await _skill(db, "draft", _vec((0, 1.0)), "DRAFT", approved=False)

    offers = await presence_offers(
        SkillStore(db), "q", "owner", random.Random(1),
        tool_allowed=lambda t: t != "delegate_work", request_embedding=_vec((0, 1.0)),
    )
    assert [o.name for o in offers] == ["look-up", "far"]  # best score first
    assert offers[0].body == "LOOK" and offers[1].body == ""  # "far" is under the floor
    assert offers[0].score == pytest.approx(0.995 + settings.tool_selection_success_weight * 0.5,
                                            abs=1e-3)
    assert await presence_offers(
        SkillStore(db), "q", "guest", random.Random(1),
        tool_allowed=lambda t: True, request_embedding=_vec((0, 1.0)),
    ) == []


# ------------------------------------------------------------- load_skill


async def test_load_skill_brings_a_stub_to_full_and_records_usage(db, executor, trace):
    await _skill(db, "deploy", _vec((0, 1.0)), "DEPLOY-STEPS", tools=["web_search"])
    stub = SkillOffer("deploy", "when deploy", "x", 1, 0.2)
    pool = [r for r in get_tool_registry().all()]
    presence, _ = build_presence([], pool, LEAN, _ctx(), skills=[stub])
    assert presence.skill_level("deploy") == "stub" and LOAD_SKILL in presence.full_names()
    token = tool_presence.activate(presence)
    try:
        out = await executor.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "deploy"}}, requester_role="owner"
        )
        again = await executor.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "deploy"}}, requester_role="owner"
        )
    finally:
        tool_presence.deactivate(token)
    assert out["success"] is True and "loaded" in out["result"]
    assert "DEPLOY-STEPS" not in out["result"]  # in the context, not repeated as a result
    assert presence.skills_in_use() == [("deploy", "DEPLOY-STEPS")]
    assert presence.skill_index_text() == "" and presence.skills_loaded == ["deploy"]
    assert again["success"] is True and "already loaded" in again["result"]
    loads = _spans(trace, "skill_load")
    assert [(s["attrs"]["skill"], s["attrs"]["before"], s["attrs"]["outcome"]) for s in loads] == [
        ("deploy", "stub", "loaded"), ("deploy", "full", "already_full"),
    ]


async def test_load_skill_loads_an_absent_skill(db, flags):
    doc = await _skill(db, "absent-one", _vec((5, 1.0)), "ABSENT-BODY")
    presence, _ = build_presence([], [], LEAN, _ctx(), skills=[])
    token = tool_presence.activate(presence)
    try:
        out = await load_skill.run({"name": "absent-one", "_requester_role": "owner"})
    finally:
        tool_presence.deactivate(token)
    assert out["success"] is True
    assert presence.chosen_skills() == [(doc.id, 1)]


async def test_load_skill_only_for_allowed_skills(db, executor, monkeypatch, trace):
    await _skill(db, "needs-delegate", _vec((0, 1.0)), "D-BODY", tools=["delegate_work"])
    await _skill(db, "needs-search", _vec((0, 1.0)), "S-BODY", tools=["web_search"])
    await _skill(db, "unapproved", _vec((0, 1.0)), "U-BODY", approved=False)
    presence, _ = build_presence([], [], LEAN, _ctx(), skills=[])
    token = tool_presence.activate(presence)
    try:
        # Role: a guest is refused by the executor before the tool runs.
        guest = await executor.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "needs-search"}}, requester_role="guest"
        )
        # Session: the executor hands the session to load_skill; its denylist applies to
        # the skill's tools through call_refusal.
        session = SessionContext(session_id="s", tool_denylist=["web_search"])
        by_session = await executor.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "needs-search"}},
            requester_role="owner", session=session,
        )
        # Tier: Lean gates delegate_work, so the skill needing it cannot load.
        monkeypatch.setattr(settings, "tier_profiles_enabled", True)
        monkeypatch.setattr(settings, "model_stack_index", 0)
        by_tier = await executor.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "needs-delegate"}}, requester_role="owner"
        )
        not_live = await load_skill.run({"name": "unapproved", "_requester_role": "owner"})
        unknown = await load_skill.run({"name": "nope", "_requester_role": "owner"})
    finally:
        tool_presence.deactivate(token)
    for out in (guest, by_session, by_tier, not_live, unknown):
        assert out["success"] is False
    assert "not available" in by_session["error"] and "not available" in by_tier["error"]
    assert presence.skills_in_use() == []
    outcomes = [s["attrs"]["outcome"] for s in _spans(trace, "skill_load")]
    assert outcomes == ["tool_not_allowed", "tool_not_allowed", "not_live", "unknown"]


async def test_load_skill_refuses_with_the_flag_off(db, monkeypatch, flags):
    await _skill(db, "x", _vec((0, 1.0)), "X")
    monkeypatch.setattr(settings, "skill_presence_enabled", False)
    out = await load_skill.run({"name": "x", "_requester_role": "owner"})
    assert out["success"] is False and "turned off" in out["error"]


async def test_loadable_uses_the_active_live_version(db, flags):
    doc = await _skill(db, "v", _vec((0, 1.0)), "V1")
    store = SkillStore(db)
    await store.add_version(doc.id, "V2", "corrected", approved=True)
    await store.set_active(doc.id, 2)
    offer, reason = await loadable("v", lambda t: True, store)
    assert reason is None and (offer.version, offer.body) == (2, "V2")


async def test_find_capability_skill_results_are_loadable(db, registry):
    await _skill(db, "deploy-site", _vec((0, 1.0)), "STEPS", tools=["web_search"])
    out = await find_capability.run({"need": "deploy the site", "_requester_role": "owner"})
    assert "skill deploy-site" in out["result"] and "load_skill" in out["result"]


# ------------------------------------------------------------- prompt


def _prompt(**kw) -> str:
    layers = LLMLayers.__new__(LLMLayers)
    return layers._build_l3_system_prompt(SynthesisContext(user_input="hi", **kw), "T", None)


def test_prompt_renders_stubs_with_hint_and_every_full_skill():
    out = _prompt(skill_index="a: when a", skills_in_use=[("b", "B-BODY"), ("c", "C-BODY")])
    assert "call load_skill with its name" in out
    assert "a: when a\n</skill_index>" in out
    assert '<skill_in_use name="b">\nB-BODY\n</skill_in_use>\n<skill_in_use name="c">' in out
    assert _prompt(skills_in_use=[]).count("<skills>") == 0


def test_prompt_without_skills_in_use_is_todays_block():
    kw = dict(skill_index="a: when a", skill_body="BODY", skill_name="a")
    legacy = (
        '<skills>\n<skill_index>\na: when a\n</skill_index>\n'
        '<skill_in_use name="a">\nBODY\n</skill_in_use>\n</skills>\n'
    )
    assert legacy in _prompt(**kw)
    assert _prompt(**kw) == _prompt(**kw, skills_in_use=None)
    assert "load_skill" not in _prompt(**kw)


def test_skills_block_keeps_its_mark_in_cache_order():
    layers = LLMLayers.__new__(LLMLayers)
    marks: list = []
    layers._build_l3_system_prompt(
        SynthesisContext(user_input="hi", skill_index="a: x", skills_in_use=[("b", "B")]),
        "T", None, marks=marks,
    )
    assert "skills" in [name for name, _ in marks]


# ------------------------------------------------------------- the turn


async def _turn(orch, db, monkeypatch, registry, l3):
    from tests.unit.test_skill_selection import FakeEmb

    orch.db = db
    emb = FakeEmb({"deploy my site": _vec((0, 1.0))})
    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", lambda: emb)
    ranked = [r for r in registry.all() if r.name not in ("find_capability", LOAD_SKILL)]

    async def select_tools(text, *, requester_role, scores=None, **kw):
        if scores is not None:
            scores.update({r.name: 0.6 - i * 0.01 for i, r in enumerate(ranked)})
        return ranked

    orch._fake_tool_registry.select_tools = AsyncMock(side_effect=select_tools)
    orch._fake_tool_registry.all = registry.all
    ex = ToolExecutor.__new__(ToolExecutor)
    ex.logger = logging.getLogger("aura.executor.test")
    ex.db = _NoSkillsDB()
    ex._llm_layers = None
    orch.tool_executor = ex
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(side_effect=l3)
    orch._schedule_post_response = MagicMock()
    events = [ev async for ev in orch._turn_pipeline(
        "deploy my site", "u1", None, stream=False, context_limit=None, enable_l2=False,
        conversation_id="c1", reasoning_enabled=False, l2_reasoning_enabled=False,
        session_id=None, context_mode="deep_work", requester_role="owner",
    )]
    for _ in range(5):
        await asyncio.sleep(0)
    return events


async def test_turn_offers_skills_as_stubs_and_loads_on_demand(
    turn_orchestrator, db, registry, monkeypatch
):
    """Done when: skills appear as stubs by default and load on demand."""
    chosen = await _skill(db, "deploy-site", _vec((0, 1.0)), "DEPLOY-BODY", tools=["web_search"])
    other = await _skill(db, "write-notes", _vec((0, 0.5), (1, 0.866)), "NOTES-BODY")
    contexts: list = []

    async def l3(context, **kw):
        contexts.append(context)
        if len(contexts) == 1:
            return ModelTurn("", [{"tool": "load_skill", "arguments": {"name": "write-notes"}}])
        return ModelTurn("done", [])

    events = await _turn(turn_orchestrator, db, monkeypatch, registry, l3)
    assert events[-1].kind == "done" and events[-1].text == "done"

    first, second = contexts[0], contexts[1]
    # The sampled skill (cosine 1.0 + 0.1) beats every tool (<= 0.6): it takes a full slot.
    assert first.skills_in_use == [("deploy-site", "DEPLOY-BODY")]
    assert first.skill_index == "write-notes: when write-notes"  # the other one is a stub
    assert len([r for r in first.offered_tools if r.name not in ("find_capability", LOAD_SKILL)]) \
        == LEAN.full_tools_max - 1
    assert LOAD_SKILL in [r.name for r in first.offered_tools]
    assert first.skill_body is None
    prompt = LLMLayers._build_l3_system_prompt(MagicMock(), first, "2026-01-01 12:00:00 UTC")
    assert "write-notes: when write-notes" in prompt and "NOTES-BODY" not in prompt
    # After load_skill the next round has both skills at full and no stub left.
    assert second.skills_in_use == [("deploy-site", "DEPLOY-BODY"), ("write-notes", "NOTES-BODY")]
    assert second.skill_index is None
    # Attribution (G5-04) gets every skill that was full this turn.
    kwargs = turn_orchestrator._schedule_post_response.call_args.kwargs
    assert kwargs["chosen_skills"] == [(chosen.id, 1), (other.id, 1)]
    assert kwargs["turn_tools"] == ["load_skill"]


@pytest.mark.parametrize("off", ["skill_presence_enabled", "tool_presence_enabled"])
async def test_ablation_flag_off_keeps_todays_skill_context(
    turn_orchestrator, db, registry, monkeypatch, off
):
    """Off: the turn's skill context is exactly what G5-05's _select_skills gives."""
    monkeypatch.setattr(settings, off, False)
    await _skill(db, "deploy-site", _vec((0, 1.0)), "DEPLOY-BODY", tools=["web_search"])
    await _skill(db, "write-notes", _vec((0, 0.5), (1, 0.866)), "NOTES-BODY")
    contexts: list = []

    async def l3(context, **kw):
        contexts.append(context)
        return ModelTurn("done", [])

    await _turn(turn_orchestrator, db, monkeypatch, registry, l3)
    ctx = contexts[0]
    assert "scores" not in turn_orchestrator._fake_tool_registry.select_tools.call_args.kwargs
    assert LOAD_SKILL not in [r.name for r in ctx.offered_tools]
    assert ctx.skills_in_use is None

    expected = SimpleNamespace(
        session=None, chosen_skills=[], skill_index=None, skill_body=None, skill_name=None,
        synthesis_context=SynthesisContext(user_input="deploy my site"),
    )
    await Orchestrator._select_skills(turn_orchestrator, expected, "deploy my site", "owner", None)
    assert (ctx.skill_index, ctx.skill_body, ctx.skill_name) == (
        expected.skill_index, expected.skill_body, expected.skill_name,
    ) == ("deploy-site: when deploy-site\nwrite-notes: when write-notes", "DEPLOY-BODY",
          "deploy-site")
    kwargs = turn_orchestrator._schedule_post_response.call_args.kwargs
    assert kwargs["chosen_skills"] == expected.chosen_skills
    prompt = LLMLayers._build_l3_system_prompt(MagicMock(), ctx, "2026-01-01 12:00:00 UTC")
    assert "load_skill" not in prompt
