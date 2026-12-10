"""P2-22: Striatum featurizer.

Turns the context a turn already has into a sparse situation vector
``{hash: value}``. Pure and deterministic: no model call, no embedding, no
network, no database, no ``datetime.now()`` (time comes from ``TurnContext.now``
or ``get_clock()``). Time budget: under 2 ms for a 500-word message (tested).

Hashing: ``blake2b(name, digest_size=8)`` masked to ``2**striatum_hash_bits``.
Python's ``hash()`` is never used, so vectors are identical across processes.
Collisions overwrite (value stays 1.0); the first name seen keeps the side table.

Feature names (the readable side table, for the inspector):

    bias                      constant 1.0
    route:<r>                 L1 route
    stakes:<low|mid|high>     L1 stakes bucket
    role:<r>  venue:<v>       requester role, venue
    hour:<n>  dow:<weekday|weekend>   clock buckets
    emo:<dim>:<low|mid|high>  top deviating emotion dimensions
    last:<tool>:<ok|fail>     the last tool call and its outcome
    rt:<tool>                 each of the last N tools
    seq:<a>><b>               consecutive pair of recent tools
    g:<goal id>               active goals
    e:<entity>   (text)       recall packet entities
    w:<word>     (text)       message words
    b:<w1>_<w2>  (text)       adjacent message word pairs

Privacy: only hashes are kept in the vector. The message is never stored by
this module. The side table lives in memory with the vector; what leaves it for
the trace (``FeatureVector.to_trace``) shows text kinds (w, b, e) as
``w:#<hash>`` unless ``striatum_trace_words`` is on. Structural names (route,
stakes, tools, goal ids, emotion, role, venue, time) are readable.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import blake2b
from typing import Any

from aura.clock import get_clock
from aura.config import settings

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)

_STOPWORDS = frozenset(
    "a an the and or but if so of to in on at by for with from as is are was were be been "
    "am do does did it its this that these those i me my you your we our they them he she "
    "his her not no yes can could would should will just please then than too very".split()
)

# Kinds whose names derive from user or memory text.
TEXT_KINDS = frozenset({"w", "b", "e"})

# Order used to rank features for the trace when no weights are known.
_KIND_PRIORITY = {
    k: i
    for i, k in enumerate(
        ["route", "stakes", "emo", "last", "seq", "g", "rt", "e", "role", "venue", "hour", "dow", "w", "b", "bias"]
    )
}


def _kind(name: str) -> str:
    return name.split(":", 1)[0]


def hash_name(name: str, bits: int | None = None) -> int:
    """Stable hash of a feature name into ``2**bits`` dimensions."""
    b = settings.striatum_hash_bits if bits is None else bits
    h = int.from_bytes(blake2b(name.encode("utf-8"), digest_size=8).digest(), "big")
    return h & ((1 << b) - 1)


def tokenize(text: str) -> list[str]:
    """Lowercase words, stop words and too short words dropped, cut to the word length cap."""
    cap = settings.striatum_max_word_len
    lo = settings.striatum_min_word_len
    out = []
    for w in _WORD_RE.findall((text or "")[: settings.striatum_max_chars].lower()):
        if len(w) >= lo and w not in _STOPWORDS:
            out.append(w[:cap])
    return out


@dataclass(frozen=True)
class TurnContext:
    """Everything the featurizer reads. All fields optional."""

    message: str = ""
    entities: Sequence[str] = ()
    goal_ids: Sequence[str] = ()
    # Oldest first: (tool name, succeeded).
    recent_tools: Sequence[tuple[str, bool]] = ()
    route: str | None = None
    stakes: float | None = None
    # Per-dimension deviation from baseline (EmotionState.deviation).
    emotion_deviation: Mapping[str, float] | None = None
    venue: str | None = None
    requester_role: str | None = None
    now: datetime | None = None


def emotion_deviation_of(state: Any) -> dict[str, float] | None:
    """Deviation map of an EmotionState (or None)."""
    dev = getattr(state, "deviation", None)
    return dict(dev) if dev else None


@dataclass
class FeatureVector:
    """Sparse situation vector plus the readable side table."""

    values: dict[int, float] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.values)

    def _add(self, name: str, value: float = 1.0) -> None:
        h = hash_name(name)
        if h not in self.values:
            self.names[h] = name
        self.values[h] = value

    def display_name(self, h: int) -> str:
        """Readable name; text kinds are masked unless striatum_trace_words is on."""
        name = self.names.get(h, f"#{h:x}")
        if _kind(name) in TEXT_KINDS and not settings.striatum_trace_words:
            return f"{_kind(name)}:#{h:x}"
        return name

    def top(self, n: int | None = None, weights: Mapping[int, float] | None = None) -> list[tuple[int, float]]:
        """Top features as (hash, score). Score is weight*value when weights are given,
        otherwise the value ranked by kind priority (structure before words)."""
        n = settings.striatum_trace_top if n is None else n
        if weights is not None:
            items = [(h, weights.get(h, 0.0) * v) for h, v in self.values.items()]
            items.sort(key=lambda t: (-abs(t[1]), t[0]))
        else:
            items = list(self.values.items())
            items.sort(key=lambda t: (_KIND_PRIORITY.get(_kind(self.names.get(t[0], "")), 99), t[0]))
        return items[:n]

    def to_trace(self, n: int | None = None, weights: Mapping[int, float] | None = None) -> dict[str, Any]:
        """Small JSON-safe record for the turn trace."""
        kinds: dict[str, int] = {}
        for h in self.values:
            k = _kind(self.names.get(h, "?"))
            kinds[k] = kinds.get(k, 0) + 1
        return {
            "count": len(self.values),
            "kinds": kinds,
            "top": [{"name": self.display_name(h), "score": round(s, 4)} for h, s in self.top(n, weights)],
        }


def _clean(s: str | None, limit: int = 40) -> str:
    return " ".join((s or "").lower().split())[:limit]


def featurize(ctx: TurnContext) -> FeatureVector:
    """Build the situation vector of one turn."""
    s = settings
    fv = FeatureVector()
    add = fv._add
    add("bias")

    if ctx.route:
        add(f"route:{_clean(ctx.route)}")
    if ctx.stakes is not None:
        st = float(ctx.stakes)
        add("stakes:" + ("low" if st < s.striatum_stakes_low else "high" if st >= s.striatum_stakes_high else "mid"))
    if ctx.requester_role:
        add(f"role:{_clean(ctx.requester_role)}")
    if ctx.venue:
        add(f"venue:{_clean(ctx.venue)}")

    now = ctx.now or get_clock().now()
    width = s.striatum_hour_bucket_hours
    add(f"hour:{now.hour // width * width}")
    add("dow:" + ("weekend" if now.weekday() >= 5 else "weekday"))

    dev = ctx.emotion_deviation
    if dev and s.striatum_emotion_top > 0:
        ranked = sorted(
            ((k, float(v)) for k, v in dev.items() if abs(float(v)) >= s.striatum_emotion_min_dev),
            key=lambda kv: (-abs(kv[1]), kv[0]),
        )[: s.striatum_emotion_top]
        for dim, v in ranked:
            b = "high" if v >= s.striatum_emotion_high_dev else "low" if v <= -s.striatum_emotion_high_dev else "mid"
            add(f"emo:{dim}:{b}")

    n_tools = s.striatum_recent_tools
    recent = list(ctx.recent_tools)[-n_tools:] if n_tools > 0 else []
    if recent:
        last, ok = recent[-1]
        add(f"last:{_clean(last)}:{'ok' if ok else 'fail'}")
        for name, _ in recent:
            add(f"rt:{_clean(name)}")
        for (a, _), (b, _) in zip(recent, recent[1:]):
            add(f"seq:{_clean(a)}>{_clean(b)}")

    for gid in list(ctx.goal_ids)[: s.striatum_max_goals]:
        add(f"g:{_clean(str(gid), 80)}")
    for ent in list(ctx.entities)[: s.striatum_max_entities]:
        c = _clean(ent)
        if c:
            add(f"e:{c}")

    toks = tokenize(ctx.message)
    cap = s.striatum_max_words
    seen: set[str] = set()
    for w in toks:
        if w not in seen:
            seen.add(w)
            add(f"w:{w}")
            if len(seen) >= cap:
                break
    pairs: set[str] = set()
    for a, b in zip(toks, toks[1:]):
        p = f"{a}_{b}"
        if p not in pairs:
            pairs.add(p)
            add(f"b:{p}")
            if len(pairs) >= cap:
                break
    return fv


# ---------------------------------------------------------------------------
# Channel descriptors (shared matrix and innate wiring, P2-23)
# ---------------------------------------------------------------------------


@dataclass
class ChannelDescriptor:
    """Descriptor features of one channel.

    ``features``: hash -> value in the descriptor space (``dn:`` name word,
    ``dw:`` one-liner word, ``dt:`` tag), the right-hand side of the shared
    situation x descriptor matrix. ``innate``: situation-space hashes of the
    same words (``w:<word>``), the words a new channel starts with positive
    weights on. Descriptor text is tool metadata, not user text, so names stay
    readable.
    """

    features: dict[int, float] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)
    innate: dict[int, float] = field(default_factory=dict)


def featurize_descriptor(name: str, one_line: str = "", tags: Sequence[str] = ()) -> ChannelDescriptor:
    d = ChannelDescriptor()
    cap = settings.striatum_descriptor_max_words

    def put(feat: str, innate_word: str | None) -> None:
        h = hash_name(feat)
        if h not in d.features:
            d.names[h] = feat
        d.features[h] = 1.0
        if innate_word:
            d.innate[hash_name(f"w:{innate_word}")] = 1.0

    for w in tokenize(name):
        put(f"dn:{w}", w)
    for w in tokenize(one_line):
        if len(d.features) >= cap:
            break
        put(f"dw:{w}", w)
    for t in tags:
        c = _clean(t)
        if c:
            put(f"dt:{c}", None)
    return d


def descriptor_for_tool(record: Any) -> ChannelDescriptor:
    """Descriptor of a ToolRecord (duck typed: name, one_line, tags)."""
    return featurize_descriptor(record.name, getattr(record, "one_line", ""), getattr(record, "tags", ()))
