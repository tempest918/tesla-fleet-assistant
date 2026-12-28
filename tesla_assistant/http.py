"""Minimal HTTP client used by auth and Fleet REST helpers."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from tesla_assistant.errors import APIError, AuthError
from tesla_assistant.redact import redact_mapping, redact_text

USER_AGENT = "tesla-fleet-assistant/1.0"

Requester = Callable[..., "HttpResponse"]


class HttpResponse:
    def __init__(self, status: int, body: bytes, headers: Mapping[str, str] | None = None) -> None:
        self.status = status
        self.body = body
        self.headers = dict(headers or {})

    def json(self) -> Any:
        if not self.body:
            return None
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise APIError("Tesla API returned a non-JSON response.") from exc

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 30.0,
) -> HttpResponse:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    request_obj = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(request_obj, timeout=timeout) as response:
            return HttpResponse(response.status, response.read(), dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        return HttpResponse(exc.code, body, dict(exc.headers.items()) if exc.headers else {})
    except urllib.error.URLError as exc:
        raise APIError(f"Network error contacting Tesla: {redact_text(str(exc.reason))}") from exc


def post_form(url: str, fields: Mapping[str, str], *, requester: Requester = request) -> Any:
    encoded = urllib.parse.urlencode(fields).encode("utf-8")
    response = requester(
        "POST",
        url,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=encoded,
    )
    payload = _decode_payload(response)
    if response.status >= 400:
        raise AuthError(_format_oauth_error(response.status, payload))
    return payload


def api_request(
    method: str,
    url: str,
    *,
    token: str,
    json_body: Any | None = None,
    requester: Requester = request,
    timeout: float = 30.0,
) -> Any:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    response = requester(method, url, headers=headers, data=data, timeout=timeout)
    payload = _decode_payload(response)
    if response.status >= 400:
        raise APIError(_format_api_error(response.status, payload, url))
    return payload


def _decode_payload(response: HttpResponse) -> Any:
    if not response.body:
        return None
    try:
        return response.json()
    except APIError:
        return {"raw": redact_text(response.text())}


def _format_oauth_error(status: int, payload: Any) -> str:
    if isinstance(payload, dict):
        error = payload.get("error") or payload.get("error_description") or payload
        return f"Tesla OAuth request failed ({status}): {redact_text(str(redact_mapping(error)))}"
    return f"Tesla OAuth request failed ({status})."


def _format_api_error(status: int, payload: Any, url: str) -> str:
    path = urllib.parse.urlparse(url).path
    detail = ""
    if isinstance(payload, dict):
        detail = (
            payload.get("error_description")
            or payload.get("error")
            or payload.get("response")
            or ""
        )
        if isinstance(detail, dict):
            detail = detail.get("reason") or json.dumps(redact_mapping(detail))
    detail_text = redact_text(str(detail)).strip()
    if detail_text:
        return f"Fleet API {path} failed ({status}): {detail_text}"
    return f"Fleet API {path} failed ({status})."
