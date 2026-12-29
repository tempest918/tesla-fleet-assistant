"""Signed vehicle commands executed through Tesla's tesla-control CLI."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from tesla_assistant.auth import TOKEN_FILE_MODE, get_valid_tokens, write_secret_file
from tesla_assistant.config import Settings, require_vin
from tesla_assistant.errors import CommandError, ConfigError
from tesla_assistant.http import Requester, request
from tesla_assistant.permissions import restrict_path
from tesla_assistant.redact import redact_text

Runner = Any


def to_celsius(value: float, unit: str) -> float:
    normalized = unit.strip().lower()
    if normalized in {"c", "celsius"}:
        return float(value)
    if normalized in {"f", "fahrenheit"}:
        return (float(value) - 32.0) * 5.0 / 9.0
    raise ConfigError("Temperature unit must be 'f' or 'c'.")


def format_temp_arg(celsius: float) -> str:
    return f"{celsius:.2f}c"


@contextmanager
def temporary_credentials(
    *,
    access_token: str,
    private_key_path: Path,
) -> Iterator[tuple[Path, Path, Path]]:
    """Create 0600 temp token/key files and delete them on exit."""
    if not private_key_path.is_file():
        raise ConfigError(
            f"Private key not found at {private_key_path}. "
            "Run scripts/generate_keys.sh and set TESLA_PRIVATE_KEY_PATH."
        )
    tmpdir = Path(tempfile.mkdtemp(prefix="tesla-assistant-"))
    restrict_path(tmpdir, directory=True)
    token_path = tmpdir / "token"
    key_path = tmpdir / "private-key.pem"
    cache_path = tmpdir / "session-cache.json"
    try:
        write_secret_file(token_path, access_token.strip() + "\n")
        key_bytes = private_key_path.read_bytes()
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, TOKEN_FILE_MODE)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(key_bytes)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            restrict_path(key_path, directory=False)
        yield token_path, key_path, cache_path
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_tesla_control(
    settings: Settings,
    command: list[str],
    *,
    vin: str | None = None,
    requester: Requester = request,
    runner: Runner = subprocess.run,
) -> dict[str, Any]:
    resolved_vin = require_vin(settings, vin)
    binary = settings.tesla_control_bin
    if shutil.which(binary) is None and runner is subprocess.run:
        raise CommandError(
            f"{binary} was not found on PATH. Install Tesla's vehicle-command SDK "
            "or run this CLI from the project Docker image."
        )
    tokens = get_valid_tokens(settings, requester=requester)
    timeout = settings.connect_timeout + settings.command_timeout + 5
    with temporary_credentials(
        access_token=tokens.access_token,
        private_key_path=settings.private_key_path,
    ) as (token_path, key_path, cache_path):
        argv = [
            binary,
            "-vin",
            resolved_vin,
            "-key-file",
            str(key_path),
            "-token-file",
            str(token_path),
            "-session-cache",
            str(cache_path),
            "-connect-timeout",
            f"{int(settings.connect_timeout)}s",
            "-command-timeout",
            f"{int(settings.command_timeout)}s",
            *command,
        ]
        env = os.environ.copy()
        env["TESLA_VIN"] = resolved_vin
        env["TESLA_KEY_FILE"] = str(key_path)
        # tesla-control expects a raw access token file, not this project's JSON token store.
        env["TESLA_TOKEN_FILE"] = str(token_path)
        env["TESLA_CACHE_FILE"] = str(cache_path)
        try:
            completed = runner(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandError(
                f"tesla-control timed out after {timeout:.0f}s while running {' '.join(command)}."
            ) from exc
        except FileNotFoundError as exc:
            raise CommandError(f"{binary} was not found on PATH.") from exc

        stdout = redact_text((completed.stdout or "").strip())
        stderr = redact_text((completed.stderr or "").strip())
        if cache_path.exists():
            restrict_path(cache_path, directory=False)
        if completed.returncode != 0:
            detail = stderr or stdout or f"exit code {completed.returncode}"
            raise CommandError(f"tesla-control {' '.join(command)} failed: {detail}")
        return {
            "vin": resolved_vin,
            "command": command[0] if command else "",
            "args": command[1:],
            "stdout": stdout,
            "ok": True,
        }


def climate_on(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["climate-on"], **kwargs)


def climate_off(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["climate-off"], **kwargs)


def set_temperature(
    settings: Settings,
    temperature: float,
    *,
    unit: str = "c",
    passenger: float | None = None,
    vin: str | None = None,
    requester: Requester = request,
    runner: Runner = subprocess.run,
) -> dict[str, Any]:
    driver_c = to_celsius(temperature, unit)
    passenger_c = to_celsius(passenger, unit) if passenger is not None else driver_c
    if passenger is None or abs(driver_c - passenger_c) < 0.05:
        result = run_tesla_control(
            settings,
            ["climate-set-temp", format_temp_arg(driver_c)],
            vin=vin,
            requester=requester,
            runner=runner,
        )
        result.update(
            {
                "driver_temp_c": round(driver_c, 2),
                "passenger_temp_c": round(passenger_c, 2),
                "unit": unit.lower(),
            }
        )
        return result

    # tesla-control climate-set-temp applies one value to both zones. Independent
    # passenger temperature is sent as a signed set_temps command through tesla-control.
    result = run_tesla_control(
        settings,
        [
            "post",
            f"api/1/vehicles/{require_vin(settings, vin)}/command/set_temps",
        ],
        vin=vin,
        requester=requester,
        runner=_runner_with_stdin(
            runner,
            {"driver_temp": round(driver_c, 2), "passenger_temp": round(passenger_c, 2)},
        ),
    )
    result.update(
        {
            "command": "set_temps",
            "driver_temp_c": round(driver_c, 2),
            "passenger_temp_c": round(passenger_c, 2),
            "unit": unit.lower(),
        }
    )
    return result


def _runner_with_stdin(runner: Runner, payload: dict[str, Any]) -> Runner:
    import json

    body = json.dumps(payload)

    def wrapped(argv: list[str], **kwargs: Any) -> Any:
        kwargs = dict(kwargs)
        kwargs["input"] = body
        return runner(argv, **kwargs)

    return wrapped


def open_trunk(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["trunk-open"], **kwargs)


def open_frunk(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["frunk-open"], **kwargs)


def lock(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["lock"], **kwargs)


def unlock(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["unlock"], **kwargs)


def honk(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["honk"], **kwargs)


def flash_lights(settings: Settings, **kwargs: Any) -> dict[str, Any]:
    return run_tesla_control(settings, ["flash-lights"], **kwargs)
