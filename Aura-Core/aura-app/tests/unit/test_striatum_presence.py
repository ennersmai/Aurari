"""P2-25: Striatum presence (shadow and on), the build_presence stub cap, the on-mode
gate and fallback, the decision time budget, and the daily metrics."""

from __future__ import annotations

import statistics
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import Settings, settings
from aura.engines.striatum import decide, metrics
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.features import TurnContext, descriptor_for_tool, featurize
from aura.engines.striatum.model import StriatumModel
from aura.executor.tool_presence import PreconditionContext, build_presence
from aura.executor.tool_registry import ToolHealth, ToolRecord, offer_tokens
from aura.tiers import CORE

T0 = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
WEATHER = "what is the weather in paris today"
POEM = "write me a short poem about the sea"


def _rec(name: str, one_line: str = "", **kw: Any) -> ToolRecord:
    return ToolRecord(
        name=name, description=kw.pop("description", f"Does {name}."),
        input_schema={"type": "object", "properties": {"arg": {"type": "string"}}},
        transport="builtin", risk="read", one_line=one_line or f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"), **kw,
    )


def _x(message: str):
    return featurize(TurnContext(message=message, requester_role="owner", now=T0))


def _trained(pool: list[ToolRecord], updates: int, seed: int = 1) -> StriatumModel:
    """weather_lookup is used on weather messages, write_poem on poem messages; the
    rest are offered and never used."""
    model = StriatumModel(seed=seed)
    for r in pool:
        model.ensure_channel(r.name, descriptor_for_tool(r), T0)
    xw, xp = _x(WEATHER).values, _x(POEM).values
    plan = []
    for i in range(updates):
        x, used = (xw, "weather_lookup") if i % 2 == 0 else (xp, "write_poem")
        name = pool[(i // 2) % len(pool)].name
        plan.append((name, x, 1.0 if name == used else 0.0, 1.0))
    model.update_batch(plan, now=T0)
    model.compile()
    assert model.total_updates == updates
    return model


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    set_clock(FakeClock(T0))
    monkeypatch.setattr(settings, "striatum_sample", False)
    monkeypatch.setattr(striatum_store, "_model", None)
    yield
    set_clock(Clock())


def _pool() -> list[ToolRecord]:
    return [_rec(n) for n in ("weather_lookup", "write_poem", "read_file", "web_search", "send_email")]


# ---------------------------------------------------------------------------- defaults


def test_default_mode_is_shadow_never_on():
    assert Settings.model_fields["striatum_mode"].default == "shadow"
    assert Settings.model_fields["striatum_on_min_updates"].default == 50


# ---------------------------------------------------------------------------- build_presence cap


def test_stub_only_caps_ranked_tools_but_never_always_full(monkeypatch):
    pool = _pool() + [_rec("find_capability")]
    monkeypatch.setattr(settings, "tool_always_full", ["send_email"])
    presence, _ = build_presence(
        pool[:5], pool, CORE, PreconditionContext(user_input="hi"),
        stub_only={"weather_lookup", "send_email"},
    )
    assert "weather_lookup" in presence.stub_names()
    assert "weather_lookup" not in presence.full_names()
    # always_full wins over Striatum's stub level; find_capability is always full.
    assert "send_email" in presence.full_names() and "find_capability" in presence.full_names()
    assert len([n for n in presence.full_names() if n not in ("send_email", "find_capability")]) <= CORE.full_tools_max


def test_without_stub_only_build_presence_is_unchanged():
    pool = _pool()
    a, _ = build_presence(pool, pool, CORE, PreconditionContext(user_input="hi"))
    b, _ = build_presence(pool, pool, CORE, PreconditionContext(user_input="hi"), stub_only=())
    assert (a.full_names(), a.stub_names()) == (b.full_names(), b.stub_names())


# ---------------------------------------------------------------------------- decide


def test_wish_level_follows_expected_value_and_config(monkeypatch):
    monkeypatch.setattr(settings, "striatum_value_tokens", 100.0)
    monkeypatch.setattr(settings, "striatum_stub_p_min", 0.2)
    monkeypatch.setattr(settings, "striatum_stub_std_min", 3.0)
    assert decide.wish_level(0.6, 0.1, 50) == "full"       # 60 > 50 tokens
    assert decide.wish_level(0.4, 0.1, 50) == "stub"       # 40 < 50, p >= 0.2
    assert decide.wish_level(0.1, 3.5, 50) == "stub"       # uncertain: worth trying
    assert decide.wish_level(0.1, 0.5, 50) == "absent"


def test_decide_ranks_learned_tool_full_and_only_pool_tools(monkeypatch):
    pool = _pool()
    model = _trained(pool, 120)
    # A channel outside the turn's pool (not allowed this turn) is never ranked.
    model.ensure_channel("delete_everything", descriptor_for_tool(_rec("delete_everything")), T0)
    monkeypatch.setattr(settings, "striatum_value_tokens", 60.0)
    monkeypatch.setattr(settings, "striatum_stub_p_min", 0.3)
    monkeypatch.setattr(settings, "striatum_stub_std_min", 99.0)
    d = decide.decide(model, _x(WEATHER), pool + [_rec("find_capability")])
    assert d.ranked[0] == "weather_lookup" and d.levels["weather_lookup"] == "full"
    assert "delete_everything" not in d.levels and "find_capability" not in d.levels
    assert set(d.levels) == {r.name for r in pool}
    assert d.stub_only == {n for n, lv in d.levels.items() if lv == "stub"}
    assert all(d.levels[n] != "absent" for n in d.ranked)
    poem = decide.decide(model, _x(POEM), pool)
    assert poem.ranked[0] == "write_poem"


def test_new_tool_gets_a_channel_from_its_description():
    model = _trained(_pool(), 20)
    fresh = _rec("tide_tables", one_line="tide tables for the sea coast")
    d = decide.decide(model, _x("tide tables for brighton sea coast"), [fresh])
    assert model.has_channel("tide_tables") and "tide_tables" in d.scores


def test_presence_for_goes_through_build_presence(monkeypatch):
    pool = _pool() + [_rec("find_capability")]
    model = _trained(_pool(), 120)
    monkeypatch.setattr(settings, "tool_always_full", ["read_file"])
    monkeypatch.setattr(settings, "striatum_value_tokens", 60.0)
    d = decide.decide(model, _x(WEATHER), pool)
    presence, _ = decide.presence_for(d, pool, CORE, PreconditionContext(user_input=WEATHER))
    assert presence.full_names()[0] == "read_file"           # always_full first
    assert "weather_lookup" in presence.full_names()
    assert "find_capability" in presence.full_names()        # always placed by presence
    assert len(presence.full) <= CORE.full_tools_max + 2
    assert len(presence.stubs) <= CORE.stub_tools_max


def test_decision_within_time_budget_for_300_tools():
    """On mode ranks on the reply path: featurize a 500-word message and score 300
    tools within striatum_decide_budget_ms (median of warm runs)."""
    pool = [_rec(f"tool_{i:03d}", one_line=f"tool number {i} for task {i % 17}") for i in range(300)]
    model = StriatumModel(seed=2)
    message = " ".join(f"word{i % 250}" for i in range(500))
    xs = featurize(TurnContext(message=message, now=T0))
    model.update_batch([(r.name, xs.values, 0.0, 1.0) for r in pool[:30]], now=T0)
    decide.decide(model, xs, pool)  # creates the channels and compiles once
    times = []
    for _ in range(7):
        t0 = time.perf_counter()
        decide.decide(model, featurize(TurnContext(message=message, now=T0)), pool)
        times.append((time.perf_counter() - t0) * 1000)
    assert statistics.median(times) < settings.striatum_decide_budget_ms, times


# ---------------------------------------------------------------------------- on-mode gate


def test_on_mode_gate_reasons_and_threshold(monkeypatch):
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    assert decide.on_mode_model("owner") == (None, "mode")
    monkeypatch.setattr(settings, "striatum_mode", "on")
    assert decide.on_mode_model("guest") == (None, "guest")
    monkeypatch.setattr(settings, "tool_presence_enabled", False)
    assert decide.on_mode_model("owner") == (None, "presence_off")
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    assert decide.on_mode_model("owner") == (None, "no_model")
    model = _trained(_pool(), 49)
    monkeypatch.setattr(striatum_store, "_model", model)
    assert decide.on_mode_model("owner") == (None, "warming_up")
    model = _trained(_pool(), 50)
    monkeypatch.setattr(striatum_store, "_model", model)
    assert decide.on_mode_model("owner") == (model, None)
    monkeypatch.setattr(settings, "striatum_on_min_updates", 51)
    assert decide.on_mode_model("owner") == (None, "warming_up")


# ---------------------------------------------------------------------------- metrics


def _row(day_offset_h: int, presence: dict) -> dict:
    return {"started_at": T0 + timedelta(hours=day_offset_h), "striatum": {"presence": presence}}


TOKENS = {"a": [100, 10], "b": [50, 5], "c": [80, 8], "d": [40, 4]}


def test_aggregate_hit_miss_waste_tokens(monkeypatch):
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    rows = [
        # select_tools: a full, b stub; Striatum: c full, a stub. Called a and d.
        _row(0, {"source": "select_tools", "selector": {"full": ["a", "find_capability"], "stub": ["b"]},
                 "striatum": {"full": ["c"], "stub": ["a"]}, "called": ["a", "d", "find_capability"],
                 "tokens": TOKENS}),
        # Nothing called: every full tool is waste.
        _row(1, {"source": "select_tools", "selector": {"full": ["a", "b"], "stub": []},
                 "striatum": {"full": ["c"], "stub": ["d"]}, "called": [], "tokens": TOKENS,
                 "fallback": "warming_up"}),
        # Next day, on mode, Striatum offered: no selector levels.
        _row(24, {"source": "striatum", "striatum": {"full": ["d"], "stub": []}, "called": ["d"],
                  "tokens": TOKENS}),
        _row(25, {"source": "select_tools", "error": "ValueError"}),   # skipped
        {"started_at": T0, "striatum": {"labels": []}},                  # no presence: skipped
    ]
    days = metrics.aggregate(rows)
    assert [d.day for d in days] == ["2026-12-04", "2026-12-05"]
    d1, d2 = days
    sel, stri = d1.sides["selector"], d1.sides["striatum"]
    assert d1.turns == 2 and d1.fallbacks == {"warming_up": 1}
    assert (sel.called, sel.hits, sel.misses) == (2, 1, 1)
    assert (stri.called, stri.hits, stri.misses) == (2, 1, 1)
    assert sel.hit_rate == 0.5 and sel.miss_rate == 0.5
    # Waste: turn 1 nothing (a was called), turn 2 a + b = 150 -> 75 per turn.
    assert sel.waste_tokens == 150 and sel.waste_per_turn == 75
    # Striatum waste: turn 1 c (80), turn 2 c (80).
    assert stri.waste_tokens == 160
    # Tokens: selector 100 + 5, then 150; Striatum 80 + 10, then 80 + 4.
    assert sel.offer_tokens == 255 and stri.offer_tokens == 174
    assert d2.striatum_offered == 1 and d2.sides["selector"].turns == 0
    assert d2.sides["striatum"].hit_rate == 1.0 and d2.sides["selector"].hit_rate is None


def test_render_replaces_recomputed_days_and_keeps_older_rows(monkeypatch):
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    days = metrics.aggregate([
        _row(0, {"source": "select_tools", "selector": {"full": ["a"], "stub": []},
                 "striatum": {"full": [], "stub": ["a"]}, "called": ["a"], "tokens": TOKENS}),
    ])
    old = "| 2026-11-01 | 3 | 1 | 100.0% | 0.0% | 0.0% | 100.0% | 0 | 0 | 10 | 5 | 0 | - |"
    stale = "| 2026-12-04 | 99 | 1 | - | - | - | - | - | - | - | - | 0 | - |"
    text = metrics.render(days, metrics.existing_rows(f"x\n{old}\n{stale}\n"))
    lines = [ln for ln in text.splitlines() if ln.startswith("| 2026")]
    assert lines[0] == old                                  # kept, sorted first
    assert lines[1].startswith("| 2026-12-04 | 1 | 1 | 100.0% | 100.0% | 0.0% | 0.0% | 0 | 0 | 100 | 10 | 0 | - |")
    assert len(lines) == 2


async def test_write_daily_reads_traces_without_model_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "app_timezone", "UTC")

    class _DB:
        def __init__(self) -> None:
            self.queries: list[tuple[str, dict]] = []

        async def query(self, sql, params=None):
            self.queries.append((sql, params))
            return [_row(0, {"source": "select_tools", "selector": {"full": ["a"], "stub": []},
                             "striatum": {"full": ["a"], "stub": []}, "called": ["a"], "tokens": TOKENS})]

    def _no_model(*a, **k):
        raise AssertionError("no model or embedding client in metrics")

    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", _no_model)
    db = _DB()
    target = tmp_path / "striatum.md"
    path = await metrics.write_daily(db, path=target)
    assert path == target and "| 2026-12-04 | 1 | 1 | 100.0% | 100.0% |" in target.read_text(encoding="utf-8")
    sql, params = db.queries[0]
    assert "FROM turn_trace" in sql
    assert params["since"] == T0 - timedelta(days=settings.striatum_metrics_days)


def test_metrics_path_is_under_the_app_folder(monkeypatch):
    p = metrics.metrics_path()
    assert p.parts[-3:] == ("docs", "metrics", "striatum.md")
    assert (p.parents[2] / "src" / "aura").is_dir()


def test_offer_tokens_cached_and_tracks_changes():
    r = _rec("weather_lookup")
    full, stub = offer_tokens(r)
    assert full > stub > 0 and offer_tokens(r) == (full, stub)
    r.description = "Does weather. " * 40
    assert offer_tokens(r)[0] > full
