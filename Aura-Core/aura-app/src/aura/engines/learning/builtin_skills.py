"""FU-05: seed the built-in skill documents (Council, Diverge, Crystallize and, P2-35,
security review) at startup."""

from __future__ import annotations

import logging
from typing import Any

from aura.config import settings

logger = logging.getLogger(__name__)


async def seed_all(store: Any) -> list[str]:
    """Seed each flag-enabled built-in skill; one failure never stops the others.

    Returns the names of the skills that were seeded (or already present).
    """
    from aura.engines.goal import crystallize
    from aura.engines.learning import review_skills
    from aura.tools import council, diverge

    plan = [
        ("council", bool(settings.council_enabled), council.seed_council_skill),
        ("diverge", bool(settings.diverge_enabled), diverge.seed_diverge_skill),
        ("crystallize", bool(settings.goals_v3_enabled), crystallize.seed_crystallize_skill),
        ("security review", bool(settings.review_triggers_enabled),
         review_skills.seed_security_review_skill),
    ]
    seeded: list[str] = []
    for name, enabled, seed in plan:
        if not enabled:
            continue
        try:
            await seed(store)
            seeded.append(name)
        except Exception as e:  # noqa: BLE001
            logger.warning("Seeding built-in skill %s failed (non-fatal): %s", name, e)
    return seeded
