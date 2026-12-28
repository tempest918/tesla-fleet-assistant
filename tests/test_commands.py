from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from tesla_assistant.commands import (
    climate_on,
    flash_lights,
    honk,
    lock,
    open_frunk,
    open_trunk,
    run_tesla_control,
    set_temperature,
    temporary_credentials,
    to_celsius,
    unlock,
)
from tesla_assistant.errors import CommandError
from tests.conftest import VIN, FakeRequester


class FakeCompleted:
    def __init__(self, returncode=0, stdout="ok\n", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class RecordingRunner:
    def __init__(self, result=None, error=None):
        self.result = result or FakeCompleted()
        self.error = error
        self.calls = []
        self.seen_token_mode = None
        self.seen_key_mode = None
        self.token_path = None
        self.key_path = None

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": list(argv), "kwargs": kwargs})
        token_path = Path(argv[argv.index("-token-file") + 1])
        key_path = Path(argv[argv.index("-key-file") + 1])
        self.token_path = token_path
        self.key_path = key_path
        self.seen_token_mode = stat.S_IMODE(token_path.stat().st_mode)
        self.seen_key_mode = stat.S_IMODE(key_path.stat().st_mode)
        assert token_path.is_file()
        assert key_path.is_file()
        if self.error:
            raise self.error
        return self.result


def test_to_celsius_converts_fahrenheit():
    assert to_celsius(32, "f") == 0
    assert to_celsius(212, "F") == 100
    assert to_celsius(21.5, "c") == 21.5


def test_temporary_credentials_are_0600_and_cleaned(private_key):
    token_path = key_path = cache_path = None
    with temporary_credentials(access_token="secret-token", private_key_path=private_key) as paths:
        token_path, key_path, cache_path = paths
        assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
        assert token_path.read_text(encoding="utf-8").strip() == "secret-token"
        parent = token_path.parent
        assert parent.exists()
    assert token_path is not None
    assert not token_path.exists()
    assert not key_path.exists()
    assert not parent.exists()


def test_climate_on_invokes_tesla_control(settings, stored_tokens):
    runner = RecordingRunner()
    result = climate_on(settings, runner=runner, requester=FakeRequester())
    argv = runner.calls[0]["argv"]
    assert argv[0] == "tesla-control"
    assert argv[argv.index("-vin") + 1] == VIN
    assert argv[-1] == "climate-on"
    assert "-connect-timeout" in argv
    assert "-command-timeout" in argv
    assert runner.seen_token_mode == 0o600
    assert runner.seen_key_mode == 0o600
    assert result["ok"] is True
    assert not runner.token_path.exists()
    assert not runner.key_path.exists()


@pytest.mark.parametrize(
    "func, expected",
    [
        (open_trunk, "trunk-open"),
        (open_frunk, "frunk-open"),
        (lock, "lock"),
        (unlock, "unlock"),
        (honk, "honk"),
        (flash_lights, "flash-lights"),
    ],
)
def test_signed_command_mapping(settings, stored_tokens, func, expected):
    runner = RecordingRunner()
    func(settings, runner=runner, requester=FakeRequester())
    assert runner.calls[0]["argv"][-1] == expected


def test_set_temperature_converts_fahrenheit(settings, stored_tokens):
    runner = RecordingRunner()
    result = set_temperature(
        settings, 72, unit="f", runner=runner, requester=FakeRequester()
    )
    argv = runner.calls[0]["argv"]
    assert argv[-2] == "climate-set-temp"
    assert argv[-1].endswith("c")
    assert result["driver_temp_c"] == pytest.approx(22.22, abs=0.01)


def test_set_temperature_with_passenger_posts_set_temps(settings, stored_tokens):
    runner = RecordingRunner()
    result = set_temperature(
        settings,
        21,
        unit="c",
        passenger=19,
        runner=runner,
        requester=FakeRequester(),
    )
    argv = runner.calls[0]["argv"]
    assert "post" in argv
    assert argv[-1].endswith("/command/set_temps")
    assert '"passenger_temp": 19' in runner.calls[0]["kwargs"]["input"]
    assert result["passenger_temp_c"] == 19


def test_temp_files_cleaned_up_on_command_failure(settings, stored_tokens):
    runner = RecordingRunner(result=FakeCompleted(returncode=1, stderr="boom"))
    with pytest.raises(CommandError, match="failed"):
        run_tesla_control(
            settings, ["lock"], runner=runner, requester=FakeRequester()
        )
    assert runner.token_path is not None
    assert not runner.token_path.exists()
    assert not runner.key_path.exists()


def test_timeout_is_reported(settings, stored_tokens):
    runner = RecordingRunner(error=subprocess.TimeoutExpired(cmd="tesla-control", timeout=1))
    with pytest.raises(CommandError, match="timed out"):
        run_tesla_control(
            settings, ["honk"], runner=runner, requester=FakeRequester()
        )
    assert not runner.token_path.exists()


def test_command_error_redacts_token(settings, stored_tokens):
    leaked = "Bearer abc.def.ghi eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.aaa.bbb"
    runner = RecordingRunner(result=FakeCompleted(returncode=1, stderr=leaked))
    with pytest.raises(CommandError) as exc:
        run_tesla_control(
            settings, ["unlock"], runner=runner, requester=FakeRequester()
        )
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in str(exc.value)
    assert "Bearer abc.def.ghi" not in str(exc.value)
