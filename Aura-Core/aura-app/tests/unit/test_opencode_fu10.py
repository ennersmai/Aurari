"""
FU-10: OpenCode pin v2.5.1 and the browser for aura-build.

- Every request the client sends is validated against the request schema of the saved
  v2.5.1 spec (docs/opencode/openapi-v2.5.1.json), and every response fixture the client
  parses is first validated against the spec's response schema. No network: httpx
  MockTransport only.
- The version check accepts the pin and refuses other majors and older versions.
- The generated config has the Playwright MCP entry, "ask" only for aura-build, deny for
  every other agent, the desktop browser denied, automations off, and it is written only
  under Aura's config dir (never ~/.config/opencode/).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest

from aura.config import settings
from aura.connections import opencode_agents
from aura.connections.opencode_agents import (
    BROWSER_MCP_ACTION,
    BROWSER_MCP_SERVER,
    agent_definitions,
    write_config,
)
from aura.connections.opencode_client import OPENCODE_CLIENT_ENDPOINTS, OpenCodeClient
from aura.connections.opencode_process import OpenCodeProcess
from aura.executor.policy import decide, risk_for_action

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "opencode" / "openapi-v2.5.1.json"


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def _validate(spec: dict, schema: dict, instance: Any) -> None:
    """Validate instance against a schema that may $ref into the spec's components."""
    root = {"components": spec["components"], **schema}
    jsonschema.Draft202012Validator(root).validate(instance)


