"""A device that the Tuya cloud reports as offline must not count as reachable.

The cloud answers for an offline device too, with its last known values or with
none. The integration took that for a successful update: a cooktop without
Wi-Fi stayed "online", and its last values would have stayed current.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.kkt_kolbe.clients.tuya_sharing_client import TuyaSharingClient
from custom_components.kkt_kolbe.coordinator import DeviceState
from custom_components.kkt_kolbe.exceptions import KKTConnectionError
from custom_components.kkt_kolbe.hybrid_coordinator import KKTKolbeHybridCoordinator

DEVICE_ID = "bf735dfe2ad64fba7cpyhn"


class FakeManager:
    """The SDK manager: ``update_device_cache`` is one full round of cloud requests."""

    def __init__(self, device: SimpleNamespace | None) -> None:
        self.device_map: dict[str, SimpleNamespace] = {}
        self.device = device
        self.requests = 0

    def update_device_cache(self) -> None:
        self.requests += 1
        self.device_map = {DEVICE_ID: self.device} if self.device else {}


def _device(online: bool, **status: object) -> SimpleNamespace:
    return SimpleNamespace(id=DEVICE_ID, online=online, status=status)


def _client(hass: HomeAssistant, device: SimpleNamespace | None) -> tuple[TuyaSharingClient, FakeManager]:
    client = TuyaSharingClient(hass, "EU12345678")
    client._auth_result = SimpleNamespace(success=True)  # type: ignore[assignment]
    manager = FakeManager(device)
    client._manager = manager
    return client, manager


def _coordinator(
    hass: HomeAssistant, entry, client: TuyaSharingClient, local: MagicMock | None = None
) -> KKTKolbeHybridCoordinator:
    entry.add_to_hass(hass)
    coordinator = KKTKolbeHybridCoordinator(
        hass=hass,
        device_id=DEVICE_ID,
        local_device=local,
        smartlife_client=client,
        update_interval=timedelta(seconds=30),
        entry=entry,
        device_type="hermes_style_hood",
    )
    coordinator.mark_initial_connect_done()
    return coordinator


def _local(status: AsyncMock) -> MagicMock:
    local = MagicMock(spec=["async_get_status", "async_quick_check", "is_connected", "ip_address"])
    local.async_get_status = status
    local.async_quick_check = AsyncMock(return_value=False)
    return local


@pytest.mark.parametrize("device", [_device(False), _device(False, switch=True), None])
async def test_client_raises_for_offline_or_missing_device(hass: HomeAssistant, device: SimpleNamespace | None) -> None:
    """No status may be returned that looks like a current one."""
    client, _ = _client(hass, device)
    with pytest.raises(KKTConnectionError, match="offline|missing"):
        await client.async_get_device_status(DEVICE_ID)


async def test_online_device_without_values_is_no_error(hass: HomeAssistant) -> None:
    """Some devices expose no values to the cloud; they are reachable all the same."""
    client, _ = _client(hass, _device(True))
    assert await client.async_get_device_status(DEVICE_ID) == []


async def test_cloud_device_becomes_unavailable_and_recovers(
    hass: HomeAssistant, mock_config_entry, caplog: pytest.LogCaptureFixture
) -> None:
    """Offline in the cloud: unavailable after the error budget, back with the next good poll."""
    client, manager = _client(hass, _device(True, switch=True))
    coordinator = _coordinator(hass, mock_config_entry, client)
    await coordinator.async_refresh()
    assert coordinator.data["dps"] == {"1": True}

    manager.device = _device(False, switch=True)
    await coordinator.async_refresh()
    assert coordinator.device_state is DeviceState.RECONNECTING  # a short outage does not flap
    for _ in range(2):
        await coordinator.async_refresh()
    assert coordinator.device_state is DeviceState.UNREACHABLE
    assert not coordinator.is_device_available
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "offline" in errors[0]  # the log names the reason, once

    manager.device = _device(True, switch=False)
    await coordinator.async_refresh()
    assert coordinator.device_state is DeviceState.ONLINE
    assert coordinator.data["dps"] == {"1": False}


async def test_device_reachable_in_the_lan_ignores_the_cloud(hass: HomeAssistant, mock_config_entry) -> None:
    """Without internet at the device the cloud says offline; the LAN still works."""
    client, _ = _client(hass, _device(False))
    coordinator = _coordinator(hass, mock_config_entry, client, _local(AsyncMock(return_value={"1": True})))
    coordinator.current_mode = "smartlife"  # fell back to the cloud earlier
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data["dps"] == {"1": True}


async def test_outage_does_not_double_the_cloud_requests(hass: HomeAssistant, mock_config_entry) -> None:
    """Both paths down: one round of cloud requests per poll."""
    client, manager = _client(hass, _device(False))
    coordinator = _coordinator(
        hass, mock_config_entry, client, _local(AsyncMock(side_effect=KKTConnectionError(reason="no route")))
    )
    coordinator.current_mode = "smartlife"
    for _ in range(3):
        await coordinator.async_refresh()
    assert manager.requests == 3
