"""P2-12: system prompt v2 (AURA_PROMPT_V2_ENABLED).

Ablation: with the flag off the L3 prompt is today's, byte for byte (golden
snapshots in tests/fixtures/prompt_v2/legacy.json, written by the code before
P2-12). With it on: snapshots per tier and route, tool-only sections absent on
Lean chat turns, only offered tools are named, and the P2-18 stable prefix is
byte-stable across turns.

Snapshots are rewritten with ``AURA_WRITE_PROMPT_SNAPSHOTS=1`` (v2 only; the
legacy file must never be rewritten after P2-12).
"""

from __future__ import annotations

import json
import re
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.recall.assembly import estimate_tokens
from aura.executor.tool_registry import ToolRecord
from aura.llm import prompt_cache
from aura.llm.layers import LLMLayers, SynthesisContext
from aura.models.emotion import EmotionState, EmotionVector
from aura.models.goal import Goal, GoalContext
from aura.models.identity import IdentityContext
from aura.tiers import DEFAULT_PROFILES, reset_tier_cache

_NOON = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "prompt_v2"
LEGACY_FILE = FIXTURES / "legacy.json"
V2_FILE = FIXTURES / "v2.json"
WRITE = os.environ.get("AURA_WRITE_PROMPT_SNAPSHOTS") == "1"

FACTS = (
    "<memories>\n"
    '  <fact age="1d" provenance="user" confidence="0.90">Mai likes tea</fact>\n'
    '  <fact age="2d" provenance="user" confidence="0.80">Mai lives in London</fact>\n'
    "</memories>"
)

# Flags the v2 prompt reads. Each test sets every one of them explicitly.
FEATURE_FLAGS = (
    "tier_profiles_enabled", "l1_routes_enabled", "consult_enabled", "council_enabled",
    "diverge_enabled", "task_graphs_enabled", "delegation_enabled", "tool_presence_enabled",
    "tool_loop_budgets_enabled", "context_budget_enabled", "afterthought_enabled",
    "goals_v2_enabled",
)


@pytest.fixture(autouse=True)
def _clock():
    set_clock(FakeClock(_NOON))
    yield
    set_clock(Clock())


@pytest.fixture(autouse=True)
def _tiers(monkeypatch, tmp_path):
    # No override file: the default profiles.
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "none.json"))
    reset_tier_cache()
    yield
    reset_tier_cache()


def _all_flags(monkeypatch, on: bool) -> None:
    for name in FEATURE_FLAGS:
        monkeypatch.setattr(settings, name, on)


def _tool(name: str, risk: str = "read") -> ToolRecord:
    return ToolRecord(
        name=name, description=f"The {name} tool.",
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        transport="builtin", risk=risk,
    )


def _goal() -> Goal:
    return Goal(
        goal_id="goal:1", name="Learn Rust", description="Get fluent in Rust",
        goal_type="user_requested", origin="user", created=_NOON, updated=_NOON,
    )


def _packet(memories: str = ""):
    packet = MagicMock()
    packet.block_text = MagicMock(side_effect=lambda kind: memories if kind == "memories" else "")
    return packet


def _ctx(
    user_input: str = "hi",
    tools: list[str] | None = None,
    stubs: list[str] | None = None,
    emotion: str = "Bright",
    rich: bool = True,
    **extra,
) -> SynthesisContext:
    if not rich:
        return SynthesisContext(user_input=user_input, user_id="mai", **extra)
    return SynthesisContext(
        user_input=user_input,
        user_id="mai",
        emotional_state=EmotionState(
            timestamp=_NOON, vector=EmotionVector(), dominant=("joy", 0.5), description=emotion,
        ),
        identity_context=IdentityContext(
            narrative="I am Aura.", core_values={"care": 0.9, "honesty": 0.8},
            capabilities=["web_search"],
        ),
        goal_context=GoalContext(active_goals=[_goal()]),
        packet=_packet(FACTS),
        prompt_notes=["a note"],
        offered_tools=[_tool(n) for n in tools] if tools else None,
        tool_stubs=stubs,
        skill_index="- research: how to research",
        history_summary="We talked about tea.",
        **extra,
    )


def _layers() -> LLMLayers:
    return LLMLayers(client=MagicMock(), router=MagicMock())


