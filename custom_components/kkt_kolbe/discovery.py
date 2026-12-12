"""Discovery for KKT Kolbe devices using UDP broadcasts.

mDNS announcements (``_tuya._tcp``, ``_smartlife._tcp``) reach the config
flow through the manifest's ``zeroconf`` entry and Home Assistant's own
browser; the flow records them here with ``async_record_mdns_device``. This
module only adds what HA cannot do itself: listening for Tuya's UDP
broadcasts and actively probing protocol 3.5 devices.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import time
from collections.abc import Callable
from hashlib import md5
from typing import Any

from Crypto.Cipher import AES
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Tuya UDP Discovery (based on Local Tuya implementation)
# - 6666: Tuya 3.1 (cleartext)
# - 6667: Tuya 3.3 (encrypted)
# - 7000: Tuya 3.5 (encrypted, App-style). 3.5 devices DO NOT passively broadcast
#   on 6666/6667 — they only respond to active discovery requests on 7000.
#   Without this port, PLOOM and other 2024+ KKT devices on 3.5 firmware are
#   silently missed by passive discovery (Issue #8).
UDP_PORTS = [6666, 6667, 7000]
UDP_KEY = md5(b"yGAdlopoPVldABfn").digest()
DISCOVERY_TIMEOUT = 6  # seconds

# Device cache cleanup settings
DEVICE_CACHE_MAX_AGE = 3600  # Remove devices not seen for 1 hour
DEVICE_CACHE_MAX_SIZE = 50  # Maximum number of cached devices

# Log rate limiting - prevent excessive logging
_last_log_time: dict[str, float] = {}
LOG_COOLDOWN = 300  # Only log same message every 5 minutes


def _get_known_product_ids() -> set[str]:
    """Build set of known product IDs and model codes from KNOWN_DEVICES.

    Single source of truth — no more hardcoded lists to maintain.
    """
    from .device_types import KNOWN_DEVICES

    ids: set[str] = set()
    for _key, info in KNOWN_DEVICES.items():
        # Add model_id
        model_id = info.get("model_id", "")
        if model_id:
            ids.add(model_id.lower())
        # Add all product_names (includes Tuya product IDs)
        for pn in info.get("product_names", []):
            if pn:
                ids.add(pn.lower())
    return ids


def _should_log(key: str) -> bool:
    """Check if we should log this message (rate limiting)."""
    current_time = time.time()
    last_time = _last_log_time.get(key, 0)
    if current_time - last_time > LOG_COOLDOWN:
        _last_log_time[key] = current_time
        return True
    return False


# KKT Kolbe specific patterns in device names/info
# Using "kkt " with space to avoid false positives (e.g. "Markkt")
KKT_PATTERNS = [
    "kkt ",  # "KKT Kolbe..." - with space to avoid false matches
    "kolbe",  # Manufacturer name
    "hermes",  # HERMES & STYLE
    "ind7705",  # IND7705HC cooktop
    "ind8000",  # IND8000 cooktop
    "solo hcm",  # SOLO HCM hood
    "ecco hcm",  # ECCO HCM hood
]


class TuyaUDPDiscovery(asyncio.DatagramProtocol):
    """UDP Discovery Protocol for Tuya devices (based on Local Tuya)."""

    def __init__(
        self,
        devices_found_callback: Callable[[dict[str, Any]], None],
        hass: HomeAssistant | None = None,
    ) -> None:
        """Initialize UDP discovery protocol."""
        self.devices_found_callback = devices_found_callback
        self.transport: asyncio.DatagramTransport | None = None
        self.hass = hass

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Called when UDP connection is established."""
        self.transport = transport  # type: ignore[assignment]
        _LOGGER.debug(f"UDP Discovery listening on {transport.get_extra_info('sockname')}")

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        """Process received UDP datagram from Tuya device."""
        try:
            # Only log raw UDP data at TRACE level equivalent (debug with explicit check)
            # _LOGGER.debug(f"RAW UDP received from {addr[0]}: length={len(data)}")

            # Try to decrypt the message using LocalTuya approach
            decrypted = self._decrypt_udp_message(data)
            if decrypted:
                try:
                    device_info = json.loads(decrypted.decode())
                    # Removed frequent debug log - device info logged below if KKT

                    # Add IP address from UDP source
                    device_info["ip"] = addr[0]

                    # Check if this could be a KKT device
                    if self._is_potential_kkt_device(device_info):
                        device_id = device_info.get("gwId", "unknown")
                        # Rate-limit discovery logs (same device broadcasts frequently)
                        if _should_log(f"udp_discover_{device_id}"):
                            _LOGGER.info(f"KKT Device discovered via UDP: {device_id[:8]}... at {device_info['ip']}")

                        # DIRECT FIX: Add device to global discovery instance
                        global _discovery_instance
                        if _discovery_instance:
                            device_id = device_info.get("gwId", "")

                            # Extract product name from UDP data if available
                            product_key = (
                                device_info.get("productKey")
                                or device_info.get("productName")
                                or device_info.get("product_name")
                                or ""
                            )

                            # Detect device type from product key
                            from .helpers.device_detection import detect_device_type_from_product_key

                            device_type, friendly_name = detect_device_type_from_product_key(product_key, device_id)

                            # LocalTuya approach: Just collect all devices, let config flow filter duplicates
                            formatted_device = {
                                "device_id": device_id,
                                "ip": device_info.get("ip"),  # Use consistent "ip" key
                                "name": friendly_name or f"KKT Device {device_id[:8]}",
                                "discovered_via": "UDP",
                                "product_name": product_key or "auto",
                                "device_type": device_type,
                                "friendly_type": friendly_name,
                            }
                            _discovery_instance.discovered_devices[device_id] = formatted_device
                            _discovery_instance._update_device_last_seen(device_id)
                            # Removed frequent debug log

                        # Also call callback
                        self.devices_found_callback(device_info)
                    else:
                        pass  # Silently ignore non-KKT devices

                except json.JSONDecodeError:
                    pass  # Silently ignore invalid JSON (common for non-Tuya UDP traffic)
            else:
                pass  # Silently ignore unencryptable data (common for non-Tuya UDP traffic)

        except Exception as e:
            _LOGGER.error(f"Failed to process UDP message from {addr}: {e}", exc_info=True)

    def _decrypt_udp_message(self, data: bytes) -> bytes | None:
        """Decrypt Tuya UDP broadcast message like LocalTuya."""
        try:
            # LocalTuya approach: Strip first 20 and last 8 bytes, then decrypt
            if len(data) < 28:  # Must be at least 20+8 bytes
                _LOGGER.debug(f"UDP message too short: {len(data)} bytes")
                return None

            # Strip first 20 and last 8 bytes (LocalTuya protocol)
            encrypted_payload = data[20:-8]

            if len(encrypted_payload) % 16 != 0:
                _LOGGER.debug(f"Invalid encrypted payload length: {len(encrypted_payload)}")
                return None

            # Decrypt using Tuya UDP key
            cipher = AES.new(UDP_KEY, AES.MODE_ECB)
            decrypted: bytes = cipher.decrypt(encrypted_payload)

            # Remove PKCS7 padding
            padding_length = decrypted[-1]
            if 1 <= padding_length <= 16:
                decrypted = decrypted[:-padding_length]
                return bytes(decrypted)
            else:
                _LOGGER.debug(f"Invalid padding length: {padding_length}")
                return None

        except Exception as e:
            _LOGGER.debug(f"Failed to decrypt UDP message: {e}")

        return None

    def _is_potential_kkt_device(self, device_info: dict[str, Any]) -> bool:
        """Check if UDP discovered device could be KKT Kolbe.

        IMPORTANT: Device IDs change when re-adding devices to Tuya/SmartLife,
        so we identify KKT devices by product_id/product_key, NOT by device ID.
        """
        # Build known IDs dynamically from KNOWN_DEVICES (single source of truth)
        known_product_ids = _get_known_product_ids()

        # Check product key/ID first (most reliable)
        product_key = (
            device_info.get("productKey")
            or device_info.get("productId")
            or device_info.get("product_key")
            or device_info.get("product_id")
            or ""
        )

        if product_key and product_key.lower() in [p.lower() for p in known_product_ids]:
            return True

        # Check for KKT patterns in product name
        product_name = (device_info.get("productName") or device_info.get("product_name") or "").lower()

        return any(pattern in product_name for pattern in KKT_PATTERNS)


