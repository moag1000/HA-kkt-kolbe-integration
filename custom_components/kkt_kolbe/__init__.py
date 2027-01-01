"""KKT Kolbe Dunstabzugshaube Integration for Home Assistant."""

from __future__ import annotations

import contextlib
import logging
from types import MappingProxyType
from typing import TYPE_CHECKING
from typing import Any

import homeassistant.helpers.config_validation as cv
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryChange
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import CONF_SMARTLIFE_TOKEN_INFO
from .const import DOMAIN
from .const import ENTRY_TYPE_DEVICE
from .const import PLATFORMS  # noqa: F401
from .data import KKTKolbeAccountConfigEntry
from .data import KKTKolbeAccountRuntimeData
from .data import KKTKolbeRuntimeData
from .device_context import LEGACY_ENTRY_ID
from .device_context import SUBENTRY_OPTIONS
from .device_context import SUBENTRY_TYPE_DEVICE
from .device_context import DeviceContext
from .device_context import device_contexts
from .device_context import is_account_entry
from .device_context import iter_device_contexts
from .device_context import loaded_device_contexts
from .helpers.local_key import entry_data_with_local_key
from .helpers.local_key import entry_local_key

# Not lazily in async_setup: Home Assistant imports this package in an executor
# thread, and the import chain reads icons.json (base_entity).
from .services import async_setup_services

if TYPE_CHECKING:
    from .api import TuyaCloudClient
    from .coordinator import KKTKolbeUpdateCoordinator
    from .hybrid_coordinator import KKTKolbeHybridCoordinator
    from .tuya_device import KKTKolbeTuyaDevice

# This integration is config entry only - no YAML configuration
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
# Heavy imports moved to lazy loading to prevent blocking the event loop

_LOGGER = logging.getLogger(__name__)


# Runtime data types are defined in data.py (imported above)
# Re-exported here for backward compatibility: KKTKolbeConfigEntry, KKTKolbeRuntimeData


def _with_event_platform(platforms: list[str]) -> list[str]:
    """Every device gets the event and button platforms (events, reconnect)."""
    return [*platforms, *(p for p in ("button", "event") if p not in platforms)]


