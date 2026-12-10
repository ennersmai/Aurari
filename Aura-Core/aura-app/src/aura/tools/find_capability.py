"""find_capability tool (P2-19, Phase 2 plan 7.2): find a tool or skill for a need.

Always offered at full presence while ``tool_presence_enabled`` is on. A keyword
and trigram match over the name, one-liner and tags of every tool and skill the
requester may use. No model call. Returns the top names with their one-liners;
the tools among them become full for the next round of the turn, and with
skill presence on (P2-20) the skills among them are loadable with load_skill.

Permission (D13): only tools that pass the executor's own gates
(``call_refusal``: role, tier, session) and are visible in the registry (flag
gates, online) are searched, and only skills whose tools pass the same gates.
Every call is recorded on the turn trace as a "capability_miss" with the names
returned (never the need text).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable

from aura import turn_trace
from aura.config import settings

logger = logging.getLogger(__name__)

TOOL_NAME = "find_capability"

TOOL_DEFINITION = {
    "name": TOOL_NAME,
    "description": (
        "Find a tool or skill for a need when no offered tool fits. Describe the need in a few "
        "words, e.g. 'deploy a site' or 'plot sales data'. Returns up to five names with one line "
        "each; call one of the tools by name in your next step (its full schema is loaded)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "need": {"type": "string", "description": "What you need to do, in a few words."},
        },
        "required": ["need"],
    },
}

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by can do for from i in is it me my of on or please some that the "
    "this to with you your".split()
)


@dataclass(frozen=True)
class Capability:
    kind: str  # "tool" | "skill"
    name: str
    one_line: str
    tags: tuple[str, ...] = ()


def _norm(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _words(text: str) -> set[str]:
    return {_norm(w) for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def _trigrams(words: Iterable[str]) -> set[str]:
    grams: set[str] = set()
    for w in words:
        padded = f" {w} "
        grams.update(padded[i:i + 3] for i in range(len(padded) - 2))
    return grams


def score(need: str, cap: Capability) -> float:
    """Keyword hits (name hits weighted) plus the share of the need's trigrams found."""
    need_words = _words(need)
    if not need_words:
        return 0.0
    name_words = _words(cap.name)
    other_words = _words(cap.one_line) | _words(" ".join(cap.tags))
    name_hits = need_words & name_words
    other_hits = (need_words - name_hits) & other_words
    keyword = settings.find_capability_name_weight * len(name_hits) + len(other_hits)
    need_grams = _trigrams(need_words)
    target_grams = _trigrams(name_words | other_words)
    trigram = len(need_grams & target_grams) / len(need_grams) if need_grams else 0.0
    return keyword + trigram


def rank(need: str, caps: Iterable[Capability], limit: int | None = None) -> list[Capability]:
    """The best matches at or above ``find_capability_min_score``, best first (ties by name)."""
    limit = settings.find_capability_max_results if limit is None else limit
    scored = [(score(need, c), c) for c in caps]
    kept = [(s, c) for s, c in scored if s >= settings.find_capability_min_score]
    kept.sort(key=lambda x: (-x[0], x[1].kind, x[1].name))
    return [c for _, c in kept[:limit]]


def allowed_tools(requester_role: str, session: Any = None) -> list[Capability]:
    """Registry tools the requester may call, by the executor's own gates (D13)."""
    from aura.executor.tool_executor import call_refusal
    from aura.executor.tool_registry import get_tool_registry

    out: list[Capability] = []
    for record in get_tool_registry().all():  # flag-hidden tools are not listed
        if record.name == TOOL_NAME or record.health.status == "offline":
            continue
        if call_refusal(record.name, requester_role=requester_role, session=session) is not None:
            continue
        out.append(Capability("tool", record.name, record.one_line, tuple(record.tags)))
    return out


async def allowed_skills(requester_role: str, session: Any = None) -> list[Capability]:
    """Live skills whose tools all pass the executor's gates; none without the skill flags."""
    from aura.engines.learning.skill_index import live_stubs, selection_enabled
    from aura.executor.tool_executor import call_refusal

    if requester_role != "owner":
        return []
    cards: list[Capability] = []
    if settings.library_enabled:  # P2-34: library cards are found like skills
        try:
            from aura.engines.library.search import card_descriptors

            cards = [Capability("skill", d.name, d.one_line, d.tags) for d in await card_descriptors()]
        except Exception as exc:  # noqa: BLE001
            logger.warning("find_capability: library unavailable (%s)", exc)
    if not selection_enabled():
        return cards

    def tool_ok(name: str) -> bool:
        return call_refusal(name, requester_role=requester_role, session=session) is None

    try:
        stubs = await live_stubs(tool_allowed=tool_ok)
    except Exception as exc:  # noqa: BLE001 - no skills is a valid answer
        logger.warning("find_capability: skills unavailable (%s)", exc)
        return cards
    return [Capability("skill", s.name, s.one_line, tuple(s.tags)) for s in stubs] + cards


async def find(need: str, *, requester_role: str, session: Any = None) -> list[Capability]:
    """Top matches among the allowed tools and skills. No model call."""
    caps = allowed_tools(requester_role, session) + await allowed_skills(requester_role, session)
    return rank(need, caps)


def _error(message: str) -> Dict[str, Any]:
    return {"status": "ERROR", "success": False, "result": "", "error": message}


async def run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    if not settings.tool_presence_enabled:
        return _error("find_capability is turned off. Do not call it again.")
    requester_role = arguments.get("_requester_role") or "guest"
    if requester_role != "owner":
        return _error("Tool use is not available to this user.")
    need = arguments.get("need")
    if not isinstance(need, str) or not need.strip():
        return _error("need is required: describe what you need in a few words.")

    found = await find(need, requester_role=requester_role, session=arguments.get("_session"))
    turn_trace.note_capability_miss([c.name for c in found])

    from aura.executor import tool_presence

    presence = tool_presence.current()
    if presence is not None:
        presence.promote([c.name for c in found if c.kind == "tool"])

    if not found:
        text = "No tool or skill matches this need. Answer without one, or say what is missing."
    else:
        lines = [f"- {c.kind} {c.name}: {c.one_line}" for c in found]
        text = (
            "Matches (call a tool by name; its full schema is loaded for your next step):\n"
            + "\n".join(lines)
        )
        # P2-20: the skills found are loadable (they passed the same gates as load_skill).
        if tool_presence.skill_presence_on() and any(c.kind == "skill" for c in found):
            text += "\nTo follow a skill, call load_skill with its name; its instructions are loaded."
    return {"status": "OK", "success": True, "result": text}
