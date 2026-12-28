"""Application errors with CLI-friendly messages and exit codes."""

from __future__ import annotations


class TeslaAssistantError(Exception):
    """Base error for recoverable CLI failures."""

    exit_code = 1

    def __init__(self, message: str, *, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code


class ConfigError(TeslaAssistantError):
    """Missing or invalid configuration."""

    exit_code = 2


class AuthError(TeslaAssistantError):
    """OAuth or token storage failure."""

    exit_code = 3


class APIError(TeslaAssistantError):
    """Fleet REST API failure."""

    exit_code = 4


class CommandError(TeslaAssistantError):
    """tesla-control invocation failure."""

    exit_code = 5


class VehicleAsleepError(TeslaAssistantError):
    """Vehicle is asleep and the caller did not request a wake."""

    exit_code = 6
