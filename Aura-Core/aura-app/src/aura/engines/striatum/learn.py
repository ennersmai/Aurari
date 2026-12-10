"""P2-24: Striatum labels and online updates after each owner turn.

Flow of one turn (striatum_mode shadow or on; nothing here runs while it is off):

1. On the reply path, after tool selection, the coordinator calls
   :func:`begin_turn` with data it already holds (no query, no featurizing): the
   message, goal ids, L1 route and stakes, emotion deviation, venue, role, the
   local time in ``settings.app_timezone`` and the conversation's last tools from
   an in-memory ring. It also snapshots the level each tool was offered at
   (full or stub; anything else is absent) before stub upgrades and
   find_capability promotions change it.
2. The tool loop reports each executed call ``(tool, succeeded)`` into
   :attr:`StriatumTurn.calls` through the coordinator's ``on_tool_result``.
3. In the post-response chain (never on the reply path) :func:`learn_turn`
   featurizes the turn, builds the labels (:func:`build_labels`, plan 8.1),
   applies them in chunks of ``striatum_update_chunk`` through
   ``StriatumStore.update_and_save`` (one writer lock, saved after each chunk),
   and writes the top features and the label set on the turn trace. Errors are
   logged and swallowed.
4. A later negative outcome for that turn (G5-03 correction or rephrase, or
   Mai's thumbs down) reaches :func:`on_outcome`, which relabels the turn's
   successful tools with ``striatum_label_failed``.

Labels (``settings.striatum_label_*``):

    full or stub, called, succeeded         striatum_label_success (1.0)
    called, failed; or turn corrected       striatum_label_failed  (0.3)
    full, not called                        striatum_label_unused  (0.1)
    absent, called, succeeded (a miss)      striatum_label_miss    (1.0) at
                                            striatum_miss_lr_scale (2x)
    stub not called, absent not called      no label (no evidence)

A tool called several times in a turn is labelled once: succeeded when any call
succeeded. ``find_capability`` is the miss mechanism, not a channel; it is never
labelled and never enters the recent-tool features.

Only owner turns learn (D13 and the card): guest turns have restricted tools, so
their labels would teach the wrong habits. Guest turns also never enter the
recent-tool ring.
"""

from __future__ import annotations

import logging
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from aura import turn_trace
from aura.clock import get_clock
from aura.config import settings
from aura.engines.striatum.features import (
    TurnContext,
    descriptor_for_tool,
    emotion_deviation_of,
    featurize,
)

logger = logging.getLogger(__name__)

FIND_CAPABILITY = "find_capability"

# conversation key -> last tools (name, succeeded), oldest first
_recent: "OrderedDict[str, deque[tuple[str, bool]]]" = OrderedDict()
# experience id -> (situation values, channels labelled as successful)
_learned: "OrderedDict[str, tuple[dict[int, float], list[str]]]" = OrderedDict()


def reset() -> None:
    """Forget the in-memory rings (tests)."""
    _recent.clear()
    _learned.clear()


def active() -> bool:
    return settings.striatum_mode != "off"


def local_now(now: datetime | None = None) -> datetime:
    """``now`` (default the clock) in ``settings.app_timezone``; UTC on a bad name."""
    now = now or get_clock().now()
    try:
        tz = ZoneInfo(settings.app_timezone)
    except Exception:  # noqa: BLE001 - a bad timezone name falls back to UTC
        tz = ZoneInfo("UTC")
    return now.astimezone(tz)


def conversation_key(conversation_id: str | None, user_id: str) -> str:
    return conversation_id or f"user:{user_id}"


@dataclass
class StriatumTurn:
    """What one owner turn hands from the reply path to the post-response chain."""

    situation: TurnContext
    levels: dict[str, str]                  # tool -> "full" | "stub" when offered
    key: str                                # conversation key (recent-tool ring)
    requester_role: str = "owner"
    presence: Any = None                    # ToolPresence; its ``found`` set is read after the turn
    calls: list[tuple[str, bool]] = field(default_factory=list)


@dataclass(frozen=True)
class Label:
    channel: str
    level: str      # full | stub | absent
    outcome: str    # success | failed | unused | miss
    label: float
    lr_scale: float
    via: str | None = None  # a miss: "find_capability" or "name" (called without it)

    def to_trace(self) -> dict[str, Any]:
        out = {
            "tool": self.channel, "level": self.level, "outcome": self.outcome,
            "label": round(self.label, 4), "lr": round(self.lr_scale, 4),
        }
        if self.via is not None:
            out["via"] = self.via
        return out


