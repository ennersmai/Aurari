"""P2-23: Striatum model (synthetic worlds, innate wiring, NoGo, decay, safety, speed)."""

from __future__ import annotations

import math
import random
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.striatum.features import TurnContext, featurize, featurize_descriptor, hash_name
from aura.engines.striatum.model import StriatumModel

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
VOCAB = [f"word{i}" for i in range(300)]


@pytest.fixture(autouse=True)
def _clock():
    set_clock(FakeClock(T0))
    yield
    set_clock(Clock())


class World:
    """Random messages; tool A ("weather_lookup") is used when "weather" appears,
    tool B ("fix_build") right after tool C ("compile_code") failed."""

    def __init__(self, seed: int) -> None:
        self.rnd = random.Random(seed)

    def turn(self, i: int, weather: bool | None = None, c_fail: bool | None = None, extra: str = ""):
        r = self.rnd
        words = r.sample(VOCAB, r.randint(6, 14))
        weather = r.random() < 0.3 if weather is None else weather
        if weather:
            words.insert(r.randrange(len(words) + 1), "weather")
        if extra:
            words.insert(r.randrange(len(words) + 1), extra)
        c_fail = r.random() < 0.3 if c_fail is None else c_fail
        recent = [("read_file", True), ("compile_code", not c_fail)]
        ctx = TurnContext(
            message=" ".join(words), recent_tools=recent, route="act", requester_role="owner",
            venue="app", now=T0 + timedelta(minutes=7 * i),
        )
        return featurize(ctx), weather, c_fail


def _model() -> StriatumModel:
    m = StriatumModel(seed=1)
    m.ensure_channel("weather_lookup", featurize_descriptor("weather_lookup", "forecast service"), T0)
    m.ensure_channel("fix_build", featurize_descriptor("fix_build", "repair a broken build"), T0)
    m.ensure_channel("compile_code", featurize_descriptor("compile_code", "compile the project"), T0)
    return m


def _train(m: StriatumModel, world: World, turns: int) -> None:
    for i in range(turns):
        x, weather, c_fail = world.turn(i)
        now = T0 + timedelta(minutes=7 * i)
        m.update("weather_lookup", x, 1.0 if weather else 0.1, now=now)
        m.update("fix_build", x, 1.0 if c_fail else 0.1, now=now)
        m.update("compile_code", x, 1.0 if world.rnd.random() < 0.5 else 0.1, now=now)


def _mean_p(m, world, name, n=60, **kw):
    when = T0 + timedelta(days=1)
    return sum(
        m.score(world.turn(10_000, **kw)[0], [name], sample=False, now=when)[name].p_mean for _ in range(n)
    ) / n


def test_synthetic_world_both_rules_learned_within_200_turns():
    m = _model()
    _train(m, World(7), 200)
    test = World(99)  # fresh messages, never seen in training
    a_yes, a_no = _mean_p(m, test, "weather_lookup", weather=True), _mean_p(m, test, "weather_lookup", weather=False)
    b_yes, b_no = _mean_p(m, test, "fix_build", c_fail=True), _mean_p(m, test, "fix_build", c_fail=False)
    assert a_yes > 0.65 and a_no < 0.3, (a_yes, a_no)
    assert b_yes > 0.65 and b_no < 0.3, (b_yes, b_no)
    # The rule is carried by the right features.
    top_a = [h for h, _ in m.explain("weather_lookup", test.turn(0, weather=True)[0], n=1)]
    assert top_a == [hash_name("w:weather")]
    assert m.total_updates == 600


def test_new_channel_with_matching_descriptor_scores_above_random_on_turn_one():
    m = StriatumModel(seed=1)
    m.ensure_channel("weather_lookup", featurize_descriptor("weather_lookup", "weather forecast for a city"), T0)
    m.ensure_channel("send_email", featurize_descriptor("send_email", "send an email message"), T0)
    x = featurize(TurnContext(message="what is the weather forecast in Berlin", now=T0))
    s = m.score(x, sample=False, now=T0)
    assert s["weather_lookup"].n_updates == 0
    assert s["weather_lookup"].p_mean > 0.5
    assert s["weather_lookup"].p_mean > s["send_email"].p_mean + 0.3
    # High variance: a new channel's Thompson samples spread out, so it gets tried.
    rng = np.random.default_rng(3)
    samples = [m.score(x, ["send_email"], rng=rng, now=T0)["send_email"].p for _ in range(200)]
    assert max(samples) > 0.5 > min(samples)


