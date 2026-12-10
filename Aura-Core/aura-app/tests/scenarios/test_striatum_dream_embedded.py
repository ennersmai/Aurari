"""P2-26: Striatum dreaming steps (replay, imagination warm-up, habit candidates).

Embedded SurrealDB with the real schema, the real Striatum model and store, the
real autonomy gate and agenda, a FakeClock and a scripted fake Sage model.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from aura.autonomy import agenda as agenda_mod
from aura.autonomy import controls, trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.striatum import dream, examples, learn
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.features import ChannelDescriptor, TurnContext, descriptor_for_tool, featurize
from aura.engines.striatum.learn import Label, StriatumTurn
from aura.executor.tool_registry import ToolHealth, ToolRecord, get_tool_registry, reset_tool_registry
from aura.tiers import reset_tier_cache
from tests.scenarios.runner import EmbeddedSurrealDB, _build_dreaming

_NOW = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)
_SECRET = "my bank pin is 4242, look it up"

NEEDED = [
    "should I water the monstera today", "my basil plant leaves are turning yellow",
    "how much water does the fern need", "remind me how often to water the cactus",
    "the orchid looks droopy what should I do", "is it time to repot the ficus plant",
    "what fertilizer suits my tomato plant", "my succulent is getting soft leaves",
    "how much sunlight does the pothos plant need", "water the plants schedule for this week",
]
NEAR = [
    "plan the budget for the power plant project", "send the quarterly report to the board",
    "what is the weather in london", "book a table for dinner on friday",
    "summarize the meeting notes from monday", "plant the idea in the team slack channel",
    "translate this paragraph to french", "find the invoice from the plumber",
    "what time is the train to manchester", "draft an email to the landlord",
]


def _rec(name: str, one_line: str | None = None, description: str | None = None) -> ToolRecord:
    return ToolRecord(
        name=name, description=description or f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=one_line or f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"),
    )


class FakeSage:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[dict] = []

    async def plain_call_with_usage(self, model, system, user, max_tokens, temperature):
        self.calls.append({"model": model, "system": system, "user": user})
        return self.reply, None


def _answer(needed=NEEDED, near=NEAR) -> str:
    return json.dumps({"needed": needed, "near_misses": near})


@pytest.fixture
async def db(monkeypatch, tmp_path):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOW))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    for mod in (agenda_mod, controls, trace):
        monkeypatch.setattr(mod, "get_db_client", lambda d=d: d)
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    monkeypatch.setattr(settings, "app_timezone", "UTC")
    monkeypatch.setattr(settings, "tier_profiles_enabled", False)
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "sage_model", "test/sage-model")
    monkeypatch.setattr(settings, "model_stack_index", 0)
    monkeypatch.setattr(striatum_store, "_model", None)
    monkeypatch.setattr(striatum_store, "_store", None)
    reset_tier_cache()
    controls.reset_cache()
    learn.reset()
    reset_tool_registry()
    for name in ("web_search", "read_file", "write_file"):
        get_tool_registry().register(_rec(name))
    await controls.set_level(2, d)
    yield d
    learn.reset()
    reset_tool_registry()
    controls.reset_cache()
    reset_tier_cache()
    set_clock(Clock())
    await d.close()


async def _model():
    model, store = await learn._model_and_store()
    return model, store


def _x(text: str) -> dict[int, float]:
    return featurize(TurnContext(message=text, requester_role="owner", now=get_clock().now())).values


def _p(model, name: str, text: str) -> float:
    return model.score(_x(text), [name], sample=False)[name].p_mean


async def _rows(db, sql: str, params=None) -> list[dict]:
    return extract_rows(await db.query(sql, params))


# ---- example rows written by learn_turn ------------------------------------------------------


async def test_learn_turn_writes_one_example_row_without_message_text(db):
    turn = StriatumTurn(
        situation=TurnContext(message=_SECRET, requester_role="owner", now=_NOW),
        levels={"web_search": "full", "read_file": "full"}, key="c1",
        calls=[("find_capability", True), ("write_file", True), ("web_search", True)],
    )
    rec = await learn.learn_turn(turn, experience_id="experience:e1")
    assert rec is not None and rec["updates"] == 3
    rows = await _rows(db, "SELECT * FROM striatum_example")
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "turn" and row["imagined"] is False and row["is_miss"] is True
    assert row["calls"] == ["write_file", "web_search"] and row["calls_ok"] == [True, True]
    assert {lb["tool"]: lb["outcome"] for lb in row["labels"]} == {
        "write_file": "miss", "web_search": "success", "read_file": "unused"}
    assert row["day"] == "2026-12-09" and row["experience_id"] == "experience:e1"
    assert len(row["keys"]) == len(row["vals"]) > 0
    assert "4242" not in repr(row) and "bank" not in repr(row)

    # A later correction is stored too, so the replay teaches the correction.
    await learn.on_outcome("experience:e1", "negative")
    row = (await _rows(db, "SELECT * FROM striatum_example"))[0]
    out = {lb["tool"]: (lb["outcome"], lb["label"]) for lb in row["labels"]}
    assert out["web_search"] == ("corrected", settings.striatum_label_failed)
    assert out["write_file"] == ("corrected", settings.striatum_label_failed)
    assert out["read_file"] == ("unused", settings.striatum_label_unused)


async def test_guest_or_unlabelled_turns_write_no_row(db):
    guest = StriatumTurn(situation=TurnContext(message="hi"), levels={"web_search": "full"}, key="c1",
                         requester_role="guest", calls=[("web_search", True)])
    await learn.learn_turn(guest)
    quiet = StriatumTurn(situation=TurnContext(message="hi"), levels={"web_search": "stub"}, key="c1")
    await learn.learn_turn(quiet)
    assert await _rows(db, "SELECT * FROM striatum_example") == []


# ---- 1. replay -------------------------------------------------------------------------------


async def test_replay_applies_the_days_turns_once_and_misses_weigh_double(db):
    model, store = await _model()
    model.ensure_channel("alpha", ChannelDescriptor(), _NOW)
    model.ensure_channel("beta", ChannelDescriptor(), _NOW)
    x = _x("compare the two quarterly spreadsheets")
    base_alpha, base_beta = _p(model, "alpha", "compare the two quarterly spreadsheets"), \
        _p(model, "beta", "compare the two quarterly spreadsheets")
    assert base_alpha == pytest.approx(base_beta)
    miss = Label("alpha", "absent", "miss", 1.0, settings.striatum_miss_lr_scale, "find_capability")
    hit = Label("beta", "full", "success", 1.0, 1.0)
    await examples.record_turn(x, [miss, hit], [("alpha", True), ("beta", True)],
                               now=_NOW - timedelta(hours=2), db=db)
    # Outside the replay window (not the day's) and past retention (deleted).
    await examples.record_turn(x, [hit], [("beta", True)], now=_NOW - timedelta(hours=30), db=db)
    await examples.record_turn(x, [hit], [("beta", True)], now=_NOW - timedelta(days=40), db=db)
    before = model.total_updates

    out = await dream.replay(model, store, now=_NOW, db=db)
    assert out == {"turns": 1, "updates": 2, "misses": 1}
    assert model.total_updates == before + 2
    assert model.channels["alpha"].n_updates == 1 and model.channels["beta"].n_updates == 1
    gain_alpha = _p(model, "alpha", "compare the two quarterly spreadsheets") - base_alpha
    gain_beta = _p(model, "beta", "compare the two quarterly spreadsheets") - base_beta
    assert gain_alpha > gain_beta > 0  # same label, the miss at double rate learns more

    # Saved: a reload sees the replayed updates.
    reloaded = await striatum_store.StriatumStore(db).load()
    assert reloaded.channels["alpha"].n_updates == 1

    rows = await _rows(db, "SELECT * FROM striatum_example ORDER BY created_at")
    assert len(rows) == 2  # the 40-day-old row was pruned
    assert rows[0].get("replayed_at") is None and rows[1].get("replayed_at") is not None

    # Each turn is replayed once.
    again = await dream.replay(model, store, now=_NOW + timedelta(hours=6), db=db)
    assert again["turns"] == 0 and model.total_updates == before + 2


# ---- 2. imagination warm-up --------------------------------------------------------------------


async def test_new_tool_is_imagined_tagged_trained_at_half_rate_and_scored_sensibly(db):
    model, store = await _model()
    sage = FakeSage(_answer())
    # First dream: a baseline of the existing tools, no Sage call.
    first = await dream.imagine(model, store, sage, now=_NOW, db=db)
    assert first == {"tools": {}, "waiting": 0} and sage.calls == []
    assert len(await _rows(db, "SELECT * FROM striatum_imagined")) == 3

    # A skill created the next day.
    get_tool_registry().register(_rec("plant_care", "care for house plants",
                                      "Watering and care advice for house plants."))
    # The channel as the turn path creates it (innate wiring from its descriptor).
    model.ensure_channel("plant_care", descriptor_for_tool(get_tool_registry().get("plant_care")), _NOW)
    # Both share the innate word "plant", so before the warm-up they score the same.
    q_needed, q_near = "should I water the fern plant this week", "the power plant budget meeting is friday"
    before_needed = _p(model, "plant_care", q_needed)
    before_near = _p(model, "plant_care", q_near)

    out = await dream.imagine(model, store, sage, now=_NOW + timedelta(days=1), db=db)
    assert out["tools"]["plant_care"]["needed"] == 10 and out["tools"]["plant_care"]["near_misses"] == 10
    assert out["tools"]["plant_care"]["updates"] == 20
    assert len(sage.calls) == 1
    call = sage.calls[0]
    assert call["model"] == "test/sage-model" and "plant_care" in call["user"]
    assert '"needed"' in call["system"]

    # Stored tagged imagined, with the half rate, deletable.
    rows = await examples.imagined_examples("plant_care", db=db)
    assert len(rows) == 20 and all(r["imagined"] is True and r["kind"] == "imagined" for r in rows)
    assert {r["labels"][0]["lr"] for r in rows} == {settings.striatum_imagine_lr_scale} == {0.5}
    assert sorted({r["labels"][0]["outcome"] for r in rows}) == ["near_miss", "needed"]
    assert model.channels["plant_care"].n_updates == 20

    # Scored sensibly the morning after: up where it is needed, down on a near miss.
    after_needed, after_near = _p(model, "plant_care", q_needed), _p(model, "plant_care", q_near)
    assert after_needed > before_needed and after_near < before_near
    assert before_needed == pytest.approx(before_near) and after_needed > after_near
    assert _p(model, "plant_care", "email the landlord about rent") < after_near
    reloaded = await striatum_store.StriatumStore(db).load()
    assert reloaded.channels["plant_care"].n_updates == 20

    # Next dream: nothing new, no call.
    await dream.imagine(model, store, sage, now=_NOW + timedelta(days=2), db=db)
    assert len(sage.calls) == 1

    # A change to the skill warms it up again and replaces its imagined rows.
    reset_tool_registry()
    get_tool_registry().register(_rec("plant_care", "care for house plants and gardens",
                                      "Watering and care advice for plants."))
    for name in ("web_search", "read_file", "write_file"):
        get_tool_registry().register(_rec(name))
    await dream.imagine(model, store, sage, now=_NOW + timedelta(days=3), db=db)
    assert len(sage.calls) == 2
    assert len(await examples.imagined_examples("plant_care", db=db)) == 20

    await examples.delete_imagined("plant_care", db=db)
    assert await examples.imagined_examples(db=db) == []


async def test_imagined_examples_train_at_half_the_full_rate(db, monkeypatch):
    """Same examples, two channels with the same descriptor-free start: the half-rate one moves less."""
    model, store = await _model()
    model.ensure_channel("half", ChannelDescriptor(), _NOW)
    model.ensure_channel("full", ChannelDescriptor(), _NOW)
    xs = [dream.imagined_vector(t, _NOW) for t in NEEDED]
    q = "should I water the fern this week"
    base = _p(model, "half", q)
    await learn._apply(model, store, [("half", x, 1.0, settings.striatum_imagine_lr_scale) for x in xs], _NOW)
    await learn._apply(model, store, [("full", x, 1.0, 1.0) for x in xs], _NOW)
    assert base < _p(model, "half", q) < _p(model, "full", q)
    # Imagined vectors carry no clock, emotion, goal or route features.
    names = featurize(TurnContext(message=NEEDED[0], requester_role="owner", now=_NOW)).names
    kept = {names[h] for h in xs[0]}
    assert not any(n.startswith(("hour:", "dow:", "emo:", "g:", "route:", "rt:")) for n in kept)
    assert "role:owner" in kept and "bias" in kept


async def test_refused_gate_makes_no_call_and_the_tool_waits(db, monkeypatch):
    model, store = await _model()
    sage = FakeSage(_answer())
    await dream.imagine(model, store, sage, now=_NOW, db=db)  # baseline
    get_tool_registry().register(_rec("plant_care"))
    monkeypatch.setattr(settings, "autonomy_enabled", False)
    out = await dream.imagine(model, store, sage, now=_NOW, db=db)
    assert out["tools"]["plant_care"] == "refused:autonomy_disabled" and sage.calls == []
    traces = await _rows(db, "SELECT * FROM autonomy_trace WHERE action = 'initiate:sage_call'")
    assert len(traces) == 1 and traces[0]["allowed"] is False and traces[0]["refs"] == ["tool:plant_care"]
    assert await examples.imagined_examples(db=db) == []
    # Allowed again later: the tool was not marked, so it is warmed up then.
    monkeypatch.setattr(settings, "autonomy_enabled", True)
    out = await dream.imagine(model, store, sage, now=_NOW, db=db)
    assert isinstance(out["tools"]["plant_care"], dict) and len(sage.calls) == 1


@pytest.mark.parametrize("reply", [
    "Sure! Here are some situations: water the plant",
    json.dumps({"needed": NEEDED}),
    json.dumps({"needed": NEEDED, "near_misses": "not a list"}),
    json.dumps({"needed": NEEDED, "near_misses": [1, 2]}),
    json.dumps({"needed": [], "near_misses": NEAR}),
    "prefix " + _answer(),
])
async def test_malformed_answer_is_skipped(db, reply):
    model, store = await _model()
    sage = FakeSage(reply)
    await dream.imagine(model, store, sage, now=_NOW, db=db)  # baseline
    get_tool_registry().register(_rec("plant_care"))
    out = await dream.imagine(model, store, sage, now=_NOW, db=db)
    assert out["tools"]["plant_care"] == "malformed" and len(sage.calls) == 1
    assert await examples.imagined_examples(db=db) == []
    assert not model.has_channel("plant_care") or model.channels["plant_care"].n_updates == 0


def test_strict_parse_accepts_a_fenced_object_and_caps_counts(monkeypatch):
    monkeypatch.setattr(settings, "striatum_imagine_count", 3)
    parsed = dream.parse_situations("```json\n" + _answer() + "\n```")
    assert parsed is not None and len(parsed[0]) == 3 and len(parsed[1]) == 3


async def test_imagination_respects_the_per_dream_cap(db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_imagine_max_per_dream", 1)
    model, store = await _model()
    sage = FakeSage(_answer())
    await dream.imagine(model, store, sage, now=_NOW, db=db)
    get_tool_registry().register(_rec("plant_care"))
    get_tool_registry().register(_rec("pet_care"))
    out = await dream.imagine(model, store, sage, now=_NOW, db=db)
    assert list(out["tools"]) == ["pet_care"] and out["waiting"] == 1 and len(sage.calls) == 1


# ---- 3. habit candidates -----------------------------------------------------------------------


def test_mining_finds_a_planted_sequence_and_drops_its_parts():
    planted = ["web_search", "read_file", "write_file"]
    turns = [["memory_search", *planted] for _ in range(5)]
    turns += [["web_search", "web_search", "read_file", "find_capability", "write_file"]]  # collapsed
    turns += [["read_file", "web_search"]] * 4  # four times only
    got = dream.mine_sequences(turns, 5, 2, 4)
    assert got[0] == (("web_search", "read_file", "write_file"), 6)
    assert (("web_search", "read_file"), 6) not in got  # inside the longer one, as often
    assert all(g != ("read_file", "web_search") for g, _ in got)
    assert (("memory_search", "web_search", "read_file", "write_file"), 5) in got


async def test_habit_candidate_goes_on_the_agenda_once_and_creates_no_skill(db):
    seq = [("web_search", True), ("read_file", True), ("write_file", True)]
    for i in range(5):
        await examples.record_turn({1: 1.0}, [Label("web_search", "full", "success", 1.0, 1.0)], seq,
                                   now=_NOW - timedelta(days=i + 1), db=db)
    # A failed call breaks the sequence; old turns are outside the 14-day window.
    await examples.record_turn({1: 1.0}, [], [("web_search", True), ("read_file", False)], now=_NOW, db=db)
    for i in range(5):
        await examples.record_turn({1: 1.0}, [], [("read_file", True), ("web_search", True)],
                                   now=_NOW - timedelta(days=20 + i), db=db)

    skills_before = len(await _rows(db, "SELECT id FROM skill"))
    out = await dream.habits(now=_NOW, db=db)
    assert [p["sequence"] for p in out["proposed"]] == [["web_search", "read_file", "write_file"]]
    items = await agenda_mod.AgendaService(db).list()
    assert len(items) == 1
    item = items[0]
    assert item.kind == "question_for_you" and item.source == "striatum_habit"
    assert item.refs[0].startswith("striatum_habit:")
    assert item.refs[1:] == ["tool:web_search", "tool:read_file", "tool:write_file"]
    assert "approve" in item.content
    habit = (await _rows(db, "SELECT * FROM striatum_habit"))[0]
    assert habit["agenda_item"] == item.id and habit["count"] == 5
    gate = await _rows(db, "SELECT * FROM autonomy_trace WHERE action = 'initiate:question_for_you'")
    assert len(gate) == 1 and gate[0]["allowed"] is True
    assert len(await _rows(db, "SELECT id FROM skill")) == skills_before
    assert await _rows(db, "SELECT id FROM skill_doc") == []

    # Proposed at most once.
    again = await dream.habits(now=_NOW + timedelta(hours=6), db=db)
    assert again["proposed"] == [] and len(await agenda_mod.AgendaService(db).list()) == 1


async def test_refused_habit_is_not_persisted(db, monkeypatch):
    for i in range(5):
        await examples.record_turn({1: 1.0}, [], [("web_search", True), ("read_file", True)],
                                   now=_NOW - timedelta(days=i), db=db)
    await controls.set_level(1, db)
    out = await dream.habits(now=_NOW, db=db)
    assert out["proposed"] == [] and len(out["refused"]) == 1
    assert await agenda_mod.AgendaService(db).list() == []
    assert await _rows(db, "SELECT * FROM striatum_habit") == []


# ---- the dreaming cycle ----------------------------------------------------------------------


async def test_dream_cycle_runs_the_steps_only_when_striatum_is_not_off(db, monkeypatch):
    calls = []

    async def fake_run(layers, *, db=None, now=None):
        calls.append(db)
        raise RuntimeError("boom")

    monkeypatch.setattr(dream, "run_dream", fake_run)
    engine = _build_dreaming(db)
    monkeypatch.setattr(settings, "striatum_mode", "off")
    await engine.enter_rem_sleep()
    assert calls == []
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    report = await engine.enter_rem_sleep()  # the error does not break the dream
    assert calls == [db] and report is not None


async def test_run_dream_end_to_end_and_off_does_nothing(db, monkeypatch):
    x = _x("search the web for the train times")
    await examples.record_turn(x, [Label("web_search", "full", "success", 1.0, 1.0)], [("web_search", True)],
                               now=_NOW - timedelta(hours=1), db=db)
    monkeypatch.setattr(settings, "striatum_mode", "off")
    assert await dream.run_dream(FakeSage(_answer()), db=db) == {}
    assert (await _rows(db, "SELECT * FROM striatum_example"))[0].get("replayed_at") is None

    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    out = await dream.run_dream(FakeSage(_answer()), db=db)
    assert out["replay"]["updates"] == 1
    assert out["imagine"] == {"tools": {}, "waiting": 0}  # first run: baseline
    assert out["habits"]["proposed"] == []


async def test_a_failing_step_does_not_stop_the_others(db, monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(dream, "replay", broken)
    out = await dream.run_dream(FakeSage(_answer()), db=db)
    assert out["replay"] == {"error": "RuntimeError"}
    assert "tools" in out["imagine"] and "proposed" in out["habits"]


async def test_dream_without_model_layers_makes_no_call(db):
    model, store = await _model()
    await dream.imagine(model, store, None, now=_NOW, db=db)  # baseline
    get_tool_registry().register(_rec("plant_care"))
    out = await dream.imagine(model, store, None, now=_NOW, db=db)
    assert out == {"tools": {}, "waiting": 1, "skipped": "no_model_layers"}
    assert await _rows(db, "SELECT * FROM autonomy_trace") == []
