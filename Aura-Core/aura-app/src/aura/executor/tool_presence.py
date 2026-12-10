"""Three levels of tool presence (P2-19, Phase 2 plan 7.2).

A turn offers each tool the requester may use at one of three levels:

- full: the complete schema, callable through native tools;
- stub: one line ``name: one_line [note]`` in the prompt, callable by name;
- absent: nothing.

``build_presence`` decides the levels in code (no model call): tools marked
``always_full`` (the record flag or ``settings.tool_always_full``) are full,
then the ranked tools (from ``ToolRegistry.select_tools``, or Striatum in
``striatum_mode`` on, P2-25) fill full up to the profile's ``full_tools_max``
and stubs up to ``stub_tools_max``; the rest are absent. Striatum also passes
``stub_only``: tools it ranks at stub level never take a full slot (an
``always_full`` tool is full regardless). ``find_capability`` is always full and
does not count against the cap.

Preconditions run before the levels are decided, within
``settings.tool_precondition_budget_ms`` in total. A failed precondition (an
exception counts as failed) caps the tool at stub and is written into its line.

Presence decides what is visible, never what is permitted (D13): the pool is
built from the tools the role, tier and session already allow, and the executor
checks every call again.

Skills (P2-20, ``skill_presence_on``): skills join the same ranked pool and the
same two caps. Each :class:`SkillOffer` carries a score on the scale of
select_tools' score (cosine plus success weight); ranked tools are scored by
select_tools or, when their ranking has no score, count as
``skill_presence_unscored_tool_score``. The two lists are merged keeping each
one's order, a skill going first only when it scores higher, so a strongly
relevant skill takes the slot of a weak tool. A skill is full (its instructions
in the prompt) only when it is the turn's chosen skill (G5-05 sampling) and a
full slot is free; otherwise it is a stub (``name: one_line``) or absent.
``load_skill`` is always full like find_capability, and ``load_skill(name)``
brings a stub or absent skill to full for the rest of the turn
(:meth:`ToolPresence.load_skill`).
"""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from aura import turn_trace
from aura.config import settings

logger = logging.getLogger(__name__)

FIND_CAPABILITY = "find_capability"
LOAD_SKILL = "load_skill"
# Placed by presence (always full when in the pool), never ranked.
PLACED = frozenset((FIND_CAPABILITY, LOAD_SKILL))

_CURRENT: ContextVar["ToolPresence | None"] = ContextVar("tool_presence", default=None)


@dataclass
class PreconditionContext:
    """What a precondition may look at. Never a model, never the network."""

    user_input: str = ""
    requester_role: str = "owner"
    venue: str = "app"
    session: Any = None
    profile: Any = None


def skill_presence_on() -> bool:
    """P2-20 needs its flag, tool presence and both skill selection flags (G5-05)."""
    return bool(
        settings.skill_presence_enabled
        and settings.tool_presence_enabled
        and settings.skills_v2_enabled
        and settings.skill_selection_enabled
    )


@dataclass
class SkillOffer:
    """One skill in the shared pool (P2-20). ``body`` is set only when it may be full."""

    name: str
    one_line: str
    doc_id: str
    version: int
    score: float = 0.0
    body: str = ""
    tags: tuple[str, ...] = ()
    # FU-11: the tools the offered version needs (a full skill counts as used when one of
    # them succeeds this turn). Empty for cards.
    tools: tuple[str, ...] = ()

    @property
    def can_full(self) -> bool:
        return bool(self.body)


