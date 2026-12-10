"""One context budget per turn, split between history and memory (P2-40, plan 15.1).

Pure Python, no model call, no database, no system clock (the caller passes a
clock). Used by the coordinator only while ``settings.context_budget_enabled``
is on; with the flag off nothing here runs.

::

    context_budget_tokens (per tier)
     ├─ history floor: the last N exchanges, verbatim, always (history_floor_exchanges)
     ├─ flexible part, split by signals:
     │    memory share = clamp(base + w_r * reach_back - w_c * continuity, min, max)
     │    history share = the rest
     ├─ older history beyond what fits: one rolling summary (max 400 tokens)
     └─ memory budget not used by recall flows back to history

How this composes with the P2-18 prompt budget (``prompt_budget_total_tokens``):
P2-40 decides the split *before* the prompt is built (which history messages,
whether the summary goes in, recall's ``token_budget``). P2-18 still runs last
on the finished prompt as the safety net. When the context it gets carries a
history floor (``SynthesisContext.history_floor_messages``), P2-18 never drops
below ``max(prompt_budget_history_floor_messages, that floor)`` messages, and
drops in this order: oldest verbatim history above the floor, the summary,
the lowest-ranked recall items, then stubs. The VRAM safeguard
(``inference_context_length``) also keeps the floor. A floor message too large
for any budget is truncated with a marker here instead of being dropped.
"""

from __future__ import annotations

import hashlib
import re
import string
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aura.config import settings
from aura.engines.recall.assembly import estimate_tokens
from aura.engines.recall.query import _STOP_WORDS
from aura.engines.recall.timeexpr import parse_range

TRUNCATION_MARKER = "\n[... {n} tokens of this message omitted ...]"

# Phrases that reach past the visible conversation (plan 15.1).
_REACH_PHRASES = re.compile(
    r"\b(?:last\s+time|remember|remind\s+me|you\s+said|you\s+told\s+me|i\s+told\s+you|"
    r"we\s+(?:said|decided|agreed|discussed|talked)|did\s+we|have\s+we|earlier\s+you|"
    r"back\s+when|previously|the\s+other\s+day)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?]\s+|\n+")
_TOKEN = re.compile(r"[\w'\-]+")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _content_words(text: str) -> set[str]:
    words = {w.strip(string.punctuation).lower() for w in (text or "").split()}
    return {w for w in words if w and w not in _STOP_WORDS}


def message_entities(text: str) -> list[str]:
    """Proper-noun-like words of ``text``: capitalised, not a sentence's first word.

    Cheap and model-free; good enough to tell "Sluice" from "what". Stop words
    and the pronoun "I" are never entities.
    """
    found: list[str] = []
    seen: set[str] = set()
    for sentence in _SENTENCE_END.split(text or ""):
        tokens = _TOKEN.findall(sentence)
        for token in tokens[1:]:
            if token[:1].isupper() and token.lower() not in _STOP_WORDS and len(token) > 1:
                key = token.lower()
                if key not in seen:
                    seen.add(key)
                    found.append(token)
    return found


def _history_text(history: list[dict[str, Any]]) -> str:
    return " ".join(str(m.get("content") or "") for m in history if isinstance(m, dict)).lower()


def _mentions(entity: str, text_lower: str) -> bool:
    return re.search(r"\b" + re.escape(entity.lower()) + r"\b", text_lower) is not None


def is_short_reply(message: str, recent_history: list[dict[str, Any]], entities: list[str]) -> bool:
    """A few words that name nothing new: "yes, do it", "why?", "ok go"."""
    words = (message or "").split()
    if not words or len(words) > settings.context_short_reply_max_words:
        return False
    text = _history_text(recent_history)
    return all(_mentions(e, text) for e in entities)


def continuity(
    message: str, recent_history: list[dict[str, Any]], entities: list[str] | None = None,
) -> float:
    """How much ``message`` continues the recent thread, 0 to 1.

    Word overlap (content words) with the last few messages, averaged with the
    share of the message's entities already named there; a short reply after
    a non-empty history scores ``context_short_reply_continuity``.
    """
    entities = list(entities or [])
    recent = list(recent_history or [])[-settings.context_continuity_window_messages:]
    if not recent:
        return 0.0
    if is_short_reply(message, recent, entities):
        return float(settings.context_short_reply_continuity)
    words = _content_words(message)
    if not words:
        return 0.0
    recent_words = _content_words(_history_text(recent))
    score = len(words & recent_words) / len(words)
    if entities:
        text = _history_text(recent)
        named = sum(1 for e in entities if _mentions(e, text)) / len(entities)
        score = (score + named) / 2
    return _clamp(score, 0.0, 1.0)


