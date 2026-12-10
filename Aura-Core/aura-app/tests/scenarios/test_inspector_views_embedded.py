"""Embedded-DB tests for the Mind Inspector views (card P2-17): emotion, goals and tasks,
decisions, learning. Real schema; the route functions are called directly."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aura.api.routes import inspector
from aura.clock import get_clock
from aura.db.query_utils import to_record_id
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


def _now():
    return get_clock().now()


async def test_emotion_view_states_events_and_guest_redaction(db):
    now = _now()
    await _create(db, "emotion_state:s1", {
        "timestamp": now - timedelta(minutes=30), "vector": {"joy": 0.6, "calm": 0.4}, "dominant": ["joy"],
        "volatility": 0.1, "description": "warm", "mood": {"valence": 0.3, "arousal": 0.1, "control": 0.0}})
    await _create(db, "emotion_state:old", {
        "timestamp": now - timedelta(hours=90), "vector": {"joy": 0.1}, "dominant": [], "volatility": 0.0,
        "description": "old"})
    base = {"appraisal": {"valence": 0.5}, "impulses": {"joy": 0.2}, "deviation_change": {"joy": 0.2}}
    await _create(db, "emotion_event:e1", {**base, "at": now - timedelta(minutes=20), "kind": "message",
                  "source": "chat", "ref": "episode:abc", "person_id": "owner", "venue": "app",
                  "dominant_change": "joy", "size": 0.2})
    await _create(db, "emotion_event:e2", {**base, "at": now - timedelta(minutes=10), "kind": "message",
                  "source": "discord", "ref": "episode:secret", "person_id": "stranger", "venue": "discord",
                  "size": 0.1, "capped": True})
    out = await inspector.get_emotion_view(hours=24, limit=50)
    assert [s["vector"] for s in out["states"]] == [{"joy": 0.6, "calm": 0.4}]
    assert out["states"][0]["mood"]["valence"] == 0.3
    assert [e["id"] for e in out["events"]] == ["emotion_event:e1", "emotion_event:e2"]
    owner_ev, guest_ev = out["events"]
    assert owner_ev["ref"] == "episode:abc" and owner_ev["guest"] is False
    assert owner_ev["appraisal"] == {"valence": 0.5} and owner_ev["dominant_change"] == "joy"
    assert guest_ev["guest"] is True and guest_ev["ref"] is None and guest_ev["person_id"] is None
    assert guest_ev["capped"] is True
    wide = await inspector.get_emotion_view(hours=168, limit=50)
    assert len(wide["states"]) == 2


async def test_goals_view_tree_checklist_and_progress(db):
    now = _now()
    base = {"description": "d", "goal_type": "user_requested", "origin": "mai_said", "created": now, "updated": now}
    await _create(db, "goal:root", {**base, "name": "Ship it", "status": "active", "stage": "active",
                  "progress": 0.5, "outcome": "shipped", "owner": "mai", "horizon": "week",
                  "first_action": "plan", "done_criteria": ["tests pass"],
                  "origin_link": {"kind": "mai_said", "ref": "episode:1"},
                  "criteria": [{"id": "c1", "name": "tests", "kind": "test_pass", "status": "met",
                                "evidence_ref": "task:9"}, {"id": "c2", "name": "doc", "kind": "file_exists",
                                                           "status": "open"}],
                  "milestones": [{"name": "m1", "status": "done", "evidence_refs": ["task:9"]},
                                 {"name": "m2", "status": "open"}],
                  "evidence": [{"criterion_id": "c1", "ref": "task:9"}]})
    await _create(db, "goal:kid", {**base, "name": "Child", "status": "paused", "stage": "seed",
                  "parent_goal_id": to_record_id("goal:root")})
    out = await inspector.get_goals_view(status=None, limit=50)
    by = {g["id"]: g for g in out["goals"]}
    assert set(by) == {"root", "kid"}
    root = by["root"]
    assert root["stage"] == "active" and root["origin_link"] == {"kind": "mai_said", "ref": "episode:1"}
    assert (root["criteria_met"], root["criteria_total"], root["milestones_done"], root["milestones_total"]) == (1, 2, 1, 2)
    assert root["checklist"]["complete"] is True
    assert root["evidence"] == [{"criterion_id": "c1", "ref": "task:9"}]
    kid = by["kid"]
    assert kid["parent_id"] == "root" and kid["checklist"]["complete"] is False
    assert "outcome" in kid["checklist"]["missing"]
    only = await inspector.get_goals_view(status="paused", limit=50)
    assert [g["id"] for g in only["goals"]] == ["kid"]


async def test_task_graphs_with_nodes_origin_and_spend(db):
    now = _now()
    await _create(db, "task_graph:g1", {"goal": "research x", "status": "running", "budget_usd": 1.0,
                  "budget_minutes": 30, "spent_usd": 0.25, "origin": "autonomous", "created_at": now,
                  "updated_at": now})
    for nid, status, deps in (("n1", "done", []), ("n2", "running", ["n1"])):
        await _create(db, f"task_node:{nid}", {"graph": to_record_id("task_graph:g1"), "node_id": nid,
                      "kind": "research", "brief": "b" * 500, "success_criteria": "s", "depends_on": deps,
                      "status": status, "report": "ok", "created_at": now, "updated_at": now})
    out = await inspector.get_task_graphs_view(limit=10)
    g = out["graphs"][0]
    assert g["id"] == "task_graph:g1" and g["origin"] == "autonomous" and g["spent_usd"] == 0.25
    assert [(n["node_id"], n["status"], n["depends_on"]) for n in g["nodes"]] == [
        ("n1", "done", []), ("n2", "running", ["n1"])]
    assert len(g["nodes"][0]["brief"]) == 300


async def test_decisions_view_turns_autonomy_and_approvals(db):
    now = _now()
    spans = [
        {"name": "l1", "kind": "llm", "start_ms": 0, "attrs": {"intent": "task", "route": "task"}},
        {"name": "tool_selection", "kind": "stage", "start_ms": 5, "attrs": {"offered": 7, "stubs": 3, "striatum": "select_tools"}},
        {"name": "tool", "kind": "tool", "start_ms": 9, "attrs": {"tool": "web_search", "ok": True}},
        {"name": "recall", "kind": "stage", "start_ms": 1, "attrs": {"secret": "x"}},
    ]
    await _create(db, "turn_trace:t1", {"turn_id": "aaaaaaaa", "started_at": now - timedelta(minutes=2), "venue": "app",
                  "requester_role": "owner", "route": "task", "tier": "core", "outcome": "reply", "spans": spans})
    await _create(db, "turn_trace:t2", {"turn_id": "bbbbbbbb", "started_at": now - timedelta(minutes=1), "venue": "discord",
                  "requester_role": "guest", "route": "chat", "tier": "lean", "outcome": "reply", "spans": []})
    await _create(db, "autonomy_trace:a1", {"source": "curiosity", "action": "investigate", "why": "open question",
                  "cost": {"usd": 0.01}, "refs": [], "at": now, "allowed": False})
    await _create(db, "decision:d1", {"kind": "permission", "session_id": "s", "request_id": "r", "action": "write",
                  "resources": ["secret/path"], "risk": "high", "status": "pending", "created_at": now})
    out = await inspector.get_decisions_view(limit=10, before=None)
    assert [t["turn_id"] for t in out["turns"]] == ["bbbbbbbb", "aaaaaaaa"]
    t = out["turns"][1]
    assert t["route"] == "task" and t["tier"] == "core"
    assert t["tools_used"] == [{"tool": "web_search", "ok": True}]
    assert {"span": "l1", "intent": "task", "route": "task"} in t["decisions"]
    assert {"span": "tool_selection", "offered": 7, "stubs": 3, "striatum": "select_tools"} in t["decisions"]
    assert all(d["span"] != "recall" for d in t["decisions"])
    assert out["autonomy"][0]["why"] == "open question" and out["autonomy"][0]["allowed"] is False
    assert out["approvals"][0]["risk"] == "high" and "resources" not in out["approvals"][0]
    older = await inspector.get_decisions_view(limit=10, before=(now - timedelta(seconds=90)).isoformat())
    assert [x["turn_id"] for x in older["turns"]] == ["aaaaaaaa"]


async def test_learning_view_versions_uses_timeline_and_confidence(db):
    now = _now()
    day1, day2 = now - timedelta(days=2), now - timedelta(days=1)
    await _create(db, "skill_doc:s1", {"name": "summarise", "when_to_use": "summaries", "tags": [], "state": "trusted",
                  "active_version": 2, "origin_speaker": "owner", "created_at": day1, "updated_at": now})
    for v, source, att, suc, at in ((1, "taught", 4, 3, day1), (2, "corrected", 2, 2, day2)):
        await _create(db, f"skill_version:v{v}", {"skill": to_record_id("skill_doc:s1"), "version": v, "body": "SECRET BODY",
                      "source": source, "attempts": att, "successes": suc, "created_at": at})
    uses = [(1, "t1", "positive", day1), (1, "t2", "negative", day1), (2, "t3", "positive", day2)]
    for i, (ver, turn, outcome, at) in enumerate(uses):
        await _create(db, f"skill_use:u{i}", {"skill": to_record_id("skill_doc:s1"), "version": ver, "turn_id": turn,
                      "requester_role": "owner", "outcome": outcome, "counted": True, "fact_ids": ["fact:private"],
                      "created_at": at})
    await _create(db, "skill_correction_log:c1", {"skill": to_record_id("skill_doc:s1"), "version": 1, "use_ids": [],
                  "outcome": "corrected", "new_version": 2, "corrected_at": day2})
    await _create(db, "insight:i1", {"insight_id": "i1", "content": "private words", "domain": "code", "confidence": 0.8,
                  "confidence_history": [{"c": 0.5}, {"c": 0.8}]})
    out = await inspector.get_learning_view(uses_per_skill=50, limit=50)
    s = out["skills"][0]
    assert s["name"] == "summarise" and s["id"] == "skill_doc:s1"
    assert [(v["version"], v["source"]) for v in s["versions"]] == [(1, "taught"), (2, "corrected")]
    assert s["learned_from"] == "taught" and (s["attempts"], s["successes"]) == (6, 5)
    assert 0 < s["mastery_lower"] < s["mastery"] < 1
    assert {u["turn_id"] for u in s["uses"]} == {"t1", "t2", "t3"}
    assert [(p["positive"], p["negative"]) for p in s["timeline"]] == [(1, 1), (1, 0)]
    assert s["timeline"][1]["success_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert s["corrections"][0]["new_version"] == 2
    text = repr(out)
    assert "SECRET BODY" not in text and "fact:private" not in text and "private words" not in text
    ins = out["confidence"]["insights"]
    assert ins["count"] == 1 and ins["mean"] == pytest.approx(0.8) and ins["top"][0]["id"] == "i1"
    assert out["confidence"]["skills"][0]["name"] == "summarise"


async def test_views_empty_when_nothing_recorded(db):
    assert (await inspector.get_emotion_view(hours=24, limit=10))["events"] == []
    assert (await inspector.get_goals_view(status=None, limit=10))["goals"] == []
    assert (await inspector.get_task_graphs_view(limit=10))["graphs"] == []
    d = await inspector.get_decisions_view(limit=10, before=None)
    assert d["turns"] == [] and d["autonomy"] == [] and d["approvals"] == []
    assert (await inspector.get_learning_view(uses_per_skill=10, limit=10))["skills"] == []
