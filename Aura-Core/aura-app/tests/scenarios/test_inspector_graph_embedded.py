"""Embedded-SurrealDB tests for the Mind Inspector memory constellation (card P2-16).

The real schema is applied by ``EmbeddedSurrealDB``; the endpoint functions are
awaited directly so the DB stays on the test's event loop.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from aura.api.routes import inspector
from aura.db.query_utils import to_record_id
from tests.scenarios.runner import EmbeddedSurrealDB

_T = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
async def db(monkeypatch):
    database = EmbeddedSurrealDB()
    await database.connect()
    monkeypatch.setattr(inspector, "_db", lambda: database)
    yield database
    await database.close()


async def _entity(db, key, name, etype="person"):
    await db.query("CREATE $rid CONTENT $d", {"rid": to_record_id(f"entity:{key}"),
                                              "d": {"name": name, "type": etype, "created_at": _T}})
    return to_record_id(f"entity:{key}")


async def _fact(db, key, content, visibility="owner", **extra):
    data = {"content": content, "kind": "fact", "provenance": "observed", "visibility": visibility,
            "confidence": 0.9, "recorded_at": _T, "valid_from": _T, **extra}
    await db.query("CREATE $rid CONTENT $d", {"rid": to_record_id(f"fact:{key}"), "d": data})
    return to_record_id(f"fact:{key}")


async def _episode(db, key, speaker, venue, text="hello"):
    await db.query("CREATE $rid CONTENT $d", {"rid": to_record_id(f"episode:{key}"), "d": {
        "user_text": text, "aura_text": "hi", "speaker": speaker, "venue": venue, "recorded_at": _T}})
    return to_record_id(f"episode:{key}")


async def _relate(db, a, rel, b):
    await db.query(f"RELATE $a->{rel}->$b", {"a": a, "b": b})


@pytest.fixture
async def world(db):
    owner = await _entity(db, "owner", "Mai")
    pixel = await _entity(db, "pixel", "Pixel", "other")
    guest = await _entity(db, "guest1", "Guest")
    f1 = await _fact(db, "f1", "Pixel eats kibble", use_count=3, pinned=True)
    old = await _fact(db, "old", "Pixel eats fish", valid_to=_T)
    contra = await _fact(db, "contra", "Pixel hates kibble")
    secret = await _fact(db, "secret", "Pixel is the guest's cat", visibility="private:guest1")
    gone = await _fact(db, "gone", "Pixel is a dog", archived=True)
    ep = await _episode(db, "e1", owner, "app", "Pixel eats kibble")
    gep = await _episode(db, "e2", guest, "dm:guest1", "secret chat about Pixel")
    for f in (f1, old, contra, secret, gone):
        await _relate(db, f, "about", pixel)
    await _relate(db, f1, "derived_from", ep)
    await _relate(db, secret, "derived_from", gep)
    await _relate(db, ep, "mentions", pixel)
    await _relate(db, gep, "mentions", pixel)
    await _relate(db, f1, "supersedes", old)
    await _relate(db, contra, "contradicts", f1)
    await _relate(db, f1, "co_used", contra)
    return {"pixel": pixel, "f1": f1}


def _ids(graph):
    return {n["id"] for n in graph["nodes"]}


async def test_shapes_and_edge_directions(db, world):
    g = await inspector.get_graph(focus="pixel", depth=2, types=None)
    ids = _ids(g)
    assert {"entity:pixel", "fact:f1", "fact:old", "fact:contra", "episode:e1"} <= ids
    edges = {(e["source"], e["target"], e["type"]) for e in g["edges"]}
    assert ("fact:f1", "entity:pixel", "about") in edges
    assert ("fact:f1", "episode:e1", "derived_from") in edges
    assert ("episode:e1", "entity:pixel", "mentions") in edges
    assert ("fact:f1", "fact:old", "supersedes") in edges
    assert ("fact:contra", "fact:f1", "contradicts") in edges
    assert any(e[2] == "co_used" for e in edges)
    f1 = next(n for n in g["nodes"] if n["id"] == "fact:f1")
    assert f1["pinned"] is True and f1["use_count"] == 3 and f1["type"] == "fact"
    old = next(n for n in g["nodes"] if n["id"] == "fact:old")
    assert old["valid_to"] is not None
    pixel = next(n for n in g["nodes"] if n["id"] == "entity:pixel")
    assert pixel["entity_type"] == "other" and pixel["label"] == "Pixel"
    assert g["focus"] == ["entity:pixel"] and g["truncated"] is False


async def test_visibility_hides_guest_and_archived(db, world):
    g = await inspector.get_graph(focus="Pixel", depth=3, types=None)
    ids = _ids(g)
    assert "fact:secret" not in ids and "episode:e2" not in ids and "fact:gone" not in ids
    for e in g["edges"]:
        assert "secret" not in e["source"] + e["target"] and "e2" not in e["source"] + e["target"]
    # seeding by record id does not bypass visibility
    g2 = await inspector.get_graph(focus="fact:secret", depth=1, types=None)
    assert g2["nodes"] == [] and g2["edges"] == []
    # default (no focus) view counts only visible facts
    g3 = await inspector.get_graph(focus=None, depth=1, types=None)
    assert "fact:secret" not in _ids(g3)


async def test_focus_by_record_id_depth_and_types(db, world):
    g1 = await inspector.get_graph(focus="fact:f1", depth=1, types=None)
    assert {"fact:f1", "entity:pixel", "episode:e1", "fact:old", "fact:contra"} == _ids(g1)
    only = await inspector.get_graph(focus="pixel", depth=2, types="entity,fact")
    assert {n["type"] for n in only["nodes"]} == {"entity", "fact"}
    assert all(e["type"] in ("about", "supersedes", "contradicts", "co_used") for e in only["edges"])
    with pytest.raises(HTTPException) as exc:
        await inspector.get_graph(focus=None, depth=1, types="entity,bogus")
    assert exc.value.status_code == 400


async def test_cap_is_enforced(db, world, monkeypatch):
    for i in range(30):
        key = f"bulk{i}"
        await _fact(db, key, f"Pixel bulk {i}")
        await _relate(db, to_record_id(f"fact:{key}"), "about", world["pixel"])
    monkeypatch.setattr(inspector, "GRAPH_NODE_CAP", 10)
    g = await inspector.get_graph(focus="pixel", depth=2, types=None)
    assert len(g["nodes"]) == 10 and g["truncated"] is True
    ids = _ids(g)
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])


async def test_actions_pin_correct_forget(db, world, monkeypatch):
    async def fake_embed(text):
        return [0.0] * 768

    monkeypatch.setattr(inspector, "_embed", fake_embed)
    with pytest.raises(HTTPException) as stale:
        await inspector.pin_fact("old", inspector._PinBody(pinned=True))
    assert stale.value.status_code == 409
    await inspector.pin_fact("f1", inspector._PinBody(pinned=True))
    row = (await db.query("SELECT pinned FROM $r", {"r": to_record_id("fact:f1")}))[0]
    assert row["pinned"] is True
    out = await inspector.correct_fact("f1", inspector._CorrectBody(content="Pixel eats salmon"))
    with pytest.raises(HTTPException) as stale:
        await inspector.correct_fact("f1", inspector._CorrectBody(content="another successor"))
    assert stale.value.status_code == 409
    assert len(await db.query("SELECT in FROM supersedes WHERE out = fact:f1")) == 1
    new_id = out["id"]
    old = (await db.query("SELECT valid_to FROM $r", {"r": to_record_id("fact:f1")}))[0]
    assert old["valid_to"] is not None
    g = await inspector.get_graph(focus=new_id, depth=1, types=None)
    edges = {(e["source"], e["target"], e["type"]) for e in g["edges"]}
    assert (new_id, "fact:f1", "supersedes") in edges
    assert (new_id, "entity:pixel", "about") in edges
    await inspector.forget_fact("contra")
    g = await inspector.get_graph(focus="pixel", depth=2, types=None)
    assert "fact:contra" not in _ids(g)
    for fn_args in (("secret",),):
        with pytest.raises(HTTPException) as exc:
            await inspector.forget_fact(*fn_args)
        assert exc.value.status_code == 404
    with pytest.raises(HTTPException):
        await inspector.forget_fact("bad id")