@dataclass
class ToolPresence:
    """The presence levels of one turn; mutated only by upgrades and promotions."""

    full: list = field(default_factory=list)  # ToolRecords, offered with their schema
    stubs: list = field(default_factory=list)  # ToolRecords, offered as one line
    notes: dict[str, str] = field(default_factory=dict)  # name -> failed precondition note
    pool: dict[str, Any] = field(default_factory=dict)  # every tool this turn may offer
    upgraded: set[str] = field(default_factory=set)  # stub upgrades this turn
    # Pool tools returned by find_capability this turn (Striatum misses, P2-24).
    found: set[str] = field(default_factory=set)
    # P2-20: skills in the shared pool; None means skill presence is off this turn.
    skills_full: list | None = None  # SkillOffers whose instructions are in context
    skill_stubs: list | None = None  # SkillOffers offered as one line
    skills_loaded: list[str] = field(default_factory=list)  # load_skill this turn, in order
    # FU-11: load_skill calls on a skill that was already full (Striatum counts it as used).
    skills_requested: list[str] = field(default_factory=list)

    @property
    def skills_on(self) -> bool:
        return self.skills_full is not None

    def skill_index_text(self) -> str:
        """``name: one_line`` per skill stub; empty when none."""
        return "\n".join(f"{o.name}: {o.one_line}" for o in self.skill_stubs or ())

    def skills_in_use(self) -> list[tuple[str, str]]:
        """``(name, instructions)`` of every full skill, in the order they became full."""
        return [(o.name, o.body) for o in self.skills_full or ()]

    def chosen_skills(self) -> list[tuple[str, int]]:
        """``(doc id, version)`` of the full skills (G5-04 attribution)."""
        # Library cards (P2-34) are not skill documents: no attribution to the skill store.
        return [(o.doc_id, o.version) for o in self.skills_full or () if not o.doc_id.startswith("concept_card:")]

    def skill_names(self) -> dict[str, list[str]]:
        return {
            "full": [o.name for o in self.skills_full or ()],
            "stub": [o.name for o in self.skill_stubs or ()],
        }

    def skill_level(self, name: str) -> str:
        if any(o.name == name for o in self.skills_full or ()):
            return "full"
        if any(o.name == name for o in self.skill_stubs or ()):
            return "stub"
        return "absent"

    def skill_offer(self, name: str) -> "SkillOffer | None":
        """The turn's offer for ``name`` (full or stub), or None."""
        for o in list(self.skills_full or ()) + list(self.skill_stubs or ()):
            if o.name == name:
                return o
        return None

    def load_skill(self, offer: "SkillOffer") -> bool:
        """Make ``offer`` full for the rest of the turn. False when skill presence is
        off, the offer has no body, or it is already full. The caller has checked
        that the requester may use it (load_skill tool, D13)."""
        if self.skills_full is None or not offer.body or self.skill_level(offer.name) == "full":
            return False
        self.skill_stubs = [o for o in self.skill_stubs or () if o.name != offer.name]
        self.skills_full.append(offer)
        self.skills_loaded.append(offer.name)
        return True

    def full_names(self) -> list[str]:
        return [r.name for r in self.full]

    def stub_names(self) -> list[str]:
        return [r.name for r in self.stubs]

    def stub_lines(self) -> list[str]:
        """``name: one_line`` per stub, plus ``[precondition failed: note]`` when one failed."""
        lines = []
        for r in self.stubs:
            line = f"{r.name}: {r.one_line}"
            note = self.notes.get(r.name)
            if note:
                line += f" [precondition failed: {note}]"
            lines.append(line)
        return lines

    def upgrades_needed(self, calls: Iterable[dict]) -> list[str]:
        """Stubs called this round that were not upgraded yet (once per tool per turn)."""
        stub_names = set(self.stub_names())
        out: list[str] = []
        for call in calls:
            name = call.get("tool") if isinstance(call, dict) else None
            if name in stub_names and name not in self.upgraded and name not in out:
                out.append(name)
        return out

    def upgrade(self, names: Iterable[str]) -> list[str]:
        """Move called stubs to full (in place) and record a stub_upgrade each."""
        done: list[str] = []
        for name in names:
            if name in self.upgraded:
                continue
            record = next((r for r in self.stubs if r.name == name), None)
            if record is None:
                continue
            self.stubs.remove(record)
            self.full.append(record)
            self.upgraded.add(name)
            done.append(name)
            turn_trace.note_stub_upgrade(name)
        return done

    def promote(self, names: Iterable[str]) -> list[str]:
        """Make pool tools full for the next round (find_capability results).

        Only names in the pool (tools this turn may offer) are promoted.
        """
        done: list[str] = []
        full = set(self.full_names())
        for name in names:
            record = self.pool.get(name)
            if record is None:
                continue
            self.found.add(name)
            if name in full:
                continue
            self.stubs = [r for r in self.stubs if r.name != name]
            self.full.append(record)
            full.add(name)
            done.append(name)
        return done


def run_preconditions(
    records: list,
    ctx: PreconditionContext,
    *,
    budget_ms: float | None = None,
    monotonic: Callable[[], float] = time.perf_counter,
) -> tuple[dict[str, str], int]:
    """Run each record's precondition in order within the total budget.

    Returns ``(failed notes by name, skipped count)``. A precondition that
    raises is failed with a note naming the exception type. Once the budget is
    spent the remaining preconditions are skipped (not failed).
    """
    budget = (settings.tool_precondition_budget_ms if budget_ms is None else budget_ms) / 1000
    start = monotonic()
    notes: dict[str, str] = {}
    skipped = 0
    for record in records:
        check = getattr(record, "precondition", None)
        if check is None:
            continue
        if monotonic() - start >= budget:
            skipped += 1
            continue
        try:
            ok, note = check(ctx)
        except Exception as exc:  # noqa: BLE001 - a broken precondition fails, never the turn
            ok, note = False, f"check error ({type(exc).__name__})"
        if not ok:
            notes[record.name] = " ".join(str(note or "not met").split())
    return notes, skipped


