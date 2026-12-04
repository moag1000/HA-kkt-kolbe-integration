"""SmartLife accounts hold their devices as config subentries (version 3).

The migration tests start from an installation as earlier versions left it:
an account entry and one config entry per device that points to it with
``parent_entry_id``. To get exactly the registry entries the platforms
create (unique_ids, entity ids, device entries), the device entries are first
set up for real as standalone entries, then turned into the old SmartLife
child entries. Two hoods of the same model, user customizations (renamed
entity, area, device name) and a disabled device entry are covered.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.config_entries import ConfigEntryState
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe import _async_migrate_smartlife_devices
from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.diagnostics import async_get_config_entry_diagnostics
from custom_components.kkt_kolbe.diagnostics import async_get_device_diagnostics

from .test_services_target import DEVICES
from .test_services_target import INITIAL_STATUS
from .test_services_target import FakeTuyaDevice

HOOD_A = "bf735dfe2ad64fba7cpyhn"
HOOD_B = "bf735dfe2ad64fba7cpyh2"
HOOD_C = "bf735dfe2ad64fba7cpyh3"
LOCAL_KEY = "1234567890abcdef"
OPTIONS = {"enable_advanced_entities": True, "disable_fan_auto_start": True}
TOKENS = {"access_token": "access_token_abc", "refresh_token": "refresh", "user_code": "EU12345678"}
HOOD_STATUS = {"1": False, "4": False, "5": 0, "10": "off", "13": 0, "15": False}


def _cloud_device(device_id: str, name: str) -> MagicMock:
    device = MagicMock()
    device.device_id = device_id
    device.name = name
    device.local_key = LOCAL_KEY
    device.product_id = "ypaixllljc2dcpae"
    device.product_name = "KKT Kolbe HERMES"
    device.category = "yyj"
    device.ip = "84.1.2.3"  # the cloud reports the WAN address
    device.online = True
    device.support_local = True
    device.icon = None
    device.uuid = f"uuid{device_id[-4:]}"
    device.create_time = device.active_time = device.update_time = 1700000000
    device.time_zone = "+01:00"
    return device


@pytest.fixture
def cloud() -> Generator[MagicMock]:
    """SmartLife client of the account: three hoods of the same model."""
    client = MagicMock()
    client.async_get_devices = AsyncMock(
        return_value=[
            _cloud_device(HOOD_A, "Küche"),
            _cloud_device(HOOD_B, "Grillraum"),
            _cloud_device(HOOD_C, "Werkstatt"),
        ]
    )
    client.get_token_info_for_storage = MagicMock(return_value=TOKENS)
    client.set_token_update_callback = MagicMock()
    client.async_close = AsyncMock()
    client.async_get_device_status = AsyncMock(return_value={})
    with patch("custom_components.kkt_kolbe.clients.tuya_sharing_client.TuyaSharingClient") as client_class:
        client_class.return_value = client
        client_class.async_from_stored_tokens = AsyncMock(return_value=client)
        client.client_class = client_class
        yield client


@pytest.fixture
def fake_devices() -> Generator[None]:
    INITIAL_STATUS.clear()
    DEVICES.clear()
    for device_id in (HOOD_A, HOOD_B, HOOD_C):
        INITIAL_STATUS[device_id] = dict(HOOD_STATUS)
    with (
        patch("custom_components.kkt_kolbe.tuya_device.KKTKolbeTuyaDevice", FakeTuyaDevice),
        patch("custom_components.kkt_kolbe.coordinator.CLOUD_PROPAGATION_DELAY_SECONDS", 3600),
        patch.object(FakeTuyaDevice, "connection_stats", {}, create=True),
        patch("custom_components.kkt_kolbe.flows.subentry.async_find_smartlife_ip", return_value="192.168.1.103"),
    ):
        yield


def _account(version: int = 2, minor_version: int = 2) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="SmartLife (EU123456...)",
        unique_id="smartlife_account_user_123456",
        version=version,
        minor_version=minor_version,
        data={
            "entry_type": "account",
            "setup_mode": "smartlife",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "haauthorize",
            "smartlife_token_info": TOKENS,
        },
    )


def _device_data(device_id: str, name: str, ip_address: str) -> dict[str, Any]:
    return {
        "entry_type": "device",
        "device_id": device_id,
        "device_name": name,
        "local_key": LOCAL_KEY,
        "category": "yyj",
        "product_id": "ypaixllljc2dcpae",
        "product_name": "hermes_style_hood",
        "device_type": "hermes_style_hood",
        "icon_url": None,
        "ip_address": ip_address,
    }


def _registry_snapshot(hass: HomeAssistant, entry_id: str) -> dict[str, tuple[str, str | None]]:
    """unique_id -> (entity_id, device_id) of the entities of a config entry."""
    return {
        entity.unique_id: (entity.entity_id, entity.device_id)
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
    }


@pytest.fixture
async def legacy(hass: HomeAssistant, fake_devices: None, cloud: MagicMock) -> AsyncGenerator[dict[str, Any]]:
    """An account with two child entries of the same model, as version 2 left them.

    Hood B's entry is disabled by the user. The user renamed the light entity
    of hood A, put hood A in an area and gave it a name.
    """
    children = {}
    for key, device_id, name, ip_address in (
        ("a", HOOD_A, "Küche", "192.168.1.101"),
        ("b", HOOD_B, "Grillraum", "192.168.1.102"),
    ):
        child = MockConfigEntry(
            domain=DOMAIN,
            title="HERMES & STYLE",
            unique_id=device_id,
            version=2,
            minor_version=2,
            data={**_device_data(device_id, name, ip_address), "setup_mode": "manual", "integration_mode": "manual"},
            options=dict(OPTIONS),
        )
        child.add_to_hass(hass)
        assert await hass.config_entries.async_setup(child.entry_id)
        await hass.async_block_till_done()
        assert child.state is ConfigEntryState.LOADED
        children[key] = child

    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    snapshot = {key: _registry_snapshot(hass, child.entry_id) for key, child in children.items()}
    assert snapshot["a"] and len(snapshot["a"]) == len(snapshot["b"])

    # User customizations on hood A
    light_a = next(eid for uid, (eid, _) in snapshot["a"].items() if uid.endswith("_light_dp4_light"))
    entity_registry.async_update_entity(light_a, new_entity_id="light.kuechenhaube")
    snapshot["a"] = _registry_snapshot(hass, children["a"].entry_id)
    device_a = _device(hass, HOOD_A)
    assert device_a is not None
    device_registry.async_update_device(device_a.id, area_id="kitchen", name_by_user="Dunstabzug Küche")
    # One entity the user disabled on purpose
    user_disabled = next(
        eid for uid, (eid, _) in snapshot["a"].items() if uid.startswith(f"{children['a'].entry_id}_switch_")
    )
    entity_registry.async_update_entity(user_disabled, disabled_by=er.RegistryEntryDisabler.USER)

    for child in children.values():
        assert await hass.config_entries.async_unload(child.entry_id)
    await hass.async_block_till_done()

    # Turn them into the children of a SmartLife account (the version 2 layout)
    account = _account()
    account.add_to_hass(hass)
    for child in children.values():
        hass.config_entries.async_update_entry(
            child,
            data={
                **child.data,
                "setup_mode": "smartlife",
                "integration_mode": "smartlife",
                "parent_entry_id": account.entry_id,
            },
        )
    await hass.config_entries.async_set_disabled_by(children["b"].entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    yield {
        "account": account,
        "children": children,
        "snapshot": snapshot,
        "light_a": "light.kuechenhaube",
        "user_disabled": user_disabled,
        "device_a": device_a.id,
        "device_b": _device(hass, HOOD_B).id,
    }


def _device(hass: HomeAssistant, tuya_id: str) -> dr.DeviceEntry | None:
    return next(iter(dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, tuya_id)})), None)


def _subentry(account: MockConfigEntry, device_id: str) -> ConfigSubentry:
    return next(sub for sub in account.subentries.values() if sub.unique_id == device_id)


async def _migrate_and_set_up(hass: HomeAssistant, account: MockConfigEntry) -> None:
    """What a restart does: the move in async_setup, then setup of the account."""
    await _async_migrate_smartlife_devices(hass)
    assert await hass.config_entries.async_setup(account.entry_id)
    await hass.async_block_till_done()


async def test_migration_keeps_entities_and_devices(hass: HomeAssistant, legacy: dict[str, Any]) -> None:
    account: MockConfigEntry = legacy["account"]
    children = legacy["children"]
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    await _migrate_and_set_up(hass, account)

    # One entry left: the account, now version 3, with one subentry per device
    assert hass.config_entries.async_entries(DOMAIN) == [account]
    assert (account.version, account.minor_version) == (3, 1)
    assert account.state is ConfigEntryState.LOADED
    assert {sub.unique_id for sub in account.subentries.values()} == {HOOD_A, HOOD_B}

    for key, device_id in (("a", HOOD_A), ("b", HOOD_B)):
        subentry = _subentry(account, device_id)
        assert subentry.subentry_type == "device"
        assert subentry.title == "HERMES & STYLE"
        assert subentry.data["legacy_entry_id"] == children[key].entry_id
        assert subentry.data["options"] == OPTIONS
        assert subentry.data["device_id"] == device_id
        assert subentry.data["local_key"] == LOCAL_KEY
        assert "parent_entry_id" not in subentry.data
        assert "entry_type" not in subentry.data

        # Every entity is still there with its entity_id and unique_id, now
        # attached to the account and the device's subentry
        for unique_id, (entity_id, registry_device_id) in legacy["snapshot"][key].items():
            entity = entity_registry.async_get(entity_id)
            assert entity is not None, entity_id
            assert entity.unique_id == unique_id
            assert entity.device_id == registry_device_id
            assert entity.config_entry_id == account.entry_id
            assert entity.config_subentry_id == subentry.subentry_id

        device = _device(hass, device_id)
        assert device is not None
        assert device.config_entry_id == account.entry_id
        assert device.config_subentry_id == subentry.subentry_id

    # Setting the account up created no second set of entities (no light_2 etc.)
    known = set(legacy["snapshot"]["a"]) | set(legacy["snapshot"]["b"])
    new = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(entity_registry, account.entry_id)
        if entity.unique_id not in known
    }
    # Only the SmartLife sensors the manual setup of the fixture did not have,
    # with the unique_id prefix of the former entries
    assert new == {
        f"{children['a'].entry_id}_connection_mode",
        f"{children['a'].entry_id}_smartlife_info",
    }

    # The user's customizations survived
    device_a = device_registry.async_get(legacy["device_a"])
    assert device_a is not None
    assert device_a.area_id == "kitchen"
    assert device_a.name_by_user == "Dunstabzug Küche"
    assert entity_registry.async_get(legacy["user_disabled"]).disabled_by is er.RegistryEntryDisabler.USER

    # Hood A runs on the moved entities
    state = hass.states.get(legacy["light_a"])
    assert state is not None
    assert state.state == "off"


async def test_migration_keeps_a_disabled_device_off(hass: HomeAssistant, legacy: dict[str, Any]) -> None:
    """A disabled device entry becomes a device disabled by the user (a subentry cannot be disabled)."""
    account: MockConfigEntry = legacy["account"]
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    await _migrate_and_set_up(hass, account)

    device_b = device_registry.async_get(legacy["device_b"])
    assert device_b is not None
    assert device_b.disabled_by is dr.DeviceEntryDisabler.USER
    for entity_id, _ in legacy["snapshot"]["b"].values():
        entity = entity_registry.async_get(entity_id)
        if entity.disabled_by is not er.RegistryEntryDisabler.INTEGRATION:
            assert entity.disabled_by is er.RegistryEntryDisabler.DEVICE, entity_id
    # Hood B is not set up, hood A is
    assert HOOD_B not in {device.device_id for device in _loaded(account)}
    assert HOOD_A in {device.device_id for device in _loaded(account)}


def _loaded(account: MockConfigEntry) -> list[Any]:
    from custom_components.kkt_kolbe.device_context import loaded_device_contexts

    return loaded_device_contexts(account)


async def test_migration_into_a_disabled_account(hass: HomeAssistant, legacy: dict[str, Any]) -> None:
    """In a disabled account the moved devices are disabled by the config entry and come back with it."""
    account: MockConfigEntry = legacy["account"]
    await hass.config_entries.async_set_disabled_by(account.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    await _async_migrate_smartlife_devices(hass)
    await hass.async_block_till_done()

    assert hass.config_entries.async_entries(DOMAIN) == [account]
    assert device_registry.async_get(legacy["device_a"]).disabled_by is dr.DeviceEntryDisabler.CONFIG_ENTRY
    assert device_registry.async_get(legacy["device_b"]).disabled_by is dr.DeviceEntryDisabler.USER
    assert entity_registry.async_get(legacy["light_a"]).disabled_by is er.RegistryEntryDisabler.CONFIG_ENTRY
    assert entity_registry.async_get(legacy["user_disabled"]).disabled_by is er.RegistryEntryDisabler.USER

    await hass.config_entries.async_set_disabled_by(account.entry_id, None)
    await hass.async_block_till_done()

    assert account.state is ConfigEntryState.LOADED
    assert device_registry.async_get(legacy["device_a"]).disabled_by is None
    assert entity_registry.async_get(legacy["light_a"]).disabled_by is None
    assert entity_registry.async_get(legacy["user_disabled"]).disabled_by is er.RegistryEntryDisabler.USER
    # Hood B stays off until the user enables its device
    assert device_registry.async_get(legacy["device_b"]).disabled_by is dr.DeviceEntryDisabler.USER
    assert hass.states.get(legacy["light_a"]).state == "off"


async def test_migration_is_idempotent(hass: HomeAssistant, legacy: dict[str, Any]) -> None:
    account: MockConfigEntry = legacy["account"]
    await _migrate_and_set_up(hass, account)
    subentries = dict(account.subentries)
    entities = _registry_snapshot(hass, account.entry_id)

    await _async_migrate_smartlife_devices(hass)
    await hass.async_block_till_done()

    assert account.subentries == subentries
    assert _registry_snapshot(hass, account.entry_id) == entities


async def test_interrupted_migration_resumes(hass: HomeAssistant, legacy: dict[str, Any]) -> None:
    """A subentry created before an interruption is reused, not duplicated."""
    account: MockConfigEntry = legacy["account"]
    child_a = legacy["children"]["a"]
    hass.config_entries.async_add_subentry(
        account,
        ConfigSubentry(
            data={"device_id": HOOD_A, "legacy_entry_id": child_a.entry_id, "options": OPTIONS},
            subentry_type="device",
            title="HERMES & STYLE",
            unique_id=HOOD_A,
        ),
    )

    await _migrate_and_set_up(hass, account)

    assert [sub.unique_id for sub in account.subentries.values()].count(HOOD_A) == 1
    assert hass.config_entries.async_entries(DOMAIN) == [account]
    for entity_id, _ in legacy["snapshot"]["a"].values():
        assert er.async_get(hass).async_get(entity_id).config_subentry_id == _subentry(account, HOOD_A).subentry_id


async def test_startup_runs_the_migration(hass: HomeAssistant, fake_devices: None, cloud: MagicMock) -> None:
    """On a restart the component's async_setup moves the devices before the entries are set up."""
    account = _account()
    account.add_to_hass(hass)
    child = MockConfigEntry(
        domain=DOMAIN,
        title="HERMES & STYLE",
        unique_id=HOOD_A,
        version=2,
        minor_version=1,
        data={
            **_device_data(HOOD_A, "Küche", "192.168.1.101"),
            "setup_mode": "smartlife",
            "parent_entry_id": account.entry_id,
        },
        options={**OPTIONS, "scan_interval": 30},
    )
    child.add_to_hass(hass)
    light = er.async_get(hass).async_get_or_create(
        "light",
        DOMAIN,
        f"{child.entry_id}_light_dp4_light",
        config_entry=child,
        suggested_object_id="kuechenhaube",
    )

    assert await hass.config_entries.async_setup(account.entry_id)
    await hass.async_block_till_done()

    assert hass.config_entries.async_entries(DOMAIN) == [account]
    subentry = _subentry(account, HOOD_A)
    # Dead options of version 2.1 are not carried over into the subentry? They are
    # kept as they were; setup ignores unknown options.
    assert subentry.data["options"]["enable_advanced_entities"] is True
    moved = er.async_get(hass).async_get(light.entity_id)
    assert moved is not None
    assert moved.config_entry_id == account.entry_id
    assert moved.config_subentry_id == subentry.subentry_id
    assert hass.states.get(light.entity_id) is not None


