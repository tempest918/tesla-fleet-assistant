from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tesla_assistant.mcp_server import (
    BearerAuthMiddleware,
    build_http_app,
    build_mcp_server,
    enabled_tool_names,
    registered_tool_names,
)


async def _tool_names(server) -> list[str]:
    tools = await server.list_tools()
    return sorted(tool.name for tool in tools)


def test_unlock_is_not_registered_by_default(monkeypatch):
    monkeypatch.delenv("TESLA_MCP_ALLOW_UNLOCK", raising=False)
    monkeypatch.delenv("TESLA_MCP_TOOLS", raising=False)
    names = asyncio.run(_tool_names(build_mcp_server()))
    assert "unlock" not in names
    assert "lock" in names
    assert "get_status" in names


def test_unlock_registers_only_when_enabled(monkeypatch):
    monkeypatch.setenv("TESLA_MCP_ALLOW_UNLOCK", "true")
    monkeypatch.delenv("TESLA_MCP_TOOLS", raising=False)
    names = asyncio.run(_tool_names(build_mcp_server()))
    assert "unlock" in names


def test_tool_allowlist_restricts_registration(monkeypatch):
    monkeypatch.setenv("TESLA_MCP_TOOLS", "get_status,lock,unlock")
    monkeypatch.delenv("TESLA_MCP_ALLOW_UNLOCK", raising=False)
    names = enabled_tool_names()
    assert names == ["get_status", "lock"]
    registered = asyncio.run(_tool_names(build_mcp_server()))
    assert registered == ["get_status", "lock"]


def test_http_mode_requires_token_unless_insecure(monkeypatch):
    monkeypatch.delenv("TESLA_MCP_ALLOW_UNLOCK", raising=False)
    with pytest.raises(Exception, match="TESLA_MCP_TOKEN"):
        build_http_app(token=None, insecure_no_auth=False)


async def _asgi_request(app, method: str, path: str, headers: list[tuple[bytes, bytes]] | None = None):
    messages: list[dict[str, Any]] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": headers or [],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8765),
        },
        receive,
        send,
    )
    start = next(item for item in messages if item["type"] == "http.response.start")
    body = b"".join(item.get("body", b"") for item in messages if item["type"] == "http.response.body")
    return start["status"], body


def test_healthz_needs_no_auth_and_leaks_nothing():
    app = build_http_app(token="secret-token", insecure_no_auth=False)
    status, body = asyncio.run(_asgi_request(app, "GET", "/healthz"))
    assert status == 200
    assert body == b'{"status":"ok"}'
    assert b"token" not in body
    assert b"vin" not in body.lower()


def test_mcp_rejects_missing_and_wrong_bearer():
    app = build_http_app(token="secret-token", insecure_no_auth=False)
    missing_status, _ = asyncio.run(_asgi_request(app, "POST", "/mcp"))
    wrong_status, _ = asyncio.run(
        _asgi_request(app, "POST", "/mcp", [(b"authorization", b"Bearer wrong")])
    )
    assert missing_status == 401
    assert wrong_status == 401


def test_mcp_accepts_correct_bearer_for_initialize():
    seen = {}

    async def inner(scope, receive, send):
        seen["path"] = scope["path"]
        body = b'{"ok":true}'
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    app = BearerAuthMiddleware(inner, "secret-token")
    status, body = asyncio.run(
        _asgi_request(app, "POST", "/mcp", [(b"authorization", b"Bearer secret-token")])
    )
    assert status == 200
    assert seen["path"] == "/mcp"
    assert body == b'{"ok":true}'


def test_get_status_handler_calls_fleet_client(monkeypatch):
    calls = {}

    class FakeClient:
        def __init__(self, settings):
            calls["settings"] = settings

        def status(self, vin=None, wake=False):
            calls["vin"] = vin
            calls["wake"] = wake
            return {"vin": "5YJ3E1EA0KF000001", "battery_level": 72}

    monkeypatch.setattr("tesla_assistant.mcp_server.FleetClient", FakeClient)
    monkeypatch.setattr("tesla_assistant.mcp_server._settings", lambda: object())
    server = build_mcp_server()
    result = asyncio.run(server.call_tool("get_status", {"wake": False}))
    assert calls["wake"] is False
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    assert structured["battery_level"] == 72
    assert structured["ok"] is True


def test_lock_handler_calls_existing_command(monkeypatch):
    called = {}

    def fake_lock(settings, vin=None):
        called["vin"] = vin
        return {"command": "lock", "ok": True}

    monkeypatch.setattr("tesla_assistant.mcp_server.lock", fake_lock)
    monkeypatch.setattr("tesla_assistant.mcp_server._settings", lambda: object())
    server = build_mcp_server()
    result = asyncio.run(server.call_tool("lock", {}))
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    assert called == {"vin": None}
    assert structured["command"] == "lock"


def test_tool_errors_are_redacted(monkeypatch):
    from tesla_assistant.errors import APIError

    def boom(settings, vin=None):
        raise APIError("Bearer abc.def.ghi failed")

    monkeypatch.setattr("tesla_assistant.mcp_server.lock", boom)
    monkeypatch.setattr("tesla_assistant.mcp_server._settings", lambda: object())
    server = build_mcp_server()
    with pytest.raises(Exception, match="REDACTED") as exc:
        asyncio.run(server.call_tool("lock", {}))
    assert "abc.def.ghi" not in str(exc.value)


def test_registered_tool_names_helper(monkeypatch):
    monkeypatch.delenv("TESLA_MCP_ALLOW_UNLOCK", raising=False)
    monkeypatch.delenv("TESLA_MCP_TOOLS", raising=False)
    names = registered_tool_names()
    assert "get_status" in names
    assert "unlock" not in names
