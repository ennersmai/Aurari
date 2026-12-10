"""P2-24: Striatum labels (plan 8.1 table), the owner-only turn record, local time,
the recent-tool ring, corrections through the outcome hook, chunked updates."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.striatum import learn
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.model import StriatumModel
from aura.executor.tool_presence import ToolPresence
from aura.executor.tool_registry import ToolHealth, ToolRecord, get_tool_registry, reset_tool_registry
from aura.models.goal import Goal, GoalContext

# 23:30 UTC on a Friday is 08:30 on Saturday in Tokyo.
T0 = datetime(2026, 12, 4, 23, 30, tzinfo=timezone.utc)


def _rec(name: str, one_line: str = "") -> ToolRecord:
    return ToolRecord(
        name=name, description=f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=one_line, health=ToolHealth(status="online"),
    )


class _FakeStore:
    """Records the batches; applies them to the model like StriatumStore.update_and_save."""

    def __init__(self) -> None:
        self.batches: list[list[tuple]] = []
        self.saves = 0

    async def update_and_save(self, model, items, now=None):
        items = list(items)
        self.batches.append(items)
        out = model.update_batch(items, now=now)
        model.dirty_channels.clear()
        model.shared_dirty = False
        return out

    async def save(self, model, now=None):
        self.saves += 1
        model.dirty_channels.clear()
        model.removed_channels.clear()
        model.shared_dirty = False
        return 1


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    set_clock(FakeClock(T0))
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    learn.reset()
    reset_tool_registry()
    for name in ("web_search", "read_file", "write_file", "generate_chart", "find_capability"):
        get_tool_registry().register(_rec(name, f"{name.replace('_', ' ')} tool"))
    model = StriatumModel(seed=3)
    store = _FakeStore()
    monkeypatch.setattr(striatum_store, "_model", model)
    monkeypatch.setattr(striatum_store, "_store", store)
    yield model, store
    learn.reset()
    reset_tool_registry()
    set_clock(Clock())


def _by(labels):
    return {lb.channel: lb for lb in labels}


# ---------------------------------------------------------------------------- labels (8.1)


def test_each_outcome_row_produces_its_label():
    levels = {"web_search": "full", "read_file": "full", "write_file": "stub", "draft": "stub",
              "spare": "full"}
    calls = [
        ("web_search", True),                     # full, called, succeeded
        ("write_file", True),                     # stub, called, succeeded (stub upgrade)
        ("read_file", False),                     # called, failed
        ("find_capability", True),                # the miss mechanism, never a channel
        ("generate_chart", True),                 # absent, found, called: a miss
    ]
    labels = _by(learn.build_labels(levels, calls, found={"generate_chart"}))

    assert (labels["web_search"].outcome, labels["web_search"].label, labels["web_search"].lr_scale) == ("success", 1.0, 1.0)
    assert (labels["write_file"].level, labels["write_file"].label) == ("stub", 1.0)
    assert (labels["read_file"].outcome, labels["read_file"].label, labels["read_file"].lr_scale) == ("failed", 0.3, 1.0)
    assert (labels["spare"].outcome, labels["spare"].label) == ("unused", 0.1)
    miss = labels["generate_chart"]
    assert (miss.level, miss.outcome, miss.label, miss.lr_scale, miss.via) == ("absent", "miss", 1.0, 2.0, "find_capability")
    # No evidence, no label: a stub not called, find_capability itself.
    assert "draft" not in labels and "find_capability" not in labels


def test_absent_called_by_name_is_a_miss_and_failed_absent_is_failed():
    labels = _by(learn.build_labels({}, [("generate_chart", True), ("read_file", False)]))
    assert (labels["generate_chart"].outcome, labels["generate_chart"].via) == ("miss", "name")
    assert (labels["read_file"].outcome, labels["read_file"].lr_scale) == ("failed", 1.0)


def test_repeated_calls_label_once_success_if_any_succeeded():
    labels = learn.build_labels({"web_search": "full"}, [("web_search", False), ("web_search", True)])
    assert [(lb.channel, lb.outcome) for lb in labels] == [("web_search", "success")]


def test_labels_come_from_config(monkeypatch):
    monkeypatch.setattr(settings, "striatum_label_success", 0.9)
    monkeypatch.setattr(settings, "striatum_label_failed", 0.2)
    monkeypatch.setattr(settings, "striatum_label_unused", 0.05)
    monkeypatch.setattr(settings, "striatum_label_miss", 0.95)
    monkeypatch.setattr(settings, "striatum_miss_lr_scale", 3.0)
    labels = _by(learn.build_labels(
        {"a": "full", "b": "full", "c": "full"}, [("a", True), ("b", False), ("d", True)],
    ))
    assert labels["a"].label == 0.9 and labels["b"].label == 0.2 and labels["c"].label == 0.05
    assert (labels["d"].label, labels["d"].lr_scale) == (0.95, 3.0)


def test_offered_levels_snapshot_skips_find_capability():
    p = ToolPresence(full=[_rec("web_search"), _rec("find_capability")], stubs=[_rec("write_file")])
    assert learn.offered_levels([], p) == {"web_search": "full", "write_file": "stub"}
    assert learn.offered_levels([_rec("read_file")], None) == {"read_file": "full"}


def test_promote_records_found_tools():
    pool = {n: _rec(n) for n in ("web_search", "generate_chart")}
    p = ToolPresence(full=[pool["web_search"]], pool=pool)
    p.promote(["generate_chart", "web_search", "not_in_pool"])
    assert p.found == {"generate_chart", "web_search"}


# ---------------------------------------------------------------------------- turn record


def _begin(**kw: Any):
    args = dict(
        message="search the weather", offered_tools=[_rec("web_search")], presence=None,
        goal_context=None, route="act", stakes=0.2, emotional_state=None, venue="app",
        requester_role="owner", conversation_id="c1", user_id="u1",
    )
    args.update(kw)
    return learn.begin_turn(**args)


def test_begin_turn_off_and_guest_give_nothing(monkeypatch):
    assert _begin(requester_role="guest") is None
    monkeypatch.setattr(settings, "striatum_mode", "off")
    assert _begin() is None


def test_hour_feature_uses_app_timezone(monkeypatch):
    monkeypatch.setattr(settings, "app_timezone", "Asia/Tokyo")
    monkeypatch.setattr(settings, "striatum_hour_bucket_hours", 1)
    turn = _begin()
    assert turn.situation.now.hour == 8
    fv = learn.featurize(turn.situation)
    names = set(fv.names.values())
    assert "hour:8" in names and "hour:23" not in names
    assert "dow:weekend" in names  # Saturday in Tokyo, Friday in UTC


def test_goal_ids_and_recent_tools_from_memory_only():
    goals = GoalContext(active_goals=[Goal(goal_id="goal:a", name="A", description="a", goal_type="user_requested", origin="test", created=T0, updated=T0)])
    learn._remember_recent("c1", [("read_file", True), ("find_capability", True), ("web_search", False)])
    turn = _begin(goal_context=goals)
    assert turn.situation.goal_ids == ("goal:a",)
    assert turn.situation.recent_tools == (("read_file", True), ("web_search", False))
    other = _begin(conversation_id="c2")
    assert other.situation.recent_tools == ()


# ---------------------------------------------------------------------------- learn_turn


async def test_learn_turn_updates_and_records_on_the_trace(_env, monkeypatch):
    model, store = _env
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "striatum_update_chunk", 2)
    trace, token = turn_trace.start(stream=False)
    try:
        presence = ToolPresence(
            full=[_rec("web_search"), _rec("read_file")], stubs=[_rec("write_file")],
            pool={n: _rec(n) for n in ("web_search", "read_file", "write_file", "generate_chart")},
        )
        turn = _begin(message="my bank pin is 4242, chart it", presence=presence)
        presence.promote(["generate_chart"])
        turn.calls.extend([("find_capability", True), ("generate_chart", True), ("web_search", False)])

        record = await learn.learn_turn(turn, experience_id="exp:1")
    finally:
        turn_trace.detach(token)

    labels = {lb["tool"]: lb for lb in record["labels"]}
    assert labels["generate_chart"]["outcome"] == "miss" and labels["generate_chart"]["lr"] == 2.0
    assert labels["web_search"]["outcome"] == "failed"
    assert labels["read_file"]["outcome"] == "unused"
    assert record["updates"] == 3
    # Chunked: 3 updates in batches of at most 2.
    assert [len(b) for b in store.batches] == [2, 1]
    assert model.channels["generate_chart"].n_updates == 1
    # The offered stub got its channel (saved) although it has no label.
    assert model.has_channel("write_file")
    assert trace.striatum["labels"] == record["labels"]
    tops = [f["name"] for f in trace.striatum["features"]["top"]]
    assert "route:act" in tops
    assert "4242" not in repr(trace.striatum) and "bank" not in repr(trace.striatum)
    # This turn's tools are the next turn's recent tools.
    assert _begin().situation.recent_tools == (("generate_chart", True), ("web_search", False))


async def test_presence_records_top_contributions_per_channel_with_masked_words(_env, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    trace, token = turn_trace.start(stream=False)
    try:
        presence = ToolPresence(full=[_rec("web_search")], stubs=[], pool={n: _rec(n) for n in ("web_search", "read_file")})
        pool = list(presence.pool.values())
        turn = _begin(message="weather in berlin", presence=presence, pool=pool)
        turn.calls.append(("web_search", True))
        await learn.learn_turn(turn)
        await learn.learn_turn(_begin(message="weather in berlin", presence=presence, pool=pool))
    finally:
        turn_trace.detach(token)
    pres = trace.striatum["presence"]
    assert pres["scores"] and set(pres["why"]) <= set(pres["scores"])
    for rows in pres["why"].values():
        assert len(rows) <= 5
        assert all(isinstance(r["contribution"], float) for r in rows)
        assert "berlin" not in repr(rows)


async def test_trace_words_setting_shows_words(_env, monkeypatch):
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "striatum_trace_words", True)
    monkeypatch.setattr(settings, "striatum_trace_top", 200)
    trace, token = turn_trace.start(stream=False)
    try:
        await learn.learn_turn(_begin(message="weather in berlin"))
    finally:
        turn_trace.detach(token)
    assert "w:berlin" in [f["name"] for f in trace.striatum["features"]["top"]]


async def test_guest_and_off_never_learn(_env, monkeypatch):
    model, store = _env
    turn = _begin()
    turn.requester_role = "guest"
    turn.calls.append(("web_search", True))
    assert await learn.learn_turn(turn) is None
    owner = _begin()
    owner.calls.append(("web_search", True))
    monkeypatch.setattr(settings, "striatum_mode", "off")
    assert await learn.learn_turn(owner) is None
    assert store.batches == [] and model.total_updates == 0


async def test_learning_errors_are_swallowed(_env, monkeypatch):
    model, store = _env

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "update_and_save", boom)
    turn = _begin()
    turn.calls.append(("web_search", True))
    assert await learn.learn_turn(turn) is None
    # The ring is still updated.
    assert _begin().situation.recent_tools == (("web_search", True),)


async def test_correction_relabels_successful_tools(_env):
    model, store = _env
    turn = _begin()
    turn.calls.append(("web_search", True))
    await learn.learn_turn(turn, experience_id="exp:9")
    x = learn.featurize(turn.situation)
    p_after_success = model.score(x, ["web_search"], sample=False)["web_search"].p_mean

    await learn.on_outcome("exp:9", "positive")  # not a correction
    assert len(store.batches) == 1
    await learn.on_outcome("exp:9", "negative")
    assert store.batches[-1] == [("web_search", x.values, 0.3, 1.0)]
    assert model.score(x, ["web_search"], sample=False)["web_search"].p_mean < p_after_success
    await learn.on_outcome("exp:9", "negative")  # applied once
    assert len(store.batches) == 2


async def test_with_outcome_hook_composes_and_is_identity_when_off(monkeypatch):
    seen = []

    async def other(eid, signal):
        seen.append((eid, signal))

    hook = learn.with_outcome_hook(other)
    await hook("exp:x", "negative")
    assert seen == [("exp:x", "negative")]
    assert learn.with_outcome_hook(None) is learn.on_outcome
    monkeypatch.setattr(settings, "striatum_mode", "off")
    assert learn.with_outcome_hook(other) is other
    assert learn.with_outcome_hook(None) is None


def test_load_skill_is_a_meta_tool_like_find_capability():
    """P2-20 added load_skill (always placed full): never a channel, label or recent tool."""
    from aura.engines.striatum import decide
    from aura.executor.tool_presence import LOAD_SKILL

    assert LOAD_SKILL in learn.META_TOOLS and "find_capability" in learn.META_TOOLS
    p = ToolPresence(full=[_rec("web_search"), _rec(LOAD_SKILL)], stubs=[_rec("write_file")])
    assert learn.offered_levels([], p) == {"web_search": "full", "write_file": "stub"}
    labels = learn.build_labels({"web_search": "full", LOAD_SKILL: "full"},
                                [(LOAD_SKILL, True), ("web_search", True)])
    assert [lb.channel for lb in labels] == ["web_search"]
    learn._remember_recent("c9", [(LOAD_SKILL, True), ("read_file", True)])
    assert list(learn._recent["c9"]) == [("read_file", True)]
    model = StriatumModel(seed=0)
    d = decide.decide(model, {1: 1.0}, [_rec("web_search"), _rec(LOAD_SKILL)], now=T0, sample=False)
    assert LOAD_SKILL not in d.levels and not model.has_channel(LOAD_SKILL)
    assert decide.levels_of(p) == {"full": ["web_search"], "stub": ["write_file"]}
