"""Tests for the KKT Kolbe config flow, options flow and entry migration.

Every flow result is also checked for complete translations by the autouse
fixture in conftest.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import probatio as vol
import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.const import GLOBAL_API_STORAGE_KEY
from custom_components.kkt_kolbe.smart_discovery import SmartDiscoveryResult

FLOWS = "custom_components.kkt_kolbe.flows"
FLOW_CLASS = "custom_components.kkt_kolbe.config_flow.KKTKolbeConfigFlow"

HERMES_ID = "bf735dfe2ad64fba7cpyhn"
NEW_ID = "bfnewdevice0000000000x"
LOCAL_KEY = "1234567890abcdef"
API_CREDENTIALS = {
    "client_id": "existing_client_id_123",
    "client_secret": "existing_client_secret_1234567890",
    "endpoint": "https://openapi.tuyaeu.com",
}


@pytest.fixture
def no_setup() -> Generator[AsyncMock]:
    """Keep created and reloaded entries from running the real setup."""
    with (
        patch("custom_components.kkt_kolbe.async_setup_entry", return_value=True) as setup,
        patch("custom_components.kkt_kolbe.async_unload_entry", return_value=True),
    ):
        yield setup


@pytest.fixture
def connection_ok() -> Generator[AsyncMock]:
    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=True) as test:
        yield test


@pytest.fixture
def stored_api(hass: HomeAssistant) -> dict[str, str]:
    hass.data[GLOBAL_API_STORAGE_KEY] = dict(API_CREDENTIALS)
    return API_CREDENTIALS


def _device_entry(**data: Any) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="HERMES & STYLE",
        unique_id=data.get("device_id", HERMES_ID),
        version=2,
        minor_version=2,
        data={
            "device_id": HERMES_ID,
            "ip_address": "192.168.1.100",
            "local_key": LOCAL_KEY,
            "integration_mode": "manual",
            "device_type": "hermes_style_hood",
            "product_name": "ypaixllljc2dcpae",
            **data,
        },
        options={"enable_advanced_entities": True, "disable_fan_auto_start": True},
    )


async def _start(hass: HomeAssistant, menu_option: str | None = None) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    if menu_option is None:
        return result
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": menu_option})


async def _finish_progress(hass: HomeAssistant, result: dict[str, Any]) -> dict[str, Any]:
    """Let a progress task finish and continue to the step after it."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(result["flow_id"])


def _schema_default(result: dict[str, Any], field: str) -> Any:
    """Default of a form field; None when it has none."""
    for key in result["data_schema"].schema:
        if str(key) == field:
            default = key.default() if callable(key.default) else key.default
            return None if default is vol.UNDEFINED else default
    raise KeyError(field)


def _select_options(result: dict[str, Any], field: str) -> list[dict[str, str]]:
    for key, value in result["data_schema"].schema.items():
        if str(key) == field:
            return list(value.config["options"])
    raise KeyError(field)


# ----------------------------------------------------------------------
# Start
# ----------------------------------------------------------------------


async def test_user_step_is_a_menu(hass: HomeAssistant) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["smartlife", "smart_discovery", "discovery", "manual", "api_only"]


# ----------------------------------------------------------------------
# Manual setup and local key
# ----------------------------------------------------------------------


async def test_manual_setup_creates_entry(hass: HomeAssistant, no_setup: AsyncMock, connection_ok: AsyncMock) -> None:
    result = await _start(hass, "manual")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"ip_address": "192.168.1.50", "device_id": NEW_ID, "device_type": "hermes_style_hood"},
    )
    assert result["step_id"] == "authentication"
    assert result["description_placeholders"]["ip_address"] == "192.168.1.50"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"local_key": LOCAL_KEY, "test_connection": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    connection_ok.assert_awaited_once_with("192.168.1.50", NEW_ID, LOCAL_KEY)
    entry = result["result"]
    assert entry.unique_id == NEW_ID
    assert entry.data == {
        "device_id": NEW_ID,
        "device_type": "hermes_style_hood",
        "product_name": "ypaixllljc2dcpae",
        "product_id": None,
        "integration_mode": "manual",
        "icon_url": None,
        "ip_address": "192.168.1.50",
        "local_key": LOCAL_KEY,
    }
    assert entry.options == {"enable_advanced_entities": True, "disable_fan_auto_start": True}
    assert (entry.version, entry.minor_version) == (3, 1)


