"""P2-15a: turn trace collector (in memory) and the L3 prompt block counts."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.recall.assembly import estimate_tokens
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.models.emotion import EmotionState, EmotionVector
from aura.models.identity import IdentityContext

_NOON = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clock():
    set_clock(FakeClock(_NOON))
    yield
    set_clock(Clock())


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)


def test_flag_off_start_returns_none_and_helpers_are_no_ops(monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", False)
    trace, token = turn_trace.start(stream=False)
    assert trace is None and token is None
    assert turn_trace.current() is None
    assert turn_trace.begin("l1") is turn_trace.NULL_SPAN
    with turn_trace.span("x") as s:
        s.set(a=1)
    turn_trace.step("post.l2")
    turn_trace.note_prompt_blocks({"identity": 3})
    assert turn_trace.take_prompt_blocks() is None
    assert turn_trace.current_cost_usd() is None


def test_span_record_shape_and_no_text(on):
    trace, token = turn_trace.start(stream=True, venue="app", requester_role="owner")
    try:
        with turn_trace.span("l1", "llm", model="m1") as s:
            s.set(intent="CHAT", secret={"nested": "dropped"}, text="x" * 500)
        turn_trace.step("post.experience")
        turn_trace.step("post.l2", "llm", model="m2")
        open_span = turn_trace.begin("generation")  # never ended: closed as incomplete
        record = trace.finish("reply")
    finally:
        turn_trace.detach(token)
    assert open_span is not None
    assert record["turn_id"] == trace.turn_id
    assert record["started_at"] == _NOON
    assert record["outcome"] == "reply"
    assert record["stream"] is True and record["venue"] == "app"
    names = [s["name"] for s in record["spans"]]
    assert names == ["l1", "post.experience", "post.l2", "generation"]
    l1 = record["spans"][0]
    assert set(l1) == {
        "name", "kind", "parent", "start_ms", "duration_ms", "model", "tokens_in",
        "tokens_out", "tokens_estimated", "cost_usd", "attrs",
    }
    assert l1["model"] == "m1" and l1["kind"] == "llm" and l1["duration_ms"] >= 0
    assert l1["attrs"]["intent"] == "CHAT"
    assert "secret" not in l1["attrs"]  # non-scalars are dropped
    assert len(l1["attrs"]["text"]) == 80  # strings capped
    assert record["spans"][3]["attrs"] == {"incomplete": True}
    # Finished: later additions are ignored.
    assert trace.begin("late") is turn_trace.NULL_SPAN


def test_total_cost_spans_plus_consult_and_completeness(on):
    trace, token = turn_trace.start()
    try:
        turn_trace.begin("l3_round", "llm").end(cost_usd=0.002)
        turn_trace.begin("l3_round", "llm").end(cost_usd=0.003)
        trace.capture_consult([
            {"tier": "swift", "model": "s", "ok": True, "cost_usd": 0.001,
             "task": "never stored", "lens": "never stored", "refs": ["file:x"]},
        ])
        assert turn_trace.current_cost_usd() is not None
        assert trace.total_cost() == (0.006, True)
        turn_trace.begin("l1", "llm").end()  # a model call without a reported cost
        assert trace.total_cost() == (0.006, False)
        record = trace.finish()
    finally:
        turn_trace.detach(token)
    assert record["total_cost_usd"] == 0.006 and record["cost_complete"] is False
    assert record["consult"] == [{
        "tier": "swift", "model": "s", "ok": True, "latency_ms": None,
        "tokens_in": None, "tokens_out": None, "cost_usd": 0.001,
    }]


def test_llm_fields_real_usage_wins_over_estimates():
    real = turn_trace.llm_fields({"tokens_in": 10, "tokens_out": 4, "cost_usd": 0.5}, 99, 99)
    assert real == {"tokens_in": 10, "tokens_out": 4, "tokens_estimated": False, "cost_usd": 0.5}
    est = turn_trace.llm_fields(None, 7, 3)
    assert est == {"tokens_in": 7, "tokens_out": 3, "tokens_estimated": True, "cost_usd": None}
    assert turn_trace.llm_fields(None, 1, 1, cost=0.25)["cost_usd"] == 0.25


def test_max_spans_cap(on, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_max_spans", 10)
    trace, token = turn_trace.start()
    try:
        for _ in range(15):
            turn_trace.begin("tool", "tool").end()
        record = trace.finish()
    finally:
        turn_trace.detach(token)
    assert len(record["spans"]) == 10 and record["spans_dropped"] == 5


def test_take_prompt_splits_tool_results_from_user_message(on):
    trace, token = turn_trace.start()
    try:
        turn_trace.note_prompt_blocks({"identity": 50, "user_message": 99})
        blocks = turn_trace.take_prompt_blocks("hello", "hello\n\n[Tool Execution Results]\nR1")
    finally:
        turn_trace.detach(token)
    assert blocks["user_message"] == estimate_tokens("hello")
    assert blocks["tool_results"] == estimate_tokens("\n\n[Tool Execution Results]\nR1")
    assert trace.prompt_blocks == blocks


class _FakeClient:
    def __init__(self):
        self.messages = None

    async def complete(self, messages, model, **kwargs):
        self.messages = messages
        return "reply"


async def test_l3_prompt_blocks_sum_to_the_prompt_and_prompt_is_unchanged(on):
    client = _FakeClient()
    layers = LLMLayers(client=client, router=MagicMock())
    packet = MagicMock()
    packet.block_text = MagicMock(return_value="")
    ctx = SynthesisContext(
        user_input="what is the plan for today",
        conversation_history=[
            {"role": "user", "content": "earlier question"},
            {"role": "assistant", "content": "earlier answer"},
        ],
        emotional_state=EmotionState(
            timestamp=_NOON, vector=EmotionVector(), dominant=("joy", 0.5), description="Bright",
        ),
        identity_context=IdentityContext(narrative="I am Aura.", core_values={"care": 0.9}),
        packet=packet,
    )
    trace, token = turn_trace.start()
    try:
        await layers.l3_synthesis(ctx)
        blocks = turn_trace.take_prompt_blocks()
    finally:
        turn_trace.detach(token)
    system, *history, user = client.messages
    for name in ("identity", "emotion", "rules", "history", "user_message"):
        assert blocks[name] > 0, name
    assert blocks["user_message"] == estimate_tokens("what is the plan for today")
    assert blocks["history"] == sum(estimate_tokens(m["content"]) for m in history)
    # Per-block counts cover the whole system prompt (ceil per block may add a few).
    system_blocks = sum(v for k, v in blocks.items() if k not in ("history", "user_message"))
    assert estimate_tokens(system["content"]) <= system_blocks <= estimate_tokens(system["content"]) + 15
    # The marks never change the prompt text.
    built = layers._build_l3_system_prompt(ctx, "T", None)
    marked = layers._build_l3_system_prompt(ctx, "T", None, marks=[])
    assert built == marked