async def test_orphan_child_stays_a_device_entry(hass: HomeAssistant, fake_devices: None, cloud: MagicMock) -> None:
    """A device entry whose account was deleted is left alone (and reported as before)."""
    orphan = MockConfigEntry(
        domain=DOMAIN,
        title="HERMES & STYLE",
        unique_id=HOOD_A,
        version=2,
        minor_version=2,
        data={
            **_device_data(HOOD_A, "Küche", "192.168.1.101"),
            "setup_mode": "smartlife",
            "integration_mode": "manual",
            "parent_entry_id": "deleted_account",
        },
        options=dict(OPTIONS),
    )
    orphan.add_to_hass(hass)
    await hass.config_entries.async_setup(orphan.entry_id)
    await hass.async_block_till_done()

    assert hass.config_entries.async_entries(DOMAIN) == [orphan]
    assert orphan.version == 3
    assert orphan.data["parent_entry_id"] == "deleted_account"
    assert not orphan.subentries
    # Unchanged behaviour: retry with a repair issue that names the missing account
    assert orphan.state is ConfigEntryState.SETUP_RETRY
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"parent_entry_missing_{orphan.entry_id}") is not None


# ----------------------------------------------------------------------
# Account with subentries at runtime
# ----------------------------------------------------------------------


@pytest.fixture
async def account(hass: HomeAssistant, legacy: dict[str, Any]) -> MockConfigEntry:
    """A migrated, loaded account with hoods A (running) and B (disabled)."""
    entry: MockConfigEntry = legacy["account"]
    await _migrate_and_set_up(hass, entry)
    return entry


