"""FU-05: built-in skill seeding on the real schema (embedded SurrealDB)."""

from __future__ import annotations

import pytest

from aura.config import settings
from aura.engines.goal import crystallize
from aura.engines.learning import builtin_skills
from aura.engines.learning.skill_store import SkillStore
from aura.tools import council
from tests.scenarios.runner import EmbeddedSurrealDB

NAMES = ("council", "diverge", "crystallize")


@pytest.fixture
async def db():
    d = EmbeddedSurrealDB()
    await d.connect()
    yield d
    await d.close()


def _flags(monkeypatch, on: bool):
    for f in ("council_enabled", "diverge_enabled", "goals_v3_enabled"):
        monkeypatch.setattr(settings, f, on)


async def test_flags_on_seeds_all_once(db, monkeypatch):
    _flags(monkeypatch, True)
    store = SkillStore(db)
    assert await builtin_skills.seed_all(store) == list(NAMES)
    await builtin_skills.seed_all(store)
    for n in NAMES:
        doc = await store.get_doc(n)
        assert doc is not None and doc.state == "trusted"
        assert len(await store.list_versions(doc.id)) == 1


async def test_flags_off_seeds_nothing(db, monkeypatch):
    _flags(monkeypatch, False)
    store = SkillStore(db)
    assert await builtin_skills.seed_all(store) == []
    for n in NAMES:
        assert await store.get_doc(n) is None


async def test_error_in_one_does_not_stop_others(db, monkeypatch):
    _flags(monkeypatch, True)

    async def boom(store):
        raise RuntimeError("boom")

    monkeypatch.setattr(council, "seed_council_skill", boom)
    store = SkillStore(db)
    assert await builtin_skills.seed_all(store) == ["diverge", "crystallize"]
    assert await store.get_doc("council") is None
    assert await store.get_doc("diverge") is not None
    assert await store.get_doc("crystallize") is not None
