"""Turn trace (P2-15a): one record per chat turn for the Mind Inspector.

A turn collects spans in memory (pre-intent, L1, appraisal, context gathering,
recall, tool selection, each L3 round, each tool call, the post-response steps)
and the token count of each prompt block. When the turn is over (after the
post-response chain, or at once for early replies) the record is written once,
in the background, to the ``turn_trace`` table.

Rules:

- Names, counts, timings, models, tokens and cost only. Never prompt text, user
  text, tool arguments or keys. Span attributes keep scalars only and cap strings.
- Recording never slows or breaks a turn: every public function here swallows
  and logs its errors; with ``turn_trace_enabled`` off :func:`start` returns
  None and every other helper is a no-op.
- Durations use ``time.perf_counter`` (the codebase has no monotonic clock in
  ``aura.clock``; ``tool_loop`` and ``consult`` use ``time.monotonic`` the same
  way). Wall-clock times come from ``get_clock()``.

The active turn lives in a ContextVar, so deep code (the L3 prompt builder, the
tool executor) can add to it without new parameters. Background tasks created
during the turn copy the context and so see the same trace; once the trace is
finished it ignores further additions.

Total cost of a turn: :meth:`TurnTrace.total_cost` (spans with a known cost plus
the consult helper calls). Live: :func:`current_cost_usd`. Stored: the
``total_cost_usd`` and ``cost_complete`` fields of the row, read with
:func:`turn_cost`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from contextvars import ContextVar, Token
from datetime import datetime, timedelta
from typing import Any, Iterator

from aura.clock import get_clock
from aura.config import settings

logger = logging.getLogger(__name__)

_monotonic = time.perf_counter

_MAX_STR = 80
# Span fields set directly; anything else goes into ``attrs``.
_SPAN_FIELDS = ("model", "tokens_in", "tokens_out", "tokens_estimated", "cost_usd")
# Consult record keys kept (never task, lens text or refs: those are tool arguments).
_CONSULT_KEYS = ("tier", "model", "ok", "latency_ms", "tokens_in", "tokens_out", "cost_usd")
# Span kinds that stand for a model call; an unknown cost on one makes the total incomplete.
_LLM_KINDS = ("llm",)

_CURRENT: ContextVar["TurnTrace | None"] = ContextVar("turn_trace", default=None)
_WRITES: set[asyncio.Task] = set()


def _scalar(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_STR]
    return None


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in attrs.items():
        if isinstance(k, str) and (v is None or isinstance(v, (str, int, float, bool))):
            out[k] = _scalar(v)
    return out


class SpanHandle:
    """An open span. ``set`` adds fields, ``end`` closes it (once)."""

    __slots__ = ("_trace", "_rec", "_t0", "_done")

    def __init__(self, trace: "TurnTrace", rec: dict[str, Any], t0: float) -> None:
        self._trace = trace
        self._rec = rec
        self._t0 = t0
        self._done = False

    def set(self, **fields: Any) -> "SpanHandle":
        try:
            for k, v in fields.items():
                if k in _SPAN_FIELDS:
                    self._rec[k] = _scalar(v)
                elif k == "prompt_blocks" and isinstance(v, dict):
                    self._rec[k] = {str(n): int(t) for n, t in v.items() if isinstance(t, int)}
                else:
                    self._rec["attrs"].update(_clean({k: v}))
        except Exception as exc:  # noqa: BLE001 - tracing never breaks a turn
            logger.debug("turn trace span set failed: %s", exc)
        return self

    def end(self, **fields: Any) -> None:
        if self._done:
            return
        self._done = True
        try:
            self.set(**fields)
            self._rec["duration_ms"] = round((_monotonic() - self._t0) * 1000, 3)
            self._trace._close(self)
        except Exception as exc:  # noqa: BLE001
            logger.debug("turn trace span end failed: %s", exc)


class _NullSpan:
    """The handle returned when no turn is being traced."""

    def set(self, **fields: Any) -> "_NullSpan":
        return self

    def end(self, **fields: Any) -> None:
        return None


NULL_SPAN = _NullSpan()


class TurnTrace:
    """In-memory spans of one turn."""

    def __init__(self, **meta: Any) -> None:
        self.turn_id = uuid.uuid4().hex
        self.started_at: datetime = get_clock().now()
        self._t0 = _monotonic()
        self.meta: dict[str, Any] = _clean(meta)
        self.spans: list[dict[str, Any]] = []
        self.spans_dropped = 0
        self._open: list[SpanHandle] = []
        self._step: SpanHandle | None = None
        self.prompt_blocks: dict[str, int] | None = None
        self._last_prompt: dict[str, int] | None = None
        # P2-18: budget drops of the last L3 prompt and of the first one taken,
        # and the usage of the last streamed model call (a stream returns none).
        self._last_budget: dict[str, Any] | None = None
        self.prompt_budget: dict[str, Any] | None = None
        self._stream_usage: dict[str, Any] | None = None
        # P2-40: the turn's history/memory split (numbers only).
        self.context_budget: dict[str, Any] | None = None
        # P2-24: Striatum features (top, hashed text) and the labels learned.
        self.striatum: dict[str, Any] | None = None
        self.consult: list[dict[str, Any]] = []
        self.handed_off = False
        self.closed = False
        self.record: dict[str, Any] | None = None

    # -- spans ---------------------------------------------------------------

    def begin(self, name: str, kind: str = "stage", parent: str | None = None, **fields: Any):
        if self.closed:
            return NULL_SPAN
        now = _monotonic()
        rec: dict[str, Any] = {
            "name": str(name)[:_MAX_STR],
            "kind": str(kind)[:_MAX_STR],
            "parent": parent,
            "start_ms": round((now - self._t0) * 1000, 3),
            "duration_ms": None,
            "model": None,
            "tokens_in": None,
            "tokens_out": None,
            "tokens_estimated": None,
            "cost_usd": None,
            "attrs": {},
        }
        handle = SpanHandle(self, rec, now)
        handle.set(**fields)
        self._open.append(handle)
        return handle

    def _close(self, handle: SpanHandle) -> None:
        with contextlib.suppress(ValueError):
            self._open.remove(handle)
        if self.closed:
            return
        if len(self.spans) >= settings.turn_trace_max_spans:
            self.spans_dropped += 1
            return
        self.spans.append(handle._rec)

    def step(self, name: str, kind: str = "post", **fields: Any) -> None:
        """Close the current sequential step and open ``name``."""
        self.end_step()
        handle = self.begin(name, kind, **fields)
        self._step = handle if isinstance(handle, SpanHandle) else None

    def end_step(self, **fields: Any) -> None:
        if self._step is not None:
            self._step.end(**fields)
            self._step = None

    def annotate(self, **meta: Any) -> None:
        self.meta.update(_clean(meta))

    # -- prompt blocks -------------------------------------------------------

    def note_prompt(self, blocks: dict[str, int]) -> None:
        self._last_prompt = dict(blocks)

    def take_prompt(self, user_input: str | None = None, loop_input: str | None = None) -> dict[str, int] | None:
        """The blocks of the last L3 prompt; splits tool results out of the user block.

        A later tool-loop round sends ``user_input`` plus the tool results as one
        user message; with both texts given the results are counted as
        ``tool_results``. The first prompt taken is the turn's ``prompt_blocks``.
        """
        blocks, self._last_prompt = self._last_prompt, None
        if blocks is None:
            return None
        if (
            isinstance(user_input, str) and isinstance(loop_input, str)
            and loop_input != user_input and loop_input.startswith(user_input)
        ):
            from aura.engines.recall.assembly import estimate_tokens

            blocks["user_message"] = estimate_tokens(user_input)
            blocks["tool_results"] = estimate_tokens(loop_input[len(user_input):])
        if self.prompt_blocks is None:
            self.prompt_blocks = dict(blocks)
        return blocks

    def note_budget(self, report: dict[str, Any]) -> None:
        self._last_budget = _clean(report)

    def take_budget(self) -> dict[str, Any] | None:
        """The budget report of the last L3 prompt; the first taken is the turn's."""
        report, self._last_budget = self._last_budget, None
        if report is not None and self.prompt_budget is None:
            self.prompt_budget = dict(report)
        return report

    def note_stream_usage(self, usage: dict[str, Any]) -> None:
        self._stream_usage = dict(usage)

    def take_stream_usage(self) -> dict[str, Any] | None:
        usage, self._stream_usage = self._stream_usage, None
        return usage

    def tokens_cached(self) -> int | None:
        """Cached prompt tokens over all model-call spans; None when none was reported."""
        found = [
            s["attrs"]["tokens_cached"] for s in self.spans
            if isinstance(s.get("attrs"), dict) and isinstance(s["attrs"].get("tokens_cached"), int)
        ]
        return sum(found) if found else None

    # -- consult and cost ----------------------------------------------------

    def capture_consult(self, records: list[dict[str, Any]]) -> None:
        self.consult = [
            _clean({k: r.get(k) for k in _CONSULT_KEYS}) for r in records if isinstance(r, dict)
        ]

    def total_cost(self) -> tuple[float, bool]:
        """``(total_usd, complete)``: known span costs plus consult costs.

        ``complete`` is False when any model-call span or consult call has no
        reported cost (the total is then a lower bound).
        """
        total, complete = 0.0, True
        for s in self.spans:
            cost = s.get("cost_usd")
            if isinstance(cost, (int, float)):
                total += float(cost)
            elif s.get("kind") in _LLM_KINDS:
                complete = False
        for r in self.consult:
            cost = r.get("cost_usd")
            if isinstance(cost, (int, float)):
                total += float(cost)
            else:
                complete = False
        return round(total, 6), complete

    # -- record --------------------------------------------------------------

    def finish(self, outcome: str | None = None) -> dict[str, Any] | None:
        if self.closed:
            return None
        self.end_step()
        for handle in list(self._open):
            handle.end(incomplete=True)
        self.closed = True
        if outcome is not None and "outcome" not in self.meta:
            self.meta["outcome"] = outcome
        total, complete = self.total_cost()
        blocks = self.prompt_blocks or None
        prompt_tokens = sum(blocks.values()) if blocks else None
        share = (
            round(blocks.get("user_message", 0) / prompt_tokens, 4)
            if blocks and prompt_tokens else None
        )
        self.record = {
            "turn_id": self.turn_id,
            "started_at": self.started_at,
            "finished_at": get_clock().now(),
            "duration_ms": round((_monotonic() - self._t0) * 1000, 3),
            "outcome": self.meta.get("outcome"),
            "stream": self.meta.get("stream"),
            "venue": self.meta.get("venue"),
            "requester_role": self.meta.get("requester_role"),
            "route": self.meta.get("route"),
            "tier": self.meta.get("tier"),
            "prompt_blocks": blocks,
            "prompt_tokens": prompt_tokens,
            "user_message_share": share,
            "spans": sorted(self.spans, key=lambda s: s["start_ms"]),
            "spans_dropped": self.spans_dropped,
            "consult": self.consult,
            "total_cost_usd": total,
            "cost_complete": complete,
            "tokens_cached": self.tokens_cached(),
            "prompt_budget": self.prompt_budget,
            "context_budget": self.context_budget,
            "striatum": self.striatum,
        }
        return self.record


