"""State and helpers shared by the steps of the KKT Kolbe config flow."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigFlow
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..api_manager import GlobalAPIManager
from ..const import DEFAULT_API_ENDPOINT
from ..const import DOCUMENTATION_URL
from ..const import SETUP_GUIDE_URL
from ..const import SMARTLIFE_SCHEMA
from ..const import TUYA_IOT_URL
from ..device_types import KNOWN_DEVICES
from ..helpers.device_detection import detect_device_type_from_api
from ..helpers.device_detection import friendly_type_for
from ..helpers.device_detection import get_device_type_options
from ..helpers.device_detection import is_kkt_api_device

_LOGGER = logging.getLogger(__name__)

# Options every new device entry starts with. Only these two options exist;
# polling interval, debug logging and zone naming were never read.
DEFAULT_DEVICE_OPTIONS: dict[str, Any] = {"enable_advanced_entities": True, "disable_fan_auto_start": True}

URL_PLACEHOLDERS = {
    "documentation_url": DOCUMENTATION_URL,
    "setup_guide_url": SETUP_GUIDE_URL,
    "tuya_iot_url": TUYA_IOT_URL,
}

# Region of the Tuya IoT Platform project -> API endpoint. The form shows the
# region (translatable option keys must be slugs); entries store the endpoint.
API_ENDPOINTS = {
    "eu": "https://openapi.tuyaeu.com",
    "us": "https://openapi.tuyaus.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}


def endpoint_for_region(region: str | None) -> str:
    """API endpoint of a region chosen in a form."""
    return API_ENDPOINTS.get(str(region), DEFAULT_API_ENDPOINT)


def region_for_endpoint(endpoint: str | None) -> str:
    """Region to pre-select for a stored endpoint."""
    return next((region for region, url in API_ENDPOINTS.items() if url == endpoint), "eu")


def api_endpoint_selector() -> selector.SelectSelector:
    """Region selector for the Tuya IoT Platform endpoint (labels translated)."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(API_ENDPOINTS),
            mode=selector.SelectSelectorMode.DROPDOWN,
            translation_key="api_endpoint",
        )
    )


def device_type_selector(extra: list[dict[str, str]] | None = None) -> selector.SelectSelector:
    """Device model selector; labels come from the device_type translations."""
    options = [selector.SelectOptionDict(value=o["value"], label=o["label"]) for o in get_device_type_options()]
    options.extend(selector.SelectOptionDict(value=o["value"], label=o["label"]) for o in extra or [])
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            mode=selector.SelectSelectorMode.DROPDOWN,
            translation_key="device_type",
        )
    )


def password_selector() -> selector.TextSelector:
    """Text field that hides its value."""
    return selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))


def api_credentials_schema(client_id: str = "", endpoint: str = DEFAULT_API_ENDPOINT) -> vol.Schema:
    """Form for Tuya IoT Platform credentials."""
    return vol.Schema(
        {
            vol.Required("api_client_id", default=client_id): selector.TextSelector(),
            vol.Required("api_client_secret"): password_selector(),
            vol.Required("api_endpoint", default=region_for_endpoint(endpoint)): api_endpoint_selector(),
        }
    )


def product_name_for(device_type: str) -> str:
    """Return the first Tuya product id of a KNOWN_DEVICES key (or the key)."""
    product_names = KNOWN_DEVICES.get(device_type, {}).get("product_names", [])
    return str(product_names[0]) if isinstance(product_names, list) and product_names else device_type


def api_device_info(device: dict[str, Any]) -> dict[str, Any]:
    """Device info of a Tuya IoT Platform device, as the flow steps use it."""
    device_type, product_name = detect_device_type_from_api(device)
    return {
        "device_id": device["id"],
        "name": device.get("name") or f"KKT Device {device['id'][:8]}",
        "product_name": product_name,
        "product_id": device.get("product_id"),
        "tuya_category": device.get("category", ""),
        "ip": device.get("ip"),
        "local_key": device.get("local_key"),
        "icon_url": device.get("icon"),
        "device_type": device_type,
        "friendly_type": friendly_type_for(device_type, device.get("product_name") or "KKT Kolbe Device"),
    }


async def async_test_device_connection(ip_address: str, device_id: str, local_key: str) -> bool:
    """Try a local connection with the given key."""
    from ..tuya_device import KKTKolbeTuyaDevice

    try:
        device = KKTKolbeTuyaDevice(device_id, ip_address, local_key)
        return bool(await device.async_test_connection())
    except Exception as exc:  # any failure means "cannot connect"
        _LOGGER.debug("Connection test failed: %s", exc)
        return False


class ProgressSteps[ResultT]:
    """Background work shown with async_show_progress.

    Shared by the config flow and the subentry flow of an account.
    """

    hass: HomeAssistant
    _device_info: dict[str, Any]
    _progress_task: asyncio.Task[Any] | None = None

    if TYPE_CHECKING:

        def async_show_progress(self, **kwargs: Any) -> ResultT:
            """Provided by the flow handler."""

    # ------------------------------------------------------------------
    # Progress
    # ------------------------------------------------------------------

    def _async_progress(self, step_id: str, action: str, coro: Any) -> ResultT | None:
        """Run coro as the progress task of step_id.

        Returns the progress form while the task runs and None once it is done;
        _async_take_progress_result() then returns the task's result.
        """
        if self._progress_task is None:
            self._progress_task = self.hass.async_create_task(coro, f"kkt_kolbe config flow {action}")
        else:
            coro.close()  # the step was entered again while the task runs
        if not self._progress_task.done():
            return self.async_show_progress(
                step_id=step_id,
                progress_action=action,
                progress_task=self._progress_task,
                description_placeholders=self._progress_placeholders(),
            )
        return None

    def _progress_placeholders(self) -> dict[str, str]:
        """Placeholders of the progress texts."""
        return {"device_name": str(self._device_info.get("name") or self._device_info.get("friendly_type") or "")}

    def _async_take_progress_result(self) -> Any:
        """Return the result of the finished progress task (re-raising its error)."""
        task, self._progress_task = self._progress_task, None
        if task is None:
            return None
        return task.result()


