"""P2-19: three levels of tool presence (full, stub, absent) and find_capability.

Phase 2 plan 7.2 and D13. Presence decides what is visible, never what is
permitted: find_capability only returns tools the executor's own gates allow.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.config import settings
from aura.executor import tool_presence
from aura.executor.tool_executor import ToolExecutor
from aura.executor.tool_presence import PreconditionContext, ToolPresence, build_presence
from aura.executor.tool_registry import (
    BUILTIN_ONE_LINE,
    ToolHealth,
    ToolRecord,
    get_tool_registry,
    load_builtin_tools,
    reset_tool_registry,
)
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.models.session import SessionContext
from aura.orchestrator.tool_loop import NativeCalls, run_tool_loop
from aura.tiers import CORE, LEAN, TITAN, reset_tier_cache
from aura.tools import find_capability


# ---------------------------------------------------------------------------- helpers


def _rec(name: str, one_line: str = "", **kw: Any) -> ToolRecord:
    return ToolRecord(
        name=name,
        description=kw.pop("description", f"Does {name}."),
        input_schema={"type": "object", "properties": {"arg": {"type": "string"}}},
        transport="builtin",
        risk="read",
        one_line=one_line,
        health=ToolHealth(status="online"),
        **kw,
    )


def _pool(n: int = 30) -> list[ToolRecord]:
    return [_rec(f"tool_{i:02d}") for i in range(n)]


def _ctx() -> PreconditionContext:
    return PreconditionContext(user_input="hi")


class _NoSkillsDB:
    async def query(self, sql: str, vars: dict | None = None) -> list[dict]:
        return []

    async def merge(self, thing: str, data: dict) -> Any:  # noqa: ARG002
        return []


@pytest.fixture
def tiers(tmp_path, monkeypatch):
    reset_tier_cache()
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "model_stack_index", 0)
    yield
    reset_tier_cache()


@pytest.fixture
def builtins(monkeypatch):
    """The real registry with every builtin, presence on, no skills."""
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    reset_tool_registry()
    for record in load_builtin_tools():
        get_tool_registry().register(record)
    yield get_tool_registry()
    reset_tool_registry()


@pytest.fixture
def executor(builtins):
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


def _spans(t, name: str) -> list[dict]:
    return [s for s in t.spans if s["name"] == name]


# ---------------------------------------------------------------------------- one_line


def test_every_builtin_has_a_valid_one_line(monkeypatch):
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    records = load_builtin_tools()
    assert records
    for r in records:
        assert r.name in BUILTIN_ONE_LINE, r.name
        assert r.one_line == BUILTIN_ONE_LINE[r.name]
        assert 0 < len(r.one_line) <= settings.tool_one_line_max_chars == 100
        assert "\n" not in r.one_line
    assert set(BUILTIN_ONE_LINE) == {r.name for r in records}


def test_one_line_is_validated_and_derived():
    with pytest.raises(ValueError):
        _rec("x", one_line="y" * 101)
    with pytest.raises(ValueError):
        _rec("x", one_line="two\nlines")
    derived = _rec("mcp_tool", description="Fetch a page. Then do more things later.")
    assert derived.one_line == "Fetch a page."
    long = _rec("mcp_long", description="word " * 60)
    assert len(long.one_line) <= 100 and long.one_line.endswith("...")


# ---------------------------------------------------------------------------- ablation


async def _run_turn(orch):
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="resp")
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])
    out = []
    async for ev in orch._turn_pipeline(
        "hello", "u1", None, stream=False, context_limit=None, enable_l2=True,
        conversation_id="c1", reasoning_enabled=False, l2_reasoning_enabled=False,
        session_id=None, context_mode="deep_work", requester_role="owner",
    ):
        out.append(ev)
    for _ in range(5):
        await asyncio.sleep(0)
    return out


async def test_flag_off_offers_exactly_the_selected_tools(turn_orchestrator):
    assert settings.tool_presence_enabled is False
    orch = turn_orchestrator
    records = _pool(8)
    orch._fake_tool_registry.select_tools = AsyncMock(return_value=records)

    events = await _run_turn(orch)

    assert events[-1].kind == "done"
    orch._fake_tool_registry.select_tools.assert_awaited_once_with("hello", requester_role="owner")
    context = orch.llm_layers.l3_synthesis.call_args_list[0].args[0]
    assert context.offered_tools == records
    assert context.tool_stubs is None
    assert orch.llm_layers.l3_synthesis.call_args_list[0].kwargs["tools"] == records
    prompt = LLMLayers._build_l3_system_prompt(MagicMock(), context, "2026-01-01 12:00:00 UTC")
    assert prompt.count("<tool name=") == 8 and "<tool_stubs>" not in prompt


def test_flag_off_registry_hides_find_capability(monkeypatch):
    reset_tool_registry()
    try:
        for record in load_builtin_tools():
            get_tool_registry().register(record)
        assert "find_capability" not in {r.name for r in get_tool_registry().all()}
        monkeypatch.setattr(settings, "tool_presence_enabled", True)
        assert "find_capability" in {r.name for r in get_tool_registry().all()}
    finally:
        reset_tool_registry()


async def test_flag_off_find_capability_refuses(monkeypatch):
    out = await find_capability.run({"need": "search", "_requester_role": "owner"})
    assert out["success"] is False and "turned off" in out["error"]


async def test_flag_on_turn_offers_full_and_stubs(turn_orchestrator, builtins, monkeypatch, tiers):
    orch = turn_orchestrator
    ranked = [r for r in builtins.all() if r.name != "find_capability"]
    orch._fake_tool_registry.select_tools = AsyncMock(return_value=ranked)
    orch._fake_tool_registry.all = builtins.all

    await _run_turn(orch)

    kwargs = orch._fake_tool_registry.select_tools.call_args.kwargs
    assert "find_capability" in kwargs["exclude"]
    context = orch.llm_layers.l3_synthesis.call_args_list[0].args[0]
    names = [r.name for r in context.offered_tools]
    # No tier profile on: the active profile (Lean) gives 3 full + find_capability.
    assert names == [r.name for r in ranked[: LEAN.full_tools_max]] + ["find_capability"]
    assert len(context.tool_stubs) == LEAN.stub_tools_max
    prompt = LLMLayers._build_l3_system_prompt(MagicMock(), context, "2026-01-01 12:00:00 UTC")
    assert "<tool_stubs>" in prompt and context.tool_stubs[0] in prompt


# ---------------------------------------------------------------------------- presence levels


@pytest.mark.parametrize("profile", [LEAN, CORE, TITAN], ids=lambda p: p.name)
def test_presence_counts_per_tier(profile):
    pool = _pool(30) + [_rec("find_capability")]
    presence, skipped = build_presence(pool[:30], pool, profile, _ctx())
    assert skipped == 0
    assert presence.full_names() == [f"tool_{i:02d}" for i in range(profile.full_tools_max)] + [
        "find_capability"
    ]
    assert len(presence.stubs) == profile.stub_tools_max
    absent = 30 - profile.full_tools_max - profile.stub_tools_max
    assert absent > 0 and len(presence.pool) == 31


def test_always_full_from_config_and_only_from_the_pool(monkeypatch):
    monkeypatch.setattr(settings, "tool_always_full", ["tool_29", "not_allowed"])
    pool = _pool(30)
    presence, _ = build_presence(pool, pool, LEAN, _ctx())
    assert presence.full_names()[0] == "tool_29"
    assert len(presence.full) == LEAN.full_tools_max
    assert "not_allowed" not in presence.full_names()  # never offered outside the pool (D13)


def test_find_capability_absent_when_not_in_pool():
    pool = _pool(5)
    presence, _ = build_presence(pool, pool, LEAN, _ctx())
    assert "find_capability" not in presence.full_names()


def test_failed_precondition_caps_at_stub_with_note():
    def needs_vercel(ctx):
        return False, "no vercel.json"

    def boom(ctx):
        raise RuntimeError("secret detail")

    pool = [
        _rec("deploy_vercel", "deploy repo to Vercel", precondition=needs_vercel),
        _rec("broken", "a broken check", precondition=boom),
        _rec("ok_tool", "fine", precondition=lambda ctx: (True, "")),
    ] + _pool(5)
    presence, _ = build_presence(pool, pool, LEAN, _ctx())
    assert "deploy_vercel" not in presence.full_names()
    assert "broken" not in presence.full_names()
    assert presence.full_names()[0] == "ok_tool"
    lines = presence.stub_lines()
    assert lines[0] == "deploy_vercel: deploy repo to Vercel [precondition failed: no vercel.json]"
    assert lines[1] == "broken: a broken check [precondition failed: check error (RuntimeError)]"
    assert "secret detail" not in " ".join(lines)


def test_precondition_budget_skips_the_rest():
    ran: list[str] = []

    def check(name):
        def _c(ctx):
            ran.append(name)
            return False, "nope"
        return _c

    pool = [_rec(f"p{i}", precondition=check(f"p{i}")) for i in range(4)]
    ticks = iter([0.0, 0.0, 0.01, 0.06, 0.07, 0.08])  # ms budget 50: two run, then spent
    presence, skipped = build_presence(pool, pool, LEAN, _ctx(), monotonic=lambda: next(ticks))
    assert ran == ["p0", "p1"] and skipped == 2
    # Skipped preconditions are not failures: p2 and p3 keep their rank.
    assert presence.full_names() == ["p2", "p3"]


# ---------------------------------------------------------------------------- stub upgrade


class _FakeExecutor:
    def __init__(self):
        self.calls: list[list[dict]] = []

    def extract_tool_calls(self, text):
        return []

    async def execute_and_feedback(self, calls, **kw):
        self.calls.append(calls)
        return "✅ Tool ran"


def _presence() -> ToolPresence:
    pool = _pool(10)
    presence, _ = build_presence(pool, pool, LEAN, _ctx())
    return presence


@pytest.mark.parametrize("budgeted", [False, True])
async def test_stub_call_upgrades_and_reruns_the_round_once(monkeypatch, trace, budgeted):
    monkeypatch.setattr(settings, "tool_loop_budgets_enabled", budgeted)
    presence = _presence()
    stub = presence.stubs[0].name
    offered_per_round: list[list[str]] = []
    script = [
        [{"tool": stub, "arguments": {}}],  # stub call: not executed, round re-runs
        [{"tool": stub, "arguments": {"arg": "x"}}],  # now full: executed
        None,  # done
    ]

    async def round_fn(loop_input, idx):
        offered_per_round.append(presence.full_names())
        calls = script[idx - 1]
        yield "text"
        if calls:
            yield NativeCalls(calls)

    ex = _FakeExecutor()
    events = [ev async for ev in run_tool_loop(
        user_input="u", generate_round=round_fn, tool_executor=ex,
        requester_role="owner", presence=presence, max_rounds=5,
    )]

    assert events[-1].kind == "done"
    assert stub not in offered_per_round[0]
    assert stub in offered_per_round[1]
    assert ex.calls == [[{"tool": stub, "arguments": {"arg": "x"}}]]
    assert presence.upgraded == {stub}
    assert [s["attrs"]["tool"] for s in _spans(trace, "stub_upgrade")] == [stub]


async def test_stub_upgrade_happens_at_most_once_per_tool(monkeypatch):
    monkeypatch.setattr(settings, "tool_loop_budgets_enabled", False)
    presence = _presence()
    stub = presence.stubs[0].name
    # Model keeps calling the same name; after one upgrade it is full and runs.
    assert presence.upgrades_needed([{"tool": stub}]) == [stub]
    presence.upgrade([stub])
    assert presence.upgrades_needed([{"tool": stub}]) == []
    assert presence.upgrade([stub]) == []


async def test_without_presence_the_loop_is_unchanged(monkeypatch):
    monkeypatch.setattr(settings, "tool_loop_budgets_enabled", False)
    script = [[{"tool": "tool_09", "arguments": {}}], None]

    async def round_fn(loop_input, idx):
        yield "t"
        if script[idx - 1]:
            yield NativeCalls(script[idx - 1])

    ex = _FakeExecutor()
    [ev async for ev in run_tool_loop(
        user_input="u", generate_round=round_fn, tool_executor=ex, requester_role="owner",
    )]
    assert ex.calls == [[{"tool": "tool_09", "arguments": {}}]]


# ---------------------------------------------------------------------------- find_capability


def test_matching_is_keyword_and_trigram():
    caps = [
        find_capability.Capability("tool", "web_search", "search the live internet for news"),
        find_capability.Capability("tool", "generate_chart", "draw a chart in the chat"),
        find_capability.Capability("tool", "deploy_site", "deploy a website", ("vercel",)),
    ]
    assert [c.name for c in find_capability.rank("plot a chart", caps)][0] == "generate_chart"
    assert [c.name for c in find_capability.rank("internet search", caps)][0] == "web_search"
    assert [c.name for c in find_capability.rank("vercel deployment", caps)][0] == "deploy_site"
    assert find_capability.rank("zzzz qqqq", caps) == []


async def test_find_capability_finds_an_allowed_tool(builtins):
    found = await find_capability.find("draw a chart of sales", requester_role="owner")
    assert found and found[0].name == "generate_chart"
    assert len(found) <= settings.find_capability_max_results
    assert "find_capability" not in [c.name for c in found]


async def test_denied_by_role(builtins, executor):
    assert await find_capability.find("search the internet", requester_role="trusted") == []
    assert await find_capability.find("search the internet", requester_role="guest") == []
    out = await executor.execute_tool_call(
        {"tool": "find_capability", "arguments": {"need": "search"}}, requester_role="guest"
    )
    assert out["success"] is False


async def test_denied_by_tier(builtins, tiers, monkeypatch):
    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    need = "delegate a coding task to an opencode agent"
    lean = await find_capability.find(need, requester_role="owner")
    assert "delegate_work" not in [c.name for c in lean]
    monkeypatch.setattr(settings, "model_stack_index", 2)  # Titan allows delegation (control)
    titan = await find_capability.find(need, requester_role="owner")
    assert titan[0].name == "delegate_work"


async def test_flag_hidden_tools_are_never_found(builtins, tiers, monkeypatch):
    monkeypatch.setattr(settings, "task_graphs_enabled", False)
    found = await find_capability.find("plan a multi-step job as a task graph", requester_role="owner")
    assert "plan_task" not in [c.name for c in found]


async def test_denied_by_session_allowlist_and_denylist(builtins):
    need = "search the live internet"
    allow = SessionContext(session_id="session:a", memory_namespace="a", tool_allowlist=["read_file"])
    deny = SessionContext(session_id="session:d", memory_namespace="d", tool_denylist=["web_search"])
    assert "web_search" not in [c.name for c in await find_capability.find(
        need, requester_role="owner", session=allow)]
    assert "web_search" not in [c.name for c in await find_capability.find(
        need, requester_role="owner", session=deny)]
    open_ = await find_capability.find(need, requester_role="owner")
    assert open_[0].name == "web_search"  # control


async def test_session_reaches_find_capability_through_the_executor(executor):
    session = SessionContext(session_id="session:a", memory_namespace="a", tool_allowlist=["find_capability"])
    out = await executor.execute_tool_call(
        {"tool": "find_capability", "arguments": {"need": "search the live internet"}},
        requester_role="owner", session=session,
    )
    assert out["success"] is True
    assert "web_search" not in out["result"]


async def test_venue_never_grants(builtins, executor):
    # The venue is not a gate of its own: a public Discord venue gets only what the
    # requester's role allows (nothing for a non-owner), the owner's DM what the owner may use.
    out = await executor.execute_tool_call(
        {"tool": "find_capability", "arguments": {"need": "search the internet"}},
        requester_role="trusted", venue="discord:guild:1:channel:2",
    )
    assert out["success"] is False
    out = await executor.execute_tool_call(
        {"tool": "find_capability", "arguments": {"need": "search the internet"}},
        requester_role="owner", venue="dm:owner",
    )
    assert out["success"] is True and "web_search" in out["result"]


async def test_skills_needing_a_disallowed_tool_are_not_found(builtins, tiers, monkeypatch):
    from aura.engines.learning import skill_index
    from aura.engines.learning.skill_index import SkillStub

    monkeypatch.setattr(settings, "skills_v2_enabled", True)
    monkeypatch.setattr(settings, "skill_selection_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    seen: dict[str, bool] = {}

    async def fake_live_stubs(store=None, tool_allowed=None):
        # The real filter is skill_index._stub; here we only check the predicate given.
        seen["delegate_work"] = tool_allowed("delegate_work")
        seen["web_search"] = tool_allowed("web_search")
        return [SkillStub("deploy-site", "ship the website", ["deploy"], 1, 0.5)]

    monkeypatch.setattr(skill_index, "live_stubs", fake_live_stubs)
    found = await find_capability.find("ship the website", requester_role="owner")
    assert seen == {"delegate_work": False, "web_search": True}  # Lean: executor's tier gate
    assert found[0].kind == "skill" and found[0].name == "deploy-site"
    assert await find_capability.allowed_skills("guest") == []


async def test_miss_recorded_on_trace_and_results_promoted(executor, trace):
    pool = [r for r in get_tool_registry().all()]
    presence, _ = build_presence([], pool, LEAN, _ctx())
    assert "generate_chart" not in presence.full_names()
    token = tool_presence.activate(presence)
    try:
        out = await executor.execute_tool_call(
            {"tool": "find_capability", "arguments": {"need": "draw a chart"}}, requester_role="owner"
        )
    finally:
        tool_presence.deactivate(token)
    assert out["success"] is True and "generate_chart" in out["result"]
    assert "generate_chart" in presence.full_names()
    miss = _spans(trace, "capability_miss")
    assert len(miss) == 1 and miss[0]["attrs"]["chosen"] == "generate_chart"
    assert "draw a chart" not in str(miss[0])  # the need text is never recorded


async def test_turn_recovers_an_absent_tool_through_find_capability(executor, monkeypatch, trace):
    """Done when: a turn that needs an absent tool recovers through find_capability."""
    monkeypatch.setattr(settings, "tool_loop_budgets_enabled", True)
    pool = [r for r in get_tool_registry().all()]
    ranked = [r for r in pool if r.name in ("read_file", "list_directory", "write_file")]
    presence, _ = build_presence(ranked, pool, LEAN, _ctx())
    assert "generate_chart" not in presence.full_names() + presence.stub_names()
    offered: list[list[str]] = []

    async def round_fn(loop_input, idx):
        offered.append(presence.full_names())
        if idx == 1:
            yield NativeCalls([{"tool": "find_capability", "arguments": {"need": "draw a chart"}}])
        elif idx == 2:
            assert "generate_chart" in loop_input
            yield NativeCalls([{"tool": "generate_chart", "arguments": {
                "type": "bar", "data": {"labels": ["a"], "datasets": [{"label": "s", "data": [1]}]},
            }}])
        else:
            yield "Here is the chart."

    events = [ev async for ev in run_tool_loop(
        user_input="chart my sales", generate_round=round_fn, tool_executor=executor,
        requester_role="owner", presence=presence,
    )]
    assert events[-1].text == "Here is the chart."
    assert "generate_chart" not in offered[0] and "generate_chart" in offered[1]
    assert [s["attrs"]["tool"] for s in _spans(trace, "tool")] == ["find_capability", "generate_chart"]
    assert len(_spans(trace, "capability_miss")) == 1


async def test_live_skill_stubs_apply_the_tool_filter_real_db(monkeypatch):
    """The real skill_index.live_stubs on the embedded DB with the real schema."""
    from aura.clock import Clock, FakeClock, set_clock
    from datetime import datetime, timezone
    from aura.engines.learning.skill_index import live_stubs
    from aura.engines.learning.skill_store import SkillStore
    from aura.executor.decisions import DecisionService, set_decision_service
    from tests.scenarios.runner import EmbeddedSurrealDB

    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(datetime(2026, 1, 1, 12, tzinfo=timezone.utc)))
    set_decision_service(DecisionService(db=d))
    try:
        store = SkillStore(d)
        for name, tools in (("ship-site", ["delegate_work"]), ("look-up", ["web_search"])):
            doc = await store.create_doc(name, f"when {name}", when_embedding=[1.0] + [0.0] * 767)
            await store.add_version(doc.id, "BODY", "taught", tools=tools, approved=True)
            await store.set_active(doc.id, 1)
        unapproved = await store.create_doc("draft", "when draft")
        await store.add_version(unapproved.id, "BODY", "taught", approved=False)

        stubs = await live_stubs(store, tool_allowed=lambda t: t != "delegate_work")
        assert [s.name for s in stubs] == ["look-up"]
        assert [s.name for s in await live_stubs(store)] == ["look-up", "ship-site"]
    finally:
        set_decision_service(None)  # type: ignore[arg-type]
        set_clock(Clock())
        await d.close()
