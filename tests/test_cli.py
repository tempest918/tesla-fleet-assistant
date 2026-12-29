from __future__ import annotations

import json

import pytest

from tesla_assistant.cli import build_parser, main


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--help"])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert "tesla-assistant" in captured.out
    assert "auth" in captured.out
    assert "status" in captured.out


def test_parser_status_wake_and_json():
    args = build_parser().parse_args(["--json", "--vin", "5YJ3E1EA0KF000001", "status", "--wake"])
    assert args.json is True
    assert args.command == "status"
    assert args.wake is True
    assert args.vin == "5YJ3E1EA0KF000001"
    trailing = build_parser().parse_args(["status", "--json", "--wake"])
    assert trailing.json is True
    assert trailing.wake is True


def test_parser_climate_temp_units():
    args = build_parser().parse_args(
        ["climate", "temp", "--temp", "72", "--unit", "f", "--passenger", "70"]
    )
    assert args.climate_command == "temp"
    assert args.temp == 72
    assert args.unit == "f"
    assert args.passenger == 70


def test_parser_auth_exchange_and_nav():
    exchange = build_parser().parse_args(["auth", "exchange", "--code", "abc"])
    assert exchange.auth_command == "exchange"
    assert exchange.code == "abc"
    positional = build_parser().parse_args(["auth", "exchange", "NA_positional"])
    assert positional.code_positional == "NA_positional"
    assert positional.code is None
    nav = build_parser().parse_args(["nav", "--lat", "1.5", "--lon", "2.5"])
    assert nav.lat == 1.5
    waypoints = build_parser().parse_args(["nav-waypoints", "--waypoints", "a,b"])
    assert waypoints.waypoints == "a,b"


def test_missing_command_is_usage_error():
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([])
    assert exc.value.code == 2


def test_main_help_returns_zero(capsys):
    assert main(["--help"]) == 0
    captured = capsys.readouterr()
    assert "Fleet API" in captured.out


def test_main_json_error_for_missing_tokens(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TESLA_TOKEN_FILE", str(tmp_path / "missing.json"))
    monkeypatch.setenv("TESLA_VIN", "5YJ3E1EA0KF000001")
    code = main(["--json", "status"])
    assert code != 0
    captured = capsys.readouterr()
    payload = json.loads(captured.err)
    assert payload["ok"] is False
    assert "token" in payload["error"].lower()
    assert "access_token" not in captured.err


@pytest.mark.parametrize(
    "argv",
    [
        ["auth", "--help"],
        ["auth", "url", "--help"],
        ["auth", "exchange", "--help"],
        ["status", "--help"],
        ["climate", "--help"],
        ["climate", "temp", "--help"],
        ["nav", "--help"],
        ["nav-waypoints", "--help"],
        ["lock", "--help"],
    ],
)
def test_subcommand_help(argv):
    assert main(argv) == 0
