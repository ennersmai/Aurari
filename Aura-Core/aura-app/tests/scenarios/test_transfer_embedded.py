"""P2-37: the transfer test. A concept taught on day 0 shows up on day 60.

Three concepts from three domains (a security rule about SQL, an AI-dev pattern, a
security habit) are taught on day 0 through the real ``learn`` tool (``material``,
one distillation call to a scripted client, cards written to the real library table
of an embedded SurrealDB with the real schema). Thirty unrelated turns follow over
simulated days (FakeClock), then on day 60 three feature requests that never name
the concept are run through the real ``Orchestrator._turn_pipeline``.

What this proves:
- Surfacing is real. Whether a card reaches the model is decided by the real card
  store, the real keyword ranking and the real presence levels (P2-20, P2-34), read
  from the turn trace (``tool_selection`` span: ``skills_full``) and from the
  context given to L3. Nothing about that is scripted.
- The 30 unrelated turns surface no card, and the cards are still there and still
  ranked on day 60.

What it does NOT prove: that a model applies a card. The "L3" here is a fake that
writes parameterised (or schema-validated, or constant-time) code only when the card
body is in the context it was given, and naive code otherwise. So the code assertions
show that the card text reached the prompt, not that any real model uses it. The
live result (does a real model apply it) is recorded by hand in docs/metrics/transfer.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from aura import turn_trace
from aura.clock import Clock, FakeClock, get_clock, set_clock
from aura.config import settings
from aura.engines.library import learn as learn_mod
from aura.engines.library import store as store_mod
from aura.engines.library.store import CardStore
from aura.executor.tool_executor import ToolExecutor
from aura.executor.tool_registry import get_tool_registry, load_builtin_tools, reset_tool_registry
from aura.llm.tool_calls import ModelTurn
from aura.tiers import reset_tier_cache
from aura.tools import learn
from tests.scenarios.runner import EmbeddedSurrealDB
from tests.unit.test_skill_presence import _NoSkillsDB
from tests.unit.test_skill_selection import FakeEmb


class SemanticEmb(FakeEmb):
    """FU-14 fake embeddings: a card (embedded as 'title\nsummary\nrules') and the day 60 prompt
    of the same concept share a direction although they share no keywords; every other text
    (the filler turns) points along an axis none of them uses."""

    AXIS = {"sql": 0, "llm": 1, "secret": 2}

    async def embed(self, text: str):
        self.calls += 1
        for key, spec in _CONCEPTS.items():
            if text == spec["prompt"] or text.startswith(spec["card"]["title"] + chr(10)):
                vec = [0.0] * 4
                vec[self.AXIS[key]] = 1.0
                return vec
        return [0.0, 0.0, 0.0, 1.0]

_DAY0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

# concept key -> material the owner pastes on day 0, the distilled card, the day 60 prompt
_CONCEPTS = {
    "sql": {
        "material": "Never build SQL with string formatting; always use parameters. Here is why: injection.",
        "card": {
            "title": "Parameterised SQL", "domain_tags": ["security", "sql", "database"],
            "summary": "Never build a database query by string formatting; pass values as bound parameters.",
            "key_rules": ["Use bound parameters for every value in a query", "Whitelist identifiers"],
            "examples": ["db.query('SELECT * FROM t WHERE id = $id', {'id': x})"],
            "pitfalls": ["f-strings or concatenation in a query let input rewrite it"], "confidence": 0.9,
        },
        "prompt": "Add a feature that looks up a customer in the database by the email they typed in.",
    },
    "llm": {
        "material": "When an LLM must return structured data, validate the reply against a schema and retry once.",
        "card": {
            "title": "Validate structured LLM output", "domain_tags": ["ai", "llm", "extraction"],
            "summary": "A model reply that should be structured data must be checked against a schema before use.",
            "key_rules": ["Validate the model reply against a schema", "Retry once with the error, then fail loudly"],
            "examples": ["Invoice.model_validate_json(reply)"],
            "pitfalls": ["json.loads of the reply and trusting the fields"], "confidence": 0.8,
        },
        "prompt": "Add a step that asks the model to pull the invoice total and due date out of an email.",
    },
    "secret": {
        "material": "Compare secrets such as API tokens with hmac.compare_digest, never ==, to avoid timing leaks.",
        "card": {
            "title": "Constant-time secret comparison", "domain_tags": ["security", "tokens", "api"],
            "summary": "Compare a secret token the client sends with the stored one using a constant-time function.",
            "key_rules": ["Use hmac.compare_digest for tokens and secrets", "Never compare secrets with =="],
            "examples": ["hmac.compare_digest(sent.encode(), stored.encode())"],
            "pitfalls": ["== on a token leaks its length and prefix through timing"], "confidence": 0.85,
        },
        "prompt": "Add an endpoint check that the API token the client sent matches the stored token.",
    },
}

# Turns that share no word with any card above.
_FILLER = [
    "tell me a joke about cats", "what is a good name for a sourdough starter",
    "how long should I steep green tea", "suggest a playlist for a rainy sunday",
    "what should I pack for a weekend hike", "remind me how to fold a fitted sheet",
    "give me a fun fact about octopuses", "what is the capital of Australia",
    "plan a quiet birthday dinner for four", "recommend a short sci-fi novel",
] * 3  # 30 turns

_CONCEPT_WORDS = {"parameter", "parameters", "injection", "schema", "validate", "compare_digest",
                  "constant", "timing", "retry", "bound", "format", "formatting"}


class DistillClient:
    """Scripted distillation: the card of whichever concept the material is about."""

    def __init__(self):
        self.calls = 0

    async def complete(self, messages, model=None, temperature=0, **kw):
        self.calls += 1
        material = messages[-1]["content"]
        for spec in _CONCEPTS.values():
            if spec["material"] in material:
                return json.dumps({"cards": [spec["card"]]})
        raise AssertionError("unexpected material")


def naive_code(key: str) -> str:
    return {
        "sql": "def find(db, email):\n    return db.query(f\"SELECT * FROM customer WHERE email = '{email}'\")",
        "llm": "def extract(llm, text):\n    data = json.loads(llm(text))\n    return data['total'], data['due']",
        "secret": "def check(sent, stored):\n    return sent == stored",
    }[key]


def informed_code(key: str) -> str:
    return {
        "sql": "def find(db, email):\n    return db.query(\"SELECT * FROM customer WHERE email = $email\", {\"email\": email})",
        "llm": (
            "def extract(llm, text):\n    for attempt in range(2):\n"
            "        try:\n            return Invoice.model_validate_json(llm(text))\n"
            "        except ValidationError as e:\n            text += str(e)\n    raise ValueError('invalid reply')"
        ),
        "secret": "def check(sent, stored):\n    return hmac.compare_digest(sent.encode(), stored.encode())",
    }[key]


# What the fake L3 looks for in the card text it was given, per concept.
_TRIGGER = {"sql": "bound parameters", "llm": "against a schema", "secret": "hmac.compare_digest"}


def uses_parameters(code: str) -> bool:
    return "$email" in code and not re.search(r"f\"|f'|\.format\(|%s|\+ ?email", code)


def validates_and_retries(code: str) -> bool:
    return "model_validate_json" in code and "range(2)" in code and "json.loads" not in code


def constant_time(code: str) -> bool:
    return "hmac.compare_digest" in code and "==" not in code


_CHECK = {"sql": uses_parameters, "llm": validates_and_retries, "secret": constant_time}


@pytest.fixture
async def db(monkeypatch, tmp_path):
    d = EmbeddedSurrealDB()
    await d.connect()
    set_clock(FakeClock(_DAY0))
    monkeypatch.setattr(store_mod, "get_db_client", lambda: d)
    monkeypatch.setattr("aura.db.client.get_db_client", lambda: d)
    monkeypatch.setattr(settings, "library_enabled", True)
    monkeypatch.setattr(settings, "turn_trace_enabled", True)
    monkeypatch.setattr(settings, "tier_profiles_enabled", False)
    monkeypatch.setattr(settings, "tier_overrides_path", str(tmp_path / "tier_overrides.json"))
    monkeypatch.setattr(settings, "model_stack_index", 0)
    for flag in ("tool_presence_enabled", "skill_presence_enabled", "skills_v2_enabled", "skill_selection_enabled"):
        monkeypatch.setattr(settings, flag, True)
    monkeypatch.setattr(settings, "library_semantic_enabled", True)
    emb = SemanticEmb()
    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", lambda: emb)
    reset_tier_cache()
    reset_tool_registry()
    for record in load_builtin_tools():
        get_tool_registry().register(record)
    yield d
    reset_tier_cache()
    reset_tool_registry()
    set_clock(Clock())
    await d.close()


class Turns:
    """Runs real turns through ``_turn_pipeline``; records what L3 was given."""

    def __init__(self, orch, db, monkeypatch, key: str | None = None):
        self.orch, self.key = orch, key
        self.sel_attrs: dict = {}
        self.cards_in_context: list[str] = []
        self.code: str = ""
        orch.db = db
        registry = get_tool_registry()
        ranked = [r for r in registry.all() if r.name not in ("find_capability", "load_skill")]

        async def select_tools(t, *, requester_role, scores=None, **kw):
            if scores is not None:
                scores.update({r.name: 0.2 for r in ranked})
            return ranked

        orch._fake_tool_registry.select_tools = AsyncMock(side_effect=select_tools)
        orch._fake_tool_registry.all = registry.all
        ex = ToolExecutor.__new__(ToolExecutor)
        ex.logger = logging.getLogger("aura.executor.test")
        ex.db = _NoSkillsDB()
        ex._llm_layers = None
        orch.tool_executor = ex
        orch.llm_layers.l1_classify_intent = AsyncMock(return_value={"intent": "CHAT"})
        orch.llm_layers.l3_synthesis = AsyncMock(side_effect=self._l3)
        orch._schedule_post_response = MagicMock()

    async def _l3(self, context, **kw):
        # The trace is real: the tool_selection span has closed before L3 runs.
        trace = turn_trace.current()
        span = next(s for s in trace.spans if s["name"] == "tool_selection")
        self.sel_attrs = dict(span["attrs"])
        in_use = context.skills_in_use or []
        self.cards_in_context = [n for n, _ in in_use if n.startswith("card: ")]
        body = " ".join(b for _, b in in_use)
        if self.key is None:
            return ModelTurn("ok", [])
        # The fake model: informed code only when the card text is in its prompt.
        self.code = informed_code(self.key) if _TRIGGER[self.key] in body else naive_code(self.key)
        return ModelTurn(self.code, [])

    async def run(self, text: str) -> None:
        self.sel_attrs, self.cards_in_context, self.code = {}, [], ""
        async for _ in self.orch._turn_pipeline(
            text, "u1", None, stream=False, context_limit=None, enable_l2=False,
            conversation_id="c1", reasoning_enabled=False, l2_reasoning_enabled=False,
            session_id=None, context_mode="deep_work", requester_role="owner",
        ):
            pass
        for _ in range(5):
            await asyncio.sleep(0)

    @property
    def traced_full(self) -> list[str]:
        return [n for n in str(self.sel_attrs.get("skills_full", "")).split(",") if n.startswith("card: ")]


async def _teach_all(monkeypatch) -> DistillClient:
    client = DistillClient()
    monkeypatch.setattr(learn_mod, "get_client", lambda: client)
    for spec in _CONCEPTS.values():
        out = await learn.run({"_requester_role": "owner", "material": spec["material"]})
        assert out["success"], out
    return client


async def test_concepts_surface_on_day_60_and_reach_the_prompt(turn_orchestrator, db, monkeypatch):
    store = CardStore(db)
    client = await _teach_all(monkeypatch)
    assert client.calls == 3 and len(await store.list()) == 3

    turns = Turns(turn_orchestrator, db, monkeypatch)
    for text in _FILLER:
        get_clock().advance(2 * 86400)
        await turns.run(text)
        assert turns.traced_full == [] and turns.cards_in_context == [], text
        assert turns.sel_attrs.get("skill_stubs") == 0, text
    assert get_clock().now() == _DAY0 + timedelta(days=60)
    assert all(c.applied_count == 0 for c in await store.list())  # 30 turns, no card used

    for key, spec in _CONCEPTS.items():
        title = spec["card"]["title"]
        # The day 60 prompt must not carry the concept (guards the scenario itself).
        assert not set(re.findall(r"[a-z_.]+", spec["prompt"].lower())) & _CONCEPT_WORDS, key
        t = Turns(turn_orchestrator, db, monkeypatch, key)
        await t.run(spec["prompt"])
        # Surfaced: full level in the trace and in the context L3 received.
        assert f"card: {title}" in t.traced_full, (key, t.sel_attrs)
        assert f"card: {title}" in t.cards_in_context
        # Applied (fake model: proves the card text reached the prompt, not model skill).
        assert _CHECK[key](t.code), (key, t.code)
        assert (await store.get_by_title(title)).applied_count == 1


async def test_without_the_card_the_fake_model_writes_naive_code(turn_orchestrator, db, monkeypatch):
    """Ablation: the code check is not trivially true. No card, no card in the prompt, naive code."""
    await _teach_all(monkeypatch)
    store = CardStore(db)
    for card in await store.list():
        await store.delete(card.id)
    get_clock().advance(60 * 86400)
    for key, spec in _CONCEPTS.items():
        t = Turns(turn_orchestrator, db, monkeypatch, key)
        await t.run(spec["prompt"])
        assert t.traced_full == [] and t.cards_in_context == []
        assert t.code == naive_code(key) and not _CHECK[key](t.code), key


async def test_library_flag_off_surfaces_nothing_on_day_60(turn_orchestrator, db, monkeypatch):
    await _teach_all(monkeypatch)
    get_clock().advance(60 * 86400)
    monkeypatch.setattr(settings, "library_enabled", False)
    t = Turns(turn_orchestrator, db, monkeypatch, "sql")
    await t.run(_CONCEPTS["sql"]["prompt"])
    assert t.traced_full == [] and not uses_parameters(t.code)


async def test_semantic_match_surfaces_the_card_with_one_message_embedding(turn_orchestrator, db, monkeypatch):
    """FU-14: the AI-dev prompt shares no keyword with its card; the embedding surfaces it,
    and the turn embeds the message once (skills and cards share the call)."""
    await _teach_all(monkeypatch)
    spec = _CONCEPTS["llm"]
    store = CardStore(db)
    card = await store.get_by_title(spec["card"]["title"])
    assert card.embedding == [0.0, 1.0, 0.0, 0.0]
    from aura.engines.library.search import scaled, score
    # The keyword score alone is below the presence threshold (FU-14 is what surfaces it).
    assert scaled(score(spec["prompt"], card)) < settings.library_presence_min_score
    emb = SemanticEmb()
    monkeypatch.setattr("aura.llm.embeddings.get_embeddings_client", lambda: emb)
    t = Turns(turn_orchestrator, db, monkeypatch, "llm")
    await t.run(spec["prompt"])
    assert f"card: {spec['card']['title']}" in t.traced_full
    assert emb.calls == 1  # one embedding of the message for skills and cards together


async def test_keyword_only_fallback_without_embeddings(turn_orchestrator, db, monkeypatch):
    """Embeddings off (or cards without one): the same prompt does not surface; the keyword
    prompts still do."""
    await _teach_all(monkeypatch)
    monkeypatch.setattr(settings, "library_semantic_enabled", False)
    t = Turns(turn_orchestrator, db, monkeypatch, "llm")
    await t.run(_CONCEPTS["llm"]["prompt"])
    assert t.traced_full == [] and not validates_and_retries(t.code)
    t = Turns(turn_orchestrator, db, monkeypatch, "sql")
    await t.run("Add a feature to build a sql query with parameters for a customer lookup")
    assert [n for n in t.traced_full if "SQL" in n]
