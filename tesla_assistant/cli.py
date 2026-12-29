"""Command-line interface for Tesla Fleet Assistant."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from tesla_assistant import __version__
from tesla_assistant.api import FleetClient
from tesla_assistant.auth import (
    build_authorize_url,
    exchange_code,
    get_valid_tokens,
    register_partner,
)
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
from tesla_assistant.config import load_settings
from tesla_assistant.errors import TeslaAssistantError
from tesla_assistant.redact import redact_mapping, safe_error_message


def _shared_flags() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON.",
    )
    shared.add_argument(
        "--vin",
        default=argparse.SUPPRESS,
        help="Vehicle VIN. Defaults to TESLA_VIN.",
    )
    return shared


def build_parser() -> argparse.ArgumentParser:
    shared = _shared_flags()
    parser = argparse.ArgumentParser(
        prog="tesla-assistant",
        description=(
            "Connect an AI assistant to a Tesla using the official Fleet API "
            "and tesla-control signed commands."
        ),
        parents=[shared],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    auth = sub.add_parser(
        "auth",
        help="OAuth authorization, token exchange, and partner registration.",
        parents=[shared],
    )
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)
    auth_sub.add_parser("url", parents=[shared], help="Print the Tesla OAuth authorization URL.")
    exchange = auth_sub.add_parser(
        "exchange",
        parents=[shared],
        help="Exchange an OAuth callback code for tokens.",
        description=(
            "Exchange a Tesla OAuth authorization code for tokens. Pass the code as a "
            "positional argument, with --code, or as a full callback URL with --callback-url."
        ),
    )
    exchange.add_argument(
        "code_positional",
        nargs="?",
        metavar="CODE",
        help="Authorization code from the Tesla callback.",
    )
    exchange.add_argument("--code", help="Authorization code from the Tesla callback.")
    exchange.add_argument("--callback-url", help="Full callback URL containing the code query parameter.")
    auth_sub.add_parser(
        "register", parents=[shared], help="Register the partner account domain with Fleet API."
    )
    auth_sub.add_parser("status", parents=[shared], help="Show token expiry without printing secrets.")

    status = sub.add_parser(
        "status",
        parents=[shared],
        help="Read vehicle status without waking the car by default.",
    )
    status.add_argument(
        "--wake",
        action="store_true",
        help="Wake a sleeping vehicle and fetch live telemetry.",
    )

    sub.add_parser(
        "fleet-status",
        parents=[shared],
        help="Read Fleet API fleet_status for the configured VIN.",
    )

    climate = sub.add_parser(
        "climate",
        parents=[shared],
        help="Climate controls via signed tesla-control commands.",
    )
    climate_sub = climate.add_subparsers(dest="climate_command", required=True)
    climate_sub.add_parser("on", parents=[shared], help="Turn climate on.")
    climate_sub.add_parser("off", parents=[shared], help="Turn climate off.")
    temp = climate_sub.add_parser("temp", parents=[shared], help="Set cabin temperature.")
    temp.add_argument("--temp", type=float, required=True, help="Driver temperature.")
    temp.add_argument("--unit", choices=("f", "c"), default="c", help="Temperature unit (default: c).")
    temp.add_argument("--passenger", type=float, help="Optional passenger temperature in the same unit.")

    sub.add_parser("trunk", parents=[shared], help="Open the rear trunk.")
    sub.add_parser("frunk", parents=[shared], help="Open the front trunk.")
    sub.add_parser("lock", parents=[shared], help="Lock the vehicle.")
    sub.add_parser("unlock", parents=[shared], help="Unlock the vehicle.")
    sub.add_parser("honk", parents=[shared], help="Honk the horn.")
    sub.add_parser("flash", parents=[shared], help="Flash the lights.")

    nav = sub.add_parser(
        "nav", parents=[shared], help="Send a navigation destination or GPS coordinates."
    )
    nav.add_argument("--destination", help="Street address or place name.")
    nav.add_argument("--lat", type=float, help="Destination latitude.")
    nav.add_argument("--lon", type=float, help="Destination longitude.")
    nav.add_argument("--locale", default="en-US", help="Locale for navigation_request.")
    nav.add_argument(
        "--order",
        type=int,
        default=1,
        help="GPS stop order: 1 replaces the trip, 2 prepends, 3 appends.",
    )

    waypoints = sub.add_parser(
        "nav-waypoints", parents=[shared], help="Send a multi-stop navigation route."
    )
    waypoints.add_argument(
        "--waypoints",
        required=True,
        help="Comma-separated Google Maps place IDs, optionally prefixed with refId:.",
    )

    mcp = sub.add_parser(
        "mcp",
        parents=[shared],
        help="Run the MCP server over Streamable HTTP or stdio.",
    )
    mcp.add_argument(
        "--transport",
        choices=("http", "stdio"),
        default="http",
        help="MCP transport. Default: http (Streamable HTTP on /mcp).",
    )
    mcp.add_argument("--host", help="HTTP bind address. Defaults to TESLA_MCP_HOST or 127.0.0.1.")
    mcp.add_argument("--port", type=int, help="HTTP port. Defaults to TESLA_MCP_PORT or 8765.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2

    json_mode = bool(getattr(args, "json", False))
    if not hasattr(args, "vin"):
        args.vin = None
    if args.command == "mcp":
        try:
            from tesla_assistant.mcp_server import run_mcp

            run_mcp(transport=args.transport, host=args.host, port=args.port)
            return 0
        except TeslaAssistantError as exc:
            _emit_error(exc.message, json_mode=json_mode)
            return exc.exit_code
    try:
        result = dispatch(args)
    except TeslaAssistantError as exc:
        _emit_error(exc.message, json_mode=json_mode)
        return exc.exit_code
    except KeyboardInterrupt:
        _emit_error("Interrupted.", json_mode=json_mode)
        return 130
    except Exception as exc:  # pragma: no cover - unexpected failure path
        _emit_error(safe_error_message(str(exc)), json_mode=json_mode)
        return 1

    _emit_result(result, json_mode=json_mode)
    return 0


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    command = args.command
    if command == "auth":
        return _dispatch_auth(args)

    settings = load_settings(require_vin=False)
    vin = args.vin

    if command == "status":
        return FleetClient(settings).status(vin, wake=args.wake)
    if command == "fleet-status":
        return FleetClient(settings).fleet_status_for(vin)
    if command == "climate":
        if args.climate_command == "on":
            return climate_on(settings, vin=vin)
        if args.climate_command == "off":
            return climate_off(settings, vin=vin)
        return set_temperature(
            settings,
            args.temp,
            unit=args.unit,
            passenger=args.passenger,
            vin=vin,
        )
    if command == "trunk":
        return open_trunk(settings, vin=vin)
    if command == "frunk":
        return open_frunk(settings, vin=vin)
    if command == "lock":
        return lock(settings, vin=vin)
    if command == "unlock":
        return unlock(settings, vin=vin)
    if command == "honk":
        return honk(settings, vin=vin)
    if command == "flash":
        return flash_lights(settings, vin=vin)
    if command == "nav":
        return FleetClient(settings).navigate_destination(
            vin=vin,
            destination=args.destination,
            lat=args.lat,
            lon=args.lon,
            locale=args.locale,
            order=args.order,
        )
    if command == "nav-waypoints":
        return FleetClient(settings).navigate_waypoints(args.waypoints, vin=vin)
    raise TeslaAssistantError(f"Unknown command: {command}")


def _dispatch_auth(args: argparse.Namespace) -> dict[str, Any]:
    if args.auth_command == "url":
        settings = load_settings()
        return build_authorize_url(settings)
    if args.auth_command == "exchange":
        settings = load_settings(require_client=True)
        code = args.code or args.callback_url or getattr(args, "code_positional", None)
        if not code:
            raise TeslaAssistantError(
                "Provide the authorization code as a positional argument, --code, "
                "or --callback-url with the Tesla OAuth callback.",
                exit_code=2,
            )
        tokens = exchange_code(settings, code)
        return {
            "authenticated": True,
            "token_file": str(settings.token_file),
            "expires_at": tokens.expires_at,
            "has_refresh_token": bool(tokens.refresh_token),
        }
    if args.auth_command == "register":
        settings = load_settings(require_client=True)
        return register_partner(settings)
    if args.auth_command == "status":
        settings = load_settings()
        tokens = get_valid_tokens(settings)
        return {
            "authenticated": True,
            "token_file": str(settings.token_file),
            "expires_at": tokens.expires_at,
            "has_refresh_token": bool(tokens.refresh_token),
        }
    raise TeslaAssistantError(f"Unknown auth command: {args.auth_command}")


def _emit_result(result: dict[str, Any], *, json_mode: bool) -> None:
    safe = redact_mapping(result)
    if json_mode:
        print(json.dumps({"ok": True, **safe} if "ok" not in safe else safe, indent=2, default=str))
        return
    if "authorization_url" in safe:
        print(safe["authorization_url"])
        print(f"state={safe['state']}")
        return
    print(_humanize(safe))


def _emit_error(message: str, *, json_mode: bool) -> None:
    text = safe_error_message(message)
    if json_mode:
        print(json.dumps({"ok": False, "error": text}, indent=2), file=sys.stderr)
        return
    print(f"error: {text}", file=sys.stderr)


def _humanize(data: dict[str, Any]) -> str:
    lines = []
    for key, value in data.items():
        if isinstance(value, (dict, list)):
            lines.append(f"{key}: {json.dumps(value, default=str)}")
        else:
            lines.append(f"{key}: {value}")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
