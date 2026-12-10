"""Skill index, selection and default context (G5-05, agency PRD 6.1 and 6.3).

Only ``name`` and ``when_to_use`` of live skills go into the prompt by default
(``render_index``); the body of the one chosen skill is loaded on top
(``load_body``). Selection is pure and seedable: cosine against
``when_embedding``, a relevance floor, then Thompson sampling over the active
version and, while it is on trial, the previous one. No LLM call anywhere.

Live means: doc state ``candidate`` or ``trusted`` (not ``retired``), and the
version has ``approved_at`` and is not ``rejected``. Unapproved candidates and
rejected (or rolled back) versions never appear, neither in the index nor as an
arm.

Who sees skills (``select_for_turn``): owner turns only. A guest requester gets
no index and no body. Sub-sessions are allowed, but the caller passes
``tool_allowed`` (the session's allowlist and denylist plus the tier's gated
tools) and it is applied to each version's ``tools``: a skill needing a tool the
session or tier disallows is skipped, both as an arm and in the index. A skill
that came from a guest conversation is selectable only because the owner
approved it (it is live only with ``approved_at``).

P2-20 hooks: ``candidates``, ``SkillStub``, ``render_index`` and ``load_body``
are the pieces a shared presence budget can place at ``full``, ``stub`` or
``absent``; ``select_for_turn`` returns the stubs and the body separately.
P2-20 uses them in ``presence_offers`` (the turn's skills for the shared pool,
only the sampled one with a body) and ``loadable`` (the load_skill check).
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import numpy as np

from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.learning.skill_stats import beta_params, mastery
from aura.engines.learning.skill_store import SkillStore, _to_doc, _to_version
from aura.models.learning import SkillDoc, SkillVersion

logger = logging.getLogger(__name__)


def selection_enabled() -> bool:
    """Both flags are needed (G5-05 config)."""
    return bool(settings.skills_v2_enabled and settings.skill_selection_enabled)


@dataclass(frozen=True)
class SkillStub:
    name: str
    one_line: str
    tags: list[str]
    version: int
    mastery: float  # lower bound of the Beta posterior (G5-04)


@dataclass
class SkillCandidate:
    doc: SkillDoc
    similarity: float
    versions: dict[int, SkillVersion] = field(default_factory=dict)  # live versions only


@dataclass
class TurnSkills:
    """What a turn gets: index stubs, the chosen skill and its body."""

    stubs: list[SkillStub] = field(default_factory=list)
    chosen: tuple[str, int] | None = None  # (doc id, version)
    chosen_name: str | None = None
    body: str = ""

    @property
    def index_text(self) -> str:
        return render_index(self.stubs)


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def render_index(stubs: list[SkillStub]) -> str:
    """One line per skill, ``name: when_to_use``; empty string for no stubs."""
    return "\n".join(f"{s.name}: {s.one_line}" for s in stubs)


async def _live_rows(
    store: SkillStore, *, with_embedding: bool
) -> tuple[list[dict], dict[str, dict[int, SkillVersion]]]:
    """Non-retired doc rows and the live (approved, not rejected) versions by doc id."""
    where = "state != 'retired'" + (" AND when_embedding != NONE" if with_embedding else "")
    doc_rows = extract_rows(await store.db.query(f"SELECT * FROM skill_doc WHERE {where}"))
    version_rows = extract_rows(
        await store.db.query(
            "SELECT * FROM skill_version WHERE approved_at != NONE AND rejected = false"
        )
    )
    live: dict[str, dict[int, SkillVersion]] = {}
    for row in version_rows:
        v = _to_version(row)
        live.setdefault(v.skill, {})[v.version] = v
    return doc_rows, live


async def live_stubs(
    store: SkillStore | None = None, tool_allowed: Callable[[str], bool] | None = None
) -> list[SkillStub]:
    """Every live skill as a stub, by name, without an embedding (find_capability, P2-19).

    The same live rule and tool filter as the index: a skill whose active version
    needs a disallowed tool is left out.
    """
    store = store or SkillStore()
    doc_rows, live = await _live_rows(store, with_embedding=False)
    cands = []
    for row in doc_rows:
        doc = _to_doc(row)
        versions = live.get(doc.id)
        if versions:
            cands.append(SkillCandidate(doc, 0.0, versions))
    cands.sort(key=lambda c: c.doc.name)
    return [s for s in (_stub(c, tool_allowed) for c in cands) if s is not None]


async def candidates(
    request_embedding: list[float], store: SkillStore | None = None
) -> list[SkillCandidate]:
    """All live skills with their live versions, most similar first.

    No floor and no cap here: the index takes the top ``skill_index_max``, the
    sampler the floor and ``skill_candidates_max``. Ties break by name.
    """
    store = store or SkillStore()
    query = np.asarray(request_embedding, dtype=float)
    qn = float(np.linalg.norm(query))
    if qn == 0.0:
        return []
    doc_rows, live = await _live_rows(store, with_embedding=True)
    out: list[SkillCandidate] = []
    for row in doc_rows:
        emb = row.get("when_embedding")
        if not emb or len(emb) != len(query):
            continue
        vec = np.asarray(emb, dtype=float)
        vn = float(np.linalg.norm(vec))
        if vn == 0.0:
            continue
        doc = _to_doc(row)
        versions = live.get(doc.id)
        if not versions:
            continue
        out.append(SkillCandidate(doc, float(np.dot(query, vec) / (qn * vn)), versions))
    out.sort(key=lambda c: (-c.similarity, c.doc.name))
    return out


async def load_body(name: str, version: int, store: SkillStore | None = None) -> str:
    """Body of a live version; empty string when the skill or version is not live."""
    store = store or SkillStore()
    doc = await store.get_doc(name)
    if doc is None or doc.state == "retired":
        return ""
    ver = await store.get_version(doc.id, version)
    if ver is None or ver.rejected or ver.approved_at is None:
        return ""
    return ver.body


def _arms(cand: SkillCandidate, tool_allowed: Callable[[str], bool] | None) -> list[SkillVersion]:
    """Active version, plus the previous one while the active one is on trial."""
    doc = cand.doc
    active = cand.versions.get(doc.active_version) if doc.active_version is not None else None
    if active is None:
        return []
    arms = [active]
    if (
        doc.previous_version is not None
        and doc.previous_version != active.version
        and active.attempts < settings.skill_trial_attempts
        and doc.previous_version in cand.versions
    ):
        arms.append(cand.versions[doc.previous_version])
    if tool_allowed is not None:
        arms = [a for a in arms if all(tool_allowed(t) for t in a.tools)]
    return arms


def choose_skill(
    cands: list[SkillCandidate],
    rng: random.Random,
    tool_allowed: Callable[[str], bool] | None = None,
) -> tuple[SkillCandidate, SkillVersion] | None:
    """Pure selection (PRD 6.3). Keep candidates at or above the relevance floor
    (at most ``skill_candidates_max``, ordered by similarity), draw one value per
    arm from Beta(1 + successes, 1 + failures) with the injected generator, and
    take the highest draw. None when nothing passes the floor."""
    passing = [c for c in cands if c.similarity >= settings.skill_relevance_floor]
    best: tuple[float, SkillCandidate, SkillVersion] | None = None
    for cand in passing[: settings.skill_candidates_max]:
        for arm in _arms(cand, tool_allowed):
            a, b = beta_params(arm.attempts, arm.successes)
            draw = rng.betavariate(a, b)
            if best is None or draw > best[0]:
                best = (draw, cand, arm)
    return (best[1], best[2]) if best else None


def build_stubs(
    cands: list[SkillCandidate], tool_allowed: Callable[[str], bool] | None = None
) -> list[SkillStub]:
    """Stubs for the top ``skill_index_max`` live skills by relevance. A skill whose
    active version needs a disallowed tool is left out."""
    stubs: list[SkillStub] = []
    for cand in cands:
        if len(stubs) >= settings.skill_index_max:
            break
        stub = _stub(cand, tool_allowed)
        if stub is not None:
            stubs.append(stub)
    return stubs


def _stub(cand: SkillCandidate, tool_allowed: Callable[[str], bool] | None) -> SkillStub | None:
    """The stub of a candidate's active version; None when it has none or needs a disallowed tool."""
    active = (
        cand.versions.get(cand.doc.active_version)
        if cand.doc.active_version is not None
        else None
    )
    if active is None:
        return None
    if tool_allowed is not None and not all(tool_allowed(t) for t in active.tools):
        return None
    return SkillStub(
        name=cand.doc.name,
        one_line=_one_line(cand.doc.when_to_use),
        tags=list(cand.doc.tags),
        version=active.version,
        mastery=mastery(active.attempts, active.successes)[1],
    )


