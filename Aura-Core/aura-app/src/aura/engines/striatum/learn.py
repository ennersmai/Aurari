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
   Before the updates it records the turn's presence block (P2-25,
   :func:`_presence_record`): the levels of the selector that offered the turn,
   the levels Striatum would choose (shadow: computed here, after the reply, with
   the pre-update weights; on: the levels it chose), the called tools and the
   offer tokens per tool. ``aura.engines.striatum.metrics`` reads these blocks.
   After the updates it writes the turn's example row (P2-26,
   ``examples.record_turn``: feature hashes, labels, called tools; no text) for
   the dream's replay and habit mining.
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
labelled and never enters the recent-tool features. ``load_skill`` (P2-20, the skill
loader) is a meta tool too and is treated the same (``META_TOOLS``).

Only owner turns learn (D13 and the card): guest turns have restricted tools, so
their labels would teach the wrong habits. Guest turns also never enter the
recent-tool ring.

Skills and library cards as channels (FU-11). With skill presence on, every skill
and card the turn offered is a channel next to the tools, named with a prefix so
it can never collide with a tool (tool names are ``[A-Za-z0-9_-]`` function names,
never with a colon):

    skill:<skill name>       a live skill (descriptor: name, when_to_use, tags, kind:skill)
    card:<card title>        a library card, presence name "card: <title>" (kind:card)

Labels (:func:`build_skill_labels`, same ``striatum_label_*`` values):

    full at offer, used, turn ok            success (1.0)
    full at offer, used, a call failed      failed  (0.3)
    full at offer, not used                 unused  (0.1)
    stub or absent, loaded with load_skill  miss    (1.0 at striatum_miss_lr_scale),
                                            failed when a call of the turn failed
    stub, not loaded                        no label

"Used" for a skill that was full from the start: ``load_skill`` was called on it
(``ToolPresence.skills_requested``) or a tool its offered version needs succeeded.
A card has no tools, so a full card is used only when the model loaded it by name.
"The turn succeeded": no executed call (meta tools aside) failed; a later negative
outcome relabels it like a tool (:func:`on_outcome`). Guest turns never reach this
(owner only, as for tools); with skill presence off the presence has no skills and
nothing here changes.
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
from aura.engines.library.store import CARD_PREFIX
from aura.executor.tool_presence import LOAD_SKILL
from aura.engines.striatum.features import (
    ChannelDescriptor,
    TurnContext,
    descriptor_for_tool,
    emotion_deviation_of,
    featurize,
    featurize_descriptor,
)

logger = logging.getLogger(__name__)

FIND_CAPABILITY = "find_capability"
# Meta tools (always placed by the presence builder): never channels, never labelled,
# never in the recent-tool ring.
META_TOOLS = frozenset((FIND_CAPABILITY, LOAD_SKILL))

# FU-11: channel name prefixes of skills and library cards (never a tool name: no colon).
SKILL_CHANNEL_PREFIX = "skill:"
CARD_CHANNEL_PREFIX = "card:"
# The presence name of a library card is "card: <title>" (P2-34).
_CARD_PRESENCE_PREFIX = CARD_PREFIX


def skill_channel(presence_name: str) -> str:
    """Channel of a skill or card presence name: ``skill:<name>`` or ``card:<title>``."""
    if presence_name.startswith(_CARD_PRESENCE_PREFIX):
        return CARD_CHANNEL_PREFIX + presence_name[len(_CARD_PRESENCE_PREFIX):]
    return SKILL_CHANNEL_PREFIX + presence_name


def is_skill_channel(channel: str) -> bool:
    return isinstance(channel, str) and channel.startswith((SKILL_CHANNEL_PREFIX, CARD_CHANNEL_PREFIX))


def skill_descriptor(presence_name: str, one_line: str = "", tags: Sequence[str] = ()) -> ChannelDescriptor:
    """Descriptor of a skill or card channel: ``featurize_descriptor(name, one_line, tags)``
    on the bare name (no prefix word) plus a ``kind:skill`` or ``kind:card`` tag."""
    card = presence_name.startswith(_CARD_PRESENCE_PREFIX)
    base = presence_name[len(_CARD_PRESENCE_PREFIX):] if card else presence_name
    return featurize_descriptor(base, one_line or "", (*tags, "kind:card" if card else "kind:skill"))


