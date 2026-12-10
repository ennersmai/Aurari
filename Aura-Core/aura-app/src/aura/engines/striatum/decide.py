"""P2-25: Striatum presence by expected value (plan 8.1), for shadow and on mode.

Striatum never decides what is allowed (D13). It only orders the tools of the
turn's pool (the tools the requester may use: owner only, online, not excluded
by tier or session; the same pool ``build_presence`` gets from select_tools'
path) and marks some of them stub-only. The levels themselves always come out of
:func:`aura.executor.tool_presence.build_presence`, so ``always_full`` tools,
preconditions, the profile's full and stub caps and find_capability apply
exactly as they do for select_tools.

Per candidate tool (``find_capability`` excluded: presence places it):

    p, std  = Thompson sample (striatum_sample) or the mean, and the activation std
    full    when p * striatum_value_tokens > full schema tokens   (offer_tokens)
    stub    else when p >= striatum_stub_p_min or std >= striatum_stub_std_min
    absent  otherwise

Ranked order: full wishes by margin ``p * value - tokens`` (best first), then
stub wishes by p. Full wishes beyond ``full_tools_max`` fall to stub in
``build_presence``; stub wishes are passed as ``stub_only``.

Cost: no model call, no embedding, no query. Featurizing plus scoring is about
1 to 2 ms for a long message and 300 tools (tested under
``striatum_decide_budget_ms``); a tool without a channel gets one (innate wiring)
the first time, which invalidates the scoring index once.

Modes:

- shadow: nothing here runs on the reply path. ``learn.learn_turn`` (post-response
  chain) calls :func:`decide` and :func:`presence_for` before applying the turn's
  updates, and logs both selectors' levels on the trace.
- on: :func:`on_mode_model` gates it (owner, tool presence on, model loaded, at
  least ``striatum_on_min_updates`` updates); the coordinator then ranks with
  :func:`decide` on the reply path instead of select_tools. Any error falls back
  to select_tools.

Skills and library cards (FU-11, skill presence on): :func:`score_skills` scores the
turn's skill and card offers as channels (``skill:<name>``, ``card:<title>``) with the
same model, so in on mode ``build_presence`` merges skills and tools by Striatum's p
on both sides instead of the skill's cosine score against
``skill_presence_unscored_tool_score``. Shadow mode does the same after the reply.
Whether a skill may be full (the sampled body) and every permission stay as they are.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

from aura.clock import get_clock
from aura.config import settings
from aura.engines.striatum.features import FeatureVector, descriptor_for_tool
from aura.executor.tool_presence import PLACED, PreconditionContext, ToolPresence, build_presence
from aura.executor.tool_registry import offer_tokens

logger = logging.getLogger(__name__)


@dataclass
class Decision:
    """Striatum's wish for one turn, before the presence caps."""

    levels: dict[str, str] = field(default_factory=dict)       # tool -> full | stub | absent
    ranked: list[str] = field(default_factory=list)            # full wishes, then stub wishes
    stub_only: set[str] = field(default_factory=set)
    scores: dict[str, tuple[float, float]] = field(default_factory=dict)  # tool -> (p, std)
    elapsed_ms: float = 0.0

    def top_scores(self, n: int | None = None) -> dict[str, list[float]]:
        n = settings.striatum_trace_top if n is None else n
        best = sorted(self.scores.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n]
        return {name: [round(p, 4), round(std, 4)] for name, (p, std) in best}


def wish_level(p: float, std: float, full_tokens: int) -> str:
    s = settings
    if p * s.striatum_value_tokens > full_tokens:
        return "full"
    if p >= s.striatum_stub_p_min or std >= s.striatum_stub_std_min:
        return "stub"
    return "absent"


def decide(
    model: Any,
    x: FeatureVector | Mapping[int, float],
    pool: Iterable[Any],
    *,
    now: datetime | None = None,
    sample: bool | None = None,
    monotonic: Callable[[], float] = time.perf_counter,
) -> Decision:
    """Score every candidate of ``pool`` and rank it by expected value. Pure code."""
    t0 = monotonic()
    now = now or get_clock().now()
    sample = settings.striatum_sample if sample is None else sample
    cands = [r for r in pool if getattr(r, "name", None) and r.name not in PLACED]
    for r in cands:
        if not model.has_channel(r.name):
            model.ensure_channel(r.name, descriptor_for_tool(r), now)
    batch = model.score(x, [r.name for r in cands], sample=sample, now=now)
    out = Decision()
    full: list[tuple[float, str]] = []
    stub: list[tuple[float, str]] = []
    for r in cands:
        if r.name not in batch:
            continue
        sc = batch[r.name]
        tokens, _ = offer_tokens(r)
        level = wish_level(sc.p, sc.z_std, tokens)
        out.levels[r.name] = level
        out.scores[r.name] = (sc.p, sc.z_std)
        if level == "full":
            full.append((sc.p * settings.striatum_value_tokens - tokens, r.name))
        elif level == "stub":
            stub.append((sc.p, r.name))
    full.sort(key=lambda t: (-t[0], t[1]))
    stub.sort(key=lambda t: (-t[0], t[1]))
    out.ranked = [n for _, n in full] + [n for _, n in stub]
    out.stub_only = {n for _, n in stub}
    out.elapsed_ms = (monotonic() - t0) * 1000
    return out


