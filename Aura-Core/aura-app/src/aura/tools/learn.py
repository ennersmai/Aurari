"""learn tool (P2-34): research a topic or link and keep it as concept cards.

Owner only (executor role gate, and ``_requester_role`` is checked again). On Titan the
research is a task graph that runs in the background and the cards are written when it
finishes; on other tiers one research loop runs now and the cards are written at once.
Offered only while ``library_enabled``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from aura.config import settings

logger = logging.getLogger(__name__)

TOOL_NAME = "learn"

TOOL_DEFINITION = {
    "name": TOOL_NAME,
    "description": (
        "Learn something into the library as concept cards. Give a topic to research, or a "
        "link as ref, or the text of a conversation or article as material ('learn this'). "
        "The cards are kept for later and offered when relevant."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "What to learn, e.g. 'parameterised SQL queries'."},
            "ref": {"type": "string", "description": "A link to start from or learn from."},
            "material": {"type": "string", "description": "Text to learn from directly (no research)."},
            "domain_tags": {"type": "array", "items": {"type": "string"},
                            "description": "Optional domains, e.g. security, ai, python."},
        },
    },
}


def _error(message: str) -> Dict[str, Any]:
    return {"status": "ERROR", "success": False, "result": "", "error": message}


async def run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    if not settings.library_enabled:
        return _error("The library is turned off. Do not call learn again.")
    if arguments.get("_requester_role") != "owner":
        return _error("learn is only available to the owner.")
    from aura.engines.library.learn import learn

    try:
        result = await learn(arguments)
    except Exception as exc:  # noqa: BLE001 - a failed learn is a failed call, not a failed turn
        logger.warning("learn failed: %s", exc)
        return _error("Learning failed: the research or the distillation raised an error.")
    if not result.ok:
        return _error(result.message)
    return {"status": "OK", "success": True, "result": result.message}
