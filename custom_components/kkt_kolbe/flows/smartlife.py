"""Config flow steps for the SmartLife / Tuya Smart app login (QR code)."""

from __future__ import annotations

import logging
from types import MappingProxyType
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.config_entries import ConfigSubentry
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.helpers import selector

from ..const import CONF_SMARTLIFE_APP_SCHEMA
from ..const import CONF_SMARTLIFE_TOKEN_INFO
from ..const import CONF_SMARTLIFE_USER_CODE
from ..const import DOMAIN
from ..const import ENTRY_TYPE_ACCOUNT
from ..const import QR_LOGIN_TIMEOUT
from ..const import SETUP_MODE_SMARTLIFE
from ..const import SMARTLIFE_SCHEMA
from ..const import TUYA_HA_SCHEMA
from ..const import TUYA_SMART_SCHEMA
from ..device_context import SUBENTRY_OPTIONS
from ..device_context import SUBENTRY_TYPE_DEVICE
from ..discovery import get_discovered_devices
from ..helpers.device_detection import friendly_type_for
from ..helpers.device_detection import is_kkt_device
from ..helpers.entries import configured_device_ids
from ..helpers.validation import is_private_ip
from .common import DEFAULT_DEVICE_OPTIONS
from .common import KKTFlowBase
from .common import device_type_selector

_LOGGER = logging.getLogger(__name__)

# Waiting for the confirmation in the app after "Submit" on the QR code step
QR_CONFIRM_TIMEOUT = 30
# Active UDP scan for the LAN address when the listener has not seen the device
ACTIVE_SCAN_SECONDS = 8

LOGIN_OK = "ok"
LOGIN_TIMEOUT = "timeout"
LOGIN_FAILED = "failed"


def user_code_schema(default: str = "") -> vol.Schema:
    """Form for the User Code of the SmartLife / Tuya Smart app."""
    return vol.Schema({vol.Required("user_code", default=default): selector.TextSelector()})


async def async_find_smartlife_ip(device_id: str) -> str | None:
    """Return the LAN address of a device: listener cache first, then a scan.

    The SmartLife cloud reports the WAN address, which is useless locally.
    """
    if found := get_discovered_devices().get(device_id):
        return found.get("ip")
    from ..discovery import simple_tuya_discover

    try:
        fresh = await simple_tuya_discover(timeout=ACTIVE_SCAN_SECONDS)
    except Exception as err:  # the address is optional
        _LOGGER.debug("Active discovery scan failed: %s", err)
        return None
    return (fresh.get(device_id) or {}).get("ip")


def kkt_cloud_devices(devices: list[Any]) -> list[Any]:
    """The KKT Kolbe devices of a SmartLife account, with model and name set."""
    found = []
    for device in devices:
        is_kkt, device_type = is_kkt_device(device)
        if is_kkt:
            device.kkt_device_type = device_type
            device.kkt_product_name = friendly_type_for(device_type or "", device.product_name or "KKT Kolbe Device")
            found.append(device)
    return found


def device_choice_schema(devices: list[Any], configured: set[str]) -> tuple[vol.Schema, int] | None:
    """Selection of the account's devices that are not configured yet, and their number.

    None when every device is configured already.
    """
    options = [
        selector.SelectOptionDict(
            value=device.device_id,
            label=f"{device.name} ({device.kkt_product_name}, {device.ip or '?'})",
        )
        for device in devices
        if device.device_id not in configured
    ]
    if not options:
        return None
    schema = vol.Schema(
        {
            vol.Required("selected_devices"): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
            ),
        }
    )
    return schema, len(options)


def device_type_schema() -> vol.Schema:
    """Model selection for a KKT device that is not in the device list yet."""
    return vol.Schema(
        {
            vol.Required("device_type"): device_type_selector(
                extra=[{"value": "not_supported", "label": "not_supported"}]
            )
        }
    )


def device_type_placeholders(device: Any) -> dict[str, str]:
    return {
        "device_name": device.name,
        "product_name": device.product_name or "?",
        "product_id": device.product_id or "?",
        "category": device.category or "?",
    }


def apply_device_type(device: Any, selected: str) -> None:
    """Store the model the user chose for a device of an unknown model."""
    device.kkt_device_type = selected
    device.kkt_product_name = friendly_type_for(selected, device.product_name or selected)
    _LOGGER.info(
        "Model %s chosen for product_id %s (%s); please report it so it can be detected",
        selected,
        device.product_id,
        device.product_name,
    )