async def test_services_target_one_device_of_the_account(
    hass: HomeAssistant, account: MockConfigEntry, legacy: dict[str, Any]
) -> None:
    """A device target selects that device, not every device of the account."""
    dr.async_get(hass).async_update_device(legacy["device_b"], disabled_by=None)
    await hass.config_entries.async_reload(account.entry_id)
    await hass.async_block_till_done()
    assert {device.device_id for device in _loaded(account)} == {HOOD_A, HOOD_B}

    await hass.services.async_call(
        DOMAIN, "reset_filter_timer", {"confirm": True}, target={"device_id": legacy["device_a"]}, blocking=True
    )
    assert DEVICES[HOOD_A].writes == [(15, True)]
    assert DEVICES[HOOD_B].writes == []

    # The old ``entry_id`` field still accepts the former entry id
    response = await hass.services.async_call(
        DOMAIN,
        "get_connection_status",
        {"entry_id": legacy["children"]["b"].entry_id},
        blocking=True,
        return_response=True,
    )
    assert list(response["statuses"]) == [legacy["children"]["b"].entry_id]


async def test_account_diagnostics(hass: HomeAssistant, account: MockConfigEntry, legacy: dict[str, Any]) -> None:
    diagnostics = await async_get_config_entry_diagnostics(hass, account)
    assert diagnostics["entry"]["account"] is True
    devices = diagnostics["devices"]
    assert len(devices) == 2
    assert {device.get("loaded", True) for device in devices} == {True, False}
    assert "access_token" not in str(diagnostics)
    assert LOCAL_KEY not in str(diagnostics)

    device_a = dr.async_get(hass).async_get(legacy["device_a"])
    single = await async_get_device_diagnostics(hass, account, device_a)
    assert single["config"]["device_id"] == HOOD_A[:8] + "..."
    assert single["coordinator"]["last_update_success"] is True


