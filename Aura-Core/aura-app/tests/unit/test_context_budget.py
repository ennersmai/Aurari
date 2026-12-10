"""P2-40: one context budget per turn, split between history and memory.

Pure functions of ``aura.orchestrator.context_budget``, how the P2-18 prompt
budget keeps the history floor, and the turn pipeline with the flag on and off
(fake LLMs and engines from the ``turn_orchestrator`` fixture). Settings change
through ``monkeypatch.setattr``; the FakeClock is restored with ``set_clock(Clock())``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.engines.recall.assembly import estimate_tokens
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.orchestrator import context_budget as cb
from aura.tiers import TierProfile, trim_history

_NOON = datetime(2026, 1, 7, 12, 0, 0, tzinfo=timezone.utc)  # a Wednesday

PLAN_HISTORY = [
    {"role": "user", "content": "Let's plan the Sluice release: freeze the schema, then cut the branch on Friday."},
    {"role": "assistant", "content": "Plan: 1) freeze the schema 2) cut the branch on Friday 3) tag it. Shall I start?"},
]


@pytest.fixture(autouse=True)
def _clock():
    set_clock(FakeClock(_NOON))
    yield
    set_clock(Clock())


def _msgs(n: int, size: int = 400, start: int = 0) -> list[dict]:
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i} " + "x" * size}
        for i in range(start, start + n)
    ]


# ----------------------------------------------------------------------------- signals


def test_continuity_high_for_yes_do_it_after_a_plan():
    msg = "yes, do it"
    assert cb.continuity(msg, PLAN_HISTORY, cb.message_entities(msg)) >= 0.8
    # Unrelated message, and no history at all, score low.
    other = "tell me about volcanoes in Iceland"
    assert cb.continuity(other, PLAN_HISTORY, cb.message_entities(other)) < 0.3
    assert cb.continuity(msg, [], []) == 0.0
    # Words that continue the plan score above a new topic.
    follow = "should we freeze the schema before Friday?"
    assert cb.continuity(follow, PLAN_HISTORY, cb.message_entities(follow)) > 0.4


def test_short_message_naming_something_new_is_not_a_short_reply():
    msg = "what about Kestrel?"
    assert not cb.is_short_reply(msg, PLAN_HISTORY, cb.message_entities(msg))


def test_reach_back_high_for_sluice_last_week_in_a_new_conversation():
    msg = "what did we decide about Sluice last week"
    entities = cb.message_entities(msg)
    assert entities == ["Sluice"]
    assert cb.reach_back(msg, [], entities, None, get_clock()) >= 0.9
    # Inside a conversation already about Sluice that started now, the entity is
    # not new: lower, but the time expression and the phrase still count.
    inside = cb.reach_back(msg, PLAN_HISTORY, entities, None, get_clock())
    assert 0.5 <= inside < cb.reach_back(msg, [], entities, None, get_clock())
    # Nothing reaching back.
    assert cb.reach_back("ok thanks", PLAN_HISTORY, [], None, get_clock()) == 0.0
    # The L1 route teach counts.
    assert cb.reach_back("ok thanks", PLAN_HISTORY, [], "teach", get_clock()) == pytest.approx(
        settings.context_reach_teach_weight
    )


def test_time_expression_after_the_conversation_started_does_not_reach_back():
    started = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    # "today" starts after a conversation that began last week: not reaching back.
    assert cb.reach_back("what is on today", [], [], None, get_clock(), started) == 0.0
    assert cb.reach_back("what was on 2025-12-30", [], [], None, get_clock(), started) == pytest.approx(
        settings.context_reach_time_weight
    )


def test_split_clamps(monkeypatch):
    assert cb.memory_share(0.5, 0.5) == pytest.approx(0.40)
    # 0.40 - 0.30 = 0.10 is under the minimum.
    assert cb.memory_share(1.0, 0.0) == pytest.approx(settings.context_memory_share_min)
    monkeypatch.setattr(settings, "context_memory_share_base", 0.6)
    # 0.60 + 0.30 = 0.90 is over the maximum.
    assert cb.memory_share(0.0, 1.0) == pytest.approx(settings.context_memory_share_max)

    profile = TierProfile(context_budget_tokens=5000, history_floor_exchanges=1)
    out = cb.split(profile, "yes, do it", PLAN_HISTORY, clock=get_clock())
    floor = sum(estimate_tokens(m["content"]) for m in PLAN_HISTORY)
    assert out["history_floor_tokens"] == floor
    assert out["memory_budget"] + out["history_budget"] == 5000 - floor
    assert out["memory_budget"] == int((5000 - floor) * out["memory_share"])
    assert settings.context_memory_share_min <= out["memory_share"] <= settings.context_memory_share_max


# ----------------------------------------------------------------------------- history


def test_floor_never_violated_even_when_one_message_is_huge():
    profile = TierProfile(context_budget_tokens=500, history_floor_exchanges=2)
    history = _msgs(9, size=100) + [{"role": "assistant", "content": "HUGE " + "y" * 200_000}]
    plan = cb.plan_turn(profile, "and?", history, context_limit=None, l1_route=None, clock=get_clock())
    assert plan.kept >= 4 and len(plan.history) == plan.kept
    # The floor is the newest four messages, in order; the huge one is truncated.
    assert [m["content"][:3] for m in plan.history[-4:-1]] == ["m6 ", "m7 ", "m8 "]
    huge = plan.history[-1]["content"]
    assert huge.startswith("HUGE ") and "tokens of this message omitted" in huge
    assert estimate_tokens(huge) <= settings.context_message_max_tokens
    assert plan.truncated == 1
    # Nothing flowing in can push it under the floor either.
    plan.absorb_memory(10**6)
    assert plan.kept >= 4


def test_context_limit_is_only_a_ceiling_on_message_count():
    profile = TierProfile(context_budget_tokens=200000, history_floor_exchanges=3)
    history = _msgs(30, size=10)
    plan = cb.plan_turn(profile, "hi", history, context_limit=8, l1_route=None, clock=get_clock())
    assert plan.kept == 8 and plan.history == history[-8:]
    assert plan.overflow  # older messages exist that were not included
    unlimited = cb.plan_turn(profile, "hi", history, context_limit=None, l1_route=None, clock=get_clock())
    assert unlimited.kept == 30 and not unlimited.overflow


def test_unused_memory_budget_flows_to_history():
    profile = TierProfile(context_budget_tokens=2000, history_floor_exchanges=1)
    history = _msgs(40, size=400)
    plan = cb.plan_turn(profile, "hi", history, context_limit=None, l1_route=None, clock=get_clock())
    before_kept, before_budget, memory = plan.kept, plan.history_budget, plan.memory_budget
    assert memory > 0 and plan.overflow
    plan.absorb_memory(memory_tokens=0)
    assert plan.unused_memory == memory
    assert plan.history_budget == before_budget + memory
    assert plan.kept > before_kept
    assert plan.history == history[-plan.kept:]
    # Recall that used all its budget gives nothing back.
    full = cb.plan_turn(profile, "hi", history, context_limit=None, l1_route=None, clock=get_clock())
    full.absorb_memory(memory_tokens=full.memory_budget)
    assert full.kept == before_kept and full.unused_memory == 0


def test_summary_inserted_only_when_older_messages_do_not_fit():
    profile = TierProfile(context_budget_tokens=200000, history_floor_exchanges=1)
    fits = cb.plan_turn(profile, "hi", _msgs(6, 10), context_limit=None, l1_route=None, clock=get_clock())
    fits.use_summary("We agreed on Friday.")
    assert fits.summary_in_prompt is None and not fits.overflow

    small = TierProfile(context_budget_tokens=1500, history_floor_exchanges=1)
    over = cb.plan_turn(small, "hi", _msgs(40, 400), context_limit=None, l1_route=None, clock=get_clock())
    kept_without = over.kept
    over.use_summary("We agreed on Friday.")
    assert over.summary_in_prompt == "We agreed on Friday."
    assert over.kept <= kept_without  # the summary's tokens come out of the history budget
    record = over.trace_record()
    assert record["summary_inserted"] is True and record["summary_tokens"] > 0
    assert record["history_messages_left_out"] == 40 - over.kept
    for key in ("continuity", "reach_back", "memory_budget", "history_budget", "history_floor_tokens",
                "history_tokens", "memory_tokens", "dedup_dropped"):
        assert key in record
    assert all(not isinstance(v, str) for v in record.values())  # numbers only


def test_history_user_texts_are_the_original_included_user_messages():
    profile = TierProfile(context_budget_tokens=500, history_floor_exchanges=1)
    history = [{"role": "user", "content": "Q " + "z" * 20_000}, {"role": "assistant", "content": "A"}]
    plan = cb.plan_turn(profile, "hi", history, context_limit=None, l1_route=None, clock=get_clock())
    # The truncated copy goes to the prompt; dedup compares the original text.
    assert plan.history_user_texts() == [history[0]["content"]]


def test_conversation_key_owner_and_guest():
    assert cb.conversation_key("conversation:abc", "app") == "conv:conversation:abc"
    assert cb.conversation_key(None, "dm:42") == "venue:dm:42"
    assert cb.conversation_key(None, "guild:1/channel:2") == "venue:guild:1/channel:2"
    assert cb.conversation_key(None, "app") is None


# ----------------------------------------------------------------------------- P2-18 composes


class _FakeClient:
    def __init__(self):
        self.calls: list[dict] = []

    async def complete(self, *, messages, model, **kwargs):
        self.calls.append({"messages": messages})
        return "reply"

    async def stream_complete(self, *, messages, model, **kwargs):
        self.calls.append({"messages": messages})
        yield "reply"


FACTS = (
    "<memories>\n"
    '  <fact age="1d" provenance="user" confidence="0.90">Mai likes tea</fact>\n'
    '  <fact age="2d" provenance="user" confidence="0.80">Mai has a cat</fact>\n'
    "</memories>"
)


def _packet(memories: str = ""):
    packet = MagicMock()
    packet.block_text = MagicMock(side_effect=lambda kind: memories if kind == "memories" else "")
    return packet


def _ctx(history, summary=None, floor=None):
    return SynthesisContext(
        user_input="hi", user_id="mai", conversation_history=history, packet=_packet(FACTS),
        history_summary=summary, history_floor_messages=floor,
    )


async def test_prompt_budget_keeps_the_profile_floor_and_drops_summary_before_recall(monkeypatch):
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", True)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "prompt_budget_history_floor_messages", 2)
    monkeypatch.setattr(settings, "prompt_budget_total_tokens", 500)
    client = _FakeClient()
    layers = LLMLayers(client=client, router=MagicMock())
    history = _msgs(8, size=400)
    trace, token = turn_trace.start()
    try:
        await layers.l3_synthesis(_ctx(history, summary="We chose Friday.", floor=6))
        report = turn_trace.take_prompt_budget()
    finally:
        turn_trace.detach(token)
    system, *kept, _user = client.calls[-1]["messages"]
    assert kept == history[-6:]  # the P2-40 floor (6), not P2-18's own (2)
    assert report["dropped_history"] == 2
    assert report["dropped_summary"] == 1 and "<conversation_summary>" not in system["content"]
    assert report["dropped_recall"] == 2  # recall goes only after the summary


async def test_vram_safeguard_keeps_the_floor_on_the_legacy_path(monkeypatch):
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", False)
    monkeypatch.setattr(settings, "inference_context_length", 600)
    monkeypatch.setattr(settings, "inference_max_tokens", 100)
    client = _FakeClient()
    layers = LLMLayers(client=client, router=MagicMock())
    history = _msgs(8, size=2000)
    await layers.l3_synthesis(_ctx(history, floor=4), max_history_messages=2)
    assert client.calls[-1]["messages"][1:-1] == history[-4:]
    # The stream path does not cut a budgeted history to 10 messages either.
    long = _msgs(14, size=4)
    [c async for c in layers.stream_l3_synthesis(_ctx(long, floor=2))]
    assert client.calls[-1]["messages"][1:-1] == long
    # Not budgeted: today's behaviour (the VRAM limit may go below any floor).
    await layers.l3_synthesis(_ctx(history), max_history_messages=999)
    assert len(client.calls[-1]["messages"][1:-1]) < 4


async def test_summary_block_sits_right_before_the_verbatim_history(monkeypatch):
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", False)
    client = _FakeClient()
    layers = LLMLayers(client=client, router=MagicMock())
    history = _msgs(2, size=5)
    await layers.l3_synthesis(_ctx(history, summary="We chose Friday.", floor=2))
    system = client.calls[-1]["messages"][0]["content"]
    assert system.rstrip().endswith("We chose Friday.\n</conversation_summary>")
    assert client.calls[-1]["messages"][1:-1] == history
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", True)
    await layers.l3_synthesis(_ctx(history, summary="We chose Friday.", floor=2))
    system = client.calls[-1]["messages"][0]["content"]
    assert system.rstrip().endswith("</conversation_summary>")


# ----------------------------------------------------------------------------- pipeline


async def _drive(orch, history, *, conversation_id="c1", context_limit=None, stream=False):
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])
    events = []
    async for ev in orch._turn_pipeline(
        "yes, do it", "u1", history, stream=stream, context_limit=context_limit,
        conversation_id=conversation_id, session_id=None, context_mode="deep_work",
        requester_role="owner",
    ):
        events.append(ev)
    return events


def _l3_context(orch, stream: bool):
    if stream:
        return orch.llm_layers._stream_calls[-1][0]
    return orch.llm_layers.l3_synthesis.await_args.args[0]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("tiers", [False, True])
async def test_flag_off_history_and_recall_unchanged(turn_orchestrator, monkeypatch, stream, tiers):
    """Ablation: with AURA_CONTEXT_BUDGET_ENABLED off nothing of P2-40 runs."""
    monkeypatch.setattr(settings, "context_budget_enabled", False)
    monkeypatch.setattr(settings, "tier_profiles_enabled", tiers)
    monkeypatch.setattr(cb, "plan_turn", MagicMock(side_effect=AssertionError("planned")))
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="done")
    orch.llm_layers._stream_chunks_queue.append(["done"])
    history = _msgs(60, size=400)

    events = await _drive(orch, history, stream=stream)
    assert events[-1].text == "done"

    from aura.tiers import active_profile, recall_budget_tokens

    expected_history = trim_history(history, active_profile(), estimate_tokens) if tiers else history
    ctx = _l3_context(orch, stream)
    assert ctx.conversation_history == expected_history
    assert ctx.history_floor_messages is None and ctx.history_summary is None
    request = orch._fake_recall_engine.recall.await_args.args[0]
    assert request.history_user_texts == []
    assert request.token_budget == (recall_budget_tokens(active_profile()) if tiers else None)
    assert request.recent_turns == expected_history[-6:]
    # The post-response chain gets no plan.
    assert "context_plan" not in orch._post_response_chain.call_args.kwargs


@pytest.mark.parametrize("stream", [False, True])
async def test_flag_on_turn_uses_the_split(turn_orchestrator, monkeypatch, stream):
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    monkeypatch.setattr("aura.engines.memory.rolling_summary.load_text", AsyncMock(return_value="We chose Friday."))
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="done")
    orch.llm_layers._stream_chunks_queue.append(["done"])
    history = _msgs(60, size=400)

    await _drive(orch, history, stream=stream)

    from aura.tiers import active_profile

    profile = active_profile()
    ctx = _l3_context(orch, stream)
    floor = profile.history_floor_exchanges * 2
    assert ctx.history_floor_messages == floor
    assert len(ctx.conversation_history) >= floor
    assert ctx.conversation_history == history[-len(ctx.conversation_history):]
    assert ctx.history_summary == "We chose Friday."  # older messages did not fit
    request = orch._fake_recall_engine.recall.await_args.args[0]
    plan = orch._post_response_chain.call_args.kwargs["context_plan"]
    assert request.token_budget == plan.memory_budget
    assert request.history_user_texts and all(t in [m["content"] for m in history] for t in request.history_user_texts)
    # The empty fake packet used no tokens: all of the memory budget flowed to history.
    assert plan.unused_memory == plan.memory_budget
    split_events = [c for c in orch._publish_trace.call_args_list if c.args[:2] == ("CONTEXT", "budget_split")]
    assert len(split_events) == 1 and split_events[0].args[2]["summary_inserted"] is True


async def test_flag_on_short_conversation_gets_no_summary_read(turn_orchestrator, monkeypatch):
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    loader = AsyncMock(return_value="never")
    monkeypatch.setattr("aura.engines.memory.rolling_summary.load_text", loader)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="done")
    await _drive(orch, PLAN_HISTORY)
    ctx = _l3_context(orch, False)
    assert ctx.conversation_history == PLAN_HISTORY and ctx.history_summary is None
    loader.assert_not_awaited()
