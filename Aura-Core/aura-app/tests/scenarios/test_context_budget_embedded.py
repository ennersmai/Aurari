"""P2-40 against the real schema: recall dedup by source episode, the rolling
conversation summary store, its update in the post-response chain, and the
split on the stored turn trace.

Embedded SurrealDB with the app schema (``EmbeddedSurrealDB``), deterministic
``HashedBagOfWordsEmbeddings``, fake LLMs only. Settings change through
``monkeypatch.setattr``; the FakeClock is restored with ``set_clock(Clock())``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import MethodType
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.db.query_utils import extract_rows
from aura.engines.memory import rolling_summary
from aura.engines.memory.manager import MemoryManager
from aura.engines.memory.v2.episodes import store_episode
from aura.engines.memory.v2.extraction import Extraction
from aura.engines.memory.v2.facts import write_facts
from aura.engines.recall import RecallEngine, RecallRequest
from aura.orchestrator import context_budget as cb
from aura.orchestrator.coordinator import Orchestrator
from aura.tiers import TierProfile
from tests.scenarios.runner import EmbeddedSurrealDB, HashedBagOfWordsEmbeddings, StubLatentEngine

_NOON = datetime(2026, 1, 7, 12, 0, 0, tzinfo=timezone.utc)

LISBON = "I moved to Lisbon in the spring."
PIXEL = "My cat Pixel lives with me in Lisbon."


@pytest.fixture
async def db(monkeypatch):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_NOON))
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    yield d
    set_clock(Clock())
    await d.close()


# ----------------------------------------------------------------------------- dedup


def _fact(content: str, subject: str, predicate: str, obj: str) -> dict:
    return {
        "content": content, "kind": "fact", "subject": subject, "predicate": predicate, "object": obj,
        "about": [obj], "asserted_by": "user", "implied": False, "negates": False,
    }


async def _learn(db, embeddings, text: str, subject: str, predicate: str, obj: str) -> None:
    episode_id = await store_episode(
        db, embeddings, user_text=text, aura_text="Aura replies.", speaker="owner", venue="app",
        conversation_id="c1", emotional_signature={"joy": 0.2}, salience=0.4,
    )
    rows = await db.query("SELECT * FROM $rid", {"rid": episode_id})
    extraction = Extraction.model_validate(
        {"entities": [], "facts": [_fact(text, subject, predicate, obj)], "questions": [], "predictions": []}
    )
    await write_facts(db, embeddings, rows[0], extraction)


async def _recall(db, history_texts: list[str]):
    manager = MemoryManager()
    manager.db = db  # type: ignore[assignment]
    manager.embeddings = HashedBagOfWordsEmbeddings()  # type: ignore[assignment]
    engine = RecallEngine(memory_manager=manager, latent_engine=StubLatentEngine())
    return await engine.recall(RecallRequest(
        user_id="owner", user_input="Lisbon cat Pixel moved", limit=5, include_cold_start=False,
        include_latent=False, token_budget=100_000, venue="app", history_user_texts=history_texts,
    ))


async def test_recall_drops_facts_whose_source_episode_is_in_the_history(db, monkeypatch):
    monkeypatch.setattr(settings, "recall_channels_enabled", True)
    monkeypatch.setattr(settings, "memory_v2_recall_enabled", True)
    embeddings = HashedBagOfWordsEmbeddings()
    await _learn(db, embeddings, LISBON, "I", "moved to", "Lisbon")
    await _learn(db, embeddings, PIXEL, "Pixel", "is the cat of", "me")

    # Ablation: no history texts, both facts are recalled and nothing is in_history.
    off = await _recall(db, [])
    text = off.block_text("memories") or ""
    assert LISBON in text and PIXEL in text
    assert not any(item.fate == "in_history" for item in off.trace.items)

    # The Lisbon message is in the verbatim history (case and spacing differ).
    on = await _recall(db, ["  i moved to LISBON in the spring.  "])
    text = on.block_text("memories") or ""
    assert PIXEL in text and LISBON not in text
    dropped = [item for item in on.trace.items if item.fate == "in_history"]
    assert len(dropped) == 1 and dropped[0].block == "memories" and dropped[0].tokens > 0
    kept_keys = {item.key for item in on.trace.items if item.fate == "kept"}
    assert dropped[0].key not in kept_keys


# ----------------------------------------------------------------------------- summary store


class _FakeL5:
    def __init__(self, reply: str = "Mai and Aura agreed to ship Sluice on Friday.", fail: bool = False):
        self.calls: list[dict] = []
        self.reply = reply
        self.fail = fail

    async def plain_call(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("provider down")
        return self.reply


def _long_history(n: int = 40) -> list[dict]:
    first = [{"role": "user", "content": "Decision: we ship Sluice on Friday. " + "a" * 1600}]
    rest = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i} " + "x" * 1600}
        for i in range(1, n)
    ]
    return first + rest


def _plan(history, key="conv:c1", budget=2000):
    profile = TierProfile(context_budget_tokens=budget, history_floor_exchanges=1)
    return cb.plan_turn(
        profile, "hi", history, context_limit=None, l1_route=None, clock=get_clock(), key=key,
    )


async def test_repeated_summary_boundary(db, monkeypatch):
    from types import SimpleNamespace
    from aura.orchestrator.context_budget import fingerprint
    monkeypatch.setattr(settings, "layer_l5_enabled", True)
    messages = [{"role": "user", "content": s} for s in ["hello", "ok", *map(str, range(7)), "ok"]]
    plan = SimpleNamespace(overflow=True, key="repeat", floor_messages=0, full_history=messages)
    await rolling_summary.save("repeat", "prior", fingerprint(messages[1]), 2, model="test", db=db)
    assert rolling_summary._new_messages(messages, fingerprint(messages[1]), 2) == messages[2:]
    assert await rolling_summary.maybe_update(_FakeL5(), plan, db=db) == "updated"
    assert (await rolling_summary.load("repeat", db))["covered_messages"] == 10
    assert await rolling_summary.maybe_update(_FakeL5(), plan, db=db) == "up_to_date"
    plan.full_history = messages[3:7]
    assert await rolling_summary.maybe_update(_FakeL5(), plan, db=db) == "up_to_date"


async def test_summary_update_stores_only_for_its_own_conversation(db, monkeypatch):
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    monkeypatch.setattr(settings, "context_summary_input_max_tokens", 100_000)
    history = _long_history()
    plan = _plan(history)
    assert plan.overflow
    l5 = _FakeL5()

    assert await rolling_summary.maybe_update(l5, plan) == "updated"
    assert len(l5.calls) == 1
    call = l5.calls[0]
    assert call["model"] == settings.active_l5_model
    assert call["max_tokens"] == settings.context_summary_max_tokens
    assert "Decision: we ship Sluice on Friday." in call["user"]  # the oldest message is folded
    assert history[-1]["content"] not in call["user"]  # the floor is never summarised

    rows = extract_rows(await db.query("SELECT * FROM conversation_summary"))
    assert len(rows) == 1 and rows[0]["conversation"] == "conv:c1"
    assert isinstance(rows[0]["updated_at"], datetime)
    assert await rolling_summary.load_text("conv:c1") == l5.reply
    assert await rolling_summary.load_text("conv:c2") is None
    assert await rolling_summary.load_text("venue:dm:42") is None

    # Nothing new older than the floor: no model call.
    assert await rolling_summary.maybe_update(l5, _plan(history)) == "up_to_date"
    assert len(l5.calls) == 1
    # Two more messages: only they are folded, with the existing summary.
    longer = history + [{"role": "user", "content": "n1 " + "y" * 1600}, {"role": "assistant", "content": "n2"}]
    assert await rolling_summary.maybe_update(l5, _plan(longer)) == "updated"
    assert l5.reply in l5.calls[1]["user"] and history[0]["content"] not in l5.calls[1]["user"]

    # A guest's Discord channel has its own row.
    guest = _plan(history, key="venue:guild:1/channel:2")
    await rolling_summary.maybe_update(_FakeL5(reply="Guest talk."), guest)
    assert await rolling_summary.load_text("venue:guild:1/channel:2") == "Guest talk."
    assert await rolling_summary.load_text("conv:c1") == l5.reply


async def test_summary_not_updated_when_everything_fits_and_failures_are_swallowed(db, monkeypatch):
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    l5 = _FakeL5()
    short = _plan(_long_history(4), budget=200000)
    assert not short.overflow
    assert await rolling_summary.maybe_update(l5, short) == "not_needed"
    assert l5.calls == []
    assert await rolling_summary.maybe_update(_FakeL5(fail=True), _plan(_long_history())) == "failed"
    assert extract_rows(await db.query("SELECT * FROM conversation_summary")) == []


async def test_long_backlog_is_folded_oldest_first_over_several_turns(db, monkeypatch):
    monkeypatch.setattr(settings, "context_summary_input_max_tokens", 2000)
    history = _long_history()
    l5 = _FakeL5()
    assert await rolling_summary.maybe_update(l5, _plan(history)) == "updated"
    assert history[0]["content"] in l5.calls[0]["user"]
    assert history[10]["content"] not in l5.calls[0]["user"]  # later, on the next turns
    assert await rolling_summary.maybe_update(l5, _plan(history)) == "updated"
    assert history[0]["content"] not in l5.calls[1]["user"]


async def test_summary_too_long_is_clipped(db, monkeypatch):
    monkeypatch.setattr(settings, "context_summary_max_tokens", 50)
    await rolling_summary.maybe_update(_FakeL5(reply="word " * 500), _plan(_long_history()))
    text = await rolling_summary.load_text("conv:c1")
    assert text and len(text) <= 50 * settings.recall_chars_per_token + 4


# ----------------------------------------------------------------------------- pipeline


async def _drive(orch, history, conversation_id="c1", text="yes, do it"):
    orch.tool_executor.extract_tool_calls = MagicMock(return_value=[])
    events = []
    async for ev in orch._turn_pipeline(
        text, "u1", history, stream=False, context_limit=None, conversation_id=conversation_id,
        session_id=None, context_mode="deep_work", requester_role="owner",
    ):
        events.append(ev)
    return events


async def _settle() -> None:
    """Wait for the background post-response chain, then for the trace write."""
    pending = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
    if pending:
        await asyncio.wait(pending, timeout=10)
    if turn_trace._WRITES:
        await asyncio.gather(*list(turn_trace._WRITES))


def _real_chain(orch, l5) -> None:
    """The real post-response chain with every other step off; L5 is ``l5``."""
    orch._post_response_chain = MethodType(Orchestrator._post_response_chain, orch)
    orch.llm_layers.plain_call = l5.plain_call
    orch._log_interaction_experience = AsyncMock(return_value=None)


async def test_turn_updates_summary_after_reply_and_next_turn_inserts_it(
    turn_orchestrator, db, monkeypatch,
):
    for flag in ("layer_l4_enabled", "layer_l2_enabled", "outcome_signals_enabled",
                 "memory_v2_write_enabled", "recall_feedback_enabled"):
        monkeypatch.setattr(settings, flag, False)
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="done")
    l5 = _FakeL5()
    _real_chain(orch, l5)
    history = _long_history(60)

    # Turn 1: no summary yet; the reply is sent before L5 runs.
    events = await _drive(orch, history)
    assert events[-1].text == "done" and l5.calls == []
    ctx1 = orch.llm_layers.l3_synthesis.await_args.args[0]
    assert ctx1.history_summary is None and len(ctx1.conversation_history) < len(history)
    await _settle()
    assert len(l5.calls) == 1
    assert await rolling_summary.load_text("conv:c1") == l5.reply

    # The split is on the stored trace row, read back through the inspector API helper.
    rows = extract_rows(await db.query("SELECT * FROM turn_trace ORDER BY started_at"))
    turn = await turn_trace.get_turn(rows[-1]["turn_id"])
    split = turn["context_budget"]
    for key in ("continuity", "reach_back", "memory_share", "memory_budget", "history_budget",
                "history_floor_tokens", "history_tokens", "summary_tokens", "memory_tokens",
                "dedup_dropped"):
        assert key in split, key
    assert split["continuity"] >= 0.8  # "yes, do it"
    assert "post.rolling_summary" in [s["name"] for s in turn["spans"]]

    # Turn 2: the summary goes in, ahead of the verbatim history; the early decision survives.
    await _drive(orch, history)
    ctx2 = orch.llm_layers.l3_synthesis.await_args.args[0]
    assert ctx2.history_summary == l5.reply
    assert "Sluice on Friday" in ctx2.history_summary
    assert all("Decision:" not in m["content"] for m in ctx2.conversation_history)
    await _settle()

    # Another conversation never gets c1's summary.
    await _drive(orch, history, conversation_id="c2")
    ctx3 = orch.llm_layers.l3_synthesis.await_args.args[0]
    assert ctx3.history_summary is None
    await _settle()


async def test_flag_off_no_summary_rows_and_no_split_on_the_trace(turn_orchestrator, db, monkeypatch):
    for flag in ("layer_l4_enabled", "layer_l2_enabled", "outcome_signals_enabled",
                 "memory_v2_write_enabled", "recall_feedback_enabled"):
        monkeypatch.setattr(settings, flag, False)
    monkeypatch.setattr(settings, "context_budget_enabled", False)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    orch = turn_orchestrator
    orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
    orch.llm_layers.l3_synthesis = AsyncMock(return_value="done")
    l5 = _FakeL5()
    _real_chain(orch, l5)
    history = _long_history(60)
    await _drive(orch, history)
    await _settle()
    ctx = orch.llm_layers.l3_synthesis.await_args.args[0]
    assert ctx.conversation_history == history and ctx.history_summary is None
    assert l5.calls == []
    assert extract_rows(await db.query("SELECT * FROM conversation_summary")) == []
    rows = extract_rows(await db.query("SELECT * FROM turn_trace"))
    assert len(rows) == 1 and rows[0].get("context_budget") is None


async def test_summary_respects_the_l5_switch(db, monkeypatch):
    """The cockpit's L5 switch off means no summary call (supervisor review)."""
    monkeypatch.setattr(settings, "context_budget_enabled", True)
    monkeypatch.setattr(settings, "layer_l5_enabled", False)
    l5 = _FakeL5()
    assert await rolling_summary.maybe_update(l5, _plan(_long_history())) == "l5_disabled"
    assert l5.calls == []
