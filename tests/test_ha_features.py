"""Tests for the timer end sensor, the fan as main entity, icons and rate limits."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.kkt_kolbe.api import TuyaRateLimitError
from custom_components.kkt_kolbe.base_entity import ICON_TRANSLATION_KEYS
from custom_components.kkt_kolbe.hybrid_coordinator import RATE_LIMIT_DEFAULT_RETRY_AFTER
from custom_components.kkt_kolbe.hybrid_coordinator import KKTKolbeHybridCoordinator

from .test_services_target import DEVICES
from .test_services_target import HOOD_ID
from .test_services_target import _entity_id
from .test_services_target import devices  # noqa: F401  (fixture)

ICONS_FILE = Path(__file__).parent.parent / "custom_components" / "kkt_kolbe" / "icons.json"


async def _report(hass: HomeAssistant, entry, **dps) -> None:
    DEVICES[HOOD_ID].status.update({str(dp.removeprefix("dp")): value for dp, value in dps.items()})
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_timer_end_sensor(hass: HomeAssistant, devices) -> None:  # noqa: F811
    """The countdown DP becomes a stable 'timer ends' timestamp."""
    hood = devices["hood"]
    sensor = _entity_id(hass, hood, "sensor", "_sensor_dp13_timer_end")
    assert hass.states.get(sensor).state == "unknown"

    before = dt_util.utcnow()
    await _report(hass, hood, dp13=15)
    end = dt_util.parse_datetime(hass.states.get(sensor).state)
    assert end is not None
    assert before + timedelta(minutes=15) - timedelta(seconds=1) <= end <= dt_util.utcnow() + timedelta(minutes=15)

    # One minute less a moment later is the same timer: the end time stays put
    await _report(hass, hood, dp13=14)
    assert dt_util.parse_datetime(hass.states.get(sensor).state) == end

    # A new timer moves the end time
    await _report(hass, hood, dp13=30)
    assert dt_util.parse_datetime(hass.states.get(sensor).state) > end + timedelta(minutes=10)

    await _report(hass, hood, dp13=0)
    assert hass.states.get(sensor).state == "unknown"


async def test_fan_is_main_entity(hass: HomeAssistant, devices) -> None:  # noqa: F811
    """The hood fan carries the device name instead of 'Hood Fan'."""
    fan = _entity_id(hass, devices["hood"], "fan", "_fan_dp10_fan")
    entity = er.async_get(hass).async_get(fan)
    assert entity is not None
    assert entity.original_name is None
    assert entity.translation_key == "hood_fan"
    device = dr.async_get(hass).async_get(entity.device_id)
    assert hass.states.get(fan).attributes["friendly_name"] == device.name


async def test_icons_come_from_icons_json(hass: HomeAssistant, devices) -> None:  # noqa: F811
    """Entities with an icons.json entry don't override it with a fixed icon."""
    registry = er.async_get(hass)
    checked = 0
    for entity in er.async_entries_for_config_entry(registry, devices["hood"].entry_id):
        state = hass.states.get(entity.entity_id)
        if state is not None and entity.translation_key in ICON_TRANSLATION_KEYS.get(entity.domain, frozenset()):
            assert "icon" not in state.attributes, entity.entity_id
            checked += 1
    assert checked >= 5


def test_icon_translation_keys_match_icons_json() -> None:
    """The keys read at import are the icons.json entries."""
    entity_icons = json.loads(ICONS_FILE.read_text(encoding="utf-8"))["entity"]
    assert {platform: set(keys) for platform, keys in ICON_TRANSLATION_KEYS.items()} == {
        platform: set(keys) for platform, keys in entity_icons.items()
    }


@pytest.mark.parametrize(("retry_after", "expected"), [(120, 120), (None, RATE_LIMIT_DEFAULT_RETRY_AFTER)])
async def test_rate_limit_pauses_updates(hass: HomeAssistant, retry_after: int | None, expected: int) -> None:
    """A Tuya rate limit hands HA a retry_after, so polling pauses."""
    api_client = MagicMock()
    api_client.get_device_status = AsyncMock(side_effect=TuyaRateLimitError("limit", retry_after=retry_after))
    coordinator = KKTKolbeHybridCoordinator(
        hass=hass, device_id=HOOD_ID, api_client=api_client, update_interval=timedelta(seconds=30)
    )

    coordinator.mark_initial_connect_done()

    with pytest.raises(UpdateFailed) as err:
        await coordinator._async_update_data()

    assert err.value.retry_after == expected