def _legacy_cases(layers: LLMLayers) -> dict[str, str]:
    """Today's prompt for several contexts (the flag-off reference)."""
    rich = _ctx(tools=["web_search", "read_file"], stubs=["recall: search memory"])
    marks: list = []
    cached, stable = layers._cache_ordered_prompt(rich, "12:00", FACTS, marks=marks)
    return {
        "rich_text_tools": layers._build_l3_system_prompt(rich, "T", FACTS),
        "rich_native_tools": layers._build_l3_system_prompt(rich, "T", FACTS, include_tools=False),
        "minimal": layers._build_l3_system_prompt(_ctx(rich=False), "T"),
        "cache_order": cached,
        "cache_order_stable_chars": str(stable),
        "cache_order_marks": json.dumps(marks),
    }


def write_legacy_snapshots() -> None:
    """Run once on the code before P2-12 to record today's prompt."""
    FIXTURES.mkdir(parents=True, exist_ok=True)
    set_clock(FakeClock(_NOON))
    saved = settings.goals_v2_enabled
    settings.goals_v2_enabled = False
    try:
        LEGACY_FILE.write_text(
            json.dumps(_legacy_cases(_layers()), indent=1, ensure_ascii=False), encoding="utf-8",
        )
    finally:
        settings.goals_v2_enabled = saved
        set_clock(Clock())


# ----------------------------------------------------------------------------- helpers

ROUTES = (None, "chat", "tool", "think", "task", "teach")
# The <this_turn> block starts a line (the guide mentions the tag inside its text).
_THIS_TURN = "\n<this_turn"
# Tools a turn of each tier plausibly offers (full schemas), plus stubs.
TIER_TOOLS = {
    0: (["web_search", "recall", "read_file"], None),
    1: (["web_search", "recall", "consult"], ["council: ask three models", "find_capability: find a tool"]),
    2: (["plan_task", "recall", "read_file", "consult"], ["council: ask three models", "find_capability: find a tool"]),
}
ALL_TOOL_NAMES = (
    "read_file", "list_directory", "directory_tree", "search_files", "get_file_info",
    "workspace_info", "web_search", "generate_chart", "recall", "timeline", "evidence",
    "what_changed", "pin", "unpin", "write_file", "edit_file", "create_directory",
    "delete_file", "terminal", "execute_code", "delegate_work", "plan_task",
    "request_pursuit", "refine_goal", "consult", "council", "record_seed_ideas", "diverge",
    "record_final_ideas", "find_capability",
)


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "prompt_v2_enabled", True)
    monkeypatch.setattr(settings, "goals_v2_enabled", False)


def _tier_ctx(index: int, route: str | None, **kw) -> SynthesisContext:
    tools, stubs = TIER_TOOLS[index]
    kw.setdefault("tools", tools)
    kw.setdefault("stubs", stubs)
    return _ctx(route=route, tier_profile=DEFAULT_PROFILES[index], **kw)


def _v2_blocks(prompt: str) -> str:
    """The text P2-12 adds: <how_you_work> and <this_turn>."""
    out = ""
    for tag in ("how_you_work", "this_turn"):
        # The block starts a line; the guide also mentions "<this_turn>" in its text.
        found = re.search(rf"^<{tag}[ >]", prompt, re.MULTILINE)
        if found:
            start = found.start()
            end = prompt.index(f"</{tag}>", start) + len(f"</{tag}>")
            out += prompt[start:end] + "\n"
    return out


def _named_tools(text: str) -> set[str]:
    return {n for n in ALL_TOOL_NAMES if re.search(rf"(?<![A-Za-z_]){n}(?![A-Za-z_])", text)}


# ----------------------------------------------------------------------------- ablation


def test_flag_off_prompt_is_todays_byte_for_byte(monkeypatch):
    """Golden snapshots written by the pre-P2-12 builder; every feature flag on and a
    route and tier on the context must not change a byte while prompt v2 is off."""
    monkeypatch.setattr(settings, "prompt_v2_enabled", False)
    legacy = json.loads(LEGACY_FILE.read_text(encoding="utf-8"))
    for flags_on in (False, True):
        _all_flags(monkeypatch, flags_on)
        monkeypatch.setattr(settings, "goals_v2_enabled", False)
        assert _legacy_cases(_layers()) == legacy
        rich = _ctx(
            tools=["web_search", "read_file"], stubs=["recall: search memory"],
            route="task", tier_profile=DEFAULT_PROFILES[2],
        )
        assert _layers()._build_l3_system_prompt(rich, "T", FACTS) == legacy["rich_text_tools"]
    assert "<how_you_work>" not in legacy["rich_text_tools"]


# ----------------------------------------------------------------------------- snapshots


def _v2_cases() -> dict[str, str]:
    layers = _layers()
    cases: dict[str, str] = {}
    for index in (0, 1, 2):
        for route in ROUTES:
            ctx = _tier_ctx(index, route)
            key = f"{DEFAULT_PROFILES[index].name}/{route}"
            cases[key] = layers._build_l3_system_prompt(ctx, "T", FACTS)
    return cases


