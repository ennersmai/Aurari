"""Mind Inspector API (P2-15a): the turn view.

``GET /inspector/turns?limit=&before=`` pages the stored turn traces, newest
first (no spans; ``next_before`` is the cursor for the next page).
``GET /inspector/turns/{turn_id}`` returns one turn with its spans, prompt
blocks, consult calls and total cost. Names, counts, timings only.

``GET /inspector/graph?focus=&depth=&types=`` (P2-16) returns the memory
neighbourhood of a focus (an entity name or alias, or a record id) as nodes and
edges, capped at ``GRAPH_NODE_CAP`` nodes. Visibility is the recall rule for
the owner's app venue: ``visible_in_venue("app")`` for facts, questions and
themes, ``_episode_visibility`` for episodes. Facts are pinned, corrected or
forgotten from the constellation through ``/inspector/facts/{id}/...``.

P2-17 mind views (read only): ``/inspector/emotion``, ``/goals``, ``/task-graphs``,
``/decisions``, ``/learning``; see docs/inspector.md.
"""

from __future__ import annotations

import logging
import re
from uuid import uuid4
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query

from pydantic import BaseModel, Field

from aura import turn_trace
from aura.clock import get_clock
from aura.config import settings
from aura.db.query_utils import to_record_id
from aura.engines.memory.v2.identity import visible_in_venue
from aura.engines.recall.channels import _episode_visibility

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inspector", tags=["inspector"])

_TURN_ID = re.compile(r"^[0-9a-f]{8,64}$")


def _parse_before(before: str | None) -> datetime | None:
    if before is None or before == "":
        return None
    try:
        dt = datetime.fromisoformat(before.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="before must be an ISO 8601 datetime")
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


@router.get("/turns")
async def list_turns(
    limit: int | None = Query(default=None, ge=1),
    before: str | None = Query(default=None),
) -> dict:
    """Recent turns, newest first. ``before`` is the ``started_at`` of the last row seen."""
    size = min(limit or settings.inspector_turns_default_limit, settings.inspector_turns_max_limit)
    cursor = _parse_before(before)
    try:
        turns = await turn_trace.list_turns(size, cursor)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector turns query failed: %s", exc)
        raise HTTPException(status_code=503, detail="turn traces are unavailable")
    next_before = turns[-1]["started_at"] if len(turns) == size else None
    return {"turns": turns, "count": len(turns), "limit": size, "next_before": next_before}


