"""FU-09: the MCP connection manager syncs tools on connect and marks offline. No network."""

from __future__ import annotations

import pytest

from aura.config import settings
from aura.connections import mcp_client
from aura.connections.mcp_client import MCPClientError, MCPConnectionManager
from aura.executor.tool_registry import get_tool_registry, reset_tool_registry

TOOLS = [{"name": "acme_invoice", "description": "Invoices.", "inputSchema": {"type": "object", "properties": {}}}]


class FakeClient:
    def __init__(self, server_name, config):
        self.server_name = server_name
        self.is_connected = False
        self.fail = config.url == "fail"

    async def connect(self):
        if self.fail:
            raise MCPClientError("down")
        self.is_connected = True

    async def discover_tools(self):
        return TOOLS

    async def close(self):
        self.is_connected = False


@pytest.fixture
def mgr(monkeypatch):
    monkeypatch.setattr(settings, "tool_presence_enabled", True)
    monkeypatch.setattr(mcp_client, "MCPClient", FakeClient)
    reset_tool_registry()
    yield MCPConnectionManager()
    reset_tool_registry()


def _cfg(url="ok"):
    return {"transport": "streamable_http", "url": url}


def _health(name):
    rec = get_tool_registry().get(name)
    return rec.health.status if rec else None


@pytest.mark.asyncio
async def test_connect_registers_and_disconnect_marks_offline(mgr):
    await mgr.connect("acme", _cfg())
    assert _health("acme_invoice") == "online"
    await mgr.disconnect("acme")
    assert _health("acme_invoice") == "offline"
    await mgr.connect("acme", _cfg())
    assert _health("acme_invoice") == "online"


@pytest.mark.asyncio
async def test_failed_reconnect_marks_offline_and_still_raises(mgr):
    await mgr.connect("acme", _cfg())
    mgr._connections["acme"].is_connected = False
    mgr._connections["acme"].fail = True
    with pytest.raises(MCPClientError):
        await mgr.connect("acme", _cfg())
    assert _health("acme_invoice") == "offline"


@pytest.mark.asyncio
async def test_flag_off_changes_nothing(mgr, monkeypatch):
    monkeypatch.setattr(settings, "tool_presence_enabled", False)
    await mgr.connect("acme", _cfg())
    assert get_tool_registry().get("acme_invoice") is None
    await mgr.disconnect("acme")
    assert get_tool_registry().get("acme_invoice") is None


@pytest.mark.asyncio
async def test_sync_failure_never_raises(mgr, monkeypatch):
    async def boom(client, registry=None):
        raise RuntimeError("x")

    monkeypatch.setattr(mcp_client, "sync_server_tools", boom)
    client = await mgr.connect("acme", _cfg())
    assert client.is_connected
