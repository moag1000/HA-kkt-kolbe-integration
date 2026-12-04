"""Devices of a SmartLife account: add one (subentry flow) and reconfigure it.

The account entry holds the SmartLife login; every KKT Kolbe device of the
account is a subentry of it ("device"). The account reloads itself when a
device is added or deleted (see __init__.py), and the reconfigure steps
reload it through async_update_reload_and_abort.
"""

from __future__ import annotations

import logging
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigSubentryFlow
from homeassistant.config_entries import SubentryFlowResult
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.helpers import selector

from ..const import CONF_SMARTLIFE_TOKEN_INFO
from ..const import CONF_SMARTLIFE_USER_CODE
from ..device_context import SUBENTRY_OPTIONS
from ..helpers.device_detection import friendly_type_for
from ..helpers.entries import configured_device_ids
from ..helpers.local_key import entry_data_with_local_key
from ..helpers.local_key import entry_local_key
from ..helpers.validation import is_private_ip
from ..helpers.validation import is_valid_ip
from ..helpers.validation import is_valid_local_key
from .common import ProgressSteps
from .common import async_test_device_connection
from .common import device_type_selector
from .common import password_selector
from .common import product_name_for
from .options import device_options_schema
from .smartlife import apply_device_type
from .smartlife import async_find_smartlife_ip
from .smartlife import device_choice_schema
from .smartlife import device_subentry
from .smartlife import device_type_placeholders
from .smartlife import device_type_schema
from .smartlife import kkt_cloud_devices

_LOGGER = logging.getLogger(__name__)