# Options that were stored but never read (the coordinators poll at a fixed
# interval, debug logging is Home Assistant's own setting)
_DEAD_OPTIONS = ("scan_interval", "update_interval", "enable_debug_logging", "zone_naming_scheme")


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migrate a config entry to the current version.

    Version history:
    - 1: device entries only
    - 2: SmartLife support with entry_type (account/device) and setup_mode
    - 2.2: options without the never-used polling, debug and zone naming settings
    - 3: SmartLife devices are subentries of their account entry. The device
      entries are moved in async_setup (_async_migrate_smartlife_devices),
      before any entry is migrated or set up; here only the version changes.
    """
    if config_entry.version > 3:
        # Downgrade protection: can't migrate from a future version
        _LOGGER.error(
            "Cannot migrate config entry %s from version %s (current: 3). Please update the integration.",
            config_entry.entry_id,
            config_entry.version,
        )
        return False

    if config_entry.version == 1:
        new_data = dict(config_entry.data)
        # All v1 entries were device entries
        new_data.setdefault("entry_type", ENTRY_TYPE_DEVICE)
        if "setup_mode" not in new_data:
            if new_data.get("api_enabled"):
                new_data["setup_mode"] = "iot_platform"
                new_data["integration_mode"] = "hybrid"
            else:
                new_data["setup_mode"] = "manual"
                new_data["integration_mode"] = "manual"
        hass.config_entries.async_update_entry(config_entry, data=new_data, version=2, minor_version=1)
        _LOGGER.info("Migrated %s to version 2", config_entry.title)

    if config_entry.version == 2 and config_entry.minor_version < 2:
        options = {key: value for key, value in config_entry.options.items() if key not in _DEAD_OPTIONS}
        hass.config_entries.async_update_entry(config_entry, options=options, minor_version=2)

    if config_entry.version == 2:
        hass.config_entries.async_update_entry(config_entry, version=3, minor_version=1)

    return True


async def _async_migrate_smartlife_devices(hass: HomeAssistant) -> None:
    """Turn the device entries of SmartLife accounts into subentries of the account.

    Until version 3 every SmartLife device was a config entry of its own that
    pointed to its account entry with ``parent_entry_id``. Now the devices are
    subentries of the account. Each device entry becomes a subentry with the
    same data and options; its device registry entry and its entities move to
    the account entry and the subentry (so entity ids, names, areas, history
    and automations stay), and the old entry is removed.

    The subentry keeps the old entry id as ``legacy_entry_id``: the entities'
    unique_ids start with it (DeviceContext.entry_id).

    Runs in async_setup, before any entry of the integration is migrated or set
    up. It only acts on device entries whose account exists, so it is a no-op
    once done and safe to repeat after an interruption.
    """
    entries = hass.config_entries.async_entries(DOMAIN)
    accounts = {entry.entry_id: entry for entry in entries if is_account_entry(entry)}
    children = [
        entry for entry in entries if not is_account_entry(entry) and entry.data.get("parent_entry_id") in accounts
    ]
    if not children:
        return

    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    for child in children:
        account = accounts[child.data["parent_entry_id"]]
        device_id = str(child.data.get("device_id") or child.unique_id or child.entry_id)
        subentry = next(
            (sub for sub in account.subentries.values() if sub.unique_id == device_id),
            None,
        )
        if subentry is None:
            data = {key: value for key, value in child.data.items() if key not in ("entry_type", "parent_entry_id")}
            data[LEGACY_ENTRY_ID] = child.entry_id
            data[SUBENTRY_OPTIONS] = dict(child.options)
            subentry = ConfigSubentry(
                data=MappingProxyType(data),
                subentry_type=SUBENTRY_TYPE_DEVICE,
                title=child.title,
                unique_id=device_id,
            )
            hass.config_entries.async_add_subentry(account, subentry)

        # A disabled device entry stays switched off: its device is disabled
        # by the user instead (a subentry cannot be disabled), and enabling
        # the device again enables its entities.
        # In a disabled account everything else is disabled by the config
        # entry, as Home Assistant requires.
        entry_disabled = child.disabled_by is not None
        account_disabled = account.disabled_by is not None
        devices = dr.async_entries_for_config_entry(device_registry, child.entry_id)
        device_disabled_by: dict[str, dr.DeviceEntryDisabler | None] = {}
        for device in devices:
            disabled_by = device.disabled_by
            if disabled_by is dr.DeviceEntryDisabler.CONFIG_ENTRY or (entry_disabled and disabled_by is None):
                disabled_by = dr.DeviceEntryDisabler.USER
            if account_disabled and disabled_by is None:
                disabled_by = dr.DeviceEntryDisabler.CONFIG_ENTRY
            device_disabled_by[device.id] = disabled_by

        # Entities first: the entity registry removes the entities a device
        # leaves behind in its old config entry when the device moves.
        for entity in er.async_entries_for_config_entry(entity_registry, child.entry_id):
            entity_disabled_by = entity.disabled_by
            device_off = bool(entity.device_id) and device_disabled_by.get(entity.device_id or "") not in (
                None,
                dr.DeviceEntryDisabler.CONFIG_ENTRY,
            )
            if entity_disabled_by is er.RegistryEntryDisabler.CONFIG_ENTRY:
                if device_off:
                    entity_disabled_by = er.RegistryEntryDisabler.DEVICE
                elif not account_disabled:
                    entity_disabled_by = er.RegistryEntryDisabler.USER
            elif entity_disabled_by is None and account_disabled:
                entity_disabled_by = er.RegistryEntryDisabler.CONFIG_ENTRY
            entity_registry.async_update_entity(
                entity.entity_id,
                config_entry_id=account.entry_id,
                config_subentry_id=subentry.subentry_id,
                disabled_by=entity_disabled_by,
            )
        for device in devices:
            device_registry.async_update_device(
                device.id,
                new_config_entry_id=account.entry_id,
                new_config_subentry_id=subentry.subentry_id,
                disabled_by=device_disabled_by[device.id],
            )

        _LOGGER.info("Moved SmartLife device %s into account %s", child.title, account.title)
        await hass.config_entries.async_remove(child.entry_id)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the KKT Kolbe component from YAML configuration."""
    # Warn if LocalTuya is active — it blocks UDP ports 6666/6667 needed for device discovery
    if "localtuya" in hass.config.components:
        _LOGGER.warning(
            "LocalTuya integration detected! LocalTuya may block UDP ports 6666/6667 "
            "which are needed for KKT Kolbe device discovery. If devices are not found "
            "locally, try disabling LocalTuya and restarting Home Assistant."
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            "localtuya_conflict",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="localtuya_conflict",
            learn_more_url="https://github.com/moag1000/HA-kkt-kolbe-integration/issues/8",
        )

    # SmartLife devices become subentries of their account (version 3)
    await _async_migrate_smartlife_devices(hass)

    # Start automatic discovery when Home Assistant starts
    # This enables discovery even before any devices are configured

    # Lazy import to reduce blocking time
    from .discovery import async_start_discovery

    await async_start_discovery(hass)

    # Discovery is integration-wide, like the actions: it starts here and
    # stops with Home Assistant, not with a config entry. (Stopping it when the
    # last device entry unloaded left it off for good after reloading that
    # entry.)
    async def _async_stop_background_services(_event: Event) -> None:
        from .discovery import async_stop_discovery

        await async_stop_discovery()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop_background_services)

    # Register integration-wide actions once, independent of config entries
    # (quality scale rule ``action-setup``). Handlers resolve their target
    # entries at call time and raise ServiceValidationError when none match.
    await async_setup_services(hass)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up KKT Kolbe from a config entry.

    - account: SmartLife account; its devices are subentries
    - device: one device set up on its own (manual setup, Tuya IoT Platform)
    """
    if is_account_entry(entry):
        return await _async_setup_account_entry(hass, entry)

    device = DeviceContext(entry)
    platforms = await _async_setup_device(hass, device)
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    return True


async def _async_setup_account_entry(hass: HomeAssistant, entry: KKTKolbeAccountConfigEntry) -> bool:
    """Set up a SmartLife account and its devices (subentries).

    All devices share one SmartLife client and one device list from the
    cloud. A device that cannot be set up is logged and left out, so it does
    not take the other devices of the account down with it.
    """
    token_info = entry.data.get(CONF_SMARTLIFE_TOKEN_INFO) or {}
    runtime = KKTKolbeAccountRuntimeData(
        token_info=token_info,
        user_code=entry.data.get("smartlife_user_code", ""),
        app_schema=entry.data.get("smartlife_app_schema", "smartlife"),
    )
    entry.runtime_data = runtime

    if token_info:
        runtime.smartlife_client = await _async_restore_smartlife_client(hass, entry, token_info)
    else:
        _LOGGER.warning("SmartLife account %s has no stored login", entry.title)

    cloud_devices: list[Any] | None = None
    if runtime.smartlife_client is not None:
        try:
            cloud_devices = await runtime.smartlife_client.async_get_devices()
        except Exception as err:
            _LOGGER.warning("SmartLife device list of %s not available: %s", entry.title, err)

    device_registry = dr.async_get(hass)
    platforms: set[str] = set()
    for device in device_contexts(entry):
        registry_device = device_registry.async_get_device_by_identifier((DOMAIN, device.device_id), entry.entry_id)
        if registry_device is not None and registry_device.disabled:
            _LOGGER.debug("SmartLife device %s is disabled, not set up", device.title)
            continue
        try:
            platforms.update(
                await _async_setup_device(
                    hass, device, smartlife_client=runtime.smartlife_client, cloud_devices=cloud_devices
                )
            )
        except Exception as err:
            _LOGGER.error("SmartLife device %s could not be set up: %s", device.title, err)

    runtime.platforms = sorted(platforms)
    if runtime.platforms:
        await hass.config_entries.async_forward_entry_setups(entry, runtime.platforms)

    # Adding or deleting a device (subentry) needs a reload; an update listener
    # cannot be used (it would also fire on every token refresh, and the
    # subentry reconfigure flow refuses entries with update listeners).
    # Subentry id -> issue key of the device (DeviceContext.entry_id)
    known_devices = {device.subentry_id: device.entry_id for device in device_contexts(entry)}

    @callback
    def _async_subentries_changed(change: ConfigEntryChange, changed: ConfigEntry) -> None:
        if (
            change is not ConfigEntryChange.UPDATED
            or changed.entry_id != entry.entry_id
            or set(changed.subentries) == set(known_devices)
        ):
            return
        # Repair issues of a deleted device would otherwise stay forever
        for subentry_id, key in known_devices.items():
            if subentry_id not in changed.subentries:
                for prefix in ("device_offline", "device_id_changed", "local_key_expired"):
                    ir.async_delete_issue(hass, DOMAIN, f"{prefix}_{key}")
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, _async_subentries_changed))
    _LOGGER.info("SmartLife account %s set up with %d devices", entry.title, len(runtime.devices))
    return True


async def _async_restore_smartlife_client(
    hass: HomeAssistant, account: ConfigEntry, token_info: dict[str, Any]
) -> Any | None:
    """Return a SmartLife client from the account's stored tokens (None on failure)."""
    from .clients.tuya_sharing_client import TuyaSharingClient

    try:
        client = await TuyaSharingClient.async_from_stored_tokens(hass, token_info)
    except Exception as err:
        _LOGGER.warning(
            "Could not restore the SmartLife login of %s: %s. Cloud fallback will not be available.",
            account.title,
            err,
        )
        return None

    async def _async_store_tokens(new_token_info: dict[str, Any]) -> None:
        """Persist tokens the SDK refreshed on the account entry."""
        _LOGGER.debug("Storing refreshed SmartLife tokens of %s", account.title)
        hass.config_entries.async_update_entry(
            account, data={**account.data, CONF_SMARTLIFE_TOKEN_INFO: new_token_info}
        )

    client.set_token_update_callback(_async_store_tokens)
    return client


