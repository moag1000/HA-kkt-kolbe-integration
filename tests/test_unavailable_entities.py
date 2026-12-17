"""Entities turn unavailable in the state machine when the device stays away.

The coordinators' ``device_state`` alone is not enough: Home Assistant notifies
entities of the first failed poll (and of changed data) only. The entries are
set up for real; only the device and the cloud client are faked.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.device_context import device_contexts
from custom_components.kkt_kolbe.exceptions import KKTConnectionError

from .test_services_target import DEVICES
from .test_services_target import HOOD_ID
from .test_services_target import INITIAL_STATUS
from .test_services_target import FakeTuyaDevice
from .test_services_target import _entry
from .test_subentries import TOKENS
from .test_subentries import _device_data
from .test_subentries import cloud  # noqa: F401

HOOD_STATUS = {"1": True, "4": True, "5": 100, "10": "low", "13": 0, "15": False}
OFFLINE = KKTConnectionError(reason="device is offline")


@pytest.fixture
async def fake_hood() -> AsyncGenerator[None]:
    INITIAL_STATUS.clear()
    DEVICES.clear()
    INITIAL_STATUS[HOOD_ID] = dict(HOOD_STATUS)
    with (
        patch("custom_components.kkt_kolbe.tuya_device.KKTKolbeTuyaDevice", FakeTuyaDevice),
        patch("custom_components.kkt_kolbe.coordinator.CLOUD_PROPAGATION_DELAY_SECONDS", 3600),
        patch.object(FakeTuyaDevice, "async_quick_check", AsyncMock(return_value=False), create=True),
    ):
        yield


def _controls(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """States of the entities that show or control the device's data points."""
    return {
        entity.entity_id: state.state
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.domain in ("fan", "light", "switch") and (state := hass.states.get(entity.entity_id))
    }


async def _outage_and_recovery(hass: HomeAssistant, entry: MockConfigEntry, cloud_client: MagicMock | None) -> None:
    coordinator = next(iter(device_contexts(entry))).runtime_data.coordinator
    device = DEVICES[HOOD_ID]
    before = _controls(hass, entry)
    assert before
    assert "on" in before.values()
    assert "unavailable" not in before.values()

    device.async_get_status = AsyncMock(side_effect=OFFLINE)  # type: ignore[method-assign]
    if cloud_client:
        cloud_client.async_get_device_status.side_effect = OFFLINE
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _controls(hass, entry) == before  # one failed poll is no outage

    for _ in range(12):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert set(_controls(hass, entry).values()) == {"unavailable"}

    device.async_get_status = AsyncMock(return_value=dict(HOOD_STATUS))  # type: ignore[method-assign]
    coordinator._circuit_breaker_next_retry = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _controls(hass, entry) == before


async def test_local_device(hass: HomeAssistant, fake_hood: None) -> None:
    """Manual setup, LAN only."""
    entry = _entry(HOOD_ID, "hermes_style_hood", "Hood")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _outage_and_recovery(hass, entry, None)


async def test_device_of_a_smartlife_account(
    hass: HomeAssistant,
    fake_hood: None,
    cloud: MagicMock,  # noqa: F811
) -> None:
    """LAN with cloud fallback, both gone."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="SmartLife",
        unique_id="smartlife_account_user_123456",
        version=3,
        minor_version=1,
        data={
            "entry_type": "account",
            "setup_mode": "smartlife",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "haauthorize",
            "smartlife_token_info": TOKENS,
        },
        subentries_data=[
            ConfigSubentryData(
                data=_device_data(HOOD_ID, "Hood", "192.168.1.100"),
                subentry_type="device",
                title="Hood",
                unique_id=HOOD_ID,
            )
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _outage_and_recovery(hass, entry, cloud)
