"""Rolling per-conversation summary (P2-40, plan 15.1).

One ``conversation_summary`` row per conversation key (the app conversation id,
or a Discord DM or channel venue; see ``context_budget.conversation_key``). The
row id is derived from the key and every read checks the stored key, so a
summary is only ever returned for its own conversation.

:func:`maybe_update` runs in the post-response chain, after the reply: when the
turn left messages out of the verbatim history, the L5 model folds the messages
older than the history floor that the summary does not cover yet into it (max
``context_summary_max_tokens``). Every failure is logged and swallowed.

No ``datetime.now()`` here (``get_clock()`` only).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from aura.clock import get_clock
from aura.config import settings
from aura.db.query_utils import extract_rows, to_record_id
from aura.engines.recall.assembly import estimate_tokens

logger = logging.getLogger(__name__)

TABLE = "conversation_summary"

SUMMARY_SYSTEM = (
    "You maintain a short running summary of the older part of a conversation between "
    "a user and Aura. Merge the new messages into the existing summary. Keep decisions, "
    "commitments, names, numbers, open questions and preferences; drop small talk. Write "
    "plain prose or terse bullets in the third person, at most {max_tokens} tokens. "
    "Output only the summary."
)


def _db(db: Any) -> Any:
    if db is not None:
        return db
    from aura.db.client import get_db_client

    return get_db_client()


def _rid(key: str) -> Any:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return to_record_id(f"{TABLE}:{digest}")


async def load(key: str, db: Any = None) -> dict[str, Any] | None:
    """The stored row for ``key`` (its own conversation only), or None."""
    if not key:
        return None
    rows = extract_rows(await _db(db).query("SELECT * FROM $rid", {"rid": _rid(key)}))
    for row in rows:
        if isinstance(row, dict) and row.get("conversation") == key:
            return row
    return None


async def load_text(key: str | None, db: Any = None) -> str | None:
    """The summary text for ``key``; None when there is none or on any error."""
    if not key:
        return None
    try:
        row = await load(key, db)
    except Exception as exc:  # noqa: BLE001 - a missing summary never blocks a turn
        logger.warning("conversation summary read failed: %s", exc)
        return None
    text = (row or {}).get("summary")
    return text if isinstance(text, str) and text.strip() else None


async def save(
    key: str, summary: str, covered_hash: str | None, covered_messages: int,
    model: str | None = None, db: Any = None,
) -> None:
    db = _db(db)
    now = get_clock().now()
    existing = await load(key, db)
    data = {
        "conversation": key,
        "summary": summary,
        "covered_hash": covered_hash,
        "covered_messages": int(covered_messages),
        "tokens": estimate_tokens(summary),
        "model": model,
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
    }
    await db.query("UPSERT $rid CONTENT $data", {"rid": _rid(key), "data": data})


def _clip(text: str, max_tokens: int) -> str:
    text = (text or "").strip()
    max_chars = max_tokens * settings.recall_chars_per_token
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    space = cut.rfind(" ")
    return (cut[:space] if space > max_chars // 2 else cut).rstrip() + " ..."


def _anchor(older: list[dict[str, Any]], i: int) -> str:
    from hashlib import sha256
    from aura.orchestrator.context_budget import fingerprint

    previous = fingerprint(older[i - 1]) if i else ""
    return sha256(f"{previous}:{fingerprint(older[i])}".encode()).hexdigest()


def _new_messages(older: list[dict[str, Any]], covered_hash: str | None,
                  covered_messages: int = 0) -> list[dict[str, Any]]:
    """Resume nearest the stored offset, including legacy single-message hashes."""
    from aura.orchestrator.context_budget import fingerprint

    offset = min(len(older), max(0, covered_messages))
    if covered_hash:
        for distance in range(len(older) + 1):
            for i in (offset - 1 - distance, offset - 1 + distance):
                if 0 <= i < len(older) and covered_hash in (fingerprint(older[i]), _anchor(older, i)):
                    return older[i + 1:]
    return older[offset:]


def _within_input_budget(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Oldest first, up to ``context_summary_input_max_tokens`` (at least one message)."""
    out: list[dict[str, Any]] = []
    used = 0
    for m in messages:
        cost = estimate_tokens(str(m.get("content") or ""))
        if out and used + cost > settings.context_summary_input_max_tokens:
            break
        out.append(m)
        used += cost
    return out


def _prompt(previous: str | None, messages: list[dict[str, Any]]) -> str:
    max_msg_chars = settings.context_summary_input_max_tokens * settings.recall_chars_per_token
    lines = [
        f"{m.get('role', 'user')}: {str(m.get('content') or '')[:max_msg_chars]}" for m in messages
    ]
    return (
        f"<existing_summary>\n{previous or '(none yet)'}\n</existing_summary>\n"
        f"<new_messages>\n" + "\n".join(lines) + "\n</new_messages>"
    )


async def maybe_update(layers: Any, plan: Any, db: Any = None) -> str:
    """Fold the older messages of ``plan``'s conversation into its summary.

    Returns what happened (``no_key``, ``not_needed``, ``up_to_date``,
    ``updated``, ``empty`` or ``failed``). Never raises.
    """
    try:
        key = getattr(plan, "key", None)
        if not key:
            return "no_key"
        if not settings.layer_l5_enabled:
            # The cockpit's L5 switch also covers this background call (supervisor review).
            return "l5_disabled"
        if not plan.overflow:
            return "not_needed"
        history = list(plan.full_history)
        older = history[: max(0, len(history) - plan.floor_messages)]
        if not older:
            return "not_needed"
        row = await load(key, db)
        new = _new_messages(older, (row or {}).get("covered_hash"), int((row or {}).get("covered_messages") or 0))
        if not new:
            return "up_to_date"
        batch = _within_input_budget(new)
        model = settings.active_l5_model
        text = await layers.plain_call(
            model=model,
            system=SUMMARY_SYSTEM.format(max_tokens=settings.context_summary_max_tokens),
            user=_prompt((row or {}).get("summary"), batch),
            max_tokens=settings.context_summary_max_tokens,
            temperature=settings.context_summary_temperature,
        )
        text = _clip(str(text or ""), settings.context_summary_max_tokens)
        if not text:
            return "empty"
        covered = len(older) - len(new) + len(batch)
        await save(key, text, _anchor(older, covered - 1), covered, model=model, db=db)
        return "updated"
    except Exception as exc:  # noqa: BLE001 - a summary never blocks or breaks a turn
        logger.warning("conversation summary update failed: %s", exc)
        return "failed"