def reach_back(
    message: str,
    history: list[dict[str, Any]],
    entities: list[str] | None,
    l1_route: str | None,
    clock: Any,
    conversation_started: datetime | None = None,
) -> float:
    """Signs ``message`` reaches past the visible conversation, 0 to 1.

    A time expression whose range starts before the conversation started
    (``conversation_started``, or now when unknown), entities not in the
    visible history, phrases such as "last time" or "you said", and the L1
    route ``teach``. Each adds its weight; the sum is capped at 1.
    """
    now = clock.now()
    started = conversation_started or now
    score = 0.0
    rng = parse_range(message or "", now)
    if rng is not None and rng[0] < started:
        score += settings.context_reach_time_weight
    entities = list(entities or [])
    if entities:
        text = _history_text(history or [])
        novel = sum(1 for e in entities if not _mentions(e, text)) / len(entities)
        score += settings.context_reach_entity_weight * novel
    if _REACH_PHRASES.search(message or ""):
        score += settings.context_reach_phrase_weight
    if l1_route == "teach":
        score += settings.context_reach_teach_weight
    return _clamp(score, 0.0, 1.0)


def memory_share(continuity_score: float, reach_back_score: float) -> float:
    return _clamp(
        settings.context_memory_share_base
        + settings.context_memory_share_reach_weight * reach_back_score
        - settings.context_memory_share_continuity_weight * continuity_score,
        settings.context_memory_share_min,
        settings.context_memory_share_max,
    )


def truncate_message(message: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], bool]:
    """``message`` with its content cut to about ``max_tokens`` and a marker."""
    content = message.get("content")
    if not isinstance(content, str):
        return message, False
    tokens = estimate_tokens(content)
    if tokens <= max_tokens:
        return message, False
    keep_chars = max(0, max_tokens * settings.recall_chars_per_token - 60)
    omitted = estimate_tokens(content[keep_chars:])
    out = dict(message)
    out["content"] = content[:keep_chars] + TRUNCATION_MARKER.format(n=omitted)
    return out, True


def _cost(message: dict[str, Any]) -> int:
    content = message.get("content") if isinstance(message, dict) else None
    return estimate_tokens(content) if isinstance(content, str) else 0


