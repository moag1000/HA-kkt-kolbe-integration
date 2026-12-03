"""Config flow steps that add a device over the local network."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.helpers import selector

from ..discovery import async_start_discovery
from ..discovery import get_discovered_devices
from ..helpers.device_detection import detect_device_type_from_device_id
from ..helpers.device_detection import friendly_type_for
from ..helpers.entries import configured_device_ids
from ..helpers.validation import is_valid_device_id
from ..helpers.validation import is_valid_ip
from ..helpers.validation import is_valid_local_key
from ..smart_discovery import SmartDiscovery
from .common import URL_PLACEHOLDERS
from .common import KKTFlowBase
from .common import device_type_selector
from .common import password_selector
from .common import product_name_for

_LOGGER = logging.getLogger(__name__)

# Tuya devices announce themselves every few seconds on UDP 6666/6667
LOCAL_SCAN_SECONDS = 15
SMART_SCAN_SECONDS = 8.0


def _discovery_label(device_id: str, device: dict[str, Any]) -> str:
    """Label of a locally discovered device: model or name, plus address."""
    name = device.get("friendly_type") or device.get("name") or ""
    if not name or name == device_id or name.startswith("KKT Device"):
        product_name = str(device.get("product_name") or "")
        name = product_name if product_name and not (len(product_name) > 12 and product_name.isalnum()) else ""
    name = name or f"KKT Kolbe {device_id[:8]}"
    ip_address = device.get("ip") or device.get("host") or "?"
    return f"{name} ({ip_address})"


class LocalSetupSteps(KKTFlowBase):
    """Local discovery, smart discovery, manual setup and the local key."""

    # ------------------------------------------------------------------
    # Local discovery (network scan only)
    # ------------------------------------------------------------------

    async def async_step_discovery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Scan the network for Tuya devices."""
        if progress := self._async_progress("discovery", "local_scan", self._async_scan_local()):
            return progress
        try:
            found: dict[str, dict[str, Any]] = self._async_take_progress_result()
        except Exception as err:  # shown as "nothing found"
            _LOGGER.warning("Local discovery failed: %s", err)
            found = {}
        configured = configured_device_ids(self.hass)
        self._discovery_data = {device_id: info for device_id, info in found.items() if device_id not in configured}
        return self.async_show_progress_done(
            next_step_id="discovery_select" if self._discovery_data else "discovery_none"
        )

    async def _async_scan_local(self) -> dict[str, dict[str, Any]]:
        """Return the devices the UDP listener has seen.

        The listener runs since Home Assistant started, so a device that is
        not configured yet is usually there already and no wait is needed.
        """
        await async_start_discovery(self.hass)
        configured = configured_device_ids(self.hass)
        if not set(get_discovered_devices()) - configured:
            await asyncio.sleep(LOCAL_SCAN_SECONDS)
        return dict(get_discovered_devices())

    async def async_step_discovery_none(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Nothing new on the network: search again or enter the device by hand."""
        return self.async_show_menu(step_id="discovery_none", menu_options=["discovery_retry", "manual"])

    async def async_step_discovery_retry(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Run the local scan again."""
        self._discovery_data = {}
        return await self.async_step_discovery()

    async def async_step_discovery_select(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick one of the discovered devices."""
        errors: dict[str, str] = {}
        # After the scan the step is entered with the input of the menu that
        # started it, so only a submitted selection counts
        if user_input is not None and "selected_device" in user_input:
            device_id = user_input["selected_device"]
            if device := self._discovery_data.get(device_id):
                device_type, product_name, friendly_type = detect_device_type_from_device_id(device_id)
                self._device_info = {
                    "device_id": device_id,
                    "ip": device.get("ip") or device.get("host"),
                    "name": device.get("name") or friendly_type,
                    "device_type": device_type,
                    "product_name": device.get("product_name") or product_name,
                    "friendly_type": friendly_type if device_type != "auto" else None,
                    "source": "discovery",
                }
                return await self.async_step_authentication()
            errors["base"] = "device_not_found"

        options = [
            selector.SelectOptionDict(value=device_id, label=_discovery_label(device_id, device))
            for device_id, device in self._discovery_data.items()
        ]
        return self.async_show_form(
            step_id="discovery_select",
            data_schema=vol.Schema(
                {
                    vol.Required("selected_device"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
                    )
                }
            ),
            errors=errors,
            description_placeholders={"found_devices": str(len(options))},
        )

    # ------------------------------------------------------------------
    # Smart discovery (network scan + Tuya IoT Platform)
    # ------------------------------------------------------------------

    async def async_step_smart_discovery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Scan the network and complete the devices from the Tuya IoT Platform."""
        if progress := self._async_progress(
            "smart_discovery",
            "smart_scan",
            SmartDiscovery(self.hass).async_discover(local_timeout=SMART_SCAN_SECONDS, enrich_with_api=True),
        ):
            return progress
        try:
            found: dict[str, Any] = self._async_take_progress_result()
        except Exception as err:  # shown as "nothing found"
            _LOGGER.warning("Smart discovery failed: %s", err)
            found = {}
        configured = configured_device_ids(self.hass)
        self._smart_discovery_results = {
            device_id: result for device_id, result in found.items() if device_id not in configured
        }
        return self.async_show_progress_done(
            next_step_id="smart_discovery_select" if self._smart_discovery_results else "smart_discovery_none"
        )

    async def async_step_smart_discovery_none(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Nothing new found: search again or enter the device by hand."""
        return self.async_show_menu(step_id="smart_discovery_none", menu_options=["smart_discovery_retry", "manual"])

    async def async_step_smart_discovery_retry(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Run smart discovery again."""
        self._smart_discovery_results = {}
        return await self.async_step_smart_discovery()

    async def async_step_smart_discovery_select(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a device; complete ones are added right away."""
        if user_input and (result := self._smart_discovery_results.get(user_input.get("selected_device", ""))):
            self._device_info = {
                **result.to_dict(),
                "ip": result.ip_address,
                "product_name": result.product_name or "auto",
                "icon_url": getattr(result, "icon_url", None),
                "source": "smart_discovery",
            }
            if result.ready_to_add:
                credentials = await self._async_stored_api_credentials() if result.api_enriched else None
                return await self._async_create_device_entry(
                    local_key=result.local_key,
                    integration_mode="hybrid" if result.api_enriched else "manual",
                    api_credentials=credentials,
                )
            return await self.async_step_authentication()

        results = sorted(
            self._smart_discovery_results.values(), key=lambda result: (not result.ready_to_add, result.display_label)
        )
        options = [selector.SelectOptionDict(value=result.device_id, label=result.display_label) for result in results]
        return self.async_show_form(
            step_id="smart_discovery_select",
            data_schema=vol.Schema(
                {
                    vol.Required("selected_device"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={
                "found_count": str(len(results)),
                "ready_count": str(sum(1 for result in results if result.ready_to_add)),
            },
        )

    # ------------------------------------------------------------------
    # Manual setup and local key
    # ------------------------------------------------------------------

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Enter address, device id and model by hand."""
        errors: dict[str, str] = {}
        if user_input is not None:
            ip_address = str(user_input.get(CONF_IP_ADDRESS, "")).strip()
            device_id = str(user_input.get("device_id", "")).strip()
            device_type = str(user_input.get("device_type") or "default_hood")
            if not is_valid_ip(ip_address):
                errors[CONF_IP_ADDRESS] = "invalid_ip"
            if not is_valid_device_id(device_id):
                errors["device_id"] = "invalid_device_id"
            if not errors:
                friendly_type = friendly_type_for(device_type, device_type.replace("_", " ").title())
                self._device_info = {
                    "device_id": device_id,
                    "ip": ip_address,
                    "name": f"KKT Kolbe {friendly_type} {device_id[:8]}",
                    "device_type": device_type,
                    "product_name": product_name_for(device_type),
                    "friendly_type": friendly_type,
                    "source": "manual",
                }
                return await self.async_step_authentication()

        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_IP_ADDRESS): selector.TextSelector(),
                        vol.Required("device_id"): selector.TextSelector(),
                        vol.Required("device_type"): device_type_selector(),
                    }
                ),
                user_input or {},
            ),
            errors=errors,
        )

    async def async_step_authentication(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the local key, test it and create the entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            local_key = str(user_input.get("local_key", "")).strip()
            self._local_key = local_key
            if not is_valid_local_key(local_key):
                errors["local_key"] = "invalid_local_key"
            elif user_input.get("test_connection", True) and not await self._test_device_connection(
                str(self._device_info.get("ip") or ""), str(self._device_info["device_id"]), local_key
            ):
                errors["base"] = "invalid_auth"
            else:
                credentials = await self._async_stored_api_credentials()
                return await self._async_create_device_entry(
                    local_key=local_key,
                    integration_mode="hybrid" if credentials else "manual",
                    api_credentials=credentials,
                )

        return self.async_show_form(
            step_id="authentication",
            data_schema=vol.Schema(
                {
                    vol.Required("local_key", default=self._local_key or ""): password_selector(),
                    vol.Optional("test_connection", default=True): selector.BooleanSelector(),
                }
            ),
            errors=errors,
            description_placeholders={
                "device_name": str(self._device_info.get("name") or self._device_info["device_id"]),
                "device_id": str(self._device_info["device_id"])[:8],
                "ip_address": str(self._device_info.get("ip") or "?"),
                **URL_PLACEHOLDERS,
            },
        )
