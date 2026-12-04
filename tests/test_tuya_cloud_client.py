"""Tests for the Tuya IoT Platform client (api/tuya_cloud_client.py).

The HTTP layer is replaced by a fake session that answers requests from a
script, so the tests cover signing, token handling, error codes and the
fallbacks between API versions without network access.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest

from custom_components.kkt_kolbe.api.api_exceptions import TuyaAPIError
from custom_components.kkt_kolbe.api.api_exceptions import TuyaAuthenticationError
from custom_components.kkt_kolbe.api.api_exceptions import TuyaDeviceNotFoundError
from custom_components.kkt_kolbe.api.api_exceptions import TuyaRateLimitError
from custom_components.kkt_kolbe.api.tuya_cloud_client import QUOTA_RETRY_AFTER
from custom_components.kkt_kolbe.api.tuya_cloud_client import TOKEN_PATH
from custom_components.kkt_kolbe.api.tuya_cloud_client import TuyaCloudClient

ENDPOINT = "https://openapi.tuyaeu.com"
DEVICE_ID = "bf735dfe2ad64fba7cpyhn"


def ok(result: Any) -> dict[str, Any]:
    return {"success": True, "result": result}


def fail(code: int, msg: str = "error") -> dict[str, Any]:
    return {"success": False, "code": code, "msg": msg}


TOKEN_OK = ok({"access_token": "token-1", "expire_time": 7200})


class _Response:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def json(self) -> Any:
        return self._payload


class FakeSession:
    """Answers each request with the next scripted reply for its path."""

    closed = False

    def __init__(self, replies: dict[str, list[Any]]) -> None:
        self.replies = {path: list(answers) for path, answers in replies.items()}
        self.calls: list[tuple[str, str, dict[str, str], str]] = []

    def request(self, method: str, url: str, *, headers: dict[str, str], data: str) -> _Response:
        path = url.removeprefix(ENDPOINT)
        self.calls.append((method, path, headers, data))
        answers = self.replies.get(path)
        if not answers:
            raise AssertionError(f"Unexpected request {method} {path}")
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)

    def paths(self) -> list[str]:
        return [path for _, path, _, _ in self.calls]


@pytest.fixture(autouse=True)
def no_rate_limit_wait() -> Any:
    """The client waits ≥ 0.5 s between requests; tests don't."""
    with patch("custom_components.kkt_kolbe.api.tuya_cloud_client.asyncio.sleep"):
        yield


def make_client(replies: dict[str, list[Any]]) -> tuple[TuyaCloudClient, FakeSession]:
    session = FakeSession(replies)
    client = TuyaCloudClient("client_id_123", "secret_456", ENDPOINT, session=session)  # type: ignore[arg-type]
    return client, session


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------


def _expected_sign(payload: str) -> str:
    return hmac.new(b"secret_456", payload.encode(), hashlib.sha256).hexdigest().upper()


def test_token_request_signature_uses_nonce_and_no_token() -> None:
    """Token request: sign(client_id + t + nonce + stringToSign)."""
    client, _ = make_client({})
    headers = client._build_headers("GET", f"{ENDPOINT}{TOKEN_PATH}")
    assert "access_token" not in headers
    string_to_sign = f"GET\n{hashlib.sha256(b'').hexdigest()}\n\n{TOKEN_PATH}"
    assert headers["sign"] == _expected_sign("client_id_123" + headers["t"] + headers["nonce"] + string_to_sign)


def test_api_request_signature_includes_token() -> None:
    """Business request: sign(client_id + access_token + t + stringToSign), with body hash."""
    client, _ = make_client({})
    client._access_token = "token-1"
    body = json.dumps({"commands": [{"code": "switch", "value": True}]})
    path = f"/v1.0/devices/{DEVICE_ID}/commands"
    headers = client._build_headers("POST", f"{ENDPOINT}{path}", body)
    assert headers["access_token"] == "token-1"
    assert "nonce" not in headers
    assert headers["Content-Type"] == "application/json"
    string_to_sign = f"POST\n{hashlib.sha256(body.encode()).hexdigest()}\n\n{path}"
    assert headers["sign"] == _expected_sign("client_id_123" + "token-1" + headers["t"] + string_to_sign)


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


async def test_authenticate_stores_token() -> None:
    client, session = make_client({TOKEN_PATH: [TOKEN_OK]})
    assert await client.authenticate() == "token-1"
    assert session.paths() == [TOKEN_PATH]


async def test_authenticate_without_token_in_response() -> None:
    client, _ = make_client({TOKEN_PATH: [ok({})]})
    with pytest.raises(TuyaAuthenticationError):
        await client.authenticate()