def test_shared_matrix_transfers_to_a_new_channel_with_similar_tags():
    m = StriatumModel(seed=1)
    m.ensure_channel("weather_lookup", featurize_descriptor("weather_lookup", "forecast service", ["meteo"]), T0)
    world = World(5)
    for i in range(200):
        x, weather, _ = world.turn(i)
        m.update("weather_lookup", x, 1.0 if weather else 0.1, now=T0 + timedelta(minutes=7 * i))
    when = T0 + timedelta(days=1)
    m.ensure_channel("rain_radar", featurize_descriptor("rain_radar", "radar images", ["meteo"]), when)
    m.ensure_channel("stock_quote", featurize_descriptor("stock_quote", "share prices", ["finance"]), when)
    x = World(11).turn(0, weather=True)[0]
    s = m.score(x, sample=False, now=when)
    assert s["rain_radar"].z_mean > s["stock_quote"].z_mean + 0.1


def test_nogo_learned_for_context_where_tool_is_always_unused():
    m = StriatumModel(seed=1)
    m.ensure_channel("draw_chart", featurize_descriptor("draw_chart", "plot data"), T0)
    world = World(3)
    for i in range(300):
        poem = world.rnd.random() < 0.4
        x = world.turn(i, extra="poem" if poem else "")[0]
        label = 0.1 if poem else (1.0 if world.rnd.random() < 0.6 else 0.1)
        m.update("draw_chart", x, label, now=T0 + timedelta(minutes=7 * i))
    ch = m.channels["draw_chart"]
    i = int(np.searchsorted(ch.keys, hash_name("w:poem")))
    assert ch.keys[i] == hash_name("w:poem") and ch.prior[i] + ch.dev[i] < -0.3
    test = World(42)
    when = T0 + timedelta(days=1)
    p_poem = np.mean([m.score(test.turn(0, extra="poem")[0], sample=False, now=when)["draw_chart"].p_mean for _ in range(40)])
    p_other = np.mean([m.score(test.turn(0)[0], sample=False, now=when)["draw_chart"].p_mean for _ in range(40)])
    assert p_poem < 0.3 < p_other


def test_deterministic_given_the_same_inputs():
    m1, m2 = _model(), _model()
    _train(m1, World(7), 50)
    _train(m2, World(7), 50)
    x = World(1).turn(0, weather=True)[0]
    assert m1.score(x, sample=False) == m2.score(x, sample=False)
    r1, r2 = np.random.default_rng(5), np.random.default_rng(5)
    assert m1.score(x, rng=r1) == m2.score(x, rng=r2)


def test_decay_toward_prior_with_half_life(monkeypatch):
    monkeypatch.setattr(settings, "striatum_decay_half_life_days", 60.0)
    m = _model()
    _train(m, World(7), 100)
    fresh = _model()
    x = World(1).turn(0, weather=True)[0]
    t1 = T0 + timedelta(minutes=7 * 99)
    z_prior = fresh.score(x, ["weather_lookup"], sample=False, now=t1)["weather_lookup"].z_mean
    z1 = m.score(x, ["weather_lookup"], sample=False, now=t1)["weather_lookup"].z_mean
    z2 = m.score(x, ["weather_lookup"], sample=False, now=t1 + timedelta(days=60))["weather_lookup"].z_mean
    assert abs(z1 - z_prior) > 0.3
    assert z2 - z_prior == pytest.approx(0.5 * (z1 - z_prior), rel=1e-6)
    # Materialising the decay on the next update gives the same numbers.
    ch = m.channels["weather_lookup"]
    dev = ch.dev.copy()
    ch.materialize_decay(t1 + timedelta(days=60))
    assert np.allclose(ch.dev, dev * 0.5, rtol=1e-9)


def test_numerically_safe_and_bounded(monkeypatch):
    m = _model()
    x = World(1).turn(0, weather=True)[0]
    assert m.update("weather_lookup", x, float("nan")) is None
    assert m.update("weather_lookup", x, 1.0, lr_scale=float("inf")) is None
    assert m.update("weather_lookup", {}, 1.0) is None
    assert m.update("unknown", x, 1.0) is None  # no descriptor: not created
    bad = {**x.values, 12345: float("nan"), 777: float("inf")}
    for i in range(3000):
        m.update("weather_lookup", bad, 1.0, lr_scale=1e9, now=T0 + timedelta(seconds=i))
        m.update("fix_build", x, 0.0, lr_scale=4.0, now=T0 + timedelta(seconds=i))
    for ch in m.channels.values():
        for arr in (ch.dev, ch.ev, ch.grad2, ch.prior):
            assert np.isfinite(arr).all()
        mean = ch.prior + ch.dev
        assert np.abs(mean).max() <= settings.striatum_weight_max + 1e-12
        var = settings.striatum_prior_var - ch.ev
        assert var.min() >= settings.striatum_var_min - 1e-15 and var.max() <= settings.striatum_prior_var
        assert 12345 not in ch.keys and 777 not in ch.keys
    assert np.abs(m.shared.w).max() <= settings.striatum_shared_weight_max
    s = m.score(x, sample=False)
    assert all(0.0 < v.p < 1.0 and math.isfinite(v.z_std) for v in s.values())
    assert s["weather_lookup"].p_mean > 0.99 and s["fix_build"].p_mean < 0.01


