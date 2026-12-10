"""repo_map tool (P2-36): map a registered workspace into library cards, one per module.

Owner only (executor role gate, and ``_requester_role`` is checked again). Offered only
while ``repo_map_enabled``, ``library_enabled`` and consult (a tier with helper calls)
are on. The Swift calls it makes are bounded by the repo_map caps, not by the turn's
consult limits; see :mod:`aura.engines.library.repo_map`.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)

TOOL_NAME = "repo_map"

TOOL_DEFINITION = {
    "name": TOOL_NAME,
    "description": (
        "Map a registered code workspace into library cards: one card per module (purpose, "
        "main files and functions, connections, gotchas) and one for the whole repository. "
        "Only modules whose files changed since the last map are mapped again. Code nodes "
        "on that workspace then get the cards of the modules they touch in their brief."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "workspace": {"type": "string", "description": "A registered workspace name."},
        },
        "required": ["workspace"],
    },
}


def _error(message: str) -> Dict[str, Any]:
    return {"status": "ERROR", "success": False, "result": "", "error": message}


async def run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    from aura.engines.library import repo_map as engine

    if not engine.mapping_available():
        return _error("The repo map is turned off or needs helper calls on this tier. Do not call repo_map again.")
    if arguments.get("_requester_role") != "owner":
        return _error("repo_map is only available to the owner.")
    workspace = arguments.get("workspace")
    if not isinstance(workspace, str) or not workspace.strip():
        return _error("workspace is required: a registered workspace name.")
    try:
        result = await engine.repo_map(workspace.strip(), requested_by="owner")
    except Exception as exc:  # noqa: BLE001 - a failed map is a failed call, not a failed turn
        logger.warning("repo_map failed: %s", exc)
        return _error("The repo map failed: git, the library or a helper raised an error.")
    if not result.ok:
        return _error(result.message)
    return {"status": "OK", "success": True, "result": result.message}
