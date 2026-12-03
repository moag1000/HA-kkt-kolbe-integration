"""Find and update configured KKT Kolbe devices.

A device is a config entry of its own or a subentry of a SmartLife account;
see device_context.py.
"""

from __future__ import annotations

import logging

from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.core import callback

from ..device_context import DeviceContext
from ..device_context import find_device_context
from ..device_context import iter_device_contexts

_LOGGER = logging.getLogger(__name__)


@callback
def configured_device_ids(hass: HomeAssistant) -> set[str]:
    """Return the Tuya device ids that are configured (entries and subentries)."""
    return {device.device_id for device in iter_device_contexts(hass) if device.device_id}


@callback
def find_device_entry(hass: HomeAssistant, device_id: str) -> DeviceContext | None:
    """Return the configured device with a Tuya device id."""
    return find_device_context(hass, device_id)


@callback
def async_update_device_ip(hass: HomeAssistant, device_id: str, ip_address: str) -> bool:
    """Store a new LAN address of a configured device and reload it.

    Without the reload the running connection keeps using the old address
    until Home Assistant restarts. A device that moved often sits in setup
    retry, so that state is reloaded too. Returns True if the address changed.
    """
    device = find_device_context(hass, device_id)
    if device is None or not ip_address or device.data.get(CONF_IP_ADDRESS) == ip_address:
        return False
    _LOGGER.info(
        "Device %s moved from %s to %s, reloading",
        device_id[:8],
        device.data.get(CONF_IP_ADDRESS) or "no address",
        ip_address,
    )
    data = {**device.data, CONF_IP_ADDRESS: ip_address}
    if "host" in data:
        data["host"] = ip_address
    device.async_update_data(hass, data)
    device.async_schedule_reload(hass)
    return True
