"""Helpers that keep secrets out of logs, errors, and CLI output."""

from __future__ import annotations

import re
from typing import Any

_SECRET_KEYS = {
    "access_token",
    "refresh_token",
    "id_token",
    "client_secret",
    "authorization",
    "token",
    "code",
}

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+=/]+", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]+=*\.[A-Za-z0-9_\-]+=*\.[A-Za-z0-9_\-]+=*\b")
_LONG_TOKEN_RE = re.compile(r"\b(?:NA_|EU_|CN_)?[A-Za-z0-9_\-]{24,}\b")


def redact_text(value: str) -> str:
    """Return a copy of *value* with bearer tokens and JWTs replaced."""
    if not value:
        return value
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", value)
    redacted = _JWT_RE.sub("[REDACTED]", redacted)
    return redacted


def redact_mapping(data: Any) -> Any:
    """Recursively redact secret-looking keys from mappings and sequences."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for key, item in data.items():
            if str(key).lower() in _SECRET_KEYS:
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = redact_mapping(item)
        return cleaned
    if isinstance(data, list):
        return [redact_mapping(item) for item in data]
    if isinstance(data, str):
        return redact_text(data)
    return data


def safe_error_message(message: str) -> str:
    """Redact secrets from an error string before it is shown to a user."""
    return redact_text(message)
