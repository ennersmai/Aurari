"""B4-03: Curiosity daily budgets and rejection logging (T6).

Tests:
- After the ceiling, further investigate proposals are rejected and logged.
- Other proposal kinds are unaffected.
- Each ceiling alone triggers.
- Rollover at midnight with a FakeClock resets.
- Spend and tokens add up across runs.
- The endpoint reports remaining.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from aura.autonomy import budget as curiosity_budget, controls
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.models.proposal import Cost, Proposal, ProposalKind, RiskLevel
from aura.orchestrator.workspace import Budget as WorkspaceBudget, Workspace
from tests.scenarios.runner import EmbeddedSurrealDB

_START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    clock = FakeClock(_START)
    set_clock(clock)
    controls.reset_cache()
    monkeypatch.setattr(settings, "curiosity_enabled", True)
    monkeypatch.setattr(settings, "workspace_enabled", True)
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    # Set low ceilings for testing
    monkeypatch.setattr(settings, "curiosity_daily_investigations", 2)
    monkeypatch.setattr(settings, "curiosity_daily_tokens", 1000)
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.05)
    await controls.set_level("open", db=d)
    d.clock = clock
    ws = Workspace()
    ws.db = d
    # app_timezone pinned so 'local midnight' is deterministic
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    # Don't replace global workspace, just use local
    yield d, ws, clock
    controls.reset_cache()
    set_clock(Clock())
    await d.close()


def _investigate_proposal(ref="question:test", tokens=100, seconds=1.0):
    return Proposal(
        source="test",
        kind=ProposalKind.INVESTIGATE,
        summary="test investigation",
        refs=[ref],
        urgency=1.0,
        value=1.0,
        cost=Cost(tokens=tokens, seconds=seconds, risk=RiskLevel.READ),
    )


def _pursue_proposal(ref="goal:test", tokens=100, seconds=1.0):
    return Proposal(
        source="test",
        kind=ProposalKind.PURSUE_GOAL,
        summary="test pursuit",
        refs=[ref],
        urgency=1.0,
        value=1.0,
        cost=Cost(tokens=tokens, seconds=seconds, risk=RiskLevel.READ),
    )


async def _rejections(d):
    rows = extract_rows(await d.query(
        "SELECT * FROM autonomy_trace WHERE action = 'attend:reject:investigate'"))
    return [r["why"] for r in rows]


_B = WorkspaceBudget(tokens=10000, seconds=100.0)


@pytest.mark.parametrize("spend,which", [
    ({"investigations": 2}, "investigations"),
    ({"tokens": 1000}, "tokens"),
    ({"spend_usd": 0.05}, "spend_usd"),
])
async def test_each_ceiling_alone_rejects_and_logs(db, spend, which):
    d, ws, clock = db
    await curiosity_budget.record_spend(db=d, **spend)
    ws.post(_investigate_proposal("question:1"))
    assert await ws.run_cycle(budget=_B) is None
    assert f"daily budget reached: {which}" in await _rejections(d)


async def test_other_kinds_unaffected(db):
    d, ws, clock = db
    await curiosity_budget.record_spend(investigations=2, db=d)
    ws.post(_pursue_proposal("goal:1"))
    w = await ws.run_cycle(budget=_B)
    assert w is not None and w.proposal.kind == ProposalKind.PURSUE_GOAL


async def test_within_budget_investigate_can_win(db):
    d, ws, clock = db
    await curiosity_budget.record_spend(investigations=1, tokens=10, db=d)
    ws.post(_investigate_proposal("question:1"))
    w = await ws.run_cycle(budget=_B)
    assert w is not None and w.proposal.kind == ProposalKind.INVESTIGATE


async def test_midnight_rollover_resets(db):
    d, ws, clock = db
    await curiosity_budget.record_spend(investigations=2, db=d)
    ws.post(_investigate_proposal("question:1"))
    assert await ws.run_cycle(budget=_B) is None
    set_clock(FakeClock(datetime(2026, 1, 2, 0, 0, 1, tzinfo=timezone.utc)))
    ws.post(_investigate_proposal("question:2"))
    assert await ws.run_cycle(budget=_B) is not None


async def test_spend_and_tokens_add_up_across_runs(db):
    d, ws, clock = db
    await curiosity_budget.record_spend(investigations=1, tokens=300, spend_usd=0.01, db=d)
    await curiosity_budget.record_spend(investigations=1, tokens=200, spend_usd=0.02, db=d)
    rem = await curiosity_budget.get_remaining(db=d)
    assert rem["investigations_used"] == 2 and rem["tokens_used"] == 500
    assert rem["spend_usd_used"] == pytest.approx(0.03)
    assert rem["tokens_remaining"] == 500 and rem["spend_usd_remaining"] == pytest.approx(0.02)


async def test_endpoint_reports_remaining(db, monkeypatch):
    d, ws, clock = db
    from aura.api.routes import autonomy as autonomy_routes
    monkeypatch.setattr(curiosity_budget, "get_db_client", lambda: d)
    await curiosity_budget.record_spend(investigations=1, tokens=100, db=d)
    out = await autonomy_routes.get_autonomy_budget()
    assert out["investigations_remaining"] == 1 and out["tokens_remaining"] == 900


async def test_zero_spend_ceiling_allows_free_routes(db, monkeypatch):
    """Ceiling 0: tokens count, zero provider cost spends nothing, so free runs go on."""
    d, ws, clock = db
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.0)
    monkeypatch.setattr(settings, "investigation_model", "local/llama3.2")  # BH-02: a free route
    await curiosity_budget.record_spend(investigations=1, tokens=300, spend_usd=0.0, db=d)
    ws.post(_investigate_proposal("question:1"))
    assert await ws.run_cycle(budget=_B) is not None


async def test_within_budget_investigate_still_passes_the_gate(db):
    """Supervisor fix: the budget check must not replace may_initiate."""
    d, ws, clock = db
    await controls.set_level("silent", db=d)
    ws.post(_investigate_proposal("question:gate"))
    w = await ws.run_cycle(budget=WorkspaceBudget(tokens=10000, seconds=100.0))
    assert w is None
    rows = extract_rows(await d.query("SELECT * FROM autonomy_trace WHERE action = 'attend:reject:investigate'"))
    assert rows and not any("daily budget" in r["why"] for r in rows)


async def test_zero_spend_ceiling_blocks_after_paid_spend(db, monkeypatch):
    """Ceiling 0 means free routes only: any recorded paid spend closes the day."""
    d, ws, clock = db
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.0)
    monkeypatch.setattr(settings, "investigation_model", "local/llama3.2")  # closed by spend, not model
    await curiosity_budget.record_spend(investigations=1, tokens=10, spend_usd=0.01, db=d)
    ws.post(_investigate_proposal("question:paid"))
    assert await ws.run_cycle(budget=WorkspaceBudget(tokens=10000, seconds=100.0)) is None
    rows = extract_rows(await d.query("SELECT * FROM autonomy_trace WHERE action = 'attend:reject:investigate'"))
    assert any("daily budget reached: spend_usd" in r["why"] for r in rows)


async def test_record_spend_creates_the_day_row(db):
    d, ws, clock = db
    await curiosity_budget.record_spend(investigations=1, tokens=50, db=d)
    rem = await curiosity_budget.get_remaining(db=d)
    assert rem["investigations_used"] == 1 and rem["tokens_used"] == 50


# --- BH-02: ceiling 0 really means no paid self-started investigation -------------

_PAID_AT_ZERO = "daily budget reached: spend_usd (ceiling 0, paid model)"


async def test_zero_ceiling_paid_model_refuses(db, monkeypatch):
    """A2: no spend recorded yet, but the investigation model is paid: refused before any call."""
    d, ws, clock = db
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.0)
    monkeypatch.setattr(settings, "investigation_model", "openrouter/paid-model")
    monkeypatch.setattr(settings, "curiosity_free_models", [])
    ws.post(_investigate_proposal("question:paid0"))
    assert await ws.run_cycle(budget=_B) is None
    assert _PAID_AT_ZERO in await _rejections(d)


async def test_zero_ceiling_default_l2_model_refuses(db, monkeypatch):
    """No AURA_INVESTIGATION_MODEL: the active L2 is used, and a paid L2 is refused."""
    d, ws, clock = db
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.0)
    monkeypatch.setattr(settings, "investigation_model", "")
    monkeypatch.setattr(settings, "curiosity_free_models", [])
    assert not curiosity_budget.is_free_model(curiosity_budget.investigation_model())
    ws.post(_investigate_proposal("question:l2"))
    assert await ws.run_cycle(budget=_B) is None
    assert _PAID_AT_ZERO in await _rejections(d)


@pytest.mark.parametrize("model,free_list", [
    ("vendor/free-model:free", ["vendor/free-model:free"]),
    ("local/llama3.2", []),
])
async def test_zero_ceiling_free_or_local_model_allows(db, monkeypatch, model, free_list):
    d, ws, clock = db
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.0)
    monkeypatch.setattr(settings, "investigation_model", model)
    monkeypatch.setattr(settings, "curiosity_free_models", free_list)
    ws.post(_investigate_proposal("question:free"))
    w = await ws.run_cycle(budget=_B)
    assert w is not None and w.proposal.kind == ProposalKind.INVESTIGATE


async def test_positive_ceiling_allows_paid_model(db, monkeypatch):
    d, ws, clock = db
    monkeypatch.setattr(settings, "investigation_model", "openrouter/paid-model")
    ws.post(_investigate_proposal("question:paid"))
    assert await ws.run_cycle(budget=_B) is not None


@pytest.mark.parametrize("native", [False, True])
async def test_zero_spend_local_failure_stops_investigation(db, monkeypatch, native):
    from unittest.mock import AsyncMock
    from aura.autonomy.investigation import InvestigationRunner
    from aura.llm.unified_provider import UnifiedLLMClient
    d, _, _ = db
    for name, value in {"curiosity_daily_spend_usd": 0.0, "l3_native_tools": native,
                        "local_llm_fallback_to_cloud": True, "investigation_model": "local/test"}.items():
        monkeypatch.setattr(settings, name, value)
    local, cloud = AsyncMock(), AsyncMock()
    local.complete.side_effect = local.complete_with_tools.side_effect = ConnectionError("offline")
    client = UnifiedLLMClient(cloud, local)
    monkeypatch.setattr(client, "_get_cloud_fallback", lambda m: "paid")
    q = (await d.query("CREATE question CONTENT $d", {"d": {
        "content": "What?", "visibility": "owner", "status": "open", "recorded_at": _START}}))[0]
    runner = InvestigationRunner(llm_client=client, executor=_Exec(), db=d)
    result = await runner.run(q, "search", None)
    assert result.state == "partial" and result.cost_usd == 0
    cloud.complete.assert_not_called()
    cloud.complete_with_tools.assert_not_called()
    assert local.complete.call_count + local.complete_with_tools.call_count == 1
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 1.0)
    cloud.complete.return_value = "ok"
    assert await client.complete([], "local/test") == "ok"
    cloud.complete.assert_awaited_once()


async def test_free_cloud_route_never_switches_model(monkeypatch):
    from unittest.mock import AsyncMock
    from aura.llm.provider import OpenRouterClient
    from aura.llm.unified_provider import UnifiedLLMClient
    client = OpenRouterClient(api_key="test")
    monkeypatch.setattr(type(settings), "get_fallback", lambda self, m: "paid")
    execute = AsyncMock(side_effect=ValueError("no response"))
    monkeypatch.setattr(client, "_execute_complete", execute)
    try:
        with pytest.raises(ValueError):
            await UnifiedLLMClient(client).complete([], "free", no_cloud_fallback=True)
        assert all(c.args[1] == "free" and "no_cloud_fallback" not in c.kwargs for c in execute.await_args_list)
    finally:
        await client.client.aclose()


async def test_reasoning_only_preserves_cost(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from aura.llm.provider import OpenRouterClient
    from aura.executor.task_scheduler import TaskGraphScheduler
    monkeypatch.setattr(settings, "l3_native_tools", False)
    client = OpenRouterClient(api_key="test")
    response = Mock()
    response.json.return_value = {"choices": [{"message": {"reasoning": "answer"}}], "usage": {"cost": 0.025}}
    monkeypatch.setattr(client.client, "post", AsyncMock(return_value=response))
    spent = []
    generate, _ = TaskGraphScheduler(llm_client=client)._research_round([], "test", spent.append)
    try:
        assert [x async for x in generate("prompt", 0)][0] == "answer"
        assert spent == [0.025]
    finally:
        await client.client.aclose()


class _UsageLLM:
    """Fake provider: text replies carry a reported cost as FU-03 UsageText."""

    def __init__(self, reply="ok.", cost=0.01, final_reply="ok.", final_cost=0.02):
        self.reply, self.cost, self.final_reply, self.final_cost = reply, cost, final_reply, final_cost
        self.kwargs: list[dict] = []

    async def complete(self, messages, model=None, **kw):
        from aura.llm.tool_calls import UsageText

        self.kwargs.append(kw)
        final = "To call a tool" not in messages[0]["content"]
        text, cost = (self.final_reply, self.final_cost) if final else (self.reply, self.cost)
        return UsageText(text, {"tokens_in": 10, "tokens_out": 5, "cost_usd": cost})


class _Exec:
    """Fake tool executor: one fixed call in every CALL reply."""

    def extract_tool_calls(self, text):
        return [{"tool": "web_search", "arguments": {"q": "x"}}] if "CALL" in text else []

    async def execute_and_feedback(self, calls, **kw):
        return "result"


async def test_text_path_records_cost_every_round_including_final(monkeypatch):
    """The research text path reports provider cost on normal and final rounds, once each."""
    from aura.executor.task_scheduler import TaskGraphScheduler
    from aura.orchestrator.tool_loop import RoundUsage

    monkeypatch.setattr(settings, "l3_native_tools", False)
    llm = _UsageLLM(reply="CALL", cost=0.01, final_cost=0.02)
    sched = TaskGraphScheduler(llm_client=llm, executor=_Exec())
    spent: list[float] = []
    gen_round, gen_final = sched._research_round([], "openrouter/paid-model", spent.append)
    items = [i async for i in gen_round("go", 1)]
    assert items[0] == "CALL" and type(items[0]) is str
    assert [i.cost for i in items if isinstance(i, RoundUsage)] == [0.01]
    items = [i async for i in gen_final("go", 2)]
    assert [i.cost for i in items if isinstance(i, RoundUsage)] == [0.02]
    assert spent == [0.01, 0.02]  # task graph add_spend: once per call, no double count
    assert all(k.get("usage") == {"include": True} for k in llm.kwargs)


@pytest.mark.parametrize("cost,expected_usage,expected_spend", [(0.0, [0.0], []), (None, [], [])])
async def test_text_path_zero_or_unreported_cost(monkeypatch, cost, expected_usage, expected_spend):
    """Reported 0 is a free call (RoundUsage(0), nothing spent); unreported cost records nothing."""
    from aura.executor.task_scheduler import TaskGraphScheduler
    from aura.orchestrator.tool_loop import RoundUsage

    monkeypatch.setattr(settings, "l3_native_tools", False)
    sched = TaskGraphScheduler(llm_client=_UsageLLM(cost=cost), executor=_Exec())
    spent: list[float] = []
    gen_round, _ = sched._research_round([], "m", spent.append)
    items = [i async for i in gen_round("go", 1)]
    assert [i.cost for i in items if isinstance(i, RoundUsage)] == expected_usage
    assert spent == expected_spend


async def test_investigation_cost_includes_final_round(db, monkeypatch):
    """Repeated calls stop the loop; the closing round's cost is counted and recorded."""
    from aura.autonomy.investigation import InvestigationBudget, InvestigationRunner

    d, ws, clock = db
    monkeypatch.setattr(settings, "l3_native_tools", False)
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 10.0)
    monkeypatch.setattr(settings, "tool_loop_budgets_enabled", True)  # the closing round exists here
    q = (await d.query("CREATE question CONTENT $d", {"d": {
        "content": "What does Pixel eat?", "visibility": "owner", "status": "open", "recorded_at": _START}}))[0]
    llm = _UsageLLM(reply="CALL", cost=0.01, final_reply="ok.", final_cost=0.02)
    runner = InvestigationRunner(llm_client=llm, executor=_Exec(), db=d)
    r = await runner.run(q, "search", InvestigationBudget(10**6, 50, 60), None)
    rounds = len(llm.kwargs) - 1
    assert rounds == 3  # the third identical call stops the loop; then the closing round
    assert r.cost_usd == pytest.approx(rounds * 0.01 + 0.02)
    rem = await curiosity_budget.get_remaining(db=d)
    assert rem["spend_usd_used"] == pytest.approx(r.cost_usd)