async def _async_background_connect(
    hass: HomeAssistant,
    entry: DeviceContext,
    coordinator: Any,
    device: Any | None,
    api_client: Any | None,
) -> None:
    """Background task: connect device and perform first data refresh.

    Runs after async_setup_entry returns, so HA startup is not blocked.
    Handles auth errors via reauth flow and repair issues.
    """
    from .exceptions import KKTAuthenticationError
    from .exceptions import KKTConnectionError
    from .exceptions import KKTTimeoutError
    from .hybrid_coordinator import KKTKolbeHybridCoordinator

    # Step 1: Try connecting local device
    if device:
        try:
            await device.async_connect()
            _LOGGER.info("Background connect succeeded for %s", entry.title)
        except KKTAuthenticationError as e:
            _LOGGER.error(
                "Authentication failed for %s: %s. Local key may be incorrect or expired.",
                entry.title,
                e,
            )
            ir.async_create_issue(
                hass,
                DOMAIN,
                f"local_key_expired_{entry.entry_id}",
                is_fixable=True,
                severity=ir.IssueSeverity.ERROR,
                translation_key="local_key_expired",
                translation_placeholders={
                    "entry_title": entry.title,
                    "device_id": entry.data.get(CONF_DEVICE_ID, "Unknown"),
                },
                data={
                    "entry_id": entry.entry_id,
                    "entry_title": entry.title,
                    "device_id": entry.data.get(CONF_DEVICE_ID, "Unknown"),
                },
            )
            entry.async_start_reauth(hass)
            # Still mark connect done so coordinator can try cloud fallback
        except (KKTConnectionError, KKTTimeoutError) as e:
            _LOGGER.debug(
                "Background connect failed for %s: %s (coordinator will retry)",
                entry.title,
                e,
            )
        except Exception as e:
            _LOGGER.warning("Unexpected error during background connect for %s: %s", entry.title, e)

    # Step 2: Test API connection
    if api_client:
        try:
            await api_client.test_connection()
            _LOGGER.info("API connection verified for %s", entry.title)
        except Exception as e:
            _LOGGER.debug("API connection test failed for %s: %s", entry.title, e)

    # Step 3: Mark initial connect done (coordinator can now do normal updates)
    coordinator.mark_initial_connect_done()

    # Step 4: Register MQTT push callback now that the SmartLife client is fully initialized.
    # The hasattr guard means local-only coordinators (no async_register_push) are safe.
    # The try/except keeps push-registration failures from breaking setup —
    # push is supplementary; the 30s polling fallback works without it.
    if isinstance(coordinator, KKTKolbeHybridCoordinator):
        try:
            await coordinator.async_register_push()
        except Exception as exc:
            _LOGGER.warning(
                "Failed to register MQTT push callback for device %s: %s",
                coordinator.device_id[:8],
                exc,
            )

    # Step 5: Trigger first data refresh
    await coordinator.async_refresh()


