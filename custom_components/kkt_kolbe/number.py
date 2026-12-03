"""Number platform for KKT Kolbe devices."""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .base_entity import KKTBaseEntity
from .base_entity import KKTZoneBaseEntity
from .bitfield_utils import BITFIELD_CONFIG
from .bitfield_utils import build_zone_bitfield
from .bitfield_utils import get_zone_value_from_coordinator
from .data import KKTCoordinator
from .device_context import DeviceContext
from .device_context import async_setup_device_entities
from .device_types import get_device_entities

# Limit parallel updates - 0 means unlimited (coordinator-based entities)
PARALLEL_UPDATES = 0

_LOGGER = logging.getLogger(__name__)


def _as_number(value: Any, step: float | None) -> float | None:
    """Convert a DP value for a number entity.

    With a whole-number step, integral values stay ``int``. Casting them to
    ``float`` made HA show ``30.0`` instead of ``30`` in the device view
    (Issue #6). Values that are not numeric become ``None``.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    if float(step or 1).is_integer() and number.is_integer():
        return int(number)
    return number


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the number entities of each device of the entry."""
    await async_setup_device_entities(entry, async_add_entities, partial(_async_setup_device, hass))


async def _async_setup_device(
    hass: HomeAssistant,
    entry: DeviceContext,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up KKT Kolbe number entities."""
    runtime_data = entry.runtime_data
    coordinator = runtime_data.coordinator
    device_type = runtime_data.device_type
    product_name = runtime_data.product_name

    # Check if advanced entities are enabled (default: True)
    enable_advanced = entry.options.get("enable_advanced_entities", True)

    # Prefer device_type (KNOWN_DEVICES key) over product_name (Tuya product ID)
    lookup_key = device_type if device_type not in ("auto", None, "") else product_name

    entities: list[NumberEntity] = []
    number_configs = get_device_entities(lookup_key, "number")

    for config in number_configs:
        # Skip advanced entities if not enabled
        if config.get("advanced", False) and not enable_advanced:
            continue
        if "zone" in config:
            entities.append(KKTKolbeZoneNumber(coordinator, entry, config))
        else:
            entities.append(KKTKolbeNumber(coordinator, entry, config))

    if entities:
        async_add_entities(entities)


class KKTKolbeNumber(KKTBaseEntity, NumberEntity):
    """Representation of a KKT Kolbe number entity."""

    def __init__(
        self,
        coordinator: KKTCoordinator,
        entry: DeviceContext,
        config: dict[str, Any],
    ) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator, entry, config, "number")

        # Set number-specific attributes (support both "min"/"max" and "min_value"/"max_value")
        self._attr_native_min_value = config.get("min", config.get("min_value", 0))
        self._attr_native_max_value = config.get("max", config.get("max_value", 100))
        self._attr_native_step = config.get("step", 1)
        self._attr_native_unit_of_measurement = config.get("unit", config.get("unit_of_measurement"))
        self._set_fallback_icon(self._get_icon())
        self._cached_value: float | None = None

        # Set display precision based on entity type (HA 2025.1+)
        # Timers, filter days, power levels, fan speeds: no decimals
        self._attr_suggested_display_precision = self._get_display_precision()

        # Initialize state from coordinator data
        self._update_cached_state()

    def _get_display_precision(self) -> int:
        """Determine display precision based on entity type."""
        name_lower = self._name.lower()
        # Entities that should show whole numbers only
        if any(kw in name_lower for kw in ["timer", "filter", "speed", "level", "mode", "rgb", "brightness"]):
            return 0
        # Temperature might need 1 decimal
        if "temperature" in name_lower:
            return 1
        # Default: no decimals for most KKT entities
        return 0

    def _get_icon(self) -> str:
        """Get appropriate icon for the number entity."""
        name_lower = self._name.lower()

        if "timer" in name_lower:
            return "mdi:timer-outline"
        elif "temperature" in name_lower:
            return "mdi:thermometer"
        elif "power" in name_lower:
            return "mdi:lightning-bolt"
        elif "level" in name_lower:
            return "mdi:gauge"

        return "mdi:numeric"

    def _update_cached_state(self) -> None:
        """Update the cached state from coordinator data."""
        value = self._get_data_point_value()
        self._cached_value = _as_number(value, self._attr_native_step)

    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        return self._cached_value

    async def async_set_native_value(self, value: float) -> None:
        """Set the number value."""
        int_value = int(value)

        # Shown at once (pending write, see KKTBaseEntity._async_set_data_point)
        await self._async_set_data_point(self._dp, int_value)

        self._log_entity_state("Set Value", f"DP {self._dp} set to {int_value}")


class KKTKolbeZoneNumber(KKTZoneBaseEntity, NumberEntity):
    """Zone-specific number entity for KKT Kolbe devices."""

    def __init__(
        self,
        coordinator: KKTCoordinator,
        entry: DeviceContext,
        config: dict[str, Any],
    ) -> None:
        """Initialize the zone number entity."""
        super().__init__(coordinator, entry, config, "number")

        # Set number-specific attributes
        self._attr_native_min_value = config.get("min_value", 0)
        self._attr_native_max_value = config.get("max_value", 25)
        self._attr_native_step = config.get("step", 1)
        self._attr_native_unit_of_measurement = config.get("unit_of_measurement")
        self._attr_icon = self._get_icon()
        self._cached_value: float | None = None

        # Zone values are typically integers (power level 0-9, etc.) - no decimals
        self._attr_suggested_display_precision = 0

        # Initialize state from coordinator data
        self._update_cached_state()

    def _get_icon(self) -> str:
        """Get appropriate icon for the zone number entity."""
        name_lower = self._name.lower()

        if "timer" in name_lower:
            return "mdi:timer"
        elif "power" in name_lower or "level" in name_lower:
            return "mdi:gauge"
        elif "temperature" in name_lower:
            return "mdi:thermometer"

        return "mdi:numeric"

    def _update_cached_state(self) -> None:
        """Update the cached state from coordinator data."""
        # Pending writes are part of the effective DPs (a stale poll cannot
        # snap the slider back, Issue #6), so the value is always derived.
        # Check if this DP uses bitfield encoding
        if self._zone is not None and self._dp in BITFIELD_CONFIG and BITFIELD_CONFIG[self._dp]["type"] == "value":
            # Use bitfield utilities for Base64-encoded RAW data
            value = get_zone_value_from_coordinator(self.coordinator, self._dp, self._zone)
            self._cached_value = _as_number(value, self._attr_native_step)
            return

        # Fallback to legacy integer bitfield handling (raw, not bit-decoded)
        raw_value = self._raw_dp_value(self._dp)
        if raw_value is None:
            self._cached_value = None
            return

        # For zone-specific values, extract from bitfield if needed
        if self._zone is not None and isinstance(raw_value, int) and raw_value > 255:
            # Extract zone-specific value from bitfield
            zone_offset = (self._zone - 1) * 8
            zone_mask = 0xFF << zone_offset
            zone_value = (raw_value & zone_mask) >> zone_offset
            self._cached_value = _as_number(zone_value, self._attr_native_step)
        else:
            self._cached_value = _as_number(raw_value, self._attr_native_step)

    @property
    def native_value(self) -> float | None:
        """Return the current zone value."""
        return self._cached_value

    async def async_set_native_value(self, value: float) -> None:
        """Set the zone number value.

        Zone values share one DP per kind (DP 162 holds the power level of all
        five zones), so the write is built from the effective DP value: the
        reported value with pending writes overlaid. Setting zone 2 right after
        zone 1 therefore keeps zone 1's new value instead of resetting it to
        the last reported one. The write shows at once and rolls back on
        failure (see KKTBaseEntity._async_set_data_point).
        """
        int_value = int(value)
        raw_value: Any
        if self._zone is not None and self._dp in BITFIELD_CONFIG and BITFIELD_CONFIG[self._dp]["type"] == "value":
            # Base64 RAW bitfield
            raw_value = build_zone_bitfield(self._raw_dp_value(self._dp), self._dp, self._zone, int_value)
        else:
            current_data = self._raw_dp_value(self._dp)
            if (
                self._zone is not None
                and isinstance(current_data, int)
                and not isinstance(current_data, bool)
                and current_data > 255
            ):
                # Legacy integer bitfield: patch just this zone's byte
                zone_offset = (self._zone - 1) * 8
                zone_mask = 0xFF << zone_offset
                raw_value = (current_data & ~zone_mask) | ((int_value & 0xFF) << zone_offset)
            else:
                # Simple scalar value
                raw_value = int_value

        await self._async_set_data_point(self._dp, raw_value)
        self._log_entity_state("Set Zone Value", f"Zone {self._zone}, DP {self._dp} set to {int_value}")
