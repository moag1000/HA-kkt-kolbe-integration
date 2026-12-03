"""Find and update the config entries of configured KKT Kolbe devices."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.core import callback

from ..const import DOMAIN
from ..const import ENTRY_TYPE_ACCOUNT

_LOGGER = logging.getLogger(__name__)


@callback
def device_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return the config entries that stand for one device (not accounts)."""
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.data.get("entry_type") != ENTRY_TYPE_ACCOUNT
    ]


@callback
def configured_device_ids(hass: HomeAssistant) -> set[str]:
    """Return the Tuya device ids that already have a config entry."""
    return {str(entry.data["device_id"]) for entry in device_entries(hass) if entry.data.get("device_id")}


@callback
def find_device_entry(hass: HomeAssistant, device_id: str) -> ConfigEntry | None:
    """Return the config entry of a Tuya device id, if configured."""
    return next((entry for entry in device_entries(hass) if entry.data.get("device_id") == device_id), None)


@callback
def async_update_device_ip(hass: HomeAssistant, device_id: str, ip_address: str) -> bool:
    """Store a new LAN address of a configured device and reload it.

    Without the reload the running connection keeps using the old address
    until Home Assistant restarts. Returns True if the address changed.
    """
    entry = find_device_entry(hass, device_id)
    if entry is None or not ip_address or entry.data.get(CONF_IP_ADDRESS) == ip_address:
        return False
    _LOGGER.info(
        "Device %s moved from %s to %s, reloading",
        device_id[:8],
        entry.data.get(CONF_IP_ADDRESS) or "no address",
        ip_address,
    )
    data = {**entry.data, CONF_IP_ADDRESS: ip_address}
    if "host" in data:
        data["host"] = ip_address
    hass.config_entries.async_update_entry(entry, data=data)
    # A device that moved often sits in setup retry; try the new address now
    if entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
        hass.config_entries.async_schedule_reload(entry.entry_id)
    return True