async def test_manual_setup_with_stored_api_credentials_is_hybrid(
    hass: HomeAssistant, no_setup: AsyncMock, connection_ok: AsyncMock, stored_api: dict[str, str]
) -> None:
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.50", "device_id": NEW_ID, "device_type": "default_hood"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": LOCAL_KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["integration_mode"] == "hybrid"
    assert result["data"]["api_enabled"] is True
    assert result["data"]["api_client_id"] == stored_api["client_id"]
    assert result["data"]["api_client_secret"] == stored_api["client_secret"]


async def test_manual_setup_validates_input(hass: HomeAssistant) -> None:
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1", "device_id": "short", "device_type": "default_hood"}
    )
    assert result["step_id"] == "manual"
    assert result["errors"] == {"ip_address": "invalid_ip", "device_id": "invalid_device_id"}
    # What was typed stays in the form
    suggested = {str(key): (key.description or {}).get("suggested_value") for key in result["data_schema"].schema}
    assert suggested["device_id"] == "short"


async def test_authentication_errors(hass: HomeAssistant) -> None:
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.50", "device_id": NEW_ID, "device_type": "default_hood"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": "short"})
    assert result["errors"] == {"local_key": "invalid_local_key"}

    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=False):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": LOCAL_KEY})
    assert result["errors"] == {"base": "invalid_auth"}
    # The key is kept so the user does not have to type it again
    assert _schema_default(result, "local_key") == LOCAL_KEY


async def test_authentication_without_connection_test(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.50", "device_id": NEW_ID, "device_type": "default_hood"}
    )
    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=False) as test:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"local_key": LOCAL_KEY, "test_connection": False}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    test.assert_not_awaited()


async def test_manual_setup_aborts_for_configured_device(hass: HomeAssistant, connection_ok: AsyncMock) -> None:
    _device_entry().add_to_hass(hass)
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.50", "device_id": HERMES_ID, "device_type": "default_hood"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": LOCAL_KEY})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# ----------------------------------------------------------------------
# Local discovery
# ----------------------------------------------------------------------


@pytest.fixture
def udp_listener() -> Generator[dict[str, dict[str, Any]]]:
    """Devices the UDP listener has seen; the scan waits for an event."""
    seen: dict[str, dict[str, Any]] = {}
    with (
        patch(f"{FLOWS}.local.async_start_discovery", new_callable=AsyncMock),
        patch(f"{FLOWS}.local.get_discovered_devices", side_effect=lambda: dict(seen)),
        patch(f"{FLOWS}.local.LOCAL_SCAN_SECONDS", 0),
    ):
        yield seen


async def test_discovery_shows_progress_then_devices(
    hass: HomeAssistant, udp_listener: dict[str, dict[str, Any]], no_setup: AsyncMock, connection_ok: AsyncMock
) -> None:
    release = asyncio.Event()
    scan_started = asyncio.Event()

    async def slow_start(_hass: HomeAssistant) -> None:
        scan_started.set()
        await release.wait()

    _device_entry().add_to_hass(hass)  # configured devices are not offered again
    udp_listener[HERMES_ID] = {"ip": "192.168.1.100"}
    udp_listener[NEW_ID] = {"ip": "192.168.1.51", "name": NEW_ID}

    with patch(f"{FLOWS}.local.async_start_discovery", side_effect=slow_start):
        result = await _start(hass, "discovery")
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        assert result["progress_action"] == "local_scan"
        await scan_started.wait()
        release.set()
        result = await _finish_progress(hass, result)

    assert result["step_id"] == "discovery_select"
    assert result["description_placeholders"] == {"found_devices": "1"}
    options = _select_options(result, "selected_device")
    assert [option["value"] for option in options] == [NEW_ID]
    assert options[0]["label"] == f"KKT Kolbe {NEW_ID[:8]} (192.168.1.51)"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_device": NEW_ID})
    assert result["step_id"] == "authentication"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": LOCAL_KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["ip_address"] == "192.168.1.51"


