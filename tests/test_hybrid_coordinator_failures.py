"""Failure handling of the hybrid coordinator.

When every configured channel fails, the update must fail (UpdateFailed) so
HA marks it unsuccessful and entities can go unavailable, instead of the old
behaviour of handing back the last data as if the poll had worked. Rejected
Tuya IoT credentials must start the reauth flow.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.kkt_kolbe.api import TuyaAPIError
from custom_components.kkt_kolbe.api import TuyaAuthenticationError
from custom_components.kkt_kolbe.coordinator import DeviceState
from custom_components.kkt_kolbe.exceptions import KKTConnectionError

DEVICE_ID = "bf735dfe2ad64fba7cpyhn"
CACHED = {"source": "local", "dps": {"1": True}, "available": True}


def _make_coord(hass, entry, *, local=False, api=False, smartlife=False):
    from custom_components.kkt_kolbe.hybrid_coordinator import KKTKolbeHybridCoordinator

    entry.add_to_hass(hass)
    coord = KKTKolbeHybridCoordinator(
        hass=hass,
        device_id=DEVICE_ID,
        local_device=MagicMock() if local else None,
        api_client=MagicMock() if api else None,
        smartlife_client=MagicMock() if smartlife else None,
        update_interval=timedelta(seconds=30),
        entry=entry,
    )
    coord._initial_connect_done = True
    if not local:
        coord.current_mode = "api" if api else "smartlife"
    coord.async_update_local = AsyncMock(side_effect=KKTConnectionError(device_id=DEVICE_ID[:8]))
    coord.async_update_via_api = AsyncMock(side_effect=TuyaAPIError("boom"))
    coord.async_update_via_smartlife = AsyncMock(side_effect=RuntimeError("cloud down"))
    return coord


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "channels",
    [
        {"local": True},
        {"api": True},
        {"smartlife": True},
    ],
    ids=["local-only", "api-only", "smartlife-only"],
)
async def test_single_channel_failure_raises_instead_of_returning_cache(
    hass: HomeAssistant, mock_config_entry, channels
) -> None:
    """A failed poll is reported as failed even when older data exists."""
    coord = _make_coord(hass, mock_config_entry, **channels)
    coord.data = CACHED

    with pytest.raises(UpdateFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_failure_without_cache_raises(hass: HomeAssistant, mock_config_entry) -> None:
    """No more fake {"source": "failed"} payload either."""
    coord = _make_coord(hass, mock_config_entry, smartlife=True)

    with pytest.raises(UpdateFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_rejected_iot_credentials_start_reauth(hass: HomeAssistant, mock_config_entry) -> None:
    """TuyaAuthenticationError from the IoT Platform -> ConfigEntryAuthFailed."""
    coord = _make_coord(hass, mock_config_entry, api=True)
    coord.async_update_via_api = AsyncMock(side_effect=TuyaAuthenticationError("sign invalid"))

    with pytest.raises(ConfigEntryAuthFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_smartlife_only_becomes_unreachable_after_error_budget(hass: HomeAssistant, mock_config_entry) -> None:
    """SmartLife-only devices now count failures and can turn unreachable."""
    coord = _make_coord(hass, mock_config_entry, smartlife=True)
    coord.last_update_success = False

    for _ in range(coord.max_consecutive_errors - 1):
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
    assert coord.device_state == DeviceState.RECONNECTING

    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    assert coord.device_state == DeviceState.UNREACHABLE
    assert not coord.is_device_available


@pytest.mark.asyncio
async def test_smartlife_success_resets_error_count(hass: HomeAssistant, mock_config_entry) -> None:
    """One good cloud poll clears the failure count."""
    coord = _make_coord(hass, mock_config_entry, smartlife=True)
    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    assert coord.smartlife_consecutive_errors == 1

    coord.async_update_via_smartlife = AsyncMock(return_value=CACHED)
    assert await coord._async_update_data() == CACHED
    assert coord.smartlife_consecutive_errors == 0
