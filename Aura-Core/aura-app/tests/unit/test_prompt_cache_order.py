"""P2-18: L3 prompt in cache order, provider cache hints, plan 7.1 budgets.

Fake LLM clients only; the OpenRouter client runs on ``httpx.MockTransport``
(no network). Settings change through ``monkeypatch.setattr``; the FakeClock
is restored with ``set_clock(Clock())``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from unittest.mock import MagicMock

import httpx
import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.engines.recall.assembly import estimate_tokens
from aura.llm import prompt_cache
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.llm.provider import OpenRouterClient
from aura.llm.router import LocalInferenceClient
from aura.llm.tool_calls import apply_cache_control, read_usage
from aura.models.emotion import EmotionState, EmotionVector
from aura.models.goal import Goal, GoalContext
from aura.models.identity import IdentityContext
from aura.orchestrator.coordinator import _end_round_span
from aura.tiers import TierProfile

_NOON = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_MODEL = "anthropic/claude-sonnet-4.5"

FACTS = (
    "<memories>\n"
    '  <fact age="1d" provenance="user" confidence="0.90">Mai likes tea</fact>\n'
    '  <fact age="2d" provenance="user" confidence="0.80">Mai lives in London</fact>\n'
    '  <fact age="3d" provenance="user" confidence="0.70">Mai has a cat</fact>\n'
    "</memories>"
)


@pytest.fixture(autouse=True)
def _clock():
    set_clock(FakeClock(_NOON))
    yield
    set_clock(Clock())


@pytest.fixture
def cache_on(monkeypatch):
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", True)


class _FakeClient:
    """Records every call; text path only."""

    def __init__(self):
        self.calls: list[dict] = []

    async def complete(self, *, messages, model, **kwargs):
        self.calls.append({"messages": messages, "model": model, "kwargs": kwargs})
        return "reply"

    async def stream_complete(self, *, messages, model, **kwargs):
        self.calls.append({"messages": messages, "model": model, "kwargs": kwargs})
        yield "reply"


def _packet(memories: str = ""):
    packet = MagicMock()
    packet.block_text = MagicMock(side_effect=lambda kind: memories if kind == "memories" else "")
    return packet


def _goal() -> Goal:
    return Goal(
        goal_id="goal:1", name="Learn Rust", description="Get fluent in Rust",
        goal_type="user_requested", origin="user", created=_NOON, updated=_NOON,
    )


def _ctx(user_input="hi", emotion="Bright", memories="", history=None, notes=None, stubs=None):
    return SynthesisContext(
        user_input=user_input,
        user_id="mai",
        conversation_history=history or [],
        emotional_state=EmotionState(
            timestamp=_NOON, vector=EmotionVector(), dominant=("joy", 0.5), description=emotion,
        ),
        identity_context=IdentityContext(
            narrative="I am Aura.", core_values={"care": 0.9, "honesty": 0.8},
            capabilities=["web_search"],
        ),
        goal_context=GoalContext(active_goals=[_goal()]),
        packet=_packet(memories),
        prompt_notes=notes or [],
        tool_stubs=stubs,
    )


def _layers(client) -> LLMLayers:
    return LLMLayers(client=client, router=MagicMock())


# ----------------------------------------------------------------------------- ablation


async def test_flag_off_prompt_and_call_are_todays_byte_for_byte(monkeypatch):
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", False)
    client = _FakeClient()
    layers = _layers(client)
    history = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "answer"}]
    ctx = _ctx(memories=FACTS, history=history, notes=["a note"])

    await layers.l3_synthesis(ctx)
    chunks = [c async for c in layers.stream_l3_synthesis(ctx)]
    assert chunks == ["reply"]

    for call in client.calls:
        system = call["messages"][0]["content"]
        time_str = re.search(r"<time>(.*?)</time>", system).group(1)
        # The legacy builder with the same time gives the very same bytes.
        assert system == layers._build_l3_system_prompt(ctx, time_str, FACTS)
        assert call["messages"][1:] == [*history, {"role": "user", "content": "hi"}]
        assert "<current_time>" not in system
        # No new request fields when off.
        assert "usage" not in call["kwargs"] and "cache_prefix_chars" not in call["kwargs"]
    # The public debug builder is today's too.
    public = layers.build_l3_system_prompt(ctx, relevant_memories=FACTS)
    assert public.startswith("<system_protocol>") and "<time>" in public


# ----------------------------------------------------------------------------- order


def test_cache_order_puts_stable_blocks_first_without_changing_wording(cache_on):
    layers = _layers(_FakeClient())
    ctx = _ctx(memories=FACTS, notes=["a note"], stubs=["deploy: deploy a repo"])
    legacy = layers._build_l3_system_prompt(ctx, "T0", FACTS)
    ordered, stable = layers._cache_ordered_prompt(ctx, "T1", FACTS)

    prefix = ordered[:stable]
    for part in ("<system_protocol>", "<identity>", "<AGENT_ACTION_RULE>", "<response_guidelines>"):
        assert part in prefix
    for part in ("<current_time>", "<active_goals>", "<emotional_state>", "<memories>", "<notes>",
                 "<tool_stubs>", "<time>"):
        assert part not in prefix
    pos = [ordered.index(p) for p in (
        "<system_protocol>", "<identity>", "<AGENT_ACTION_RULE>", "<active_goals>",
        "<current_time>T1</current_time>", "<emotional_state>", "<memories>", "<notes>", "<tool_stubs>",
    )]
    assert pos == sorted(pos)
    # D10: identity and values render exactly as before.
    identity = re.search(r"<identity>.*?</identity>\n", legacy, re.S).group(0)
    assert identity in prefix
    # Same sections, only moved: the legacy prompt minus its time line has the same characters.
    assert sorted(legacy.replace("  <time>T0</time>\n", "")) == sorted(
        ordered.replace("<current_time>T1</current_time>\n", "")
    )


async def test_stable_prefix_is_byte_identical_across_turns_and_gets_cache_control(
    cache_on, monkeypatch,
):
    monkeypatch.setattr(settings, "model_stack_index", 0)
    monkeypatch.setattr(settings, "l3_model", _MODEL)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    bodies: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "reply"}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 5,
                      "prompt_tokens_details": {"cached_tokens": 640}},
        })

    client = OpenRouterClient(api_key="test-key", base_url="http://test.local")
    await client.client.aclose()
    client.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    layers = _layers(client)

    turn1 = _ctx(user_input="hi", emotion="Bright", memories=FACTS,
                 history=[{"role": "user", "content": "one"}])
    turn2 = _ctx(user_input="and now?", emotion="Tired", memories="", notes=["new note"],
                 history=[{"role": "user", "content": "one"}, {"role": "assistant", "content": "two"}])
    budgets = []
    replies = []
    for ctx in (turn1, turn2):
        trace, token = turn_trace.start()
        try:
            replies.append(await layers.l3_synthesis(ctx))
            budgets.append(turn_trace.take_prompt_budget())
        finally:
            turn_trace.detach(token)
        get_clock().advance(7 * 60)
    await client.close()

    firsts = []
    for body in bodies:
        parts = body["messages"][0]["content"]
        assert isinstance(parts, list) and len(parts) == 2
        assert parts[0]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in parts[1]
        assert "<current_time>" in parts[1]["text"]
        assert body["usage"] == {"include": True}
        firsts.append(parts[0]["text"])
    assert firsts[0] == firsts[1]  # byte-identical stable prefix
    assert bodies[0]["messages"][0]["content"][1]["text"] != bodies[1]["messages"][0]["content"][1]["text"]
    assert budgets[0]["stable_prefix_hash"] == budgets[1]["stable_prefix_hash"]
    assert budgets[0]["stable_prefix_tokens"] == estimate_tokens(firsts[0])
    # The usage (cached tokens) reaches the caller.
    assert replies[0] == "reply" and replies[0].usage["tokens_cached"] == 640


async def test_non_anthropic_and_local_targets_get_no_cache_control(cache_on, monkeypatch):
    # Fake (non-OpenRouter) client: nothing extra is sent.
    fake = _FakeClient()
    await _layers(fake).l3_synthesis(_ctx())
    assert "cache_prefix_chars" not in fake.calls[0]["kwargs"]
    assert "usage" not in fake.calls[0]["kwargs"]
    assert isinstance(fake.calls[0]["messages"][0]["content"], str)
    # OpenRouter with an OpenAI model: usage only (automatic caching), no hint.
    layers = _layers(OpenRouterClient(api_key="k", base_url="http://test.local"))
    assert layers._cache_kwargs("openai/gpt-5", 100) == {"usage": {"include": True}}
    assert layers._cache_kwargs(_MODEL, 100) == {"usage": {"include": True}, "cache_prefix_chars": 100}
    await layers.client.close()
    msgs = [{"role": "system", "content": "abcdef"}, {"role": "user", "content": "x"}]
    assert apply_cache_control(msgs, "openai/gpt-5", 3) is msgs
    assert apply_cache_control(msgs, _MODEL, None) is msgs
    # A local endpoint never receives the cloud-only fields.
    sent: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    local = LocalInferenceClient()
    local._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await local.complete(msgs, "llama", usage={"include": True}, cache_prefix_chars=3,
                         reasoning={"effort": "none"})
    await local._client.aclose()
    assert not {"usage", "cache_prefix_chars", "reasoning"} & set(sent[0])
    assert sent[0]["messages"] == msgs


# ----------------------------------------------------------------------------- budgets


def _long(n: int, i: int) -> dict:
    return {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i} " + "x" * n}


async def _run_budgeted(layers, ctx):
    trace, token = turn_trace.start()
    try:
        await layers.l3_synthesis(ctx, max_history_messages=999)
        return turn_trace.take_prompt_budget()
    finally:
        turn_trace.detach(token)


async def test_budget_drops_oldest_history_first(cache_on, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    client = _FakeClient()
    layers = _layers(client)
    history = [_long(400, i) for i in range(8)]
    ctx = _ctx(memories=FACTS, history=history, stubs=["a: one", "b: two"])
    base = estimate_tokens(layers._cache_ordered_prompt(ctx, layers._clock_time_str(), FACTS)[0])
    per_msg = estimate_tokens(history[0]["content"])
    # Room for the prompt, the user message and three history messages.
    monkeypatch.setattr(settings, "prompt_budget_total_tokens", base + 1 + 3 * per_msg + 5)
    report = await _run_budgeted(layers, ctx)
    messages = client.calls[-1]["messages"]
    assert report["dropped_history"] == 5 and report["dropped_recall"] == 0
    assert report["dropped_stubs"] == 0 and report["over_budget"] is False
    assert messages[1:-1] == history[-3:]  # the newest kept, oldest dropped
    assert "Mai has a cat" in messages[0]["content"]


async def test_budget_order_history_then_recall_then_stubs(cache_on, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    monkeypatch.setattr(settings, "prompt_budget_history_floor_messages", 2)
    monkeypatch.setattr(settings, "prompt_budget_total_tokens", 500)
    monkeypatch.setattr("aura.tiers.active_profile", lambda: TierProfile(stub_tools_max=2))
    client = _FakeClient()
    layers = _layers(client)
    history = [_long(400, i) for i in range(6)]
    stubs = [f"tool{i}: does thing {i}" for i in range(5)]
    report = await _run_budgeted(layers, _ctx(memories=FACTS, history=history, stubs=stubs))
    system, *kept, _user = client.calls[-1]["messages"]
    system = system["content"]
    assert report["dropped_history"] == 4 and kept == history[-2:]  # down to the floor
    assert report["dropped_recall"] == 3 and "<memories>" not in system
    assert report["dropped_stubs"] == 3
    assert "tool0: does thing 0" in system and "tool1: does thing 1" in system
    assert "tool2" not in system  # stubs beyond the profile limit, lowest ranked first
    assert report["over_budget"] is True  # the stable prefix alone exceeds 500


async def test_recall_items_go_lowest_ranked_first(cache_on, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    client = _FakeClient()
    layers = _layers(client)
    ctx = _ctx(memories=FACTS)
    full = estimate_tokens(layers._cache_ordered_prompt(ctx, layers._clock_time_str(), FACTS)[0])
    # One fact line over budget: exactly the last (lowest-ranked) fact goes.
    monkeypatch.setattr(settings, "prompt_budget_total_tokens", full + estimate_tokens("hi") - 3)
    report = await _run_budgeted(layers, ctx)
    system = client.calls[-1]["messages"][0]["content"]
    assert report["dropped_history"] == 0 and report["dropped_recall"] == 1
    assert "Mai likes tea" in system and "Mai lives in London" in system
    assert "Mai has a cat" not in system


def test_split_items_keeps_nested_lines_with_their_item():
    block = (
        "<relevant_memories>\n"
        "  <thought_cluster timestamp='t' importance='0.50'>\n"
        "    <core_memory>first</core_memory>\n"
        "  </thought_cluster>\n"
        "  <memory timestamp='t' importance='0.40'>second</memory>\n"
        "</relevant_memories>\n"
    )
    head, items, tail = prompt_cache.split_items(block)
    assert len(items) == 2 and "first" in items[0] and "</thought_cluster>" in items[0]
    once, ok = prompt_cache.drop_last_item(block)
    assert ok and "second" not in once and "first" in once and once.endswith("</relevant_memories>\n")
    twice, _ = prompt_cache.drop_last_item(once)
    assert twice == ""
    assert prompt_cache.stubs_over_limit(["a", "b", "c"], 1) == 2
    assert prompt_cache.stubs_over_limit(["a"], None) == 0


# ----------------------------------------------------------------------------- cached tokens


def test_cached_tokens_parsed_when_present():
    usage = read_usage({"usage": {
        "prompt_tokens": 100, "completion_tokens": 3, "cost": 0.01,
        "prompt_tokens_details": {"cached_tokens": 80, "cache_write_tokens": 12},
    }})
    assert usage["tokens_cached"] == 80 and usage["tokens_cache_write"] == 12
    anthropic_style = read_usage({"usage": {"prompt_tokens": 9, "cache_read_input_tokens": 7}})
    assert anthropic_style["tokens_cached"] == 7
    # Absent: the keys are absent (old consumers see the same dict).
    assert read_usage({"usage": {"prompt_tokens": 9}}) == {
        "tokens_in": 9, "tokens_out": None, "cost_usd": None,
    }
    fields = turn_trace.llm_fields(usage, 1, 1)
    assert fields["tokens_cached"] == 80
    assert "tokens_cached" not in turn_trace.llm_fields({"tokens_in": 1, "tokens_out": 1}, 1, 1)


async def test_stream_usage_reaches_the_round_span_and_the_record(monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    lines = [
        'data: {"choices":[{"delta":{"content":"hel"}}]}',
        'data: {"choices":[{"delta":{"content":"lo"}}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":50,"completion_tokens":2,'
        '"prompt_tokens_details":{"cached_tokens":30}}}',
        "data: [DONE]",
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=("\n".join(lines) + "\n").encode())

    client = OpenRouterClient(api_key="test-key", base_url="http://test.local")
    await client.client.aclose()
    client.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    trace, token = turn_trace.start()
    try:
        span = turn_trace.begin("l3_round", "llm")
        text = "".join([c async for c in client.stream_complete(
            [{"role": "user", "content": "hi"}], _MODEL, usage={"include": True},
        )])
        turn_trace.note_prompt_budget({"dropped_history": 1, "over_budget": False})
        _end_round_span(span, "hi", "hi", text)
        record = trace.finish("reply")
    finally:
        turn_trace.detach(token)
        await client.close()
    assert text == "hello"
    round_span = record["spans"][0]
    assert round_span["tokens_in"] == 50 and round_span["tokens_estimated"] is False
    assert round_span["attrs"]["tokens_cached"] == 30
    assert round_span["attrs"]["dropped_history"] == 1
    assert record["tokens_cached"] == 30
    assert record["prompt_budget"] == {"dropped_history": 1, "over_budget": False}
