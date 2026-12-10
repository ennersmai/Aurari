"""FU-11: skills and library cards as Striatum channels (pure parts).

The label table for skill and card channels, the channel names (prefixed, never a
tool name), the descriptors, and the shared-pool ranking: on mode ranks a learned
skill above an unscored tool, where today's merge (the skill's cosine score against
``skill_presence_unscored_tool_score``) puts the tool first.
"""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from aura.clock import Clock, FakeClock, set_clock
from aura.config import settings
from aura.engines.striatum import decide, learn
from aura.engines.striatum.features import TurnContext, descriptor_for_tool, featurize, hash_name
from aura.engines.striatum.learn import build_skill_labels, skill_channel
from aura.engines.striatum.model import StriatumModel
from aura.executor.tool_presence import PreconditionContext, SkillOffer, build_presence
from aura.executor.tool_registry import ToolHealth, ToolRecord
from aura.tiers import LEAN

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
WEATHER = "what is the weather in paris today"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    set_clock(FakeClock(T0))
    monkeypatch.setattr(settings, "striatum_sample", False)
    yield
    set_clock(Clock())


def _rec(name: str) -> ToolRecord:
    return ToolRecord(
        name=name, description=f"Does {name}.", input_schema={"type": "object", "properties": {}},
        transport="builtin", risk="read", one_line=f"{name.replace('_', ' ')} tool",
        health=ToolHealth(status="online"),
    )


def _offer(name: str, score: float = 0.1, body: str = "BODY", tools: tuple[str, ...] = ()) -> SkillOffer:
    return SkillOffer(name, f"when {name}", f"skill_doc:{name}", 1, score, body, ("travel",), tools)


def _x(message: str) -> dict[int, float]:
    return featurize(TurnContext(message=message, requester_role="owner", now=T0)).values


def _out(labels) -> dict[str, tuple[str, str, float, float]]:
    return {lb.channel: (lb.level, lb.outcome, lb.label, lb.lr_scale) for lb in labels}


# ---------------------------------------------------------------------------- names


def test_channel_names_are_prefixed_and_never_a_tool_name():
    assert skill_channel("web_search") == "skill:web_search" != "web_search"
    assert skill_channel("card: Sourdough baking") == "card:Sourdough baking"
    assert learn.is_skill_channel("skill:x") and learn.is_skill_channel("card:x")
    assert not learn.is_skill_channel("web_search")


def test_descriptor_uses_the_bare_name_and_a_kind_tag():
    d = learn.skill_descriptor("deploy-site", "when the owner deploys the site", ("web",))
    names = set(d.names.values())
    assert {"dn:deploy", "dn:site", "dt:web", "dt:kind:skill"} <= names
    assert "dn:skill" not in names
    assert hash_name("w:deploy") in d.innate
    c = learn.skill_descriptor("card: Sourdough baking", "starter and proofing", ("baking",))
    assert {"dn:sourdough", "dn:baking", "dt:kind:card"} <= set(c.names.values())
    assert "dn:card" not in set(c.names.values())


# ---------------------------------------------------------------------------- labels


def test_full_used_full_unused_and_stub_not_loaded():
    levels = {"skill:a": "full", "skill:b": "full", "skill:c": "full", "skill:d": "stub"}
    labels = build_skill_labels(
        levels, [("web_search", True)], requested=["a"], tools={"skill:b": ("web_search",)},
    )
    s = settings
    assert _out(labels) == {
        "skill:a": ("full", "success", s.striatum_label_success, 1.0),   # load_skill on a full skill
        "skill:b": ("full", "success", s.striatum_label_success, 1.0),   # one of its tools succeeded
        "skill:c": ("full", "unused", s.striatum_label_unused, 1.0),
    }
    assert "skill:d" not in _out(labels)  # stub not loaded: no evidence


def test_loaded_from_stub_or_absent_is_a_miss_at_the_miss_rate():
    levels = {"skill:a": "stub"}
    labels = build_skill_labels(levels, [("load_skill", True)], loaded=["a", "card: Bread"])
    s = settings
    assert _out(labels) == {
        "skill:a": ("stub", "miss", s.striatum_label_miss, s.striatum_miss_lr_scale),
        "card:Bread": ("absent", "miss", s.striatum_label_miss, s.striatum_miss_lr_scale),
    }
    assert all(lb.via == "load_skill" for lb in labels)


