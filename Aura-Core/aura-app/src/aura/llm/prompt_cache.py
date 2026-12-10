"""L3 prompt in cache order and the plan 7.1 budgets (P2-18).

Pure helpers, no model call, no clock. Used by ``LLMLayers`` only while
``settings.prompt_cache_order_enabled`` is on; with the flag off nothing here
runs and the L3 prompt is today's, byte for byte.

Cache order: the legacy builder already records ``(block, end_offset)`` marks
after each section (P2-15a). :func:`reorder` cuts the legacy prompt at those
marks and joins the sections again as

1. stable: the system protocol (without the time), identity (narrative, values,
   capabilities), with prompt v2 the <how_you_work> guide (P2-12), the action
   rule (v1 only) and response guidelines;
2. semi-stable: goals;
3. volatile: the current time, then every other block in its legacy order
   (insights, latent, cold start, emotion, memories, notes, skills, tools, the
   v2 <this_turn> block, and any block added later).

No section's wording changes (D10); only the time line moves out of the stable
prefix, so the prefix is byte-identical for identical stable inputs.
"""

from __future__ import annotations

import hashlib
from typing import Any

# The protocol section of the legacy builder renders this line; the builder is
# called with an empty time and the empty line is removed from the prefix.
EMPTY_TIME_LINE = "  <time></time>\n"

# Legacy mark names. The legacy prompt has two "identity" marks: the first ends
# the protocol section (system_protocol, system_context, user_profile), the
# second the <identity> block.
# "guide" is the P2-12 <how_you_work> block (prompt v2 only; absent otherwise).
STABLE_ORDER = ("protocol", "identity", "guide", "rules")
SEMI_STABLE = ("goals",)


def time_block(time_str: str) -> str:
    return f"<current_time>{time_str}</current_time>\n"


def split_sections(prompt: str, marks: list[tuple[str, int]]) -> list[tuple[str, str]]:
    """``(name, text)`` per legacy section; the first "identity" becomes "protocol"."""
    sections: list[tuple[str, str]] = []
    last = 0
    seen_identity = False
    for name, end in marks:
        if name == "identity" and not seen_identity:
            seen_identity = True
            name = "protocol"
        end = max(last, min(end, len(prompt)))
        sections.append((name, prompt[last:end]))
        last = end
    if last < len(prompt):
        sections.append(("rules", prompt[last:]))
    return sections


def reorder(
    prompt: str, marks: list[tuple[str, int]], time_str: str,
    out_marks: list | None = None,
) -> tuple[str, int]:
    """The legacy ``prompt`` (built with an empty time) in cache order.

    Returns ``(prompt, stable_chars)``: the reordered text and the length of
    its stable prefix. ``out_marks`` (when a list) gets the ``(block, end)``
    pairs of the new order for the turn trace, the protocol counted as
    "identity" like P2-15a does.
    """
    sections = split_sections(prompt, marks)
    by_name: dict[str, list[str]] = {}
    for name, text in sections:
        by_name.setdefault(name, []).append(text)
    if "protocol" in by_name:
        by_name["protocol"] = [t.replace(EMPTY_TIME_LINE, "", 1) for t in by_name["protocol"]]

    out = ""
    new_marks: list[tuple[str, int]] = []

    def add(name: str, text: str) -> None:
        nonlocal out
        out += text
        new_marks.append(("identity" if name == "protocol" else name, len(out)))

    for name in STABLE_ORDER:
        for text in by_name.get(name, []):
            add(name, text)
    stable_chars = len(out)
    for name in SEMI_STABLE:
        for text in by_name.get(name, []):
            add(name, text)
    add("time", time_block(time_str))
    placed = set(STABLE_ORDER) | set(SEMI_STABLE)
    for name, text in sections:
        if name not in placed:
            add(name, text)
    if out_marks is not None:
        out_marks.extend(new_marks)
    return out, stable_chars


def prefix_hash(prompt: str, stable_chars: int) -> str:
    """Short hash of the stable prefix, for the trace (equal hashes, equal bytes)."""
    return hashlib.sha256(prompt[:stable_chars].encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------- recall items


def split_items(block: str) -> tuple[str, list[str], str]:
    """``(head, items, tail)`` of a rendered recall block.

    The memory renderers write a wrapper line, one item per child element at
    two spaces of indent (deeper lines belong to the item above), and a closing
    line. Items come in rank order, so the last item is the lowest ranked. A
    block of another shape is one item.
    """
    lines = block.splitlines(keepends=True)
    if len(lines) < 3:
        return "", [block] if block else [], ""
    head, body, tail = lines[0], lines[1:-1], lines[-1]
    items: list[str] = []
    for line in body:
        starts_item = line.startswith("  <") and not line.startswith("  </")
        if starts_item or not items:
            items.append(line)
        else:
            items[-1] += line
    return head, items, tail


def drop_last_item(block: str) -> tuple[str, bool]:
    """``block`` without its lowest-ranked item; ``""`` when none is left."""
    head, items, tail = split_items(block)
    if not items:
        return block, False
    items = items[:-1]
    if not items:
        return "", True
    return head + "".join(items) + tail, True


def count_items(block: str) -> int:
    return len(split_items(block)[1]) if block else 0


# --------------------------------------------------------------------- stubs


def stubs_over_limit(stubs: list[str] | None, limit: int | None) -> int:
    """How many stub lines (P2-19 ``tool_stubs``, rank order) lie past ``limit``."""
    if not stubs or limit is None:
        return 0
    return max(0, len(stubs) - limit)