def build_presence(
    ranked: list,
    pool: list,
    profile: Any,
    ctx: PreconditionContext,
    *,
    monotonic: Callable[[], float] = time.perf_counter,
    stub_only: Iterable[str] = (),
    skills: list | None = None,
    tool_scores: dict[str, float] | None = None,
) -> tuple[ToolPresence, int]:
    """Decide full, stub and absent for one turn; returns ``(presence, preconditions skipped)``.

    ``ranked`` is the selection order (best first); ``pool`` every tool the
    requester may use this turn (role, tier and session already applied).
    Ranked tools outside the pool are ignored. Ranked tools named in
    ``stub_only`` (Striatum's stub level, P2-25) are offered as stubs at most.

    ``skills`` (P2-20; None means skill presence off): the turn's allowed
    :class:`SkillOffer` objects, best first. They are merged into the ranked
    tools by score (``tool_scores`` from select_tools; a tool without one counts
    as ``skill_presence_unscored_tool_score``) and share the full and stub caps.
    ``load_skill`` is placed full (like find_capability) only with skills on.
    """
    pool_by_name = {r.name: r for r in pool}
    always_names = set(settings.tool_always_full)
    always = [r for r in pool if r.always_full or r.name in always_names]
    always.sort(key=lambda r: r.name)
    seen = {r.name for r in always} | set(PLACED)
    order = list(always)
    for r in ranked:
        if r.name in pool_by_name and r.name not in seen:
            order.append(pool_by_name[r.name])
            seen.add(r.name)

    notes, skipped = run_preconditions(order, ctx, monotonic=monotonic)
    always_set = {r.name for r in always}
    capped = set(stub_only) - always_set
    full: list = []
    stubs: list = []
    skills_full: list = []
    skill_stubs: list = []
    for r in _merge_skills(order, len(always), skills, tool_scores):
        if isinstance(r, SkillOffer):
            if r.can_full and len(full) + len(skills_full) < profile.full_tools_max:
                skills_full.append(r)
            elif len(stubs) + len(skill_stubs) < profile.stub_tools_max:
                skill_stubs.append(r)
            continue
        failed = r.name in notes or r.name in capped
        if not failed and (
            r.name in always_set or len(full) + len(skills_full) < profile.full_tools_max
        ):
            full.append(r)
        elif len(stubs) + len(skill_stubs) < profile.stub_tools_max:
            stubs.append(r)
    finder = pool_by_name.get(FIND_CAPABILITY)
    if finder is not None:
        full.append(finder)
    loader = pool_by_name.get(LOAD_SKILL)
    if loader is not None and skills is not None:
        full.append(loader)
    presence = ToolPresence(
        full=full,
        stubs=stubs,
        notes={n: v for n, v in notes.items() if any(s.name == n for s in stubs)},
        pool=pool_by_name,
        skills_full=skills_full if skills is not None else None,
        skill_stubs=skill_stubs if skills is not None else None,
    )
    if skipped:
        logger.info("Tool presence: %d preconditions skipped (budget spent)", skipped)
    return presence, skipped


def _merge_skills(
    order: list, n_always: int, skills: list | None, tool_scores: dict[str, float] | None
) -> list:
    """The always-full tools, then ranked tools and skills merged by score (P2-20).

    Each list keeps its own order; at each step the skill goes first only when it
    scores strictly higher than the next tool. Without skills: ``order`` as is.
    """
    if not skills:
        return order
    scores = tool_scores or {}
    unscored = settings.skill_presence_unscored_tool_score
    tools = order[n_always:]
    out = list(order[:n_always])
    i = j = 0
    while i < len(tools) or j < len(skills):
        if j < len(skills) and (
            i >= len(tools) or skills[j].score > scores.get(tools[i].name, unscored)
        ):
            out.append(skills[j])
            j += 1
        else:
            out.append(tools[i])
            i += 1
    return out


def current() -> ToolPresence | None:
    """The presence of the tool round being executed (set by the tool loop)."""
    return _CURRENT.get()


def activate(presence: ToolPresence | None):
    """Make ``presence`` current; returns the token for :func:`deactivate`."""
    return _CURRENT.set(presence)


def deactivate(token: Any) -> None:
    try:
        _CURRENT.reset(token)
    except (ValueError, RuntimeError):  # a different context; the value is per turn anyway
        _CURRENT.set(None)