async def test_add_device_with_subentry_flow(hass: HomeAssistant, account: MockConfigEntry) -> None:
    """ "Add device" on the account lists the hoods not set up yet and reloads the account."""
    result = await hass.config_entries.subentries.async_init((account.entry_id, "device"), context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {"kkt_device_count": "1", "account": account.title}

    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"selected_devices": HOOD_C})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.subentries.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    subentry = _subentry(account, HOOD_C)
    assert subentry.data["ip_address"] == "192.168.1.103"
    assert subentry.data["options"] == OPTIONS
    assert "legacy_entry_id" not in subentry.data
    # The account reloaded and runs the new hood too
    assert account.state is ConfigEntryState.LOADED
    assert HOOD_C in {device.device_id for device in _loaded(account)}
    entities = [
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), account.entry_id)
        if entity.config_subentry_id == subentry.subentry_id
    ]
    assert entities
    assert all(entity.unique_id.startswith(subentry.subentry_id) for entity in entities)

    # Nothing left to add
    result = await hass.config_entries.subentries.async_init((account.entry_id, "device"), context={"source": "user"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "all_devices_configured"


async def test_delete_device_subentry(hass: HomeAssistant, account: MockConfigEntry, legacy: dict[str, Any]) -> None:
    subentry = _subentry(account, HOOD_A)
    issue = f"device_offline_{legacy['children']['a'].entry_id}"
    ir.async_create_issue(
        hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key="device_offline"
    )
    assert hass.config_entries.async_remove_subentry(account, subentry.subentry_id)
    await hass.async_block_till_done()

    assert account.state is ConfigEntryState.LOADED
    assert HOOD_A not in {device.device_id for device in _loaded(account)}
    assert dr.async_get(hass).async_get(legacy["device_a"]) is None
    assert er.async_get(hass).async_get(legacy["light_a"]) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None
    # Hood B (disabled) is untouched
    assert dr.async_get(hass).async_get(legacy["device_b"]) is not None


async def test_reconfigure_device_options(hass: HomeAssistant, account: MockConfigEntry) -> None:
    subentry = _subentry(account, HOOD_A)
    result = await account.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["connection", "device_type", "device_options"]

    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "device_options"})
    assert result["step_id"] == "device_options"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"enable_advanced_entities": False, "disable_fan_auto_start": True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    assert _subentry(account, HOOD_A).data["options"] == {
        "enable_advanced_entities": False,
        "disable_fan_auto_start": True,
    }
    assert account.state is ConfigEntryState.LOADED