class KKTFlowBase(ProgressSteps[ConfigFlowResult], ConfigFlow):
    """Shared state of all KKT Kolbe config flow steps.

    The steps live in mixins (flows/local.py, flows/iot.py, flows/smartlife.py,
    flows/manage.py); the class registered with Home Assistant combines them
    in config_flow.py.
    """

    def __init__(self) -> None:
        """Initialize the flow state."""
        # Device being added: device_id, ip, name, device_type, product_name, ...
        self._device_info: dict[str, Any] = {}
        self._local_key: str | None = None
        # Local and smart discovery results
        self._discovery_data: dict[str, dict[str, Any]] = {}
        self._smart_discovery_results: dict[str, Any] = {}
        # Tuya IoT Platform
        self._api_info: dict[str, str] = {}
        self._discovered_devices: dict[str, dict[str, Any]] = {}
        # SmartLife / Tuya Smart
        self._smartlife_client: Any | None = None
        self._smartlife_user_code: str | None = None
        self._smartlife_app_schema: str | None = SMARTLIFE_SCHEMA
        self._smartlife_qr_code: str | None = None
        self._smartlife_devices: list[Any] = []
        self._smartlife_selected_devices: list[str] = []
        self._smartlife_auth_result: Any = None
        self._smartlife_login_error: str | None = None
        self._smartlife_reauth_mode = False
        self._existing_account_entry: ConfigEntry | None = None
        self._unknown_devices_queue: list[Any] = []
        # Reauth / reconfigure
        self._reauth_entry: ConfigEntry | None = None
        self._reconfigure_entry: ConfigEntry | None = None

    # ------------------------------------------------------------------
    # Entries
    # ------------------------------------------------------------------

    async def _async_stored_api_credentials(self) -> dict[str, str] | None:
        """Global Tuya IoT Platform credentials, if any were stored.

        The runtime cache is empty after a restart until an entry with
        credentials is set up, so the persistent store is read as well.
        """
        api_manager = GlobalAPIManager(self.hass)
        if not await api_manager.async_has_stored_credentials():
            return None
        return api_manager.get_stored_api_credentials()

    async def _async_create_device_entry(
        self,
        *,
        local_key: str | None,
        integration_mode: str,
        api_credentials: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Create the config entry for self._device_info.

        Every way of adding a single device ends here, so all entries carry the
        same fields and default options.
        """
        info = self._device_info
        device_id = str(info["device_id"])
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured()

        device_type = str(info.get("device_type") or "auto")
        data: dict[str, Any] = {
            "device_id": device_id,
            "device_type": device_type,
            "product_name": info.get("product_name") or "auto",
            "product_id": info.get("product_id"),
            "integration_mode": integration_mode,
            "icon_url": info.get("icon_url"),
        }
        if info.get("ip"):
            data[CONF_IP_ADDRESS] = info["ip"]
        if local_key:
            data["local_key"] = local_key
        if api_credentials:
            # Setup reads the credentials from the entry; the global store is
            # only a convenience for adding further devices.
            data.update(
                {
                    "api_enabled": True,
                    "api_client_id": api_credentials["client_id"],
                    "api_client_secret": api_credentials["client_secret"],
                    "api_endpoint": api_credentials["endpoint"],
                }
            )

        title = info.get("friendly_type") or f"KKT Kolbe {info.get('name') or device_id[:8]}"
        return self.async_create_entry(title=str(title), data=data, options=dict(DEFAULT_DEVICE_OPTIONS))

    # ------------------------------------------------------------------
    # Connections
    # ------------------------------------------------------------------

    async def _test_device_connection(self, ip_address: str, device_id: str, local_key: str) -> bool:
        """Try a local connection with the given key."""
        return await async_test_device_connection(ip_address, device_id, local_key)

    async def _async_test_api(self, client_id: str, client_secret: str, endpoint: str) -> bool:
        """Check Tuya IoT Platform credentials."""
        from ..api import TuyaCloudClient

        try:
            client = TuyaCloudClient(
                client_id=client_id,
                client_secret=client_secret,
                endpoint=endpoint,
                session=async_get_clientsession(self.hass),
            )
            async with client:
                return bool(await client.test_connection())
        except Exception as err:  # shown to the user as a form error
            _LOGGER.warning("Tuya IoT Platform test failed: %s", err)
            return False

    async def _async_fetch_api_devices(self, client_id: str, client_secret: str, endpoint: str) -> list[dict[str, Any]]:
        """Return the KKT devices of a Tuya IoT Platform project.

        Raises ConnectionError when the credentials do not work.
        """
        from ..api import TuyaCloudClient

        client = TuyaCloudClient(
            client_id=client_id,
            client_secret=client_secret,
            endpoint=endpoint,
            session=async_get_clientsession(self.hass),
        )
        async with client:
            if not await client.test_connection():
                raise ConnectionError("Tuya IoT Platform rejected the credentials")
            devices = await client.get_device_list_with_details()
        return [device for device in devices if is_kkt_api_device(device)]
