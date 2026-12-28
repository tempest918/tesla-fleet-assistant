"""Tesla Fleet REST API helpers for status, wake, fleet status, and navigation."""

from __future__ import annotations

import time
from typing import Any, Callable

from tesla_assistant.auth import TokenSet, get_valid_tokens
from tesla_assistant.config import Settings, require_vin
from tesla_assistant.errors import APIError, VehicleAsleepError
from tesla_assistant.http import Requester, api_request, request

NowFn = Callable[[], float]
SleepFn = Callable[[float], None]


class FleetClient:
    def __init__(
        self,
        settings: Settings,
        *,
        requester: Requester = request,
        now: NowFn = time.time,
        sleeper: SleepFn = time.sleep,
        tokens: TokenSet | None = None,
    ) -> None:
        self.settings = settings
        self.requester = requester
        self.now = now
        self.sleeper = sleeper
        self._tokens = tokens

    def tokens(self) -> TokenSet:
        if self._tokens is None or self._tokens.is_expired(self.now()):
            self._tokens = get_valid_tokens(
                self.settings, requester=self.requester, now=self.now
            )
        return self._tokens

    def _url(self, path: str) -> str:
        return f"{self.settings.fleet_api_base_url}{path}"

    def _call(self, method: str, path: str, json_body: Any | None = None) -> Any:
        return api_request(
            method,
            self._url(path),
            token=self.tokens().access_token,
            json_body=json_body,
            requester=self.requester,
        )

    def get_vehicle(self, vin: str) -> dict[str, Any]:
        payload = self._call("GET", f"/api/1/vehicles/{vin}")
        response = _response_object(payload)
        if not isinstance(response, dict):
            raise APIError("Vehicle lookup returned an unexpected payload.")
        return response

    def fleet_status(self, vins: list[str]) -> dict[str, Any]:
        payload = self._call("POST", "/api/1/vehicles/fleet_status", {"vins": vins})
        response = _response_object(payload)
        if not isinstance(response, dict):
            raise APIError("fleet_status returned an unexpected payload.")
        return response

    def wake_up(self, vin: str) -> dict[str, Any]:
        payload = self._call("POST", f"/api/1/vehicles/{vin}/wake_up")
        response = _response_object(payload)
        return response if isinstance(response, dict) else {"result": payload}

    def vehicle_data(self, vin: str) -> dict[str, Any]:
        endpoints = "charge_state%3Bclimate_state%3Bvehicle_state%3Bvehicle_config"
        payload = self._call("GET", f"/api/1/vehicles/{vin}/vehicle_data?endpoints={endpoints}")
        response = _response_object(payload)
        if not isinstance(response, dict):
            raise APIError("vehicle_data returned an unexpected payload.")
        return response

    def vehicle_data_cached(self, vin: str) -> dict[str, Any] | None:
        try:
            payload = self._call("GET", f"/api/1/vehicles/{vin}/vehicle_data_cached")
        except APIError as exc:
            message = str(exc)
            if "(404)" in message or "(412)" in message:
                return None
            raise
        response = _response_object(payload)
        return response if isinstance(response, dict) else None

    def wait_until_online(self, vin: str, *, timeout: float = 60.0, interval: float = 2.0) -> dict[str, Any]:
        deadline = self.now() + timeout
        last = self.get_vehicle(vin)
        while str(last.get("state", "")).lower() != "online":
            if self.now() >= deadline:
                raise APIError(
                    f"Vehicle {vin} did not come online within {int(timeout)} seconds "
                    f"(last state: {last.get('state')!r})."
                )
            self.sleeper(interval)
            last = self.get_vehicle(vin)
        return last

    def status(self, vin: str | None = None, *, wake: bool = False) -> dict[str, Any]:
        resolved = require_vin(self.settings, vin)
        vehicle = self.get_vehicle(resolved)
        state = str(vehicle.get("state") or "unknown")
        woke = False
        if state.lower() != "online":
            if not wake:
                cached = self.vehicle_data_cached(resolved)
                fleet = self._safe_fleet_status(resolved)
                summary = summarize_status(
                    vin=resolved,
                    vehicle=vehicle,
                    data=cached,
                    fleet=fleet,
                    source="cached" if cached else "vehicle",
                    woke=False,
                )
                summary["asleep"] = True
                summary["message"] = (
                    f"Vehicle is {state}. Cached telemetry was returned without waking the car. "
                    "Pass --wake to wake the vehicle and fetch live data."
                )
                return summary
            self.wake_up(resolved)
            vehicle = self.wait_until_online(resolved)
            woke = True
            state = str(vehicle.get("state") or "online")

        data = self.vehicle_data(resolved)
        fleet = self._safe_fleet_status(resolved)
        return summarize_status(
            vin=resolved,
            vehicle=vehicle,
            data=data,
            fleet=fleet,
            source="live",
            woke=woke,
        )

    def fleet_status_for(self, vin: str | None = None) -> dict[str, Any]:
        resolved = require_vin(self.settings, vin)
        fleet = self.fleet_status([resolved])
        vehicle_info = _fleet_vehicle_info(fleet, resolved)
        return {
            "vin": resolved,
            "fleet_status": fleet,
            "firmware_version": vehicle_info.get("firmware_version"),
            "vehicle_command_protocol_required": vehicle_info.get(
                "vehicle_command_protocol_required"
            ),
            "total_number_of_keys": vehicle_info.get("total_number_of_keys"),
        }

    def navigate_destination(
        self,
        *,
        vin: str | None = None,
        destination: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        locale: str = "en-US",
        order: int = 1,
    ) -> dict[str, Any]:
        resolved = require_vin(self.settings, vin)
        if destination and (lat is not None or lon is not None):
            raise APIError("Provide either --destination or --lat/--lon, not both.")
        if lat is not None or lon is not None:
            if lat is None or lon is None:
                raise APIError("GPS navigation requires both --lat and --lon.")
            _validate_coords(lat, lon)
            payload = self._call(
                "POST",
                f"/api/1/vehicles/{resolved}/command/navigation_gps_request",
                {"lat": lat, "lon": lon, "order": order},
            )
            return {
                "vin": resolved,
                "command": "navigation_gps_request",
                "lat": lat,
                "lon": lon,
                "order": order,
                "result": _command_result(payload),
            }
        if not destination or not destination.strip():
            raise APIError("Navigation requires --destination or --lat and --lon.")
        timestamp_ms = int(self.now() * 1000)
        payload = self._call(
            "POST",
            f"/api/1/vehicles/{resolved}/command/navigation_request",
            {
                "type": "share_ext_content_raw",
                "locale": locale,
                "timestamp_ms": timestamp_ms,
                "value": {"android.intent.extra.TEXT": destination.strip()},
            },
        )
        return {
            "vin": resolved,
            "command": "navigation_request",
            "destination": destination.strip(),
            "result": _command_result(payload),
        }

    def navigate_waypoints(
        self,
        waypoints: str,
        *,
        vin: str | None = None,
    ) -> dict[str, Any]:
        resolved = require_vin(self.settings, vin)
        cleaned = _normalize_waypoints(waypoints)
        payload = self._call(
            "POST",
            f"/api/1/vehicles/{resolved}/command/navigation_waypoints_request",
            {"waypoints": cleaned},
        )
        return {
            "vin": resolved,
            "command": "navigation_waypoints_request",
            "waypoints": cleaned,
            "result": _command_result(payload),
        }

    def _safe_fleet_status(self, vin: str) -> dict[str, Any] | None:
        try:
            return self.fleet_status([vin])
        except APIError:
            return None


