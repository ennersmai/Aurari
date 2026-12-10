"""Library lookup and card presence (P2-34). No model call anywhere in this module.

``search`` is a keyword and tag match done in Python over the cards (no SQL LIKE).
``card_offers`` puts cards in the shared presence pool as skill-like items: the stub
line is ``card: <title>: <one line>``, the full text is the card body (loaded with
``load_skill``). ``card_descriptors`` is what Striatum registers as one channel per
card (name, one_line, tags); Striatum itself is not touched by P2-34.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import numpy as np

from aura.config import settings
from aura.engines.library.store import CARD_PREFIX, ID_PREFIX, Card, CardStore

logger = logging.getLogger(__name__)

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by can do for from how i in is it me my of on or please some that the "
    "this to what when with you your".split()
)
TITLE_WEIGHT = 2.0
TAG_WEIGHT = 2.0
TEXT_WEIGHT = 1.0


def _norm(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def tokens(text: str) -> set[str]:
    return {_norm(w) for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def score(query: str, card: Card) -> float:
    """Keyword hits: title and tags count double, summary, rules and pitfalls once."""
    q = tokens(query)
    if not q:
        return 0.0
    title = tokens(card.title)
    tags = tokens(" ".join(card.domain_tags))
    text = tokens(" ".join([card.summary, *card.key_rules, *card.pitfalls]))
    total = 0.0
    for w in q:
        if w in title:
            total += TITLE_WEIGHT
        elif w in tags:
            total += TAG_WEIGHT
        elif w in text:
            total += TEXT_WEIGHT
    return total


def scaled(raw: float) -> float:
    return min(1.0, raw / settings.library_presence_score_scale)


def cosine(query: list[float] | None, card: Card) -> float | None:
    """Cosine of the query and the card embedding; None when either is missing or sizes differ."""
    if not query or not card.embedding or len(query) != len(card.embedding):
        return None
    q, v = np.asarray(query, dtype=float), np.asarray(card.embedding, dtype=float)
    denom = float(np.linalg.norm(q) * np.linalg.norm(v))
    return float(np.dot(q, v) / denom) if denom else None


def blend(query: str, card: Card, query_embedding: list[float] | None = None) -> float:
    """A card's score on the tools and skills scale (FU-14).

    Keyword part: ``scaled(score)``. With a query and a card embedding the cosine counts when
    it reaches ``library_semantic_floor``: ``semantic_weight x cosine + keyword_weight x
    keyword`` (skill presence blends cosine and a second score the same way). The result is
    never below the keyword part alone, so a card without an embedding (or a failed
    embedding call) ranks exactly as before.
    """
    kw = scaled(score(query, card))
    cos = cosine(query_embedding, card)
    if cos is None or cos < settings.library_semantic_floor:
        return kw
    return max(kw, settings.library_semantic_weight * cos + settings.library_keyword_weight * kw)


async def query_embedding_for(
    text: str, embed: Callable[[str], Awaitable[Any]] | None
) -> list[float] | None:
    """One embeddings call for ``text`` with the skills' timeout; None on any failure or no ``embed``."""
    if embed is None or not settings.library_semantic_enabled or not (text or "").strip():
        return None
    try:
        vec = await asyncio.wait_for(embed(text), timeout=settings.skill_embed_timeout_ms / 1000)
    except Exception as exc:  # noqa: BLE001 - keywords only
        logger.warning("library: query embedding unavailable (%s)", exc)
        return None
    return list(vec) if vec else None


