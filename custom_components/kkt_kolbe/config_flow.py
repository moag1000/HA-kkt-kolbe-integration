"""Config flow for the KKT Kolbe integration.

The steps are grouped by setup path in the flows package:

- flows/smartlife.py: SmartLife / Tuya Smart app login (QR code)
- flows/local.py: local discovery, smart discovery, manual setup, local key
- flows/iot.py: Tuya IoT Platform (developer account)
- flows/manage.py: reauthentication and reconfiguration
- flows/options.py: options of a device entry
- flows/subentry.py: devices of a SmartLife account (subentries)
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.config_entries import ConfigSubentryFlow
from homeassistant.config_entries import OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api_manager import GlobalAPIManager
from .const import DOMAIN
from .const import ENTRY_TYPE_ACCOUNT
from .device_context import SUBENTRY_TYPE_DEVICE
from .device_types import KNOWN_DEVICES
from .discovery import async_record_mdns_device
from .flows.common import URL_PLACEHOLDERS
from .flows.iot import IoTPlatformSteps
from .flows.local import LocalSetupSteps
from .flows.manage import ManageEntrySteps
from .flows.options import KKTKolbeOptionsFlow
from .flows.subentry import DeviceSubentryFlow
from .helpers.device_detection import detect_device_type_from_api
from .helpers.device_detection import detect_device_type_from_device_id
from .helpers.device_detection import friendly_type_for
from .helpers.entries import async_update_device_ip
from .helpers.entries import find_device_entry

_LOGGER = logging.getLogger(__name__)


def _zeroconf_info_as_dict(discovery_info: ZeroconfServiceInfo | dict[str, Any]) -> dict[str, Any]:
    """Normalize zeroconf discovery data to a plain dict.

    Home Assistant hands over a ZeroconfServiceInfo; the integration's own
    mDNS listener (discovery.py) starts the same step with a dict.
    """
    if isinstance(discovery_info, dict):
        return discovery_info
    return {
        "host": discovery_info.host,
        "name": discovery_info.name,
        "properties": dict(discovery_info.properties or {}),
    }


class KKTKolbeConfigFlow(ManageEntrySteps, LocalSetupSteps, IoTPlatformSteps, domain=DOMAIN):
    """Handle a config flow for KKT Kolbe."""

    # 3: devices of a SmartLife account are subentries of the account entry
    VERSION = 3
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Get the options flow for this handler."""
        return KKTKolbeOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """Only device entries have options; an account entry is just a login."""
        return config_entry.data.get("entry_type") != ENTRY_TYPE_ACCOUNT

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        """A SmartLife account holds its devices as subentries."""
        if config_entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT:
            return {SUBENTRY_TYPE_DEVICE: DeviceSubentryFlow}
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose how to add the device."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["smartlife", "smart_discovery", "discovery", "manual", "api_only"],
            description_placeholders=URL_PLACEHOLDERS,
        )

    # ------------------------------------------------------------------
    # Zeroconf
    # ------------------------------------------------------------------

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Handle an mDNS announcement of a Tuya device.

        A configured device only gets its address updated. A new one is
        offered for one-click setup when the stored Tuya IoT Platform
        credentials provide its local key; otherwise the flow aborts without a
        unique_id, so it does not block a SmartLife or smart discovery flow
        for the same device.
        """
        info = _zeroconf_info_as_dict(discovery_info)
        host = info.get("host") or info.get("ip")
        device_id = info.get("device_id") or (info.get("properties") or {}).get("id")
        if not device_id:
            name = str(info.get("name") or "")
            if name.startswith("bf") and len(name) >= 20:
                device_id = name.split(".")[0]
        if not device_id:
            return self.async_abort(reason="no_device_id")

        async_record_mdns_device(str(device_id), str(host) if host else None)

        if find_device_entry(self.hass, device_id) is not None:
            if host:
                async_update_device_ip(self.hass, device_id, str(host))
            return self.async_abort(reason="already_configured")

        api_manager = GlobalAPIManager(self.hass)
        if not await api_manager.async_has_stored_credentials():
            return self.async_abort(reason="no_local_key")

        device_type, product_name, friendly_type = detect_device_type_from_device_id(device_id)
        self._device_info = {
            "device_id": device_id,
            "ip": host,
            "name": info.get("name") or f"KKT Device {device_id[:8]}",
            "device_type": device_type,
            "product_name": product_name,
            "friendly_type": friendly_type,
            "source": "zeroconf",
        }
        try:
            api_devices = await api_manager.get_kkt_devices_from_api()
        except Exception as err:  # without the cloud there is no local key
            _LOGGER.debug("Zeroconf: Tuya IoT Platform lookup failed: %s", err)
            api_devices = []
        if api_device := next((d for d in api_devices if d.get("id") == device_id), None):
            self._enrich_from_api(api_device)

        if not (self._device_info.get("local_key") and host):
            _LOGGER.debug("Zeroconf: no local key for %s, leaving it to the other setup paths", device_id[:8])
            return self.async_abort(reason="no_local_key")

        self.context["title_placeholders"] = {"name": str(self._device_info["friendly_type"])}
        return await self.async_step_zeroconf_confirm()

    def _enrich_from_api(self, api_device: dict[str, Any]) -> None:
        """Add local key, model and name from the Tuya IoT Platform."""
        info = self._device_info
        info.update(
            local_key=api_device.get("local_key"),
            product_id=api_device.get("product_id"),
            icon_url=api_device.get("icon"),
        )
        if api_name := api_device.get("name") or api_device.get("product_name"):
            info["name"] = api_name
        # The device_id pattern is more reliable than the cloud category
        if info.get("device_type") not in KNOWN_DEVICES:
            device_type, product_name = detect_device_type_from_api(api_device)
            if device_type != "auto":
                info.update(device_type=device_type, product_name=product_name)
        info["friendly_type"] = friendly_type_for(
            str(info.get("device_type")), api_device.get("product_name") or "KKT Kolbe Device"
        )

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm the one-click setup of a discovered device."""
        if user_input is not None:
            return await self._async_create_device_entry(
                local_key=self._device_info.get("local_key"),
                integration_mode="hybrid",
                api_credentials=await self._async_stored_api_credentials(),
            )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={
                "device_name": str(self._device_info.get("name")),
                "device_id": str(self._device_info["device_id"])[:8],
                "ip_address": str(self._device_info.get("ip")),
                "product_name": str(self._device_info.get("friendly_type")),
            },
        )