def offer_descriptor(offer: Any) -> ChannelDescriptor:
    """Descriptor of a SkillOffer (skill or card)."""
    return skill_descriptor(offer.name, getattr(offer, "one_line", ""), tuple(getattr(offer, "tags", ()) or ()))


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
    # P2-25: what the shadow presence needs after the reply, and who offered this turn.
    offered_full: list[str] = field(default_factory=list)   # full names in offer order
    offered_stub: list[str] = field(default_factory=list)
    pool: list[Any] | None = None           # tools the requester may use this turn
    profile: Any = None
    precondition_ctx: Any = None
    source: str = "select_tools"            # "select_tools" | "striatum"
    fallback: str | None = None             # why select_tools offered in on mode
    decision: Any = None                    # on mode: decide.Decision of the reply path
    # FU-11: skill and card channels offered (channel -> "full" | "stub"), a snapshot taken
    # before load_skill changes them; empty with skill presence off.
    skill_levels: dict[str, str] = field(default_factory=dict)
    # The SkillOffers handed to build_presence (the shadow presence ranks them too);
    # None with skill presence off.
    skill_offers: list[Any] | None = None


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
    for meta in META_TOOLS:
        levels.pop(meta, None)
    return levels


def offered_skill_levels(presence: Any) -> dict[str, str]:
    """Snapshot of the turn's skill and card channels (FU-11); empty when skills are off."""
    if presence is None or not getattr(presence, "skills_on", False):
        return {}
    levels: dict[str, str] = {}
    names = presence.skill_names()
    for level in ("stub", "full"):
        for name in names.get(level, ()):
            levels[skill_channel(name)] = level
    return levels


