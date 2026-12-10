"""
FU-13: two OpenCode permissions tightened.

- Every Aura agent denies the `subagent` action, and no later rule in its list matches
  `subagent` (OpenCode: the last matching rule wins), with the browser on and off. The
  global rules deny it too, so OpenCode's built-in agents on Aura's server are denied.
- An approved permission is answered "once" (a rejected one "reject"); both bodies are valid
  against the v2.5.1 reply schema.
"""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

import httpx
import jsonschema
import pytest

from aura.config import settings
from aura.connections.opencode_agents import SUBAGENT_ACTION, agent_definitions, write_config
from aura.connections.opencode_client import OpenCodeClient

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "opencode" / "openapi-v2.5.1.json"
REPLY_PATH = "/api/session/{sessionID}/permission/{requestID}/reply"
AURA_AGENTS = {"aura-lead", "aura-build", "aura-explore", "aura-review"}


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def _validate(spec: dict, schema: dict, instance: object) -> None:
    jsonschema.Draft202012Validator({"components": spec["components"], **schema}).validate(instance)


def _effect(rules: list[dict[str, str]], action: str) -> str | None:
    """The effect of the last rule whose action pattern matches `action` (last match wins)."""
    effect = None
    for rule in rules:
        if fnmatch.fnmatchcase(action, rule["action"]):
            effect = rule["effect"]
    return effect


class TestSubagentDenied:
    @pytest.mark.parametrize("browser", [True, False])
    def test_generated_config_denies_subagent_for_every_agent(
        self, spec: dict, monkeypatch, tmp_path: Path, browser: bool
    ) -> None:
        monkeypatch.setattr(settings, "opencode_browser_enabled", browser)
        config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))

        assert AURA_AGENTS <= set(config["agents"])
        for agent_id, agent in config["agents"].items():
            assert _effect(agent["permissions"], SUBAGENT_ACTION) == "deny", agent_id
            assert {"action": "subagent", "resource": "*", "effect": "deny"} in agent["permissions"]
            _validate(spec, {"$ref": "#/components/schemas/Config.AgentEncoded"}, agent)

    @pytest.mark.parametrize("browser", [True, False])
    def test_builtin_agents_are_denied_by_the_global_rules(
        self, spec: dict, monkeypatch, tmp_path: Path, browser: bool
    ) -> None:
        """OpenCode's built-in agents (build, plan, ...) have no Aura rules: only the global
        `permissions` apply to them, and those deny `subagent`."""
        monkeypatch.setattr(settings, "opencode_browser_enabled", browser)
        config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))
        info = spec["components"]["schemas"]["Config.InfoEncoded"]["properties"]
        _validate(spec, info["permissions"], config["permissions"])

        assert _effect(config["permissions"], SUBAGENT_ACTION) == "deny"
        assert not {"build", "plan", "general"} & set(config["agents"])
        # An Aura agent sees global rules first, then its own; still denied.
        for agent_id, agent in config["agents"].items():
            assert _effect(config["permissions"] + agent["permissions"], SUBAGENT_ACTION) == "deny", agent_id

    def test_rule_is_not_shared_between_agents(self) -> None:
        defs = agent_definitions()
        rules = [next(r for r in a["permissions"] if r["action"] == SUBAGENT_ACTION) for a in defs.values()]
        assert len({id(r) for r in rules}) == len(rules)

    def test_other_actions_keep_their_effect(self) -> None:
        defs = agent_definitions()
        assert _effect(defs["aura-build"]["permissions"], "edit") == "allow"
        assert _effect(defs["aura-build"]["permissions"], "bash") == "ask"
        assert _effect(defs["aura-lead"]["permissions"], "edit") == "deny"
        assert _effect(defs["aura-explore"]["permissions"], "read") == "allow"


class TestPermissionReply:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("allow,decision", [(True, "once"), (False, "reject")])
    async def test_reply_decision(self, spec: dict, allow: bool, decision: str) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path == "/api/info":
                return httpx.Response(200, json={"version": "2.5.1"})
            return httpx.Response(204)

        client = OpenCodeClient("http://opencode.test", auth=httpx.BasicAuth("opencode", "pw"))
        client._client = httpx.AsyncClient(base_url="http://opencode.test", transport=httpx.MockTransport(handler))

        await client.answer_permission("ses_1", "per_1", allow)

        req = requests[-1]
        assert req.url.path == "/api/session/ses_1/permission/per_1/reply"
        body = json.loads(req.content)
        _validate(spec, spec["paths"][REPLY_PATH]["post"]["requestBody"]["content"]["application/json"]["schema"], body)
        assert body == {"decision": decision}