class DeviceSubentryFlow(ProgressSteps[SubentryFlowResult], ConfigSubentryFlow):
    """Add a KKT Kolbe device of the SmartLife account, or change one."""

    def __init__(self) -> None:
        """Initialize the flow state."""
        self._device_info: dict[str, Any] = {}
        self._devices: list[Any] = []
        self._selected: Any | None = None

    # ------------------------------------------------------------------
    # Add a device
    # ------------------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Pick a KKT Kolbe device of the account that is not set up yet."""
        if user_input is not None and "selected_devices" in user_input:
            self._selected = next((d for d in self._devices if d.device_id == user_input["selected_devices"]), None)
            if self._selected is not None:
                if self._selected.kkt_device_type is None:
                    return await self.async_step_select_device_type()
                return await self.async_step_find_ip()

        if not self._devices:
            client = await self._async_account_client()
            if client is None:
                return self.async_abort(reason="smartlife_not_authenticated")
            try:
                self._devices = kkt_cloud_devices(await client.async_get_devices())
            except Exception as err:  # shown as an abort, the account keeps working
                _LOGGER.warning("SmartLife device list failed: %s", err)
                return self.async_abort(reason="cannot_connect")
            if not self._devices:
                return self.async_abort(reason="no_kkt_devices_found")

        choice = device_choice_schema(self._devices, configured_device_ids(self.hass))
        if choice is None:
            return self.async_abort(reason="all_devices_configured")
        return self.async_show_form(
            step_id="user",
            data_schema=choice[0],
            description_placeholders={"kkt_device_count": str(choice[1]), "account": self._get_entry().title},
        )

    async def _async_account_client(self) -> Any | None:
        """The SmartLife client of the account: the running one, else from the stored login."""
        entry = self._get_entry()
        if (client := getattr(getattr(entry, "runtime_data", None), "smartlife_client", None)) is not None:
            return client
        token_info = dict(entry.data.get(CONF_SMARTLIFE_TOKEN_INFO) or {})
        if not token_info.get("access_token"):
            return None
        token_info.setdefault("user_code", entry.data.get(CONF_SMARTLIFE_USER_CODE, ""))
        from ..clients.tuya_sharing_client import TuyaSharingClient

        try:
            return await TuyaSharingClient.async_from_stored_tokens(hass=self.hass, token_info=token_info)
        except Exception as err:  # the user logs in again with "Reconfigure" on the account
            _LOGGER.warning("Stored SmartLife login of %s no longer works: %s", entry.title, err)
            return None

    async def async_step_select_device_type(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Choose the model of a KKT device that is not in the device list yet."""
        device = self._selected
        if device is None:
            return self.async_abort(reason="device_not_found")
        if user_input is not None and "device_type" in user_input:
            if user_input["device_type"] == "not_supported":
                return self.async_abort(reason="device_not_supported")
            apply_device_type(device, user_input["device_type"])
            return await self.async_step_find_ip()
        return self.async_show_form(
            step_id="select_device_type",
            data_schema=device_type_schema(),
            description_placeholders=device_type_placeholders(device),
        )

    async def async_step_find_ip(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Look for the LAN address of the selected device."""
        device = self._selected
        if device is None:
            return self.async_abort(reason="device_not_found")
        self._device_info = {"device_id": device.device_id, "name": device.name}
        if progress := self._async_progress("find_ip", "find_ip", async_find_smartlife_ip(device.device_id)):
            return progress
        local_ip = self._async_take_progress_result()
        if not local_ip and is_private_ip(device.ip):
            local_ip = device.ip  # rare: the cloud reported the LAN side
        self._device_info["ip"] = local_ip
        return self.async_show_progress_done(next_step_id="create")

    async def async_step_create(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add the device to the account."""
        device = self._selected
        if device is None:
            return self.async_abort(reason="device_not_found")
        if device.device_id in configured_device_ids(self.hass):
            return self.async_abort(reason="already_configured")
        subentry = device_subentry(device, self._device_info.get("ip"))
        return self.async_create_entry(title=subentry["title"], data=subentry["data"], unique_id=subentry["unique_id"])

    # ------------------------------------------------------------------
    # Reconfigure a device
    # ------------------------------------------------------------------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Choose what to change."""
        subentry = self._get_reconfigure_subentry()
        device_type = str(subentry.data.get("device_type", "auto"))
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["connection", "device_type", "device_options"],
            description_placeholders={
                "device_name": subentry.title,
                "current_ip": str(subentry.data.get(CONF_IP_ADDRESS) or "–"),
                "current_device_type": friendly_type_for(device_type, device_type),
            },
        )

    async def async_step_connection(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change LAN address and local key."""
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            new_ip = str(user_input.get(CONF_IP_ADDRESS, "")).strip()
            new_local_key = str(user_input.get("local_key", "")).strip()
            if new_ip and not is_valid_ip(new_ip):
                errors[CONF_IP_ADDRESS] = "invalid_ip"
            if new_local_key and not is_valid_local_key(new_local_key):
                errors["local_key"] = "invalid_local_key"
            if not errors:
                new_data = dict(subentry.data)
                if new_ip:
                    new_data[CONF_IP_ADDRESS] = new_ip
                if new_local_key:
                    new_data = entry_data_with_local_key(new_data, new_local_key)
                ip_address = new_data.get(CONF_IP_ADDRESS)
                local_key = entry_local_key(new_data)
                if (
                    user_input.get("test_connection", True)
                    and ip_address
                    and local_key
                    and not await self._test_device_connection(
                        str(ip_address), str(new_data.get("device_id", "")), local_key
                    )
                ):
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_update_reload_and_abort(self._get_entry(), subentry, data=new_data)

        return self.async_show_form(
            step_id="connection",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_IP_ADDRESS, default=subentry.data.get(CONF_IP_ADDRESS, "")
                    ): selector.TextSelector(),
                    # Empty = keep the stored key; never echo the secret into the form
                    vol.Optional("local_key", default=""): password_selector(),
                    vol.Optional("test_connection", default=True): selector.BooleanSelector(),
                }
            ),
            errors=errors,
            description_placeholders={"device_name": subentry.title},
        )

    async def _test_device_connection(self, ip_address: str, device_id: str, local_key: str) -> bool:
        return await async_test_device_connection(ip_address, device_id, local_key)

    async def async_step_device_type(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change the device model (decides which entities exist)."""
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            device_type = user_input["device_type"]
            return self.async_update_reload_and_abort(
                self._get_entry(),
                subentry,
                data_updates={"device_type": device_type, "product_name": product_name_for(device_type)},
            )
        return self.async_show_form(
            step_id="device_type",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "device_type", default=subentry.data.get("device_type", "default_hood")
                    ): device_type_selector()
                }
            ),
            description_placeholders={"device_name": subentry.title},
        )

    async def async_step_device_options(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Change the options of the device (a subentry keeps them in its data)."""
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_reload_and_abort(
                self._get_entry(),
                subentry,
                data_updates={SUBENTRY_OPTIONS: {**dict(subentry.data.get(SUBENTRY_OPTIONS) or {}), **user_input}},
            )
        return self.async_show_form(
            step_id="device_options",
            data_schema=device_options_schema(dict(subentry.data.get(SUBENTRY_OPTIONS) or {})),
            description_placeholders={"device_name": subentry.title},
        )