def test_a_failed_call_makes_used_and_loaded_skills_failed():
    labels = build_skill_labels(
        {"skill:a": "full", "skill:b": "stub", "skill:c": "full"},
        [("web_search", False)], loaded=["b"], requested=["a"],
    )
    out = _out(labels)
    assert out["skill:a"][1] == out["skill:b"][1] == "failed"
    assert out["skill:a"][2] == settings.striatum_label_failed
    assert out["skill:c"][1] == "unused"  # not used either way


def test_a_skill_named_like_a_tool_stays_a_separate_channel():
    tool = learn.build_labels({"web_search": "full"}, [("web_search", True)])
    skill = build_skill_labels({"skill:web_search": "full"}, [("web_search", True)],
                               tools={"skill:web_search": ("web_search",)})
    assert [lb.channel for lb in tool] == ["web_search"]
    assert [lb.channel for lb in skill] == ["skill:web_search"]


# ---------------------------------------------------------------------------- ranking


def test_on_mode_ranks_a_learned_skill_above_an_unscored_tool(monkeypatch):
    """The skill's own score (0.1) is below the unscored tool constant (0.7): today the
    tool takes the only full slot. Striatum scores both: the learned skill wins it."""
    monkeypatch.setattr(settings, "striatum_value_tokens", 100000.0)  # every tool wishes full
    pool = [_rec("web_search")]
    offer = _offer("weather-brief")
    prof = LEAN.model_copy(update={"full_tools_max": 1, "stub_tools_max": 5})
    ctx = PreconditionContext(user_input=WEATHER)

    # Today's merge (select_tools gave no score for web_search: the unscored constant).
    assert offer.score < settings.skill_presence_unscored_tool_score
    today, _ = build_presence(pool, pool, prof, ctx, skills=[offer], tool_scores={})
    assert today.full_names() == ["web_search"] and today.skill_names()["stub"] == ["weather-brief"]

    model = StriatumModel(seed=1)
    model.ensure_channel("web_search", descriptor_for_tool(pool[0]), T0)  # unscored: no update
    model.ensure_channel("skill:weather-brief", learn.offer_descriptor(offer), T0)
    x = _x(WEATHER)
    model.update_batch([("skill:weather-brief", x, 1.0, 1.0)] * 30, now=T0)
    assert model.channels["web_search"].n_updates == 0

    decision = decide.decide(model, x, pool, now=T0)
    skills, tool_scores = decide.score_skills(model, x, [offer], decision, now=T0)
    p_skill, p_tool = skills[0].score, tool_scores["web_search"]
    assert p_skill > p_tool and p_skill > settings.skill_presence_unscored_tool_score
    assert "skill:weather-brief" in decision.scores and "weather-brief" not in decision.levels
    assert offer.score == 0.1  # the turn's offer itself is not changed

    on, _ = decide.presence_for(decision, pool, prof, ctx, skills=skills, tool_scores=tool_scores)
    assert on.skill_names()["full"] == ["weather-brief"]
    assert on.stub_names() == ["web_search"]


def test_score_skills_creates_channels_with_innate_wiring_for_new_offers():
    model = StriatumModel(seed=1)
    decision = decide.decide(model, _x(WEATHER), [], now=T0)
    skills, tool_scores = decide.score_skills(
        model, _x(WEATHER), [_offer("weather-brief"), _offer("card: Knitting")], decision, now=T0,
    )
    assert model.has_channel("skill:weather-brief") and model.has_channel("card:Knitting")
    # Innate wiring: the skill whose words match the message scores higher.
    assert [o.name for o in skills] == ["weather-brief", "card: Knitting"]
    assert tool_scores == {}


def test_without_skills_decide_and_presence_are_unchanged():
    """Ablation: no skill offers, no skill channel; presence_for as before."""
    pool = [_rec("web_search"), _rec("read_file")]
    model = StriatumModel(seed=1)
    decision = decide.decide(model, _x(WEATHER), pool, now=T0)
    before = dict(decision.scores)
    a, _ = decide.presence_for(decision, pool, LEAN, PreconditionContext(user_input=WEATHER))
    b, _ = build_presence(decide.ranked_records(decision, pool), pool, LEAN,
                          PreconditionContext(user_input=WEATHER), stub_only=decision.stub_only)
    assert (a.full_names(), a.stub_names(), a.skills_full) == (b.full_names(), b.stub_names(), None)
    assert decision.scores == before
    assert not any(learn.is_skill_channel(n) for n in model.channels)
