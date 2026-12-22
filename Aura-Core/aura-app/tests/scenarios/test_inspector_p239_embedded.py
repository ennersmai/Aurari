"""Embedded-DB tests for the P2-39 inspector views: creativity, Striatum, confidence, library.
Real schema; the route functions are called directly."""

from __future__ import annotations

from datetime import timedelta

import pytest

from aura.api.routes import inspector
from aura.clock import get_clock
from aura.db.query_utils import to_record_id
from aura.engines.creativity.lineage import LineageStore
from tests.scenarios.runner import EmbeddedSurrealDB


@pytest.fixture
async def db(monkeypatch):
    database = EmbeddedSurrealDB()
    await database.connect()
    monkeypatch.setattr(inspector, "_db", lambda: database)
    yield database
    await database.close()


async def _create(db, rid, data):
    await db.query("CREATE $rid CONTENT $d", {"rid": to_record_id(rid), "d": data})


async def test_empty_states(db):
    c = await inspector.get_creativity_view(limit=10)
    assert c == {"runs": [], "novelty": [], "lens_yield": [], "yield_by_day": []}
    s = await inspector.get_striatum_view(limit=10, days=None)
    assert s["turns"] == [] and s["daily"] == []
    f = await inspector.get_confidence_view(days=30)
    assert f["skills"] == [] and f["afterthought"]["runs"] == 0
    assert f["afterthought"]["correction_rate"] is None and f["calibration_recorded"] is False
    lib = await inspector.get_library_view(limit=50)
    assert lib["cards"] == [] and lib["domains"] == []


async def test_creativity_tree_dead_seeds_yield_and_novelty(db):
    store = LineageStore(db)
    run_id, seed_ids = await store.create_run("name my cafe", ["the sunny cafe", "morning cup"])
    cands = await store.add_candidates(run_id, [
        {"text": "lantern roasters of dusk", "model": "m1", "lens": "inversion"},
        {"text": "a quiet bell rings", "model": "m2", "lens": "analogy"},
    ])
    await store.finalize(run_id, [{"text": "lantern roasters of dusk", "sources": [cands[0]["id"]]}])
    out = await inspector.get_creativity_view(limit=5)
    run = out["runs"][0]
    assert run["id"] == run_id and run["novelty"] == 1.0
    assert len(run["seeds"]) == 2 and len(run["candidates"]) == 2
    final = run["finals"][0]
    assert final["sources"] == [{"id": cands[0]["id"], "role": "candidate", "model": "m1", "lens": "inversion"}]
    dead = {c["id"]: c["survived"] for c in run["candidates"]}
    assert dead == {cands[0]["id"]: True, cands[1]["id"]: False}
    y = {(r["model"], r["lens"]): (r["offered"], r["survived"], r["rate"]) for r in out["lens_yield"]}
    assert y == {("m1", "inversion"): (1, 1, 1.0), ("m2", "analogy"): (1, 0, 0.0)}
    assert {(r["lens"], r["offered"], r["survived"]) for r in out["yield_by_day"]} == {
        ("inversion", 1, 1), ("analogy", 1, 0)}
    assert out["novelty"][0]["novelty"] == 1.0


def _presence(why_name):
    return {
        "mode": "shadow", "features": {"count": 9, "top": [{"name": "route:chat", "score": 1.0}]},
        "presence": {
            "source": "selector", "fallback": None,
            "selector": {"full": ["web_search"], "stub": []},
            "striatum": {"full": ["web_search"], "stub": ["read_file"]},
            "called": ["web_search"], "scores": {"web_search": [0.9, 0.05], "read_file": [0.3, 0.2],
                                                  "shell": [0.01, 0.01]},
            "why": {"web_search": [{"name": why_name, "contribution": 0.8},
                                   {"name": "route:chat", "contribution": -0.2}]},
            "tokens": {"web_search": [100, 10], "read_file": [80, 8]},
        },
    }


