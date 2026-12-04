"""One configured KKT Kolbe device, whatever config entry holds it.

A device is either a config entry of its own (manual setup, Tuya IoT
Platform) or a subentry of a SmartLife account entry. DeviceContext gives
both the same face, so setup, entities, services, diagnostics and repairs
handle a device the same way:

- ``entry_id``: prefix of the device's entity unique_ids and repair issue
  ids. For a device migrated from a separate config entry it is the id of
  that former entry, so entity ids, history and automations stay as they
  were.
- ``data`` / ``options`` / ``title``: the device's configuration.
- ``runtime_data``: KKTKolbeRuntimeData while the device is set up.
- ``config_entry`` / ``subentry_id``: where the device lives in Home
  Assistant (entities and the device registry entry are attached there).

The object is a cheap view: it reads the current entry and subentry on
every access, so it never goes stale after an update.
"""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Coroutine
from collections.abc import Iterator
from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import CALLBACK_TYPE
from homeassistant.core import HomeAssistant
from homeassistant.core import callback

from .const import DOMAIN
from .const import ENTRY_TYPE_ACCOUNT

if TYPE_CHECKING:
    from .data import KKTKolbeRuntimeData

SUBENTRY_TYPE_DEVICE = "device"
# Key of a subentry's data that holds the device's options (subentries have
# no options of their own)
SUBENTRY_OPTIONS = "options"
# Id of the config entry a device had before it became a subentry
LEGACY_ENTRY_ID = "legacy_entry_id"


def is_account_entry(entry: ConfigEntry) -> bool:
    """Whether a config entry is a SmartLife account (devices are subentries)."""
    return entry.data.get("entry_type") == ENTRY_TYPE_ACCOUNT