# ---------------------------------------------------------------------------- module API


def start(**meta: Any) -> tuple["TurnTrace | None", "Token | None"]:
    """Begin tracing a turn; ``(None, None)`` when the flag is off or on error."""
    try:
        if not settings.turn_trace_enabled:
            return None, None
        trace = TurnTrace(**meta)
        return trace, _CURRENT.set(trace)
    except Exception as exc:  # noqa: BLE001
        logger.warning("turn trace start failed: %s", exc)
        return None, None


def detach(token: "Token | None") -> None:
    """Drop the trace from the caller's context (best effort)."""
    if token is None:
        return
    try:
        _CURRENT.reset(token)
    except Exception:  # noqa: BLE001 - another context drove the generator
        with contextlib.suppress(Exception):
            _CURRENT.set(None)


def current() -> "TurnTrace | None":
    trace = _CURRENT.get()
    return trace if trace is not None and not trace.closed else None


def begin(name: str, kind: str = "stage", **fields: Any):
    try:
        trace = current()
        return trace.begin(name, kind, **fields) if trace is not None else NULL_SPAN
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace begin failed: %s", exc)
        return NULL_SPAN


@contextlib.contextmanager
def span(name: str, kind: str = "stage", **fields: Any) -> Iterator[Any]:
    """Context manager around :func:`begin`; an exception marks the span ``error``."""
    handle = begin(name, kind, **fields)
    try:
        yield handle
    except BaseException:
        handle.end(error=True)
        raise
    handle.end()