async def _request_embedding(
    text: str, embed: Callable[[str], Awaitable[Any]]
) -> list[float] | None:
    """One embeddings call with the configured timeout; None on any failure."""
    try:
        vec = await asyncio.wait_for(embed(text), timeout=settings.skill_embed_timeout_ms / 1000)
    except Exception as exc:  # includes TimeoutError: fall back to no skill
        logger.warning("Skill selection: request embedding unavailable (%s)", exc)
        return None
    return list(vec) if vec else None


async def select_for_turn(
    store: SkillStore,
    request_text: str,
    requester_role: str,
    rng: random.Random,
    *,
    embed: Callable[[str], Awaitable[Any]] | None = None,
    request_embedding: list[float] | None = None,
    tool_allowed: Callable[[str], bool] | None = None,
) -> TurnSkills:
    """Index stubs plus the chosen skill and its body for one turn, before the
    model call. Empty with a flag off, for a non-owner requester, or when no
    embedding is available. ``request_embedding`` is reused when the caller has
    one; otherwise ``embed`` is called once (an embeddings call, never an LLM)."""
    if not selection_enabled() or requester_role != "owner":
        return TurnSkills()
    if request_embedding is None:
        if embed is None:
            return TurnSkills()
        request_embedding = await _request_embedding(request_text, embed)
        if request_embedding is None:
            return TurnSkills()
    cands = await candidates(request_embedding, store)
    result = TurnSkills(stubs=build_stubs(cands, tool_allowed))
    picked = choose_skill(cands, rng, tool_allowed)
    if picked is not None:
        cand, arm = picked
        # The arm was read with the live versions, so it is the same body load_body
        # would return; no second query.
        if arm.body:
            result.chosen = (cand.doc.id, arm.version)
            result.chosen_name = cand.doc.name
            result.body = arm.body
    return result


