"""load_skill tool (P2-20, Phase 2 plan 7.2): bring a skill to full presence.

Offered at full presence (like find_capability) while ``skill_presence_on``.
``load_skill(name)`` puts a stubbed or absent skill's instructions into the
context for the rest of the turn: the next rounds render it in the skills block.

Permission (D13), never a gate of its own: the requester must pass the
executor's role gate, and every tool the skill's active version needs must pass
the executor's ``call_refusal`` (role, tier, session). The skill must be live
(approved, not rejected, not retired). The executor has already checked the
load_skill call itself against the tier and the session.

Every call is recorded on the turn trace as a "skill_load" with the skill name,
its level before the call and the outcome. No model call.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from aura import turn_trace

logger = logging.getLogger(__name__)

TOOL_NAME = "load_skill"

TOOL_DEFINITION = {
    "name": TOOL_NAME,
    "description": (
        "Load a skill's full instructions by name, from the skills listed one line each or found "
        "with find_capability. The instructions are in your context from your next step until "
        "the end of this turn; then follow them."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The skill's name, exactly as listed."},
        },
        "required": ["name"],
    },
}


def _error(message: str) -> Dict[str, Any]:
    return {"status": "ERROR", "success": False, "result": "", "error": message}


_REASONS = {
    "unknown": "No skill has this name. Use find_capability to look for one.",
    "not_live": "This skill is not available (not approved, or retired).",
    "tool_not_allowed": "This skill needs a tool that is not available here, so it cannot be used.",
}


async def _count_card_use(offer: Any) -> None:
    """P2-34: a library card put in front of the model counts as applied. Never raises."""
    from aura.engines.library.search import is_card_offer

    if is_card_offer(offer) and offer.version == 0:
        try:
            from aura.engines.library.store import CardStore

            await CardStore().note_applied(offer.doc_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("load_skill: could not count card use (%s)", exc)


async def run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    from aura.executor import tool_presence
    from aura.executor.tool_executor import call_refusal, role_refusal

    if not tool_presence.skill_presence_on():
        return _error("load_skill is turned off. Do not call it again.")
    requester_role = arguments.get("_requester_role") or "guest"
    refusal = role_refusal(requester_role)
    if refusal is not None:
        return _error(refusal)
    name = arguments.get("name")
    if not isinstance(name, str) or not name.strip():
        return _error("name is required: the skill's name, exactly as listed.")
    name = name.strip()
    session = arguments.get("_session")
    presence = tool_presence.current()
    before = presence.skill_level(name) if presence is not None else "absent"

    def tool_ok(tool: str) -> bool:
        return call_refusal(tool, requester_role=requester_role, session=session) is None

    from aura.engines.learning.skill_index import loadable

    try:
        from aura.engines.library.search import is_card_name, loadable_card

        if is_card_name(name):  # P2-34: a library card ("card: <title>"), no tools needed
            offer = await loadable_card(name)
            reason = None if offer is not None else "unknown"
        else:
            offer, reason = await loadable(name, tool_ok)
    except Exception as exc:  # noqa: BLE001 - a store error is a failed call, not a failed turn
        logger.warning("load_skill: skill store unavailable (%s)", exc)
        offer, reason = None, "error"
    if offer is None:
        turn_trace.note_skill_load(name, before, reason or "refused")
        return _error(_REASONS.get(reason or "", "The skill could not be loaded right now."))

    if before == "full":
        if presence is not None and name not in presence.skills_requested:
            presence.skills_requested.append(name)  # FU-11: Striatum counts it as used
        turn_trace.note_skill_load(name, before, "already_full")
        return {
            "status": "OK",
            "success": True,
            "result": f"Skill {name} is already loaded; follow its instructions in your context.",
        }
    if presence is None or not presence.skills_on:
        # No presence to extend (not a chat turn): return the instructions as data.
        turn_trace.note_skill_load(name, before, "returned")
        return {
            "status": "OK",
            "success": True,
            "result": f"Instructions of skill {name}:\n{offer.body}",
        }
    # Keep the version the turn sampled when the skill was offered with one (G5-05).
    turn_offer = presence.skill_offer(name)
    if turn_offer is not None and turn_offer.body:
        offer = turn_offer
    presence.load_skill(offer)
    await _count_card_use(offer)
    turn_trace.note_skill_load(name, before, "loaded")
    return {
        "status": "OK",
        "success": True,
        "result": (
            f"Skill {name} loaded: its instructions are in your context from your next step. "
            "Follow them."
        ),
    }
