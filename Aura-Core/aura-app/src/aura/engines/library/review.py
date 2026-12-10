"""Dreaming step of the learning library (P2-34).

``run_dream`` does three things, each only when the library flag is on:

1. distils finished Titan learn research into cards (``process_pending``);
2. cards past ``review_by`` get a refresh proposal on the agenda, once each;
3. cards never applied since ``library_never_applied_days`` after they were learned are
   listed for review in one agenda item.

Every proposal goes through ``may_initiate`` (so the autonomy slider, mutes, the kill
switch and the budget apply) and ``AgendaService`` (an item always has refs: the card
ids). Nothing here calls a model except step 1's distillation. Never raises.
"""

from __future__ import annotations

import logging
from typing import Any

from aura.autonomy import controls
from aura.autonomy.agenda import AgendaService
from aura.clock import get_clock
from aura.config import settings
from aura.engines.library.store import CardStore

logger = logging.getLogger(__name__)

SOURCE = "library"
REFRESH_PRIORITY = 0.4
UNUSED_PRIORITY = 0.3


async def run_dream(llm_layers: Any = None, db: Any = None) -> dict[str, int]:
    """One dreaming pass; returns counts (distilled, refresh_proposed, unused_listed, refused)."""
    out = {"distilled": 0, "refresh_proposed": 0, "unused_listed": 0, "refused": 0}
    if not settings.library_enabled:
        return out
    try:
        store = CardStore(db)
        agenda = AgendaService(db)
        now = get_clock().now()

        client = getattr(llm_layers, "client", None)
        if client is not None:
            from aura.engines.library.learn import process_pending

            out["distilled"] = len(await process_pending(store=store, client=client))

        budget = settings.library_review_max_per_cycle
        for card in await store.stale(now):
            if budget <= 0:
                break
            decision = await controls.may_initiate(
                "needs_decision", now=now, source=SOURCE, refs=[card.id], spend=False, db=db)
            if not decision.allowed:
                out["refused"] += 1
                break  # the gate is level- or kind-wide: the rest would be refused the same way
            when = card.review_by.date().isoformat() if card.review_by else "its review date"
            await agenda.create(
                "needs_decision",
                f"The library card \"{card.title}\" was due for review on {when}. "
                f"Shall I refresh it (research it again and rewrite the card)?",
                refs=[card.id], priority=REFRESH_PRIORITY, source=SOURCE,
            )
            await store.mark(card.id, refresh_proposed_at=now)
            out["refresh_proposed"] += 1
            budget -= 1

        unused = await store.never_applied(now)
        if unused and budget > 0:
            shown = unused[: settings.library_review_max_per_cycle or 1]
            decision = await controls.may_initiate(
                "observation", now=now, source=SOURCE, refs=[c.id for c in unused], spend=False, db=db)
            if decision.allowed:
                titles = ", ".join(f"\"{c.title}\"" for c in shown)
                await agenda.create(
                    "observation",
                    f"{len(unused)} library card(s) were never used in {settings.library_never_applied_days} "
                    f"days: {titles}. Keep, rewrite or delete them?",
                    refs=[c.id for c in unused], priority=UNUSED_PRIORITY, source=SOURCE,
                )
                for c in unused:
                    await store.mark(c.id, unused_listed_at=now)
                out["unused_listed"] = len(unused)
            else:
                out["refused"] += 1
    except Exception as exc:  # noqa: BLE001 - the dreaming cycle goes on
        logger.warning("library dream step failed (non-critical): %s", exc)
    return out