def offered_levels(offered_tools: Iterable[Any], presence: Any = None) -> dict[str, str]:
    """Snapshot of the turn's levels before upgrades: full and stub names (find_capability left out)."""
    levels: dict[str, str] = {}
    if presence is not None:
        for r in presence.stubs:
            levels[r.name] = "stub"
        for r in presence.full:
            levels[r.name] = "full"
    else:
        for r in offered_tools or ():
            name = getattr(r, "name", None)
            if isinstance(name, str):
                levels[name] = "full"
    levels.pop(FIND_CAPABILITY, None)
    return levels


def begin_turn(
    *,
    message: str,
    offered_tools: Iterable[Any],
    presence: Any,
    goal_context: Any,
    route: str | None,
    stakes: float | None,
    emotional_state: Any,
    venue: str | None,
    requester_role: str,
    conversation_id: str | None,
    user_id: str,
    now: datetime | None = None,
) -> StriatumTurn | None:
    """Collect an owner turn's situation from data the coordinator already has.

    No query and no featurizing here (that runs after the reply). None when
    striatum_mode is off or the requester is not the owner.
    """
    if not active() or requester_role != "owner":
        return None
    goal_ids: list[str] = []
    if goal_context is not None:
        focus = getattr(goal_context, "current_focus", None)
        for g in ([focus] if focus is not None else []) + list(getattr(goal_context, "active_goals", None) or []):
            gid = getattr(g, "goal_id", None)
            if gid and str(gid) not in goal_ids:
                goal_ids.append(str(gid))
    key = conversation_key(conversation_id, user_id)
    situation = TurnContext(
        message=message or "",
        # The recall packet exposes no entity names yet (open point); no e: features.
        entities=(),
        goal_ids=tuple(goal_ids),
        recent_tools=tuple(_recent.get(key, ())),
        route=route,
        stakes=stakes,
        emotion_deviation=emotion_deviation_of(emotional_state),
        venue=venue,
        requester_role=requester_role,
        now=local_now(now),
    )
    return StriatumTurn(
        situation=situation,
        levels=offered_levels(offered_tools, presence),
        key=key,
        requester_role=requester_role,
        presence=presence,
    )


def build_labels(
    levels: Mapping[str, str], calls: Sequence[tuple[str, bool]], found: Iterable[str] = ()
) -> list[Label]:
    """Labels of one turn from the offered levels, the executed calls and the
    find_capability results (plan 8.1 table). Pure; order: called tools in call
    order, then unused full tools by name."""
    s = settings
    found_set = set(found)
    called: dict[str, bool] = {}
    for name, ok in calls:
        if not isinstance(name, str) or name == FIND_CAPABILITY:
            continue
        called[name] = called.get(name, False) or bool(ok)
    out: list[Label] = []
    for name, ok in called.items():
        level = levels.get(name, "absent")
        if not ok:
            out.append(Label(name, level, "failed", s.striatum_label_failed, 1.0))
        elif level == "absent":
            # A miss: absent, then found through find_capability (or called by name) and used.
            via = "find_capability" if name in found_set else "name"
            out.append(Label(name, level, "miss", s.striatum_label_miss, s.striatum_miss_lr_scale, via))
        else:
            out.append(Label(name, level, "success", s.striatum_label_success, 1.0))
    for name in sorted(levels):
        if levels[name] == "full" and name not in called:
            out.append(Label(name, "full", "unused", s.striatum_label_unused, 1.0))
    return out


def _remember_recent(key: str, calls: Sequence[tuple[str, bool]]) -> None:
    ring = _recent.get(key)
    if ring is None:
        while len(_recent) >= settings.striatum_learn_max_conversations:
            _recent.popitem(last=False)
        ring = _recent[key] = deque(maxlen=max(1, settings.striatum_recent_tools))
    else:
        _recent.move_to_end(key)
    for name, ok in calls:
        if isinstance(name, str) and name != FIND_CAPABILITY:
            ring.append((name, bool(ok)))


def _remember_learned(experience_id: str | None, x: dict[int, float], labels: list[Label]) -> None:
    keep = settings.striatum_learn_keep_turns
    if not experience_id or keep <= 0:
        return
    good = [lb.channel for lb in labels if lb.outcome in ("success", "miss")]
    if not good:
        return
    _learned[experience_id] = (dict(x), good)
    _learned.move_to_end(experience_id)
    while len(_learned) > keep:
        _learned.popitem(last=False)


