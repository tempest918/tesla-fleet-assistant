"""MCP server that exposes Tesla Fleet Assistant tools over stdio or Streamable HTTP."""

from __future__ import annotations

import hmac
import os
import threading
from typing import Any, Callable

from tesla_assistant.api import FleetClient
from tesla_assistant.commands import (
    climate_off,
    climate_on,
    flash_lights,
    honk,
    lock,
    open_frunk,
    open_trunk,
    set_temperature,
    unlock,
)
from tesla_assistant.config import Settings, load_settings
from tesla_assistant.errors import ConfigError, TeslaAssistantError
from tesla_assistant.redact import redact_mapping, safe_error_message

DEFAULT_TOOLS = (
    "get_status",
    "get_fleet_status",
    "climate_on",
    "climate_off",
    "set_temperature",
    "open_trunk",
    "open_frunk",
    "lock",
    "honk",
    "flash_lights",
    "navigate",
    "navigate_waypoints",
    "wake",
)

_COMMAND_LOCK = threading.Lock()


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def enabled_tool_names() -> list[str]:
    """Return the tool names that should be registered for this process."""
    allow_unlock = _truthy(os.environ.get("TESLA_MCP_ALLOW_UNLOCK"))
    raw = os.environ.get("TESLA_MCP_TOOLS", "").strip()
    if raw:
        requested = [item.strip() for item in raw.split(",") if item.strip()]
    else:
        requested = list(DEFAULT_TOOLS)
    names: list[str] = []
    known = set(DEFAULT_TOOLS) | {"unlock"}
    for name in requested:
        if name not in known:
            raise ConfigError(f"Unknown TESLA_MCP_TOOLS entry: {name}")
        if name == "unlock" and not allow_unlock:
            continue
        if name not in names:
            names.append(name)
    if allow_unlock and "unlock" not in names and not raw:
        names.append("unlock")
    elif allow_unlock and raw and "unlock" in requested and "unlock" not in names:
        names.append("unlock")
    return names


def _settings() -> Settings:
    return load_settings()