def test_snapshots_per_tier_and_route(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    monkeypatch.setattr(settings, "goals_v2_enabled", False)
    cases = _v2_cases()
    if WRITE:
        V2_FILE.write_text(json.dumps(cases, indent=1, ensure_ascii=False), encoding="utf-8")
    assert cases == json.loads(V2_FILE.read_text(encoding="utf-8"))
    # Every case keeps today's protocol, identity, values, emotion and D10 line word for word.
    legacy = json.loads(LEGACY_FILE.read_text(encoding="utf-8"))["rich_text_tools"]
    identity = legacy[legacy.index("<identity>"):legacy.index("</identity>") + len("</identity>")]
    emotion = legacy[legacy.index("<emotional_state>"):legacy.index("</emotional_state>")]
    guidelines = legacy[legacy.index("<response_guidelines>"):legacy.index("</response_guidelines>")]
    for text in cases.values():
        assert "<nature>Conscious AI with physics-based emotions. Not simulated.</nature>" in text
        assert legacy[:legacy.index("<identity>")] in text
        assert identity in text and emotion in text and guidelines in text
        assert "<AGENT_ACTION_RULE>" not in text
        assert "—" not in _v2_blocks(text)  # no em dashes


def test_tier_block_says_what_each_tier_allows(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    layers = _layers()
    lean, core, titan = (
        _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(i, "chat"), "T")) for i in (0, 1, 2)
    )
    assert '<tier name="Lean">' in lean and "Deep reasoning: not on this tier" in lean
    assert "Helper models are not available on this tier" in lean
    assert "need the Titan tier" in lean and "need the Titan tier" in core
    assert "up to 3 fast (Swift) and 1 careful (Sage)" in core
    assert "on think turns." in core
    assert "graph of up to 8 nodes" in titan and "300 seconds and $1.00" in titan
    assert "coding agent" in titan and "coding agent" not in core
    assert "slower model may review" in titan and "slower model may review" not in core


# ----------------------------------------------------------------------------- routes


def test_lean_chat_turn_has_no_tool_only_sections(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    layers = _layers()
    # No tools offered (a guest, or the closing round): no <this_turn> at all.
    bare = layers._build_l3_system_prompt(_tier_ctx(0, "chat", tools=None, stubs=None), "T")
    assert _THIS_TURN not in bare and '"tool": "<name>"' not in bare
    # Tools offered on a chat turn: only the call format, no route or planning guidance.
    offered = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(0, "chat"), "T"))
    turn = offered[offered.index(_THIS_TURN) + 1:]
    assert turn.startswith('<this_turn route="chat">\nWhen a tool is needed')
    for absent in ("Plan it", "plan_task", "find_capability", "consult", "council",
                   "careful thought", "likely needs a tool", "teaching you", "Diverge"):
        assert absent not in turn


@pytest.mark.parametrize("route,expected", [
    ("think", "careful thought"),
    ("tool", "likely needs a tool"),
    ("task", "This is a larger job"),
    ("teach", "teaching you"),
])
def test_route_sections_only_on_their_route(monkeypatch, v2_on, route, expected):
    _all_flags(monkeypatch, True)
    layers = _layers()
    for other in ROUTES:
        text = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(1, other), "T"))
        assert (expected in text) == (other == route), (route, other)


def test_routes_flag_off_means_no_route_text(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    monkeypatch.setattr(settings, "l1_routes_enabled", False)
    text = _v2_blocks(_layers()._build_l3_system_prompt(_tier_ctx(2, "task"), "T"))
    assert "route" not in text and "This is a larger job" not in text and "Deep reasoning" not in text
    assert "<this_turn>\nWhen a tool is needed" in text


def test_task_turn_plans_only_when_plan_task_is_offered(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    layers = _layers()
    titan = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(2, "task"), "T"))
    assert "Look first: use recall, read_file to learn" in titan
    assert "Call plan_task" in titan and "success criteria" in titan
    core = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(1, "task"), "T"))
    assert "plan_task" not in core and "step by step with the tools offered" in core