async def _async_setup_device(
    hass: HomeAssistant,
    entry: DeviceContext,
    *,
    smartlife_client: Any = None,
    cloud_devices: list[Any] | None = None,
) -> list[str]:
    """Set up one device and return the platforms its entities need.

    ``entry`` is the device: a standalone device entry or a subentry of a
    SmartLife account. For a subentry the account passes its SmartLife client
    and the device list it fetched once for all its devices.
    """
    from .const import SETUP_MODE_SMARTLIFE

    # Discovery is already started in async_setup, no need to start again

    # Check integration mode (V2 config flow adds this)
    setup_mode = entry.data.get("setup_mode", "manual")
    api_enabled = entry.data.get("api_enabled", False)

    # Determine integration_mode based on setup_mode if not explicitly set
    # SmartLife entries should NOT default to "manual" mode
    if setup_mode == SETUP_MODE_SMARTLIFE:
        integration_mode = entry.data.get("integration_mode", "smartlife")
    else:
        integration_mode = entry.data.get("integration_mode", "manual")

    # =========================================================================
    # SmartLife Parent-Child: Get tokens from parent entry if applicable
    # =========================================================================
    smartlife_token_info: dict[str, Any] | None = None
    parent_entry: ConfigEntry | None = None
    smartlife_extended_info: dict[str, Any] = {}  # Extended device info from SmartLife

    # A SmartLife device entry from before version 3 whose account entry is
    # gone (it was not migrated to a subentry): look for the parent as before
    if setup_mode == SETUP_MODE_SMARTLIFE and not entry.is_subentry:
        parent_entry_id = entry.data.get("parent_entry_id")

        if parent_entry_id:
            # Find the parent account entry
            parent_entry = hass.config_entries.async_get_entry(parent_entry_id)

            if parent_entry is None:
                _LOGGER.error(
                    "SmartLife parent entry %s not found for device %s. The account may have been deleted.",
                    parent_entry_id[:8],
                    entry.entry_id[:8],
                )
                # Create repair issue
                ir.async_create_issue(
                    hass,
                    DOMAIN,
                    f"parent_entry_missing_{entry.entry_id}",
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key="parent_entry_missing",
                    translation_placeholders={
                        "device_name": entry.title,
                        "parent_id": parent_entry_id[:8],
                    },
                )
                raise ConfigEntryNotReady(f"SmartLife parent entry {parent_entry_id[:8]} not found")

            # Get token info from parent
            smartlife_token_info = parent_entry.data.get(CONF_SMARTLIFE_TOKEN_INFO)

            if not smartlife_token_info:
                _LOGGER.warning("SmartLife parent entry %s has no token info", parent_entry_id[:8])
            else:
                # Create TuyaSharingClient from stored tokens for cloud fallback
                try:
                    from .clients.tuya_sharing_client import TuyaSharingClient

                    smartlife_client = await TuyaSharingClient.async_from_stored_tokens(hass, smartlife_token_info)

                    # Register token persistence callback to update parent entry
                    # when tokens are refreshed by the SDK
                    async def update_parent_tokens(new_token_info: dict[str, Any]) -> None:
                        """Persist refreshed tokens to parent config entry."""
                        if parent_entry:
                            _LOGGER.info(
                                "Persisting refreshed SmartLife tokens to parent entry %s", parent_entry.entry_id[:8]
                            )
                            new_data = dict(parent_entry.data)
                            new_data[CONF_SMARTLIFE_TOKEN_INFO] = new_token_info
                            hass.config_entries.async_update_entry(parent_entry, data=new_data)

                    smartlife_client.set_token_update_callback(update_parent_tokens)

                    _LOGGER.info("SmartLife client restored from stored tokens for device %s", entry.entry_id[:8])
                except Exception as err:
                    _LOGGER.warning(
                        "Could not restore SmartLife client from tokens: %s. Cloud fallback will not be available.", err
                    )
                    smartlife_client = None

            _LOGGER.debug("SmartLife device %s using tokens from parent %s", entry.entry_id[:8], parent_entry_id[:8])
        else:
            _LOGGER.warning("SmartLife device %s has no parent_entry_id - tokens may be outdated", entry.entry_id[:8])

    device: KKTKolbeTuyaDevice | None = None
    api_client: TuyaCloudClient | None = None
    coordinator: KKTKolbeUpdateCoordinator | KKTKolbeHybridCoordinator

    # Initialize API client if enabled
    if api_enabled:
        from .api import TuyaCloudClient
        from .api_manager import GlobalAPIManager

        client_id = entry.data.get("api_client_id")
        client_secret = entry.data.get("api_client_secret")
        endpoint = entry.data.get("api_endpoint", "https://openapi.tuyaeu.com")

        if client_id and client_secret:
            api_client = TuyaCloudClient(
                client_id=client_id,
                client_secret=client_secret,
                endpoint=endpoint,
                session=async_get_clientsession(hass),
            )
            _LOGGER.info("API client initialized for TinyTuya Cloud API")

            # Store credentials globally for reuse with other devices
            # This ensures credentials persist across restarts via config entry AND persistent storage
            api_manager = GlobalAPIManager(hass)
            has_creds = await api_manager.async_has_stored_credentials()
            if not has_creds:
                await api_manager.async_store_api_credentials(client_id, client_secret, endpoint)
                _LOGGER.info("API credentials restored from config entry to global persistent storage")

    # Initialize local device if we have local connection details
    ip_address = entry.data.get(CONF_IP_ADDRESS) or entry.data.get("ip_address") or entry.data.get("host")
    device_id: str = entry.data.get(CONF_DEVICE_ID) or entry.data.get("device_id") or ""
    local_key = entry_local_key(entry.data)

    # For SmartLife mode: Sync local_key from SmartLife API (may have been rotated)
    # Note: We already fetched devices during smartlife_client setup, so use cached data
    if setup_mode == SETUP_MODE_SMARTLIFE and smartlife_client and device_id:
        try:
            # Get fresh device data including current local_key from SmartLife
            # The client should already have device cache from previous calls
            _LOGGER.debug("Syncing local_key from SmartLife for device %s", device_id[:8])
            smartlife_devices = (
                cloud_devices if cloud_devices is not None else await smartlife_client.async_get_devices()
            )
            _LOGGER.debug("Got %d devices from SmartLife", len(smartlife_devices))

            for sl_device in smartlife_devices:
                if sl_device.device_id == device_id:
                    fresh_local_key = sl_device.local_key
                    fresh_ip = sl_device.ip
                    _LOGGER.debug(
                        "Found device %s in SmartLife: local_key=%s, ip=%s",
                        device_id[:8],
                        "PRESENT" if fresh_local_key else "MISSING",
                        fresh_ip,
                    )

                    # Check if local_key has changed
                    if fresh_local_key and fresh_local_key != local_key:
                        _LOGGER.warning(
                            "SmartLife local_key differs from stored key for device %s. "
                            "Updating config entry with fresh key (stored length: %d, fresh length: %d)",
                            device_id[:8],
                            len(local_key) if local_key else 0,
                            len(fresh_local_key),
                        )
                        local_key = fresh_local_key

                        # Update config entry with fresh local_key
                        entry.async_update_data(hass, entry_data_with_local_key(entry.data, fresh_local_key))
                    elif fresh_local_key:
                        # Log masked key comparison for debugging
                        stored_masked = (
                            f"{local_key[:3]}...{local_key[-3:]}" if local_key and len(local_key) >= 6 else "???"
                        )
                        fresh_masked = (
                            f"{fresh_local_key[:3]}...{fresh_local_key[-3:]}" if len(fresh_local_key) >= 6 else "???"
                        )
                        _LOGGER.debug(
                            "SmartLife local_key matches stored key for device %s (length: %d, stored: %s, fresh: %s)",
                            device_id[:8],
                            len(fresh_local_key),
                            stored_masked,
                            fresh_masked,
                        )

                    # Also update IP if changed - but ONLY if it's a private/local IP!
                    # SmartLife often returns the public/external IP which won't work for LAN
                    if fresh_ip and fresh_ip != ip_address:
                        # Check if fresh_ip is a private IP (safe for local communication)
                        import ipaddress

                        try:
                            ip_obj = ipaddress.ip_address(fresh_ip)
                            if ip_obj.is_private:
                                _LOGGER.info(
                                    "SmartLife local IP for device %s: %s -> %s", device_id[:8], ip_address, fresh_ip
                                )
                                ip_address = fresh_ip
                                new_data = dict(entry.data)
                                new_data[CONF_IP_ADDRESS] = fresh_ip
                                new_data["ip_address"] = fresh_ip
                                entry.async_update_data(hass, new_data)
                            else:
                                _LOGGER.debug(
                                    "SmartLife returned public IP %s for device %s - ignoring "
                                    "(using stored local IP %s instead)",
                                    fresh_ip,
                                    device_id[:8],
                                    ip_address,
                                )
                        except ValueError:
                            _LOGGER.debug("Invalid IP from SmartLife: %s", fresh_ip)

                    # Store extended device info in local variable for later use
                    smartlife_extended_info = {
                        "uuid": sl_device.uuid,
                        "create_time": sl_device.create_time,
                        "active_time": sl_device.active_time,
                        "update_time": sl_device.update_time,
                        "time_zone": sl_device.time_zone,
                        "icon": sl_device.icon,
                    }
                    _LOGGER.debug(
                        "Retrieved extended SmartLife info for %s: uuid=%s, icon=%s",
                        device_id[:8],
                        sl_device.uuid,
                        sl_device.icon,
                    )

                    break
            else:
                _LOGGER.warning("Device %s not found in SmartLife device list. Using stored key.", device_id[:8])
        except Exception as err:
            _LOGGER.warning(
                "Could not sync local_key from SmartLife for device %s: %s (%s). Using stored key.",
                device_id[:8] if device_id else "unknown",
                type(err).__name__,
                err,
            )

    if ip_address and device_id and local_key:
        from .tuya_device import KKTKolbeTuyaDevice

        device = KKTKolbeTuyaDevice(
            device_id=device_id,
            ip_address=ip_address,
            local_key=local_key,
            hass=hass,  # Pass hass for proper executor job scheduling
        )
        _LOGGER.info("Local device initialized")
    elif integration_mode == "manual":
        # For manual mode, local connection is required
        if not device_id:
            raise ValueError("Device ID not found in config entry data")
        if not ip_address:
            raise ValueError("IP address not found in config entry data")
        if not local_key:
            raise ValueError("Local key not found in config entry data")

    # Initialize appropriate coordinator based on mode
    # SmartLife mode uses HybridCoordinator with smartlife_client for cloud fallback
    if setup_mode == SETUP_MODE_SMARTLIFE and (device or smartlife_client):
        from .hybrid_coordinator import KKTKolbeHybridCoordinator

        coordinator = KKTKolbeHybridCoordinator(
            hass=hass,
            device_id=device_id,
            local_device=device,
            api_client=None,  # Not using IoT Platform API
            smartlife_client=smartlife_client,  # Cloud fallback via SmartLife
            prefer_local=True,  # Always prefer local for SmartLife
            entry=entry,
            device_type=entry.data.get("device_type"),
        )
        _LOGGER.info(
            "Hybrid coordinator initialized for SmartLife mode (local=%s, cloud_fallback=%s)",
            device is not None,
            smartlife_client is not None,
        )
    elif integration_mode in ["hybrid", "api_discovery"] and (device or api_client):
        from .hybrid_coordinator import KKTKolbeHybridCoordinator

        coordinator = KKTKolbeHybridCoordinator(
            hass=hass,
            device_id=device_id,
            local_device=device,
            api_client=api_client,
            smartlife_client=None,  # Not using SmartLife
            prefer_local=(integration_mode == "hybrid"),
            entry=entry,
            device_type=entry.data.get("device_type"),
        )
        _LOGGER.info(f"Hybrid coordinator initialized in {integration_mode} mode")
    elif device:
        # Legacy mode - local only
        from .coordinator import KKTKolbeUpdateCoordinator

        coordinator = KKTKolbeUpdateCoordinator(hass, entry, device)
        _LOGGER.info("Legacy coordinator initialized for local communication")
    else:
        raise ValueError("No valid communication method configured")

    # Schedule background connection (non-blocking HA startup)
    # Connection + first data refresh happens in a background task so that
    # HA startup is not delayed by unreachable devices.
    entry.async_create_background_task(
        hass,
        _async_background_connect(hass, entry, coordinator, device, api_client),
        name=f"kkt_kolbe_{entry.entry_id}_connect",
    )

    # Determine device type and platforms
    # Priority: device_type (KNOWN_DEVICES key) > product_name (Tuya product ID)
    from .device_types import KNOWN_DEVICES
    from .device_types import get_device_info_by_product_name
    from .device_types import get_device_platforms

    device_type = entry.data.get("device_type", "auto")
    product_name = entry.data.get("product_name", "auto")
    effective_device_type = device_type  # Will be updated if we detect a better match

    # Try to get device_info from device_type first (it's often a KNOWN_DEVICES key)
    if device_type and device_type != "auto" and device_type in KNOWN_DEVICES:
        device_info = {
            "model_id": KNOWN_DEVICES[device_type].get("model_id", device_type),
            "category": KNOWN_DEVICES[device_type].get("category", "unknown"),
            "name": KNOWN_DEVICES[device_type].get("name", "KKT Kolbe Device"),
        }
        effective_device_type = device_type
        _LOGGER.info(f"Using device_type '{device_type}' from config: {device_info['name']}")
    elif product_name and product_name != "auto" and product_name != "unknown":
        # Fallback to product_name lookup
        device_info = get_device_info_by_product_name(product_name)
        # Try to find the KNOWN_DEVICES key for this product_name
        for key, info in KNOWN_DEVICES.items():
            if product_name in info.get("product_names", []):
                effective_device_type = key
                _LOGGER.info(f"Resolved product_name '{product_name}' to device_type '{key}'")
                break
        _LOGGER.info(f"Using product_name '{product_name}' for device lookup: {device_info['name']}")
    else:
        # Last resort - try device_id pattern matching
        from .helpers.device_detection import detect_device_type_from_device_id

        detected_type, detected_product, detected_name = detect_device_type_from_device_id(device_id)
        if detected_type != "auto":
            device_info = {
                "model_id": detected_type,
                "category": KNOWN_DEVICES.get(detected_type, {}).get("category", "unknown"),
                "name": detected_name,
            }
            effective_device_type = detected_type  # Use the detected type!
            product_name = detected_product  # Also update product_name
            _LOGGER.info(f"Detected device from device_id pattern: {detected_name} (device_type={detected_type})")
        else:
            device_info = get_device_info_by_product_name("default_hood")
            effective_device_type = "default_hood"
            _LOGGER.warning("Could not detect device type, using default_hood")

    platforms = _with_event_platform(get_device_platforms(device_info["category"]))

    # Let the local connection ask for DPs the status reply leaves out
    # (RAW zone bitfields of the cooktop, see KKTKolbeTuyaDevice.expected_dps)
    if device is not None and effective_device_type in KNOWN_DEVICES:
        device.expected_dps = _entity_dps(KNOWN_DEVICES[effective_device_type])
        device.momentary_dps = _momentary_dps(KNOWN_DEVICES[effective_device_type])

    # Store runtime data using modern pattern (HA 2024.6+)
    entry.runtime_data = KKTKolbeRuntimeData(
        coordinator=coordinator,
        device=device,
        api_client=api_client,
        device_info=device_info,
        product_name=product_name,
        device_type=effective_device_type,
        integration_mode=integration_mode,
        smartlife_extended_info=smartlife_extended_info,
    )

    # Register device in device registry with version info

    from .const import VERSION as INTEGRATION_VERSION

    device_registry = dr.async_get(hass)

    # Use extended SmartLife info from earlier retrieval
    extended_info = smartlife_extended_info

    # Determine software version from Tuya protocol or integration version
    sw_version = f"v{INTEGRATION_VERSION}"  # Default fallback
    if device and hasattr(device, "version") and device.version and device.version != "auto":
        sw_version = f"Tuya Protocol {device.version}"
    elif entry.data.get("version") and entry.data.get("version") != "auto":
        sw_version = f"Tuya Protocol {entry.data.get('version')}"

    # Get serial number from SmartLife UUID if available
    serial_number = extended_info.get("uuid")

    # async_get_or_create also updates these fields on an existing device
    device_registry.async_get_or_create(
        config_entry_id=entry.config_entry.entry_id,
        config_subentry_id=entry.subentry_id,
        identifiers={(DOMAIN, device_id)},
        manufacturer="KKT Kolbe",
        name=device_info.get("name", "KKT Kolbe Device"),
        model=device_info.get("name") or None,
        model_id=device_info.get("model_id") if device_info.get("model_id") not in (None, "", "unknown") else None,
        sw_version=sw_version,
        # Older versions put the Tuya model code here; it is not a hardware
        # revision, so clear it.
        hw_version=None,
        serial_number=serial_number,
    )

    # Download device icon from SmartLife or stored URL in the background, so
    # a slow or unreachable Tuya CDN never delays setup
    icon_url = extended_info.get("icon") or entry.data.get("icon_url")
    if icon_url:
        entry.async_create_background_task(
            hass,
            _async_download_device_icon(hass, device_id, icon_url),
            name=f"kkt_kolbe_{entry.entry_id}_icon",
        )

    # Repair card if the device stays unreachable for a day
    from .offline_monitor import OfflineMonitor

    OfflineMonitor(hass, entry, coordinator).async_start()

    # Options changes are reloaded by OptionsFlowWithReload and reconfigure /
    # reauth flows reload via async_update_reload_and_abort, so no config entry
    # update listener is registered (combining both is an error from HA 2026.12).

    return platforms


