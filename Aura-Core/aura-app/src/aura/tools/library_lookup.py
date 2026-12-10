"""library_lookup tool (P2-34): keyword and tag search over the learning library cards.

No model call. Owner only (executor role gate plus the check here). Offered only while
``library_enabled``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from aura.config import settings

logger = logging.getLogger(__name__)

TOOL_NAME = "library_lookup"

TOOL_DEFINITION = {
    "name": TOOL_NAME,
    "description": (
        "Search the learning library of concept cards (what you learned about how to do "
        "things and why) by keywords or tags. Returns the best cards in full."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keywords or a tag, e.g. 'sql injection'."},
        },
        "required": ["query"],
    },
}


def _error(message: str) -> Dict[str, Any]:
    return {"status": "ERROR", "success": False, "result": "", "error": message}


async def run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    if not settings.library_enabled:
        return _error("The library is turned off. Do not call library_lookup again.")
    if arguments.get("_requester_role") != "owner":
        return _error("library_lookup is only available to the owner.")
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        return _error("query is required: keywords or a tag.")
    from aura.engines.library.search import search

    try:
        from aura.llm.embeddings import get_embeddings_client

        hits = await search(query, embed=get_embeddings_client().embed)
    except Exception as exc:  # noqa: BLE001 - a store error is a failed call
        logger.warning("library_lookup failed: %s", exc)
        return _error("The library could not be read right now.")
    if not hits:
        return {"status": "OK", "success": True, "result": "No library card matches this query."}
    text = "\n\n".join(card.body() for _, card in hits)
    return {"status": "OK", "success": True, "result": text}