class KKTKolbeDiscovery:
    """Discover KKT Kolbe devices via UDP broadcasts."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the discovery service."""
        self.hass = hass
        self.discovered_devices: dict[str, dict[str, Any]] = {}
        self._device_last_seen: dict[str, float] = {}  # Track when each device was last seen
        self._udp_listeners: list[tuple[asyncio.DatagramTransport, TuyaUDPDiscovery]] = []
        self._discovery_callback = self._schedule_discovery_trigger
        self._cleanup_task: asyncio.Task[None] | None = None

    async def async_discover_devices(self, timeout: int = 6) -> dict[str, dict[str, Any]]:
        """Discover devices and return discovered devices dict."""
        # Start discovery if not already running
        if not self._udp_listeners:
            await self.async_start()

        # Wait for discovery to find devices
        await asyncio.sleep(timeout)

        # Clean up stale devices before returning
        self._cleanup_stale_devices()

        # Return discovered devices
        return self.discovered_devices.copy()

    def _cleanup_stale_devices(self) -> None:
        """Remove devices not seen recently to prevent memory leaks."""
        current_time = time.time()
        stale_devices = []

        for device_id, last_seen in self._device_last_seen.items():
            if current_time - last_seen > DEVICE_CACHE_MAX_AGE:
                stale_devices.append(device_id)

        for device_id in stale_devices:
            if device_id in self.discovered_devices:
                _LOGGER.debug(f"Removing stale device from cache: {device_id[:8]}...")
                del self.discovered_devices[device_id]
            if device_id in self._device_last_seen:
                del self._device_last_seen[device_id]

        # Also enforce max cache size (remove oldest if over limit)
        if len(self.discovered_devices) > DEVICE_CACHE_MAX_SIZE:
            # Sort by last seen and remove oldest
            sorted_devices = sorted(self._device_last_seen.items(), key=lambda x: x[1])
            devices_to_remove = len(self.discovered_devices) - DEVICE_CACHE_MAX_SIZE
            for device_id, _ in sorted_devices[:devices_to_remove]:
                if device_id in self.discovered_devices:
                    _LOGGER.debug(f"Removing oldest device from cache (size limit): {device_id[:8]}...")
                    del self.discovered_devices[device_id]
                if device_id in self._device_last_seen:
                    del self._device_last_seen[device_id]

        if stale_devices:
            _LOGGER.info(f"Cleaned up {len(stale_devices)} stale devices from discovery cache")

    def _update_device_last_seen(self, device_id: str) -> None:
        """Update the last seen timestamp for a device."""
        self._device_last_seen[device_id] = time.time()

    async def _periodic_cleanup(self) -> None:
        """Periodically clean up stale devices."""
        while True:
            try:
                await asyncio.sleep(DEVICE_CACHE_MAX_AGE / 2)  # Run cleanup every 30 minutes
                self._cleanup_stale_devices()
            except asyncio.CancelledError:
                break
            except Exception as e:
                _LOGGER.error(f"Error in periodic device cleanup: {e}")

    async def async_start(self) -> None:
        """Start UDP discovery."""
        try:
            # Skip if already started
            if self._udp_listeners:
                _LOGGER.debug("Discovery already started, skipping")
                return

            # Clean up any stale devices from previous runs
            self._cleanup_stale_devices()

            # Start UDP discovery (like Local Tuya)
            # NOTE: If Local Tuya is running, UDP discovery will be disabled
            await self._start_udp_discovery()

            # Start periodic cleanup task
            if self._cleanup_task is None or self._cleanup_task.done():
                self._cleanup_task = asyncio.create_task(self._periodic_cleanup())

        except Exception as e:
            _LOGGER.error(f"Failed to start discovery: {e}", exc_info=True)

    async def _send_udp_broadcast(self) -> None:
        """LocalTuya approach: Don't send broadcasts, just listen."""
        # LocalTuya does NOT send UDP broadcasts - devices broadcast automatically
        # We only listen for incoming device broadcasts
        _LOGGER.debug("UDP discovery: Passive listening mode (LocalTuya approach) - no broadcasts sent")

    async def _start_udp_discovery(self) -> None:
        """Start UDP discovery on Tuya broadcast ports."""
        try:
            for port in UDP_PORTS:
                try:
                    loop = asyncio.get_running_loop()
                    transport, protocol = await loop.create_datagram_endpoint(
                        lambda: TuyaUDPDiscovery(self._on_udp_device_found),
                        local_addr=("0.0.0.0", port),
                        allow_broadcast=True,
                    )
                    self._udp_listeners.append((transport, protocol))
                    _LOGGER.debug(f"UDP listener started on port {port}")

                except Exception as e:
                    _LOGGER.warning(f"Failed to start UDP listener on port {port}: {e}")

            if self._udp_listeners:
                # LocalTuya approach: Don't send broadcasts, just listen
                # Devices automatically broadcast their presence
                _LOGGER.debug("UDP discovery started - listening for automatic device broadcasts")
            else:
                _LOGGER.warning(
                    "UDP discovery disabled: Ports 6666/6667 in use. "
                    "This is normal if Local Tuya integration is running. "
                    "mDNS discovery by Home Assistant keeps working."
                )

        except Exception as e:
            _LOGGER.error(f"Failed to start UDP discovery: {e}", exc_info=True)

    def _on_udp_device_found(self, device_info: dict[str, Any]) -> None:
        """Handle device found via UDP broadcast."""
        try:
            # Convert UDP device info to our format
            device_id = device_info.get("gwId", "")
            if device_id:
                # Extract product key from UDP data (stable identifier for device matching)
                product_key = (
                    device_info.get("productKey")
                    or device_info.get("productName")
                    or device_info.get("product_name")
                    or ""
                )

                formatted_device = {
                    "device_id": device_id,
                    "gwId": device_id,  # Keep gwId for zeroconf discovery
                    "ip": device_info.get("ip"),  # Use consistent "ip" key
                    "name": f"KKT Device {device_id}",
                    "discovered_via": "UDP",
                    "productKey": product_key,  # Keep original productKey for device ID change detection
                    "product_name": product_key or "KKT Kolbe Device",
                    "device_type": "auto",
                }

                self.discovered_devices[device_id] = formatted_device
                self._update_device_last_seen(device_id)

                # Trigger Home Assistant discovery flow
                # Use callback to schedule in the main event loop
                if hasattr(self, "_discovery_callback"):
                    self._discovery_callback(formatted_device)

                # Rate-limited log for device additions
                if _should_log(f"added_udp_{device_id}"):
                    _LOGGER.debug(f"Added UDP discovered KKT device: {device_id[:8]}...")

        except Exception as e:
            _LOGGER.error(f"Failed to process UDP device: {e}")

    def _schedule_discovery_trigger(self, device_info: dict[str, Any]) -> None:
        """Schedule discovery trigger in the main event loop."""
        try:
            # Use call_soon_threadsafe since UDP callbacks run in different thread
            loop = self.hass.loop
            loop.call_soon_threadsafe(lambda: self.hass.async_create_task(self._async_trigger_discovery(device_info)))
        except Exception as e:
            _LOGGER.error(f"Failed to schedule discovery trigger: {e}")

    async def async_stop(self) -> None:
        """Stop UDP discovery."""
        # Cancel periodic cleanup task
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None

        # Stop UDP listeners
        for transport, _protocol in self._udp_listeners:
            transport.close()
        self._udp_listeners.clear()

        # Clear device cache on stop
        self.discovered_devices.clear()
        self._device_last_seen.clear()

        _LOGGER.info("Stopped KKT Kolbe UDP discovery")

    async def _async_trigger_discovery(self, device_info: dict[str, Any]) -> None:
        """Trigger Home Assistant discovery flow."""
        try:
            # Extract device_id from UDP discovery data (gwId) or use existing device_id
            device_id = device_info.get("device_id") or device_info.get("gwId")
            product_id = device_info.get("productKey") or device_info.get("product_id")
            new_ip = device_info.get("ip")

            # Check for device ID change by matching product_id
            await self._check_device_id_changed(product_id, device_id, new_ip)

            discovery_info = {
                "host": device_info["ip"],  # Use ip but keep "host" key for compatibility
                "device_id": device_id,
                "model": device_info.get("model"),
                "name": device_info.get("product_name", device_info["name"]),
                "discovered_via": device_info.get("discovered_via", "UDP"),
            }

            # Create a unique identifier for this discovery
            device_info.get("device_id", device_info["ip"])

            # Trigger automatic discovery flow
            try:
                from homeassistant.helpers import discovery_flow

                flow_result = discovery_flow.async_create_flow(
                    self.hass,
                    DOMAIN,
                    context={"source": "zeroconf"},
                    data=discovery_info,
                )

                # Only await if it's actually awaitable
                if flow_result is not None:
                    await flow_result

            except Exception:
                pass  # Discovery flow creation is non-critical

        except Exception as e:
            _LOGGER.error(f"Failed to trigger discovery: {e}", exc_info=True)

    async def _check_device_id_changed(
        self, product_id: str | None, new_device_id: str | None, new_ip: str | None
    ) -> None:
        """Check if a discovered device has a different ID than configured.

        This detects when a device was re-added to Tuya/SmartLife and got a new device_id.
        Matches by product_id (primary) or IP address (fallback for older entries
        without product_id).
        """
        if not new_device_id:
            return

        from .device_context import iter_device_contexts

        for entry in list(iter_device_contexts(self.hass)):
            entry_device_id = entry.device_id
            if not entry_device_id:
                continue

            # Skip if this IS the configured device (no change)
            if entry_device_id == new_device_id:
                continue

            # Match by product_id (primary) or IP address (fallback)
            entry_product_id = entry.data.get("product_id")
            entry_ip = entry.data.get("ip_address") or entry.data.get("host")

            matched = False
            if entry_product_id and product_id and entry_product_id == product_id:
                matched = True
            elif entry_ip and new_ip and entry_ip == new_ip and not product_id:
                # IP-based fallback for entries without product_id
                matched = True

            if not matched:
                continue

            # Device ID has changed - create repair issue
            # ir.async_create_issue is idempotent, safe to call repeatedly
            issue_id = f"device_id_changed_{entry.entry_id}"

            if _should_log(f"device_id_changed_{entry.entry_id}"):
                _LOGGER.warning(
                    "Device ID change detected for %s: %s -> %s (IP: %s -> %s)",
                    entry.title,
                    entry_device_id[:12] + "...",
                    new_device_id[:12] + "...",
                    entry_ip or "unknown",
                    new_ip or "unknown",
                )

            # Always create repair issue (not gated by rate-limiting)
            try:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=True,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="device_id_changed",
                    translation_placeholders={
                        "entry_title": entry.title,
                        "old_device_id": entry_device_id[:12] + "...",
                        "new_device_id": new_device_id[:12] + "...",
                        "old_ip": entry_ip or "unknown",
                        "new_ip": new_ip or "unknown",
                    },
                    data={
                        "entry_id": entry.entry_id,
                        "entry_title": entry.title,
                        "old_device_id": entry_device_id,
                        "new_device_id": new_device_id,
                        "old_ip": entry_ip,
                        "new_ip": new_ip,
                    },
                )
            except Exception as e:
                _LOGGER.error("Failed to create repair issue: %s", e)
            return