def step(name: str, kind: str = "post", **fields: Any) -> None:
    try:
        trace = current()
        if trace is not None:
            trace.step(name, kind, **fields)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace step failed: %s", exc)


def end_step(**fields: Any) -> None:
    try:
        trace = current()
        if trace is not None:
            trace.end_step(**fields)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace end_step failed: %s", exc)


def annotate(**meta: Any) -> None:
    try:
        trace = current()
        if trace is not None:
            trace.annotate(**meta)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace annotate failed: %s", exc)


def active() -> bool:
    return current() is not None


def note_stub_upgrade(tool: str) -> None:
    """P2-19: L3 called a stub; its schema was loaded and the round re-run."""
    try:
        trace = current()
        if trace is not None:
            trace.begin("stub_upgrade", "presence", tool=str(tool)).end()
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace stub_upgrade failed: %s", exc)


def note_capability_miss(results: list[str]) -> None:
    """P2-19: one find_capability call (a presence miss) and the names it returned.

    Names only; the need text is a tool argument and is never recorded.
    """
    try:
        trace = current()
        if trace is not None:
            names = [str(n) for n in results]
            trace.begin(
                "capability_miss", "presence",
                chosen=names[0] if names else None,
                results=",".join(names),
                count=len(names),
            ).end()
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace capability_miss failed: %s", exc)