async def test_token_renewal_is_signed_as_token_request() -> None:
    """Renewing while an old token is set must not sign with the old token (→ 1004)."""
    client, session = make_client({TOKEN_PATH: [TOKEN_OK]})
    client._access_token = "old-token"
    await client.authenticate()
    _, _, headers, _ = session.calls[0]
    assert "access_token" not in headers
    assert "nonce" in headers


async def test_token_is_renewed_shortly_before_expiry() -> None:
    """Five minutes before expiry a new token is fetched before the next request."""
    client, session = make_client({TOKEN_PATH: [ok({"access_token": "token-2", "expire_time": 7200})]})
    client._access_token = "token-1"
    client._token_expires_at = 0
    await client._ensure_authenticated()
    assert client._access_token == "token-2"
    assert session.paths() == [TOKEN_PATH]


@pytest.mark.parametrize("code", [1010, 1011, 1012])
async def test_expired_token_is_renewed_and_request_repeated(code: int) -> None:
    """1010 expired / 1011 invalid / 1012 status invalid: renew once, no reauth."""
    status_path = f"/v1.0/devices/{DEVICE_ID}/status"
    client, session = make_client(
        {
            f"/v2.0/cloud/thing/{DEVICE_ID}/shadow/properties": [
                fail(code, "token is expired"),
                ok({"properties": []}),
            ],
            TOKEN_PATH: [ok({"access_token": "token-2", "expire_time": 7200})],
        }
    )
    client._access_token = "token-1"
    client._token_expires_at = 10**12
    assert await client.get_device_status(DEVICE_ID) == []
    assert session.paths() == [
        f"/v2.0/cloud/thing/{DEVICE_ID}/shadow/properties",
        TOKEN_PATH,
        f"/v2.0/cloud/thing/{DEVICE_ID}/shadow/properties",
    ]
    assert status_path not in session.paths()
    _, _, headers, _ = session.calls[-1]
    assert headers["access_token"] == "token-2"


async def test_token_rejected_again_after_renewal_is_auth_error() -> None:
    path = f"/v2.0/cloud/thing/{DEVICE_ID}/shadow/properties"
    client, _ = make_client({path: [fail(1010), fail(1010)], TOKEN_PATH: [TOKEN_OK]})
    client._access_token = "token-1"
    client._token_expires_at = 10**12
    with pytest.raises(TuyaAuthenticationError):
        await client.get_device_status(DEVICE_ID)


# ---------------------------------------------------------------------------
# Error codes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", [1001, 1004, 1005])
async def test_credential_errors(code: int) -> None:
    """Wrong secret, wrong client id and a bad signature need new credentials."""
    client, _ = make_client({TOKEN_PATH: [fail(code)]})
    with pytest.raises(TuyaAuthenticationError):
        await client.authenticate()


@pytest.mark.parametrize("code", [1110, 1113, 1199])
async def test_rate_limit_codes_back_off(code: int) -> None:
    client, _ = make_client({TOKEN_PATH: [fail(code, "your requests are too frequent")]})
    with pytest.raises(TuyaRateLimitError) as err:
        await client.authenticate()
    assert err.value.retry_after == 5
    assert client._rate_limit_backoff == 5


async def test_rate_limit_backoff_doubles_and_resets() -> None:
    client, _ = make_client({TOKEN_PATH: [fail(1199), fail(1199), TOKEN_OK]})
    for expected in (5, 10):
        with pytest.raises(TuyaRateLimitError) as err:
            await client.authenticate()
        assert err.value.retry_after == expected
    await client.authenticate()
    assert client._rate_limit_backoff == 0


@pytest.mark.parametrize("code", [28841004, 28841104])
async def test_quota_exhausted_pauses_an_hour(code: int) -> None:
    client, _ = make_client({TOKEN_PATH: [fail(code, "API quota is exhausted")]})
    with pytest.raises(TuyaRateLimitError) as err:
        await client.authenticate()
    assert err.value.retry_after == QUOTA_RETRY_AFTER


async def test_other_error_codes_are_api_errors() -> None:
    client, _ = make_client({TOKEN_PATH: [fail(1106, "permission deny")]})
    with pytest.raises(TuyaAPIError) as err:
        await client.authenticate()
    assert not isinstance(err.value, (TuyaAuthenticationError, TuyaRateLimitError))
    assert err.value.error_code == 1106


async def test_http_errors_become_api_errors() -> None:
    client, _ = make_client({TOKEN_PATH: [aiohttp.ClientConnectionError("offline")]})
    with pytest.raises(TuyaAPIError, match="HTTP request failed"):
        await client.authenticate()


# ---------------------------------------------------------------------------
# API version fallbacks
# ---------------------------------------------------------------------------


