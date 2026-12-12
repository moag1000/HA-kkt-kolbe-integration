"""Tests for the UDP discovery (discovery.py).

Packets are built with tinytuya's own framing, the same way devices send
them: 55AA frames with a plaintext (3.1) or AES-ECB (3.3) payload and 6699
frames with AES-GCM (3.5, the answer to the active probe).
"""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
import tinytuya
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kkt_kolbe import discovery
from custom_components.kkt_kolbe.const import DOMAIN
from custom_components.kkt_kolbe.discovery import DEVICE_CACHE_MAX_AGE
from custom_components.kkt_kolbe.discovery import DEVICE_CACHE_MAX_SIZE
from custom_components.kkt_kolbe.discovery import KKTKolbeDiscovery
from custom_components.kkt_kolbe.discovery import TuyaUDPDiscovery
from custom_components.kkt_kolbe.discovery import simple_tuya_discover

DEVICE_ID = "bf735dfe2ad64fba7cpyhn"
HERMES_STYLE_PRODUCT = "ypaixllljc2dcpae"
ADDR = ("192.168.1.60", 6667)


def _payload(**extra: str) -> bytes:
    return json.dumps({"gwId": DEVICE_ID, "productKey": HERMES_STYLE_PRODUCT, "version": "3.3", **extra}).encode()


def frame_31(payload: bytes) -> bytes:
    """Protocol 3.1 broadcast on 6666: plaintext JSON in a 55AA frame."""
    msg = tinytuya.TuyaMessage(0, 0x12, 0, b"\0\0\0\0" + payload, 0, True, tinytuya.PREFIX_55AA_VALUE, False)
    return tinytuya.pack_message(msg)


def frame_33(payload: bytes) -> bytes:
    """Protocol 3.3 broadcast on 6667: AES-ECB with the UDP key."""
    encrypted = tinytuya.AESCipher(tinytuya.udpkey).encrypt(payload, False)
    msg = tinytuya.TuyaMessage(0, 0x13, 0, b"\0\0\0\0" + encrypted, 0, True, tinytuya.PREFIX_55AA_VALUE, False)
    return tinytuya.pack_message(msg)


def frame_35(payload: bytes) -> bytes:
    """Protocol 3.5 answer on 7000: 6699 frame, AES-GCM."""
    msg = tinytuya.TuyaMessage(0, 0x25, 0, payload, 0, True, tinytuya.PREFIX_6699_VALUE, True)
    return tinytuya.pack_message(msg, hmac_key=tinytuya.udpkey)


def _receive(packet: bytes) -> list[dict]:
    found: list[dict] = []
    TuyaUDPDiscovery(found.append).datagram_received(packet, ADDR)
    return found


# --- packet decoding -------------------------------------------------------


@pytest.mark.parametrize("build", [frame_31, frame_33, frame_35], ids=["3.1-plain", "3.3-ecb", "3.5-gcm"])
def test_kkt_broadcast_is_decoded(build) -> None:
    found = _receive(build(_payload()))

    assert len(found) == 1
    assert found[0]["gwId"] == DEVICE_ID
    assert found[0]["ip"] == ADDR[0]


def test_3_5_answer_was_missed_by_the_ecb_only_decoder() -> None:
    """The old decoder (strip 20/8 bytes, AES-ECB) cannot read 3.5 answers."""
    packet = frame_35(_payload())
    with patch.object(tinytuya, "decrypt_udp", side_effect=ValueError):
        assert _receive(packet) == []
    assert len(_receive(packet)) == 1


def test_other_tuya_devices_are_ignored() -> None:
    other = json.dumps({"gwId": "bf000000000000000000", "productKey": "somebulb", "version": "3.3"}).encode()
    assert _receive(frame_33(other)) == []


def test_kkt_recognised_by_product_name() -> None:
    payload = json.dumps({"gwId": DEVICE_ID, "productKey": "unknownkey", "productName": "KKT Kolbe SOLO HCM"}).encode()
    assert len(_receive(frame_33(payload))) == 1


@pytest.mark.parametrize("junk", [b"", b"x" * 10, b"\x00" * 64, b"hello world, not tuya at all......"])
def test_junk_is_ignored(junk: bytes) -> None:
    assert _receive(junk) == []


def test_invalid_json_is_ignored() -> None:
    assert _receive(frame_33(b"{not json")) == []


# --- discovery instance -----------------------------------------------------


async def test_udp_device_is_cached_with_detected_type(hass: HomeAssistant) -> None:
    """The cache keeps the model detected from the product key."""
    instance = KKTKolbeDiscovery(hass)
    instance._discovery_callback = MagicMock()

    instance._on_udp_device_found({"gwId": DEVICE_ID, "productKey": HERMES_STYLE_PRODUCT, "ip": "192.168.1.60"})

    cached = instance.discovered_devices[DEVICE_ID]
    assert cached["device_type"] == "hermes_style_hood"
    assert cached["ip"] == "192.168.1.60"
    assert cached["productKey"] == HERMES_STYLE_PRODUCT
    assert DEVICE_ID in instance._device_last_seen
    instance._discovery_callback.assert_called_once_with(cached)


async def test_packet_to_cache_end_to_end(hass: HomeAssistant) -> None:
    """A received broadcast ends up in the cache exactly once, with its model."""
    instance = KKTKolbeDiscovery(hass)
    instance._discovery_callback = MagicMock()
    with patch.object(discovery, "_discovery_instance", instance):
        TuyaUDPDiscovery(instance._on_udp_device_found).datagram_received(frame_33(_payload()), ADDR)

    assert list(instance.discovered_devices) == [DEVICE_ID]
    assert instance.discovered_devices[DEVICE_ID]["device_type"] == "hermes_style_hood"