async def _async_download_device_icon(hass: HomeAssistant, device_id: str, icon_url: str) -> None:
    """Download the device icon; failures are only logged."""
    from .helpers.icon_downloader import download_icon

    try:
        local_icon_path = await download_icon(hass, device_id, icon_url)
        if local_icon_path:
            _LOGGER.info("Device icon downloaded for %s: %s", device_id[:8], local_icon_path)
    except Exception as err:
        _LOGGER.warning("Failed to download device icon: %s", err)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up repair issues of a removed entry (and of the devices of an account)."""
    from .offline_monitor import async_remove_issue

    for device in device_contexts(entry):
        async_remove_issue(hass, device)

    # The last device was deleted (not just reloaded): free the UDP discovery
    # ports 6666/6667/7000 so other Tuya integrations can use them. A config
    # flow started later starts discovery again.
    if not any(device.config_entry.entry_id != entry.entry_id for device in iter_device_contexts(hass)):
        from .discovery import async_stop_discovery

        await async_stop_discovery()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow deleting a device only when no configured device uses it anymore."""
    configured = {device.device_id for device in device_contexts(entry)}
    return not any(domain == DOMAIN and identifier in configured for domain, identifier in device_entry.identifiers)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a device entry or a SmartLife account with its devices."""
    if is_account_entry(entry):
        runtime = getattr(entry, "runtime_data", None)
        platforms = list(getattr(runtime, "platforms", None) or [])
    else:
        platforms = _device_platforms(DeviceContext(entry))

    unload_ok: bool = await hass.config_entries.async_unload_platforms(entry, platforms) if platforms else True
    if not unload_ok:
        return False

    for device in loaded_device_contexts(entry):
        await _async_shutdown_device(device)

    if (
        is_account_entry(entry)
        and (client := getattr(getattr(entry, "runtime_data", None), "smartlife_client", None)) is not None
    ):
        with contextlib.suppress(Exception):
            await client.async_close()

    # Discovery and actions are integration-wide and stay running
    # (stopped on EVENT_HOMEASSISTANT_STOP, see async_setup).
    return True


def _device_platforms(device: DeviceContext) -> list[str]:
    """Platforms a standalone device entry forwarded."""
    from .device_types import get_device_info_by_product_name
    from .device_types import get_device_platforms

    runtime = getattr(device, "runtime_data", None)
    if runtime is not None:
        device_info = runtime.device_info
    else:
        device_info = get_device_info_by_product_name(device.data.get("product_name", "unknown"))
    return _with_event_platform(get_device_platforms(device_info.get("category", "unknown")))


def _entity_dps(device: dict[str, Any]) -> list[int]:
    """Return the DPs the entities of a device profile read, sorted."""
    dps: set[int] = set()
    for configs in device.get("entities", {}).values():
        for cfg in configs if isinstance(configs, list) else [configs]:
            if isinstance(cfg, dict) and isinstance(cfg.get("dp"), int):
                dps.add(cfg["dp"])
    return sorted(dps)


def _momentary_dps(device: dict[str, Any]) -> frozenset[int]:
    """Return the DPs of a device profile that fall back after a write (filter reset)."""
    switches = device.get("entities", {}).get("switch", [])
    return frozenset(cfg["dp"] for cfg in switches if cfg.get("name") == "Filter Reset")


async def _async_shutdown_device(device: DeviceContext) -> None:
    """Stop the coordinator and close the local connection of a device."""
    import asyncio

    runtime = device.runtime_data
    if runtime is None:
        return
    # Shutdown coordinator with timeout to prevent hanging during HA shutdown
    _SHUTDOWN_TIMEOUT = 30
    coordinator = runtime.coordinator
    # Mark destroyed first so any in-flight deferred refresh callbacks
    # noop instead of running against the torn-down coordinator.
    coordinator.async_mark_destroyed()
    try:
        async with asyncio.timeout(_SHUTDOWN_TIMEOUT):
            await coordinator.async_shutdown()
    except TimeoutError:
        _LOGGER.warning("Coordinator shutdown timed out after %ds for %s", _SHUTDOWN_TIMEOUT, device.title)

    # Close the persistent local socket and stop its heartbeat. Tuya
    # devices allow only a few local connections; a socket left open
    # by a reload can block the new connection until it times out.
    if runtime.device is not None:
        with contextlib.suppress(Exception):
            await runtime.device.async_disconnect()
