from __future__ import annotations

import json

import pytest

from tesla_assistant.api import FleetClient
from tesla_assistant.errors import APIError
from tests.conftest import VIN, FakeRequester


def _vehicle(state="online"):
    return {"response": {"vin": VIN, "state": state, "display_name": "Roadster"}}


def _live_data():
    return {
        "response": {
            "charge_state": {
                "battery_level": 72,
                "battery_range": 210.5,
                "charging_state": "Disconnected",
                "charge_limit_soc": 80,
            },
            "climate_state": {
                "inside_temp": 21.0,
                "outside_temp": 12.5,
                "is_climate_on": False,
            },
            "vehicle_state": {"locked": True, "car_version": "2025.44.1"},
        }
    }


def _fleet():
    return {
        "response": {
            "vehicle_info": {
                VIN: {
                    "firmware_version": "2025.44.1",
                    "vehicle_command_protocol_required": True,
                    "total_number_of_keys": 4,
                }
            }
        }
    }


def test_status_online_reads_live_data_without_waking(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, _vehicle("online"))
    requester.queue(200, _live_data())
    requester.queue(200, _fleet())
    client = FleetClient(settings, requester=requester, now=lambda: 1_000.0)
    result = client.status()
    assert result["battery_level"] == 72
    assert result["charging_state"] == "Disconnected"
    assert result["locked"] is True
    assert result["inside_temp_c"] == 21.0
    assert result["outside_temp_c"] == 12.5
    assert result["firmware_version"] == "2025.44.1"
    assert result["source"] == "live"
    methods_urls = [(c["method"], c["url"]) for c in requester.calls]
    assert methods_urls[0][0] == "GET"
    assert methods_urls[0][1].endswith(f"/api/1/vehicles/{VIN}")
    assert all("/wake_up" not in url for _, url in methods_urls)


def test_status_asleep_uses_cached_data_by_default(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, _vehicle("asleep"))
    requester.queue(200, _live_data())
    requester.queue(200, _fleet())
    client = FleetClient(settings, requester=requester, now=lambda: 1_000.0)
    result = client.status()
    assert result["asleep"] is True
    assert result["source"] == "cached"
    assert result["battery_level"] == 72
    urls = [c["url"] for c in requester.calls]
    assert any(url.endswith("/vehicle_data_cached") for url in urls)
    assert all("/wake_up" not in url for url in urls)
    assert all(not url.endswith("/vehicle_data") for url in urls)


def test_status_wake_flag_wakes_vehicle(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, _vehicle("asleep"))
    requester.queue(200, {"response": {"state": "online"}})
    requester.queue(200, _vehicle("online"))
    requester.queue(200, _live_data())
    requester.queue(200, _fleet())
    sleeps = []
    client = FleetClient(
        settings,
        requester=requester,
        now=lambda: 1_000.0,
        sleeper=lambda seconds: sleeps.append(seconds),
    )
    result = client.status(wake=True)
    assert result["woke"] is True
    assert result["source"] == "live"
    urls = [c["url"] for c in requester.calls]
    assert any(url.endswith("/wake_up") for url in urls)


def test_fleet_status_endpoint(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, _fleet())
    client = FleetClient(settings, requester=requester, now=lambda: 1_000.0)
    result = client.fleet_status_for()
    assert result["firmware_version"] == "2025.44.1"
    call = requester.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/1/vehicles/fleet_status")
    assert json.loads(call["data"].decode("utf-8")) == {"vins": [VIN]}


def test_navigation_request_sends_destination(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, {"response": {"result": True, "reason": ""}})
    client = FleetClient(settings, requester=requester, now=lambda: 1_700_000_000.0)
    result = client.navigate_destination(destination="1 Tesla Road, Austin, TX")
    assert result["command"] == "navigation_request"
    call = requester.calls[0]
    assert call["url"].endswith("/command/navigation_request")
    body = json.loads(call["data"].decode("utf-8"))
    assert body["type"] == "share_ext_content_raw"
    assert body["value"]["android.intent.extra.TEXT"] == "1 Tesla Road, Austin, TX"
    assert body["timestamp_ms"] == 1_700_000_000_000


def test_navigation_gps_request(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, {"response": {"result": True, "reason": ""}})
    client = FleetClient(settings, requester=requester, now=lambda: 1.0)
    result = client.navigate_destination(lat=30.2672, lon=-97.7431)
    assert result["command"] == "navigation_gps_request"
    body = json.loads(requester.calls[0]["data"].decode("utf-8"))
    assert body == {"lat": 30.2672, "lon": -97.7431, "order": 1}


def test_navigation_waypoints_request(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, {"response": {"result": True, "reason": ""}})
    client = FleetClient(settings, requester=requester, now=lambda: 1.0)
    result = client.navigate_waypoints("ChIJaaa,refId:ChIJbbb")
    assert result["waypoints"] == "refId:ChIJaaa,refId:ChIJbbb"
    call = requester.calls[0]
    assert call["url"].endswith("/command/navigation_waypoints_request")
    assert json.loads(call["data"].decode("utf-8"))["waypoints"] == result["waypoints"]


def test_navigation_requires_destination_or_coords(settings, stored_tokens):
    client = FleetClient(settings, requester=FakeRequester(), now=lambda: 1.0)
    with pytest.raises(APIError, match="--destination"):
        client.navigate_destination()


def test_command_failure_raises(settings, stored_tokens):
    requester = FakeRequester()
    requester.queue(200, {"response": {"result": False, "reason": "car_in_motion"}})
    client = FleetClient(settings, requester=requester, now=lambda: 1.0)
    with pytest.raises(APIError, match="car_in_motion"):
        client.navigate_destination(destination="Home")
