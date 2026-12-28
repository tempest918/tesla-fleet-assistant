from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from tesla_assistant.auth import (
    TokenSet,
    build_authorize_url,
    exchange_code,
    extract_code,
    get_valid_tokens,
    load_tokens,
    refresh_tokens,
    register_partner,
    save_tokens,
)
from tesla_assistant.errors import AuthError
from tesla_assistant.http import HttpResponse
from tests.conftest import FakeRequester


def test_save_tokens_sets_0600_permissions(settings, stored_tokens):
    mode = stat.S_IMODE(settings.token_file.stat().st_mode)
    assert mode == 0o600
    parent_mode = stat.S_IMODE(settings.token_file.parent.stat().st_mode)
    assert parent_mode == 0o700


def test_load_tokens_rejects_world_readable_file(settings, stored_tokens):
    os.chmod(settings.token_file, 0o644)
    with pytest.raises(AuthError, match="too permissive"):
        load_tokens(settings.token_file)


def test_token_round_trip(settings):
    tokens = TokenSet("access", "refresh", 12345.0, scope="openid")
    save_tokens(settings.token_file, tokens)
    loaded = load_tokens(settings.token_file)
    assert loaded.access_token == "access"
    assert loaded.refresh_token == "refresh"
    assert loaded.expires_at == 12345.0


def test_authorize_url_contains_required_oauth_params(settings):
    result = build_authorize_url(settings, state="abc123")
    url = result["authorization_url"]
    assert url.startswith("https://auth.tesla.com/oauth2/v3/authorize?")
    assert "client_id=client-id" in url
    assert "response_type=code" in url
    assert "offline_access" in url
    assert result["state"] == "abc123"


def test_extract_code_from_callback_url():
    code = extract_code("https://example.com/callback?code=NA_abc&state=xyz")
    assert code == "NA_abc"


def test_exchange_code_persists_tokens(settings):
    requester = FakeRequester()
    requester.queue(
        200,
        {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
            "token_type": "Bearer",
        },
    )
    tokens = exchange_code(settings, "auth-code", requester=requester, now=lambda: 1_000.0)
    assert tokens.access_token == "new-access"
    assert tokens.refresh_token == "new-refresh"
    assert tokens.expires_at == 4_600.0
    stored = json.loads(settings.token_file.read_text(encoding="utf-8"))
    assert stored["access_token"] == "new-access"
    assert stat.S_IMODE(settings.token_file.stat().st_mode) == 0o600
    body = requester.calls[0]["data"].decode("utf-8")
    assert "grant_type=authorization_code" in body
    assert "audience=" in body
    assert requester.calls[0]["url"].endswith("/oauth2/v3/token")


def test_auto_refresh_when_token_near_expiry(settings):
    save_tokens(
        settings.token_file,
        TokenSet("old-access", "old-refresh", expires_at=1_050.0),
    )
    requester = FakeRequester()
    requester.queue(
        200,
        {
            "access_token": "fresh-access",
            "refresh_token": "fresh-refresh",
            "expires_in": 28800,
        },
    )
    tokens = get_valid_tokens(settings, requester=requester, now=lambda: 1_000.0)
    assert tokens.access_token == "fresh-access"
    assert tokens.refresh_token == "fresh-refresh"
    body = requester.calls[0]["data"].decode("utf-8")
    assert "grant_type=refresh_token" in body
    assert "refresh_token=old-refresh" in body
    assert "client_id=client-id" in body
    loaded = load_tokens(settings.token_file)
    assert loaded.access_token == "fresh-access"


def test_valid_token_is_not_refreshed(settings, stored_tokens):
    requester = FakeRequester()
    tokens = get_valid_tokens(settings, requester=requester, now=lambda: 1_000.0)
    assert tokens.access_token == stored_tokens.access_token
    assert requester.calls == []


def test_refresh_keeps_previous_refresh_token_if_omitted(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, {"access_token": "next-access", "expires_in": 100})
    refreshed = refresh_tokens(
        settings, stored_tokens, requester=requester, now=lambda: 50.0
    )
    assert refreshed.refresh_token == stored_tokens.refresh_token


def test_register_partner_uses_client_credentials(settings):
    requester = FakeRequester()
    requester.queue(200, {"access_token": "partner-token", "expires_in": 3600})
    requester.queue(200, None)
    requester.queue(200, {"response": {"public_key": "pem", "name": "Example"}})
    result = register_partner(settings, requester=requester)
    assert result["registered"] is True
    assert result["domain"] == "example.com"
    token_body = requester.calls[0]["data"].decode("utf-8")
    assert "grant_type=client_credentials" in token_body
    register_call = requester.calls[1]
    assert register_call["url"].endswith("/api/1/partner_accounts")
    assert json.loads(register_call["data"].decode("utf-8")) == {"domain": "example.com"}
    assert register_call["headers"]["Authorization"] == "Bearer partner-token"


def test_oauth_error_does_not_include_secret(settings):
    requester = FakeRequester()
    requester.queue(401, {"error": "invalid_client", "error_description": "bad secret"})
    with pytest.raises(AuthError) as exc:
        exchange_code(settings, "code", requester=requester, now=lambda: 1.0)
    assert "client-secret" not in str(exc.value)
