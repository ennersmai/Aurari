"""P2-25: daily Striatum metrics from the turn traces, written to docs/metrics/striatum.md.

No model call. Reads the ``striatum.presence`` block that ``learn.learn_turn``
writes on each owner turn (needs ``AURA_TURN_TRACE_ENABLED=true`` and
``striatum_mode`` shadow or on) and compares the two selectors per local day
(``settings.app_timezone``):

- hit rate: called tools (distinct per turn, find_capability left out) that the
  selector had at full or stub, over all called tools;
- miss rate: called tools it had absent, over all called tools (1 - hit rate);
- waste: schema tokens of full tools that were not called, per turn;
- tokens per turn: schema tokens of the full tools plus the stub lines.

Levels are the ones decided before stub upgrades and find_capability promotions.
Token counts are ``offer_tokens`` estimates (``estimate_tokens`` of the native
tool definition and of the stub line). find_capability is full in both selectors,
so it is left out of every number. Each selector's columns cover the turns where
its levels are known: in shadow both are; in on mode, turns Striatum offered have
no select_tools levels.

Run (from the aura-app folder, with the database reachable)::

    python -m aura.engines.striatum.metrics

It reads ``striatum_metrics_days`` days of traces and rewrites
``striatum_metrics_path``; rows already in the file for older days are kept, so
the table outlives the ``turn_trace_keep_days`` retention.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

from aura.clock import get_clock
from aura.config import settings

_APP_ROOT = Path(__file__).resolve().parents[4]
_ROW_RE = re.compile(r"^\| (\d{4}-\d{2}-\d{2}) \|")
SIDES = ("selector", "striatum")


@dataclass
class SideStats:
    turns: int = 0
    called: int = 0
    hits: int = 0
    misses: int = 0
    waste_tokens: int = 0
    offer_tokens: int = 0

    def add(self, levels: Mapping[str, Any], called: Iterable[str], tokens: Mapping[str, Any]) -> None:
        full = [n for n in levels.get("full") or () if n != "find_capability"]
        stub = [n for n in levels.get("stub") or () if n != "find_capability"]
        offered = set(full) | set(stub)
        called_set = {n for n in called if n != "find_capability"}

        def tok(name: str, i: int) -> int:
            t = tokens.get(name)
            try:
                return int(t[i]) if t else 0
            except (TypeError, ValueError, IndexError):
                return 0

        self.turns += 1
        self.called += len(called_set)
        self.hits += len(called_set & offered)
        self.misses += len(called_set - offered)
        self.waste_tokens += sum(tok(n, 0) for n in full if n not in called_set)
        self.offer_tokens += sum(tok(n, 0) for n in full) + sum(tok(n, 1) for n in stub)

    @property
    def hit_rate(self) -> float | None:
        return self.hits / self.called if self.called else None

    @property
    def miss_rate(self) -> float | None:
        return self.misses / self.called if self.called else None

    @property
    def waste_per_turn(self) -> float | None:
        return self.waste_tokens / self.turns if self.turns else None

    @property
    def tokens_per_turn(self) -> float | None:
        return self.offer_tokens / self.turns if self.turns else None


@dataclass
class DayMetrics:
    day: str
    turns: int = 0
    striatum_offered: int = 0          # on mode: turns Striatum decided
    fallbacks: dict[str, int] = field(default_factory=dict)
    sides: dict[str, SideStats] = field(default_factory=lambda: {s: SideStats() for s in SIDES})


def _local_day(value: Any) -> str | None:
    from datetime import datetime

    from aura.engines.striatum.learn import local_now

    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return local_now(value).date().isoformat()


def aggregate(rows: Iterable[Mapping[str, Any]]) -> list[DayMetrics]:
    """Per-day metrics of turn_trace rows (``started_at`` and ``striatum``), oldest day first."""
    days: dict[str, DayMetrics] = {}
    for row in rows:
        st = row.get("striatum") or {}
        pres = st.get("presence") if isinstance(st, Mapping) else None
        if not isinstance(pres, Mapping) or pres.get("error"):
            continue
        day = _local_day(row.get("started_at"))
        if day is None:
            continue
        dm = days.setdefault(day, DayMetrics(day))
        dm.turns += 1
        if pres.get("source") == "striatum":
            dm.striatum_offered += 1
        if pres.get("fallback"):
            dm.fallbacks[str(pres["fallback"])] = dm.fallbacks.get(str(pres["fallback"]), 0) + 1
        called = list(pres.get("called") or [])
        tokens = pres.get("tokens") or {}
        for side in SIDES:
            levels = pres.get(side)
            if isinstance(levels, Mapping):
                dm.sides[side].add(levels, called, tokens)
    return [days[d] for d in sorted(days)]


async def load_rows(db: Any = None, days: int | None = None) -> list[dict[str, Any]]:
    """turn_trace rows with a Striatum record from the last ``days`` days."""
    from aura.db.query_utils import extract_rows
    from aura.turn_trace import _db

    db = _db(db)
    since = get_clock().now() - timedelta(days=settings.striatum_metrics_days if days is None else days)
    rows = extract_rows(await db.query(
        "SELECT started_at, striatum FROM turn_trace WHERE started_at >= $since AND striatum != NONE "
        "ORDER BY started_at",
        {"since": since},
    ))
    return [r for r in rows if isinstance(r, dict)]


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{100 * v:.1f}%"


def _num(v: float | None) -> str:
    return "-" if v is None else f"{v:,.0f}"


def day_row(dm: DayMetrics) -> str:
    sel, stri = dm.sides["selector"], dm.sides["striatum"]
    fb = ", ".join(f"{k} {v}" for k, v in sorted(dm.fallbacks.items())) or "-"
    cells = [
        dm.day, str(dm.turns), str(max(sel.called, stri.called)),
        _pct(sel.hit_rate), _pct(stri.hit_rate),
        _pct(sel.miss_rate), _pct(stri.miss_rate),
        _num(sel.waste_per_turn), _num(stri.waste_per_turn),
        _num(sel.tokens_per_turn), _num(stri.tokens_per_turn),
        str(dm.striatum_offered), fb,
    ]
    return "| " + " | ".join(cells) + " |"


HEADER = (
    "| Day | Turns | Calls | Hit select_tools | Hit Striatum | Miss select_tools | Miss Striatum "
    "| Waste/turn select_tools | Waste/turn Striatum | Tokens/turn select_tools | Tokens/turn Striatum "
    "| Striatum offered | Fallbacks |"
)
_SEP = "|" + "---|" * 13


def render(days: list[DayMetrics], existing: Mapping[str, str] | None = None) -> str:
    """The whole markdown file; ``existing`` day rows not recomputed are kept."""
    rows = dict(existing or {})
    for dm in days:
        rows[dm.day] = day_row(dm)
    now = get_clock().now()
    lines = [
        "# Striatum shadow metrics (P2-25)",
        "",
        "Written by `python -m aura.engines.striatum.metrics` (run from the aura-app folder, database",
        "reachable) from the turn traces' `striatum.presence` blocks. No model calls. Needs",
        "`AURA_TURN_TRACE_ENABLED=true` and `AURA_STRIATUM_MODE` shadow (default) or on.",
        "",
        "- Hit: called tools the selector had at full or stub (levels before stub upgrades and",
        "  find_capability promotions). Miss: called tools it had absent. Both over all called tools.",
        "- Waste/turn: schema tokens of full tools that were not called. Tokens/turn: full schemas",
        "  plus stub lines. Token counts are `offer_tokens` estimates; find_capability is left out.",
        "- Each selector's columns cover the turns where its levels are known (in on mode the turns",
        "  Striatum offered have no select_tools levels). Striatum offered: turns Striatum decided",
        "  (on mode). Fallbacks: on mode turns that used select_tools, by reason.",
        "- Days are local days in `APP_TIMEZONE`; today's row is partial until the day ends.",
        "",
        f"Last written: {now.isoformat(timespec='seconds')}",
        "",
        HEADER,
        _SEP,
    ]
    lines.extend(rows[d] for d in sorted(rows))
    if not rows:
        lines.append("| (no Striatum turns recorded yet) |" + " |" * 12)
    return "\n".join(lines) + "\n"


def metrics_path(path: str | Path | None = None) -> Path:
    p = Path(path if path is not None else settings.striatum_metrics_path)
    return p if p.is_absolute() else _APP_ROOT / p


def existing_rows(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _ROW_RE.match(line)
        if m:
            out[m.group(1)] = line
    return out


async def write_daily(db: Any = None, path: str | Path | None = None, days: int | None = None) -> Path:
    """Compute the daily metrics and write the markdown file. Returns its path."""
    target = metrics_path(path)
    old = existing_rows(target.read_text(encoding="utf-8")) if target.exists() else {}
    computed = aggregate(await load_rows(db, days))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(computed, old), encoding="utf-8")
    return target


async def _main() -> None:
    from aura.db.client import get_db_client

    db = get_db_client()
    await db.connect()
    try:
        path = await write_daily(db)
        print(f"Striatum metrics written to {path}")
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(_main())