async def test_striatum_channels_levels_features_and_daily(db):
    now = get_clock().now()
    await _create(db, "turn_trace:t1", {"turn_id": "aa11bb22", "started_at": now - timedelta(minutes=5),
                                        "striatum": _presence("w:#1a2b")})
    await _create(db, "turn_trace:t2", {"turn_id": "cc33dd44", "started_at": now - timedelta(minutes=2),
                                        "striatum": {"error": "KeyError"}})
    await _create(db, "turn_trace:t3", {"turn_id": "ee55ff66", "started_at": now - timedelta(minutes=1)})
    out = await inspector.get_striatum_view(limit=10, days=None)
    assert [t["turn_id"] for t in out["turns"]] == ["aa11bb22"]
    ch = {c["name"]: c for c in out["turns"][0]["channels"]}
    assert ch["web_search"]["level"] == "full" and ch["web_search"]["called"] is True
    assert ch["read_file"]["level"] == "stub" and ch["shell"]["level"] == "absent"
    assert ch["web_search"]["p"] == 0.9
    assert [f["name"] for f in ch["web_search"]["top_features"]] == ["w:#1a2b", "route:chat"]
    assert ch["web_search"]["top_features"][1]["contribution"] == -0.2
    assert out["turns"][0]["features"]["top"][0]["name"] == "route:chat"
    day = out["daily"][0]
    assert day["turns"] == 1 and day["sides"]["striatum"]["hit_rate"] == 1.0
    assert day["sides"]["striatum"]["miss_rate"] == 0.0


async def test_afterthought_gate_and_result_count_once(db):
    async def record(i, action, allowed):
        await _create(db, f"autonomy_trace:g{i}", {"source": "afterthought", "action": action,
                      "why": "gate", "at": get_clock().now(), "allowed": allowed})
    await record(1, "initiate:afterthought", True)
    await record(2, "afterthought:posted:correction", True)
    result = (await inspector.get_confidence_view(days=30))["afterthought"]
    assert result["runs"] == 1 and result["correction_rate"] == 1
    await record(3, "initiate:afterthought", False)
    result = (await inspector.get_confidence_view(days=30))["afterthought"]
    assert result["outcomes"] == {"posted correction": 1, "refused": 1}


async def test_confidence_afterthought_rate_and_recorded_confidence(db):
    now = get_clock().now()
    for i, action in enumerate(["afterthought:posted:correction", "afterthought:not_material",
                                "afterthought:posted:risk", "afterthought:not_material"]):
        await _create(db, f"autonomy_trace:a{i}", {"source": "afterthought", "action": action, "why": "x",
                                                  "at": now - timedelta(hours=i), "allowed": True})
    await _create(db, "autonomy_trace:other", {"source": "other", "action": "afterthought:posted:correction",
                                              "why": "x", "at": now, "allowed": True})
    await _create(db, "skill_doc:s1", {"name": "git-flow", "when_to_use": "w", "state": "trusted",
                                      "origin_speaker": "owner", "created_at": now, "updated_at": now})
    await _create(db, "skill_version:v1", {"skill": to_record_id("skill_doc:s1"), "version": 1, "body": "b",
                                          "source": "taught", "attempts": 10, "successes": 9, "created_at": now})
    out = await inspector.get_confidence_view(days=30)
    at = out["afterthought"]
    assert at["runs"] == 4 and at["corrected"] == 1 and at["correction_rate"] == 0.25
    assert at["outcomes"] == {"posted correction": 1, "not_material": 2, "posted risk": 1}
    assert sum(d["runs"] for d in at["by_day"]) == 4
    assert out["skills"][0]["name"] == "git-flow" and out["skills"][0]["attempts"] == 10
    assert 0.5 < out["skills"][0]["lower"] < out["skills"][0]["mean"] <= 1.0
    assert out["calibration_recorded"] is False


async def test_library_cards_sizes_staleness_and_dates(db):
    now = get_clock().now()
    await _create(db, "concept_card:c1", {
        "title": "Rust ownership", "title_key": "rust ownership", "domain_tags": ["rust", "coding"],
        "summary": "SECRET BODY", "confidence": 0.8, "applied_count": 5, "learned_at": now - timedelta(days=40),
        "review_by": now - timedelta(days=3), "last_applied_at": now - timedelta(days=1)})
    await _create(db, "concept_card:c2", {
        "title": "Tea", "title_key": "tea", "learned_at": now - timedelta(days=2),
        "review_by": now + timedelta(days=30)})
    out = await inspector.get_library_view(limit=50)
    assert [c["title"] for c in out["cards"]] == ["Rust ownership", "Tea"]
    c1, c2 = out["cards"]
    assert c1["applied_count"] == 5 and c1["stale"] is True and c1["days_overdue"] == 3
    assert c1["learned_at"] and c1["last_applied_at"] and "summary" not in c1
    assert c2["stale"] is False and c2["applied_count"] == 0 and c2["domains"] == ["untagged"]
    assert {d["domain"]: len(d["cards"]) for d in out["domains"]} == {"coding": 1, "rust": 1, "untagged": 1}
