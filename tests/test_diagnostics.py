"""Test KKT Kolbe diagnostics."""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.const import VERSION
from custom_components.kkt_kolbe.coordinator import DeviceState
from custom_components.kkt_kolbe.data import KKTKolbeRuntimeData
from custom_components.kkt_kolbe.diagnostics import HA_MINIMUM_VERSION
from custom_components.kkt_kolbe.diagnostics import async_get_config_entry_diagnostics
from custom_components.kkt_kolbe.hybrid_coordinator import KKTKolbeHybridCoordinator

LOCAL_KEY = "1234567890abcdef"
SECRET = "test_client_secret_456"


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test KKT Hood",
        data={
            "device_id": "bf735dfe2ad64fba7cpyhn",
            "ip_address": "192.168.1.100",
            "local_key": LOCAL_KEY,
            "integration_mode": "hybrid",
            "product_name": "hermes_style_hood",
            "product_id": "ypaixllljc2dcpae",
            "category": "yyj",
            "device_type": "hermes_style_hood",
            "api_enabled": True,
            "api_client_id": "test_client_id_123",
            "api_client_secret": SECRET,
        },
        unique_id="bf735dfe2ad64fba7cpyhn",
    )
    entry.add_to_hass(hass)
    return entry


def _runtime(coordinator: MagicMock, device: MagicMock | None = None) -> KKTKolbeRuntimeData:
    return KKTKolbeRuntimeData(
        coordinator=coordinator,
        device=device,
        api_client=None,
        device_info={"name": "Hood", "local_key": LOCAL_KEY, "ip": "192.168.1.100"},
        product_name="hermes_style_hood",
        device_type="hermes_style_hood",
        integration_mode="hybrid",
    )


def _coordinator(data: dict) -> MagicMock:
    coordinator = MagicMock(spec=KKTKolbeHybridCoordinator)
    coordinator.data = data
    coordinator.last_update_success = True
    coordinator.last_update_success_time = None
    coordinator.update_interval = timedelta(seconds=30)
    coordinator.connection_info = {"state": "online"}
    coordinator.device_state = DeviceState.ONLINE
    coordinator.is_device_available = True
    coordinator._dps_cache = dict(data)
    coordinator.smartlife_client = None
    return coordinator


@pytest.mark.asyncio
async def test_diagnostics_keep_real_dp_values(hass: HomeAssistant) -> None:
    """Values are what explains a wrong entity state, so they stay readable."""
    entry = _entry(hass)
    entry.runtime_data = _runtime(_coordinator({"1": True, "10": "3", "13": 30, "162": "AAAAAAA=", "7": b"\x01\x02"}))

    diag = await async_get_config_entry_diagnostics(hass, entry)

    points = diag["dps"]["data_points"]
    assert points["1"] == {"type": "bool", "value": True}
    assert points["10"] == {"type": "str", "value": "3"}
    assert points["13"] == {"type": "int", "value": 30}
    assert points["162"] == {"type": "str", "value": "AAAAAAA="}
    assert points["7"] == {"type": "bytes", "value": "0102"}


@pytest.mark.asyncio
async def test_diagnostics_long_strings_are_cut(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    entry.runtime_data = _runtime(_coordinator({"200": "x" * 2000}))

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert len(diag["dps"]["data_points"]["200"]["value"]) == 515


@pytest.mark.asyncio
async def test_diagnostics_show_product_and_min_version(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    entry.runtime_data = _runtime(_coordinator({"1": True}))

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["config"]["product_id"] == "ypaixllljc2dcpae"
    assert diag["config"]["category"] == "yyj"
    assert diag["integration"]["ha_minimum_version"] == HA_MINIMUM_VERSION


def test_min_version_matches_hacs_json() -> None:
    with open("hacs.json", encoding="utf-8") as file:
        assert json.load(file)["homeassistant"] == HA_MINIMUM_VERSION


def test_version_matches_manifest() -> None:
    """Diagnostics and device info show const.VERSION; it must be the released one."""
    with open("custom_components/kkt_kolbe/manifest.json", encoding="utf-8") as file:
        assert json.load(file)["version"] == VERSION


@pytest.mark.asyncio
async def test_diagnostics_never_contain_secrets(hass: HomeAssistant) -> None:
    """Local key, API secret, tokens and IP must not be in the file anywhere."""
    entry = _entry(hass)
    device = MagicMock()
    device.is_connected = True
    device.version = "3.3"
    device.device_id = "bf735dfe2ad64fba7cpyhn"
    device.ip_address = "192.168.1.100"
    device.connection_stats = {}
    coordinator = _coordinator({"1": True})
    smartlife = MagicMock()
    smartlife.get_device_diagnostics.return_value = {
        "available": True,
        "product_id": "ypaixllljc2dcpae",
        "local_key": LOCAL_KEY,
        "ip": "192.168.1.100",
        "status": {"switch": True},
    }
    coordinator.smartlife_client = smartlife
    entry.runtime_data = _runtime(coordinator, device)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diag, default=str)

    assert LOCAL_KEY not in dumped
    assert SECRET not in dumped
    assert "192.168.1.100" not in dumped
    assert diag["smartlife_device"]["status"] == {"switch": True}
    assert diag["smartlife_device"]["product_id"] == "ypaixllljc2dcpae"