# ---------------------------------------------------------------- P2-20 presence


def offer_score(similarity: float, version: SkillVersion) -> float:
    """A skill's score in the shared pool, on select_tools' scale (P2-20):
    cosine plus ``tool_selection_success_weight`` x success rate (0.5 under 3 uses)."""
    rate = version.successes / version.attempts if version.attempts >= 3 else 0.5
    return similarity + settings.tool_selection_success_weight * rate


async def presence_offers(
    store: SkillStore,
    request_text: str,
    requester_role: str,
    rng: random.Random,
    *,
    tool_allowed: Callable[[str], bool],
    embed: Callable[[str], Awaitable[Any]] | None = None,
    request_embedding: list[float] | None = None,
) -> list[Any]:
    """The turn's skills for the shared presence pool, best score first (P2-20).

    The same candidates, live rule, tool filter and sampler as
    :func:`select_for_turn`: at most ``skill_index_max`` skills, each with its
    active version; the sampled (chosen) skill carries the sampled arm and its
    body, so only it may be full. Empty for a non-owner or without an embedding.
    """
    from aura.executor.tool_presence import SkillOffer

    if not selection_enabled() or requester_role != "owner":
        return []
    if request_embedding is None:
        if embed is None:
            return []
        request_embedding = await _request_embedding(request_text, embed)
        if request_embedding is None:
            return []
    cands = await candidates(request_embedding, store)
    picked = choose_skill(cands, rng, tool_allowed)
    offers: list[SkillOffer] = []
    for cand in cands:
        if len(offers) >= settings.skill_index_max:
            break
        stub = _stub(cand, tool_allowed)
        if stub is None:
            continue
        version = cand.versions[stub.version]
        body = ""
        if picked is not None and picked[0] is cand and picked[1].body:
            version, body = picked[1], picked[1].body
        offers.append(
            SkillOffer(
                name=stub.name,
                one_line=stub.one_line,
                doc_id=cand.doc.id,
                version=version.version,
                score=offer_score(cand.similarity, version),
                body=body,
                tags=tuple(stub.tags),
                tools=tuple(version.tools),
            )
        )
    offers.sort(key=lambda o: (-o.score, o.name))
    return offers


async def loadable(
    name: str, tool_allowed: Callable[[str], bool], store: SkillStore | None = None
) -> tuple[Any, str | None]:
    """``(SkillOffer, None)`` for a live skill whose active version's tools are all
    allowed, else ``(None, reason)`` (load_skill, P2-20). Reasons: ``unknown``,
    ``not_live``, ``tool_not_allowed``. The caller checks the requester's role."""
    from aura.executor.tool_presence import SkillOffer

    store = store or SkillStore()
    doc = await store.get_doc(name)
    if doc is None:
        return None, "unknown"
    if doc.state == "retired" or doc.active_version is None:
        return None, "not_live"
    ver = await store.get_version(doc.id, doc.active_version)
    if ver is None or ver.rejected or ver.approved_at is None or not ver.body:
        return None, "not_live"
    if not all(tool_allowed(t) for t in ver.tools):
        return None, "tool_not_allowed"
    return (
        SkillOffer(
            name=doc.name,
            one_line=_one_line(doc.when_to_use),
            doc_id=doc.id,
            version=ver.version,
            body=ver.body,
            tags=tuple(doc.tags),
            tools=tuple(ver.tools),
        ),
        None,
    )
