"""OAuth token storage, refresh, authorization URL, code exchange, and partner registration."""

from __future__ import annotations

import json
import os
import secrets
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from tesla_assistant.config import AUTH_TOKEN_URL, AUTHORIZE_URL, Settings
from tesla_assistant.errors import AuthError, ConfigError
from tesla_assistant.http import Requester, api_request, post_form, request
from tesla_assistant.permissions import (
    TOKEN_FILE_MODE,
    assert_exact_private_file,
    assert_private_file,
    restrict_path,
)
from tesla_assistant.redact import redact_text

REFRESH_SKEW_SECONDS = 60

JsonDict = dict[str, Any]
NowFn = Callable[[], float]


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str
    expires_at: float
    token_type: str = "Bearer"
    scope: str = ""

    def is_expired(self, now: float, *, skew: float = REFRESH_SKEW_SECONDS) -> bool:
        return now >= (self.expires_at - skew)

    def to_dict(self) -> JsonDict:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "token_type": self.token_type,
            "scope": self.scope,
        }

    @classmethod
    def from_dict(cls, data: JsonDict) -> "TokenSet":
        try:
            access = str(data["access_token"])
            refresh = str(data.get("refresh_token") or "")
            expires_at = float(data["expires_at"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthError("Token file is missing access_token, refresh_token, or expires_at.") from exc
        if not access:
            raise AuthError("Token file does not contain an access token.")
        return cls(
            access_token=access,
            refresh_token=refresh,
            expires_at=expires_at,
            token_type=str(data.get("token_type") or "Bearer"),
            scope=str(data.get("scope") or ""),
        )

    @classmethod
    def from_oauth_response(cls, payload: JsonDict, *, now: float, previous_refresh: str = "") -> "TokenSet":
        access = payload.get("access_token")
        if not access:
            raise AuthError("Tesla token response did not include an access_token.")
        expires_in = payload.get("expires_in", 28800)
        try:
            expires_in_seconds = float(expires_in)
        except (TypeError, ValueError) as exc:
            raise AuthError("Tesla token response contained an invalid expires_in value.") from exc
        refresh = str(payload.get("refresh_token") or previous_refresh)
        return cls(
            access_token=str(access),
            refresh_token=refresh,
            expires_at=now + expires_in_seconds,
            token_type=str(payload.get("token_type") or "Bearer"),
            scope=str(payload.get("scope") or ""),
        )


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    restrict_path(path, directory=True)


def write_secret_file(path: Path, contents: str) -> None:
    """Write *contents* to *path* with private permissions for the current user."""
    ensure_private_dir(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, TOKEN_FILE_MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        restrict_path(path, directory=False)


def prepare_token_store(path: Path) -> None:
    """Create and lock down the token directory before an OAuth code is consumed."""
    ensure_private_dir(path.parent)
    probe = path.parent / ".token-store-write-test"
    try:
        write_secret_file(probe, "ok\n")
        assert_private_file(probe)
        assert_exact_private_file(probe)
    except OSError as exc:
        raise AuthError(f"Cannot write the token store at {path.parent}: {exc}") from exc
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass


def save_tokens(path: Path, tokens: TokenSet) -> None:
    write_secret_file(path, json.dumps(tokens.to_dict(), indent=2) + "\n")
    assert_exact_private_file(path)


def load_tokens(path: Path) -> TokenSet:
    if not path.is_file():
        raise AuthError(
            f"No token file found at {path}. Run `tesla-assistant auth url` and "
            "`tesla-assistant auth exchange --code ...` first."
        )
    assert_private_file(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AuthError(f"Token file {path} is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise AuthError(f"Token file {path} must contain a JSON object.")
    return TokenSet.from_dict(data)


def generate_state() -> str:
    return secrets.token_urlsafe(24)


def build_authorize_url(settings: Settings, *, state: str | None = None) -> dict[str, str]:
    if not settings.client_id:
        raise ConfigError("Missing required environment variable: TESLA_CLIENT_ID")
    if not settings.redirect_uri:
        raise ConfigError("Missing required environment variable: TESLA_REDIRECT_URI")
    state_value = state or generate_state()
    query = {
        "response_type": "code",
        "client_id": settings.client_id,
        "redirect_uri": settings.redirect_uri,
        "scope": settings.scopes,
        "state": state_value,
        "prompt_missing_scopes": "true",
        "require_requested_scopes": "true",
        "show_keypair_step": "true",
    }
    url = f"{AUTHORIZE_URL}?{urllib.parse.urlencode(query)}"
    return {"authorization_url": url, "state": state_value, "redirect_uri": settings.redirect_uri}


def extract_code(code_or_url: str) -> str:
    value = code_or_url.strip()
    if not value:
        raise AuthError("Authorization code is empty.")
    if "://" in value or value.startswith("?") or "code=" in value:
        parsed = urllib.parse.urlparse(value if "://" in value else f"https://callback.local/{value.lstrip('?')}")
        params = urllib.parse.parse_qs(parsed.query)
        if "error" in params:
            description = params.get("error_description", params["error"])[0]
            raise AuthError(f"Tesla authorization failed: {redact_text(description)}")
        codes = params.get("code")
        if not codes or not codes[0]:
            raise AuthError("Callback URL did not contain a code query parameter.")
        return codes[0]
    return value


def exchange_code(
    settings: Settings,
    code_or_url: str,
    *,
    requester: Requester = request,
    now: NowFn = time.time,
) -> TokenSet:
    if not settings.client_id or not settings.client_secret:
        raise ConfigError("TESLA_CLIENT_ID and TESLA_CLIENT_SECRET are required to exchange a code.")
    if not settings.redirect_uri:
        raise ConfigError("Missing required environment variable: TESLA_REDIRECT_URI")
    prepare_token_store(settings.token_file)
    code = extract_code(code_or_url)
    payload = post_form(
        AUTH_TOKEN_URL,
        {
            "grant_type": "authorization_code",
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "code": code,
            "audience": settings.fleet_api_base_url,
            "redirect_uri": settings.redirect_uri,
        },
        requester=requester,
    )
    if not isinstance(payload, dict):
        raise AuthError("Tesla token exchange returned an unexpected response.")
    tokens = TokenSet.from_oauth_response(payload, now=now())
    if not tokens.refresh_token:
        raise AuthError(
            "Tesla did not return a refresh_token. Include the offline_access scope and retry."
        )
    save_tokens(settings.token_file, tokens)
    return tokens


def refresh_tokens(
    settings: Settings,
    tokens: TokenSet,
    *,
    requester: Requester = request,
    now: NowFn = time.time,
) -> TokenSet:
    if not settings.client_id:
        raise ConfigError("Missing required environment variable: TESLA_CLIENT_ID")
    if not tokens.refresh_token:
        raise AuthError("No refresh token is stored. Re-run the OAuth flow.")
    prepare_token_store(settings.token_file)
    fields = {
        "grant_type": "refresh_token",
        "client_id": settings.client_id,
        "refresh_token": tokens.refresh_token,
    }
    if settings.client_secret:
        fields["client_secret"] = settings.client_secret
    payload = post_form(AUTH_TOKEN_URL, fields, requester=requester)
    if not isinstance(payload, dict):
        raise AuthError("Tesla token refresh returned an unexpected response.")
    refreshed = TokenSet.from_oauth_response(
        payload, now=now(), previous_refresh=tokens.refresh_token
    )
    save_tokens(settings.token_file, refreshed)
    return refreshed


def get_valid_tokens(
    settings: Settings,
    *,
    requester: Requester = request,
    now: NowFn = time.time,
) -> TokenSet:
    tokens = load_tokens(settings.token_file)
    if tokens.is_expired(now()):
        tokens = refresh_tokens(settings, tokens, requester=requester, now=now)
    return tokens


def partner_token(
    settings: Settings,
    *,
    requester: Requester = request,
) -> str:
    if not settings.client_id or not settings.client_secret:
        raise ConfigError("TESLA_CLIENT_ID and TESLA_CLIENT_SECRET are required for partner registration.")
    payload = post_form(
        AUTH_TOKEN_URL,
        {
            "grant_type": "client_credentials",
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "audience": settings.fleet_api_base_url,
            "scope": "openid vehicle_device_data vehicle_cmds vehicle_charging_cmds",
        },
        requester=requester,
    )
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise AuthError("Tesla partner token response did not include an access_token.")
    return str(payload["access_token"])


def register_partner(
    settings: Settings,
    *,
    requester: Requester = request,
) -> dict[str, Any]:
    if not settings.domain:
        raise ConfigError("Missing required environment variable: TESLA_DOMAIN")
    domain = settings.domain.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    token = partner_token(settings, requester=requester)
    url = f"{settings.fleet_api_base_url}/api/1/partner_accounts"
    payload = api_request(
        "POST",
        url,
        token=token,
        json_body={"domain": domain},
        requester=requester,
    )
    public_key_url = (
        f"{settings.fleet_api_base_url}/api/1/partner_accounts/public_key"
        f"?domain={urllib.parse.quote(domain)}"
    )
    verification = None
    try:
        verification = api_request("GET", public_key_url, token=token, requester=requester)
    except Exception:
        verification = None
    return {
        "registered": True,
        "domain": domain,
        "region": settings.region,
        "fleet_api_base_url": settings.fleet_api_base_url,
        "response": payload,
        "public_key": verification,
        "public_key_hosting_url": f"https://{domain}/.well-known/appspecific/com.tesla.3p.public-key.pem",
    }