def note_skill_load(skill: str, before: str, outcome: str) -> None:
    """P2-20: one load_skill call: the skill, its level before (full, stub, absent)
    and the outcome (loaded, already_full, returned, or the refusal reason)."""
    try:
        trace = current()
        if trace is not None:
            trace.begin(
                "skill_load", "presence", skill=str(skill), before=str(before), outcome=str(outcome),
            ).end()
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace skill_load failed: %s", exc)


def note_prompt_blocks(blocks: dict[str, int]) -> None:
    """Called by the L3 prompt builder with token counts per block."""
    try:
        trace = current()
        if trace is not None:
            trace.note_prompt(blocks)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace prompt note failed: %s", exc)


def take_prompt_blocks(user_input: str | None = None, loop_input: str | None = None) -> dict[str, int] | None:
    try:
        trace = current()
        return trace.take_prompt(user_input, loop_input) if trace is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace prompt take failed: %s", exc)
        return None


def note_prompt_budget(report: dict[str, Any]) -> None:
    """Called by the L3 prompt builder with what the 7.1 budgets dropped (P2-18)."""
    try:
        trace = current()
        if trace is not None:
            trace.note_budget(report)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace budget note failed: %s", exc)


def note_context_budget(report: dict[str, Any]) -> None:
    """Record the turn's history/memory split (P2-40). Numbers only. Never raises."""
    try:
        trace = current()
        if trace is not None:
            trace.context_budget = _clean(report)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace context budget note failed: %s", exc)


def note_striatum(**fields: Any) -> None:
    """Merge Striatum fields into the turn's ``striatum`` record (P2-24). Never raises.

    The caller builds JSON-safe values: names, numbers, and feature names whose
    text kinds stay hashed unless ``striatum_trace_words`` is on.
    """
    try:
        trace = current()
        if trace is not None:
            if trace.striatum is None:
                trace.striatum = {}
            trace.striatum.update({str(k): v for k, v in fields.items()})
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace striatum note failed: %s", exc)


