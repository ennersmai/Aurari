"""P2-26: the Striatum example store (table ``striatum_example`` in scripts/schema_behavior.surql).

Two kinds of rows:

    kind "turn"       one per labelled owner turn, written by ``learn.learn_turn`` after its
                      updates: the situation vector (feature hashes and values), the label
                      set, the called tools in call order with their outcome, ``is_miss``,
                      the experience id and the local day. Never the message text (the
                      vector only holds hashes). The dream replays each row once
                      (``replayed_at``) and mines the called tools for habits. Rows older than
                      ``striatum_example_retention_days`` are deleted by the dream.
    kind "imagined"   one per imagined situation of the imagination warm-up, ``imagined =
                      true``, with the channel, the descriptor fingerprint it was written
                      for and its label. :func:`delete_imagined` removes them (weights already
                      trained stay; they fade with the model's drift).

All queries are parameterised; record ids go through ``to_record_id``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from aura.clock import get_clock
from aura.config import settings
from aura.db.query_utils import extract_rows, to_record_id

logger = logging.getLogger(__name__)

TABLE = "striatum_example"


def _db(db: Any) -> Any:
    if db is not None:
        return db
    from aura.db.client import get_db_client

    return get_db_client()


def _new_rid() -> Any:
    return to_record_id(f"{TABLE}:{uuid4().hex}")


def _vector(values: Mapping[int, float]) -> tuple[list[int], list[float]]:
    keys = sorted(int(k) for k in values)
    return keys, [float(values[k]) for k in keys]


def vector_of(row: Mapping[str, Any]) -> dict[int, float]:
    keys = list(row.get("keys") or [])
    vals = list(row.get("vals") or [])
    return {int(k): float(vals[i]) if i < len(vals) else 1.0 for i, k in enumerate(keys)}


async def record_turn(
    values: Mapping[int, float],
    labels: Sequence[Any],
    calls: Sequence[tuple[str, bool]],
    *,
    experience_id: str | None = None,
    now: datetime | None = None,
    db: Any = None,
) -> Any:
    """Write one labelled owner turn. ``labels`` are ``learn.Label`` objects. Returns the row id."""
    from aura.engines.striatum.learn import META_TOOLS, local_now

    now = now or get_clock().now()
    keys, vals = _vector(values)
    names = [n for n, _ in calls if isinstance(n, str) and n not in META_TOOLS]
    oks = [bool(ok) for n, ok in calls if isinstance(n, str) and n not in META_TOOLS]
    rid = _new_rid()
    data: dict[str, Any] = {
        "kind": "turn",
        "imagined": False,
        "keys": keys,
        "vals": vals,
        "labels": [lb.to_trace() for lb in labels],
        "calls": names,
        "calls_ok": oks,
        "is_miss": any(lb.outcome == "miss" for lb in labels),
        "day": local_now(now).date().isoformat(),
        "created_at": now,
    }
    if experience_id:
        data["experience_id"] = experience_id
    await _db(db).query("CREATE $rid CONTENT $data", {"rid": rid, "data": data})
    return rid


async def relabel(experience_id: str, channels: Iterable[str], label: float, db: Any = None) -> None:
    """A later correction of a turn (``learn.on_outcome``): its successful tools are stored
    with the corrected label, so the replay teaches the correction, not the original."""
    names = set(channels)
    rows = extract_rows(await _db(db).query(
        f"SELECT id, labels FROM {TABLE} WHERE kind = 'turn' AND experience_id = $eid",
        {"eid": experience_id},
    ))
    for row in rows:
        new = []
        for lb in row.get("labels") or []:
            lb = dict(lb)
            if lb.get("tool") in names and lb.get("outcome") in ("success", "miss"):
                lb.update(label=round(float(label), 4), lr=1.0, outcome="corrected")
            new.append(lb)
        await _db(db).query("UPDATE $rid SET labels = $labels", {"rid": row["id"], "labels": new})


async def turns_to_replay(now: datetime | None = None, db: Any = None) -> list[dict[str, Any]]:
    """Turn rows not yet replayed from the last ``striatum_replay_window_hours``, oldest first."""
    now = now or get_clock().now()
    limit = settings.striatum_replay_max_turns
    if limit <= 0:
        return []
    since = now - timedelta(hours=settings.striatum_replay_window_hours)
    return extract_rows(await _db(db).query(
        f"SELECT * FROM {TABLE} WHERE kind = 'turn' AND replayed_at = NONE AND created_at >= $since "
        "ORDER BY created_at ASC LIMIT $limit",
        {"since": since, "limit": int(limit)},
    ))


async def mark_replayed(ids: Sequence[Any], now: datetime | None = None, db: Any = None) -> None:
    if not ids:
        return
    now = now or get_clock().now()
    await _db(db).query(
        f"UPDATE {TABLE} SET replayed_at = $now WHERE id IN $ids",
        {"now": now, "ids": [to_record_id(i) if isinstance(i, str) else i for i in ids]},
    )


async def call_sequences(now: datetime | None = None, db: Any = None) -> list[list[str]]:
    """Successful tool calls of each labelled turn of the habit window, in call order."""
    now = now or get_clock().now()
    since = now - timedelta(days=settings.striatum_habit_window_days)
    rows = extract_rows(await _db(db).query(
        f"SELECT calls, calls_ok, created_at FROM {TABLE} WHERE kind = 'turn' AND created_at >= $since "
        "ORDER BY created_at ASC",
        {"since": since},
    ))
    out: list[list[str]] = []
    for row in rows:
        names = list(row.get("calls") or [])
        oks = list(row.get("calls_ok") or [])
        out.append([n for i, n in enumerate(names) if (oks[i] if i < len(oks) else True)])
    return out


async def record_imagined(
    channel: str,
    fingerprint: str,
    examples: Sequence[tuple[Mapping[int, float], float, str]],
    lr_scale: float,
    *,
    now: datetime | None = None,
    db: Any = None,
) -> int:
    """Store imagined examples ``(values, label, side)`` of one channel, tagged imagined."""
    now = now or get_clock().now()
    d = _db(db)
    for values, label, side in examples:
        keys, vals = _vector(values)
        await d.query("CREATE $rid CONTENT $data", {"rid": _new_rid(), "data": {
            "kind": "imagined",
            "imagined": True,
            "channel": channel,
            "fingerprint": fingerprint,
            "keys": keys,
            "vals": vals,
            "labels": [{"tool": channel, "level": "imagined", "outcome": side,
                        "label": round(float(label), 4), "lr": round(float(lr_scale), 4)}],
            "created_at": now,
        }})
    return len(examples)


async def imagined_examples(channel: str | None = None, db: Any = None) -> list[dict[str, Any]]:
    if channel is None:
        return extract_rows(await _db(db).query(f"SELECT * FROM {TABLE} WHERE imagined = true"))
    return extract_rows(await _db(db).query(
        f"SELECT * FROM {TABLE} WHERE imagined = true AND channel = $ch", {"ch": channel}
    ))


async def delete_imagined(channel: str | None = None, db: Any = None) -> None:
    """Delete imagined examples (of one channel, or all)."""
    if channel is None:
        await _db(db).query(f"DELETE {TABLE} WHERE imagined = true")
    else:
        await _db(db).query(f"DELETE {TABLE} WHERE imagined = true AND channel = $ch", {"ch": channel})


async def prune(now: datetime | None = None, db: Any = None) -> None:
    """Delete turn rows older than ``striatum_example_retention_days``."""
    now = now or get_clock().now()
    cutoff = now - timedelta(days=settings.striatum_example_retention_days)
    await _db(db).query(f"DELETE {TABLE} WHERE kind = 'turn' AND created_at < $cutoff", {"cutoff": cutoff})
