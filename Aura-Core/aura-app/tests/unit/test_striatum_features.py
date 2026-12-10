"""P2-22: Striatum featurizer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.striatum.features import (
    TurnContext,
    descriptor_for_tool,
    featurize,
    featurize_descriptor,
    hash_name,
)
from aura.executor.tool_registry import ToolRecord

NOW = datetime(2026, 12, 12, 14, 30, tzinfo=timezone.utc)  # a Saturday

CTX = dict(
    message="What is the weather in Berlin tomorrow? Please check the forecast.",
    entities=["Berlin", "Anna"],
    goal_ids=["goal:abc"],
    recent_tools=[("web_search", True), ("read_file", False)],
    route="act",
    stakes=0.8,
    emotion_deviation={"joy": 0.3, "fear": -0.2, "trust": 0.06, "anger": 0.01},
    venue="web",
    requester_role="owner",
    now=NOW,
)


@pytest.fixture(autouse=True)
def _clock():
    yield
    set_clock(Clock())


def names(fv):
    return set(fv.names.values())


def test_features_cover_every_signal():
    fv = featurize(TurnContext(**CTX))
    n = names(fv)
    assert {"bias", "route:act", "stakes:high", "role:owner", "venue:web", "hour:12", "dow:weekend"} <= n
    assert {"emo:joy:high", "emo:fear:low", "emo:trust:mid"} <= n and "emo:anger:mid" not in n
    assert {"last:read_file:fail", "rt:web_search", "rt:read_file", "seq:web_search>read_file"} <= n
    assert {"g:goal:abc", "e:berlin", "e:anna", "w:weather", "w:forecast", "b:weather_berlin"} <= n
    assert "w:the" not in n  # stop word
    assert set(fv.values) == set(fv.names)
    assert all(0 <= h < (1 << settings.striatum_hash_bits) for h in fv.values)


def test_emotion_top_n_and_stakes_buckets():
    dev = {"a": 0.5, "b": -0.4, "c": 0.3, "d": 0.2}
    n = names(featurize(TurnContext(emotion_deviation=dev, now=NOW)))
    assert {x for x in n if x.startswith("emo:")} == {"emo:a:high", "emo:b:low", "emo:c:high"}
    for st, b in [(0.0, "low"), (0.5, "mid"), (0.67, "high")]:
        assert f"stakes:{b}" in names(featurize(TurnContext(stakes=st, now=NOW)))
    assert not any(x.startswith("stakes:") for x in names(featurize(TurnContext(now=NOW))))


def test_time_comes_from_clock_or_argument():
    set_clock(FakeClock(datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)))
    n = names(featurize(TurnContext(message="hi there")))
    assert {"hour:0", "dow:weekday"} <= n
    assert {"hour:12", "dow:weekend"} <= names(featurize(TurnContext(now=NOW)))


def test_caps_come_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "striatum_max_words", 5)
    monkeypatch.setattr(settings, "striatum_max_entities", 1)
    monkeypatch.setattr(settings, "striatum_recent_tools", 1)
    msg = " ".join(f"word{i}" for i in range(50))
    fv = featurize(TurnContext(message=msg, entities=["x1", "x2"], recent_tools=[("a", True), ("b", True)], now=NOW))
    n = names(fv)
    assert len([x for x in n if x.startswith("w:")]) == 5
    assert len([x for x in n if x.startswith("b:")]) == 5
    assert len([x for x in n if x.startswith("e:")]) == 1
    assert "rt:b" in n and "rt:a" not in n and not any(x.startswith("seq:") for x in n)
    monkeypatch.setattr(settings, "striatum_hash_bits", 10)
    assert all(h < 1024 for h in featurize(TurnContext(message=msg, now=NOW)).values)


def test_deterministic_across_processes():
    code = (
        "import json,sys;from datetime import datetime,timezone;"
        "from aura.engines.striatum.features import TurnContext,featurize;"
        "c=json.loads(sys.argv[1]);c['now']=datetime(2026,12,12,14,30,tzinfo=timezone.utc);"
        "c['recent_tools']=[tuple(t) for t in c['recent_tools']];"
        "print(json.dumps(sorted(featurize(TurnContext(**c)).values)))"
    )
    payload = {k: v for k, v in CTX.items() if k != "now"}
    outs = []
    for seed in ("1", "99"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        r = subprocess.run(
            [sys.executable, "-c", code, json.dumps(payload)], capture_output=True, text=True, env=env, timeout=120
        )
        assert r.returncode == 0, r.stderr
        outs.append(r.stdout.strip().splitlines()[-1])
    assert outs[0] == outs[1]
    assert json.loads(outs[0]) == sorted(featurize(TurnContext(**CTX)).values)


def test_500_word_message_under_2ms():
    import random

    rnd = random.Random(1)
    vocab = [f"term{i}" for i in range(2000)]
    msg = " ".join(rnd.choice(vocab) for _ in range(500))
    ctx = TurnContext(**{**CTX, "message": msg})
    featurize(ctx)  # warm up
    best = min(_time(ctx) for _ in range(20))
    assert best < 0.002, f"{best * 1000:.2f} ms"


def _time(ctx):
    t = time.perf_counter()
    featurize(ctx)
    return time.perf_counter() - t


def test_active_count_in_expected_range():
    msg = " ".join(f"alpha{i}" for i in range(500))
    fv = featurize(TurnContext(**{**CTX, "message": msg}))
    assert 100 <= len(fv) <= 400


def test_trace_record_masks_text_and_keeps_structure(monkeypatch):
    fv = featurize(TurnContext(**CTX))
    rec = fv.to_trace(n=200)
    shown = {t["name"] for t in rec["top"]}
    assert "route:act" in shown and "g:goal:abc" in shown and "emo:joy:high" in shown
    assert not any("weather" in x or "berlin" in x for x in shown)
    assert any(x.startswith("w:#") for x in shown)
    json.dumps(rec)
    # structure ranks before words
    assert fv.to_trace(n=3)["top"][0]["name"] == "route:act"
    monkeypatch.setattr(settings, "striatum_trace_words", True)
    assert "w:weather" in {t["name"] for t in fv.to_trace(n=200)["top"]}


def test_top_by_weights():
    fv = featurize(TurnContext(**CTX))
    h = hash_name("w:weather")
    top = fv.top(1, weights={h: 2.0, hash_name("route:act"): -3.0})
    assert top == [(hash_name("route:act"), -3.0)]


def test_descriptor_words_share_the_situation_space():
    d = featurize_descriptor("get_weather", "get_weather: current weather and forecast for a city", ["read", "http"])
    n = set(d.names.values())
    assert {"dn:get", "dn:weather", "dw:forecast", "dt:read", "dt:http"} <= n
    sit = featurize(TurnContext(message="weather forecast please", now=NOW))
    assert hash_name("w:weather") in d.innate and hash_name("w:forecast") in d.innate
    assert set(d.innate) & set(sit.values) == {hash_name("w:weather"), hash_name("w:forecast")}


def test_descriptor_for_tool_record(monkeypatch):
    rec = ToolRecord(
        name="read_file",
        description="Read a file from disk.",
        input_schema={},
        transport="builtin",
        risk="read",
    )
    d = descriptor_for_tool(rec)
    assert "dn:read" in d.names.values() and "dn:file" in d.names.values()
    monkeypatch.setattr(settings, "striatum_descriptor_max_words", 2)
    assert len([x for x in featurize_descriptor("alpha_tool", "many many other words here").names.values() if x.startswith("dw:")]) == 0