# Global discovery instance
_discovery_instance: KKTKolbeDiscovery | None = None


async def async_start_discovery(hass: HomeAssistant) -> None:
    """Start the UDP discovery service."""
    global _discovery_instance

    if _discovery_instance is None:
        _discovery_instance = KKTKolbeDiscovery(hass)
        await _discovery_instance.async_start()


async def async_stop_discovery() -> None:
    """Stop the UDP discovery service."""
    global _discovery_instance

    if _discovery_instance:
        await _discovery_instance.async_stop()
        _discovery_instance = None


@callback
def async_record_mdns_device(device_id: str, host: str | None) -> None:
    """Note a device that Home Assistant's mDNS browser announced.

    Called by the config flow's zeroconf step, so the setup steps that list
    devices found on the network also show mDNS-only devices.
    """
    if _discovery_instance is None or not host:
        return
    known = _discovery_instance.discovered_devices.get(device_id)
    if known is not None:
        known["ip"] = host
    else:
        _discovery_instance.discovered_devices[device_id] = {
            "device_id": device_id,
            "ip": host,
            "name": f"KKT Device {device_id}",
            "discovered_via": "mDNS",
            "product_name": "KKT Kolbe Device",
            "device_type": "auto",
        }
    _discovery_instance._update_device_last_seen(device_id)