class DeviceContext:
    """A configured device: a standalone config entry or a subentry of an account."""

    __slots__ = ("config_entry", "subentry_id")

    def __init__(self, config_entry: ConfigEntry, subentry_id: str | None = None) -> None:
        """Initialize the view of one device."""
        self.config_entry = config_entry
        self.subentry_id = subentry_id

    def __repr__(self) -> str:
        """Short form for logs and test output."""
        return f"DeviceContext({self.title!r}, {self.entry_id})"

    def __eq__(self, other: object) -> bool:
        """Two views of the same device are equal."""
        return (
            isinstance(other, DeviceContext)
            and other.config_entry.entry_id == self.config_entry.entry_id
            and other.subentry_id == self.subentry_id
        )

    def __hash__(self) -> int:
        """Hash by location."""
        return hash((self.config_entry.entry_id, self.subentry_id))

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @property
    def subentry(self) -> ConfigSubentry | None:
        """The subentry of the device (None for a standalone entry)."""
        if self.subentry_id is None:
            return None
        return self.config_entry.subentries.get(self.subentry_id)

    @property
    def entry_id(self) -> str:
        """Unique-id prefix of the device's entities and repair issues."""
        if (subentry := self.subentry) is None:
            return self.subentry_id or self.config_entry.entry_id
        return str(subentry.data.get(LEGACY_ENTRY_ID) or subentry.subentry_id)

    @property
    def data(self) -> Mapping[str, Any]:
        """Configuration of the device."""
        if self.subentry_id is None:
            return self.config_entry.data
        subentry = self.subentry
        return subentry.data if subentry is not None else {}

    @property
    def options(self) -> Mapping[str, Any]:
        """Options of the device."""
        if self.subentry_id is None:
            return self.config_entry.options
        return dict(self.data.get(SUBENTRY_OPTIONS) or {})

    @property
    def title(self) -> str:
        """Name of the device as the user sees it in the integration page."""
        if self.subentry_id is None:
            return self.config_entry.title
        subentry = self.subentry
        return subentry.title if subentry is not None else self.config_entry.title

    @property
    def domain(self) -> str:
        """Integration domain."""
        return self.config_entry.domain

    @property
    def device_id(self) -> str:
        """Tuya device id."""
        return str(self.data.get("device_id") or "")

    @property
    def is_subentry(self) -> bool:
        """Whether the device is a subentry of a SmartLife account."""
        return self.subentry_id is not None

    # ------------------------------------------------------------------
    # Runtime
    # ------------------------------------------------------------------

    @property
    def runtime_data(self) -> KKTKolbeRuntimeData:
        """Runtime data while the device is set up.

        Raises AttributeError otherwise, like ConfigEntry.runtime_data, so
        ``getattr(device, "runtime_data", None)`` works for both.
        """
        runtime = getattr(self.config_entry, "runtime_data", None)
        if self.subentry_id is None:
            if runtime is None:
                raise AttributeError("runtime_data")
            return runtime  # type: ignore[no-any-return]
        devices = getattr(runtime, "devices", None)
        if devices is None or self.subentry_id not in devices:
            raise AttributeError("runtime_data")
        return devices[self.subentry_id]  # type: ignore[no-any-return]

    @runtime_data.setter
    def runtime_data(self, value: KKTKolbeRuntimeData) -> None:
        if self.subentry_id is None:
            self.config_entry.runtime_data = value
        else:
            self.config_entry.runtime_data.devices[self.subentry_id] = value

    @property
    def loaded(self) -> bool:
        """Whether the device is set up and has a coordinator."""
        return getattr(getattr(self, "runtime_data", None), "coordinator", None) is not None

    @callback
    def async_on_unload(self, func: CALLBACK_TYPE | Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Run func when the config entry holding the device unloads."""
        self.config_entry.async_on_unload(func)

    @callback
    def async_create_background_task(self, hass: HomeAssistant, target: Coroutine[Any, Any, Any], name: str) -> Any:
        """Start a task that is cancelled when the config entry unloads."""
        return self.config_entry.async_create_background_task(hass, target, name)

    @callback
    def async_start_reauth(self, hass: HomeAssistant) -> None:
        """Ask the user to log in again (on the account for a subentry)."""
        self.config_entry.async_start_reauth(hass)

    # ------------------------------------------------------------------
    # Updates
    # ------------------------------------------------------------------

    @callback
    def async_update_data(self, hass: HomeAssistant, data: Mapping[str, Any]) -> bool:
        """Replace the device's configuration (no reload). Returns True if changed."""
        if self.subentry_id is None:
            return hass.config_entries.async_update_entry(self.config_entry, data=dict(data))
        subentry = self.subentry
        if subentry is None:
            return False
        # The subentry's unique_id is the Tuya device id: keep it in step when
        # a re-paired device got a new id
        device_id = data.get("device_id")
        if device_id and device_id != subentry.unique_id:
            return hass.config_entries.async_update_subentry(
                self.config_entry, subentry, data=dict(data), unique_id=str(device_id)
            )
        return hass.config_entries.async_update_subentry(self.config_entry, subentry, data=dict(data))

    @callback
    def async_schedule_reload(self, hass: HomeAssistant) -> None:
        """Reload the device (for a subentry: the account with all its devices).

        Only when the entry is running or waiting for a setup retry; a
        disabled or failed entry picks the change up when it is set up.
        """
        if self.config_entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
            hass.config_entries.async_schedule_reload(self.config_entry.entry_id)


@callback
def device_contexts(entry: ConfigEntry) -> list[DeviceContext]:
    """Devices of one config entry (its subentries for an account)."""
    if is_account_entry(entry):
        return [
            DeviceContext(entry, subentry.subentry_id)
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_DEVICE
        ]
    return [DeviceContext(entry)]


@callback
def loaded_device_contexts(entry: ConfigEntry) -> list[DeviceContext]:
    """Devices of one config entry that are set up."""
    return [device for device in device_contexts(entry) if device.loaded]


@callback
def iter_device_contexts(hass: HomeAssistant) -> Iterator[DeviceContext]:
    """All configured devices of the integration, set up or not."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        yield from device_contexts(entry)


async def async_setup_device_entities(
    entry: ConfigEntry,
    async_add_entities: Callable[..., None],
    setup_device: Callable[[DeviceContext, Callable[..., None]], Coroutine[Any, Any, None]],
) -> None:
    """Run a platform's per-device setup for every set-up device of an entry.

    Entities of a subentry device are added to that subentry.
    """
    for device in loaded_device_contexts(entry):
        if device.subentry_id is None:
            await setup_device(device, async_add_entities)
        else:
            await setup_device(device, partial(async_add_entities, config_subentry_id=device.subentry_id))


@callback
def all_loaded_device_contexts(hass: HomeAssistant) -> list[DeviceContext]:
    """All devices that are set up."""
    return [
        device for entry in hass.config_entries.async_loaded_entries(DOMAIN) for device in loaded_device_contexts(entry)
    ]


@callback
def find_device_context(hass: HomeAssistant, device_id: str) -> DeviceContext | None:
    """The device with a Tuya device id."""
    return next((device for device in iter_device_contexts(hass) if device.device_id == device_id), None)


@callback
def find_device_context_by_key(hass: HomeAssistant, key: str) -> DeviceContext | None:
    """The device with an entry_id key (as stored in repair issues and services).

    Accepts the id of a standalone entry, the former entry id of a migrated
    device, and the subentry id of a device added to an account later.
    """
    return next(
        (device for device in iter_device_contexts(hass) if key in (device.entry_id, device.subentry_id)),
        None,
    )
