"""mDNS handling: Home Assistant browses, the integration only records.

The integration used to run its own ServiceBrowser for seven service types
next to HA's browser for the manifest's zeroconf types, so every announced
device started two flows. Now HA's zeroconf step records the device in the
discovery cache, and the integration's own discovery is UDP only.
"""

from __future__ import annotations

from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.kkt_kolbe import discovery
from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.discovery import KKTKolbeDiscovery
from custom_components.kkt_kolbe.discovery import async_record_mdns_device
from custom_components.kkt_kolbe.discovery import get_discovered_devices

DEVICE_ID = "bf735dfe2ad64fba7cpyhn"


@pytest.fixture
def running_discovery(hass: HomeAssistant):
    """A discovery instance registered as the module's global one."""
    instance = KKTKolbeDiscovery(hass)
    with patch.object(discovery, "_discovery_instance", instance):
        yield instance


async def test_start_opens_only_udp_listeners(hass: HomeAssistant) -> None:
    """No zeroconf browser of our own any more."""
    instance = KKTKolbeDiscovery(hass)
    endpoint = AsyncMock(return_value=(MagicMock(), MagicMock()))
    with (
        patch("asyncio.get_running_loop") as get_loop,
        patch("homeassistant.components.zeroconf.async_get_async_instance") as get_zc,
    ):
        get_loop.return_value.create_datagram_endpoint = endpoint
        await instance.async_start()
        ports = [call.kwargs["local_addr"][1] for call in endpoint.await_args_list]
        await instance.async_stop()

    assert ports == discovery.UDP_PORTS
    get_zc.assert_not_called()
    assert not hasattr(instance, "_browsers")


def test_record_adds_new_device(running_discovery: KKTKolbeDiscovery) -> None:
    async_record_mdns_device(DEVICE_ID, "192.168.1.50")

    found = get_discovered_devices()[DEVICE_ID]
    assert found["ip"] == "192.168.1.50"
    assert found["discovered_via"] == "mDNS"
    assert DEVICE_ID in running_discovery._device_last_seen


def test_record_updates_address_of_known_device(running_discovery: KKTKolbeDiscovery) -> None:
    running_discovery.discovered_devices[DEVICE_ID] = {
        "device_id": DEVICE_ID,
        "ip": "192.168.1.10",
        "discovered_via": "UDP",
        "productKey": "ypaixllljc2dcpae",
    }

    async_record_mdns_device(DEVICE_ID, "192.168.1.51")

    found = get_discovered_devices()[DEVICE_ID]
    assert found["ip"] == "192.168.1.51"
    # What UDP learned stays
    assert found["productKey"] == "ypaixllljc2dcpae"


def test_record_without_host_or_running_discovery_is_ignored(running_discovery: KKTKolbeDiscovery) -> None:
    async_record_mdns_device(DEVICE_ID, None)
    assert get_discovered_devices() == {}

    with patch.object(discovery, "_discovery_instance", None):
        async_record_mdns_device(DEVICE_ID, "192.168.1.50")
        assert get_discovered_devices() == {}


async def test_zeroconf_flow_records_device(hass: HomeAssistant, running_discovery: KKTKolbeDiscovery) -> None:
    """An announcement HA forwards lands in the list the setup steps show."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_ZEROCONF},
        data={"host": "192.168.1.52", "device_id": DEVICE_ID},
    )

    assert result["reason"] == "no_local_key"
    assert get_discovered_devices()[DEVICE_ID]["ip"] == "192.168.1.52"