def split(
    profile: Any,
    message: str,
    history: list[dict[str, Any]],
    *,
    entities: list[str] | None = None,
    l1_route: str | None = None,
    clock: Any,
    conversation_started: datetime | None = None,
    floor_messages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The turn's split: ``{history_floor_tokens, memory_budget, history_budget}``.

    Also returns ``continuity``, ``reach_back``, ``memory_share`` and
    ``total``. ``history_budget`` is for history beyond the floor (older
    verbatim messages and the summary). ``floor_messages`` are the floor's
    messages as they will be sent (truncated); by default the last
    ``history_floor_exchanges`` exchanges of ``history``, truncated.
    """
    entities = message_entities(message) if entities is None else list(entities)
    if floor_messages is None:
        n = profile.history_floor_exchanges * 2
        tail = history[-n:] if n else []
        floor_messages = [truncate_message(m, settings.context_message_max_tokens)[0] for m in tail]
    cont = continuity(message, history, entities)
    reach = reach_back(message, history, entities, l1_route, clock, conversation_started)
    share = memory_share(cont, reach)
    total = int(profile.context_budget_tokens)
    floor_tokens = sum(_cost(m) for m in floor_messages)
    flexible = max(0, total - floor_tokens)
    memory_budget = int(flexible * share)
    return {
        "continuity": round(cont, 4),
        "reach_back": round(reach, 4),
        "memory_share": round(share, 4),
        "total": total,
        "history_floor_tokens": floor_tokens,
        "memory_budget": memory_budget,
        "history_budget": flexible - memory_budget,
    }


def conversation_key(conversation_id: str | None, venue: str) -> str | None:
    """The rolling-summary key: the app conversation id, or the Discord venue
    (a DM or one guild channel, whose history the bot keeps per channel)."""
    if conversation_id:
        return f"conv:{conversation_id}"
    if venue and venue != "app":
        return f"venue:{venue}"
    return None


def fingerprint(message: dict[str, Any]) -> str:
    raw = f"{message.get('role', '')}\x00{message.get('content', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class ContextPlan:
    """One turn's history/memory decision and what it actually used."""

    key: str | None
    full_history: list[dict[str, Any]]
    window: list[dict[str, Any]]  # full history under the client's message ceiling
    floor_messages: int
    signals: dict[str, Any]
    history_budget: int
    memory_budget: int
    summary: str | None = None
    summary_tokens: int = 0
    unused_memory: int = 0
    memory_tokens: int = 0
    dedup_dropped: int = 0
    kept: int = 0
    truncated: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    summary_in_prompt: str | None = None
    history_tokens: int = 0

    # -- fitting -------------------------------------------------------------

    def _fit(self, budget: int) -> tuple[list[dict[str, Any]], int, int, int]:
        """Floor (truncated) plus older messages newest first within ``budget``."""
        out: list[dict[str, Any]] = []
        used_floor = used_extra = truncated = 0
        for i, msg in enumerate(reversed(self.window)):
            sent, cut = truncate_message(msg, settings.context_message_max_tokens)
            cost = _cost(sent)
            if i >= self.floor_messages:
                if used_extra + cost > budget:
                    break
                used_extra += cost
            else:
                used_floor += cost
            truncated += int(cut)
            out.append(sent)
        out.reverse()
        return out, used_floor + used_extra, truncated, len(out)

    def refit(self) -> None:
        """Choose the verbatim history (and whether the summary goes in)."""
        budget = self.history_budget
        hist, used, truncated, kept = self._fit(budget)
        summary = None
        if kept < len(self.full_history) and self.summary:
            summary = self.summary
            hist, used, truncated, kept = self._fit(max(0, budget - self.summary_tokens))
        self.history, self.history_tokens, self.truncated, self.kept = hist, used, truncated, kept
        self.summary_in_prompt = summary

    @property
    def overflow(self) -> bool:
        """Some messages of the conversation are not in the verbatim history."""
        return self.kept < len(self.full_history)

    def use_summary(self, summary: str | None) -> None:
        summary = (summary or "").strip() or None
        self.summary = summary
        self.summary_tokens = estimate_tokens(summary) if summary else 0
        self.refit()

    def absorb_memory(self, memory_tokens: int, dedup_dropped: int = 0) -> None:
        """Recall used ``memory_tokens``; the rest of its budget flows to history."""
        self.memory_tokens = max(0, int(memory_tokens))
        self.unused_memory = max(0, self.memory_budget - self.memory_tokens)
        self.dedup_dropped = int(dedup_dropped)
        self.history_budget += self.unused_memory
        self.refit()

    def history_user_texts(self) -> list[str]:
        """Original texts of the user messages in the verbatim history (for recall dedup)."""
        included = self.window[len(self.window) - self.kept:] if self.kept else []
        return [
            str(m.get("content")) for m in included
            if isinstance(m, dict) and m.get("role") == "user" and m.get("content")
        ]

    def trace_record(self) -> dict[str, Any]:
        """Numbers only, for the turn trace and the inspector (never text)."""
        return {
            **self.signals,
            "floor_messages": self.floor_messages,
            "memory_budget": self.memory_budget,
            "history_budget": self.history_budget,
            "unused_memory_tokens": self.unused_memory,
            "history_tokens": self.history_tokens,
            "summary_tokens": self.summary_tokens if self.summary_in_prompt else 0,
            "memory_tokens": self.memory_tokens,
            "history_messages": self.kept,
            "history_messages_left_out": len(self.full_history) - self.kept,
            "truncated_messages": self.truncated,
            "summary_inserted": self.summary_in_prompt is not None,
            "dedup_dropped": self.dedup_dropped,
        }


def plan_turn(
    profile: Any,
    message: str,
    history: list[dict[str, Any]] | None,
    *,
    context_limit: int | None,
    l1_route: str | None,
    clock: Any,
    conversation_started: datetime | None = None,
    key: str | None = None,
) -> ContextPlan:
    """Split the budget and choose a first verbatim history (before recall).

    ``context_limit`` (from the client) is only a hard ceiling on the number of
    messages. The history chosen here only grows later (unused memory tokens),
    so the recall dedup against it is safe.
    """
    full = [m for m in (history or []) if isinstance(m, dict)]
    window = full[-context_limit:] if context_limit else list(full)
    floor_n = min(len(window), profile.history_floor_exchanges * 2)
    floor_msgs = [
        truncate_message(m, settings.context_message_max_tokens)[0]
        for m in (window[-floor_n:] if floor_n else [])
    ]
    numbers = split(
        profile, message, window, l1_route=l1_route, clock=clock,
        conversation_started=conversation_started, floor_messages=floor_msgs,
    )
    signals = {
        "continuity": numbers["continuity"],
        "reach_back": numbers["reach_back"],
        "memory_share": numbers["memory_share"],
        "budget_total": numbers["total"],
        "history_floor_tokens": numbers["history_floor_tokens"],
    }
    plan = ContextPlan(
        key=key,
        full_history=full,
        window=window,
        floor_messages=floor_n,
        signals=signals,
        history_budget=numbers["history_budget"],
        memory_budget=numbers["memory_budget"],
    )
    plan.refit()
    return plan
