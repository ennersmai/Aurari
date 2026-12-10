"""Concept cards (P2-34, Phase 2 plan Part 12): what Aura knows how to do and why.

Library cards live in their own table, never in the personal memory tables.
Every query is parameterised; times come from the clock provider. No model call.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from surrealdb import RecordID

from aura.clock import get_clock
from aura.config import settings
from aura.db.client import get_db_client
from aura.db.query_utils import extract_rows, to_record_id

logger = logging.getLogger(__name__)

TABLE = "concept_card"
CARD_PREFIX = "card: "  # the presence name of a card is "card: <title>"
ID_PREFIX = "concept_card:"


@dataclass
class Card:
    id: str
    title: str
    domain_tags: list[str] = field(default_factory=list)
    summary: str = ""
    key_rules: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    pitfalls: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    learned_at: datetime | None = None
    review_by: datetime | None = None
    confidence: float = 0.5
    applied_count: int = 0
    last_applied_at: datetime | None = None
    refresh_proposed_at: datetime | None = None
    unused_listed_at: datetime | None = None
    embedding: list[float] | None = None

    @property
    def presence_name(self) -> str:
        return CARD_PREFIX + self.title

    @property
    def one_line(self) -> str:
        return " ".join((self.summary or "").split())[: settings.tool_one_line_max_chars]

    def embed_text(self) -> str:
        """What is embedded: title, summary and key rules (FU-14)."""
        return "\n".join([self.title, self.summary, *self.key_rules]).strip()

    def body(self) -> str:
        """The full card text, cut to ``library_body_max_chars``."""
        parts = [f"Card: {self.title}"]
        if self.domain_tags:
            parts.append("Tags: " + ", ".join(self.domain_tags))
        if self.summary:
            parts.append(self.summary)
        for label, items in (
            ("Key rules", self.key_rules), ("Examples", self.examples), ("Pitfalls", self.pitfalls),
            ("Sources", self.sources),
        ):
            if items:
                parts.append(label + ":\n" + "\n".join(f"- {i}" for i in items))
        text = "\n\n".join(parts)
        limit = settings.library_body_max_chars
        return text if len(text) <= limit else text[:limit].rstrip() + "\n[card truncated]"


def title_key(title: str) -> str:
    return " ".join((title or "").lower().split())


def clean_tags(tags: Any) -> list[str]:
    seen: dict[str, None] = {}
    for t in tags or ():
        t = re.sub(r"\s+", "-", str(t).strip().lower())
        if t:
            seen.setdefault(t, None)
    return list(seen)


def review_by_for(tags: list[str], learned_at: datetime) -> datetime:
    """Fast-moving domains (library_fast_tags) are reviewed sooner than the rest."""
    fast = {t.strip().lower() for t in settings.library_fast_tags}
    days = settings.library_review_days_fast if fast & set(clean_tags(tags)) else settings.library_review_days_slow
    return learned_at + timedelta(days=days)


def _rid_str(value: Any) -> str:
    if isinstance(value, RecordID):
        return f"{value.table_name}:{value.id}"
    return str(value)


def _strings(value: Any) -> list[str]:
    return [str(v) for v in (value or ()) if str(v).strip()]


def _to_card(row: dict[str, Any]) -> Card:
    return Card(
        id=_rid_str(row["id"]),
        title=row.get("title") or "",
        domain_tags=_strings(row.get("domain_tags")),
        summary=row.get("summary") or "",
        key_rules=_strings(row.get("key_rules")),
        examples=_strings(row.get("examples")),
        pitfalls=_strings(row.get("pitfalls")),
        sources=_strings(row.get("sources")),
        learned_at=row.get("learned_at"),
        review_by=row.get("review_by"),
        confidence=float(row.get("confidence") if row.get("confidence") is not None else 0.5),
        applied_count=int(row.get("applied_count") or 0),
        last_applied_at=row.get("last_applied_at"),
        refresh_proposed_at=row.get("refresh_proposed_at"),
        unused_listed_at=row.get("unused_listed_at"),
        embedding=[float(x) for x in row["embedding"]] if row.get("embedding") else None,
    )


class CardStore:
    def __init__(self, db: Any = None, embed: Any = None) -> None:
        self._db = db
        self._embed = embed  # async text -> vector | None; default: the app's embeddings client

    async def embed(self, text: str, timeout_ms: int | None = None) -> list[float] | None:
        """One embeddings call (never a chat model). None when off, empty or on any failure."""
        if not settings.library_semantic_enabled or not (text or "").strip():
            return None
        try:
            fn = self._embed
            if fn is None:
                from aura.llm.embeddings import get_embeddings_client

                fn = get_embeddings_client().embed
            vec = await asyncio.wait_for(
                fn(text), timeout=(timeout_ms or settings.library_embed_timeout_ms) / 1000)
        except Exception as exc:  # noqa: BLE001 - a card without an embedding falls back to keywords
            logger.warning("library: card embedding unavailable (%s)", exc)
            return None
        return [float(x) for x in vec] if vec else None

    @property
    def db(self) -> Any:
        return self._db if self._db is not None else get_db_client()

    async def save(
        self,
        title: str,
        *,
        summary: str = "",
        domain_tags: list[str] | None = None,
        key_rules: list[str] | None = None,
        examples: list[str] | None = None,
        pitfalls: list[str] | None = None,
        sources: list[str] | None = None,
        confidence: float = 0.5,
    ) -> Card:
        """Create a card, or refresh the one with the same title (applied counters are kept,
        the review date restarts). Raises ValueError on an empty title."""
        key = title_key(title)
        if not key:
            raise ValueError("a card needs a title")
        now = get_clock().now()
        tags = clean_tags(domain_tags)
        data: dict[str, Any] = {
            "title": " ".join(title.split()),
            "title_key": key,
            "domain_tags": tags,
            "summary": summary.strip(),
            "key_rules": _strings(key_rules),
            "examples": _strings(examples),
            "pitfalls": _strings(pitfalls),
            "sources": _strings(sources),
            "learned_at": now,
            "review_by": review_by_for(tags, now),
            "confidence": min(1.0, max(0.0, float(confidence))),
        }
        vec = await self.embed("\n".join([data["title"], data["summary"], *data["key_rules"]]))
        if vec is not None:
            data["embedding"] = vec
        existing = await self._by_key(key)
        if existing is None:
            data["applied_count"] = 0
            rid = RecordID(TABLE, uuid4().hex[:12])
            rows = extract_rows(await self.db.query("CREATE $rid CONTENT $data", {"rid": rid, "data": data}))
        else:
            data["refresh_proposed_at"] = None
            data.setdefault("embedding", None)  # never keep the vector of the old text
            data["unused_listed_at"] = None
            rows = extract_rows(
                await self.db.query("UPDATE $rid MERGE $data RETURN AFTER",
                                    {"rid": to_record_id(existing.id), "data": data})
            )
        return _to_card(rows[0])

    async def backfill_embeddings(self, cards: list[Card]) -> int:
        """Embed and store up to ``library_embed_backfill_max`` cards that have no embedding
        (the card objects are updated in place). Returns how many were stored."""
        done = 0
        for card in cards:
            if done >= settings.library_embed_backfill_max or not settings.library_semantic_enabled:
                break
            if card.embedding is not None:
                continue
            vec = await self.embed(card.embed_text())
            if vec is None:
                break  # the client is down or off: do not retry every card
            await self.db.query("UPDATE $rid SET embedding = $vec", {"rid": to_record_id(card.id), "vec": vec})
            card.embedding = vec
            done += 1
        return done

    async def _by_key(self, key: str) -> Card | None:
        rows = extract_rows(await self.db.query(
            "SELECT * FROM concept_card WHERE title_key = $key LIMIT 1", {"key": key}))
        return _to_card(rows[0]) if rows else None

    async def get(self, card_id: str) -> Card | None:
        rows = extract_rows(await self.db.query("SELECT * FROM $rid", {"rid": to_record_id(card_id)}))
        return _to_card(rows[0]) if rows else None

    async def get_by_title(self, title: str) -> Card | None:
        return await self._by_key(title_key(title))

    async def list(self, limit: int | None = None) -> list[Card]:
        limit = settings.library_card_cap if limit is None else limit
        rows = extract_rows(await self.db.query(
            "SELECT * FROM concept_card ORDER BY learned_at DESC LIMIT $limit", {"limit": int(limit)}))
        return [_to_card(r) for r in rows]

    async def list_by_tag(self, tag: str, limit: int | None = None) -> list[Card]:
        """Cards carrying ``tag`` (cleaned like stored tags), by title."""
        cleaned = clean_tags([tag])
        if not cleaned:
            return []
        limit = settings.library_card_cap if limit is None else limit
        rows = extract_rows(await self.db.query(
            "SELECT * FROM concept_card WHERE domain_tags CONTAINS $tag ORDER BY title_key ASC LIMIT $limit",
            {"tag": cleaned[0], "limit": int(limit)}))
        return [_to_card(r) for r in rows]

    async def delete(self, card_id: str) -> bool:
        if await self.get(card_id) is None:
            return False
        await self.db.query("DELETE $rid", {"rid": to_record_id(card_id)})
        return True

    async def note_applied(self, card_id: str) -> None:
        """A card was put in front of the model for a turn: count it."""
        await self.db.query(
            "UPDATE $rid SET applied_count = (applied_count ?? 0) + 1, last_applied_at = $now",
            {"rid": to_record_id(card_id), "now": get_clock().now()},
        )

    async def mark(self, card_id: str, **fields: datetime) -> None:
        """Set ``refresh_proposed_at`` or ``unused_listed_at`` (review bookkeeping)."""
        allowed = {k: v for k, v in fields.items() if k in ("refresh_proposed_at", "unused_listed_at")}
        if allowed:
            await self.db.query("UPDATE $rid MERGE $data", {"rid": to_record_id(card_id), "data": allowed})

    async def stale(self, now: datetime | None = None) -> list[Card]:
        """Cards past ``review_by`` with no refresh proposed since (oldest due first)."""
        now = now or get_clock().now()
        rows = extract_rows(await self.db.query(
            "SELECT * FROM concept_card WHERE review_by != NONE AND review_by <= $now "
            "AND refresh_proposed_at = NONE ORDER BY review_by ASC LIMIT $limit",
            {"now": now, "limit": settings.library_card_cap}))
        return [_to_card(r) for r in rows]

    async def never_applied(self, now: datetime | None = None) -> list[Card]:
        """Cards learned over ``library_never_applied_days`` ago and never applied, not yet listed."""
        now = now or get_clock().now()
        cutoff = now - timedelta(days=settings.library_never_applied_days)
        rows = extract_rows(await self.db.query(
            "SELECT * FROM concept_card WHERE learned_at != NONE AND learned_at <= $cutoff "
            "AND (applied_count ?? 0) = 0 AND unused_listed_at = NONE ORDER BY learned_at ASC LIMIT $limit",
            {"cutoff": cutoff, "limit": settings.library_card_cap}))
        return [_to_card(r) for r in rows]