async def test_udp_without_device_id_is_ignored(hass: HomeAssistant) -> None:
    instance = KKTKolbeDiscovery(hass)
    instance._discovery_callback = MagicMock()
    instance._on_udp_device_found({"productKey": HERMES_STYLE_PRODUCT, "ip": "192.168.1.60"})
    assert instance.discovered_devices == {}
    instance._discovery_callback.assert_not_called()


async def test_stale_devices_are_dropped(hass: HomeAssistant) -> None:
    instance = KKTKolbeDiscovery(hass)
    now = time.time()
    instance.discovered_devices = {"old": {}, "new": {}}
    instance._device_last_seen = {"old": now - DEVICE_CACHE_MAX_AGE - 1, "new": now}

    instance._cleanup_stale_devices()

    assert list(instance.discovered_devices) == ["new"]
    assert list(instance._device_last_seen) == ["new"]


async def test_cache_size_is_capped(hass: HomeAssistant) -> None:
    instance = KKTKolbeDiscovery(hass)
    now = time.time()
    for i in range(DEVICE_CACHE_MAX_SIZE + 5):
        instance.discovered_devices[f"dev{i}"] = {}
        instance._device_last_seen[f"dev{i}"] = now - 1000 + i

    instance._cleanup_stale_devices()

    assert len(instance.discovered_devices) == DEVICE_CACHE_MAX_SIZE
    # The oldest ones went
    assert "dev0" not in instance.discovered_devices
    assert f"dev{DEVICE_CACHE_MAX_SIZE + 4}" in instance.discovered_devices


async def test_trigger_discovery_starts_a_flow(hass: HomeAssistant) -> None:
    instance = KKTKolbeDiscovery(hass)
    with patch("homeassistant.helpers.discovery_flow.async_create_flow") as create_flow:
        await instance._async_trigger_discovery(
            {"device_id": DEVICE_ID, "ip": "192.168.1.60", "name": "Hood", "discovered_via": "UDP"}
        )

    create_flow.assert_called_once()
    _, domain = create_flow.call_args.args[:2]
    assert domain == DOMAIN
    assert create_flow.call_args.kwargs["data"]["host"] == "192.168.1.60"
    assert create_flow.call_args.kwargs["data"]["device_id"] == DEVICE_ID


async def test_new_device_id_for_configured_product_raises_repair(hass: HomeAssistant) -> None:
    """Device re-added in the app: same product, new ID -> repair issue."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hood",
        data={"device_id": "bf_old_id_0000000000", "product_id": HERMES_STYLE_PRODUCT, "ip_address": "192.168.1.60"},
        unique_id="bf_old_id_0000000000",
    )
    entry.add_to_hass(hass)
    instance = KKTKolbeDiscovery(hass)

    await instance._check_device_id_changed(HERMES_STYLE_PRODUCT, DEVICE_ID, "192.168.1.61")

    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"device_id_changed_{entry.entry_id}")
    assert issue is not None
    assert issue.data["new_device_id"] == DEVICE_ID


async def test_same_device_id_raises_no_repair(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hood",
        data={"device_id": DEVICE_ID, "product_id": HERMES_STYLE_PRODUCT},
        unique_id=DEVICE_ID,
    )
    entry.add_to_hass(hass)

    await KKTKolbeDiscovery(hass)._check_device_id_changed(HERMES_STYLE_PRODUCT, DEVICE_ID, "192.168.1.61")

    assert ir.async_get(hass).async_get_issue(DOMAIN, f"device_id_changed_{entry.entry_id}") is None


async def test_stop_closes_listeners_and_clears_cache(hass: HomeAssistant) -> None:
    instance = KKTKolbeDiscovery(hass)
    transport = MagicMock()
    instance._udp_listeners = [(transport, MagicMock())]
    instance.discovered_devices = {DEVICE_ID: {}}

    await instance.async_stop()

    transport.close.assert_called_once()
    assert instance.discovered_devices == {}


# --- one-shot scan ----------------------------------------------------------


async def test_simple_tuya_discover_returns_found_devices() -> None:
    """Every listener feeds the result; the 3.5 probe runs alongside."""
    factories = []

    async def endpoint(factory, **kwargs):
        factories.append(factory)
        return MagicMock(), MagicMock()

    async def fake_sleep(_seconds):
        # Deliver a broadcast while the scan waits
        factories[1]().datagram_received(frame_33(_payload()), ADDR)

    probe = AsyncMock()
    with (
        patch("asyncio.get_running_loop") as get_loop,
        patch.object(discovery, "_active_probe_3_5_devices", probe),
        patch.object(discovery.asyncio, "sleep", fake_sleep),
    ):
        get_loop.return_value.create_datagram_endpoint = endpoint
        found = await simple_tuya_discover(timeout=1)

    assert list(found) == [DEVICE_ID]
    assert len(factories) == len(discovery.UDP_PORTS)
    probe.assert_called_once()


async def test_simple_tuya_discover_without_free_ports_returns_empty() -> None:
    probe = AsyncMock()
    with (
        patch("asyncio.get_running_loop") as get_loop,
        patch.object(discovery, "_active_probe_3_5_devices", probe),
    ):
        get_loop.return_value.create_datagram_endpoint = AsyncMock(side_effect=OSError("in use"))
        assert await simple_tuya_discover(timeout=1) == {}
    probe.assert_not_called()