def situation_of(
    *,
    message: str,
    goal_context: Any,
    route: str | None,
    stakes: float | None,
    emotional_state: Any,
    venue: str | None,
    requester_role: str,
    conversation_id: str | None,
    user_id: str,
    now: datetime | None = None,
) -> TurnContext:
    """The turn's situation from data the coordinator already has (no query)."""
    goal_ids: list[str] = []
    if goal_context is not None:
        focus = getattr(goal_context, "current_focus", None)
        for g in ([focus] if focus is not None else []) + list(getattr(goal_context, "active_goals", None) or []):
            gid = getattr(g, "goal_id", None)
            if gid and str(gid) not in goal_ids:
                goal_ids.append(str(gid))
    key = conversation_key(conversation_id, user_id)
    return TurnContext(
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
    situation: TurnContext | None = None,
    pool: Iterable[Any] | None = None,
    profile: Any = None,
    precondition_ctx: Any = None,
    source: str = "select_tools",
    fallback: str | None = None,
    decision: Any = None,
    skill_offers: list[Any] | None = None,
) -> StriatumTurn | None:
    """Collect an owner turn's situation from data the coordinator already has.

    No query and no featurizing here (that runs after the reply). None when
    striatum_mode is off or the requester is not the owner. ``situation`` is
    passed when on mode already built it for the decision; ``pool``, ``profile``
    and ``precondition_ctx`` let the post-response chain compute the shadow
    presence (P2-25).
    """
    if not active() or requester_role != "owner":
        return None
    if situation is None:
        situation = situation_of(
            message=message, goal_context=goal_context, route=route, stakes=stakes,
            emotional_state=emotional_state, venue=venue, requester_role=requester_role,
            conversation_id=conversation_id, user_id=user_id, now=now,
        )
    from aura.engines.striatum.decide import levels_of

    offered = levels_of(presence, offered_tools)
    return StriatumTurn(
        situation=situation,
        levels=offered_levels(offered_tools, presence),
        key=conversation_key(conversation_id, user_id),
        requester_role=requester_role,
        presence=presence,
        offered_full=offered["full"],
        offered_stub=offered["stub"],
        pool=list(pool) if pool is not None else None,
        profile=profile,
        precondition_ctx=precondition_ctx,
        source=source,
        fallback=fallback,
        decision=decision,
        skill_levels=offered_skill_levels(presence),
        skill_offers=(
            list(skill_offers)
            if skill_offers is not None and getattr(presence, "skills_on", False) else None
        ),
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
        if not isinstance(name, str) or name in META_TOOLS:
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
        if levels[name] == "full" and name not in called and name not in META_TOOLS:
            out.append(Label(name, "full", "unused", s.striatum_label_unused, 1.0))
    return out


def build_skill_labels(
    levels: Mapping[str, str],
    calls: Sequence[tuple[str, bool]],
    loaded: Iterable[str] = (),
    requested: Iterable[str] = (),
    tools: Mapping[str, Iterable[str]] | None = None,
) -> list[Label]:
    """FU-11 labels of the turn's skill and card channels (table in the module doc). Pure.

    ``levels``: channel -> full | stub at offer time; ``loaded``: presence names loaded
    with load_skill this turn; ``requested``: presence names load_skill was called on
    while already full; ``tools``: channel -> the tools its offered version needs.
    Order: loaded channels in load order, then full channels by name.
    """
    s = settings
    real = [(n, bool(ok)) for n, ok in calls if isinstance(n, str) and n not in META_TOOLS]
    turn_ok = all(ok for _, ok in real)
    succeeded = {n for n, ok in real if ok}
    used_full = {skill_channel(n) for n in requested}
    out: list[Label] = []
    labelled: set[str] = set()
    for name in loaded:
        ch = skill_channel(name)
        level = levels.get(ch, "absent")
        if level == "full":
            used_full.add(ch)  # load_skill never reloads a full skill; counted as used
            continue
        if ch in labelled:
            continue
        labelled.add(ch)
        if turn_ok:
            out.append(Label(ch, level, "miss", s.striatum_label_miss, s.striatum_miss_lr_scale, LOAD_SKILL))
        else:
            out.append(Label(ch, level, "failed", s.striatum_label_failed, 1.0))
    for ch in sorted(levels):
        if levels[ch] != "full":
            continue
        used = ch in used_full or any(t in succeeded for t in (tools or {}).get(ch, ()))
        if not used:
            out.append(Label(ch, "full", "unused", s.striatum_label_unused, 1.0))
        elif turn_ok:
            out.append(Label(ch, "full", "success", s.striatum_label_success, 1.0))
        else:
            out.append(Label(ch, "full", "failed", s.striatum_label_failed, 1.0))
    return out


def turn_skill_offers(turn: StriatumTurn) -> dict[str, Any]:
    """channel -> SkillOffer of every skill or card the turn offered or loaded."""
    presence = turn.presence
    offers: dict[str, Any] = {}
    for o in [
        *(turn.skill_offers or ()),
        *(getattr(presence, "skill_stubs", None) or ()),
        *(getattr(presence, "skills_full", None) or ()),
    ]:
        name = getattr(o, "name", None)
        if isinstance(name, str):
            offers[skill_channel(name)] = o
    return offers


def _skill_labels(turn: StriatumTurn, calls: Sequence[tuple[str, bool]]) -> tuple[list[Label], dict[str, Any]]:
    """The turn's skill and card labels and offers (FU-11); nothing with skills off."""
    presence = turn.presence
    if presence is None or not getattr(presence, "skills_on", False):
        return [], {}
    offers = turn_skill_offers(turn)
    labels = build_skill_labels(
        turn.skill_levels,
        calls,
        loaded=list(getattr(presence, "skills_loaded", None) or ()),
        requested=list(getattr(presence, "skills_requested", None) or ()),
        tools={ch: tuple(getattr(o, "tools", ()) or ()) for ch, o in offers.items()},
    )
    return labels, offers


def _ensure_skill_channels(
    model: Any, offers: Mapping[str, Any], names: Iterable[str], now: datetime
) -> set[str]:
    """Create or refresh skill and card channels from the turn's offers; returns the known names."""
    known: set[str] = set()
    for ch in names:
        offer = offers.get(ch)
        if offer is not None:
            model.ensure_channel(ch, offer_descriptor(offer), now)
            known.add(ch)
        elif model.has_channel(ch):
            known.add(ch)
    return known


def _remember_recent(key: str, calls: Sequence[tuple[str, bool]]) -> None:
    ring = _recent.get(key)
    if ring is None:
        while len(_recent) >= settings.striatum_learn_max_conversations:
            _recent.popitem(last=False)
        ring = _recent[key] = deque(maxlen=max(1, settings.striatum_recent_tools))
    else:
        _recent.move_to_end(key)
    for name, ok in calls:
        if isinstance(name, str) and name not in META_TOOLS:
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


def _called_names(calls: Sequence[tuple[str, bool]]) -> list[str]:
    out: list[str] = []
    for name, _ in calls:
        if isinstance(name, str) and name not in META_TOOLS and name not in out:
            out.append(name)
    return out


def _presence_record(turn: StriatumTurn, fv: Any, model: Any, now: datetime) -> dict[str, Any]:
    """The turn's presence block (P2-25): both selectors' levels, called tools, offer tokens.

    Shadow (and on mode while select_tools offered): Striatum's presence is
    computed here, after the reply, with the weights from before this turn's
    updates, through the same ``build_presence`` (preconditions run again, within
    their budget). On mode with Striatum offering: its levels are the turn's and
    the selector's are unknown (select_tools did not run).
    """
    from aura.engines.striatum import decide as striatum_decide
    from aura.executor.tool_registry import get_tool_registry, offer_tokens

    offered = {"full": list(turn.offered_full), "stub": list(turn.offered_stub)}
    rec: dict[str, Any] = {"source": turn.source, "fallback": turn.fallback}
    decision = turn.decision
    # FU-11: the turn's skill and card channels at offer time, per selector.
    offered_skills = {
        level: [ch for ch, lv in sorted(turn.skill_levels.items()) if lv == level] for level in ("full", "stub")
    }
    if turn.source == "striatum":
        rec["striatum"] = offered
        if turn.skill_offers is not None:
            rec["skills"] = {"striatum": offered_skills}
    else:
        rec["selector"] = offered
        if turn.skill_offers is not None:
            rec["skills"] = {"selector": offered_skills}
        if turn.pool is not None:
            decision = striatum_decide.decide(model, fv.values, turn.pool, now=now)
            skills = tool_scores = None
            if turn.skill_offers is not None:
                skills, tool_scores = striatum_decide.score_skills(
                    model, fv.values, turn.skill_offers, decision, now=now
                )
            profile = turn.profile
            if profile is None:
                from aura.tiers import active_profile

                profile = active_profile()
            ctx = turn.precondition_ctx
            if ctx is None:
                from aura.executor.tool_presence import PreconditionContext

                ctx = PreconditionContext(user_input=turn.situation.message, requester_role=turn.requester_role)
            shadow, _ = striatum_decide.presence_for(
                decision, turn.pool, profile, ctx, skills=skills, tool_scores=tool_scores
            )
            rec["striatum"] = striatum_decide.levels_of(shadow)
            if skills is not None:
                names = shadow.skill_names()
                rec["skills"]["striatum"] = {
                    level: sorted(skill_channel(n) for n in names.get(level, ())) for level in ("full", "stub")
                }
    if decision is not None:
        rec["decide_ms"] = round(decision.elapsed_ms, 3)
        rec["scores"] = decision.top_scores()
        # P2-39: per top channel, its top 5 contributing features (signed). Names are the
        # masked display names, so words stay hashed unless striatum_trace_words is on.
        why: dict[str, list[dict[str, Any]]] = {}
        for ch in rec["scores"]:
            try:
                why[ch] = [{"name": fv.display_name(h), "contribution": round(c, 4)}
                           for h, c in model.explain(ch, fv.values, 5, now)]
            except Exception:  # noqa: BLE001 - the explanation is extra
                continue
        rec["why"] = why
    called = _called_names(turn.calls)
    rec["called"] = called
    pool = {r.name: r for r in (turn.pool or ())}
    registry = get_tool_registry()
    names = set(called)
    for side in ("selector", "striatum"):
        for level in ("full", "stub"):
            names.update((rec.get(side) or {}).get(level, ()))
    tokens: dict[str, list[int]] = {}
    for name in sorted(names):
        record = pool.get(name) or registry.get(name)
        if record is not None:
            tokens[name] = list(offer_tokens(record))
    rec["tokens"] = tokens
    return rec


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
        skill_labels, skill_offers = _skill_labels(turn, calls)
        labels += skill_labels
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
        try:
            record["presence"] = _presence_record(turn, fv, model, now)
        except Exception as exc:  # noqa: BLE001 - the shadow record never blocks learning
            logger.warning("striatum: presence record failed (non-critical): %s", exc)
            record["presence"] = {"source": turn.source, "fallback": turn.fallback, "error": type(exc).__name__}
        known = _ensure_channels(
            model, list(turn.levels) + [lb.channel for lb in labels if not is_skill_channel(lb.channel)], now
        )
        known |= _ensure_skill_channels(
            model, skill_offers, list(turn.skill_levels) + [lb.channel for lb in skill_labels], now
        )
        items = [(lb.channel, fv.values, lb.label, lb.lr_scale) for lb in labels if lb.channel in known]
        record["skipped"] = sum(1 for lb in labels if lb.channel not in known)
        record["updates"] = await _apply(model, store, items, now)
        eid = experience_id if isinstance(experience_id, str) else None
        _remember_learned(eid, fv.values, labels)
        if labels:
            # P2-26: the dream replays this turn and mines its tool sequence (no message text).
            try:
                from aura.engines.striatum import examples as striatum_examples

                await striatum_examples.record_turn(fv.values, labels, calls, experience_id=eid, now=now)
            except Exception as exc:  # noqa: BLE001 - the example row never blocks learning
                logger.warning("striatum: example row failed (non-critical): %s", exc)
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
        try:
            from aura.engines.striatum import examples as striatum_examples

            await striatum_examples.relabel(experience_id, channels, label)
        except Exception as exc:  # noqa: BLE001
            logger.warning("striatum: example relabel failed (non-critical): %s", exc)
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