async def test_discovery_nothing_found_offers_retry_and_manual(
    hass: HomeAssistant, udp_listener: dict[str, dict[str, Any]]
) -> None:
    result = await _start(hass, "discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "discovery_none"
    assert result["menu_options"] == ["discovery_retry", "manual"]

    udp_listener[NEW_ID] = {"ip": "192.168.1.51"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "discovery_retry"})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["step_id"] == "discovery_select"

    result = await _start(hass, "discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["step_id"] == "discovery_select"


async def test_discovery_failure_is_nothing_found(hass: HomeAssistant, udp_listener: dict[str, Any]) -> None:
    with patch(f"{FLOWS}.local.async_start_discovery", side_effect=OSError("port 6667 in use")):
        result = await _start(hass, "discovery")
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            result = await _finish_progress(hass, result)
    assert result["step_id"] == "discovery_none"


# ----------------------------------------------------------------------
# Smart discovery
# ----------------------------------------------------------------------


def _smart_result(device_id: str, *, ready: bool, local_key: str | None = None, **kwargs: Any) -> SmartDiscoveryResult:
    return SmartDiscoveryResult(
        device_id=device_id,
        name=kwargs.pop("name", "KKT Hood"),
        ip_address=kwargs.pop("ip_address", "192.168.1.60"),
        local_key=local_key,
        product_name=kwargs.pop("product_name", "ypaixllljc2dcpae"),
        device_type=kwargs.pop("device_type", "hermes_style_hood"),
        discovered_via="local+api" if local_key else "local",
        api_enriched=local_key is not None,
        ready_to_add=ready,
        friendly_type=kwargs.pop("friendly_type", "HERMES & STYLE"),
    )


@pytest.fixture
def smart_discovery() -> Generator[AsyncMock]:
    discover = AsyncMock(return_value={})
    with patch(f"{FLOWS}.local.SmartDiscovery") as smart_discovery_class:
        smart_discovery_class.return_value.async_discover = discover
        yield discover


async def test_smart_discovery_ready_device_is_added_directly(
    hass: HomeAssistant, smart_discovery: AsyncMock, no_setup: AsyncMock, stored_api: dict[str, str]
) -> None:
    smart_discovery.return_value = {
        NEW_ID: _smart_result(NEW_ID, ready=True, local_key=LOCAL_KEY),
        HERMES_ID: _smart_result(HERMES_ID, ready=False, ip_address="192.168.1.61"),
    }
    result = await _start(hass, "smart_discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)

    assert result["step_id"] == "smart_discovery_select"
    assert result["description_placeholders"] == {"found_count": "2", "ready_count": "1"}
    # Ready devices first
    assert [option["value"] for option in _select_options(result, "selected_device")] == [NEW_ID, HERMES_ID]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_device": NEW_ID})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["local_key"] == LOCAL_KEY
    assert result["data"]["ip_address"] == "192.168.1.60"
    assert result["data"]["integration_mode"] == "hybrid"
    assert result["data"]["api_client_id"] == stored_api["client_id"]


async def test_smart_discovery_device_without_key_asks_for_it(
    hass: HomeAssistant, smart_discovery: AsyncMock, no_setup: AsyncMock, connection_ok: AsyncMock
) -> None:
    smart_discovery.return_value = {NEW_ID: _smart_result(NEW_ID, ready=False)}
    result = await _start(hass, "smart_discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_device": NEW_ID})
    assert result["step_id"] == "authentication"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": LOCAL_KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["integration_mode"] == "manual"
    assert result["data"]["device_type"] == "hermes_style_hood"


async def test_smart_discovery_skips_configured_and_offers_retry(
    hass: HomeAssistant, smart_discovery: AsyncMock
) -> None:
    _device_entry().add_to_hass(hass)
    smart_discovery.return_value = {HERMES_ID: _smart_result(HERMES_ID, ready=True, local_key=LOCAL_KEY)}
    result = await _start(hass, "smart_discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "smart_discovery_none"
    assert result["menu_options"] == ["smart_discovery_retry", "manual"]

    smart_discovery.return_value = {NEW_ID: _smart_result(NEW_ID, ready=False)}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "smart_discovery_retry"}
    )
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["step_id"] == "smart_discovery_select"

    smart_discovery.return_value = {}
    result = await _start(hass, "smart_discovery")
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "manual"})
    assert result["step_id"] == "manual"


# ----------------------------------------------------------------------
# Tuya IoT Platform
# ----------------------------------------------------------------------

API_DEVICE = {
    "id": NEW_ID,
    "name": "Küche",
    "product_name": "KKT Kolbe HERMES",
    "product_id": "ypaixllljc2dcpae",
    "category": "yyj",
    "local_key": LOCAL_KEY,
    "ip": "84.1.2.3",  # the cloud reports the WAN address
    "icon": "smart/icon/hood.png",
}


@pytest.fixture
def api_devices() -> Generator[AsyncMock]:
    with patch(f"{FLOW_CLASS}._async_fetch_api_devices", return_value=[dict(API_DEVICE)]) as fetch:
        yield fetch