async def test_reconfigure_device_connection(hass: HomeAssistant, account: MockConfigEntry) -> None:
    subentry = _subentry(account, HOOD_A)
    result = await account.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "connection"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"ip_address": "999.1.1.1", "local_key": "", "test_connection": False}
    )
    assert result["errors"] == {"ip_address": "invalid_ip"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"ip_address": "192.168.1.150", "local_key": "", "test_connection": False}
    )
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()

    updated = _subentry(account, HOOD_A)
    assert updated.data["ip_address"] == "192.168.1.150"
    assert updated.data["local_key"] == LOCAL_KEY
    assert DEVICES[HOOD_A].ip_address == "192.168.1.150"


async def test_account_has_no_options_but_device_subentries(hass: HomeAssistant, account: MockConfigEntry) -> None:
    from custom_components.kkt_kolbe.config_flow import KKTKolbeConfigFlow

    assert not KKTKolbeConfigFlow.async_supports_options_flow(account)
    assert set(KKTKolbeConfigFlow.async_get_supported_subentry_types(account)) == {"device"}


async def test_local_key_repair_updates_the_subentry(
    hass: HomeAssistant, account: MockConfigEntry, legacy: dict[str, Any]
) -> None:
    """Repair issues keep the former entry id as key; the fix lands in the subentry."""
    from custom_components.kkt_kolbe.repairs import async_create_fix_flow

    key = legacy["children"]["a"].entry_id
    flow = await async_create_fix_flow(hass, f"local_key_expired_{key}", {"entry_id": key})
    flow.hass = hass
    flow.data = {"entry_id": key, "entry_title": "HERMES & STYLE"}
    assert flow.device is not None
    assert flow.device.subentry_id == _subentry(account, HOOD_A).subentry_id

    # (A real reload would take the key from the SmartLife cloud again)
    with patch.object(hass.config_entries, "async_reload", AsyncMock(return_value=True)) as reload:
        result = await flow.async_step_update_local_key({"local_key": "fedcba0987654321"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    reload.assert_awaited_once_with(account.entry_id)
    assert _subentry(account, HOOD_A).data["local_key"] == "fedcba0987654321"
    assert _subentry(account, HOOD_B).data["local_key"] == LOCAL_KEY
