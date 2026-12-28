"""Environment-driven configuration for the Tesla Fleet Assistant."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from tesla_assistant.errors import ConfigError

AUTH_TOKEN_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
AUTHORIZE_URL = "https://auth.tesla.com/oauth2/v3/authorize"

REGION_BASE_URLS = {
    "na": "https://fleet-api.prd.na.vn.cloud.tesla.com",
    "eu": "https://fleet-api.prd.eu.vn.cloud.tesla.com",
    "cn": "https://fleet-api.prd.cn.vn.cloud.tesla.cn",
}

DEFAULT_SCOPES = (
    "openid offline_access user_data vehicle_device_data "
    "vehicle_location vehicle_cmds vehicle_charging_cmds"
)

DEFAULT_TOKEN_FILE = "~/.config/tesla-fleet-assistant/tokens.json"
DEFAULT_PRIVATE_KEY_PATH = "./secrets/private-key.pem"
DEFAULT_CACHE_FILE = "~/.config/tesla-fleet-assistant/session-cache.json"


def _expand(path: str) -> Path:
    return Path(path).expanduser()


def load_dotenv(path: str | Path = ".env") -> None:
    """Load KEY=VALUE pairs from a local .env file without overriding the environment."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def resolve_region(region: str | None) -> tuple[str, str]:
    """Return (region_code, fleet_api_base_url) for NA, EU, or CN."""
    raw = (region or os.environ.get("TESLA_REGION") or "na").strip()
    if raw.startswith("https://"):
        base = raw.rstrip("/")
        for code, url in REGION_BASE_URLS.items():
            if url == base:
                return code, url
        return "custom", base
    code = raw.lower()
    aliases = {
        "na": "na",
        "us": "na",
        "north_america": "na",
        "eu": "eu",
        "emea": "eu",
        "europe": "eu",
        "cn": "cn",
        "china": "cn",
    }
    resolved = aliases.get(code)
    if resolved is None:
        raise ConfigError(
            "TESLA_REGION must be one of: na, eu, cn "
            "(or a Fleet API base URL). "
            f"Received: {raw!r}"
        )
    return resolved, REGION_BASE_URLS[resolved]


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    redirect_uri: str
    domain: str
    vin: str
    region: str
    fleet_api_base_url: str
    private_key_path: Path
    token_file: Path
    cache_file: Path
    scopes: str
    command_timeout: float
    connect_timeout: float

    @property
    def tesla_control_bin(self) -> str:
        return os.environ.get("TESLA_CONTROL_BIN", "tesla-control")


def _require(name: str, value: str | None) -> str:
    if value is None or not str(value).strip():
        raise ConfigError(f"Missing required environment variable: {name}")
    return str(value).strip()


def load_settings(*, require_client: bool = False, require_vin: bool = False) -> Settings:
    """Load settings from the environment (and an optional .env file)."""
    load_dotenv()
    region, base_url = resolve_region(os.environ.get("TESLA_REGION"))
    client_id = os.environ.get("TESLA_CLIENT_ID", "").strip()
    client_secret = os.environ.get("TESLA_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get("TESLA_REDIRECT_URI", "").strip()
    domain = os.environ.get("TESLA_DOMAIN", "").strip()
    vin = os.environ.get("TESLA_VIN", "").strip()

    if require_client:
        client_id = _require("TESLA_CLIENT_ID", client_id)
        client_secret = _require("TESLA_CLIENT_SECRET", client_secret)

    if require_vin:
        vin = _require("TESLA_VIN", vin)

    token_file = _expand(os.environ.get("TESLA_TOKEN_FILE", DEFAULT_TOKEN_FILE))
    private_key_path = _expand(
        os.environ.get("TESLA_PRIVATE_KEY_PATH", DEFAULT_PRIVATE_KEY_PATH)
    )
    cache_file = _expand(os.environ.get("TESLA_CACHE_FILE", DEFAULT_CACHE_FILE))

    try:
        command_timeout = float(os.environ.get("TESLA_COMMAND_TIMEOUT", "45"))
        connect_timeout = float(os.environ.get("TESLA_CONNECT_TIMEOUT", "30"))
    except ValueError as exc:
        raise ConfigError("TESLA_COMMAND_TIMEOUT and TESLA_CONNECT_TIMEOUT must be numbers") from exc

    return Settings(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        domain=domain,
        vin=vin,
        region=region,
        fleet_api_base_url=base_url,
        private_key_path=private_key_path,
        token_file=token_file,
        cache_file=cache_file,
        scopes=os.environ.get("TESLA_SCOPES", DEFAULT_SCOPES).strip() or DEFAULT_SCOPES,
        command_timeout=command_timeout,
        connect_timeout=connect_timeout,
    )


def require_vin(settings: Settings, vin: str | None) -> str:
    resolved = (vin or settings.vin or "").strip()
    if not resolved:
        raise ConfigError("A VIN is required. Pass --vin or set TESLA_VIN.")
    if len(resolved) != 17:
        raise ConfigError(f"VIN must be 17 characters, got {len(resolved)}.")
    return resolved.upper()
