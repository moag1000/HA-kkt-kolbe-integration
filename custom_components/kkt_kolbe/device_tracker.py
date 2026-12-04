"""Device tracker for monitoring stale devices - Gold Tier requirement."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Consider device stale if not seen for 30 days
STALE_DEVICE_THRESHOLD = timedelta(days=30)

# Check for stale devices every 24 hours
CLEANUP_INTERVAL = timedelta(hours=24)


class StaleDeviceTracker:
    """Track and clean up stale devices."""

    def __init__(self, hass: HomeAssistant):
        """Initialize the device tracker."""
        self.hass = hass
        self._cleanup_task: Callable[[], None] | None = None
        self._initial_cleanup_handle: Callable[[], None] | None = None
        self._tracked_devices: set[str] = set()

    async def async_start(self) -> None:
        """Start the stale device tracker."""
        # Schedule periodic cleanup
        self._cleanup_task = async_track_time_interval(self.hass, self._async_cleanup_stale_devices, CLEANUP_INTERVAL)
        _LOGGER.info("Stale device tracker started")

        # Run initial cleanup after 1 hour
        self._initial_cleanup_handle = async_call_later(self.hass, 3600, self._schedule_initial_cleanup)

    @callback
    def _schedule_initial_cleanup(self, _now: datetime | None = None) -> None:
        """Schedule the initial cleanup."""
        self._initial_cleanup_handle = None
        self.hass.async_create_background_task(
            self._async_cleanup_stale_devices(None), "kkt_kolbe_initial_stale_device_cleanup"
        )

    async def async_stop(self) -> None:
        """Stop the stale device tracker."""
        if self._initial_cleanup_handle:
            self._initial_cleanup_handle()  # async_call_later returns a cancel callback
            self._initial_cleanup_handle = None
        if self._cleanup_task:
            self._cleanup_task()
            self._cleanup_task = None
        _LOGGER.info("Stale device tracker stopped")

    @callback
    def track_device(self, device_id: str) -> None:
        """Mark a device as active/seen."""
        self._tracked_devices.add(device_id)

    async def _async_cleanup_stale_devices(self, now: datetime | None) -> None:
        """Clean up stale devices."""
        try:
            device_reg = dr.async_get(self.hass)
            entity_reg = er.async_get(self.hass)

            # Get all KKT Kolbe config entries
            config_entries = self.hass.config_entries.async_entries(DOMAIN)

            removed_count = 0
            # Check devices for each config entry
            for entry in config_entries:
                devices = dr.async_entries_for_config_entry(device_reg, entry.entry_id)

                for device in devices:
                    # Check if device is stale
                    if await self._is_device_stale(device, entity_reg):
                        _LOGGER.info(
                            f"Removing stale device: {device.name} "
                            f"(ID: {device.id}, not seen for {STALE_DEVICE_THRESHOLD.days} days)"
                        )

                        # Remove the device (this also removes its entities)
                        device_reg.async_remove_device(device.id)
                        removed_count += 1

            if removed_count > 0:
                _LOGGER.info(f"Removed {removed_count} stale device(s)")
            else:
                _LOGGER.debug("No stale devices found during cleanup")

        except Exception as e:
            _LOGGER.error(f"Error during stale device cleanup: {e}", exc_info=True)

    async def _is_device_stale(self, device: dr.DeviceEntry, entity_reg: er.EntityRegistry) -> bool:
        """Check if a device is stale (not seen recently)."""
        try:
            # Get all entities for this device
            entities = er.async_entries_for_device(entity_reg, device.id)

            if not entities:
                # No entities = device not properly initialized, could be stale
                # But be conservative - only remove if old
                if device.created_at:
                    # Registry timestamps are timezone-aware (UTC)
                    age = dt_util.utcnow() - device.created_at
                    return bool(age > STALE_DEVICE_THRESHOLD)
                return False

            # Check if any entity has been updated recently
            now = dt_util.utcnow()
            for entity in entities:
                # If entity is available, device is not stale
                state = self.hass.states.get(entity.entity_id)
                if state and state.state != "unavailable":
                    return False

                # Check when entity was last updated
                if state and state.last_updated:
                    time_since_update = now - state.last_updated
                    if time_since_update < STALE_DEVICE_THRESHOLD:
                        return False

            # Check if device has active config entry
            # HA 2026.8+: a device belongs to exactly one config entry
            entry = self.hass.config_entries.async_get_entry(device.config_entry_id)
            if entry and not entry.disabled_by:
                # Config entry is active, check the device's coordinator
                # (a SmartLife account holds several devices)
                from .device_context import device_contexts

                tuya_ids = {identifier for domain, identifier in device.identifiers if domain == DOMAIN}
                coordinator = next(
                    (
                        getattr(getattr(context, "runtime_data", None), "coordinator", None)
                        for context in device_contexts(entry)
                        if context.device_id in tuya_ids
                    ),
                    None,
                )
                if coordinator and coordinator.last_update_success:
                    # Coordinator is working, device is not stale
                    return False

            # All checks failed - device appears stale
            _LOGGER.debug(
                f"Device {device.name} appears stale: All entities unavailable for >{STALE_DEVICE_THRESHOLD.days} days"
            )
            return True

        except Exception as e:
            _LOGGER.error(f"Error checking if device {device.id} is stale: {e}")
            return False  # Conservative: don't remove if check fails


# Global tracker instance
_tracker_instance = None


async def async_start_tracker(hass: HomeAssistant) -> None:
    """Start the stale device tracker."""
    global _tracker_instance

    if _tracker_instance is None:
        _tracker_instance = StaleDeviceTracker(hass)
        await _tracker_instance.async_start()


async def async_stop_tracker() -> None:
    """Stop the stale device tracker."""
    global _tracker_instance

    if _tracker_instance:
        await _tracker_instance.async_stop()
        _tracker_instance = None


def track_device_activity(device_id: str) -> None:
    """Mark a device as active."""
    global _tracker_instance

    if _tracker_instance:
        _tracker_instance.track_device(device_id)