def get_discovered_devices() -> dict[str, dict[str, Any]]:
    """Get currently discovered devices."""
    global _discovery_instance

    if _discovery_instance:
        return _discovery_instance.discovered_devices.copy()
    return {}


async def simple_tuya_discover(timeout: int = 6) -> dict[str, dict[str, Any]]:
    """Active Tuya device discovery — listens AND actively probes 3.5 devices.

    - Listens on UDP 6666 (3.1) / 6667 (3.3) / 7000 (3.5) for self-broadcasts
    - Periodically sends a discovery-request packet to broadcast on port 7000
      so 3.5 devices (which don't broadcast unprompted) reveal themselves

    Device-on-3.3 broadcast unprompted every few seconds; for them this is just
    listening. Device-on-3.5 only respond to active probes; we send those on
    a 2-second cycle for the duration of the discovery window.

    Returns a dict keyed by device_id (gwId), each entry has at least
    ``{"ip": ..., "gwId": ..., "version": ..., "productKey": ...}``.
    """
    discovered = {}

    def device_found(device_info: dict[str, Any]) -> None:
        device_id = device_info.get("gwId", "")
        if device_id:
            discovered[device_id] = device_info

    loop = asyncio.get_running_loop()
    listeners: list[tuple[Any, Any]] = []
    probe_task: asyncio.Task[None] | None = None

    try:
        for port in UDP_PORTS:
            try:
                transport, protocol = await loop.create_datagram_endpoint(
                    lambda: TuyaUDPDiscovery(device_found), local_addr=("0.0.0.0", port)
                )
                listeners.append((transport, protocol))
            except Exception as e:
                _LOGGER.warning(f"Failed to start UDP listener on port {port}: {e}")

        if listeners:
            probe_task = asyncio.create_task(_active_probe_3_5_devices(loop, interval=2.0, runtime=timeout))
            await asyncio.sleep(timeout)

        return discovered

    except Exception as e:
        _LOGGER.error(f"Discovery failed: {e}")
        return {}
    finally:
        if probe_task is not None:
            probe_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await probe_task
        for transport, _protocol in listeners:
            with contextlib.suppress(Exception):
                transport.close()


