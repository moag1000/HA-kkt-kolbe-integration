"""Regression tests for reauth, reconfigure and options flow fixes."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe.const import DOMAIN

DEVICE_ID = "bf735dfe2ad64fba7cpyhn"
OLD_KEY = "0000000000000000"
NEW_KEY = "1234567890abcdef"
NEW_TOKENS = {"access_token": "fresh", "refresh_token": "fresh_r", "user_code": "EU12345678"}


@pytest.fixture
def no_setup() -> Generator[None]:
    """Keep reloads from running the real setup and unload."""
    with (
        patch("custom_components.kkt_kolbe.async_setup_entry", return_value=True),
        patch("custom_components.kkt_kolbe.async_unload_entry", return_value=True),
    ):
        yield


@pytest.fixture
def sharing_client() -> Generator[MagicMock]:
    """Patch TuyaSharingClient where the flows import it from."""
    client = MagicMock()
    client.async_generate_qr_code = AsyncMock(return_value="tuyaSmart--qrLogin?token=secret")
    client.async_poll_login_result = AsyncMock(return_value=MagicMock(success=True, user_id="user_123456"))
    cloud_device = MagicMock(device_id=DEVICE_ID, local_key=NEW_KEY, ip="84.1.2.3", product_id="ypaixllljc2dcpae")
    client.async_get_devices = AsyncMock(return_value=[cloud_device])
    client.get_token_info_for_storage = MagicMock(return_value=NEW_TOKENS)
    with patch(
        "custom_components.kkt_kolbe.clients.tuya_sharing_client.TuyaSharingClient", return_value=client
    ) as client_class:
        client.client_class = client_class
        yield client


async def test_local_key_reauth_writes_access_token(hass: HomeAssistant, no_setup: None) -> None:
    """Setup reads access_token first, so reauth must replace it too."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        version=2,
        data={"device_id": DEVICE_ID, "ip_address": "192.168.1.100", "local_key": OLD_KEY, CONF_ACCESS_TOKEN: OLD_KEY},
    )
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    with patch(
        "custom_components.kkt_kolbe.config_flow.KKTKolbeConfigFlow._test_device_connection",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"local_key": NEW_KEY})
        # The reload runs in the background; let it finish before teardown
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["local_key"] == NEW_KEY
    assert entry.data[CONF_ACCESS_TOKEN] == NEW_KEY


async def test_smartlife_account_reauth_refreshes_its_devices(
    hass: HomeAssistant, no_setup: None, sharing_client: MagicMock
) -> None:
    """The new login goes to the account; its devices get key and id from the cloud."""
    account = MockConfigEntry(
        domain=DOMAIN,
        unique_id="smartlife_account_user_123456",
        version=3,
        data={
            "entry_type": "account",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "haauthorize",
            "smartlife_token_info": {"access_token": "expired", "user_code": "EU12345678"},
        },
        subentries_data=[
            ConfigSubentryData(
                data={
                    "setup_mode": "smartlife",
                    "device_id": DEVICE_ID,
                    "product_id": "ypaixllljc2dcpae",
                    "ip_address": "192.168.1.100",
                    "local_key": OLD_KEY,
                    CONF_ACCESS_TOKEN: OLD_KEY,
                    "legacy_entry_id": "old_child_entry",
                    "options": {},
                },
                subentry_type="device",
                title="HERMES & STYLE",
                unique_id=DEVICE_ID,
            )
        ],
    )
    account.add_to_hass(hass)

    result = await account.start_reauth_flow(hass)
    assert result["step_id"] == "smartlife_reauth"
    schema_keys = {str(key): key for key in result["data_schema"].schema}
    assert schema_keys["user_code"].default() == "EU12345678"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})
    assert result["step_id"] == "smartlife_scan"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert account.data["smartlife_token_info"] == NEW_TOKENS
    device = next(iter(account.subentries.values()))
    assert "smartlife_token_info" not in device.data
    assert device.data["local_key"] == NEW_KEY
    assert device.data[CONF_ACCESS_TOKEN] == NEW_KEY
    # The cloud reports the WAN address; the LAN address must stay
    assert device.data["ip_address"] == "192.168.1.100"
    assert device.data["legacy_entry_id"] == "old_child_entry"


async def test_reconfigure_api_empty_secret_keeps_stored(hass: HomeAssistant, no_setup: None) -> None:
    """The form says an empty secret keeps the stored one."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        version=2,
        data={
            "device_id": DEVICE_ID,
            "ip_address": "192.168.1.100",
            "local_key": OLD_KEY,
            "api_enabled": True,
            "api_client_id": "client_id_123",
            "api_client_secret": "secret_secret_secret_1",
            "api_endpoint": "https://openapi.tuyaeu.com",
            "integration_mode": "hybrid",
        },
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "reconfigure_api"})
    assert result["step_id"] == "reconfigure_api"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "api_enabled": True,
            "api_client_id": "client_id_123",
            "api_client_secret": "",
            "api_endpoint": "eu",
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["api_client_secret"] == "secret_secret_secret_1"


async def test_account_relogin_renders_qr_code_locally(
    hass: HomeAssistant, no_setup: None, sharing_client: MagicMock
) -> None:
    """Reconfigure on an account logs in again; the QR code is rendered locally.

    The QR login token must not be sent to an external image service.
    """
    account = MockConfigEntry(
        domain=DOMAIN,
        unique_id="smartlife_account_user_123456",
        version=2,
        data={
            "entry_type": "account",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "haauthorize",
            "smartlife_token_info": {"access_token": "expired", "user_code": "EU12345678"},
        },
    )
    account.add_to_hass(hass)

    result = await account.start_reconfigure_flow(hass)
    assert result["step_id"] == "smartlife_reauth"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"user_code": "EU12345678"})

    assert result["step_id"] == "smartlife_scan"
    assert not result["errors"]
    assert "qr_code_url" not in (result["description_placeholders"] or {})
    qr_selector = next(iter(result["data_schema"].schema.values()))
    assert isinstance(qr_selector, selector.QrCodeSelector)
    assert qr_selector.config["data"] == "tuyaSmart--qrLogin?token=secret"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert account.data["smartlife_token_info"] == NEW_TOKENS