def summarize_status(
    *,
    vin: str,
    vehicle: dict[str, Any],
    data: dict[str, Any] | None,
    fleet: dict[str, Any] | None,
    source: str,
    woke: bool,
) -> dict[str, Any]:
    charge = (data or {}).get("charge_state") or {}
    climate = (data or {}).get("climate_state") or {}
    vehicle_state = (data or {}).get("vehicle_state") or {}
    fleet_info = _fleet_vehicle_info(fleet or {}, vin)
    firmware = (
        fleet_info.get("firmware_version")
        or vehicle_state.get("car_version")
        or vehicle.get("firmware_version")
    )
    locked = vehicle_state.get("locked")
    return {
        "vin": vin,
        "display_name": vehicle.get("display_name") or (data or {}).get("display_name"),
        "state": vehicle.get("state"),
        "asleep": str(vehicle.get("state") or "").lower() != "online",
        "woke": woke,
        "source": source,
        "battery_level": charge.get("battery_level"),
        "battery_range": charge.get("battery_range"),
        "charging_state": charge.get("charging_state"),
        "charge_limit_soc": charge.get("charge_limit_soc"),
        "locked": locked,
        "inside_temp_c": climate.get("inside_temp"),
        "outside_temp_c": climate.get("outside_temp"),
        "is_climate_on": climate.get("is_climate_on"),
        "firmware_version": firmware,
        "fleet_status": fleet_info or None,
    }


def _response_object(payload: Any) -> Any:
    if isinstance(payload, dict) and "response" in payload:
        return payload["response"]
    return payload


def _command_result(payload: Any) -> Any:
    response = _response_object(payload)
    if isinstance(response, dict) and response.get("result") is False:
        reason = response.get("reason") or "command failed"
        raise APIError(f"Vehicle command failed: {reason}")
    return response


def _fleet_vehicle_info(fleet: dict[str, Any], vin: str) -> dict[str, Any]:
    vehicles = fleet.get("vehicle_info") or fleet.get("vehicles") or {}
    if isinstance(vehicles, dict):
        info = vehicles.get(vin) or vehicles.get(vin.upper()) or {}
        return info if isinstance(info, dict) else {}
    return {}


def _validate_coords(lat: float, lon: float) -> None:
    if not -90 <= lat <= 90:
        raise APIError("Latitude must be between -90 and 90.")
    if not -180 <= lon <= 180:
        raise APIError("Longitude must be between -180 and 180.")


def _normalize_waypoints(waypoints: str) -> str:
    parts = [part.strip() for part in waypoints.split(",") if part.strip()]
    if len(parts) < 1:
        raise APIError("Provide at least one waypoint.")
    normalized = []
    for part in parts:
        if part.startswith("refId:"):
            normalized.append(part)
        else:
            normalized.append(f"refId:{part}")
    if len(normalized) < 2:
        raise APIError(
            "Multi-stop navigation requires at least two waypoints "
            "(comma-separated Google Maps place IDs)."
        )
    return ",".join(normalized)
