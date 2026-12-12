"""Tests for smart discovery (local scan + Tuya IoT Platform data)."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.kkt_kolbe import smart_discovery
from custom_components.kkt_kolbe.smart_discovery import SmartDiscovery
from custom_components.kkt_kolbe.smart_discovery import SmartDiscoveryResult

HERMES_STYLE_ID = "bf735dfe2ad64fba7cpyhn"  # matches the HERMES & STYLE pattern
UNKNOWN_ID = "bf00000000000000000000"
COOKTOP_ID = "bf5592b47738c5b46e1234"


@pytest.fixture
def local_scan() -> Generator[dict[str, dict]]:
    """What the UDP/mDNS cache returns; no real scan, no waiting."""
    found: dict[str, dict] = {}
    with (
        patch.object(smart_discovery, "async_start_discovery", AsyncMock()),
        patch.object(smart_discovery, "get_discovered_devices", lambda: dict(found)),
        patch.object(smart_discovery.asyncio, "sleep", AsyncMock()),
    ):
        yield found


def _discovery(hass: HomeAssistant, *, creds: bool, api_devices: list[dict] | None = None) -> SmartDiscovery:
    instance = SmartDiscovery(hass)
    instance._api_manager = AsyncMock()
    instance._api_manager.async_has_stored_credentials.return_value = creds
    instance._api_manager.get_kkt_devices_from_api.return_value = api_devices or []
    return instance


async def test_local_device_detected_by_id_pattern(hass: HomeAssistant, local_scan) -> None:
    local_scan[HERMES_STYLE_ID] = {"ip": "192.168.1.60", "discovered_via": "UDP", "device_type": "auto"}

    result = await _discovery(hass, creds=False).async_discover(local_timeout=0)

    device = result[HERMES_STYLE_ID]
    assert device.device_type == "hermes_style_hood"
    assert device.friendly_type
    assert device.ip_address == "192.168.1.60"
    # No API, no local key
    assert not device.ready_to_add
    assert not device.api_enriched


async def test_udp_detection_kept_when_id_unknown(hass: HomeAssistant, local_scan) -> None:
    """A model the UDP product key revealed is not thrown away."""
    local_scan[UNKNOWN_ID] = {
        "ip": "192.168.1.61",
        "device_type": "flat_hood",
        "product_name": "luoxakxm2vm9azwu",
        "friendly_type": "FLAT Hood",
    }

    result = await _discovery(hass, creds=False).async_discover(local_timeout=0)

    assert result[UNKNOWN_ID].device_type == "flat_hood"
    assert result[UNKNOWN_ID].friendly_type == "FLAT Hood"


async def test_api_adds_local_key_and_makes_ready(hass: HomeAssistant, local_scan) -> None:
    local_scan[HERMES_STYLE_ID] = {"ip": "192.168.1.60"}
    api = [{"id": HERMES_STYLE_ID, "local_key": "0123456789abcdef", "category": "yyj", "name": "Küche Haube"}]

    instance = _discovery(hass, creds=True, api_devices=api)
    result = await instance.async_discover(local_timeout=0)

    device = result[HERMES_STYLE_ID]
    assert device.local_key == "0123456789abcdef"
    assert device.tuya_category == "yyj"
    assert device.api_enriched
    assert device.ready_to_add
    # Pattern detection wins over the API category guess
    assert device.device_type == "hermes_style_hood"
    assert list(instance.get_ready_devices()) == [HERMES_STYLE_ID]
    assert instance.get_pending_devices() == {}


async def test_api_only_device_is_added(hass: HomeAssistant, local_scan) -> None:
    """A device the scan missed (other subnet) still shows, with its cloud IP."""
    api = [{"id": COOKTOP_ID, "local_key": "0123456789abcdef", "ip": "10.0.0.5", "name": "Kochfeld"}]

    result = await _discovery(hass, creds=True, api_devices=api).async_discover(local_timeout=0)

    assert result[COOKTOP_ID].discovered_via == "API"
    assert result[COOKTOP_ID].ready_to_add


async def test_api_failure_keeps_local_results(hass: HomeAssistant, local_scan) -> None:
    local_scan[HERMES_STYLE_ID] = {"ip": "192.168.1.60"}
    instance = _discovery(hass, creds=True)
    instance._api_manager.get_kkt_devices_from_api.side_effect = RuntimeError("cloud down")

    result = await instance.async_discover(local_timeout=0)

    assert list(result) == [HERMES_STYLE_ID]
    assert not result[HERMES_STYLE_ID].api_enriched


async def test_enrich_disabled_skips_api(hass: HomeAssistant, local_scan) -> None:
    instance = _discovery(hass, creds=True)
    await instance.async_discover(local_timeout=0, enrich_with_api=False)
    instance._api_manager.get_kkt_devices_from_api.assert_not_awaited()


async def test_api_only_discovery(hass: HomeAssistant) -> None:
    api = [
        {"id": HERMES_STYLE_ID, "local_key": "0123456789abcdef", "ip": "192.168.1.60"},
        {"id": COOKTOP_ID, "local_key": None},
        {"name": "no id, skipped"},
    ]
    result = await _discovery(hass, creds=True, api_devices=api).async_discover_api_only()

    assert set(result) == {HERMES_STYLE_ID, COOKTOP_ID}
    assert result[HERMES_STYLE_ID].ready_to_add
    assert not result[COOKTOP_ID].ready_to_add


async def test_api_only_discovery_without_credentials(hass: HomeAssistant) -> None:
    instance = _discovery(hass, creds=False)
    assert await instance.async_discover_api_only() == {}
    instance._api_manager.get_kkt_devices_from_api.assert_not_awaited()


def test_result_dict_and_label() -> None:
    ready = SmartDiscoveryResult(
        device_id=HERMES_STYLE_ID, name="Hood", ip_address="192.168.1.60", ready_to_add=True, friendly_type="HERMES"
    )
    pending = SmartDiscoveryResult(device_id=HERMES_STYLE_ID, name="")

    assert ready.to_dict()["ip"] == ready.to_dict()["ip_address"] == "192.168.1.60"
    assert ready.display_label == "✅ HERMES (192.168.1.60)"
    assert pending.display_label == f"🔑 KKT Kolbe {HERMES_STYLE_ID[:8]} (?)"