def _component(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def _request_schema(spec: dict, method: str, path: str) -> dict:
    return spec["paths"][path][method.lower()]["requestBody"]["content"]["application/json"]["schema"]


def _response_schema(spec: dict, method: str, path: str) -> dict:
    return spec["paths"][path][method.lower()]["responses"]["200"]["content"]["application/json"]["schema"]


def _query_params(spec: dict, method: str, path: str) -> set[str]:
    params = spec["paths"][path][method.lower()].get("parameters", [])
    return {p["name"] for p in params if p.get("in") == "query"}


class _SpecServer(httpx.AsyncBaseTransport):
    """Fake OpenCode server: replies with spec-valid bodies and records requests."""

    def __init__(self, spec: dict, replies: dict[tuple[str, str], Any]) -> None:
        self.spec = spec
        self.replies = replies
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key not in self.replies:
            return httpx.Response(404, json={"_tag": "NotFound", "message": key[1]})
        return httpx.Response(200, json=self.replies[key])


def _client(transport: _SpecServer) -> OpenCodeClient:
    client = OpenCodeClient("http://opencode.test", auth=httpx.BasicAuth("opencode", "pw"))
    client._client = httpx.AsyncClient(
        base_url="http://opencode.test", auth=httpx.BasicAuth("opencode", "pw"), transport=transport
    )
    return client


def _session_reply(spec: dict) -> dict:
    """A minimal Session.Info reply with the schema's required fields."""
    return {
        "data": {
            "id": "ses_1",
            "projectID": "prj_1",
            "cost": 0,
            "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            "time": {"created": 1, "updated": 1},
            "location": {"directory": "/w"},
        }
    }


# ---------------------------------------------------------------------------
# Client request and response shapes against the v2.5.1 spec
# ---------------------------------------------------------------------------


class TestClientShapes:
    def test_every_endpoint_is_in_the_new_spec(self, spec: dict) -> None:
        for method, path in OPENCODE_CLIENT_ENDPOINTS:
            assert method.lower() in spec["paths"].get(path, {}), f"{method} {path} not in v2.5.1 spec"

    @pytest.mark.asyncio
    async def test_create_root_and_child_session_bodies(self, spec: dict, tmp_path: Path) -> None:
        reply = _session_reply(spec)
        _validate(spec, _response_schema(spec, "POST", "/api/session"), reply)
        server = _SpecServer(spec, {("POST", "/api/session"): reply, ("GET", "/api/info"): {"version": "2.5.1"}})
        client = _client(server)

        sid = await client.create_session(tmp_path, "aura-lead", "lead")
        child = await client.create_session(None, "aura-explore", "child", parent_id="ses_1")

        assert sid == child == "ses_1"
        bodies = [json.loads(r.content) for r in server.requests if r.url.path == "/api/session"]
        schema = _request_schema(spec, "POST", "/api/session")
        for body in bodies:
            _validate(spec, schema, body)
        assert bodies[0]["location"] == {"directory": str(tmp_path.absolute())}
        # The spec ignores location for a child, so the client does not send one.
        assert bodies[1] == {"agent": "aura-explore", "title": "child", "parentID": "ses_1"}

    @pytest.mark.asyncio
    async def test_prompt_body(self, spec: dict) -> None:
        server = _SpecServer(
            spec, {("POST", "/api/session/ses_1/prompt"): {}, ("GET", "/api/info"): {"version": "2.5.1"}}
        )
        await _client(server).send("ses_1", "do the thing")
        body = json.loads(server.requests[-1].content)
        _validate(spec, _request_schema(spec, "POST", "/api/session/{sessionID}/prompt"), body)
        assert body == {"text": "do the thing"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("allow,decision", [(True, "once"), (False, "reject")])
    async def test_permission_reply_body(self, spec: dict, allow: bool, decision: str) -> None:
        path = "/api/session/ses_1/permission/per_1/reply"
        server = _SpecServer(spec, {("POST", path): {}, ("GET", "/api/info"): {"version": "2.5.1"}})
        await _client(server).answer_permission("ses_1", "per_1", allow)
        body = json.loads(server.requests[-1].content)
        _validate(spec, _request_schema(spec, "POST", "/api/session/{sessionID}/permission/{requestID}/reply"), body)
        assert body == {"decision": decision}

    @pytest.mark.asyncio
    async def test_pending_permissions_parses_permission_requests(self, spec: dict) -> None:
        reply = {
            "data": [
                {
                    "id": "per_1",
                    "sessionID": "ses_2",
                    "action": "playwright_browser_navigate",
                    "resources": ["*"],
                    "message": "open a page",
                }
            ]
        }
        _validate(spec, _response_schema(spec, "GET", "/api/session/{sessionID}/permission"), reply)
        server = _SpecServer(
            spec, {("GET", "/api/session/ses_2/permission"): reply, ("GET", "/api/info"): {"version": "2.5.1"}}
        )
        perms = await _client(server).pending_permissions("ses_2")
        assert [(p.id, p.session_id, p.action, p.resources, p.message) for p in perms] == [
            ("per_1", "ses_2", "playwright_browser_navigate", ["*"], "open a page")
        ]

    @pytest.mark.asyncio
    async def test_result_and_last_text_parse_diff_and_assistant_parts(self, spec: dict) -> None:
        diff = {
            "data": [
                {"file": "a.py", "patch": "+x\n", "additions": 3, "deletions": 1, "status": "modified"},
                {"file": "b.py", "patch": "+y\n", "additions": 2, "deletions": 0, "status": "added"},
            ]
        }
        messages = {
            "data": [
                {
                    "id": "msg_1",
                    "type": "assistant",
                    "time": {"created": 1},
                    "agent": "aura-review",
                    "model": {"id": "coder", "providerID": "sluice"},
                    "content": [
                        {"type": "reasoning", "text": "hidden"},
                        {"type": "text", "text": "Tests pass."},
                        {"type": "text", "text": "VERDICT: PASS"},
                    ],
                }
            ],
            "cursor": {"previous": None, "next": None},
        }
        _validate(spec, _response_schema(spec, "GET", "/api/session/{sessionID}/diff"), diff)
        _validate(spec, _response_schema(spec, "GET", "/api/session/{sessionID}/message"), messages)
        server = _SpecServer(
            spec,
            {
                ("GET", "/api/session/ses_1/diff"): diff,
                ("GET", "/api/session/ses_1/message"): messages,
                ("GET", "/api/info"): {"version": "2.5.1"},
            },
        )
        client = _client(server)

        result = await client.result("ses_1")
        text = await client.last_text("ses_1")

        assert result.files_changed == ["a.py", "b.py"]
        assert (result.additions, result.deletions) == (5, 1)
        assert text == "Tests pass.\nVERDICT: PASS"
        assert result.summary == text
        msg_req = [r for r in server.requests if r.url.path.endswith("/message")][-1]
        assert set(msg_req.url.params.keys()) <= _query_params(spec, "GET", "/api/session/{sessionID}/message")

    @pytest.mark.asyncio
    async def test_session_active_and_interrupt(self, spec: dict) -> None:
        active = {"data": {"ses_1": {"type": "running"}}}
        _validate(spec, _response_schema(spec, "GET", "/api/session/active"), active)
        interrupted = {"interrupted": True}
        _validate(spec, _response_schema(spec, "POST", "/api/session/{sessionID}/interrupt"), interrupted)
        server = _SpecServer(
            spec,
            {
                ("GET", "/api/session/active"): active,
                ("POST", "/api/session/ses_1/interrupt"): interrupted,
                ("GET", "/api/info"): {"version": "2.5.1"},
            },
        )
        client = _client(server)
        assert await client.session_running("ses_1") is True
        assert await client.session_running("ses_9") is False
        await client.abort("ses_1")
        assert server.requests[-1].url.path == "/api/session/ses_1/interrupt"

    @pytest.mark.asyncio
    async def test_event_stream_uses_only_spec_query_params(self, spec: dict) -> None:
        event = {
            "id": "evt_1",
            "created": 1,
            "type": "permission.asked",
            "data": {"id": "per_1", "sessionID": "ses_1", "action": "playwright_browser_click", "resources": ["*"]},
        }
        _validate(spec, _component("permission.asked"), event)
        payload = f"event: message\ndata: {json.dumps(json.dumps(event))}\n\n".encode()

        class _Stream(httpx.AsyncBaseTransport):
            def __init__(self) -> None:
                self.requests: list[httpx.Request] = []

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                self.requests.append(request)
                if request.url.path == "/api/info":
                    return httpx.Response(200, json={"version": "2.5.1"})
                return httpx.Response(200, content=payload)

        transport = _Stream()
        client = OpenCodeClient("http://opencode.test", auth=httpx.BasicAuth("opencode", "pw"))
        client._client = httpx.AsyncClient(base_url="http://opencode.test", transport=transport)
        got = [e async for e in client.events("ses_1")]

        assert [(e.kind, e.data["action"]) for e in got] == [("permission", "playwright_browser_click")]
        req = [r for r in transport.requests if r.url.path == "/api/event"][-1]
        assert set(req.url.params.keys()) <= _query_params(spec, "GET", "/api/event")


# ---------------------------------------------------------------------------
# Version check
# ---------------------------------------------------------------------------


class TestVersionCheck:
    def test_default_pin_is_2_5_1_and_has_its_spec(self) -> None:
        pin = type(settings).model_fields["opencode_version_pin"].default
        assert pin == "2.5.1"
        assert (SPEC_PATH.parent / f"openapi-v{pin}.json").is_file()

    @pytest.mark.parametrize("actual", ["2.5.1", "v2.5.1", "2.5.2", "2.6.0"])
    def test_accepts_pin_and_newer_same_major(self, actual: str) -> None:
        assert OpenCodeProcess.version_problem("2.5.1", actual) is None

    @pytest.mark.parametrize("actual", ["1.19.6", "3.0.0", "2.3.2", "2.4.6", "2.5.0"])
    def test_refuses_other_major_and_older(self, actual: str) -> None:
        problem = OpenCodeProcess.version_problem("2.5.1", actual)
        assert problem and actual in problem


# ---------------------------------------------------------------------------
# Generated config: browser only for aura-build, never the user config path
# ---------------------------------------------------------------------------


def _rules(agent: dict, action: str) -> list[str]:
    return [r["effect"] for r in agent["permissions"] if r["action"] == action]


class TestGeneratedConfig:
    @pytest.fixture(autouse=True)
    def _browser_on(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "opencode_browser_enabled", True)
        monkeypatch.setattr(
            settings, "opencode_browser_command", ["npx", "-y", "@playwright/mcp@0.0.86", "--headless", "--isolated"]
        )

    def test_browser_entry_and_rules(self, spec: dict, tmp_path: Path) -> None:
        config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))

        server = config["mcp"]["servers"][BROWSER_MCP_SERVER]
        assert server["type"] == "local"
        assert server["command"][:3] == ["npx", "-y", "@playwright/mcp@0.0.86"]
        assert "--headless" in server["command"] and "--isolated" in server["command"]
        assert config["automations"] is False
        assert {"action": BROWSER_MCP_ACTION, "resource": "*", "effect": "deny"} in config["permissions"]
        assert {"action": "browser", "resource": "*", "effect": "deny"} in config["permissions"]

        for agent_id, agent in config["agents"].items():
            # Last matching rule wins: the agent's last Playwright rule decides.
            expected = "ask" if agent_id == "aura-build" else "deny"
            assert _rules(agent, BROWSER_MCP_ACTION)[-1] == expected, agent_id
            assert _rules(agent, "browser")[-1] == "deny", agent_id
            assert agent["permissions"][-1]["action"] == BROWSER_MCP_ACTION

        # V2 parts of the config are valid against the v2.5.1 Config schema.
        info = spec["components"]["schemas"]["Config.InfoEncoded"]["properties"]
        _validate(spec, info["mcp"], config["mcp"])
        _validate(spec, info["permissions"], config["permissions"])
        _validate(spec, info["automations"], config["automations"])
        for agent in config["agents"].values():
            _validate(spec, _component("Config.AgentEncoded"), agent)

    def test_existing_permissions_unchanged_apart_from_browser(self) -> None:
        defs = agent_definitions()
        for agent_id, agent in defs.items():
            others = [
                r for r in agent["permissions"] if r["action"] not in (BROWSER_MCP_ACTION, "browser", "subagent")
            ]
            effects = {r["action"]: r["effect"] for r in others}
            if agent_id == "aura-build":
                assert effects["edit"] == "allow" and effects["shell"] == "ask" and effects["bash"] == "ask"
            else:
                assert effects["edit"] == "deny"
            if agent_id in ("aura-explore", "aura-lead"):
                assert effects["shell"] == "deny"

    def test_browser_disabled_has_no_mcp_and_denies_everywhere(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setattr(settings, "opencode_browser_enabled", False)
        config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))
        assert "mcp" not in config
        for agent in config["agents"].values():
            assert _rules(agent, BROWSER_MCP_ACTION)[-1] == "deny"

    def test_provider_keyed_by_sluice(self, tmp_path: Path) -> None:
        config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))
        assert list(config["provider"]) == ["sluice"]
        assert config["provider"]["sluice"]["options"]["baseURL"] == settings.opencode_router_base_url
        assert all(a["model"].startswith("sluice/") for a in config["agents"].values())

    def test_writes_only_under_aura_config_dir(self, monkeypatch, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        aura_dir = tmp_path / "aura-config"

        path = write_config(aura_dir)

        assert path == aura_dir / "opencode" / "opencode.jsonc"
        assert list(home.rglob("*")) == []
        assert {p.name for p in (aura_dir / "opencode").iterdir()} == {"opencode.jsonc"}

    def test_default_config_dir_is_not_the_user_config(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "opencode_config_dir", "")
        config_dir = OpenCodeProcess()._get_config_dir()
        assert config_dir.name == "opencode-config"
        assert Path.home() / ".config" not in [config_dir, *config_dir.parents]

    def test_child_env_points_xdg_at_aura_and_drops_foreign_config(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(Path.home() / ".config" / "opencode"))
        monkeypatch.setenv("OPENCODE_CONFIG", "x.json")
        monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", "{}")
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))

        env = OpenCodeProcess()._child_env(tmp_path / "aura-config")

        assert env["XDG_CONFIG_HOME"] == str(tmp_path / "aura-config")
        for name in ("OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT"):
            assert name not in env
        assert env["XDG_DATA_HOME"] == str(tmp_path / "data")  # sessions stay where they were


class TestBrowserPolicy:
    def test_playwright_actions_are_network_class(self) -> None:
        assert risk_for_action("playwright_browser_navigate") == "send"
        assert risk_for_action("webfetch") == "send"

    def test_owner_asks_and_others_denied(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setattr(settings, "workspaces", {"ws": str(tmp_path)})
        monkeypatch.setattr(settings, "policy_table", {})
        risk = risk_for_action("playwright_browser_click")
        assert decide(risk, "ws", "owner") == "ask"
        assert decide(risk, "ws", "trusted") == "deny"
        assert decide(risk, None, "owner") == "deny"


def test_agents_module_never_mentions_user_config_write() -> None:
    """The generated config path is derived only from the given config_dir."""
    src = Path(opencode_agents.__file__).read_text(encoding="utf-8")
    assert "expanduser" not in src and "Path.home" not in src
