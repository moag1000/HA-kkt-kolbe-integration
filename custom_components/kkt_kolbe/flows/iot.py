"""Config flow steps for the Tuya IoT Platform (developer account)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from ..api_manager import GlobalAPIManager
from ..const import DEFAULT_API_ENDPOINT
from ..discovery import async_start_discovery
from ..discovery import get_discovered_devices
from ..helpers.entries import configured_device_ids
from ..helpers.validation import is_private_ip
from ..helpers.validation import validate_api_credentials
from .common import URL_PLACEHOLDERS
from .common import KKTFlowBase
from .common import api_credentials_schema
from .common import api_device_info
from .common import endpoint_for_region

_LOGGER = logging.getLogger(__name__)

LOCAL_IP_SCAN_SECONDS = 6.0


async def async_find_local_ip(hass: Any, device_id: str, timeout: float = LOCAL_IP_SCAN_SECONDS) -> str | None:
    """Return the LAN address of a device seen by the UDP listener, if any."""
    await async_start_discovery(hass)
    for _ in range(int(timeout)):
        found = get_discovered_devices().get(device_id) or {}
        ip_address = found.get("ip") or found.get("ip_address")
        if ip_address and is_private_ip(ip_address):
            return str(ip_address)
        await asyncio.sleep(1)
    return None


class IoTPlatformSteps(KKTFlowBase):
    """Add a device with Tuya IoT Platform credentials."""

    async def async_step_api_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Use stored credentials or ask for them."""
        if await GlobalAPIManager(self.hass).async_has_stored_credentials():
            return self.async_show_menu(
                step_id="api_only",
                menu_options=["api_use_stored", "api_credentials"],
                description_placeholders={"stored_api_info": GlobalAPIManager(self.hass).get_api_info_summary()},
            )
        return await self.async_step_api_credentials()

    async def async_step_api_use_stored(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List the devices of the stored Tuya IoT Platform project."""
        credentials = await self._async_stored_api_credentials()
        if not credentials:
            return await self.async_step_api_credentials()
        error = await self._async_load_api_devices(credentials)
        if error:
            return await self.async_step_api_credentials(error=error)
        return await self.async_step_api_device_selection()

    async def async_step_api_credentials(
        self, user_input: dict[str, Any] | None = None, error: str | None = None
    ) -> ConfigFlowResult:
        """Enter Tuya IoT Platform credentials."""
        errors: dict[str, str] = {"base": error} if error else {}
        if user_input is not None:
            errors = validate_api_credentials(user_input)
            if not errors:
                credentials = {
                    "client_id": user_input["api_client_id"].strip(),
                    "client_secret": user_input["api_client_secret"].strip(),
                    "endpoint": endpoint_for_region(user_input["api_endpoint"]),
                }
                if not (load_error := await self._async_load_api_devices(credentials)):
                    await GlobalAPIManager(self.hass).async_store_api_credentials(
                        credentials["client_id"], credentials["client_secret"], credentials["endpoint"]
                    )
                    return await self.async_step_api_device_selection()
                errors["base"] = load_error

        stored = await self._async_stored_api_credentials() or {}
        return self.async_show_form(
            step_id="api_credentials",
            data_schema=api_credentials_schema(
                client_id=(user_input or {}).get("api_client_id") or stored.get("client_id", ""),
                endpoint=endpoint_for_region(user_input["api_endpoint"])
                if user_input
                else stored.get("endpoint", DEFAULT_API_ENDPOINT),
            ),
            errors=errors,
            description_placeholders=URL_PLACEHOLDERS,
        )

    async def _async_load_api_devices(self, credentials: dict[str, str]) -> str | None:
        """Fetch the project's KKT devices; return an error key on failure."""
        try:
            devices = await self._async_fetch_api_devices(
                credentials["client_id"], credentials["client_secret"], credentials["endpoint"]
            )
        except Exception as err:  # shown as a form error
            _LOGGER.warning("Tuya IoT Platform device list failed: %s", err)
            return "api_test_failed"
        configured = configured_device_ids(self.hass)
        self._api_info = dict(credentials)
        self._discovered_devices = {
            info["device_id"]: info for info in map(api_device_info, devices) if info["device_id"] not in configured
        }
        if not devices:
            return "no_kkt_devices_found"
        if not self._discovered_devices:
            return "all_devices_configured"
        return None

    async def async_step_api_device_selection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick one of the project's devices."""
        if user_input and (info := self._discovered_devices.get(user_input.get("selected_device", ""))):
            self._device_info = dict(info)
            self._local_key = info.get("local_key")
            if info.get("ip") and is_private_ip(info["ip"]):
                return await self._async_create_api_entry()
            # The cloud reports the WAN address (or none); look for the LAN one
            return await self.async_step_api_find_ip()

        options = [
            selector.SelectOptionDict(
                value=device_id, label=f"{info.get('friendly_type') or info['name']} ({info['name']})"
            )
            for device_id, info in self._discovered_devices.items()
        ]
        return self.async_show_form(
            step_id="api_device_selection",
            data_schema=vol.Schema(
                {
                    vol.Required("selected_device"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={"device_count": str(len(options))},
        )

    async def async_step_api_find_ip(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Look for the LAN address of the selected device."""
        device_id = str(self._device_info["device_id"])
        if progress := self._async_progress("api_find_ip", "find_ip", async_find_local_ip(self.hass, device_id)):
            return progress
        local_ip = self._async_take_progress_result()
        if local_ip:
            self._device_info["ip"] = local_ip
        else:
            _LOGGER.warning(
                "No LAN address found for %s; only the cloud connection will work until one is set "
                "under Reconfigure > Connection",
                device_id[:8],
            )
            self._device_info["ip"] = None
        return self.async_show_progress_done(next_step_id="api_create")

    async def async_step_api_create(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry after the address lookup."""
        return await self._async_create_api_entry()

    async def _async_create_api_entry(self) -> ConfigFlowResult:
        return await self._async_create_device_entry(
            local_key=self._local_key,
            integration_mode="api_discovery",
            api_credentials=self._api_info,
        )
