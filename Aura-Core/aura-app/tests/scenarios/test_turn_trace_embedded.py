"""P2-15a: turn trace through the real turn pipeline, stored in the real schema, read by the API.

Drives ``Orchestrator._turn_pipeline`` (the ``turn_orchestrator`` fixture: fake
engines and LLMs) with an embedded SurrealDB carrying the app schema.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from aura import turn_trace
from aura.api.routes import inspector as inspector_routes
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.executor.tool_executor import ToolExecutor
from aura.llm.tool_calls import ModelTurn
from tests.scenarios.runner import EmbeddedSurrealDB

_NOON = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_SECRET = "my bank pin is 4242"


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOON))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    yield d
    set_clock(Clock())
    await d.close()


async def _run_turn(orch, text: str = _SECRET, stream: bool = False) -> list:
    events = []
    async for ev in orch._turn_pipeline(
        text, "u1", [{"role": "user", "content": "hi"}], stream=stream, context_limit=None,
        conversation_id="c1", session_id=None, context_mode="deep_work", requester_role="owner",
    ):
        events.append(ev)
    for _ in range(5):
        await asyncio.sleep(0)
    if turn_trace._WRITES:
        await asyncio.gather(*list(turn_trace._WRITES))
    return events


async def _rows(db) -> list[dict]:
    return extract_rows(await db.query("SELECT * FROM turn_trace ORDER BY started_at DESC"))


def _real_executor(orch, tool_name: str = "web_search") -> None:
    """The real ``execute_and_feedback`` (per-call spans) over a scripted tool call."""
    ex = ToolExecutor.__new__(ToolExecutor)
    ex.logger = MagicMock()
    ex.execute_tool_call = AsyncMock(return_value={
        "success": True, "tool_name": tool_name, "result": "R1", "arguments": {"query": _SECRET},
    })
    orch.tool_executor.execute_and_feedback = ex.execute_and_feedback


async def test_flag_on_blocking_turn_writes_one_record_with_spans(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(side_effect=[
        ModelTurn("", [{"tool": "web_search", "arguments": {"query": _SECRET}}], cost=0.01,
                  usage={"tokens_in": 1200, "tokens_out": 30, "cost_usd": 0.01}),
        ModelTurn("final answer", [], cost=0.02,
                  usage={"tokens_in": 1500, "tokens_out": 40, "cost_usd": 0.02}),
    ])
    _real_executor(orch)

    events = await _run_turn(orch)
    assert events[-1].text == "final answer"

    rows = await _rows(db)
    assert len(rows) == 1
    turn = await turn_trace.get_turn(rows[0]["turn_id"])
    names = [s["name"] for s in turn["spans"]]
    for name in ("session", "pre_intent", "l1", "forced_tool", "context", "recall",
                 "tool_selection", "skills", "generation", "post_response"):
        assert name in names, name
    rounds = [s for s in turn["spans"] if s["name"] == "l3_round"]
    assert [r["attrs"]["round"] for r in rounds] == [1, 2]
    assert rounds[0]["tokens_in"] == 1200 and rounds[0]["tokens_estimated"] is False
    assert rounds[1]["cost_usd"] == 0.02
    tools = [s for s in turn["spans"] if s["kind"] == "tool"]
    assert len(tools) == 1 and tools[0]["attrs"] == {"tool": "web_search", "ok": True}
    recall = next(s for s in turn["spans"] if s["name"] == "recall")
    assert recall["attrs"]["recall_turn_id"] == "t"
    assert turn["outcome"] == "reply"
    assert turn["total_cost_usd"] == pytest.approx(0.03)
    assert turn["cost_complete"] is False  # L1 reports no cost
    # Spans are in start order, each with a duration.
    starts = [s["start_ms"] for s in turn["spans"]]
    assert starts == sorted(starts)
    assert all(s["duration_ms"] is not None for s in turn["spans"])
    # Never the user text or tool arguments anywhere in the stored row.
    assert _SECRET not in repr(rows[0]) and "4242" not in repr(rows[0])


async def test_flag_off_no_records_and_turn_unchanged(turn_orchestrator, db, monkeypatch):
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})

    def script():
        orch.llm_layers.l3_synthesis = AsyncMock(side_effect=[
            ModelTurn("", [{"tool": "web_search", "arguments": {}}], cost=0.01),
            ModelTurn("final answer", [], cost=0.02),
        ])
        _real_executor(orch)

    monkeypatch.setattr(settings, "turn_trace_enabled", False)
    script()
    off = await _run_turn(orch)
    assert await _rows(db) == []
    assert turn_trace.current() is None

    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    script()
    on = await _run_turn(orch)
    assert [(e.kind, e.text, e.meta) for e in off] == [(e.kind, e.text, e.meta) for e in on]
    assert len(await _rows(db)) == 1
    # The trace never outlives the turn in the caller's context.
    assert turn_trace.current() is None


async def test_streaming_turn_estimates_tokens_and_counts_consult(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "consult_enabled", True)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.tool_executor.extract_tool_calls = MagicMock(side_effect=[[{"tool": "consult"}], []])

    async def fake_feedback(calls, **kwargs):
        # A consult helper call recorded on the consult turn state (FU-03 shape).
        from aura.tools import consult

        consult._state().records.append({
            "tool": "consult", "tier": "sage", "model": "sage-m", "lens": "lens text",
            "ok": True, "refs": ["file:secret"], "latency_ms": 12, "tokens_in": 100,
            "tokens_out": 50, "cost_usd": 0.05,
        })
        return "✅ Tool consult succeeded"

    orch.tool_executor.execute_and_feedback = fake_feedback
    orch.llm_layers._stream_chunks_queue.append(["calling"])
    orch.llm_layers._stream_chunks_queue.append(["done ", "now"])

    events = await _run_turn(orch, stream=True)
    assert events[-1].kind == "done"

    turn = await turn_trace.get_turn((await _rows(db))[0]["turn_id"])
    assert turn["stream"] is True
    rounds = [s for s in turn["spans"] if s["name"] == "l3_round"]
    assert len(rounds) == 2
    assert all(r["tokens_estimated"] is True and r["cost_usd"] is None for r in rounds)
    assert rounds[1]["tokens_out"] > 0
    assert turn["consult"] == [{
        "tier": "sage", "model": "sage-m", "ok": True, "latency_ms": 12,
        "tokens_in": 100, "tokens_out": 50, "cost_usd": 0.05,
    }]
    assert turn["total_cost_usd"] == pytest.approx(0.05)
    assert "lens text" not in repr(turn) and "file:secret" not in repr(turn)


async def test_early_reply_is_traced_without_post_response(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    orch = turn_orchestrator
    orch._sleep_gate = AsyncMock(return_value=(False, "sleeping"))
    events = await _run_turn(orch)
    assert events[-1].text == "sleeping"
    turn = await turn_trace.get_turn((await _rows(db))[0]["turn_id"])
    assert turn["outcome"] == "pre_intent"
    assert [s["name"] for s in turn["spans"]] == ["session", "pre_intent"]
    assert turn["spans"][1]["attrs"]["replied"] is True


async def test_write_failure_never_breaks_the_turn(turn_orchestrator, db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    broken = MagicMock()
    broken.query = AsyncMock(side_effect=RuntimeError("db down"))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: broken)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="resp")
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])
    events = await _run_turn(orch)
    assert events[-1].text == "resp"


async def test_retention_keep_last_and_keep_days(db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "turn_trace_keep_last", 3)
    monkeypatch.setattr(settings, "turn_trace_keep_days", 2)
    ids = []
    for i in range(5):
        trace, token = turn_trace.start()
        turn_trace.detach(token)
        ids.append(trace.turn_id)
        assert await turn_trace.write_record(trace.finish("reply"))
        get_clock().advance(60)
    rows = await _rows(db)
    assert [r["turn_id"] for r in rows] == ids[::-1][:3]

    get_clock().advance(3 * 86400)
    trace, token = turn_trace.start()
    turn_trace.detach(token)
    await turn_trace.write_record(trace.finish("reply"))
    assert [r["turn_id"] for r in await _rows(db)] == [trace.turn_id]


async def test_inspector_api_pages_newest_first(db, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    ids = []
    for _ in range(5):
        trace, token = turn_trace.start()
        turn_trace.detach(token)
        turn_trace.begin("l1", "llm")  # no-op: trace detached; record via the object
        trace.begin("l1", "llm", model="m").end()
        await turn_trace.write_record(trace.finish("reply"))
        ids.append(trace.turn_id)
        get_clock().advance(10)

    app = FastAPI()
    app.include_router(inspector_routes.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        page1 = (await c.get("/inspector/turns", params={"limit": 2})).json()
        assert [t["turn_id"] for t in page1["turns"]] == [ids[4], ids[3]]
        assert "spans" not in page1["turns"][0] and page1["turns"][0]["span_count"] == 1
        page2 = (await c.get("/inspector/turns", params={"limit": 2, "before": page1["next_before"]})).json()
        assert [t["turn_id"] for t in page2["turns"]] == [ids[2], ids[1]]
        page3 = (await c.get("/inspector/turns", params={"limit": 2, "before": page2["next_before"]})).json()
        assert [t["turn_id"] for t in page3["turns"]] == [ids[0]] and page3["next_before"] is None

        one = (await c.get(f"/inspector/turns/{ids[0]}")).json()
        assert one["turn_id"] == ids[0] and one["spans"][0]["model"] == "m"
        assert one["spans"][0]["cost_usd"] is None  # None restored on read
        assert one["started_at"] == _NOON.isoformat()

        assert (await c.get("/inspector/turns/" + "0" * 32)).status_code == 404
        assert (await c.get("/inspector/turns/not-a-turn")).status_code == 400
        assert (await c.get("/inspector/turns", params={"before": "yesterday"})).status_code == 400
        monkeypatch.setattr(settings, "inspector_turns_max_limit", 3)
        capped = (await c.get("/inspector/turns", params={"limit": 50})).json()
        assert capped["limit"] == 3 and capped["count"] == 3

    cost, complete = await turn_trace.turn_cost(ids[0])
    assert cost == 0.0 and complete is False