async def _model_and_store() -> tuple[Any, Any]:
    from aura.engines.striatum import store as striatum_store

    model = striatum_store.get_model()
    if model is None:
        model = await striatum_store.load_on_boot()
    return model, striatum_store.get_store()


def _ensure_channels(model: Any, names: Iterable[str], now: datetime) -> set[str]:
    """Create or refresh the channels of registered tools; returns the known names."""
    from aura.executor.tool_registry import get_tool_registry

    registry = get_tool_registry()
    known: set[str] = set()
    for name in names:
        record = registry.get(name)
        if record is not None:
            model.ensure_channel(name, descriptor_for_tool(record), now)
            known.add(name)
        elif model.has_channel(name):
            known.add(name)
    return known


async def _apply(model: Any, store: Any, items: list[tuple[str, Any, float, float]], now: datetime) -> int:
    """Update in chunks (each saved under the store's writer lock); save new channels too."""
    n = 0
    chunk = max(1, settings.striatum_update_chunk)
    for i in range(0, len(items), chunk):
        n += len(await store.update_and_save(model, items[i:i + chunk], now=now))
    if model.dirty_channels or model.removed_channels or model.shared_dirty:
        # Channels created without an update (offered stubs, or at scoring time) are saved too.
        await store.save(model, now=now)
    return n


async def learn_turn(turn: StriatumTurn | None, *, experience_id: Any = None) -> dict[str, Any] | None:
    """Featurize, label, update and save one owner turn. Post-response chain only.

    Returns the record written on the turn trace, or None when nothing ran.
    Never raises.
    """
    if turn is None or not active() or turn.requester_role != "owner":
        return None
    calls = list(turn.calls)
    try:
        fv = featurize(turn.situation)
        found = sorted(getattr(turn.presence, "found", ()) or ())
        labels = build_labels(turn.levels, calls, found)
        record: dict[str, Any] = {
            "mode": settings.striatum_mode,
            "features": fv.to_trace(),
            "labels": [lb.to_trace() for lb in labels],
            "found": found,
            "updates": 0,
        }
        model, store = await _model_and_store()
        if model is None:
            record["error"] = "no model"
            turn_trace.note_striatum(**record)
            return record
        now = get_clock().now()
        known = _ensure_channels(model, list(turn.levels) + [lb.channel for lb in labels], now)
        items = [(lb.channel, fv.values, lb.label, lb.lr_scale) for lb in labels if lb.channel in known]
        record["skipped"] = sum(1 for lb in labels if lb.channel not in known)
        record["updates"] = await _apply(model, store, items, now)
        _remember_learned(experience_id if isinstance(experience_id, str) else None, fv.values, labels)
        turn_trace.note_striatum(**record)
        return record
    except Exception as exc:  # noqa: BLE001 - learning never affects a turn
        logger.warning("striatum: learning failed (non-critical): %s", exc)
        turn_trace.note_striatum(error=type(exc).__name__)
        return None
    finally:
        _remember_recent(turn.key, calls)


async def on_outcome(experience_id: str, signal: str) -> None:
    """G5-03 / B1-03 outcome hook: a negative outcome relabels that turn's
    successful tools with ``striatum_label_failed`` (Mai corrected it). Never raises."""
    if signal != "negative" or not active():
        return
    entry = _learned.pop(experience_id, None)
    if entry is None:
        return
    x, channels = entry
    try:
        model, store = await _model_and_store()
        if model is None:
            return
        label = settings.striatum_label_failed
        items = [(name, x, label, 1.0) for name in channels if model.has_channel(name)]
        n = await _apply(model, store, items, get_clock().now())
        turn_trace.note_striatum(corrections=[
            {"tool": name, "label": round(label, 4)} for name, _, _, _ in items
        ], corrections_applied=n)
    except Exception as exc:  # noqa: BLE001
        logger.warning("striatum: correction failed (non-critical): %s", exc)


OutcomeHook = Callable[[str, str], Awaitable[None]]


def with_outcome_hook(other: OutcomeHook | None) -> OutcomeHook | None:
    """``other`` plus :func:`on_outcome` when Striatum is active; ``other`` unchanged when off."""
    if not active():
        return other
    if other is None:
        return on_outcome

    async def both(eid: str, signal: str) -> None:
        try:
            await other(eid, signal)
        finally:
            await on_outcome(eid, signal)

    return both