def authenticated(replies: dict[str, list[Any]]) -> tuple[TuyaCloudClient, FakeSession]:
    client, session = make_client(replies)
    client._access_token = "token-1"
    client._token_expires_at = 10**12
    return client, session


async def test_device_list_v2_is_normalized() -> None:
    client, _ = authenticated(
        {
            "/v2.0/cloud/thing/device?page_size=20": [
                ok([{"id": DEVICE_ID, "localKey": "abc", "productId": "p1", "isOnline": True, "icon": "x.png"}])
            ]
        }
    )
    [device] = await client.get_device_list()
    assert device["id"] == DEVICE_ID
    assert device["local_key"] == "abc"
    assert device["product_id"] == "p1"
    assert device["online"] is True
    assert device["icon"] == "x.png"


async def test_device_list_falls_back_to_v1() -> None:
    client, session = authenticated(
        {
            "/v2.0/cloud/thing/device?page_size=20": [fail(1106, "permission deny")],
            "/v1.0/devices": [ok([{"id": DEVICE_ID, "local_key": "abc"}])],
        }
    )
    assert await client.get_device_list() == [{"id": DEVICE_ID, "local_key": "abc"}]
    assert session.paths()[-1] == "/v1.0/devices"


@pytest.mark.parametrize("error", [fail(1199), fail(1004)])
async def test_no_fallback_on_rate_limit_or_credentials(error: dict[str, Any]) -> None:
    """The other API version would fail the same way and only cost requests."""
    client, session = authenticated({"/v2.0/cloud/thing/device?page_size=20": [error]})
    with pytest.raises((TuyaRateLimitError, TuyaAuthenticationError)):
        await client.get_device_list()
    assert session.paths() == ["/v2.0/cloud/thing/device?page_size=20"]


async def test_device_status_v1_fallback_and_not_found() -> None:
    client, _ = authenticated(
        {
            f"/v2.0/cloud/thing/{DEVICE_ID}/shadow/properties": [fail(1106), fail(1106)],
            f"/v1.0/devices/{DEVICE_ID}/status": [
                ok([{"code": "switch", "value": True}]),
                fail(2001, "device not found"),
            ],
        }
    )
    assert await client.get_device_status(DEVICE_ID) == [{"code": "switch", "value": True}]
    with pytest.raises(TuyaDeviceNotFoundError):
        await client.get_device_status(DEVICE_ID)


async def test_device_details_v1_then_v2() -> None:
    client, _ = authenticated(
        {
            f"/v1.0/devices/{DEVICE_ID}": [ok({"id": DEVICE_ID, "local_key": "k1"}), fail(1106)],
            f"/v2.0/cloud/thing/{DEVICE_ID}": [ok({"id": DEVICE_ID, "localKey": "k2", "productId": "p"})],
        }
    )
    assert (await client.get_device_details(DEVICE_ID))["local_key"] == "k1"
    details = await client.get_device_details(DEVICE_ID)
    assert details["local_key"] == "k2"
    assert details["product_id"] == "p"


async def test_device_properties_from_things_model() -> None:
    model = {"services": [{"properties": [{"code": "switch", "abilityId": 1, "typeSpec": {"type": "bool"}}]}]}
    client, _ = authenticated(
        {f"/v2.0/cloud/thing/{DEVICE_ID}/model": [ok({"category": "yyj", "model": json.dumps(model)})]}
    )
    result = await client.get_device_properties(DEVICE_ID)
    assert result["category"] == "yyj"
    assert result["functions"] == [{"code": "switch", "type": "bool", "values": '{"type": "bool"}', "dp_id": 1}]


async def test_send_dp_commands_falls_back_to_standard_api() -> None:
    client, session = authenticated(
        {
            f"/v1.0/iot-03/devices/{DEVICE_ID}/commands": [fail(2008, "command or value not support")],
            f"/v1.0/devices/{DEVICE_ID}/commands": [ok(True)],
        }
    )
    assert await client.send_dp_commands(DEVICE_ID, {"1": True}) is True
    _, _, _, body = session.calls[-1]
    assert json.loads(body) == {"commands": [{"code": "1", "value": True}]}


async def test_send_dp_commands_reports_rate_limit() -> None:
    """A rate limit is raised (with retry_after) instead of a silent False."""
    client, session = authenticated({f"/v1.0/iot-03/devices/{DEVICE_ID}/commands": [fail(1199)]})
    with pytest.raises(TuyaRateLimitError):
        await client.send_dp_commands(DEVICE_ID, {"1": True})
    assert len(session.calls) == 1


async def test_send_commands_failure_returns_false() -> None:
    client, _ = authenticated({f"/v1.0/devices/{DEVICE_ID}/commands": [fail(2008)]})
    assert await client.send_commands(DEVICE_ID, [{"code": "switch", "value": True}]) is False