async def _active_probe_3_5_devices(loop: asyncio.AbstractEventLoop, interval: float, runtime: float) -> None:
    """Periodically broadcast a Tuya discovery-request packet on UDP 7000.

    Tuya 3.5 devices do NOT broadcast their presence unprompted. They only
    respond to a discovery-request packet sent to UDP 7000. tinytuya does the
    same thing every ~6 seconds; we do it every ``interval`` seconds for
    ``runtime`` seconds so a setup-time scan reliably surfaces 3.5 hardware.

    The packet is built using tinytuya's own helpers so we stay
    forward-compatible if the protocol changes.
    """
    try:
        import tinytuya
    except ImportError:
        _LOGGER.debug("tinytuya not available — skipping active 3.5 discovery probe")
        return

    payload = b""
    try:
        bcast_json = json.dumps({"from": "app", "ip": "0.0.0.0"}).encode()
        bcast_msg = tinytuya.TuyaMessage(
            0, tinytuya.REQ_DEVINFO, None, bcast_json, 0, True, tinytuya.PREFIX_6699_VALUE, True
        )
        payload = tinytuya.pack_message(bcast_msg, hmac_key=tinytuya.udpkey)
    except Exception as err:
        _LOGGER.debug("Failed to build 3.5 probe packet (skipping): %s", err)
        return

    deadline = loop.time() + runtime

    transport: Any = None
    try:
        transport, _proto = await loop.create_datagram_endpoint(
            lambda: asyncio.DatagramProtocol(),
            family=socket.AF_INET,
            allow_broadcast=True,
        )
        while loop.time() < deadline:
            with contextlib.suppress(Exception):
                transport.sendto(payload, ("255.255.255.255", 7000))
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.debug("Active 3.5 probe failed: %s", err)
    finally:
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