async def search(
    query: str,
    store: CardStore | None = None,
    limit: int | None = None,
    *,
    query_embedding: list[float] | None = None,
    embed: Callable[[str], Awaitable[Any]] | None = None,
) -> list[tuple[float, Card]]:
    """Cards matching ``query``, best first (ties by title). Scores above 0 only; the score is
    :func:`blend` (keyword score scaled to 0..1, plus the cosine when embeddings are available).

    Embeddings are used only when ``query_embedding`` is given or ``embed`` is (one call);
    cards without one are embedded and stored lazily (``library_embed_backfill_max`` per call).
    Without either, this is the keyword match.
    """
    store = store or CardStore()
    limit = settings.library_lookup_max_results if limit is None else limit
    cards = await store.list()
    if not settings.library_semantic_enabled:
        query_embedding = None  # off means keywords only, whatever the caller computed
    elif query_embedding is not None or embed is not None:
        if query_embedding is None:
            query_embedding = await query_embedding_for(query, embed)
        if query_embedding is not None:
            await store.backfill_embeddings(cards)
    scored = [(blend(query, c, query_embedding), c) for c in cards]
    kept = [(s, c) for s, c in scored if s > 0]
    kept.sort(key=lambda x: (-x[0], x[1].title))
    return kept[:limit]


@dataclass(frozen=True)
class CardDescriptor:
    """What a Striatum channel needs of a card: the presence name, one line and tags."""

    name: str
    one_line: str
    tags: tuple[str, ...]


def descriptor(card: Card) -> CardDescriptor:
    return CardDescriptor(card.presence_name, card.one_line, tuple(card.domain_tags))


async def card_descriptors(store: CardStore | None = None) -> list[CardDescriptor]:
    """One descriptor per card for Striatum to register as a channel (P2-34 hands this
    over; P2-26 owns the Striatum side). Empty while the library flag is off."""
    if not settings.library_enabled:
        return []
    return [descriptor(c) for c in await (store or CardStore()).list()]


async def card_offers(
    request_text: str,
    requester_role: str,
    store: CardStore | None = None,
    *,
    request_embedding: list[float] | None = None,
    embed: Callable[[str], Awaitable[Any]] | None = None,
) -> list[Any]:
    """The turn's cards for the shared presence pool (SkillOffers), best score first.

    At most ``library_presence_max`` cards scoring at least ``library_presence_min_score``
    (the blend of keyword score and embedding similarity, FU-14, on the tools and skills scale); the best ``library_presence_full_max`` carry
    their body so they may be full, the rest are stubs. Owner only; empty when off.
    """
    from aura.executor.tool_presence import SkillOffer

    if not settings.library_enabled or requester_role != "owner" or settings.library_presence_max <= 0:
        return []
    ranked = await search(
        request_text, store, limit=settings.library_presence_max * 3,
        query_embedding=request_embedding, embed=embed)
    offers: list[Any] = []
    for s, card in ranked:
        if s < settings.library_presence_min_score:
            continue
        if len(offers) >= settings.library_presence_max:
            break
        offers.append(
            SkillOffer(
                name=card.presence_name,
                one_line=card.one_line,
                doc_id=card.id,
                version=0,
                score=s,
                body=card.body() if len(offers) < settings.library_presence_full_max else "",
                tags=tuple(card.domain_tags),
            )
        )
    return offers


def is_card_name(name: str) -> bool:
    return isinstance(name, str) and name.startswith(CARD_PREFIX)


def is_card_offer(offer: Any) -> bool:
    return str(getattr(offer, "doc_id", "")).startswith(ID_PREFIX)


async def loadable_card(name: str, store: CardStore | None = None) -> Any:
    """The SkillOffer (with its body) of the card called ``name`` ("card: <title>"), or None."""
    from aura.executor.tool_presence import SkillOffer

    if not settings.library_enabled or not is_card_name(name):
        return None
    card = await (store or CardStore()).get_by_title(name[len(CARD_PREFIX):])
    if card is None:
        return None
    return SkillOffer(
        name=card.presence_name, one_line=card.one_line, doc_id=card.id, version=0,
        body=card.body(), tags=tuple(card.domain_tags),
    )


async def note_applied(presence: Any, store: CardStore | None = None) -> list[str]:
    """Count one application for every card that is full in ``presence``; returns their ids.
    Never raises (the turn goes on)."""
    done: list[str] = []
    try:
        store = store or CardStore()
        for offer in getattr(presence, "skills_full", None) or ():
            if is_card_offer(offer):
                await store.note_applied(offer.doc_id)
                done.append(offer.doc_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("library: could not count card use (%s)", exc)
    return done
