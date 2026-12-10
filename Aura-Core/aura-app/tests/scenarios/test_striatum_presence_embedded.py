"""P2-25: Striatum presence through the real turn pipeline, store and schema.

Drives ``Orchestrator._turn_pipeline`` (the ``turn_orchestrator`` fixture: fake
engines and LLMs, real tool registry records, tool presence on) with an embedded
SurrealDB carrying the app schema:

- shadow offers exactly what off offers, makes no model or embedding call, and
  computes Striatum's presence only after the reply; both selectors are logged;
- on mode ranks with Striatum through build_presence (always_full, find_capability,
  the pool) and never offers a tool the requester cannot use;
- on mode falls back to select_tools below striatum_on_min_updates;
- the metrics command reads the stored traces.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.striatum import decide, learn, metrics
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.features import TurnContext, descriptor_for_tool, featurize
from aura.engines.striatum.model import StriatumModel
from aura.executor.tool_registry import ToolHealth, ToolRecord, get_tool_registry, reset_tool_registry
from aura.llm.tool_calls import ModelTurn
from aura.orchestrator.coordinator import Orchestrator
from tests.scenarios.runner import EmbeddedSurrealDB

_NOON = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
WEATHER = "what is the weather in paris today"
POEM = "write me a short poem about the sea"
TOOLS = ("weather_lookup", "write_poem", "read_file", "web_search", "send_email", "find_capability")


def _rec(name: str) -> ToolRecord:
    return ToolRecord(
        name=name, description=f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"),
    )


def _trained(updates: int) -> StriatumModel:
    """weather_lookup and send_email are used on weather messages, write_poem on poems."""
    model = StriatumModel(seed=1)
    names = [n for n in TOOLS if n != "find_capability"]
    for n in names:
        model.ensure_channel(n, descriptor_for_tool(get_tool_registry().get(n)), _NOON)
    xw = featurize(TurnContext(message=WEATHER, requester_role="owner", now=_NOON)).values
    xp = featurize(TurnContext(message=POEM, requester_role="owner", now=_NOON)).values
    plan = []
    for i in range(updates):
        x, used = (xw, {"weather_lookup", "send_email"}) if i % 2 == 0 else (xp, {"write_poem"})
        name = names[(i // 2) % len(names)]
        plan.append((name, x, 1.0 if name in used else 0.0, 1.0))
    model.update_batch(plan, now=_NOON)
    model.compile()
    assert model.total_updates == updates
    return model


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOON))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "layer_l2_enabled", False)
    monkeypatch.setattr(settings, "layer_l4_enabled", False)
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    monkeypatch.setattr(settings, "tool_always_full", ["read_file"])
    monkeypatch.setattr(settings, "striatum_sample", False)
    monkeypatch.setattr(settings, "striatum_value_tokens", 60.0)
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    monkeypatch.setattr(striatum_store, "_model", None)
    monkeypatch.setattr(striatum_store, "_store", None)

    def _no_model_client(*a, **k):
        raise AssertionError("Striatum must not call an embedding client")

    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", _no_model_client)
    monkeypatch.setattr("aura.executor.tool_registry.get_embeddings_client", _no_model_client)
    learn.reset()
    reset_tool_registry()
    for name in TOOLS:
        get_tool_registry().register(_rec(name))
    yield d
    learn.reset()
    reset_tool_registry()
    set_clock(Clock())
    await d.close()


def _script(orch, message_tool: str = "weather_lookup") -> None:
    """select_tools ranks web_search, write_poem; L3 calls ``message_tool`` once, then answers."""
    orch._post_response_chain = Orchestrator._post_response_chain.__get__(orch)
    reg = get_tool_registry()
    orch._fake_tool_registry.all = MagicMock(side_effect=lambda: reg.all())
    orch._fake_tool_registry.select_tools = AsyncMock(return_value=[reg.get("web_search"), reg.get("write_poem")])
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(side_effect=[
        ModelTurn("", [{"tool": message_tool, "arguments": {"city": "paris"}}]),
        ModelTurn("final answer", []),
    ])
    orch.tool_executor.execute_and_feedback = AsyncMock(return_value=f"✅ Tool {message_tool} succeeded\nR1")
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])


async def _turn(orch, message: str = WEATHER) -> list:
    get_clock().advance(60)  # distinct started_at, so rows sort in turn order
    events = []
    async for ev in orch._turn_pipeline(
        message, "u1", None, stream=False, context_limit=None,
        conversation_id="c1", session_id=None, context_mode="deep_work", requester_role="owner",
    ):
        events.append(ev)
    return events


async def _settle(db, rows: int) -> list[dict]:
    for _ in range(400):
        await asyncio.sleep(0.005)
        if turn_trace._WRITES:
            await asyncio.gather(*list(turn_trace._WRITES))
        found = extract_rows(await db.query("SELECT * FROM turn_trace ORDER BY started_at"))
        if len(found) >= rows:
            return found
    raise AssertionError("post-response chain did not finish")


def _offers(orch) -> list[tuple[list[str], list[str] | None]]:
    """Per L3 round: full tool names and stub lines the model was given."""
    out = []
    for call in orch.llm_layers.l3_synthesis.call_args_list:
        tools = call.kwargs.get("tools")
        out.append(([t.name for t in tools] if tools else [], call.args[0].tool_stubs))
    return out


def _span(turn: dict, name: str) -> dict:
    return next(s for s in turn["spans"] if s["name"] == name)


# ---------------------------------------------------------------------------- shadow


async def test_shadow_offers_what_off_offers_and_logs_both(turn_orchestrator, db, monkeypatch):
    orch = turn_orchestrator
    monkeypatch.setattr(settings, "striatum_mode", "off")
    _script(orch)
    off_events = await _turn(orch)
    off_offers = _offers(orch)
    off_select = orch._fake_tool_registry.select_tools.call_args_list
    off_l1 = orch.llm_layers.l1_classify_intent.call_count
    await _settle(db, 1)

    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    _script(orch)
    shadow_events = await _turn(orch)
    rows = await _settle(db, 2)

    # Shadow changes nothing the model sees and makes no extra model call.
    assert [(e.kind, e.text) for e in off_events] == [(e.kind, e.text) for e in shadow_events]
    assert _offers(orch) == off_offers
    assert off_offers[0][0][:2] == ["read_file", "web_search"] and "find_capability" in off_offers[0][0]
    assert orch._fake_tool_registry.select_tools.call_args_list == off_select
    assert orch.llm_layers.l3_synthesis.call_count == 2
    assert orch.llm_layers.l1_classify_intent.call_count == off_l1

    pres = (await turn_trace.get_turn(rows[1]["turn_id"]))["striatum"]["presence"]
    assert pres["source"] == "select_tools" and pres.get("fallback") is None  # None is not stored
    assert pres["selector"]["full"] == ["read_file", "web_search", "write_poem"][: len(pres["selector"]["full"])]
    assert set(pres["selector"]["full"] + pres["selector"]["stub"]) <= {"read_file", "web_search", "write_poem"}
    assert "find_capability" not in pres["selector"]["full"] + pres["striatum"]["full"]
    # Striatum's own presence (through build_presence): always_full read_file is full.
    assert "read_file" in pres["striatum"]["full"]
    assert set(pres["striatum"]["full"] + pres["striatum"]["stub"]) <= set(TOOLS)
    assert pres["called"] == ["weather_lookup"]
    assert set(pres["tokens"]) >= {"weather_lookup", "read_file", "web_search"}
    assert all(f > s > 0 for f, s in pres["tokens"].values())
    assert pres["decide_ms"] >= 0 and pres["scores"]


async def test_shadow_scoring_runs_after_the_reply(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    reply_task = asyncio.current_task()
    tasks: list = []
    real = decide.decide

    def spy(*args, **kwargs):
        tasks.append(asyncio.current_task())
        return real(*args, **kwargs)

    monkeypatch.setattr(decide, "decide", spy)
    orch = turn_orchestrator
    _script(orch)
    events = await _turn(orch)
    assert events[-1].text == "final answer"
    await _settle(db, 1)
    assert len(tasks) == 1 and tasks[0] is not reply_task


# ---------------------------------------------------------------------------- on mode


async def test_on_mode_uses_striatum_and_never_offers_unusable_tools(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "on")
    model = _trained(120)
    monkeypatch.setattr(striatum_store, "_model", model)
    # send_email is learned for weather turns but offline: not in the pool, never offered.
    get_tool_registry().set_health("send_email", "offline", "down")
    orch = turn_orchestrator
    _script(orch)
    await _turn(orch)
    rows = await _settle(db, 1)

    orch._fake_tool_registry.select_tools.assert_not_called()
    full, stubs = _offers(orch)[0]
    assert full[0] == "read_file"                         # always_full
    assert "weather_lookup" in full and "find_capability" in full
    assert "send_email" not in full and not any(s.startswith("send_email") for s in stubs or [])
    turn = await turn_trace.get_turn(rows[0]["turn_id"])
    pres = turn["striatum"]["presence"]
    assert pres["source"] == "striatum" and "selector" not in pres
    assert "weather_lookup" in pres["striatum"]["full"]
    assert {lb["tool"]: lb["outcome"] for lb in turn["striatum"]["labels"]}["weather_lookup"] == "success"
    assert _span(turn, "tool_selection")["attrs"]["striatum"] == "striatum"


async def test_on_mode_falls_back_to_select_tools_below_min_updates(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "on")
    monkeypatch.setattr(striatum_store, "_model", _trained(49))
    orch = turn_orchestrator
    _script(orch)
    await _turn(orch)
    rows = await _settle(db, 1)

    orch._fake_tool_registry.select_tools.assert_called_once()
    full, _ = _offers(orch)[0]
    assert full[:2] == ["read_file", "web_search"] and "weather_lookup" not in full
    turn = await turn_trace.get_turn(rows[0]["turn_id"])
    pres = turn["striatum"]["presence"]
    assert (pres["source"], pres["fallback"]) == ("select_tools", "warming_up")
    assert "striatum" in pres                             # still compared, as in shadow
    attrs = _span(turn, "tool_selection")["attrs"]
    assert (attrs["striatum"], attrs["striatum_fallback"]) == ("select_tools", "warming_up")

    # The threshold is config: at 49 required updates the same model decides.
    monkeypatch.setattr(settings, "striatum_on_min_updates", 49)
    monkeypatch.setattr(striatum_store, "_model", _trained(49))
    _script(orch)
    await _turn(orch)
    rows = await _settle(db, 2)
    orch._fake_tool_registry.select_tools.assert_not_called()
    pres = (await turn_trace.get_turn(rows[1]["turn_id"]))["striatum"]["presence"]
    assert pres["source"] == "striatum"


# ---------------------------------------------------------------------------- metrics


async def test_metrics_command_reads_stored_traces(turn_orchestrator, db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    orch = turn_orchestrator
    _script(orch)
    await _turn(orch)
    _script(orch, message_tool="write_poem")
    await _turn(orch, POEM)
    await _settle(db, 2)

    rows = await metrics.load_rows(db)
    assert len(rows) == 2
    [day] = metrics.aggregate(rows)
    assert day.day == "2026-12-01" and day.turns == 2
    sel = day.sides["selector"]
    # weather_lookup was absent for select_tools (a miss); write_poem was offered (a hit).
    assert (sel.called, sel.hits, sel.misses) == (2, 1, 1)
    assert day.sides["striatum"].turns == 2 and sel.tokens_per_turn > 0
    target = tmp_path / "striatum.md"
    await metrics.write_daily(db, path=target)
    text = target.read_text(encoding="utf-8")
    assert "| 2026-12-01 | 2 | 2 | 50.0% |" in text
