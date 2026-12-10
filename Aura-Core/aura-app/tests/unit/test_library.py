"""P2-34: the learning library (concept cards, learn, library_lookup, presence, review).

Embedded SurrealDB with the real schema, the real autonomy gate and agenda, a FakeClock
and a fake L3 client. No real model, no network.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura.autonomy import agenda as agenda_mod
from aura.autonomy import controls, trace
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.library import learn as learn_mod
from aura.engines.library import review
from aura.engines.library import store as store_mod
from aura.engines.library.search import (
    card_descriptors,
    card_offers,
    loadable_card,
    note_applied,
    search,
)
from aura.engines.library.store import CardStore, review_by_for
from aura.executor import task_graph as task_graph_module
from aura.executor import tool_presence
from aura.executor.task_graph import TaskGraphStore
from aura.executor.tool_executor import ToolExecutor
from aura.executor.tool_presence import PreconditionContext, build_presence
from aura.executor.tool_registry import (
    ToolHealth,
    ToolRecord,
    get_tool_registry,
    load_builtin_tools,
    reset_tool_registry,
)
from aura.llm.tool_calls import ModelTurn
from aura.models.task_graph import GraphStatus, NodeStatus
from aura.tiers import LEAN, reset_tier_cache
from aura.tools import find_capability, learn, library_lookup
from tests.scenarios.runner import EmbeddedSurrealDB
from tests.unit.test_skill_presence import _NoSkillsDB

_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
_SQL = dict(
    title="Parameterised SQL",
    summary="Never build SQL with string formatting; pass values as parameters.",
    domain_tags=["security", "sql"],
    key_rules=["Use bound parameters for every value", "Whitelist identifiers"],
    examples=["db.query('SELECT * FROM t WHERE id = $id', {'id': x})"],
    pitfalls=["f-strings in queries"],
)


@pytest.fixture
async def db(monkeypatch, tmp_path):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOW))
    monkeypatch.setattr(store_mod, "get_db_client", lambda: d)
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    for mod in (agenda_mod, controls, trace):
        monkeypatch.setattr(mod, "get_db_client", lambda d=d: d)
    monkeypatch.setattr(settings, "library_enabled", True)
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", False)
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "model_stack_index", 0)
    reset_tier_cache()
    controls.reset_cache()
    await controls.set_level(2, d)
    yield d
    reset_tier_cache()
    reset_tool_registry()
    set_clock(Clock())
    await d.close()


@pytest.fixture
def store(db):
    return CardStore(db)


@pytest.fixture
def registry(monkeypatch):
    for flag in ("tool_presence_enabled", "skill_presence_enabled", "skills_v2_enabled",
                 "skill_selection_enabled"):
        monkeypatch.setattr(settings, flag, True)
    reset_tool_registry()
    for record in load_builtin_tools():
        get_tool_registry().register(record)
    yield get_tool_registry()
    reset_tool_registry()


class FakeClient:
    """Scripted L3: records every call, replies with the given cards."""

    def __init__(self, cards=None, reply: str | None = None):
        self.calls: list[dict] = []
        self.reply = reply if reply is not None else json.dumps({"cards": cards if cards is not None else [{
            "title": "Parameterised SQL", "domain_tags": ["Security", "SQL"],
            "summary": "Always pass values as parameters.", "key_rules": ["bind values"],
            "examples": ["WHERE id = $id"], "pitfalls": ["f-strings"], "confidence": 0.8,
        }]})

    async def complete(self, messages, model=None, temperature=0, **kw):
        self.calls.append({"messages": messages, "model": model, **kw})
        return self.reply


def _owner(**kw):
    return {"_requester_role": "owner", **kw}


# ------------------------------------------------------------------ cards


async def test_card_crud_with_parameterised_queries(store, db):
    nasty = "x' OR 1=1; DELETE concept_card; --"
    card = await store.save(nasty, summary="s", domain_tags=["AI", " Web Dev "])
    assert card.id.startswith("concept_card:") and card.domain_tags == ["ai", "web-dev"]
    assert card.applied_count == 0 and card.learned_at == _NOW
    assert (await store.get(card.id)).title == nasty
    assert (await store.get_by_title(nasty.upper())).id == card.id  # title key is case-folded
    again = await store.save(nasty, summary="new")  # same title: refreshed, not duplicated
    assert again.id == card.id and again.summary == "new"
    assert len(await store.list()) == 1
    await store.note_applied(card.id)
    await store.note_applied(card.id)
    kept = await store.save(nasty, summary="newer")
    assert kept.applied_count == 2 and kept.last_applied_at == _NOW
    assert await store.delete(card.id) is True
    assert await store.get(card.id) is None and await store.delete(card.id) is False
    with pytest.raises(ValueError):
        await store.save("   ")


async def test_cards_never_touch_memory_tables(store, db):
    await store.save(**{"title": _SQL["title"], **{k: v for k, v in _SQL.items() if k != "title"}})
    info = (await db.query("INFO FOR DB"))
    tables = set(json.dumps(info, default=str).split('"'))
    assert "concept_card" in tables
    for memory_table in ("fact", "episode", "memory", "experience"):
        rows = extract_rows(await db.query(f"SELECT * FROM {memory_table}"))
        assert not any("Parameterised" in json.dumps(r, default=str) for r in rows)


def test_review_by_defaults_by_domain(monkeypatch):
    t = _NOW
    assert review_by_for(["AI"], t) == t + timedelta(days=settings.library_review_days_fast)
    assert review_by_for(["security", "x"], t) == t + timedelta(days=183)
    assert review_by_for(["cooking"], t) == t + timedelta(days=730)
    monkeypatch.setattr(settings, "library_fast_tags", ["cooking"])
    assert review_by_for(["cooking"], t) == t + timedelta(days=183)
    assert review_by_for(["ai"], t) == t + timedelta(days=730)


async def test_staleness_and_never_applied(store):
    fast = await store.save("Fast", domain_tags=["ai"])
    slow = await store.save("Slow", domain_tags=["cooking"])
    assert await store.stale(_NOW) == [] and await store.never_applied(_NOW) == []
    later = _NOW + timedelta(days=184)
    assert [c.title for c in await store.stale(later)] == ["Fast"]
    assert {c.title for c in await store.never_applied(later)} == {"Fast", "Slow"}
    await store.note_applied(slow.id)
    assert {c.title for c in await store.never_applied(later)} == {"Fast"}
    assert [c.title for c in await store.stale(_NOW + timedelta(days=731))] == ["Fast", "Slow"]
    await store.mark(fast.id, refresh_proposed_at=later)
    assert [c.title for c in await store.stale(_NOW + timedelta(days=731))] == ["Slow"]


# ----------------------------------------------------------------- lookup


async def test_search_keyword_and_tag_no_model(store):
    await store.save(**_SQL)
    await store.save("Watering plants", summary="Water the cactus rarely.", domain_tags=["garden"])
    hits = await search("how do I build a sql query safely", store)
    assert [c.title for _, c in hits] == ["Parameterised SQL"]
    assert [c.title for _, c in await search("garden", store)] == ["Watering plants"]  # tag only
    assert await search("quantum chromodynamics", store) == []
    assert await search("the of a", store) == []  # stop words only
    assert [c.title for _, c in await search("pitfalls f-strings queries", store)][:1] == ["Parameterised SQL"]
    assert len(await search("sql garden cactus", store, limit=1)) == 1


async def test_library_lookup_tool(store, monkeypatch):
    await store.save(**_SQL)
    monkeypatch.setattr(learn_mod, "get_client", lambda: pytest.fail("lookup must not call a model"))
    out = await library_lookup.run(_owner(query="sql parameters"))
    assert out["success"] and "Key rules" in out["result"] and "Use bound parameters" in out["result"]
    miss = await library_lookup.run(_owner(query="astronomy"))
    assert miss["success"] and "No library card" in miss["result"]
    assert not (await library_lookup.run({"_requester_role": "guest", "query": "sql"}))["success"]
    assert not (await library_lookup.run(_owner(query="  ")))["success"]
    monkeypatch.setattr(settings, "library_enabled", False)
    assert not (await library_lookup.run(_owner(query="sql")))["success"]


def test_registry_hides_library_tools_unless_enabled(monkeypatch, registry):
    monkeypatch.setattr(settings, "library_enabled", False)
    names = {r.name for r in registry.all()}
    assert not names & {"learn", "library_lookup"}
    monkeypatch.setattr(settings, "library_enabled", True)
    names = {r.name for r in registry.all()}
    assert {"learn", "library_lookup"} <= names
    assert registry.get("learn").risk == "write" and registry.get("library_lookup").one_line


# ---------------------------------------------------------------- presence


async def test_card_offers_stub_and_full(store):
    await store.save(**_SQL)
    await store.save("SQL indexes", summary="Index the columns you filter on.", domain_tags=["sql"])
    await store.save("Watering plants", summary="Water the cactus rarely.", domain_tags=["garden"])
    offers = await card_offers("write a sql query with parameters", "owner", store)
    assert [o.name for o in offers][0] == "card: Parameterised SQL"
    assert "card: Watering plants" not in [o.name for o in offers]
    assert offers[0].body.startswith("Card: Parameterised SQL") and "Key rules" in offers[0].body
    assert all(o.body == "" for o in offers[1:])  # only library_presence_full_max carry a body
    assert 0 < offers[0].score <= 1.0
    # The stub line is "card: <title>: <one line>".
    presence, _ = build_presence(
        [], [], SimpleNamespace(full_tools_max=0, stub_tools_max=3),
        PreconditionContext(), skills=offers,
    )
    assert presence.skill_index_text().splitlines()[0] == (
        "card: Parameterised SQL: Never build SQL with string formatting; pass values as parameters."
    )
    assert await card_offers("sql", "guest", store) == []


async def test_card_offers_off_and_caps(store, monkeypatch):
    await store.save(**_SQL)
    monkeypatch.setattr(settings, "library_presence_max", 0)
    assert await card_offers("sql parameters", "owner", store) == []
    monkeypatch.setattr(settings, "library_presence_max", 3)
    monkeypatch.setattr(settings, "library_enabled", False)
    assert await card_offers("sql parameters", "owner", store) == []
    assert await card_descriptors(store) == []


async def test_card_descriptors_for_striatum(store):
    await store.save(**_SQL)
    (d,) = await card_descriptors(store)
    assert d.name == "card: Parameterised SQL" and d.tags == ("security", "sql")
    assert d.one_line.startswith("Never build SQL")


async def test_load_skill_loads_a_card_and_counts_it(db, store, registry, monkeypatch):
    card = await store.save(**_SQL)
    ex = ToolExecutor.__new__(ToolExecutor)
    ex.logger = logging.getLogger("aura.executor.test")
    ex.db = _NoSkillsDB()
    ex._llm_layers = None
    (stub,) = await card_offers("sql parameters", "owner", store)
    stub.body = ""
    presence, _ = build_presence([], list(registry.all()), LEAN, PreconditionContext(), skills=[stub])
    assert presence.skill_level("card: Parameterised SQL") == "stub"
    token = tool_presence.activate(presence)
    try:
        out = await ex.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "card: Parameterised SQL"}}, requester_role="owner")
        missing = await ex.execute_tool_call(
            {"tool": "load_skill", "arguments": {"name": "card: Nope"}}, requester_role="owner")
    finally:
        tool_presence.deactivate(token)
    assert out["success"] and "loaded" in out["result"]
    ((name, body),) = presence.skills_in_use()
    assert name == "card: Parameterised SQL" and "Use bound parameters" in body
    assert presence.chosen_skills() == []  # a card is not a skill document (G5-04)
    assert not missing["success"]
    assert (await store.get(card.id)).applied_count == 1
    assert await loadable_card("Parameterised SQL", store) is None  # needs the "card: " name


async def test_find_capability_finds_cards(db, store, registry):
    await store.save(**_SQL)
    found = await find_capability.find("sql parameters", requester_role="owner")
    assert ("skill", "card: Parameterised SQL") in [(c.kind, c.name) for c in found]
    assert not [c for c in await find_capability.allowed_skills("guest")]


async def test_note_applied_counts_full_cards(db, store):
    card = await store.save(**_SQL)
    (offer,) = await card_offers("sql parameters", "owner", store)
    presence = SimpleNamespace(skills_full=[offer])
    assert await note_applied(presence, store) == [card.id]
    assert (await store.get(card.id)).applied_count == 1


async def test_turn_surfaces_a_card_and_ablation(
    turn_orchestrator, db, store, registry, monkeypatch
):
    """Done when: the card shows up when relevant; flag off, the turn is exactly as before."""
    card = await store.save(**_SQL)
    contexts: list = []

    async def l3(context, **kw):
        contexts.append(context)
        return ModelTurn("done", [])

    orch = turn_orchestrator
    orch.db = db
    await _run_turn(orch, db, monkeypatch, registry, l3, "write a sql query with parameters")
    ctx = contexts[0]
    assert ctx.skills_in_use and ctx.skills_in_use[0][0] == "card: Parameterised SQL"
    assert "Use bound parameters" in ctx.skills_in_use[0][1]
    assert (await store.get(card.id)).applied_count == 1
    assert orch._schedule_post_response.call_args.kwargs.get("chosen_skills") in (None, [], ())

    contexts.clear()
    monkeypatch.setattr(settings, "library_enabled", False)
    await _run_turn(orch, db, monkeypatch, registry, l3, "write a sql query with parameters")
    ctx = contexts[0]
    assert not any("card:" in n for n, _ in (ctx.skills_in_use or []))
    assert "card:" not in (ctx.skill_index or "")
    assert (await store.get(card.id)).applied_count == 1  # untouched


async def _run_turn(orch, db, monkeypatch, registry, l3, text):
    from tests.unit.test_skill_selection import FakeEmb

    emb = FakeEmb({})
    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", lambda: emb)
    ranked = [r for r in registry.all() if r.name not in ("find_capability", "load_skill")]

    async def select_tools(t, *, requester_role, scores=None, **kw):
        if scores is not None:
            scores.update({r.name: 0.2 for r in ranked})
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
        text, "u1", None, stream=False, context_limit=None, enable_l2=False,
        conversation_id="c1", reasoning_enabled=False, l2_reasoning_enabled=False,
        session_id=None, context_mode="deep_work", requester_role="owner",
    )]
    for _ in range(5):
        await asyncio.sleep(0)
    return events


# ------------------------------------------------------------------ learn


async def test_learn_material_distils_with_one_l3_call(store, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(learn_mod, "get_client", lambda: client)
    out = await learn.run(_owner(material="Never format SQL. See https://owasp.org/sqli.", domain_tags=["Web"]))
    assert out["success"], out
    assert len(client.calls) == 1 and client.calls[0]["model"] == settings.active_l3_model
    (card,) = await store.list()
    assert card.title == "Parameterised SQL" and card.domain_tags == ["security", "sql", "web"]
    assert card.sources == ["https://owasp.org/sqli"]
    assert card.confidence == 0.8 and card.review_by == _NOW + timedelta(days=183)


async def test_learn_is_owner_only_and_validates(store, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(learn_mod, "get_client", lambda: client)
    for role in ("guest", "user", None):
        out = await learn.run({"_requester_role": role, "material": "x"})
        assert not out["success"]
    assert not (await learn.run(_owner()))["success"]  # nothing to learn from
    assert client.calls == [] and await store.list() == []
    monkeypatch.setattr(settings, "library_enabled", False)
    assert not (await learn.run(_owner(material="x")))["success"]
    # The executor's own role gate refuses before the tool runs.
    ex = ToolExecutor.__new__(ToolExecutor)
    ex.logger = logging.getLogger("t")
    res = await ex.execute_tool_call({"tool": "learn", "arguments": {"material": "x"}}, requester_role="guest")
    assert not res["success"]


async def test_learn_elsewhere_runs_one_research_loop(store, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(learn_mod, "get_client", lambda: client)
    seen: list = []

    async def research(topic, ref):
        seen.append((topic, ref))
        return "Report: bind parameters. Source https://example.org/sql", ["https://example.org/sql"]

    monkeypatch.setattr(learn_mod, "run_research", research)
    out = await learn.run(_owner(topic="parameterised SQL", ref="https://example.org/start"))
    assert out["success"] and seen == [("parameterised SQL", "https://example.org/start")]
    (card,) = await store.list()
    assert card.sources[0] == "https://example.org/start" and "https://example.org/sql" in card.sources
    assert len(client.calls) == 1


async def test_learn_failures_make_no_cards(store, monkeypatch):
    monkeypatch.setattr(learn_mod, "get_client", lambda: FakeClient(reply="not json"))

    async def empty(topic, ref):
        return "", []

    monkeypatch.setattr(learn_mod, "run_research", empty)
    assert not (await learn.run(_owner(topic="x")))["success"]

    async def some(topic, ref):
        return "report", []

    monkeypatch.setattr(learn_mod, "run_research", some)
    assert not (await learn.run(_owner(topic="x")))["success"]
    assert await store.list() == []


async def test_learn_on_titan_plans_a_graph_then_distils(db, store, monkeypatch):
    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    monkeypatch.setattr(settings, "task_graphs_enabled", True)
    monkeypatch.setattr(settings, "model_stack_index", 2)
    reset_tier_cache()
    graphs = TaskGraphStore(db)
    monkeypatch.setattr(task_graph_module, "get_task_graph_store", lambda: graphs)
    from aura.executor import task_scheduler

    started: list[str] = []
    monkeypatch.setattr(task_scheduler, "get_task_scheduler",
                        lambda: type("S", (), {"start": staticmethod(started.append)})())
    client = FakeClient()
    monkeypatch.setattr(learn_mod, "get_client", lambda: client)
    monkeypatch.setattr(learn_mod, "run_research", lambda *a: pytest.fail("Titan plans a graph"))

    out = await learn.run(_owner(topic="parameterised SQL", domain_tags=["security"]))
    assert out["success"] and len(started) == 1
    graph_id = started[0]
    nodes = await graphs.list_nodes(graph_id)
    assert [(n.id, n.kind) for n in nodes] == [("r1", "research")]
    assert await store.list() == [] and client.calls == []  # distilled when the research is done

    assert await learn_mod.process_pending(store=store, client=client) == []  # still running
    await graphs.update_node_status(graph_id, "r1", NodeStatus.DONE, report="Bind values. https://a.org/x")
    await graphs.update_graph(graph_id, status=GraphStatus.DONE)
    cards = await learn_mod.process_pending(store=store, client=client)
    assert [c.title for c in cards] == ["Parameterised SQL"] and "security" in cards[0].domain_tags
    assert cards[0].sources == ["https://a.org/x"]
    assert await learn_mod.process_pending(store=store, client=client) == []  # once
    rows = extract_rows(await db.query("SELECT * FROM library_pending"))
    assert rows[0]["status"] == "done" and rows[0]["cards"] == [cards[0].id]


async def test_titan_pending_is_given_up_when_old_or_failed(db, store, monkeypatch):
    graphs = TaskGraphStore(db)
    monkeypatch.setattr(task_graph_module, "get_task_graph_store", lambda: graphs)
    from aura.models.task_graph import TaskNode

    g1 = await graphs.create_graph("a", [TaskNode(id="r1", kind="research", brief="b", success_criteria="c")], 1.0, 5)
    g2 = await graphs.create_graph("b", [TaskNode(id="r1", kind="research", brief="b", success_criteria="c")], 1.0, 5)
    for gid in (g1.id, g2.id):
        await db.query("CREATE library_pending CONTENT $d", {"d": {
            "graph_id": gid, "topic": "t", "status": "pending", "created_at": _NOW}})
    await graphs.update_graph(g1.id, status=GraphStatus.FAILED)
    client = FakeClient()
    assert await learn_mod.process_pending(store=store, client=client) == []
    set_clock(FakeClock(_NOW + timedelta(days=settings.library_pending_max_age_days + 1)))
    await learn_mod.process_pending(store=store, client=client)
    rows = extract_rows(await db.query("SELECT status FROM library_pending"))
    assert [r["status"] for r in rows] == ["failed", "failed"] and client.calls == []


# ------------------------------------------------------------ dreaming


async def test_dream_proposes_refresh_once_and_lists_unused(db, store):
    old = await store.save("Old AI trick", domain_tags=["ai"])
    used = await store.save("Used", domain_tags=["cooking"])
    await store.note_applied(used.id)
    set_clock(FakeClock(_NOW + timedelta(days=200)))
    out = await review.run_dream(None, db=db)
    assert out["refresh_proposed"] == 1 and out["unused_listed"] == 1 and out["distilled"] == 0
    items = await agenda_mod.AgendaService(db).list()
    kinds = sorted(i.kind for i in items)
    assert kinds == ["needs_decision", "observation"]
    refresh = next(i for i in items if i.kind == "needs_decision")
    assert refresh.refs == [old.id] and "Old AI trick" in refresh.content and refresh.source == "library"
    unused = next(i for i in items if i.kind == "observation")
    assert old.id in unused.refs and "never used" in unused.content
    # Once only.
    again = await review.run_dream(None, db=db)
    assert again["refresh_proposed"] == 0 and again["unused_listed"] == 0
    assert len(await agenda_mod.AgendaService(db).list()) == 2
    # Every proposal went through may_initiate.
    traces = extract_rows(await db.query("SELECT * FROM autonomy_trace"))
    assert [t for t in traces if t.get("action") in ("initiate:needs_decision", "initiate:observation")]


async def test_dream_respects_may_initiate(db, store):
    await store.save("Old", domain_tags=["ai"])
    set_clock(FakeClock(_NOW + timedelta(days=200)))
    await controls.set_level(0, db)
    out = await review.run_dream(None, db=db)
    assert out["refresh_proposed"] == 0 and out["refused"] >= 1
    assert await agenda_mod.AgendaService(db).list() == []
    assert len(await store.stale(get_clock_now())) == 1  # still due: proposed later, not lost


def get_clock_now():
    from aura.clock import get_clock

    return get_clock().now()


async def test_dream_distils_pending_with_the_layers_client(db, store, monkeypatch):
    graphs = TaskGraphStore(db)
    monkeypatch.setattr(task_graph_module, "get_task_graph_store", lambda: graphs)
    from aura.models.task_graph import TaskNode

    g = await graphs.create_graph("a", [TaskNode(id="r1", kind="research", brief="b", success_criteria="c")], 1.0, 5)
    await graphs.update_node_status(g.id, "r1", NodeStatus.DONE, report="Bind values.")
    await graphs.update_graph(g.id, status=GraphStatus.DONE)
    await db.query("CREATE library_pending CONTENT $d", {"d": {
        "graph_id": g.id, "topic": "sql", "status": "pending", "created_at": _NOW}})
    out = await review.run_dream(SimpleNamespace(client=FakeClient()), db=db)
    assert out["distilled"] == 1 and len(await store.list()) == 1


async def test_dream_ablation_flag_off_and_engine_wiring(db, store, monkeypatch):
    await store.save("Old", domain_tags=["ai"])
    set_clock(FakeClock(_NOW + timedelta(days=200)))
    monkeypatch.setattr(settings, "library_enabled", False)
    out = await review.run_dream(None, db=db)
    assert out == {"distilled": 0, "refresh_proposed": 0, "unused_listed": 0, "refused": 0}
    assert await agenda_mod.AgendaService(db).list() == []
    # The dreaming engine calls the step only with the flag on.
    from aura.engines.dreaming.engine import DreamingEngine

    engine = DreamingEngine.__new__(DreamingEngine)
    engine._llm_layers = None
    engine.db = db
    monkeypatch.setattr(settings, "library_enabled", True)
    assert (await engine._library_review())["refresh_proposed"] == 1


# ---------------------------------------------------------------- FU-14 semantic matching


class AxisEmb:
    """Fake embeddings: texts that mention 'sql' or 'query' point along axis 0, 'cactus' (checked first) along 1,
    anything else along axis 2. Counts calls."""

    def __init__(self):
        self.calls: list[str] = []

    async def embed(self, text: str):
        self.calls.append(text)
        low = text.lower()
        if "cactus" in low:
            return [0.0, 1.0, 0.0]
        if "sql" in low or "database" in low:
            return [1.0, 0.0, 0.0]
        return [0.0, 0.0, 1.0]


@pytest.fixture
def emb(monkeypatch):
    monkeypatch.setattr(settings, "library_semantic_enabled", True)
    e = AxisEmb()
    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", lambda: e)
    return e


async def test_card_embedding_written_with_the_card(store, emb):
    card = await store.save(**_SQL)
    assert card.embedding == [1.0, 0.0, 0.0]
    assert emb.calls == [f"{_SQL['title']}\n{_SQL['summary']}\n" + "\n".join(_SQL["key_rules"])]
    refreshed = await store.save("Parameterised SQL", summary="Pass cactus values separately.", key_rules=["x"])
    assert refreshed.embedding == [0.0, 1.0, 0.0]  # the vector follows the new text


async def test_semantic_match_without_shared_words(store, emb):
    await store.save(**_SQL)
    await store.save("Watering plants", summary="Water the cactus rarely.", domain_tags=["garden"])
    q = "lookup of a row in the database for the typed address"  # no keyword of the SQL card
    assert await search(q, store) == []  # no embedding source: keywords only
    hits = await search(q, store, embed=emb.embed)
    assert [c.title for _, c in hits] == ["Parameterised SQL"]
    (offer,) = await card_offers(q, "owner", store, embed=emb.embed)
    assert offer.name == "card: Parameterised SQL" and offer.score >= settings.library_semantic_floor
    # A vector the caller already has is reused: no second embedding call.
    before = len(emb.calls)
    (offer2,) = await card_offers(q, "owner", store, request_embedding=[1.0, 0.0, 0.0])
    assert len(emb.calls) == before and offer2.name == offer.name


async def test_unrelated_turns_surface_nothing_semantically(store, emb):
    await store.save(**_SQL)
    assert await card_offers("tell me a joke about cats", "owner", store, embed=emb.embed) == []


async def test_keyword_hit_is_never_lost_to_the_blend(store, emb):
    await store.save(**_SQL)
    keyword_only = (await card_offers("sql parameters", "owner", store))[0].score
    blended = (await card_offers("sql parameters", "owner", store, embed=emb.embed))[0].score
    assert blended >= keyword_only


async def test_cards_without_embedding_fall_back_and_are_backfilled(store, emb, monkeypatch):
    monkeypatch.setattr(settings, "library_semantic_enabled", False)
    card = await store.save(**_SQL)  # written while embeddings were off
    assert card.embedding is None
    monkeypatch.setattr(settings, "library_semantic_enabled", True)
    q = "lookup of a row in the database for the typed address"
    # Same query with the query vector given but the card unembedded: backfilled lazily.
    hits = await search(q, store, query_embedding=[1.0, 0.0, 0.0])
    assert [c.title for _, c in hits] == ["Parameterised SQL"]
    assert (await store.get(card.id)).embedding == [1.0, 0.0, 0.0]
    # Embedding failure: keyword fallback unchanged, nothing raised.
    async def boom(text):
        raise RuntimeError("down")
    other = CardStore(store.db, embed=boom)
    monkeypatch.setattr(settings, "library_semantic_enabled", False)
    await other.save("Watering plants", summary="Water the cactus rarely.", domain_tags=["garden"])
    monkeypatch.setattr(settings, "library_semantic_enabled", True)
    assert (await other.get_by_title("Watering plants")).embedding is None
    assert [c.title for _, c in await search("garden", other, embed=boom)] == ["Watering plants"]


async def test_library_lookup_semantic(store, emb):
    await store.save(**_SQL)
    out = await library_lookup.run(_owner(query="lookup of a row in the database for the typed address"))
    assert out["success"] and "Use bound parameters" in out["result"]