@router.get("/turns/{turn_id}")
async def get_turn(turn_id: str) -> dict:
    """One turn with its spans and token accounting."""
    if not _TURN_ID.match(turn_id):
        raise HTTPException(status_code=400, detail="invalid turn id")
    try:
        turn = await turn_trace.get_turn(turn_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector turn query failed: %s", exc)
        raise HTTPException(status_code=503, detail="turn traces are unavailable")
    if turn is None:
        raise HTTPException(status_code=404, detail="turn not found")
    return turn


# ---------------------------------------------------------------------------
# Memory constellation (P2-16)

GRAPH_NODE_CAP = 400
GRAPH_MAX_DEPTH = 3
_EDGE_LIMIT = 2000
_OWNER_VENUE = "app"
_NODE_TYPES = ("entity", "fact", "episode", "theme", "question")
# Relations as declared in scripts/schema_v2.surql (fact -> entity for about, and so on).
_RELATIONS = ("about", "mentions", "derived_from", "supersedes", "contradicts", "co_used",
              "member_of", "answers")
_NODE_FIELDS = {
    "entity": "id, name, type, summary, created_at",
    "fact": ("id, content, kind, provenance, visibility, confidence, salience, pinned, use_count, "
             "last_used_at, valid_from, valid_to, recorded_at"),
    "episode": "id, user_text, aura_text, venue, salience, recorded_at",
    "theme": "id, content, visibility, fact_count, recorded_at",
    "question": "id, content, visibility, status, recorded_at",
}


def _db():
    from aura.db.client import get_db_client

    return get_db_client()


def _sid(value) -> str:
    return str(value).replace("⟨", "").replace("⟩", "")


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _table(rid: str) -> str:
    return rid.split(":", 1)[0]


def _node(table: str, row: dict) -> dict:
    out = {k: _iso(v) for k, v in row.items() if k != "id"}
    if table == "episode":
        out["content"] = out.pop("user_text", "")
        out["reply"] = out.pop("aura_text", "")
    if table == "entity":
        out["entity_type"] = out.pop("type", None)
        out["content"] = out.get("summary") or ""
    out["id"] = _sid(row["id"])
    out["type"] = table
    out["label"] = str(row.get("name") or out.get("content") or out["id"])[:80]
    return out


async def _seeds(db, focus: str | None, visible: list[str]) -> list[str]:
    focus = (focus or "").strip()
    if focus:
        table, _, key = focus.partition(":")
        if key and table in _NODE_FIELDS:
            return [focus]
        q = focus.lower()
        rows = await db.query(
            "SELECT id FROM entity WHERE string::lowercase(name) CONTAINS $q OR $q IN aliases LIMIT 5",
            {"q": q},
        )
        if not rows:
            rows = await db.query(
                "SELECT id FROM fact WHERE string::lowercase(content) CONTAINS $q "
                "AND visibility IN $visible AND archived != true LIMIT 5",
                {"q": q, "visible": visible},
            )
        return [_sid(r["id"]) for r in rows]
    rows = await db.query(
        "SELECT out, count() AS n FROM about WHERE in.visibility IN $visible AND in.archived != true "
        "GROUP BY out ORDER BY n DESC LIMIT 12",
        {"visible": visible},
    )
    return [_sid(r["out"]) for r in rows]


async def _load(db, ids: list[str], visible: list[str]) -> dict[str, dict]:
    """Fetch nodes by id, dropping what the owner's recall could not see."""
    by_table: dict[str, list] = {}
    for rid in ids:
        if _table(rid) in _NODE_FIELDS:
            by_table.setdefault(_table(rid), []).append(to_record_id(rid))
    found: dict[str, dict] = {}
    for table, rids in by_table.items():
        where = "id IN $ids"
        if table == "fact":
            where += " AND visibility IN $visible AND archived != true"
        elif table in ("theme", "question"):
            where += " AND visibility IN $visible"
        rows = await db.query(f"SELECT {_NODE_FIELDS[table]} FROM {table} WHERE {where}",
                              {"ids": rids, "visible": visible})
        for row in rows:
            if table == "episode" and _episode_visibility(row.get("venue") or "") not in visible:
                continue
            node = _node(table, row)
            found[node["id"]] = node
    return found


async def _edges_for(db, ids: list[str]) -> list[dict]:
    rids = [to_record_id(i) for i in ids]
    edges: list[dict] = []
    for rel in _RELATIONS:
        extra = ", weight" if rel == "co_used" else ""
        rows = await db.query(
            f"SELECT in, out{extra} FROM {rel} WHERE in IN $ids OR out IN $ids LIMIT $lim",
            {"ids": rids, "lim": _EDGE_LIMIT},
        )
        for r in rows:
            e = {"source": _sid(r["in"]), "target": _sid(r["out"]), "type": rel}
            if rel == "co_used":
                e["weight"] = r.get("weight", 1)
            edges.append(e)
    return edges


@router.get("/graph")
async def get_graph(
    focus: str | None = Query(default=None, max_length=200),
    depth: int = Query(default=2, ge=1, le=GRAPH_MAX_DEPTH),
    types: str | None = Query(default=None, max_length=100),
) -> dict:
    """The memory neighbourhood of ``focus``: nodes and edges, at most 400 nodes.

    ``types`` is a comma list of node types to show; a filtered-out type is
    neither returned nor walked through.
    """
    wanted = {t.strip() for t in types.split(",") if t.strip()} if types else set(_NODE_TYPES)
    unknown = wanted - set(_NODE_TYPES)
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown node types: {sorted(unknown)}")
    visible = visible_in_venue(_OWNER_VENUE)
    db = _db()
    truncated = False
    try:
        seeds = await _seeds(db, focus, visible)
        nodes = {k: v for k, v in (await _load(db, seeds, visible)).items() if v["type"] in wanted}
        frontier = list(nodes)
        for _ in range(depth):
            if not frontier:
                break
            found = await _edges_for(db, frontier)
            candidates: list[str] = []
            for e in found:
                for end in (e["source"], e["target"]):
                    if end not in nodes and end not in candidates and _table(end) in wanted:
                        candidates.append(end)
            loaded = await _load(db, candidates, visible)
            frontier = []
            for rid in candidates:
                if rid not in loaded:
                    continue
                if len(nodes) >= GRAPH_NODE_CAP:
                    truncated = True
                    break
                nodes[rid] = loaded[rid]
                frontier.append(rid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector graph query failed: %s", exc)
        raise HTTPException(status_code=503, detail="memory graph is unavailable")
    edges: dict[tuple, dict] = {}
    try:
        for e in await _edges_for(db, list(nodes)) if nodes else []:
            if e["source"] in nodes and e["target"] in nodes:
                edges[(e["source"], e["target"], e["type"])] = e
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector graph edge query failed: %s", exc)
        raise HTTPException(status_code=503, detail="memory graph is unavailable")
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "focus": seeds,
        "depth": depth,
        "cap": GRAPH_NODE_CAP,
        "truncated": truncated,
    }


class _PinBody(BaseModel):
    pinned: bool = True


class _CorrectBody(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


async def _owned_fact(db, fact_id: str, *, current: bool = True) -> tuple:
    if not re.match(r"^[A-Za-z0-9_]{1,64}$", fact_id):
        raise HTTPException(status_code=400, detail="invalid fact id")
    rid = to_record_id(f"fact:{fact_id}")
    rows = await db.query(
        "SELECT * FROM fact WHERE id = $rid AND visibility IN $visible AND archived != true",
        {"rid": rid, "visible": visible_in_venue(_OWNER_VENUE)},
    )
    if not rows:
        raise HTTPException(status_code=404, detail="fact not found")
    if current and rows[0].get("valid_to") is not None:
        raise HTTPException(status_code=409, detail="this fact was already corrected; correct the current one")
    return rid, rows[0]


@router.post("/facts/{fact_id}/pin")
async def pin_fact(fact_id: str, body: _PinBody) -> dict:
    db = _db()
    rid, _ = await _owned_fact(db, fact_id)
    if not await db.query("UPDATE $rid SET pinned = $pinned WHERE valid_to IS NONE RETURN id",
                          {"rid": rid, "pinned": body.pinned}):
        raise HTTPException(status_code=409, detail="this fact was already corrected; correct the current one")
    return {"id": f"fact:{fact_id}", "pinned": body.pinned}


@router.post("/facts/{fact_id}/forget")
async def forget_fact(fact_id: str) -> dict:
    """Archive a fact: recall and the constellation no longer show it."""
    db = _db()
    rid, _ = await _owned_fact(db, fact_id, current=False)
    await db.query("UPDATE $rid SET archived = true", {"rid": rid})
    return {"id": f"fact:{fact_id}", "archived": True}


async def _embed(text: str):
    from aura.llm.embeddings import get_embeddings_client

    return await get_embeddings_client().embed(text)


@router.post("/facts/{fact_id}/correct")
async def correct_fact(fact_id: str, body: _CorrectBody) -> dict:
    """Replace a fact: a new owner-stated fact supersedes the old one, which gets ``valid_to``."""
    db = _db()
    rid, old = await _owned_fact(db, fact_id)
    now = get_clock().now()
    content = body.content.strip()
    data = {
        "content": content,
        "kind": old["kind"],
        "provenance": "observed",
        "visibility": old["visibility"],
        "confidence": 1.0,
        "valid_from": now,
        "recorded_at": now,
        "embedding": await _embed(content),
        "pinned": bool(old.get("pinned")),
    }
    # Embedding can take seconds. Claim the still-current fact and write all edges
    # atomically so concurrent requests cannot leave two live successors.
    new_id = to_record_id(f"fact:{uuid4().hex}")
    await db.query("""
        BEGIN TRANSACTION;
        LET $claimed = UPDATE $old SET valid_to = $now WHERE valid_to IS NONE AND archived != true RETURN id;
        IF array::len($claimed) = 1 {
            CREATE $new CONTENT $data;
            RELATE $new->supersedes->$old;
            FOR $entity IN (SELECT VALUE out FROM about WHERE in = $old) {
                RELATE $new->about->$entity;
            };
        };
        COMMIT TRANSACTION;
    """, {"old": rid, "new": new_id, "data": data, "now": now})
    if not await db.query("SELECT id FROM $new", {"new": new_id}):
        await _owned_fact(db, fact_id)
        raise HTTPException(status_code=503, detail="fact correction was not saved")
    return {"id": _sid(new_id), "supersedes": f"fact:{fact_id}"}


# ---------------------------------------------------------------------------
# Cost from traces (P2-14b): read-only aggregate of stored turn traces

_COST_ROW_CAP = 5000
_LAYER_BY_SPAN = {
    "l1": "L1", "post.l2": "L2", "l3_round": "L3", "forced_seed": "L3",
    "appraisal": "L4", "post.appraisal": "L4", "post.l4_emotion": "L4",
    "post.rolling_summary": "L5",
}


def _span_layer(span: dict) -> str:
    return _LAYER_BY_SPAN.get(str(span.get("name")), "other")


def _bucket() -> dict:
    return {"turns": 0, "total_usd": 0.0, "incomplete_turns": 0, "by_tier": {}, "by_layer": {}}


def _add_cost(bucket: dict, row: dict) -> None:
    bucket["turns"] += 1
    if row.get("cost_complete") is False:
        bucket["incomplete_turns"] += 1
    tier = str(row.get("tier") or "unknown")
    spans_total = 0.0
    for span in row.get("spans") or []:
        cost = span.get("cost_usd") if isinstance(span, dict) else None
        if isinstance(cost, (int, float)):
            spans_total += float(cost)
            layer = _span_layer(span)
            bucket["by_layer"][layer] = bucket["by_layer"].get(layer, 0.0) + float(cost)
    consult_total = 0.0
    for call in row.get("consult") or []:
        cost = call.get("cost_usd") if isinstance(call, dict) else None
        if isinstance(cost, (int, float)):
            consult_total += float(cost)
    if consult_total:
        bucket["by_layer"]["consult"] = bucket["by_layer"].get("consult", 0.0) + consult_total
    total = spans_total + consult_total
    bucket["total_usd"] += total
    bucket["by_tier"][tier] = bucket["by_tier"].get(tier, 0.0) + total


def _round_bucket(bucket: dict) -> dict:
    bucket["total_usd"] = round(bucket["total_usd"], 6)
    bucket["by_tier"] = {k: round(v, 6) for k, v in bucket["by_tier"].items()}
    bucket["by_layer"] = {k: round(v, 6) for k, v in bucket["by_layer"].items()}
    return bucket


@router.get("/cost")
async def get_cost(
    today: str | None = Query(default=None),
    since: str | None = Query(default=None),
) -> dict:
    """Spend of stored turns by tier and by layer: ``today`` (from ``today``, default UTC
    midnight) and ``week`` (from ``since``, default seven days back). Read only; layers
    come from the span names, consult helper calls count as ``consult``."""
    now = get_clock().now()
    today_dt = _parse_before(today) or now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_dt = _parse_before(since) or (today_dt - timedelta(days=6))
    week_dt = min(week_dt, today_dt)
    try:
        rows = await _db().query(
            "SELECT started_at, tier, cost_complete, spans, consult FROM turn_trace "
            "WHERE started_at >= $since ORDER BY started_at DESC LIMIT $limit",
            {"since": week_dt, "limit": _COST_ROW_CAP},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector cost query failed: %s", exc)
        raise HTTPException(status_code=503, detail="turn traces are unavailable")
    day, week = _bucket(), _bucket()
    for row in rows:
        if not isinstance(row, dict):
            continue
        _add_cost(week, row)
        started = row.get("started_at")
        if isinstance(started, datetime) and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if isinstance(started, datetime) and started >= today_dt:
            _add_cost(day, row)
    return {
        "today": _round_bucket(day), "week": _round_bucket(week),
        "since": week_dt.isoformat(), "today_from": today_dt.isoformat(),
        "truncated": len(rows) >= _COST_ROW_CAP,
    }


# ---------------------------------------------------------------------------
# Mind views (P2-17): emotion, goals and tasks, decisions, learning. Read only.
# Each view returns what the engines stored; nothing is derived that was not recorded.

_VIEW_CAP = 500


def _plain(value):
    """JSON-safe copy: datetimes to ISO text, record ids to ``table:id``, containers walked."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "table_name") and hasattr(value, "id"):
        return _sid(value)
    return value


def _bare_id(value) -> str | None:
    if value is None:
        return None
    text = _sid(value)
    return text.partition(":")[2] or text


def _clip(value, n: int):
    return value[:n] if isinstance(value, str) else value


def _is_guest_event(row: dict) -> bool:
    """Same rule as the emotion engine: a message from a person other than the owner."""
    person = row.get("person_id")
    return row.get("kind") == "message" and bool(person) and person != "owner"


@router.get("/emotion")
async def get_emotion_view(
    hours: int = Query(default=24, ge=1, le=168),
    limit: int = Query(default=300, ge=1, le=_VIEW_CAP),
) -> dict:
    """Emotion states (vector, mood) and emotion events (cause and appraisal) of the last
    ``hours``, oldest first. A guest's event keeps its numbers but loses ``ref`` and ``person_id``."""
    since = get_clock().now() - timedelta(hours=hours)
    db = _db()
    try:
        states = await db.query(
            "SELECT timestamp, vector, dominant, volatility, mood FROM emotion_state "
            "WHERE timestamp >= $since ORDER BY timestamp DESC LIMIT $limit",
            {"since": since, "limit": limit},
        )
        events = await db.query(
            "SELECT id, at, kind, source, ref, person_id, venue, appraisal, impulses, deviation_change, "
            "dominant_change, size, mood_bias, capped FROM emotion_event "
            "WHERE at >= $since ORDER BY at DESC LIMIT $limit",
            {"since": since, "limit": limit},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector emotion query failed: %s", exc)
        raise HTTPException(status_code=503, detail="emotion records are unavailable")
    out_events = []
    for row in events:
        guest = _is_guest_event(row)
        item = _plain(row)
        item["id"] = _sid(row["id"])
        item["guest"] = guest
        if guest:
            item["ref"] = None
            item["person_id"] = None
        out_events.append(item)
    return {
        "since": since.isoformat(),
        "states": [_plain(r) for r in reversed(states)],
        "events": list(reversed(out_events)),
        "mood_enabled": bool(settings.emotion_mood_enabled),
    }


def _progress_parts(goal) -> dict:
    criteria = goal.criteria or []
    milestones = goal.milestones or []
    return {
        "criteria_met": sum(1 for c in criteria if c.get("status") == "met"),
        "criteria_total": len(criteria),
        "milestones_done": sum(1 for m in milestones if m.get("status") == "done"),
        "milestones_total": len(milestones),
    }


@router.get("/goals")
async def get_goals_view(
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    """Goals with stage, checklist, lineage, criteria, milestones and the evidence that moved them."""
    from aura.models.goal import Goal

    sql = "SELECT * FROM goal "
    params: dict = {"limit": limit}
    if status:
        sql += "WHERE status = $status "
        params["status"] = status
    sql += "ORDER BY updated DESC LIMIT $limit"
    try:
        rows = await _db().query(sql, params)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector goals query failed: %s", exc)
        raise HTTPException(status_code=503, detail="goals are unavailable")
    goals = []
    for row in rows:
        data = dict(row)
        rid = data.pop("id", None)
        data["goal_id"] = data.get("goal_id") or _bare_id(rid) or ""
        data["parent_goal_id"] = _bare_id(data.get("parent_goal_id"))
        try:
            goal = Goal(**data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inspector skipped unloadable goal %s: %s", rid, exc)
            continue
        goals.append({
            "id": goal.goal_id, "name": goal.name, "description": _clip(goal.description, 400),
            "status": goal.status, "stage": goal.stage, "stage_changed": _iso(goal.stage_changed),
            "priority": goal.priority, "progress": goal.progress, "origin": goal.origin,
            "origin_link": _plain(goal.origin_link), "parent_id": _bare_id(goal.parent_goal_id),
            "sub_goal_ids": [_bare_id(s) for s in goal.sub_goal_ids],
            "outcome": goal.outcome, "owner": goal.owner, "horizon": goal.horizon,
            "first_action": goal.first_action, "done_criteria": goal.done_criteria,
            "criteria": _plain(goal.criteria), "milestones": _plain(goal.milestones),
            "evidence": _plain(goal.evidence), "last_evidence_at": _iso(goal.last_evidence_at),
            "close_reason": goal.close_reason, "abandon_reason": goal.abandon_reason,
            "created": _iso(goal.created), "updated": _iso(goal.updated), "completed": _iso(goal.completed),
            "checklist": goal.crystallization(), **_progress_parts(goal),
        })
    return {"goals": goals, "count": len(goals)}


@router.get("/task-graphs")
async def get_task_graphs_view(limit: int = Query(default=20, ge=1, le=100)) -> dict:
    """Task graphs newest first, each with its nodes: status, kind, dependencies, budget and spend."""
    db = _db()
    try:
        graphs = await db.query(
            "SELECT id, goal, status, budget_usd, budget_minutes, spent_usd, origin, created_at, updated_at "
            "FROM task_graph ORDER BY updated_at DESC LIMIT $limit",
            {"limit": limit},
        )
        nodes = await db.query(
            "SELECT id, graph, node_id, kind, brief, success_criteria, depends_on, budget_share, status, "
            "report, artifacts, created_at, updated_at FROM task_node WHERE graph IN $ids",
            {"ids": [g["id"] for g in graphs]},
        ) if graphs else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector task graph query failed: %s", exc)
        raise HTTPException(status_code=503, detail="task graphs are unavailable")
    by_graph: dict[str, list] = {}
    for n in nodes:
        item = _plain(n)
        item["id"] = _sid(n["id"])
        item["graph"] = _sid(n["graph"])
        item["brief"] = _clip(item.get("brief"), 300)
        item["report"] = _clip(item.get("report"), 400)
        by_graph.setdefault(item["graph"], []).append(item)
    out = []
    for g in graphs:
        item = _plain(g)
        item["id"] = _sid(g["id"])
        item["nodes"] = sorted(by_graph.get(item["id"], []), key=lambda n: str(n.get("created_at")))
        out.append(item)
    return {"graphs": out, "count": len(out)}


_TURN_DECISION_SPANS = {
    "l1": ("intent", "route"),
    "tool_selection": ("offered", "stubs", "striatum", "striatum_fallback", "preconditions_skipped",
                       "skills_full", "skill_stubs"),
    "stub_upgrade": ("tool",),
    "capability_miss": ("chosen", "results", "count"),
    "skill_load": ("skill", "before", "outcome"),
    "forced_tool": ("forced",),
}


def _turn_decision(row: dict) -> dict:
    decisions: list[dict] = []
    tools_used: list[dict] = []
    for span in row.get("spans") or []:
        if not isinstance(span, dict):
            continue
        name = str(span.get("name"))
        attrs = span.get("attrs") or {}
        if name == "tool":
            tools_used.append({"tool": attrs.get("tool"), "ok": attrs.get("ok")})
        elif name in _TURN_DECISION_SPANS:
            decisions.append({"span": name, **{k: attrs[k] for k in _TURN_DECISION_SPANS[name] if k in attrs}})
    return {
        "turn_id": row.get("turn_id"), "started_at": _iso(row.get("started_at")), "venue": row.get("venue"),
        "requester_role": row.get("requester_role"), "route": row.get("route"), "tier": row.get("tier"),
        "outcome": row.get("outcome"), "decisions": decisions, "tools_used": tools_used,
    }


@router.get("/decisions")
async def get_decisions_view(
    limit: int = Query(default=30, ge=1, le=100),
    before: str | None = Query(default=None),
) -> dict:
    """Per turn: the route, tier, tools offered (count) and used, presence events; plus the
    autonomy trace (what she did on her own and why) and the owner approvals. Only what the
    turn trace and the autonomy trace recorded: the L1 reasoning text and the names of tools
    offered are not stored, and no tier profile is stored beyond the tier name."""
    cursor = _parse_before(before)
    where = "WHERE started_at < $before " if cursor else ""
    db = _db()
    try:
        turns = await db.query(
            f"SELECT turn_id, started_at, venue, requester_role, route, tier, outcome, spans FROM turn_trace "
            f"{where}ORDER BY started_at DESC LIMIT $limit",
            {"limit": limit, **({"before": cursor} if cursor else {})},
        )
        autonomy = await db.query(
            "SELECT id, source, action, why, allowed, cost, at FROM autonomy_trace ORDER BY at DESC LIMIT $limit",
            {"limit": limit},
        )
        approvals = await db.query(
            "SELECT id, kind, action, risk, status, created_at, decided_at, decided_by FROM decision "
            "ORDER BY created_at DESC LIMIT $limit",
            {"limit": limit},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector decisions query failed: %s", exc)
        raise HTTPException(status_code=503, detail="decision records are unavailable")
    items = [_turn_decision(r) for r in turns]
    return {
        "turns": items,
        "next_before": items[-1]["started_at"] if len(items) == limit else None,
        "autonomy": [{**_plain(r), "id": _sid(r["id"])} for r in autonomy],
        "approvals": [{**_plain(r), "id": _sid(r["id"])} for r in approvals],
    }


def _day(value) -> str | None:
    return value.date().isoformat() if hasattr(value, "date") else None


def _use_timeline(uses: list[dict]) -> list[dict]:
    """Per day: counted uses with a positive or negative outcome and the running success rate."""
    days: dict[str, list[int]] = {}
    for u in sorted(uses, key=lambda x: str(x.get("created_at"))):
        if not u.get("counted") or u.get("outcome") not in ("positive", "negative"):
            continue
        d = days.setdefault(_day(u["created_at"]) or "unknown", [0, 0])
        d[0 if u["outcome"] == "positive" else 1] += 1
    out, pos, neg = [], 0, 0
    for day, (p, n) in days.items():
        pos, neg = pos + p, neg + n
        out.append({"day": day, "positive": p, "negative": n, "success_rate": round(pos / (pos + neg), 4)})
    return out


@router.get("/learning")
async def get_learning_view(
    uses_per_skill: int = Query(default=100, ge=1, le=300),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    """Skills (v2): state, versions with their stats, every recorded use, a success-rate
    timeline and corrections; plus the confidence the engines already track (skill mastery,
    insight confidence). Skill bodies and fact ids are not returned."""
    from aura.engines.learning.skill_stats import mastery

    db = _db()
    try:
        docs = await db.query(
            "SELECT id, name, when_to_use, tags, state, active_version, previous_version, origin_speaker, "
            "created_at, updated_at, last_used_at, retired_at, flagged FROM skill_doc "
            "ORDER BY updated_at DESC LIMIT $limit", {"limit": limit})
        ids = [d["id"] for d in docs]
        versions = await db.query(
            "SELECT skill, version, source, change_note, approved_at, approved_by, rejected, attempts, successes, "
            "practice_attempts, practice_successes, created_at FROM skill_version WHERE skill IN $ids "
            "ORDER BY version ASC", {"ids": ids}) if ids else []
        corrections = await db.query(
            "SELECT skill, version, outcome, new_version, corrected_at FROM skill_correction_log "
            "WHERE skill IN $ids ORDER BY corrected_at ASC", {"ids": ids}) if ids else []
        insights = await db.query(
            "SELECT insight_id, domain, type, confidence, application_count, success_count, confidence_history "
            "FROM insight WHERE deprecated != true ORDER BY confidence DESC LIMIT 20")
        skills = []
        for d in docs:
            sid = _sid(d["id"])
            uses = await db.query(
                "SELECT version, turn_id, task_id, requester_role, outcome, counted, practice, created_at "
                "FROM skill_use WHERE skill = $skill ORDER BY created_at DESC LIMIT $limit",
                {"skill": d["id"], "limit": uses_per_skill})
            vs = [_plain({k: v for k, v in v.items() if k != "skill"}) for v in versions if _sid(v["skill"]) == sid]
            attempts = sum(v["attempts"] or 0 for v in vs)
            successes = sum(v["successes"] or 0 for v in vs)
            mean, lower = mastery(attempts, successes)
            item = _plain(d)
            item.update({
                "id": sid, "versions": vs, "attempts": attempts, "successes": successes,
                "mastery": round(mean, 4), "mastery_lower": round(lower, 4),
                "learned_at": vs[0]["created_at"] if vs else item.get("created_at"),
                "learned_from": vs[0]["source"] if vs else None,
                "uses": [_plain(u) for u in uses], "timeline": _use_timeline(uses),
                "corrections": [_plain({k: v for k, v in c.items() if k != "skill"})
                                for c in corrections if _sid(c["skill"]) == sid],
            })
            skills.append(item)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector learning query failed: %s", exc)
        raise HTTPException(status_code=503, detail="learning records are unavailable")
    confidences = [float(i.get("confidence") or 0.0) for i in insights]
    return {
        "skills": skills,
        "skills_enabled": bool(settings.skills_v2_enabled),
        "confidence": {
            "skills": [{"name": s["name"], "mean": s["mastery"], "lower": s["mastery_lower"],
                        "attempts": s["attempts"]} for s in skills],
            "insights": {
                "count": len(insights),
                "mean": round(sum(confidences) / len(confidences), 4) if confidences else None,
                "top": [{"id": i["insight_id"], "domain": i.get("domain"), "type": i.get("type"),
                         "confidence": i.get("confidence"), "applications": i.get("application_count"),
                         "history": list((i.get("confidence_history") or [])[-12:])}
                        for i in insights[:8]],
            },
        },
    }


# ---------------------------------------------------------------------------
# P2-39: creativity, Striatum, confidence and library views. Read only; only what was recorded.


def _creative_idea(row: dict) -> dict:
    return {"id": _sid(row["id"]), "text": _clip(row.get("text"), 600), "model": row.get("model"),
            "lens": row.get("lens"), "survived": row.get("survived"),
            "duplicate_of": row.get("duplicate_of"), "overlaps_seed": row.get("overlaps_seed")}


def _lens_yield_by_day(candidates: list[dict]) -> list[dict]:
    """Per day and lens: candidates offered and the ones a final idea cited (``survived``)."""
    days: dict[tuple[str, str], list[int]] = {}
    for c in candidates:
        if c.get("survived") is None or not c.get("lens"):
            continue  # not finalised yet
        d = days.setdefault((_day(c["created_at"]) or "unknown", str(c["lens"])), [0, 0])
        d[0] += 1
        d[1] += 1 if c["survived"] else 0
    return [{"day": day, "lens": lens, "offered": o, "survived": s}
            for (day, lens), (o, s) in sorted(days.items())]


@router.get("/creativity")
async def get_creativity_view(limit: int = Query(default=10, ge=1, le=50)) -> dict:
    """Creative runs newest first as idea trees (finals with the seeds and candidates that
    fed them; a candidate no final cited is dead), the lens yield per model and lens, the
    yield per day, and the novelty of every finalised run."""
    db = _db()
    try:
        runs = await db.query(
            "SELECT id, question, created_at, finalized_at, final_count, novelty FROM creative_run "
            "ORDER BY created_at DESC LIMIT $limit", {"limit": limit})
        ideas = await db.query(
            "SELECT id, run, role, text, model, lens, parent_ids, duplicate_of, overlaps_seed, survived, "
            "created_at FROM creative_idea WHERE run IN $runs ORDER BY created_at, id",
            {"runs": [_sid(r["id"]) for r in runs]}) if runs else []
        yields = await db.query("SELECT model, lens, offered, survived, updated_at FROM lens_yield "
                                "ORDER BY model, lens")
        cands = await db.query(
            "SELECT lens, survived, created_at FROM creative_idea WHERE role = 'candidate' "
            "ORDER BY created_at DESC LIMIT $cap", {"cap": 2000})
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector creativity query failed: %s", exc)
        raise HTTPException(status_code=503, detail="creativity records are unavailable")
    by_run: dict[str, list[dict]] = {}
    for i in ideas:
        by_run.setdefault(i["run"], []).append(i)
    out = []
    for r in runs:
        rid = _sid(r["id"])
        rows = by_run.get(rid, [])
        by_id = {_sid(i["id"]): i for i in rows}

        def source(sid: str) -> dict:
            i = by_id.get(sid, {})
            return {"id": sid, "role": i.get("role"), "model": i.get("model"), "lens": i.get("lens")}

        finals = [{**_creative_idea(i), "sources": [source(s) for s in (i.get("parent_ids") or [])]}
                  for i in rows if i["role"] == "final"]
        out.append({
            "id": rid, "question": _clip(r.get("question"), 400), "created_at": _iso(r.get("created_at")),
            "finalized_at": _iso(r.get("finalized_at")), "final_count": r.get("final_count"),
            "novelty": r.get("novelty"), "finals": finals,
            "seeds": [_creative_idea(i) for i in rows if i["role"] == "seed"],
            "candidates": [_creative_idea(i) for i in rows if i["role"] == "candidate"],
        })
    return {
        "runs": out,
        "novelty": [{"run": r["id"], "at": r["finalized_at"], "novelty": r["novelty"]}
                    for r in reversed(out) if r["novelty"] is not None],
        "lens_yield": [{**_plain(y), "rate": round(y["survived"] / y["offered"], 4) if y["offered"] else None}
                       for y in yields],
        "yield_by_day": _lens_yield_by_day(cands),
    }


def _striatum_turn(row: dict) -> dict | None:
    st = row.get("striatum") or {}
    pres = st.get("presence") if isinstance(st, dict) else None
    if not isinstance(pres, dict) or pres.get("error"):
        return None
    levels = {}
    for side in ("selector", "striatum"):
        lv = pres.get(side)
        if isinstance(lv, dict):
            levels[side] = {"full": list(lv.get("full") or []), "stub": list(lv.get("stub") or [])}
    called = list(pres.get("called") or [])
    scores = pres.get("scores") or {}
    shown = levels.get("striatum") or levels.get("selector") or {"full": [], "stub": []}
    names = list(dict.fromkeys([*scores, *shown["full"], *shown["stub"], *called]))
    why = pres.get("why") or {}

    def level(name: str) -> str:
        return "full" if name in shown["full"] else "stub" if name in shown["stub"] else "absent"

    channels = []
    for n in names:
        s = scores.get(n) or [None, None]
        channels.append({"name": n, "p": s[0], "std": s[1], "level": level(n), "called": n in called,
                         "top_features": list(why.get(n) or [])[:5]})
    feats = st.get("features") if isinstance(st.get("features"), dict) else {}
    return {
        "turn_id": row.get("turn_id"), "started_at": _iso(row.get("started_at")), "mode": st.get("mode"),
        "source": pres.get("source"), "fallback": pres.get("fallback"),
        "levels_from": "striatum" if "striatum" in levels else "selector",
        "channels": channels, "features": {"count": feats.get("count"), "top": list(feats.get("top") or [])},
    }


def _day_metrics(dm) -> dict:
    sides = {k: {"turns": s.turns, "called": s.called, "hit_rate": s.hit_rate, "miss_rate": s.miss_rate,
                 "waste_per_turn": s.waste_per_turn, "tokens_per_turn": s.tokens_per_turn}
             for k, s in dm.sides.items()}
    return {"day": dm.day, "turns": dm.turns, "striatum_offered": dm.striatum_offered,
            "fallbacks": dict(dm.fallbacks), "sides": sides}


@router.get("/striatum")
async def get_striatum_view(limit: int = Query(default=20, ge=1, le=100),
                            days: int | None = Query(default=None, ge=1, le=365)) -> dict:
    """Recent turns with a Striatum presence record (channel activation, levels, top
    features per channel) and the daily hit, miss and waste metrics (P2-25). Hashed word
    features stay hashed unless AURA_STRIATUM_TRACE_WORDS is on (the names are stored masked)."""
    from aura.engines.striatum.metrics import aggregate

    since = get_clock().now() - timedelta(days=days or settings.striatum_metrics_days)
    db = _db()
    try:
        rows = await db.query(
            "SELECT turn_id, started_at, striatum FROM turn_trace WHERE started_at >= $since "
            "AND striatum != NONE ORDER BY started_at DESC LIMIT $cap", {"since": since, "cap": 5000})
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector striatum query failed: %s", exc)
        raise HTTPException(status_code=503, detail="Striatum records are unavailable")
    turns = [t for t in (_striatum_turn(r) for r in rows[: max(limit * 3, limit)]) if t][:limit]
    return {
        "mode": settings.striatum_mode, "turns": turns,
        "daily": [_day_metrics(d) for d in aggregate(rows)],
        "words_shown": bool(settings.striatum_trace_words),
    }


@router.get("/confidence")
async def get_confidence_view(days: int = Query(default=30, ge=1, le=365)) -> dict:
    """The confidence the engines record (skill mastery, insight confidence) plus how often
    Afterthought found the first answer needed a later message, from its autonomy_trace rows.
    No calibration store exists, so nothing here says how well those numbers are calibrated."""
    from aura.engines.learning.skill_stats import mastery

    since = get_clock().now() - timedelta(days=days)
    db = _db()
    try:
        docs = await db.query("SELECT id, name FROM skill_doc ORDER BY updated_at DESC LIMIT 100")
        versions = await db.query(
            "SELECT skill, attempts, successes FROM skill_version WHERE skill IN $ids",
            {"ids": [d["id"] for d in docs]}) if docs else []
        insights = await db.query(
            "SELECT insight_id, domain, type, confidence, application_count FROM insight "
            "WHERE deprecated != true ORDER BY confidence DESC LIMIT 20")
        after = await db.query(
            "SELECT action, allowed, at FROM autonomy_trace WHERE source = 'afterthought' AND at >= $since "
            "ORDER BY at", {"since": since})
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector confidence query failed: %s", exc)
        raise HTTPException(status_code=503, detail="confidence records are unavailable")
    skills = []
    for d in docs:
        mine = [v for v in versions if _sid(v["skill"]) == _sid(d["id"])]
        a, s = sum(v["attempts"] or 0 for v in mine), sum(v["successes"] or 0 for v in mine)
        mean, lower = mastery(a, s)
        skills.append({"name": d["name"], "mean": round(mean, 4), "lower": round(lower, 4), "attempts": a})
    conf = [float(i.get("confidence") or 0.0) for i in insights]
    outcomes: dict[str, int] = {}
    per_day: dict[str, dict[str, int]] = {}
    for r in after:
        action = str(r["action"])
        if action.startswith("initiate:"):
            if r.get("allowed") is not False:
                continue
            kind = "refused"
        else:
            kind = action.removeprefix("afterthought:").replace("posted:", "posted ")
        outcomes[kind] = outcomes.get(kind, 0) + 1
        d = per_day.setdefault(_day(r["at"]) or "unknown", {"runs": 0, "corrected": 0})
        d["runs"] += 1
        d["corrected"] += 1 if kind == "posted correction" else 0
    runs = sum(outcomes.values())
    corrected = outcomes.get("posted correction", 0)
    return {
        "skills": skills,
        "insights": {"count": len(insights), "mean": round(sum(conf) / len(conf), 4) if conf else None,
                     "top": [{"id": i["insight_id"], "domain": i.get("domain"), "type": i.get("type"),
                              "confidence": i.get("confidence"), "applications": i.get("application_count")}
                             for i in insights[:8]]},
        "afterthought": {
            "enabled": bool(settings.afterthought_enabled), "days": days, "runs": runs,
            "outcomes": outcomes, "corrected": corrected,
            "correction_rate": round(corrected / runs, 4) if runs else None,
            "by_day": [{"day": k, **v} for k, v in sorted(per_day.items())],
        },
        "calibration_recorded": False,
    }


@router.get("/library")
async def get_library_view(limit: int = Query(default=200, ge=1, le=500)) -> dict:
    """Concept cards grouped by domain tag, sized by applied_count, with staleness (past
    review_by) and the dates the card was learned and last applied. Card bodies are not returned."""
    db = _db()
    try:
        rows = await db.query(
            "SELECT id, title, domain_tags, confidence, applied_count, learned_at, review_by, last_applied_at "
            "FROM concept_card ORDER BY applied_count DESC LIMIT $limit", {"limit": limit})
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspector library query failed: %s", exc)
        raise HTTPException(status_code=503, detail="library cards are unavailable")
    now = get_clock().now()
    cards, domains = [], {}
    for r in rows:
        review_by = r.get("review_by")
        stale = bool(review_by is not None and review_by <= now)
        tags = list(r.get("domain_tags") or []) or ["untagged"]
        card = {"id": _sid(r["id"]), "title": r["title"], "domains": tags, "confidence": r.get("confidence"),
                "applied_count": int(r.get("applied_count") or 0), "learned_at": _iso(r.get("learned_at")),
                "review_by": _iso(review_by), "last_applied_at": _iso(r.get("last_applied_at")),
                "stale": stale, "days_overdue": max(0, (now - review_by).days) if stale else 0}
        cards.append(card)
        for t in tags:
            domains.setdefault(t, []).append(card["id"])
    return {"cards": cards, "count": len(cards),
            "domains": [{"domain": d, "cards": ids} for d, ids in sorted(domains.items())]}