def test_channel_and_shared_caps(monkeypatch):
    monkeypatch.setattr(settings, "striatum_channel_max_features", 32)
    monkeypatch.setattr(settings, "striatum_shared_max_pairs", 200)
    m = _model()
    world = World(2)
    for i in range(100):
        m.update("weather_lookup", world.turn(i)[0], 0.5, now=T0 + timedelta(minutes=i))
        assert m.shared.keys.size <= 250  # a single update prunes above 1.25x the cap
    m.update_batch([("weather_lookup", world.turn(100)[0], 0.5, 1.0)], now=T0 + timedelta(hours=3))
    ch = m.channels["weather_lookup"]
    innate = int((ch.prior != 0).sum())
    assert ch.keys.size <= 32 + innate + 60  # cap, plus protected innate and the last turn's features
    assert np.all(np.diff(ch.keys) > 0)
    assert m.shared.keys.size <= 200 and np.all(np.diff(m.shared.keys) > 0)


def test_descriptor_change_moves_the_innate_prior():
    m = StriatumModel(seed=1)
    m.ensure_channel("tool", featurize_descriptor("tool", "weather forecast"), T0)
    v1 = m.channels["tool"].version
    m.ensure_channel("tool", featurize_descriptor("tool", "weather forecast"), T0)
    assert m.channels["tool"].version == v1  # same descriptor: untouched
    m.ensure_channel("tool", featurize_descriptor("tool", "stock prices"), T0)
    x = featurize(TurnContext(message="weather forecast", now=T0))
    y = featurize(TurnContext(message="stock prices", now=T0))
    assert m.score(y, sample=False)["tool"].p_mean > 0.5 > m.score(x, sample=False)["tool"].p_mean


def _big_model(n_channels=300, feats=500, pairs=60000, seed=0):
    rng = np.random.default_rng(seed)
    m = StriatumModel(seed=1)
    space = 1 << settings.striatum_hash_bits
    for c in range(n_channels):
        ch = m.ensure_channel(f"tool_{c}", featurize_descriptor(f"tool_{c}", f"does thing {c} with data", ["t"]), T0)
        keys = np.unique(np.concatenate([ch.keys, rng.integers(0, space, feats)]))
        pos = ch.positions(keys)
        ch.dev[pos] = rng.normal(0, 0.5, pos.size)
        ch.ev[pos] = rng.uniform(0, settings.striatum_prior_var * 0.9, pos.size)
    dvocab = np.unique(np.concatenate([c.desc_keys for c in m.channels.values()]))
    x = World(1).turn(0, weather=True)[0]
    xk = np.array(sorted(x.values), dtype=np.int64)
    sit = np.concatenate([xk, rng.integers(0, space, 2000)])
    pk = np.unique(rng.choice(sit, pairs) << 32 | rng.choice(dvocab, pairs))
    m.shared.positions(pk)
    m.shared.w[:] = rng.normal(0, 0.3, pk.size)
    m.shared.last_decay_at = T0
    m.compile()
    return m, x


def test_scoring_300_channels_under_1_ms():
    m, x = _big_model()
    big = featurize(TurnContext(message=" ".join(VOCAB[:150]), route="act", now=T0))
    for vec in (x, big):
        m.score(vec)  # warm
        best = min(_timed(lambda v=vec: m.score(v)) for _ in range(30))
        assert len(m.score(vec)) == 300
        assert best < 1e-3, f"{best * 1e3:.3f} ms for {len(vec)} features"


def test_update_batch_time_budget():
    """Post-response budget (300 channels x 500 features, 60k shared pairs, a 300-feature
    turn): about 1 ms per channel update measured, asserted under 3 ms (30 updates under
    90 ms); the recompile after the batch about 20 ms measured, asserted under 100 ms."""
    m, _ = _big_model()
    x = featurize(TurnContext(message=" ".join(VOCAB[:150]), route="act", now=T0))
    items = [(f"tool_{c}", x, 1.0 if c % 3 == 0 else 0.1, 1.0) for c in range(30)]
    best = min(_timed(lambda: m.update_batch(items, now=T0 + timedelta(hours=1))) for _ in range(3))
    assert best < 0.090, f"{best * 1e3:.1f} ms"
    compile_best = min(_timed(m.compile) for _ in range(3))
    assert compile_best < 0.100, f"{compile_best * 1e3:.1f} ms"


def _timed(fn) -> float:
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t