def device_subentry(device: Any, local_ip: str | None) -> ConfigSubentryData:
    """Subentry of a SmartLife account for one of its devices."""
    device_type = device.kkt_device_type or "default_hood"
    data: dict[str, Any] = {
        "setup_mode": SETUP_MODE_SMARTLIFE,
        "device_id": device.device_id,
        "device_name": device.name,
        "local_key": device.local_key or "",
        "category": device.category,
        "product_id": device.product_id,
        "product_name": device.kkt_device_type or device.product_id,
        "device_type": device_type,
        "icon_url": getattr(device, "icon", None),
        SUBENTRY_OPTIONS: dict(DEFAULT_DEVICE_OPTIONS),
    }
    if local_ip:
        data[CONF_IP_ADDRESS] = local_ip
    else:
        _LOGGER.warning(
            "No LAN address found for %s; cloud control works, local control needs the address "
            "(Reconfigure > Connection)",
            device.device_id[:8],
        )
    return ConfigSubentryData(
        data=data,
        subentry_type=SUBENTRY_TYPE_DEVICE,
        title=friendly_type_for(device_type, device.kkt_product_name or "KKT Kolbe Device"),
        unique_id=device.device_id,
    )


class SmartLifeSteps(KKTFlowBase):
    """Log in with the SmartLife / Tuya Smart app and add a device of the account."""

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------

    def _smartlife_accounts(self) -> list[ConfigEntry]:
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT
        ]

    async def async_step_smartlife(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Reuse a logged-in account or log in with a new one."""
        if not self._smartlife_accounts():
            return await self.async_step_smartlife_user_code()
        return self.async_show_menu(
            step_id="smartlife",
            menu_options=["smartlife_use_existing", "smartlife_user_code"],
        )

    async def async_step_smartlife_use_existing(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the account (only asked when there is more than one)."""
        accounts = self._smartlife_accounts()
        if user_input is not None:
            self._existing_account_entry = next(
                (entry for entry in accounts if entry.entry_id == user_input["account"]), None
            )
        elif len(accounts) == 1:
            self._existing_account_entry = accounts[0]
        else:
            return self.async_show_form(
                step_id="smartlife_use_existing",
                data_schema=vol.Schema(
                    {
                        vol.Required("account"): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=[
                                    selector.SelectOptionDict(value=entry.entry_id, label=entry.title)
                                    for entry in accounts
                                ],
                                mode=selector.SelectSelectorMode.LIST,
                            )
                        )
                    }
                ),
            )

        return await self._async_restore_account_client()

    async def _async_restore_account_client(self) -> ConfigFlowResult:
        """Continue with the stored tokens of the chosen account."""
        from ..clients.tuya_sharing_client import TuyaSharingClient

        entry = self._existing_account_entry
        token_info = (entry.data.get(CONF_SMARTLIFE_TOKEN_INFO) or {}) if entry else {}
        if entry is None or not token_info.get("access_token"):
            return await self.async_step_smartlife_user_code()
        try:
            self._smartlife_client = await TuyaSharingClient.async_from_stored_tokens(
                hass=self.hass, token_info=token_info
            )
        except Exception as err:  # fall back to a new login
            _LOGGER.warning("Stored SmartLife login of %s no longer works: %s", entry.title, err)
            return await self.async_step_smartlife_user_code()
        self._smartlife_user_code = token_info.get("user_code") or entry.data.get(CONF_SMARTLIFE_USER_CODE, "")
        self._smartlife_app_schema = token_info.get("app_schema") or entry.data.get(
            CONF_SMARTLIFE_APP_SCHEMA, TUYA_HA_SCHEMA
        )
        self._smartlife_auth_result = self._smartlife_client._auth_result
        return await self.async_step_smartlife_select_devices()

    async def async_step_smartlife_user_code(
        self, user_input: dict[str, Any] | None = None, error: str | None = None
    ) -> ConfigFlowResult:
        """Enter the User Code of the app (Me > Settings > Account and Security)."""
        errors: dict[str, str] = {"user_code": error} if error else {}
        if user_input is not None:
            user_code = str(user_input.get("user_code", "")).strip()
            if len(user_code) < 6:
                errors["user_code"] = "invalid_user_code"
            else:
                self._smartlife_user_code = user_code
                self._smartlife_app_schema = None
                self._smartlife_qr_code = None
                return await self.async_step_smartlife_scan()

        return self.async_show_form(
            step_id="smartlife_user_code",
            data_schema=user_code_schema(self._smartlife_user_code or ""),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # QR code login
    # ------------------------------------------------------------------

    async def async_step_smartlife_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the QR code to scan with the app."""
        from ..clients.tuya_sharing_client import TuyaSharingClient
        from ..exceptions import KKTAuthenticationError
        from ..exceptions import KKTConnectionError

        if user_input is not None and self._smartlife_qr_code:
            return await self.async_step_smartlife_check_login()

        if not self._smartlife_user_code:
            return await self.async_step_smartlife_user_code()

        if not self._smartlife_qr_code:
            # The app schema is not known up front: haauthorize (needed by the
            # sharing SDK's Manager API) first, then SmartLife and Tuya Smart.
            for schema in (TUYA_HA_SCHEMA, SMARTLIFE_SCHEMA, TUYA_SMART_SCHEMA):
                client = TuyaSharingClient(hass=self.hass, user_code=self._smartlife_user_code, app_schema=schema)
                try:
                    self._smartlife_qr_code = await client.async_generate_qr_code()
                except (KKTAuthenticationError, KKTConnectionError) as err:
                    _LOGGER.debug("QR code with app schema %s failed: %s", schema, err)
                    continue
                self._smartlife_client = client
                self._smartlife_app_schema = schema
                break
            else:
                return await self.async_step_smartlife_user_code(error="invalid_user_code")

        return self.async_show_form(
            step_id="smartlife_scan",
            data_schema=vol.Schema(
                {
                    vol.Optional("qr_code"): selector.QrCodeSelector(
                        config=selector.QrCodeSelectorConfig(
                            data=self._smartlife_qr_code or "",
                            scale=5,
                            error_correction_level=selector.QrErrorCorrectionLevel.QUARTILE,
                        )
                    ),
                }
            ),
            description_placeholders={"timeout": str(QR_LOGIN_TIMEOUT)},
        )

    async def async_step_smartlife_check_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Wait for the confirmation in the app."""
        if self._smartlife_client is None:
            return await self.async_step_smartlife_user_code()
        if progress := self._async_progress("smartlife_check_login", "qr_login", self._async_wait_for_login()):
            return progress
        outcome = self._async_take_progress_result()
        if outcome == LOGIN_OK:
            next_step = "smartlife_reauth_finish" if self._smartlife_reauth_mode else "smartlife_select_devices"
        elif outcome == LOGIN_TIMEOUT:
            next_step = "smartlife_scan_timeout"
        else:
            next_step = "smartlife_scan_failed"
        return self.async_show_progress_done(next_step_id=next_step)

    async def _async_wait_for_login(self) -> str:
        """Poll the login result; return LOGIN_OK, LOGIN_TIMEOUT or LOGIN_FAILED."""
        from ..exceptions import KKTTimeoutError

        assert self._smartlife_client is not None
        try:
            result = await self._smartlife_client.async_poll_login_result(timeout=QR_CONFIRM_TIMEOUT)
        except KKTTimeoutError:
            return LOGIN_TIMEOUT
        except Exception as err:  # shown as "login failed"
            _LOGGER.warning("SmartLife login failed: %s", err)
            return LOGIN_FAILED
        if result and result.success:
            self._smartlife_auth_result = result
            return LOGIN_OK
        _LOGGER.warning("SmartLife login refused: %s", getattr(result, "error_message", "unknown"))
        return LOGIN_FAILED

    async def async_step_smartlife_scan_timeout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The login was not confirmed in time."""
        return self.async_show_menu(
            step_id="smartlife_scan_timeout", menu_options=["smartlife_scan_retry", "smartlife_user_code"]
        )

    async def async_step_smartlife_scan_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The login was refused or failed."""
        return self.async_show_menu(
            step_id="smartlife_scan_failed", menu_options=["smartlife_scan_retry", "smartlife_user_code"]
        )

    async def async_step_smartlife_scan_retry(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show a fresh QR code."""
        self._smartlife_qr_code = None
        return await self.async_step_smartlife_scan()

    # ------------------------------------------------------------------
    # Device
    # ------------------------------------------------------------------

    async def async_step_smartlife_select_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a KKT Kolbe device of the account."""
        from ..exceptions import KKTConnectionError

        if self._smartlife_client is None or self._smartlife_auth_result is None:
            return await self.async_step_smartlife_user_code()

        if user_input is not None and "selected_devices" in user_input:
            device = next((d for d in self._smartlife_devices if d.device_id == user_input["selected_devices"]), None)
            if device is not None:
                self._smartlife_selected_devices = [device.device_id]
                if device.kkt_device_type is None:
                    self._unknown_devices_queue = [device]
                    return await self.async_step_smartlife_select_device_type()
                return await self.async_step_smartlife_find_ip()

        if not self._smartlife_devices:
            try:
                all_devices = await self._smartlife_client.async_get_devices()
            except KKTConnectionError as err:
                _LOGGER.warning("SmartLife device list failed: %s", err)
                return self.async_abort(reason="cannot_connect")
            self._smartlife_devices = kkt_cloud_devices(all_devices)
            if not self._smartlife_devices:
                return self.async_abort(reason="no_kkt_devices_found")

        choice = device_choice_schema(self._smartlife_devices, configured_device_ids(self.hass))
        if choice is None:
            return self.async_abort(reason="all_devices_configured")
        return self.async_show_form(
            step_id="smartlife_select_devices",
            data_schema=choice[0],
            description_placeholders={"kkt_device_count": str(choice[1])},
        )

    async def async_step_smartlife_select_device_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the model of a KKT device that is not in the device list yet."""
        if not self._unknown_devices_queue:
            return await self.async_step_smartlife_find_ip()
        device = self._unknown_devices_queue[0]

        if user_input is not None:
            selected = user_input["device_type"]
            self._unknown_devices_queue.pop(0)
            if selected == "not_supported":
                self._smartlife_selected_devices.remove(device.device_id)
                if not self._smartlife_selected_devices:
                    return self.async_abort(reason="device_not_supported")
            else:
                apply_device_type(device, selected)
            return await self.async_step_smartlife_select_device_type()

        return self.async_show_form(
            step_id="smartlife_select_device_type",
            data_schema=device_type_schema(),
            description_placeholders=device_type_placeholders(device),
        )

    async def async_step_smartlife_find_ip(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Look for the LAN address of the selected device."""
        device = self._smartlife_selected_device()
        if device is None:
            return self.async_abort(reason="device_not_found")
        self._device_info = {"device_id": device.device_id, "name": device.name}
        if progress := self._async_progress("smartlife_find_ip", "find_ip", async_find_smartlife_ip(device.device_id)):
            return progress
        local_ip = self._async_take_progress_result()
        if not local_ip and is_private_ip(device.ip):
            local_ip = device.ip  # rare: the cloud reported the LAN side
        self._device_info["ip"] = local_ip
        return self.async_show_progress_done(next_step_id="smartlife_create")

    def _smartlife_selected_device(self) -> Any | None:
        device_id = self._smartlife_selected_devices[0] if self._smartlife_selected_devices else None
        return next((d for d in self._smartlife_devices if d.device_id == device_id), None)

    async def async_step_smartlife_create(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add the device to its account (creating the account entry if needed)."""
        device = self._smartlife_selected_device()
        if device is None or self._smartlife_client is None or self._smartlife_auth_result is None:
            return self.async_abort(reason="smartlife_not_authenticated")
        if device.device_id in configured_device_ids(self.hass):
            return self.async_abort(reason="already_configured")

        subentry = device_subentry(device, self._device_info.get("ip"))
        token_info = self._smartlife_client.get_token_info_for_storage()
        account_unique_id = f"smartlife_account_{self._smartlife_auth_result.user_id}"

        account = next(
            (entry for entry in self.hass.config_entries.async_entries(DOMAIN) if entry.unique_id == account_unique_id),
            None,
        )
        if account is not None:
            # The account entry reloads itself when a subentry is added
            self.hass.config_entries.async_update_entry(
                account, data={**account.data, CONF_SMARTLIFE_TOKEN_INFO: token_info}
            )
            self.hass.config_entries.async_add_subentry(
                account,
                ConfigSubentry(
                    data=MappingProxyType(dict(subentry["data"])),
                    subentry_type=subentry["subentry_type"],
                    title=subentry["title"],
                    unique_id=subentry["unique_id"],
                ),
            )
            return self.async_abort(
                reason="device_added_to_account",
                description_placeholders={"device_name": subentry["title"], "account": account.title},
            )

        await self.async_set_unique_id(account_unique_id)
        return self.async_create_entry(
            title=f"SmartLife ({(self._smartlife_user_code or '')[:8]}...)",
            data={
                "entry_type": ENTRY_TYPE_ACCOUNT,
                "setup_mode": SETUP_MODE_SMARTLIFE,
                CONF_SMARTLIFE_USER_CODE: self._smartlife_user_code,
                CONF_SMARTLIFE_APP_SCHEMA: self._smartlife_app_schema,
                CONF_SMARTLIFE_TOKEN_INFO: token_info,
            },
            subentries=[subentry],
        )