def score_skills(
    model: Any,
    x: FeatureVector | Mapping[int, float],
    offers: Iterable[Any],
    decision: Decision,
    *,
    now: datetime | None = None,
    sample: bool | None = None,
) -> tuple[list[Any], dict[str, float]]:
    """FU-11: score the turn's skill and card offers in the same pool as the tools.

    Each offer's channel (``skill:<name>`` / ``card:<title>``, see ``learn``) is
    created with innate wiring when new, scored with the same model and sample
    setting as the tools, and recorded in ``decision.scores`` under its channel
    name. Returns ``(offers, tool_scores)``: copies of the offers with Striatum's p
    as their score, best first, and the tools' p, both on one scale for
    ``build_presence``'s merge (instead of select_tools' cosine scale and the
    unscored constant). Pure code, no query.
    """
    from aura.engines.striatum.learn import offer_descriptor, skill_channel

    now = now or get_clock().now()
    sample = settings.striatum_sample if sample is None else sample
    offers = [o for o in offers if isinstance(getattr(o, "name", None), str)]
    channels = [skill_channel(o.name) for o in offers]
    for o, ch in zip(offers, channels):
        if not model.has_channel(ch):
            model.ensure_channel(ch, offer_descriptor(o), now)
    batch = model.score(x, channels, sample=sample, now=now)
    out: list[Any] = []
    for o, ch in zip(offers, channels):
        if ch not in batch:
            out.append(o)
            continue
        sc = batch[ch]
        decision.scores[ch] = (sc.p, sc.z_std)
        out.append(replace(o, score=float(sc.p)))
    out.sort(key=lambda o: (-o.score, o.name))
    tool_scores = {name: p for name, (p, _) in decision.scores.items() if name in decision.levels}
    return out, tool_scores


def ranked_records(decision: Decision, pool: Iterable[Any]) -> list[Any]:
    """The decision's ranked names as pool records (names outside the pool dropped)."""
    by_name = {r.name: r for r in pool}
    return [by_name[n] for n in decision.ranked if n in by_name]


def presence_for(
    decision: Decision, pool: list[Any], profile: Any, ctx: PreconditionContext,
    *, skills: list[Any] | None = None, tool_scores: dict[str, float] | None = None,
) -> tuple[ToolPresence, int]:
    """Striatum's presence through the same ``build_presence`` as select_tools.
    ``skills`` and ``tool_scores``: from :func:`score_skills` (FU-11; None: no skills)."""
    return build_presence(
        ranked_records(decision, pool), pool, profile, ctx, stub_only=decision.stub_only,
        skills=skills, tool_scores=tool_scores,
    )


def levels_of(presence: ToolPresence | None, offered: Iterable[Any] = ()) -> dict[str, list[str]]:
    """``{"full": [...], "stub": [...]}`` of a presence (or a flat offer: all full);
    find_capability left out (always full in both selectors)."""
    if presence is not None:
        full = [n for n in presence.full_names() if n not in PLACED]
        stub = [n for n in presence.stub_names() if n not in PLACED]
    else:
        full = [r.name for r in offered or () if getattr(r, "name", None) and r.name not in PLACED]
        stub = []
    return {"full": full, "stub": stub}


def on_mode_model(requester_role: str) -> tuple[Any, str | None]:
    """``(model, None)`` when Striatum decides this turn, else ``(None, reason)``.

    Reasons: ``mode`` (not on), ``guest`` (not the owner), ``presence_off``
    (tool presence is needed for stubs and find_capability), ``no_model`` (not
    loaded; never loaded here, that is a query), ``warming_up`` (fewer than
    ``striatum_on_min_updates`` updates).
    """
    if settings.striatum_mode != "on":
        return None, "mode"
    if requester_role != "owner":
        return None, "guest"
    if not settings.tool_presence_enabled:
        return None, "presence_off"
    from aura.engines.striatum import store as striatum_store

    model = striatum_store.get_model()
    if model is None:
        return None, "no_model"
    if model.total_updates < settings.striatum_on_min_updates:
        return None, "warming_up"
    return model, None