async def test_positive_ceiling_closes_on_real_recorded_cost(db, monkeypatch):
    """An investigation's reported cost reaches the ceiling; the next investigate is refused."""
    from aura.autonomy.investigation import InvestigationBudget, InvestigationRunner

    d, ws, clock = db
    monkeypatch.setattr(settings, "l3_native_tools", False)
    monkeypatch.setattr(settings, "curiosity_daily_spend_usd", 0.05)
    monkeypatch.setattr(settings, "curiosity_daily_investigations", 10)
    monkeypatch.setattr(settings, "investigation_model", "openrouter/paid-model")
    q = (await d.query("CREATE question CONTENT $d", {"d": {
        "content": "What does Pixel eat?", "visibility": "owner", "status": "open", "recorded_at": _START}}))[0]
    ws.post(_investigate_proposal("question:before"))
    assert await ws.run_cycle(budget=_B) is not None  # open before any spend
    runner = InvestigationRunner(llm_client=_UsageLLM(reply="ok.", cost=0.05), executor=_Exec(), db=d)
    r = await runner.run(q, "search", InvestigationBudget(10**6, 50, 60), None)
    assert r.cost_usd == pytest.approx(0.05)
    ws.post(_investigate_proposal("question:after"))
    assert await ws.run_cycle(budget=_B) is None
    assert "daily budget reached: spend_usd" in await _rejections(d)