def take_prompt_budget() -> dict[str, Any] | None:
    try:
        trace = current()
        return trace.take_budget() if trace is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace budget take failed: %s", exc)
        return None


def note_stream_usage(usage: dict[str, Any]) -> None:
    """Called by the provider with the usage of a finished stream (P2-18)."""
    try:
        trace = current()
        if trace is not None:
            trace.note_stream_usage(usage)
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace stream usage note failed: %s", exc)


def take_stream_usage() -> dict[str, Any] | None:
    try:
        trace = current()
        return trace.take_stream_usage() if trace is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace stream usage take failed: %s", exc)
        return None


def llm_fields(
    usage: dict[str, Any] | None, tokens_in_est: int | None, tokens_out_est: int | None,
    cost: float | None = None,
) -> dict[str, Any]:
    """Real tokens and cost when reported, else the estimates (flagged) and cost None."""
    usage = usage if isinstance(usage, dict) else {}
    tin, tout = usage.get("tokens_in"), usage.get("tokens_out")
    cost_usd = usage.get("cost_usd")
    if cost_usd is None and isinstance(cost, (int, float)) and cost > 0:
        cost_usd = float(cost)
    out = {
        "tokens_in": tin if tin is not None else tokens_in_est,
        "tokens_out": tout if tout is not None else tokens_out_est,
        "tokens_estimated": tin is None or tout is None,
        "cost_usd": cost_usd,
    }
    # Cached prompt tokens (P2-18): only when the provider reported them.
    for key in ("tokens_cached", "tokens_cache_write"):
        if isinstance(usage.get(key), int):
            out[key] = usage[key]
    return out


def capture_consult() -> None:
    """Copy this turn's consult helper calls (P2-27, FU-03) onto the trace."""
    try:
        trace = current()
        if trace is None or not settings.consult_enabled:
            return
        from aura.tools.consult import turn_records

        trace.capture_consult(turn_records())
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace consult capture failed: %s", exc)


def current_cost_usd() -> float | None:
    """Live total cost of the active turn (spans so far plus consult calls), None if untraced.

    For the per-turn USD budget and P2-40. Consult calls are counted once
    :func:`capture_consult` has run (after generation); before that only spans.
    """
    trace = current()
    if trace is None:
        return None
    try:
        if settings.consult_enabled:
            from aura.tools.consult import turn_records

            trace.capture_consult(turn_records())
        return trace.total_cost()[0]
    except Exception as exc:  # noqa: BLE001
        logger.debug("turn trace cost failed: %s", exc)
        return None


def finish(trace: "TurnTrace | None", outcome: str | None = None, db: Any = None) -> "asyncio.Task | None":
    """Close ``trace`` and write its record in the background. Never raises."""
    if trace is None:
        return None
    try:
        record = trace.finish(outcome)
        if record is None:
            return None
        task = asyncio.get_running_loop().create_task(write_record(record, db=db))
        _WRITES.add(task)
        task.add_done_callback(_WRITES.discard)
        return task
    except Exception as exc:  # noqa: BLE001
        logger.warning("turn trace finish failed: %s", exc)
        return None


async def run_post(trace: "TurnTrace", coro: Any) -> Any:
    """Run the post-response chain under a ``post_response`` span, then finish the trace."""
    handle = trace.begin("post_response", "stage")
    try:
        return await coro
    finally:
        with contextlib.suppress(Exception):
            trace.end_step()
            handle.end()
        finish(trace)


# ---------------------------------------------------------------------------- storage


def _db(db: Any) -> Any:
    if db is not None:
        return db
    from aura.db.client import get_db_client

    return get_db_client()


async def write_record(record: dict[str, Any], db: Any = None) -> bool:
    """Write one turn_trace row and enforce retention. Never raises."""
    try:
        from aura.db.query_utils import to_record_id

        db = _db(db)
        rid = to_record_id(f"turn_trace:{record['turn_id']}")
        await db.query("CREATE $rid CONTENT $data", {"rid": rid, "data": record})
        await prune(db)
        return True
    except Exception as exc:  # noqa: BLE001 - tracing must never break a turn
        logger.warning("turn trace write failed: %s", exc)
        return False


