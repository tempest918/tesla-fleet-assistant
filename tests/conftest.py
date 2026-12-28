from __future__ import annotations

import json
from pathlib import Path

import pytest

from tesla_assistant.auth import TokenSet, save_tokens
from tesla_assistant.config import Settings
from tesla_assistant.http import HttpResponse


VIN = "5YJ3E1EA0KF000001"


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    return tmp_path / "tokens.json"


@pytest.fixture
def private_key(tmp_path: Path) -> Path:
    path = tmp_path / "private-key.pem"
    path.write_text("-----BEGIN TEST KEY-----\nabc\n-----END TEST KEY-----\n", encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture
def settings(token_file: Path, private_key: Path) -> Settings:
    return Settings(
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://example.com/callback",
        domain="example.com",
        vin=VIN,
        region="na",
        fleet_api_base_url="https://fleet-api.prd.na.vn.cloud.tesla.com",
        private_key_path=private_key,
        token_file=token_file,
        cache_file=token_file.parent / "session-cache.json",
        scopes="openid offline_access vehicle_device_data vehicle_cmds",
        command_timeout=5,
        connect_timeout=5,
    )


@pytest.fixture
def stored_tokens(settings: Settings) -> TokenSet:
    tokens = TokenSet(
        access_token="access-token-value",
        refresh_token="refresh-token-value",
        expires_at=2_000_000_000,
    )
    save_tokens(settings.token_file, tokens)
    return tokens


class FakeRequester:
    def __init__(self, responses: list[HttpResponse] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict] = []

    def queue(self, status: int, payload) -> None:
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.responses.append(HttpResponse(status, body))

    def __call__(self, method, url, headers=None, data=None, timeout=30.0):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "data": data,
                "timeout": timeout,
            }
        )
        if not self.responses:
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")
        return self.responses.pop(0)
