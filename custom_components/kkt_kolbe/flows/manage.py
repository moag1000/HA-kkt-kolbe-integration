"""Reauthentication and reconfiguration of existing KKT Kolbe entries."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import selector

from ..api_manager import GlobalAPIManager
from ..const import CONF_SMARTLIFE_TOKEN_INFO
from ..const import CONF_SMARTLIFE_USER_CODE
from ..const import DEFAULT_API_ENDPOINT
from ..const import DOMAIN
from ..const import ENTRY_TYPE_ACCOUNT
from ..const import SETUP_MODE_SMARTLIFE
from ..helpers.device_detection import friendly_type_for
from ..helpers.local_key import entry_data_with_local_key
from ..helpers.local_key import entry_local_key
from ..helpers.validation import is_private_ip
from ..helpers.validation import is_valid_ip
from ..helpers.validation import is_valid_local_key
from .common import URL_PLACEHOLDERS
from .common import api_credentials_schema
from .common import api_endpoint_selector
from .common import device_type_selector
from .common import endpoint_for_region
from .common import password_selector
from .common import product_name_for
from .common import region_for_endpoint
from .smartlife import SmartLifeSteps
from .smartlife import user_code_schema

_LOGGER = logging.getLogger(__name__)


def _is_smartlife(entry: ConfigEntry) -> bool:
    return bool(
        entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT
        or entry.data.get("setup_mode") == SETUP_MODE_SMARTLIFE
        or entry.data.get(CONF_SMARTLIFE_TOKEN_INFO)
    )


class ManageEntrySteps(SmartLifeSteps):
    """Reauth and reconfigure steps (the SmartLife login is reused for reauth)."""

    # ------------------------------------------------------------------
    # Reauthentication
    # ------------------------------------------------------------------

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication of an entry."""
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for new credentials: SmartLife login, IoT Platform or local key."""
        entry = self._get_reauth_entry()
        if _is_smartlife(entry):
            return await self.async_step_smartlife_reauth()

        api_mode = bool(entry.data.get("api_enabled"))
        errors: dict[str, str] = {}
        if user_input is not None:
            if api_mode:
                endpoint = endpoint_for_region(user_input.get("api_endpoint"))
                if await self._async_test_api(user_input["api_client_id"], user_input["api_client_secret"], endpoint):
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            "api_client_id": user_input["api_client_id"],
                            "api_client_secret": user_input["api_client_secret"],
                            "api_endpoint": endpoint,
                            "api_enabled": True,
                        },
                    )
                errors["base"] = "invalid_auth"
            else:
                local_key = str(user_input.get("local_key", "")).strip()
                if await self._test_device_connection(
                    str(entry.data.get(CONF_IP_ADDRESS, "")), str(entry.data.get("device_id", "")), local_key
                ):
                    # Setup reads access_token before local_key: write both
                    return self.async_update_reload_and_abort(
                        entry, data=entry_data_with_local_key(entry.data, local_key)
                    )
                errors["base"] = "cannot_connect"

        if api_mode:
            schema = api_credentials_schema(
                client_id=entry.data.get("api_client_id", ""),
                endpoint=entry.data.get("api_endpoint", DEFAULT_API_ENDPOINT),
            )
        else:
            schema = vol.Schema({vol.Required("local_key"): password_selector()})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "device_name": entry.title,
                "device_id": str(entry.data.get("device_id", "")),
                **URL_PLACEHOLDERS,
            },
        )

    async def async_step_smartlife_reauth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Log in to SmartLife again (expired token) with a new QR code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_code = str(user_input.get("user_code", "")).strip()
            if len(user_code) < 6:
                errors["user_code"] = "invalid_user_code"
            else:
                self._smartlife_user_code = user_code
                self._smartlife_app_schema = None
                self._smartlife_qr_code = None
                self._smartlife_reauth_mode = True
                return await self.async_step_smartlife_scan()

        # Pre-fill the user code; device entries keep it on their account entry
        existing_user_code = ""
        if self._reauth_entry:
            source_entry = self._smartlife_account_entry(self._reauth_entry) or self._reauth_entry
            token_info = source_entry.data.get(CONF_SMARTLIFE_TOKEN_INFO) or {}
            existing_user_code = (
                token_info.get("user_code")
                or source_entry.data.get(CONF_SMARTLIFE_USER_CODE)
                or self._reauth_entry.data.get(CONF_SMARTLIFE_USER_CODE)
                or ""
            )

        return self.async_show_form(
            step_id="smartlife_reauth",
            data_schema=user_code_schema(existing_user_code),
            errors=errors,
            description_placeholders={
                "device_name": self._reauth_entry.title if self._reauth_entry else "KKT Kolbe",
                **URL_PLACEHOLDERS,
            },
        )

    async def async_step_smartlife_reauth_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store the fresh SmartLife login.

        Tokens go to the account entry (setup only reads them there), local
        key and device id of a device entry are refreshed from the cloud.
        """
        if not self._smartlife_client or not self._reauth_entry:
            return self.async_abort(reason="reauth_failed")

        token_info = self._smartlife_client.get_token_info_for_storage()
        reauth_entry = self._reauth_entry
        account_entry = self._smartlife_account_entry(reauth_entry)
        is_account = reauth_entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT

        if account_entry is not None and account_entry.entry_id != reauth_entry.entry_id:
            self.hass.config_entries.async_update_entry(
                account_entry, data={**account_entry.data, CONF_SMARTLIFE_TOKEN_INFO: token_info}
            )
            entry_data = dict(reauth_entry.data)
        else:
            entry_data = {**reauth_entry.data, CONF_SMARTLIFE_TOKEN_INFO: token_info}

        if not is_account:
            entry_data = await self._async_refresh_smartlife_device(reauth_entry, entry_data)

        self._schedule_reload_of_account_family(account_entry, exclude=reauth_entry.entry_id)

        old_device_id = reauth_entry.data.get("device_id")
        new_device_id = entry_data.get("device_id")
        if new_device_id and new_device_id != old_device_id and reauth_entry.unique_id == old_device_id:
            # unique_id is the Tuya device id; keep it in sync for duplicate checks
            return self.async_update_reload_and_abort(
                reauth_entry, unique_id=new_device_id, data=entry_data, reason="reauth_successful"
            )
        return self.async_update_reload_and_abort(reauth_entry, data=entry_data, reason="reauth_successful")

    async def _async_refresh_smartlife_device(self, entry: ConfigEntry, entry_data: dict[str, Any]) -> dict[str, Any]:
        """Update local key, device id and LAN address of a device from the cloud."""
        assert self._smartlife_client is not None
        try:
            devices = await self._smartlife_client.async_get_devices()
        except Exception as err:  # the new token is stored anyway
            _LOGGER.warning("SmartLife reauth: token stored, device refresh failed: %s", err)
            return entry_data

        old_device_id = entry.data.get("device_id")
        old_product_id = entry.data.get("product_id")
        # Match by device_id first. product_id only identifies the model, so it
        # is used only when exactly one device of that model exists; otherwise
        # two identical hoods could swap ids and local keys.
        matched = next((d for d in devices if old_device_id and d.device_id == old_device_id), None)
        if matched is None and old_product_id:
            same_model = [d for d in devices if getattr(d, "product_id", None) == old_product_id]
            if len(same_model) == 1:
                matched = same_model[0]
            elif same_model:
                _LOGGER.warning(
                    "SmartLife reauth: %d devices of model %s, not guessing which one is %s",
                    len(same_model),
                    old_product_id,
                    entry.title,
                )
        if matched is None:
            _LOGGER.warning("SmartLife reauth: %s not found in the account (%d devices)", entry.title, len(devices))
            return entry_data

        if matched.local_key and matched.local_key != entry_local_key(entry.data):
            entry_data = entry_data_with_local_key(entry_data, matched.local_key)
        if matched.device_id and matched.device_id != old_device_id:
            entry_data["device_id"] = matched.device_id
            ir.async_delete_issue(self.hass, DOMAIN, f"device_id_changed_{entry.entry_id}")
        # The cloud usually reports the WAN address; only a LAN address works locally
        if is_private_ip(getattr(matched, "ip", None)):
            entry_data[CONF_IP_ADDRESS] = matched.ip
        return entry_data

    def _smartlife_account_entry(self, entry: ConfigEntry) -> ConfigEntry | None:
        """Return the SmartLife account entry that holds the tokens for an entry."""
        if entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT:
            return entry
        parent_entry_id = entry.data.get("parent_entry_id")
        return self.hass.config_entries.async_get_entry(parent_entry_id) if parent_entry_id else None

    @callback
    def _schedule_reload_of_account_family(self, account_entry: ConfigEntry | None, exclude: str) -> None:
        """Reload the account entry and its device entries so all use the new tokens."""
        if account_entry is None:
            return
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.entry_id == exclude:
                continue  # reloaded by async_update_reload_and_abort
            if entry.entry_id == account_entry.entry_id or entry.data.get("parent_entry_id") == account_entry.entry_id:
                self.hass.config_entries.async_schedule_reload(entry.entry_id)

    # ------------------------------------------------------------------
    # Reconfiguration
    # ------------------------------------------------------------------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to change.

        An account entry only holds the SmartLife login, so reconfiguring it
        means logging in again.
        """
        entry = self._get_reconfigure_entry()
        self._reconfigure_entry = entry
        if entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT:
            self._reauth_entry = entry
            self._smartlife_reauth_mode = True
            return await self.async_step_smartlife_reauth()

        menu_options = ["reconfigure_connection", "reconfigure_device_type"]
        if entry.data.get("setup_mode") != SETUP_MODE_SMARTLIFE:
            menu_options.append("reconfigure_api")
        device_type = str(entry.data.get("device_type", "auto"))
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=menu_options,
            description_placeholders={
                "device_name": entry.title,
                "current_ip": str(entry.data.get(CONF_IP_ADDRESS) or "–"),
                "current_device_type": friendly_type_for(device_type, device_type),
            },
        )

    async def async_step_reconfigure_connection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change LAN address and local key."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            new_ip = str(user_input.get(CONF_IP_ADDRESS, "")).strip()
            new_local_key = str(user_input.get("local_key", "")).strip()
            if new_ip and not is_valid_ip(new_ip):
                errors[CONF_IP_ADDRESS] = "invalid_ip"
            if new_local_key and not is_valid_local_key(new_local_key):
                errors["local_key"] = "invalid_local_key"
            if not errors:
                new_data = dict(entry.data)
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
                    return self.async_update_reload_and_abort(entry, data=new_data)

        return self.async_show_form(
            step_id="reconfigure_connection",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_IP_ADDRESS, default=entry.data.get(CONF_IP_ADDRESS, "")): selector.TextSelector(),
                    # Empty = keep the stored key; never echo the secret into the form
                    vol.Optional("local_key", default=""): password_selector(),
                    vol.Optional("test_connection", default=True): selector.BooleanSelector(),
                }
            ),
            errors=errors,
            description_placeholders={"device_name": entry.title},
        )

    async def async_step_reconfigure_device_type(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the device model (decides which entities exist)."""
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            device_type = user_input["device_type"]
            return self.async_update_reload_and_abort(
                entry,
                data_updates={"device_type": device_type, "product_name": product_name_for(device_type)},
            )
        return self.async_show_form(
            step_id="reconfigure_device_type",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "device_type", default=entry.data.get("device_type", "default_hood")
                    ): device_type_selector()
                }
            ),
            description_placeholders={"device_name": entry.title},
        )

    async def async_step_reconfigure_api(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Turn the Tuya IoT Platform connection on or off, or change it."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            new_data = dict(entry.data)
            if not user_input.get("api_enabled"):
                # Keep the credentials in case the API is turned on again
                new_data.update(api_enabled=False, integration_mode="manual")
                return self.async_update_reload_and_abort(entry, data=new_data)

            client_id = str(user_input.get("api_client_id", "")).strip()
            client_secret = str(user_input.get("api_client_secret", "")).strip()
            endpoint = endpoint_for_region(user_input.get("api_endpoint"))
            unchanged = (
                entry.data.get("api_client_secret")
                and client_id == entry.data.get("api_client_id")
                and endpoint == entry.data.get("api_endpoint", DEFAULT_API_ENDPOINT)
            )
            if not client_secret and unchanged:
                # The secret is never pre-filled: an empty field keeps the stored one
                new_data.update(api_enabled=True, integration_mode="hybrid")
                return self.async_update_reload_and_abort(entry, data=new_data)
            if len(client_id) < 10:
                errors["api_client_id"] = "api_client_id_invalid"
            elif len(client_secret) < 20:
                errors["api_client_secret"] = "api_client_secret_invalid"
            elif not await self._async_test_api(client_id, client_secret, endpoint):
                errors["base"] = "api_connection_failed"
            else:
                await GlobalAPIManager(self.hass).async_store_api_credentials(client_id, client_secret, endpoint)
                new_data.update(
                    api_enabled=True,
                    api_client_id=client_id,
                    api_client_secret=client_secret,
                    api_endpoint=endpoint,
                    integration_mode="hybrid",
                )
                return self.async_update_reload_and_abort(entry, data=new_data)

        return self.async_show_form(
            step_id="reconfigure_api",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "api_enabled", default=bool(entry.data.get("api_enabled"))
                    ): selector.BooleanSelector(),
                    vol.Optional("api_client_id", default=entry.data.get("api_client_id", "")): selector.TextSelector(),
                    vol.Optional("api_client_secret", default=""): password_selector(),
                    vol.Optional(
                        "api_endpoint",
                        default=region_for_endpoint(entry.data.get("api_endpoint", DEFAULT_API_ENDPOINT)),
                    ): api_endpoint_selector(),
                }
            ),
            errors=errors,
            description_placeholders={"device_name": entry.title},
        )
