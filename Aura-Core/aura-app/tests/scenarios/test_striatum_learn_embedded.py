"""P2-24: Striatum learning through the real turn pipeline, the real store and schema.

Drives ``Orchestrator._turn_pipeline`` (the ``turn_orchestrator`` fixture: fake
engines and LLMs) with an embedded SurrealDB carrying the app schema. Labels and
updates appear on owner turns, never on guest turns, never on the reply path;
with striatum_mode off nothing runs and the turn is unchanged.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.striatum import learn
from aura.engines.striatum import store as striatum_store
from aura.executor.tool_registry import ToolHealth, ToolRecord, get_tool_registry, reset_tool_registry
from aura.llm.tool_calls import ModelTurn
from aura.orchestrator.coordinator import Orchestrator
from tests.scenarios.runner import EmbeddedSurrealDB

_NOON = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
_SECRET = "my bank pin is 4242, search it"


def _rec(name: str) -> ToolRecord:
    return ToolRecord(
        name=name, description=f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"),
    )


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOON))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "layer_l2_enabled", False)
    monkeypatch.setattr(settings, "layer_l4_enabled", False)
    monkeypatch.setattr(striatum_store, "_model", None)
    monkeypatch.setattr(striatum_store, "_store", None)
    learn.reset()
    reset_tool_registry()
    for name in ("web_search", "read_file"):
        get_tool_registry().register(_rec(name))
    yield d
    learn.reset()
    reset_tool_registry()
    set_clock(Clock())
    await d.close()


def _script(orch, *, fail: bool = False) -> None:
    """Offer web_search and read_file; L3 calls web_search once, then answers.

    The fixture mocks the post-response chain; the real one runs here (its model
    steps L2 and L4 are switched off by the ``db`` fixture).
    """
    orch._post_response_chain = Orchestrator._post_response_chain.__get__(orch)
    orch._fake_tool_registry.select_tools = AsyncMock(
        return_value=[get_tool_registry().get("web_search"), get_tool_registry().get("read_file")]
    )
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(side_effect=[
        ModelTurn("", [{"tool": "web_search", "arguments": {"query": _SECRET}}]),
        ModelTurn("final answer", []),
    ])
    text = "❌ Tool web_search failed: down" if fail else "✅ Tool web_search succeeded\nR1"
    orch.tool_executor.execute_and_feedback = AsyncMock(return_value=text)
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])


async def _turn(orch, role: str = "owner") -> list:
    events = []
    async for ev in orch._turn_pipeline(
        _SECRET, "u1", None, stream=False, context_limit=None,
        conversation_id="c1", session_id=None, context_mode="deep_work", requester_role=role,
    ):
        events.append(ev)
    return events


async def _settle(db, rows: int) -> list[dict]:
    """Wait for the post-response chain to finish and the trace row to be written."""
    for _ in range(400):
        await asyncio.sleep(0.005)
        if turn_trace._WRITES:
            await asyncio.gather(*list(turn_trace._WRITES))
        found = extract_rows(await db.query("SELECT * FROM turn_trace ORDER BY started_at"))
        if len(found) >= rows:
            return found
    raise AssertionError("post-response chain did not finish")


async def _channels(db) -> list[str]:
    return sorted(r["channel"] for r in extract_rows(await db.query("SELECT channel FROM striatum_channel")))


async def test_owner_turn_learns_and_records_labels(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    orch = turn_orchestrator
    _script(orch)

    events = await _turn(orch)
    assert events[-1].text == "final answer"
    rows = await _settle(db, 1)

    turn = await turn_trace.get_turn(rows[0]["turn_id"])
    st = turn["striatum"]
    assert st["mode"] == "shadow" and st["updates"] == 2
    assert {lb["tool"]: lb["outcome"] for lb in st["labels"]} == {"web_search": "success", "read_file": "unused"}
    assert {lb["tool"]: lb["label"] for lb in st["labels"]} == {"web_search": 1.0, "read_file": 0.1}
    assert st["features"]["count"] > 0 and st["features"]["top"]
    assert "post.striatum" in [s["name"] for s in turn["spans"]]
    # Text features stay hashed; never the message in the stored row.
    assert "4242" not in repr(rows[0]) and "bank" not in repr(rows[0])

    # Saved in the real tables, and a reload sees the updates.
    assert await _channels(db) == ["read_file", "web_search"]
    reloaded = await striatum_store.StriatumStore(db).load()
    assert reloaded.total_updates == 2
    assert reloaded.channels["web_search"].n_updates == 1


async def test_failed_call_is_labelled_failed(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "on")
    orch = turn_orchestrator
    _script(orch, fail=True)
    await _turn(orch)
    rows = await _settle(db, 1)
    labels = {lb["tool"]: lb for lb in (await turn_trace.get_turn(rows[0]["turn_id"]))["striatum"]["labels"]}
    assert (labels["web_search"]["outcome"], labels["web_search"]["label"]) == ("failed", 0.3)


async def test_update_never_runs_on_the_reply_path(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    await striatum_store.load_on_boot(db)
    model, store = striatum_store.get_model(), striatum_store.get_store()
    gate = asyncio.Event()
    real = store.update_and_save

    async def gated(*args, **kwargs):
        await gate.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(store, "update_and_save", gated)
    orch = turn_orchestrator
    _script(orch)

    events = await _turn(orch)
    # The reply is complete while the update is still held back.
    assert events[-1].kind == "done" and events[-1].text == "final answer"
    for _ in range(20):
        await asyncio.sleep(0)
    assert model.total_updates == 0
    assert await _channels(db) == []

    gate.set()
    await _settle(db, 1)
    assert model.total_updates == 2
    assert await _channels(db) == ["read_file", "web_search"]


async def test_guest_turn_never_learns(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    orch = turn_orchestrator
    _script(orch)
    await _turn(orch, role="guest")
    rows = await _settle(db, 1)
    assert rows[0].get("striatum") is None
    assert await _channels(db) == []
    assert learn._recent == {}
    model = striatum_store.get_model()
    assert model is None or model.total_updates == 0


async def test_mode_off_nothing_runs_and_turn_unchanged(turn_orchestrator, db, monkeypatch):
    orch = turn_orchestrator
    monkeypatch.setattr(settings, "striatum_mode", "off")  # P2-25: the default is shadow
    _script(orch)
    off = await _turn(orch)
    off_calls = [(c.args, c.kwargs) for c in orch.llm_layers.l3_synthesis.call_args_list]
    off_exec = orch.tool_executor.execute_and_feedback.call_args_list
    rows = await _settle(db, 1)
    assert rows[0].get("striatum") is None
    assert striatum_store.get_model() is None
    assert await _channels(db) == []
    assert extract_rows(await db.query("SELECT * FROM striatum_meta")) == []
    assert learn._recent == {}

    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    _script(orch)
    on = await _turn(orch)
    await _settle(db, 2)
    on_calls = [(c.args, c.kwargs) for c in orch.llm_layers.l3_synthesis.call_args_list]
    assert [(e.kind, e.text, e.meta) for e in off] == [(e.kind, e.text, e.meta) for e in on]
    assert [c[1] for c in off_calls] == [c[1] for c in on_calls]
    assert [a[0].offered_tools for a, _ in off_calls] == [a[0].offered_tools for a, _ in on_calls]
    assert off_exec == orch.tool_executor.execute_and_feedback.call_args_list
    assert await _channels(db) == ["read_file", "web_search"]
