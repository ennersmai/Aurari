"""P2-23: Striatum store against the real schema (EmbeddedSurrealDB).

Reload gives identical predictions; concurrent update batches are serialised by
the single writer; removed channels and surplus shards are deleted; a hash
space change starts empty; boot loading is off by default.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.striatum import store as striatum_store
from aura.engines.striatum.features import TurnContext, featurize, featurize_descriptor
from aura.engines.striatum.model import StriatumModel
from aura.engines.striatum.store import StriatumStore
from tests.scenarios.runner import EmbeddedSurrealDB

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
MESSAGES = [
    "what is the weather in Berlin tomorrow",
    "the build failed again, can you fix it",
    "write me a poem about autumn",
    "compile the project and run the tests",
    "will it rain this weekend in Lisbon",
]


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(T0))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    yield d
    set_clock(Clock())
    await d.close()


def _x(i: int, recent=()):
    return featurize(TurnContext(message=MESSAGES[i % len(MESSAGES)], recent_tools=list(recent), route="act", now=T0))


def _trained() -> StriatumModel:
    m = StriatumModel(seed=1)
    m.ensure_channel("weather_lookup", featurize_descriptor("weather_lookup", "forecast service", ["meteo"]), T0)
    m.ensure_channel("fix_build", featurize_descriptor("fix_build", "repair a broken build", ["code"]), T0)
    m.ensure_channel("write_poem", featurize_descriptor("write_poem", "creative writing"), T0)
    for i in range(40):
        now = T0 + timedelta(minutes=5 * i)
        m.update_batch([
            ("weather_lookup", _x(i), 1.0 if i % 5 in (0, 4) else 0.1, 1.0),
            ("fix_build", _x(i, [("compile_code", i % 2 == 0)]), 1.0 if i % 5 == 1 else 0.1, 2.0 if i % 7 == 0 else 1.0),
            ("write_poem", _x(i), 0.0 if i % 5 != 2 else 1.0, 0.5),
        ], now=now)
    return m


def _scores(m: StriatumModel, when: datetime):
    out = []
    for i in range(len(MESSAGES)):
        x = _x(i, [("compile_code", False)])
        out.append(m.score(x, sample=False, now=when))
        out.append(m.score(x, rng=np.random.default_rng(i), now=when))
    return out


async def test_reload_gives_identical_predictions(db):
    m = _trained()
    store = StriatumStore(db)
    n_ops = await store.save(m)
    assert n_ops == 3 + settings.striatum_shared_shards + 2  # channels, shards, shard trim, meta
    assert not m.dirty_channels and not m.shared_dirty

    loaded = await StriatumStore(db).load()
    assert sorted(loaded.channels) == sorted(m.channels)
    assert loaded.total_updates == m.total_updates == 120
    for name, ch in m.channels.items():
        lc = loaded.channels[name]
        for attr in ("keys", "dev", "ev", "grad2", "prior", "desc_keys", "desc_vals"):
            assert np.array_equal(getattr(ch, attr), getattr(lc, attr)), (name, attr)
        assert lc.last_decay_at == ch.last_decay_at and lc.n_updates == ch.n_updates
        assert lc.desc_names == ch.desc_names
    assert np.array_equal(loaded.shared.keys, m.shared.keys)
    assert np.array_equal(loaded.shared.w, m.shared.w)
    for when in (T0 + timedelta(hours=4), T0 + timedelta(days=45)):
        assert _scores(loaded, when) == _scores(m, when)

    # Rows are what the schema says: one per channel, typed datetimes, a meta row.
    rows = extract_rows(await db.query("SELECT channel, n_features, version, last_decay_at FROM striatum_channel"))
    assert sorted(r["channel"] for r in rows) == sorted(m.channels)
    assert all(isinstance(r["last_decay_at"], datetime) for r in rows)
    meta = extract_rows(await db.query("SELECT * FROM striatum_meta"))
    assert meta[0]["total_updates"] == 120 and meta[0]["hash_bits"] == settings.striatum_hash_bits


async def test_concurrent_update_batches_are_serialised(db):
    m = _trained()
    store = StriatumStore(db)
    await store.save(m)
    v_before = m.channels["weather_lookup"].version
    later = T0 + timedelta(hours=6)
    batch_a = [("weather_lookup", _x(i), 1.0, 1.0) for i in range(10)]
    batch_b = [("fix_build", _x(i, [("compile_code", False)]), 1.0, 1.0) for i in range(10)]
    batch_c = [("weather_lookup", _x(i), 0.1, 1.0) for i in range(10)]
    await asyncio.gather(
        store.update_and_save(m, batch_a, now=later),
        store.update_and_save(m, batch_b, now=later),
        store.update_and_save(m, batch_c, now=later),
    )
    assert m.total_updates == 150
    assert m.channels["weather_lookup"].version == v_before + 20
    loaded = await StriatumStore(db).load()
    assert loaded.total_updates == 150
    assert _scores(loaded, later) == _scores(m, later)
    rows = extract_rows(await db.query(
        "SELECT version FROM striatum_channel WHERE channel = $c", {"c": "weather_lookup"}
    ))
    assert rows == [{"version": v_before + 20}]


async def test_removed_channel_and_surplus_shards_are_deleted(db, monkeypatch):
    monkeypatch.setattr(settings, "striatum_shared_shards", 4)
    m = _trained()
    store = StriatumStore(db)
    await store.save(m)
    assert len(extract_rows(await db.query("SELECT shard FROM striatum_shared"))) == 4
    monkeypatch.setattr(settings, "striatum_shared_shards", 2)
    m.remove_channel("write_poem")
    m.update("weather_lookup", _x(0), 1.0, now=T0 + timedelta(hours=8))
    await store.save(m)
    shards = extract_rows(await db.query("SELECT shard FROM striatum_shared"))
    assert sorted(r["shard"] for r in shards) == [0, 1]
    names = extract_rows(await db.query("SELECT channel FROM striatum_channel"))
    assert sorted(r["channel"] for r in names) == ["fix_build", "weather_lookup"]
    loaded = await StriatumStore(db).load()
    assert np.array_equal(loaded.shared.keys, m.shared.keys)
    assert _scores(loaded, T0 + timedelta(hours=9)) == _scores(m, T0 + timedelta(hours=9))


async def test_hash_space_change_starts_empty(db, monkeypatch):
    await StriatumStore(db).save(_trained())
    monkeypatch.setattr(settings, "striatum_hash_bits", 16)
    loaded = await StriatumStore(db).load()
    assert loaded.channels == {} and loaded.total_updates == 0 and loaded.hash_bits == 16


async def test_boot_load_follows_striatum_mode(db, monkeypatch):
    await StriatumStore(db).save(_trained())
    monkeypatch.setattr(striatum_store, "_model", None)
    monkeypatch.setattr(striatum_store, "_store", None)
    # P2-25: shadow is the default (never on).
    assert type(settings).model_fields["striatum_mode"].default == "shadow"
    monkeypatch.setattr(settings, "striatum_mode", "off")
    assert await striatum_store.load_on_boot() is None and striatum_store.get_model() is None
    monkeypatch.setattr(settings, "striatum_mode", "shadow")
    model = await striatum_store.load_on_boot()
    assert model is striatum_store.get_model()
    assert sorted(model.channels) == ["fix_build", "weather_lookup", "write_poem"]
