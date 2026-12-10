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

_CURRENT: ContextVar["ToolPresence | None"] = ContextVar("tool_presence", default=None)


@dataclass
class PreconditionContext:
    """What a precondition may look at. Never a model, never the network."""

    user_input: str = ""
    requester_role: str = "owner"
    venue: str = "app"
    session: Any = None
    profile: Any = None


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
) -> tuple[ToolPresence, int]:
    """Decide full, stub and absent for one turn; returns ``(presence, preconditions skipped)``.

    ``ranked`` is the selection order (best first); ``pool`` every tool the
    requester may use this turn (role, tier and session already applied).
    Ranked tools outside the pool are ignored. Ranked tools named in
    ``stub_only`` (Striatum's stub level, P2-25) are offered as stubs at most.
    """
    pool_by_name = {r.name: r for r in pool}
    always_names = set(settings.tool_always_full)
    always = [r for r in pool if r.always_full or r.name in always_names]
    always.sort(key=lambda r: r.name)
    seen = {r.name for r in always} | {FIND_CAPABILITY}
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
    for r in order:
        failed = r.name in notes or r.name in capped
        if not failed and (r.name in always_set or len(full) < profile.full_tools_max):
            full.append(r)
        elif len(stubs) < profile.stub_tools_max:
            stubs.append(r)
    finder = pool_by_name.get(FIND_CAPABILITY)
    if finder is not None:
        full.append(finder)
    presence = ToolPresence(
        full=full,
        stubs=stubs,
        notes={n: v for n, v in notes.items() if any(s.name == n for s in stubs)},
        pool=pool_by_name,
    )
    if skipped:
        logger.info("Tool presence: %d preconditions skipped (budget spent)", skipped)
    return presence, skipped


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