@pytest.fixture
def lan_lookup() -> Generator[AsyncMock]:
    with patch(f"{FLOWS}.iot.async_find_local_ip", return_value="192.168.1.70") as lookup:
        yield lookup


async def test_api_only_with_new_credentials(
    hass: HomeAssistant, api_devices: AsyncMock, lan_lookup: AsyncMock, no_setup: AsyncMock
) -> None:
    result = await _start(hass, "api_only")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "api_credentials"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"api_client_id": "short", "api_client_secret": "short", "api_endpoint": "eu"},
    )
    assert result["errors"] == {
        "api_client_id": "api_client_id_invalid",
        "api_client_secret": "api_client_secret_invalid",
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "api_client_id": " new_client_id_123 ",
            "api_client_secret": "new_client_secret_1234567890",
            "api_endpoint": "us",
        },
    )
    api_devices.assert_awaited_once_with(
        "new_client_id_123", "new_client_secret_1234567890", "https://openapi.tuyaus.com"
    )
    # Stored (persistently) for the next device
    assert hass.data[GLOBAL_API_STORAGE_KEY]["client_id"] == "new_client_id_123"

    assert result["step_id"] == "api_device_selection"
    assert _select_options(result, "selected_device") == [{"value": NEW_ID, "label": "HERMES & STYLE Hood (Küche)"}]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_device": NEW_ID})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    lan_lookup.assert_awaited_once()
    data = result["data"]
    assert data["ip_address"] == "192.168.1.70"  # never the WAN address
    assert data["local_key"] == LOCAL_KEY
    assert data["integration_mode"] == "api_discovery"
    assert data["api_endpoint"] == "https://openapi.tuyaus.com"
    assert data["device_type"] == "hermes_style_hood"
    assert data["icon_url"] == "smart/icon/hood.png"


async def test_api_only_lan_address_not_found(
    hass: HomeAssistant, api_devices: AsyncMock, no_setup: AsyncMock, stored_api: dict[str, str]
) -> None:
    with patch(f"{FLOWS}.iot.async_find_local_ip", return_value=None):
        result = await _start(hass, "api_only")
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_use_stored"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_device": NEW_ID})
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "ip_address" not in result["data"]