async def prune(db: Any = None) -> None:
    """Keep at most ``turn_trace_keep_last`` rows, none older than ``turn_trace_keep_days``."""
    from aura.db.query_utils import extract_rows

    db = _db(db)
    cutoff = get_clock().now() - timedelta(days=settings.turn_trace_keep_days)
    await db.query("DELETE turn_trace WHERE started_at < $cutoff", {"cutoff": cutoff})
    rows = extract_rows(await db.query(
        "SELECT id, started_at FROM turn_trace ORDER BY started_at DESC START $keep",
        {"keep": settings.turn_trace_keep_last},
    ))
    ids = [r["id"] for r in rows if isinstance(r, dict) and r.get("id") is not None]
    if ids:
        await db.query("DELETE turn_trace WHERE id IN $ids", {"ids": ids})


_ROW_DEFAULTS = {
    "finished_at": None, "duration_ms": None, "outcome": None, "stream": None, "venue": None,
    "requester_role": None, "route": None, "tier": None, "prompt_blocks": None,
    "prompt_tokens": None, "user_message_share": None, "spans": [], "spans_dropped": 0,
    "consult": [], "total_cost_usd": None, "cost_complete": None,
    "tokens_cached": None, "prompt_budget": None, "context_budget": None, "striatum": None,
}
_SPAN_DEFAULTS = {
    "parent": None, "duration_ms": None, "model": None, "tokens_in": None, "tokens_out": None,
    "tokens_estimated": None, "cost_usd": None, "attrs": {},
}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def _row_out(row: dict[str, Any], with_spans: bool) -> dict[str, Any]:
    """A stored row as JSON: missing (None) fields restored, datetimes as ISO strings."""
    out = {**_ROW_DEFAULTS, **{k: v for k, v in row.items() if k != "id"}}
    out["started_at"] = _iso(out.get("started_at"))
    out["finished_at"] = _iso(out.get("finished_at"))
    spans = [{**_SPAN_DEFAULTS, **s} for s in (out.get("spans") or []) if isinstance(s, dict)]
    out["span_count"] = len(spans)
    if with_spans:
        out["spans"] = spans
        out["consult"] = [
            {**{k: None for k in _CONSULT_KEYS}, **c} for c in (out.get("consult") or [])
            if isinstance(c, dict)
        ]
    else:
        out.pop("spans", None)
        out.pop("consult", None)
    return out


async def list_turns(limit: int, before: datetime | None = None, db: Any = None) -> list[dict[str, Any]]:
    """Newest first; ``before`` pages back by ``started_at``. Rows without spans."""
    from aura.db.query_utils import extract_rows

    db = _db(db)
    if before is not None:
        rows = await db.query(
            "SELECT * FROM turn_trace WHERE started_at < $before ORDER BY started_at DESC LIMIT $limit",
            {"before": before, "limit": limit},
        )
    else:
        rows = await db.query(
            "SELECT * FROM turn_trace ORDER BY started_at DESC LIMIT $limit", {"limit": limit}
        )
    return [_row_out(r, with_spans=False) for r in extract_rows(rows) if isinstance(r, dict)]


async def get_turn(turn_id: str, db: Any = None) -> dict[str, Any] | None:
    from aura.db.query_utils import extract_rows, to_record_id

    db = _db(db)
    rows = extract_rows(await db.query(
        "SELECT * FROM $rid", {"rid": to_record_id(f"turn_trace:{turn_id}")}
    ))
    rows = [r for r in rows if isinstance(r, dict)]
    return _row_out(rows[0], with_spans=True) if rows else None


async def turn_cost(turn_id: str, db: Any = None) -> tuple[float | None, bool | None]:
    """``(total_cost_usd, cost_complete)`` of a stored turn; ``(None, None)`` if unknown."""
    try:
        row = await get_turn(turn_id, db=db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("turn trace cost read failed: %s", exc)
        return None, None
    if row is None:
        return None, None
    return row.get("total_cost_usd"), row.get("cost_complete")