def _run_locked(action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    from mcp.server.mcpserver.exceptions import ToolError

    with _COMMAND_LOCK:
        try:
            result = action()
        except TeslaAssistantError as exc:
            raise ToolError(safe_error_message(exc.message)) from exc
        except Exception as exc:
            raise ToolError(safe_error_message(str(exc))) from exc
    safe = redact_mapping(result)
    if isinstance(safe, dict):
        safe.setdefault("ok", True)
        return safe
    return {"ok": True, "result": safe}


def build_mcp_server() -> Any:
    """Create an MCPServer with the configured Tesla tools."""
    from mcp.server import MCPServer

    server = MCPServer(
        "tesla-fleet-assistant",
        instructions=(
            "Control the owner's Tesla. Status reads do not wake the car unless wake=true. "
            "Unlock is disabled unless the operator enabled TESLA_MCP_ALLOW_UNLOCK."
        ),
    )
    enabled = set(enabled_tool_names())

    if "get_status" in enabled:

        @server.tool()
        def get_status(wake: bool = False, vin: str | None = None) -> dict[str, Any]:
            """Read vehicle status. Does not wake a sleeping car unless wake is true."""
            return _run_locked(lambda: FleetClient(_settings()).status(vin, wake=wake))

    if "get_fleet_status" in enabled:

        @server.tool()
        def get_fleet_status(vin: str | None = None) -> dict[str, Any]:
            """Read Fleet API fleet_status, including firmware and command-protocol flags."""
            return _run_locked(lambda: FleetClient(_settings()).fleet_status_for(vin))

    if "climate_on" in enabled:

        @server.tool(name="climate_on")
        def climate_on_tool(vin: str | None = None) -> dict[str, Any]:
            """Turn climate control on using a signed tesla-control command."""
            return _run_locked(lambda: climate_on(_settings(), vin=vin))

    if "climate_off" in enabled:

        @server.tool(name="climate_off")
        def climate_off_tool(vin: str | None = None) -> dict[str, Any]:
            """Turn climate control off using a signed tesla-control command."""
            return _run_locked(lambda: climate_off(_settings(), vin=vin))

    if "set_temperature" in enabled:

        @server.tool(name="set_temperature")
        def set_temperature_tool(
            temp: float,
            unit: str = "c",
            passenger: float | None = None,
            vin: str | None = None,
        ) -> dict[str, Any]:
            """Set cabin temperature. unit is f or c. passenger is optional and uses the same unit."""
            return _run_locked(
                lambda: set_temperature(
                    _settings(), temp, unit=unit, passenger=passenger, vin=vin
                )
            )

    if "open_trunk" in enabled:

        @server.tool(name="open_trunk")
        def open_trunk_tool(vin: str | None = None) -> dict[str, Any]:
            """Open the rear trunk."""
            return _run_locked(lambda: open_trunk(_settings(), vin=vin))

    if "open_frunk" in enabled:

        @server.tool(name="open_frunk")
        def open_frunk_tool(vin: str | None = None) -> dict[str, Any]:
            """Open the front trunk."""
            return _run_locked(lambda: open_frunk(_settings(), vin=vin))

    if "lock" in enabled:

        @server.tool(name="lock")
        def lock_tool(vin: str | None = None) -> dict[str, Any]:
            """Lock the vehicle."""
            return _run_locked(lambda: lock(_settings(), vin=vin))

    if "unlock" in enabled:

        @server.tool(name="unlock")
        def unlock_tool(vin: str | None = None) -> dict[str, Any]:
            """Unlock the vehicle. Registered only when TESLA_MCP_ALLOW_UNLOCK=true."""
            return _run_locked(lambda: unlock(_settings(), vin=vin))

    if "honk" in enabled:

        @server.tool(name="honk")
        def honk_tool(vin: str | None = None) -> dict[str, Any]:
            """Honk the horn."""
            return _run_locked(lambda: honk(_settings(), vin=vin))

    if "flash_lights" in enabled:

        @server.tool(name="flash_lights")
        def flash_lights_tool(vin: str | None = None) -> dict[str, Any]:
            """Flash the headlights."""
            return _run_locked(lambda: flash_lights(_settings(), vin=vin))

    if "navigate" in enabled:

        @server.tool()
        def navigate(
            destination: str | None = None,
            lat: float | None = None,
            lon: float | None = None,
            vin: str | None = None,
        ) -> dict[str, Any]:
            """Send a navigation destination address or GPS coordinates to the car."""
            return _run_locked(
                lambda: FleetClient(_settings()).navigate_destination(
                    vin=vin, destination=destination, lat=lat, lon=lon
                )
            )

    if "navigate_waypoints" in enabled:

        @server.tool()
        def navigate_waypoints(stops: list[str], vin: str | None = None) -> dict[str, Any]:
            """Send a multi-stop route. stops is a list of Google Maps place IDs."""
            return _run_locked(
                lambda: FleetClient(_settings()).navigate_waypoints(",".join(stops), vin=vin)
            )

    if "wake" in enabled:

        @server.tool()
        def wake(vin: str | None = None) -> dict[str, Any]:
            """Wake the vehicle and wait until it reports online."""

            def _wake() -> dict[str, Any]:
                settings = _settings()
                client = FleetClient(settings)
                resolved = vin or settings.vin
                client.wake_up(resolved)
                vehicle = client.wait_until_online(resolved)
                return {"vin": resolved, "state": vehicle.get("state"), "woke": True}

            return _run_locked(_wake)

    return server


def registered_tool_names(server: Any | None = None) -> list[str]:
    mcp = server or build_mcp_server()
    manager = getattr(mcp, "_tool_manager", None)
    tools = getattr(manager, "_tools", None) or getattr(manager, "tools", None) or {}
    if isinstance(tools, dict):
        return sorted(tools)
    return sorted(enabled_tool_names())


class BearerAuthMiddleware:
    """Require Authorization: Bearer <token> except for /healthz."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path == "/healthz":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin1").lower(): value.decode("latin1")
            for key, value in scope.get("headers") or []
        }
        provided = headers.get("authorization", "")
        expected = f"Bearer {self.token}"
        if not hmac.compare_digest(provided, expected):
            body = b'{"error":"unauthorized"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b"Bearer"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def _allowed_hosts() -> list[str]:
    hosts = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"]
    extra = os.environ.get("TESLA_MCP_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        host = item.strip()
        if not host:
            continue
        hosts.append(host)
        if ":" not in host:
            hosts.append(f"{host}:*")
    return hosts


def build_http_app(
    *,
    token: str | None,
    insecure_no_auth: bool = False,
) -> Any:
    """Build the Streamable HTTP ASGI app with /healthz and optional bearer auth."""
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    server = build_mcp_server()

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=_allowed_hosts()),
        host=os.environ.get("TESLA_MCP_HOST", "127.0.0.1"),
    )
    if insecure_no_auth:
        return app
    if not token:
        raise ConfigError(
            "TESLA_MCP_TOKEN is required for HTTP mode. "
            "Set TESLA_MCP_INSECURE_NO_AUTH=true only for local testing."
        )
    return BearerAuthMiddleware(app, token)


def run_mcp(
    *,
    transport: str = "http",
    host: str | None = None,
    port: int | None = None,
) -> None:
    """Run the MCP server over stdio or Streamable HTTP."""
    if transport == "stdio":
        build_mcp_server().run(transport="stdio")
        return
    if transport not in {"http", "streamable-http"}:
        raise ConfigError("MCP transport must be http or stdio.")

    bind_host = host or os.environ.get("TESLA_MCP_HOST") or "127.0.0.1"
    bind_port = port or int(os.environ.get("TESLA_MCP_PORT", "8765"))
    token = os.environ.get("TESLA_MCP_TOKEN", "").strip() or None
    insecure = _truthy(os.environ.get("TESLA_MCP_INSECURE_NO_AUTH"))
    app = build_http_app(token=token, insecure_no_auth=insecure)

    import uvicorn

    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info")