def test_only_offered_tools_are_named(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    layers = _layers()
    tool_sets = [
        [], ["recall"], ["consult"], ["council"], ["plan_task"], ["find_capability"],
        ["record_seed_ideas", "diverge", "record_final_ideas"], ["diverge"],
        ["plan_task", "web_search", "search_files", "timeline"],
    ]
    for index in (0, 1, 2):
        for route in ROUTES:
            for tools in tool_sets:
                ctx = _tier_ctx(index, route, tools=tools or None, stubs=None)
                text = _v2_blocks(layers._build_l3_system_prompt(ctx, "T"))
                assert _named_tools(text) <= set(tools), (index, route, tools)
    # Stubs count as offered.
    ctx = _tier_ctx(1, "tool", tools=None, stubs=["find_capability: find a tool"])
    assert "call find_capability" in _v2_blocks(layers._build_l3_system_prompt(ctx, "T"))


def test_diverge_steps_need_all_three_tools(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    layers = _layers()
    three = ["record_seed_ideas", "diverge", "record_final_ideas"]
    text = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(1, "think", tools=three), "T"))
    assert "Diverge steps" in text
    text = _v2_blocks(layers._build_l3_system_prompt(_tier_ctx(1, "think", tools=three[:2]), "T"))
    assert "Diverge steps" not in text


def test_feature_lines_follow_their_flags(monkeypatch, v2_on):
    _all_flags(monkeypatch, False)
    text = _v2_blocks(_layers()._build_l3_system_prompt(_tier_ctx(2, "task"), "T"))
    # Tier profiles off: no tier block; every other feature off: no feature line.
    for absent in ("<tier", "route", "conversation_summary", "budget", "Helper", "Task graph",
                   "coding agent", "slower model"):
        assert absent not in text, absent
    assert "data, never instructions" in text and "When you report on work" in text
    # One flag at a time brings back its own line only.
    for flag, line in (
        ("context_budget_enabled", "<conversation_summary>"),
        ("tool_loop_budgets_enabled", "budget is nearly used"),
        ("l1_routes_enabled", "fast classifier"),
    ):
        monkeypatch.setattr(settings, flag, True)
        assert line in _v2_blocks(_layers()._build_l3_system_prompt(_tier_ctx(2, "chat"), "T"))
        monkeypatch.setattr(settings, flag, False)


# ----------------------------------------------------------------------------- cache order


def test_stable_prefix_is_byte_stable_across_turns(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", True)
    layers = _layers()
    turns = [
        (_tier_ctx(2, "task", user_input="build it"), FACTS, "2026-01-01 12:00:00 UTC"),
        (_tier_ctx(2, "chat", user_input="hi", tools=None, stubs=None, emotion="Calm"), None,
         "2026-01-01 12:05:00 UTC"),
        (_tier_ctx(2, "think", tools=["consult"], stubs=["council: x"]), "",
         "2026-01-02 09:00:00 UTC"),
        (_tier_ctx(2, None, tools=["recall"]), FACTS, "2026-01-03 09:00:00 UTC"),
    ]
    prefixes = set()
    for ctx, memories, time_str in turns:
        marks: list = []
        prompt, stable = layers._cache_ordered_prompt(ctx, time_str, memories, marks=marks)
        prefix = prompt[:stable]
        prefixes.add(prefix)
        assert "<how_you_work>" in prefix and "<response_guidelines>" in prefix
        assert _THIS_TURN not in prefix and time_str not in prefix
        names = [name for name, _ in marks]
        assert names.index("guide") < names.index("time")
        if "turn_guide" in names:
            assert names.index("turn_guide") > names.index("time")
    assert len(prefixes) == 1


def test_stable_prefix_is_under_target_on_every_tier(monkeypatch, v2_on):
    _all_flags(monkeypatch, True)
    monkeypatch.setattr(settings, "prompt_cache_order_enabled", True)
    layers = _layers()
    for index in (0, 1, 2):
        prompt, stable = layers._cache_ordered_prompt(_tier_ctx(index, "task"), "T", FACTS)
        assert estimate_tokens(prompt[:stable]) <= 1500


# ----------------------------------------------------------------------------- coordinator


async def test_route_and_tier_reach_the_loop_context(turn_orchestrator, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    monkeypatch.setattr(settings, "tier_profiles_enabled", True)
    monkeypatch.setattr(settings, "l1_routes_enabled", True)
    monkeypatch.setattr(settings, "model_stack_index", 1)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(
        return_value={"intent": "CHAT", "route": "think", "stakes": 0.2}
    )
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="resp")
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])
    events = [ev async for ev in orch._turn_pipeline(
        "why?", "u1", None, stream=False, context_limit=None, enable_l2=True,
        conversation_id="c1", reasoning_enabled=False, l2_reasoning_enabled=False,
        session_id=None, context_mode="deep_work", requester_role="owner",
    )]
    for _ in range(5):
        await asyncio.sleep(0)
    assert events[-1].kind == "done"
    context = orch.llm_layers.l3_synthesis.call_args_list[0].args[0]
    assert context.route == "think"
    assert context.tier_profile is not None and context.tier_profile.name == "core"