async def test_api_only_stored_credentials_menu(
    hass: HomeAssistant, api_devices: AsyncMock, lan_lookup: AsyncMock, stored_api: dict[str, str]
) -> None:
    result = await _start(hass, "api_only")
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "api_only"
    assert result["menu_options"] == ["api_use_stored", "api_credentials"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_credentials"})
    assert result["step_id"] == "api_credentials"
    # The stored client id is pre-filled, the secret never
    assert _schema_default(result, "api_client_id") == stored_api["client_id"]
    assert _schema_default(result, "api_client_secret") is None
    assert _schema_default(result, "api_endpoint") == "eu"


async def test_api_only_reads_persisted_credentials_after_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The runtime cache is empty after a restart; the store still has them."""
    hass_storage["kkt_kolbe.api_credentials"] = {
        "version": 1,
        "key": "kkt_kolbe.api_credentials",
        "data": API_CREDENTIALS,
    }
    result = await _start(hass, "api_only")
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "api_only"


async def test_api_only_errors_go_back_to_credentials(hass: HomeAssistant, stored_api: dict[str, str]) -> None:
    with patch(f"{FLOW_CLASS}._async_fetch_api_devices", side_effect=ConnectionError("rejected")):
        result = await _start(hass, "api_only")
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_use_stored"})
    assert result["step_id"] == "api_credentials"
    assert result["errors"] == {"base": "api_test_failed"}

    with patch(f"{FLOW_CLASS}._async_fetch_api_devices", return_value=[]):
        result = await _start(hass, "api_only")
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_use_stored"})
    assert result["errors"] == {"base": "no_kkt_devices_found"}


async def test_api_only_all_devices_configured(
    hass: HomeAssistant, api_devices: AsyncMock, stored_api: dict[str, str]
) -> None:
    _device_entry(device_id=NEW_ID).add_to_hass(hass)
    result = await _start(hass, "api_only")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "api_use_stored"})
    assert result["step_id"] == "api_credentials"
    assert result["errors"] == {"base": "all_devices_configured"}


# ----------------------------------------------------------------------
# SmartLife
# ----------------------------------------------------------------------


def _only_subentry(entry: MockConfigEntry | ConfigEntry) -> ConfigSubentry:
    """The single subentry of an account entry."""
    assert len(entry.subentries) == 1, entry.subentries
    return next(iter(entry.subentries.values()))


@pytest.fixture
def lan_lookup_smartlife() -> Generator[AsyncMock]:
    with patch(f"{FLOWS}.smartlife.async_find_smartlife_ip", return_value="192.168.1.100") as lookup:
        yield lookup


async def test_smartlife_new_account_creates_account_and_device(
    hass: HomeAssistant, mock_tuya_sharing_client: MagicMock, lan_lookup_smartlife: AsyncMock, no_setup: AsyncMock
) -> None:
    result = await _start(hass, "smartlife")
    # No account yet: straight to the user code
    assert result["step_id"] == "smartlife_user_code"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU1"})
    assert result["errors"] == {"user_code": "invalid_user_code"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    assert result["step_id"] == "smartlife_scan"
    assert result["description_placeholders"] == {"timeout": "120"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["step_id"] == "smartlife_select_devices"
    assert result["description_placeholders"] == {"kkt_device_count": "1"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_devices": HERMES_ID})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # One account entry; the device is a subentry of it
    account = result["result"]
    assert hass.config_entries.async_entries(DOMAIN) == [account]
    assert account.data["entry_type"] == "account"
    assert account.unique_id == "smartlife_account_user_123456"
    assert account.data["smartlife_token_info"]["access_token"] == "access_token_abc"
    device = _only_subentry(account)
    assert device.subentry_type == "device"
    assert device.unique_id == HERMES_ID
    assert "parent_entry_id" not in device.data
    assert device.data["setup_mode"] == "smartlife"
    assert device.data["local_key"] == LOCAL_KEY
    assert device.data["ip_address"] == "192.168.1.100"
    assert device.data["device_type"] == "hermes_style_hood"
    assert device.data["options"] == {"enable_advanced_entities": True, "disable_fan_auto_start": True}


async def test_smartlife_existing_account_skips_login(
    hass: HomeAssistant,
    mock_tuya_sharing_client: MagicMock,
    mock_smartlife_account_entry: MockConfigEntry,
    lan_lookup_smartlife: AsyncMock,
    no_setup: AsyncMock,
) -> None:
    mock_tuya_sharing_client._auth_result = MagicMock(success=True, user_id="user_123456")
    mock_smartlife_account_entry.add_to_hass(hass)

    result = await _start(hass, "smartlife")
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["smartlife_use_existing", "smartlife_user_code"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "smartlife_use_existing"}
    )
    assert result["step_id"] == "smartlife_select_devices"
    mock_tuya_sharing_client.client_class.async_from_stored_tokens.assert_awaited_once()
    mock_tuya_sharing_client.async_generate_qr_code.assert_not_awaited()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_devices": HERMES_ID})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    # The device becomes a subentry of the existing account, no new entry
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "device_added_to_account"
    assert result["description_placeholders"] == {
        "device_name": "HERMES & STYLE Hood",
        "account": mock_smartlife_account_entry.title,
    }
    assert hass.config_entries.async_entries(DOMAIN) == [mock_smartlife_account_entry]
    assert _only_subentry(mock_smartlife_account_entry).unique_id == HERMES_ID


async def test_smartlife_login_timeout_offers_retry(hass: HomeAssistant, mock_tuya_sharing_client: MagicMock) -> None:
    from custom_components.kkt_kolbe.exceptions import KKTTimeoutError

    mock_tuya_sharing_client.async_poll_login_result.side_effect = KKTTimeoutError()
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "smartlife_scan_timeout"

    mock_tuya_sharing_client.async_generate_qr_code.reset_mock()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "smartlife_scan_retry"})
    assert result["step_id"] == "smartlife_scan"
    mock_tuya_sharing_client.async_generate_qr_code.assert_awaited_once()  # a fresh QR code


async def test_smartlife_login_refused(hass: HomeAssistant, mock_tuya_sharing_client: MagicMock) -> None:
    mock_tuya_sharing_client.async_poll_login_result.return_value = MagicMock(success=False, error_message="denied")
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["step_id"] == "smartlife_scan_failed"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "smartlife_user_code"})
    assert result["step_id"] == "smartlife_user_code"
    assert _schema_default(result, "user_code") == "EU12345678"


async def test_smartlife_qr_code_fails_for_every_app(hass: HomeAssistant, mock_tuya_sharing_client: MagicMock) -> None:
    from custom_components.kkt_kolbe.exceptions import KKTAuthenticationError

    mock_tuya_sharing_client.async_generate_qr_code.side_effect = KKTAuthenticationError()
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    assert result["step_id"] == "smartlife_user_code"
    assert result["errors"] == {"user_code": "invalid_user_code"}
    # haauthorize, SmartLife and Tuya Smart were tried
    assert mock_tuya_sharing_client.async_generate_qr_code.await_count == 3


async def test_smartlife_shows_progress_while_waiting_for_the_app(
    hass: HomeAssistant, mock_tuya_sharing_client: MagicMock
) -> None:
    release = asyncio.Event()
    login = mock_tuya_sharing_client.async_poll_login_result.return_value

    async def wait_for_app(**_kwargs: Any) -> Any:
        await release.wait()
        return login

    mock_tuya_sharing_client.async_poll_login_result.side_effect = wait_for_app
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "smartlife_check_login"
    assert result["progress_action"] == "qr_login"
    release.set()
    result = await _finish_progress(hass, result)
    assert result["step_id"] == "smartlife_select_devices"


async def test_smartlife_no_kkt_devices(hass: HomeAssistant, mock_tuya_sharing_client_no_kkt: MagicMock) -> None:
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_kkt_devices_found"


async def test_smartlife_all_devices_configured(hass: HomeAssistant, mock_tuya_sharing_client: MagicMock) -> None:
    _device_entry().add_to_hass(hass)
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "all_devices_configured"


def _unknown_kkt_device() -> MagicMock:
    device = MagicMock()
    device.device_id = NEW_ID
    device.name = "Neue Haube"
    device.local_key = LOCAL_KEY
    device.product_id = "unknownproduct01"
    device.product_name = "KKT Kolbe NEW MODEL"
    device.category = "yyj"
    device.ip = "84.1.2.3"
    device.icon = None
    return device


async def test_smartlife_unknown_model_asks_for_it(
    hass: HomeAssistant, mock_tuya_sharing_client: MagicMock, lan_lookup_smartlife: AsyncMock, no_setup: AsyncMock
) -> None:
    mock_tuya_sharing_client.async_get_devices.return_value = [_unknown_kkt_device()]
    lan_lookup_smartlife.return_value = None
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_devices": NEW_ID})

    assert result["step_id"] == "smartlife_select_device_type"
    assert result["description_placeholders"]["product_id"] == "unknownproduct01"
    values = [option["value"] for option in _select_options(result, "device_type")]
    assert "default_hood" in values
    assert values[-1] == "not_supported"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device_type": "default_hood"})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    device = _only_subentry(result["result"])
    assert device.data["device_type"] == "default_hood"
    # No LAN address found; the WAN address from the cloud is not stored
    assert "ip_address" not in device.data


async def test_smartlife_unknown_model_not_supported(hass: HomeAssistant, mock_tuya_sharing_client: MagicMock) -> None:
    mock_tuya_sharing_client.async_get_devices.return_value = [_unknown_kkt_device()]
    result = await _start(hass, "smartlife")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"selected_devices": NEW_ID})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device_type": "not_supported"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "device_not_supported"


# ----------------------------------------------------------------------
# Zeroconf
# ----------------------------------------------------------------------


async def test_zeroconf_updates_address_and_reloads(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    no_setup.reset_mock()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_ZEROCONF},
        data={"host": "192.168.1.222", "device_id": HERMES_ID, "name": f"{HERMES_ID}._tuya._tcp.local."},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["ip_address"] == "192.168.1.222"
    # Reloaded, so the connection uses the new address right away
    no_setup.assert_awaited_once()

    # The same address again changes nothing
    no_setup.reset_mock()
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_ZEROCONF},
        data={"host": "192.168.1.222", "device_id": HERMES_ID},
    )
    await hass.async_block_till_done()
    no_setup.assert_not_awaited()


async def test_zeroconf_new_address_retries_setup_at_once(hass: HomeAssistant) -> None:
    """A device that moved usually fails setup; the new address is tried right away."""
    from homeassistant.exceptions import ConfigEntryNotReady

    entry = _device_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.kkt_kolbe.async_setup_entry", side_effect=ConfigEntryNotReady) as setup,
        patch("custom_components.kkt_kolbe.async_unload_entry", return_value=True),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        setup.reset_mock()
        setup.side_effect = None
        setup.return_value = True

        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data={"host": "192.168.1.230", "device_id": HERMES_ID},
        )
        await hass.async_block_till_done()

    setup.assert_awaited_once()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["ip_address"] == "192.168.1.230"


async def test_zeroconf_device_id_from_name(hass: HomeAssistant) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_ZEROCONF},
        data={"host": "192.168.1.223", "name": f"{HERMES_ID}._tuya._tcp.local."},
    )
    assert result["reason"] == "already_configured"
    assert entry.data["ip_address"] == "192.168.1.223"


async def test_zeroconf_without_device_id(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data={"host": "192.168.1.9", "name": "printer"}
    )
    assert result["reason"] == "no_device_id"


async def test_zeroconf_without_credentials_leaves_device_to_other_flows(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data={"host": "192.168.1.9", "device_id": NEW_ID}
    )
    assert result["reason"] == "no_local_key"
    # The unique_id is not claimed, so manual setup still works
    result = await _start(hass, "manual")
    assert result["step_id"] == "manual"


async def test_zeroconf_one_click_setup(hass: HomeAssistant, no_setup: AsyncMock, stored_api: dict[str, str]) -> None:
    with patch(
        "custom_components.kkt_kolbe.api_manager.GlobalAPIManager.get_kkt_devices_from_api",
        return_value=[{**API_DEVICE, "id": HERMES_ID}],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data={"host": "192.168.1.100", "device_id": HERMES_ID},
        )
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"]["device_name"] == "Küche"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["local_key"] == LOCAL_KEY
    assert result["data"]["ip_address"] == "192.168.1.100"
    assert result["data"]["integration_mode"] == "hybrid"
    assert result["data"]["api_client_id"] == stored_api["client_id"]


# ----------------------------------------------------------------------
# Reauth
# ----------------------------------------------------------------------


async def test_reauth_local_key(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry(**{CONF_ACCESS_TOKEN: LOCAL_KEY})
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    assert [str(key) for key in result["data_schema"].schema] == ["local_key"]

    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=False):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": "fedcba0987654321"})
    assert result["errors"] == {"base": "cannot_connect"}

    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": "fedcba0987654321"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["local_key"] == "fedcba0987654321"
    assert entry.data[CONF_ACCESS_TOKEN] == "fedcba0987654321"


async def test_reauth_api_credentials(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry(
        api_enabled=True,
        api_client_id="old_client_id_123",
        api_client_secret="old_secret_00000000000",
        api_endpoint="https://openapi.tuyaeu.com",
        integration_mode="hybrid",
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert _schema_default(result, "api_client_id") == "old_client_id_123"

    with patch(f"{FLOW_CLASS}._async_test_api", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "api_client_id": "new_client_id_123",
                "api_client_secret": "new_secret_00000000000",
                "api_endpoint": "eu",
            },
        )
    assert result["reason"] == "reauth_successful"
    assert entry.data["api_client_secret"] == "new_secret_00000000000"
    assert entry.data["local_key"] == LOCAL_KEY


# ----------------------------------------------------------------------
# Reconfigure
# ----------------------------------------------------------------------


async def test_reconfigure_menu(hass: HomeAssistant) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["reconfigure_connection", "reconfigure_device_type", "reconfigure_api"]
    assert result["description_placeholders"]["current_ip"] == "192.168.1.100"

    smartlife = _device_entry(device_id=NEW_ID, setup_mode="smartlife", entry_type="device")
    smartlife.add_to_hass(hass)
    result = await smartlife.start_reconfigure_flow(hass)
    # The SmartLife account provides the cloud connection
    assert result["menu_options"] == ["reconfigure_connection", "reconfigure_device_type"]


async def test_reconfigure_connection(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry(**{CONF_ACCESS_TOKEN: LOCAL_KEY})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_connection"}
    )
    assert result["step_id"] == "reconfigure_connection"
    assert _schema_default(result, "ip_address") == "192.168.1.100"
    assert _schema_default(result, "local_key") == ""  # the key is never shown

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "300.1.1.1", "local_key": "short"}
    )
    assert result["errors"] == {"ip_address": "invalid_ip", "local_key": "invalid_local_key"}

    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=False):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ip_address": "192.168.1.101", "local_key": ""}
        )
    assert result["errors"] == {"base": "cannot_connect"}

    with patch(f"{FLOW_CLASS}._test_device_connection", return_value=True) as test:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ip_address": "192.168.1.101", "local_key": "fedcba0987654321"}
        )
    assert result["reason"] == "reconfigure_successful"
    test.assert_awaited_once_with("192.168.1.101", HERMES_ID, "fedcba0987654321")
    assert entry.data["ip_address"] == "192.168.1.101"
    assert entry.data["local_key"] == "fedcba0987654321"
    assert entry.data[CONF_ACCESS_TOKEN] == "fedcba0987654321"


async def test_reconfigure_connection_empty_key_keeps_stored(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_connection"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.102", "local_key": "", "test_connection": False}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["local_key"] == LOCAL_KEY
    assert entry.data["ip_address"] == "192.168.1.102"


async def test_reconfigure_device_type(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry(device_type="default_hood", product_name="default_hood")
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_device_type"}
    )
    assert _schema_default(result, "device_type") == "default_hood"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device_type": "hermes_style_hood"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["device_type"] == "hermes_style_hood"
    assert entry.data["product_name"] == "ypaixllljc2dcpae"


async def test_reconfigure_api(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "reconfigure_api"})
    assert _schema_default(result, "api_enabled") is False
    user_input = {
        "api_enabled": True,
        "api_client_id": "new_client_id_123",
        "api_client_secret": "new_client_secret_1234567890",
        "api_endpoint": "eu",
    }
    with patch(f"{FLOW_CLASS}._async_test_api", return_value=False):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    assert result["errors"] == {"base": "api_connection_failed"}

    with patch(f"{FLOW_CLASS}._async_test_api", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["api_enabled"] is True
    assert entry.data["integration_mode"] == "hybrid"
    assert entry.data["api_client_secret"] == "new_client_secret_1234567890"

    # Turning it off keeps the credentials for later
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "reconfigure_api"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_enabled": False})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["api_enabled"] is False
    assert entry.data["integration_mode"] == "manual"
    assert entry.data["api_client_id"] == "new_client_id_123"


# ----------------------------------------------------------------------
# Options
# ----------------------------------------------------------------------


async def test_options_flow_saves_and_reloads(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    no_setup.reset_mock()
    data_before = dict(entry.data)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    assert [str(key) for key in result["data_schema"].schema] == ["enable_advanced_entities", "disable_fan_auto_start"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"enable_advanced_entities": False, "disable_fan_auto_start": False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"enable_advanced_entities": False, "disable_fan_auto_start": False}
    # The options flow never touches the connection data
    assert dict(entry.data) == data_before
    no_setup.assert_awaited_once()


async def test_options_defaults_for_old_entry(hass: HomeAssistant) -> None:
    entry = _device_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _schema_default(result, "enable_advanced_entities") is True
    assert _schema_default(result, "disable_fan_auto_start") is True


async def test_account_entry_has_no_options(hass: HomeAssistant, mock_smartlife_account_entry: MockConfigEntry) -> None:
    from custom_components.kkt_kolbe.config_flow import KKTKolbeConfigFlow

    mock_smartlife_account_entry.add_to_hass(hass)
    assert KKTKolbeConfigFlow.async_supports_options_flow(mock_smartlife_account_entry) is False
    assert KKTKolbeConfigFlow.async_supports_options_flow(_device_entry()) is True


# ----------------------------------------------------------------------
# Migration
# ----------------------------------------------------------------------


async def test_migration_removes_dead_options(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HERMES_ID,
        version=2,
        minor_version=1,
        data={"device_id": HERMES_ID, "ip_address": "192.168.1.100", "local_key": LOCAL_KEY, "entry_type": "device"},
        options={
            "scan_interval": 30,
            "update_interval": 30,
            "enable_debug_logging": True,
            "zone_naming_scheme": "zone",
            "enable_advanced_entities": False,
            "disable_fan_auto_start": True,
        },
    )
    entry.add_to_hass(hass)
    data_before = dict(entry.data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (3, 1)
    assert entry.options == {"enable_advanced_entities": False, "disable_fan_auto_start": True}
    assert dict(entry.data) == data_before


async def test_migration_from_version_1(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HERMES_ID,
        version=1,
        data={
            "device_id": HERMES_ID,
            "ip_address": "192.168.1.100",
            "local_key": LOCAL_KEY,
            "api_enabled": True,
            "api_client_id": "client_id_123",
            "api_client_secret": "secret_secret_secret_1",
        },
        options={"scan_interval": 30, "enable_advanced_entities": True},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (3, 1)
    assert entry.data["entry_type"] == "device"
    assert entry.data["setup_mode"] == "iot_platform"
    assert entry.data["integration_mode"] == "hybrid"
    assert entry.data["local_key"] == LOCAL_KEY
    assert entry.options == {"enable_advanced_entities": True}


async def test_migration_refuses_future_version(hass: HomeAssistant, no_setup: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HERMES_ID, version=4, data={"device_id": HERMES_ID})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    no_setup.assert_not_awaited()
