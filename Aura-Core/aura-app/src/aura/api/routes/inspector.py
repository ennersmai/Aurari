"""Mind Inspector API (P2-15a): the turn view.

``GET /inspector/turns?limit=&before=`` pages the stored turn traces, newest
first (no spans; ``next_before`` is the cursor for the next page).
``GET /inspector/turns/{turn_id}`` returns one turn with its spans, prompt
blocks, consult calls and total cost. Names, counts, timings only.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from aura import turn_trace
from aura.config import settings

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
