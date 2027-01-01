"""KKT Kolbe Tuya Device Handler with enhanced config flow and device selection."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import select
import socket
import time
from collections.abc import Callable
from typing import Any

import tinytuya
from homeassistant.core import HomeAssistant

from .const import DEFAULT_CONNECTION_TIMEOUT
from .const import DP_REFRESH_INTERVAL
from .const import HEARTBEAT_INTERVAL
from .const import LOCAL_PUSH_CHECK_INTERVAL
from .const import LOCAL_PUSH_MAX_FRAMES
from .const import LOCAL_PUSH_READ_TIMEOUT
from .const import RUNTIME_SOCKET_RETRIES
from .const import RUNTIME_SOCKET_TIMEOUT
from .const import SET_DP_ATTEMPTS
from .const import SET_DP_VERIFY_DELAY
from .const import TCP_KEEPALIVE_COUNT
from .const import TCP_KEEPALIVE_IDLE
from .const import TCP_KEEPALIVE_INTERVAL
from .exceptions import KKTAuthenticationError
from .exceptions import KKTConnectionError
from .exceptions import KKTDataPointError
from .exceptions import KKTTimeoutError
from .pending_writes import same_dp_value

_LOGGER = logging.getLogger(__name__)


def _tinytuya_error_code(result: Any) -> str | None:
    """Return tinytuya's error code if ``result`` is one of its error dicts."""
    if isinstance(result, dict) and "Err" in result:
        return str(result["Err"])
    return None


class KKTKolbeTuyaDevice:
    """Handle communication with KKT Kolbe device via Tuya protocol."""

    def __init__(
        self, device_id: str, ip_address: str, local_key: str, version: str = "auto", hass: HomeAssistant | None = None
    ) -> None:
        """Initialize the Tuya device connection.

        Args:
            device_id: Tuya device ID
            ip_address: IP address of the device
            local_key: Local encryption key
            version: Protocol version ("auto" or specific version like "3.3")
            hass: Home Assistant instance (optional, for executor job scheduling)
        """
        self.device_id = device_id
        self.ip_address = ip_address
        self.local_key = local_key
        self._local_key_bytes: bytes | None = None  # Cached latin1-encoded key
        self.version = version

        # Debug: Log local_key encoding details
        self._debug_local_key_encoding(local_key)
        self._device: Any = None
        self._status: dict[str, Any] = {}
        self._connected = False
        self._hass = hass
        # tinytuya devices are not thread-safe: status polls, writes and
        # heartbeats must never share the socket at the same time, or replies
        # get mixed up (and look like decryption/auth errors).
        self._io_lock = asyncio.Lock()
        self._keepalive_socket_id: int | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._last_io: float = 0.0
        # Callbacks for DPs the device pushes on its own over the local socket
        self._status_listeners: list[Callable[[dict[str, Any]], None]] = []
        # DPs the device profile expects. Many Tuya firmwares leave RAW DPs
        # (e.g. the cooktop zone bitfields 161-167) out of the status reply;
        # missing ones are requested with UPDATEDPS and arrive as pushed frames.
        self.expected_dps: list[int] = []
        self._last_dp_refresh: float = 0.0
        # DPs that trigger something and fall back on their own (filter reset):
        # reading the old value back after a write is normal for them.
        self.momentary_dps: frozenset[int] = frozenset()

        # Connection statistics for diagnostics
        self._connection_stats: dict[str, Any] = {
            "total_connects": 0,
            "total_disconnects": 0,
            "total_reconnects": 0,
            "total_timeouts": 0,
            "total_errors": 0,
            "last_connect_time": None,
            "last_disconnect_time": None,
            "protocol_version_detected": None,
        }
        # Don't connect in __init__ - will be done async

    def _debug_local_key_encoding(self, local_key: str) -> None:
        """Warn about a local key that is unlikely to work, without logging it.

        The key encrypts all local traffic, so neither the key nor any
        encoding of it (hex, character codes) may end up in the log.
        """
        if len(local_key) != 16 or any(ord(c) > 127 for c in local_key):
            _LOGGER.warning(
                "Local key of device %s has %d characters%s (expected 16 ASCII characters); "
                "if the connection fails, fetch the key again",
                self.device_id[:8],
                len(local_key),
                ", some non-ASCII" if any(ord(c) > 127 for c in local_key) else "",
            )

    def _drop_device(self) -> None:
        """Forget the device connection and close its socket.

        Tuya devices accept only very few local TCP connections. A socket that
        is dropped without close() stays half-open on the device until it
        times out and can block the next connection attempt.
        """
        device = self._device
        self._device = None
        self._connected = False
        self._keepalive_socket_id = None
        if device is not None:
            with contextlib.suppress(Exception):
                device.close()

    async def _async_device_call(self, func: Callable[..., Any] | None, *args: Any, timeout: float) -> Any:
        """Run one tinytuya call on the shared socket, serialized and with timeout.

        Frames the device pushed before the call are read first and handed to
        the listeners. ``func=None`` only reads those.
        """
        frames: list[Any] = []
        try:
            async with self._io_lock:
                device = self._device
                if device is None:
                    raise KKTConnectionError(
                        operation="device_call", device_id=self.device_id[:8], reason="Device not connected"
                    )
                result = await asyncio.wait_for(
                    self._run_executor_job(self._call_after_waiting_frames, device, frames, func, *args),
                    timeout=timeout,
                )
                self._last_io = time.monotonic()
                # tinytuya opens a new socket after every reconnect
                self._configure_socket_keepalive(device)
                return result
        finally:
            for frame in frames:
                self._publish_pushed(frame)

    def _call_after_waiting_frames(
        self, device: Any, frames: list[Any], func: Callable[..., Any] | None, *args: Any
    ) -> Any:
        """Read the socket empty into ``frames``, then run the call (executor).

        tinytuya does not match replies to requests: a call returns the next
        message it finds on the socket. A status frame still waiting there
        would be taken for the reply, and every later reply would lag behind
        by one.
        """
        while len(frames) < LOCAL_PUSH_MAX_FRAMES and self._socket_has_data(device):
            frames.append(self._receive_pushed(device))
        return func(*args) if func is not None else None

    def add_status_listener(self, listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Register a callback for DPs the device pushes over the local socket.

        Tuya devices send a STATUS frame on their own when something changes on
        the device (button pressed, timer finished). The callback runs on the
        event loop with the changed DPs (string keys). Returns an unsubscribe
        function.
        """
        self._status_listeners.append(listener)

        def _remove() -> None:
            with contextlib.suppress(ValueError):
                self._status_listeners.remove(listener)

        return _remove

    def _start_heartbeat(self) -> None:
        """Keep the persistent socket alive and listen for pushed status frames."""
        if self._heartbeat_task is not None and not self._heartbeat_task.done():
            return
        if self._hass is not None:
            self._heartbeat_task = self._hass.async_create_background_task(
                self._async_heartbeat_loop(), name=f"kkt_kolbe_heartbeat_{self.device_id[:8]}"
            )
        else:
            self._heartbeat_task = asyncio.get_running_loop().create_task(self._async_heartbeat_loop())

    def _stop_heartbeat(self) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

    async def _async_heartbeat_loop(self) -> None:
        """Read pushed status frames and send a Tuya HEART_BEAT when idle.

        Many Tuya firmwares close an idle local connection after ~30 s. With a
        30 s poll interval the socket was regularly gone at poll time and every
        poll had to reconnect (incl. session key negotiation on 3.4/3.5), which
        is what makes devices look like they keep dropping off Wi-Fi.

        The same loop picks up STATUS frames the device sends on its own, so a
        change made on the device shows up in Home Assistant within about a
        second instead of at the next poll (Issue #9).
        """
        while True:
            await asyncio.sleep(min(LOCAL_PUSH_CHECK_INTERVAL, HEARTBEAT_INTERVAL))
            if not self.is_connected or self._io_lock.locked():
                continue
            device = self._device
            if device is None:
                continue
            try:
                if self._socket_has_data(device):
                    await self._async_device_call(None, timeout=5.0)
                    continue
                if time.monotonic() - self._last_io < HEARTBEAT_INTERVAL:
                    continue
                await self._async_device_call(device.heartbeat, True, timeout=5.0)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("Heartbeat failed for %s, reconnecting on next poll: %s", self.device_id[:8], err)
                self._drop_device()

    @staticmethod
    def _socket_has_data(device: Any) -> bool:
        """Return True if tinytuya's socket has bytes waiting (non-blocking check)."""
        sock = getattr(device, "socket", None)
        if sock is None:
            return False
        try:
            readable, _, _ = select.select([sock], [], [], 0)
        except OSError, ValueError, TypeError:
            # closed socket or a test double without a file descriptor
            return False
        return bool(readable)

    def _receive_pushed(self, device: Any) -> Any:
        """Read one pushed frame with a short timeout (runs in the executor)."""
        try:
            device.set_socketTimeout(LOCAL_PUSH_READ_TIMEOUT)
            return device.receive()
        finally:
            with contextlib.suppress(Exception):
                device.set_socketTimeout(RUNTIME_SOCKET_TIMEOUT)

    def _publish_pushed(self, result: Any) -> None:
        """Hand the DPs of a frame the device pushed to the listeners."""
        if not isinstance(result, dict):
            return
        dps = result.get("dps")
        if not isinstance(dps, dict) or not dps:
            # heartbeat ack or error frame, nothing to report
            return
        changed = {str(k): v for k, v in dps.items()}
        merged = dict(self._status.get("dps", {}))
        merged.update(changed)
        self._status = {"dps": merged}
        _LOGGER.debug("Local push from %s: %s", self.device_id[:8], changed)
        for listener in list(self._status_listeners):
            try:
                listener(changed)
            except Exception:
                _LOGGER.exception("Local push listener failed for %s", self.device_id[:8])

    async def _async_request_missing_dps(self, dps: dict[str, Any]) -> None:
        """Ask the device to report expected DPs that the status reply left out.

        The answers come back as STATUS frames that the heartbeat loop reads
        and hands to the coordinators (local push). Throttled, and failures
        are only logged: the regular poll result stays valid either way.
        """
        missing = [dp for dp in self.expected_dps if str(dp) not in dps]
        if not missing or self._device is None:
            return
        now = time.monotonic()
        if now - self._last_dp_refresh < DP_REFRESH_INTERVAL:
            return
        self._last_dp_refresh = now
        _LOGGER.debug("Requesting DPs %s from %s (not in status reply)", missing, self.device_id[:8])
        try:
            await self._async_device_call(self._device.updatedps, missing, True, timeout=5.0)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("UPDATEDPS request failed for %s: %s", self.device_id[:8], err)

    async def async_connect(self) -> None:
        """Establish async connection to the device with timeout protection and retry mechanism."""
        from datetime import datetime

        if self._connected:
            return

        max_retries = 2  # Reduced from 3 to speed up failure detection
        base_retry_delay = 3.0  # Base delay for retry

        # Quick pre-check before full protocol detection
        is_reachable = await self.async_quick_check(timeout=2.0)
        if not is_reachable:
            # Runs on every poll while the device is off. The caller reports the
            # outage: the coordinator once (and once on recovery), setup as retry.
            _LOGGER.debug("Quick check failed for device at %s: offline or unreachable", self.ip_address)
            self._connection_stats["total_errors"] += 1
            raise KKTConnectionError(
                operation="quick_check",
                device_id=self.device_id[:8],
                reason="Device not reachable on port 6668 - check if device is online",
            )

        for attempt in range(max_retries):
            # Add jitter to retry delay to prevent thundering herd
            retry_delay = base_retry_delay * (0.5 + random.random())

            try:
                _LOGGER.info(
                    f"Attempting connection to device {self.device_id[:8]}... "
                    f"at {self.ip_address} (attempt {attempt + 1}/{max_retries})"
                )

                # Apply timeout protection for connection operations
                # Total timeout is 15s (4 versions × 3s + overhead)
                await asyncio.wait_for(self._perform_connection(), timeout=DEFAULT_CONNECTION_TIMEOUT)

                # Update connection statistics
                self._connection_stats["total_connects"] += 1
                self._connection_stats["last_connect_time"] = datetime.now().isoformat()
                if attempt > 0:
                    self._connection_stats["total_reconnects"] += 1

                # Runtime socket settings: detection uses short timeouts and a
                # single try; a working connection should survive a lost packet
                if self._device:
                    with contextlib.suppress(Exception):
                        self._device.set_socketTimeout(RUNTIME_SOCKET_TIMEOUT)
                        self._device.set_socketRetryLimit(RUNTIME_SOCKET_RETRIES)
                    self._configure_socket_keepalive(self._device)
                    self._last_io = time.monotonic()
                    self._start_heartbeat()

                _LOGGER.info(f"Successfully connected to device {self.device_id[:8]}... at {self.ip_address}")
                return

            except asyncio.CancelledError:
                # Handle cancellation gracefully
                self._drop_device()
                _LOGGER.warning(f"Connection attempt cancelled for device at {self.ip_address}")
                raise  # Always re-raise CancelledError

            except TimeoutError as timeout_err:
                self._drop_device()
                self._connection_stats["total_timeouts"] += 1
                if attempt == max_retries - 1:
                    _LOGGER.error(
                        f"Connection timeout after {DEFAULT_CONNECTION_TIMEOUT} seconds for device at {self.ip_address}. "
                        f"Device may be offline or network unreachable."
                    )
                    raise KKTTimeoutError(
                        operation="connect", device_id=self.device_id[:8], timeout=DEFAULT_CONNECTION_TIMEOUT
                    ) from timeout_err
                _LOGGER.info(f"Timeout, retrying in {retry_delay:.1f}s...")
                await asyncio.sleep(retry_delay)

            except KKTAuthenticationError as e:
                # Authentication errors should not be retried - re-raise immediately
                self._drop_device()
                _LOGGER.error(f"Authentication failed for device at {self.ip_address}: {e}")
                raise

            except (KKTConnectionError, KKTTimeoutError) as e:
                # Re-raise our custom exceptions immediately without retry
                self._drop_device()
                _LOGGER.error(
                    f"Connection failed for device at {self.ip_address}: {e}\n"
                    f"This error typically indicates:\n"
                    f"  - Device not found on network\n"
                    f"  - Incorrect local key\n"
                    f"  - Incompatible Tuya protocol version\n"
                    f"Skipping retries for this error type."
                )
                raise

            except Exception as e:
                self._drop_device()
                if attempt == max_retries - 1:
                    _LOGGER.error(
                        f"Failed to connect to device at {self.ip_address} after {max_retries} attempts.\n"
                        f"Last error: {e}\n"
                        f"Please verify device is online and configuration is correct."
                    )
                    raise KKTConnectionError(operation="connect", device_id=self.device_id[:8], reason=str(e)) from e
                _LOGGER.info(f"Connection attempt {attempt + 1} failed: {e}, retrying in {retry_delay}s...")
                await asyncio.sleep(retry_delay)

    async def _run_executor_job(self, func: Callable[..., Any], *args: Any) -> Any:
        """Run a function in executor - use hass if available, otherwise fallback to loop.

        This follows Home Assistant best practices for running blocking I/O.
        """
        if self._hass:
            return await self._hass.async_add_executor_job(func, *args)
        else:
            # Fallback for cases where hass is not available (e.g., tests)
            loop = asyncio.get_running_loop()
            if args:
                return await loop.run_in_executor(None, func, *args)
            else:
                return await loop.run_in_executor(None, func)

    def _get_key_variants(self) -> list[tuple[str, str]]:
        """Generate local_key variants to try for encoding issues.

        Returns a list of (key_variant, description) tuples.
        Some devices have keys that were incorrectly encoded/decoded.
        """
        variants = [(self.local_key, "original")]

        # If key has non-ASCII characters, try re-encoding
        if any(ord(c) > 127 for c in self.local_key):
            try:
                # Try latin1->utf8 re-encoding
                latin1_fixed = self.local_key.encode("latin1").decode("utf-8")
                if latin1_fixed != self.local_key:
                    variants.append((latin1_fixed, "latin1->utf8"))
            except UnicodeDecodeError, UnicodeEncodeError:
                pass

            try:
                # Try utf8->latin1 re-encoding
                utf8_fixed = self.local_key.encode("utf-8").decode("latin1")
                if utf8_fixed != self.local_key:
                    variants.append((utf8_fixed, "utf8->latin1"))
            except UnicodeDecodeError, UnicodeEncodeError:
                pass

        return variants

    def _is_error_914(self, status: Any) -> bool:
        """Check if status response is Error 914 (key/version check failed)."""
        if isinstance(status, dict):
            err_code = status.get("Err", status.get("err", ""))
            return str(err_code) == "914"
        return False

    async def _try_connect_with_key(self, local_key: str, version: float) -> tuple[Any, dict[str, Any] | None]:
        """Try to connect with a specific key and version.

        Returns (device, status) tuple. Device is None if connection failed.
        """
        test_device = None
        try:
            test_device = await self._run_executor_job(
                lambda: tinytuya.Device(
                    dev_id=self.device_id, address=self.ip_address, local_key=local_key, version=version
                )
            )

            # Configure device with LocalTuya-style settings
            test_device.set_socketPersistent(True)
            test_device.set_socketNODELAY(True)
            test_device.set_socketTimeout(3)
            test_device.set_socketRetryLimit(1)

            # Get status with timeout
            test_status = await asyncio.wait_for(self._run_executor_job(test_device.status), timeout=3.0)

            return test_device, test_status

        except TimeoutError:
            if test_device:
                with contextlib.suppress(Exception):
                    test_device.close()
            return None, None

        except Exception:
            if test_device:
                with contextlib.suppress(Exception):
                    test_device.close()
            raise

    async def _perform_connection(self) -> None:
        """Perform the actual connection logic."""
        # Get key variants to try (for encoding issues)
        key_variants = self._get_key_variants()
        error_914_count = 0

        # LocalTuya-inspired authentication with enhanced protocol detection
        if self.version == "auto":
            _LOGGER.info(f"Auto-detecting Tuya protocol version for {self.ip_address}")

            # Try each version with each key variant. Order roughly by frequency
            # in the wild: 3.3/3.4 are most common KKT firmwares, 3.5 is the
            # newest (PLOOM and other 2024+ models, Issue #8), 3.1/3.2 legacy.
            for test_version in [3.3, 3.4, 3.5, 3.1, 3.2]:
                for key_variant, key_desc in key_variants:
                    _LOGGER.debug(f"Testing version {test_version} with {key_desc} key for device {self.device_id[:8]}")
                    test_device = None

                    try:
                        test_device, test_status = await self._try_connect_with_key(key_variant, float(test_version))

                        if test_status is None:
                            _LOGGER.debug(f"Version {test_version} ({key_desc}) timeout")
                            continue

                        # Check for Error 914
                        if self._is_error_914(test_status):
                            error_914_count += 1
                            _LOGGER.debug(
                                f"Error 914 with version {test_version} ({key_desc} key) - "
                                f"device key/version check failed"
                            )
                            if test_device:
                                with contextlib.suppress(Exception):
                                    test_device.close()
                            continue

                        # Check for valid DPS response
                        if (
                            test_status
                            and isinstance(test_status, dict)
                            and "dps" in test_status
                            and test_status["dps"]
                            and len(test_status["dps"]) > 0
                        ):
                            self.version = str(test_version)
                            self._connection_stats["protocol_version_detected"] = str(test_version)

                            # If we used a variant key, update local_key
                            if key_variant != self.local_key:
                                _LOGGER.warning(
                                    f"Connection successful with {key_desc} key variant! "
                                    f"Original key had encoding issues."
                                )
                                self.local_key = key_variant

                            _LOGGER.info(f"Detected Tuya protocol version: {test_version}")
                            self._device = test_device
                            self._connected = True
                            return
                        else:
                            # Invalid response, cleanup and try next
                            if test_device:
                                with contextlib.suppress(Exception):
                                    test_device.close()

                    except asyncio.CancelledError:
                        if test_device:
                            with contextlib.suppress(Exception):
                                test_device.close()
                        _LOGGER.warning(f"Protocol detection cancelled for version {test_version}")
                        raise

                    except Exception as e:
                        if test_device:
                            with contextlib.suppress(Exception):
                                test_device.close()

                        # Check if this is an authentication error
                        error_msg = str(e).lower()
                        if any(keyword in error_msg for keyword in ["decrypt", "encrypt", "hmac", "key", "auth"]):
                            _LOGGER.error(f"Authentication error detected: {e}")
                            raise KKTAuthenticationError(
                                device_id=self.device_id, message=f"Authentication failed - invalid local key: {e}"
                            ) from e

                        _LOGGER.debug(f"Version {test_version} ({key_desc}) failed: {type(e).__name__}")
                        continue

            # If we reach here, auto-detection failed
            if error_914_count > 0:
                _LOGGER.error(
                    f"Protocol auto-detection failed for device at {self.ip_address}\n"
                    f"Got Error 914 {error_914_count} times - this indicates:\n"
                    f"  - Local key is incorrect or has encoding issues\n"
                    f"  - Device may have been re-paired (key changed)\n"
                    f"  - Try using tinytuya wizard to get fresh key\n"
                    f"Key variants tried: {[desc for _, desc in key_variants]}"
                )
                raise KKTAuthenticationError(
                    device_id=self.device_id,
                    message=(
                        f"Device at {self.ip_address} rejected all key variants with Error 914 "
                        f"({error_914_count}x) across protocol versions 3.1-3.5 — local_key is stale "
                        f"or device was re-paired."
                    ),
                )

            _LOGGER.error(
                f"Protocol auto-detection failed for device at {self.ip_address}\n"
                f"Tested versions: 3.3, 3.4, 3.5, 3.1, 3.2\n"
                f"Common causes:\n"
                f"  1. Device is offline or unreachable\n"
                f"  2. Incorrect local key (check Tuya IoT Platform)\n"
                f"  3. Device uses unsupported protocol version\n"
                f"  4. Firewall blocking connection on port 6668\n"
                f"Recommendation: Verify device is online and local key is correct"
            )
            raise KKTConnectionError(
                operation="auto_detect",
                device_id=self.device_id[:8],
                reason=f"Device not responding to any Tuya protocol version (3.1-3.5). "
                f"Error 914 count: {error_914_count}. Check device connectivity and local key.",
            )
        # Use specified version with key variants for encoding issues
        version_float = float(self.version) if self.version != "auto" else 3.3
        error_914_seen = False

        for key_variant, key_desc in key_variants:
            try:
                test_device, test_status = await self._try_connect_with_key(key_variant, version_float)

                if test_status is None:
                    _LOGGER.debug(f"Version {version_float} ({key_desc}) timeout")
                    continue

                # Check for Error 914
                if self._is_error_914(test_status):
                    error_914_seen = True
                    _LOGGER.debug(f"Error 914 with version {version_float} ({key_desc} key)")
                    if test_device:
                        with contextlib.suppress(Exception):
                            test_device.close()
                    continue

                # Check for valid DPS response
                if test_status and isinstance(test_status, dict) and "dps" in test_status and test_status["dps"]:
                    # If we used a variant key, update local_key
                    if key_variant != self.local_key:
                        _LOGGER.warning(
                            f"Connection successful with {key_desc} key variant! Original key had encoding issues."
                        )
                        self.local_key = key_variant

                    self._device = test_device
                    self._connected = True
                    _LOGGER.info(f"Connected to device at {self.ip_address} using version {self.version}")
                    return
                else:
                    # Invalid response
                    if test_device:
                        with contextlib.suppress(Exception):
                            test_device.close()

            except asyncio.CancelledError:
                raise

            except Exception as e:
                # Check if this is an authentication error
                error_msg = str(e).lower()
                if any(keyword in error_msg for keyword in ["decrypt", "encrypt", "hmac", "key", "auth"]):
                    _LOGGER.error(f"Authentication error detected: {e}")
                    raise KKTAuthenticationError(
                        device_id=self.device_id, message=f"Authentication failed - invalid local key: {e}"
                    ) from e
                _LOGGER.debug(f"Version {version_float} ({key_desc}) failed: {e}")
                continue

        # All key variants failed
        if error_914_seen:
            raise KKTAuthenticationError(
                device_id=self.device_id,
                message=(
                    f"Error 914 on version {version_float}: device rejected all key variants — "
                    f"local_key is stale, has encoding issues, or device was re-paired."
                ),
            )
        raise KKTConnectionError(
            operation="validate_connection",
            device_id=self.device_id[:8],
            reason=f"Device did not return valid status for version {version_float}",
        )

    async def async_ensure_connected(self) -> None:
        """Ensure device is connected (async) with proper error handling."""
        if not self._connected:
            try:
                await self.async_connect()
            except KKTAuthenticationError, KKTConnectionError, KKTTimeoutError:
                # Re-raise our custom exceptions
                raise
            except Exception as e:
                # Convert any other exceptions to our format
                raise KKTConnectionError(
                    operation="ensure_connected", device_id=self.device_id[:8], reason=str(e)
                ) from e

    @property
    def is_connected(self) -> bool:
        """Return True if device is connected."""
        return self._connected and self._device is not None

    async def async_test_connection(self) -> bool:
        """Test connection to device without throwing exceptions (for config flow)."""
        try:
            await self.async_get_status()
            return True
        except KKTConnectionError, KKTTimeoutError, KKTDataPointError:
            return False
        except Exception as err:  # the config flow only needs yes/no, but keep the cause
            _LOGGER.debug("Connection test for %s failed unexpectedly: %r", self.device_id[:8], err)
            return False

    async def async_disconnect(self) -> None:
        """Disconnect from device and cleanup resources properly."""
        from datetime import datetime

        _LOGGER.debug(f"Disconnecting from device {self.device_id[:8]}...")

        self._stop_heartbeat()
        self._drop_device()
        self._connection_stats["total_disconnects"] += 1
        self._connection_stats["last_disconnect_time"] = datetime.now().isoformat()

        _LOGGER.debug(f"Disconnected from device {self.device_id[:8]}")

    async def async_quick_check(self, timeout: float = 2.0) -> bool:
        """Quick pre-check if device is reachable before full protocol detection.

        This performs a simple TCP socket connection to see if the device
        is even reachable, avoiding the longer protocol detection process
        for clearly unreachable devices.
        """
        try:
            # Try to open a socket connection to the Tuya port (6668)
            loop = asyncio.get_running_loop()

            def _check_socket() -> bool:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(timeout)
                try:
                    result = sock.connect_ex((self.ip_address, 6668))
                    return result == 0
                except TimeoutError, OSError:
                    return False
                finally:
                    sock.close()

            is_reachable: bool = await asyncio.wait_for(
                loop.run_in_executor(None, _check_socket), timeout=timeout + 0.5
            )

            if not is_reachable:
                _LOGGER.debug(f"Quick check: Device {self.ip_address} not reachable on port 6668")
            return is_reachable

        except TimeoutError:
            _LOGGER.debug(f"Quick check timeout for {self.ip_address}")
            return False
        except Exception as e:
            _LOGGER.debug(f"Quick check error for {self.ip_address}: {e}")
            return False

    @property
    def connection_stats(self) -> dict[str, Any]:
        """Get connection statistics for diagnostics."""
        return {
            **self._connection_stats,
            "is_connected": self._connected,
            "device_id": self.device_id[:8] + "...",
            "ip_address": self.ip_address,
            "protocol_version": self.version,
        }

    def _configure_socket_keepalive(self, device: Any) -> None:
        """Configure TCP Keep-Alive on the device socket."""
        try:
            # tinytuya keeps the TCP socket in ``device.socket`` (recreated on
            # every reconnect), configure each new socket once
            sock = getattr(device, "socket", None)
            if sock is not None and id(sock) != self._keepalive_socket_id:
                self._keepalive_socket_id = id(sock)
                # Enable TCP Keep-Alive
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

                # Platform-specific keep-alive settings
                import platform

                if platform.system() == "Linux":
                    # TCP_KEEPIDLE - time before sending keepalive probes
                    tcp_keepidle = getattr(socket, "TCP_KEEPIDLE", 4)  # 4 is the value on Linux
                    sock.setsockopt(socket.IPPROTO_TCP, tcp_keepidle, TCP_KEEPALIVE_IDLE)
                    # TCP_KEEPINTVL - interval between probes
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, TCP_KEEPALIVE_INTERVAL)
                    # TCP_KEEPCNT - number of failed probes before declaring dead
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, TCP_KEEPALIVE_COUNT)
                elif platform.system() == "Darwin":  # macOS
                    # macOS uses TCP_KEEPALIVE for idle time
                    sock.setsockopt(socket.IPPROTO_TCP, 0x10, TCP_KEEPALIVE_IDLE)

                _LOGGER.debug(f"TCP Keep-Alive configured for device {self.device_id[:8]}")
        except Exception as e:
            _LOGGER.debug(f"Could not configure TCP Keep-Alive: {e}")

    @property
    def is_on(self) -> bool:
        """Return True if device is on (DP 1)."""
        return bool(self.get_dp_value(1, False))

    def get_dp_value(self, dp: int, default: Any = None) -> Any:
        """Get data point value from cached status."""
        return self._status.get("dps", {}).get(str(dp), default)

    async def async_get_status(self) -> dict[str, Any]:
        """Get current device status asynchronously with explicit status retrieval logic.

        Important: Tuya devices often send partial updates (delta updates).
        TinyTuya internally merges these into a cached status.
        This method returns the merged/cached data, not just the last partial update.
        """
        await self.async_ensure_connected()

        if not self._device:
            raise KKTConnectionError(
                operation="get_status", device_id=self.device_id[:8], reason="Device not connected"
            )

        try:
            # Explicit status() call with timeout protection
            # This triggers a status request and tinytuya internally merges
            # the response with any cached data
            status = await self._async_device_call(self._device.status, timeout=10.0)

            # Enhanced validation and error handling
            if not status:
                raise KKTDataPointError(
                    operation="get_status", device_id=self.device_id[:8], reason="Device returned empty status"
                )

            if not isinstance(status, dict):
                raise KKTDataPointError(
                    operation="get_status",
                    device_id=self.device_id[:8],
                    reason=f"Invalid status format: {type(status)}",
                )

            if "dps" not in status:
                raise KKTDataPointError(
                    operation="get_status", device_id=self.device_id[:8], reason="Status missing 'dps' field"
                )

            # Try to get the merged/cached DPs from tinytuya
            # TinyTuya maintains a dps_cache that contains all DPs seen so far
            # This is crucial for devices that send partial updates (delta updates)
            dps: dict[str, Any] = status.get("dps", {})
            partial_update_count = len(dps)

            # Debug: Log available cache attributes
            _LOGGER.debug(
                f"Cache check: dps_cache exists={hasattr(self._device, 'dps_cache')}, "
                f"_cache exists={hasattr(self._device, '_cache')}"
            )

            # Check for dps_cache (merged DPs from all updates)
            if hasattr(self._device, "dps_cache"):
                cached_dps = self._device.dps_cache
                _LOGGER.debug(f"dps_cache content: {list(cached_dps.keys()) if cached_dps else 'empty'}")
                if isinstance(cached_dps, dict) and len(cached_dps) > len(dps):
                    _LOGGER.debug(
                        f"Using merged dps_cache with {len(cached_dps)} data points "
                        f"(partial update had {partial_update_count} DPs)"
                    )
                    dps = cached_dps

            # Alternative: try _cache directly (tinytuya internal)
            if hasattr(self._device, "_cache") and self._device._cache:
                internal_cache = self._device._cache
                if isinstance(internal_cache, dict) and "dps" in internal_cache:
                    cached_dps = internal_cache.get("dps", {})
                    _LOGGER.debug(f"_cache['dps'] content: {list(cached_dps.keys()) if cached_dps else 'empty'}")
                    if len(cached_dps) > len(dps):
                        _LOGGER.debug(
                            f"Using _cache['dps'] with {len(cached_dps)} data points (current has {len(dps)} DPs)"
                        )
                        dps = cached_dps

            # Keep DPs that arrived as pushed frames but are not in this reply
            merged = dict(self._status.get("dps", {}))
            merged.update({str(k): v for k, v in dps.items()})
            dps = merged
            self._status = {"dps": dps}  # Store for get_dp_value()
            _LOGGER.debug(f"Retrieved status with {len(dps)} data points: {list(dps.keys())}")
            await self._async_request_missing_dps(dps)
            return dps

        except asyncio.CancelledError:
            # Handle cancellation - cleanup but re-raise
            self._drop_device()
            _LOGGER.debug(f"get_status cancelled for device at {self.ip_address}")
            raise

        except TimeoutError as timeout_err:
            self._drop_device()
            raise KKTTimeoutError(operation="get_status", device_id=self.device_id[:8], timeout=10.0) from timeout_err
        except KKTDataPointError, KKTTimeoutError:
            # Re-raise our custom exceptions
            raise
        except Exception as e:
            _LOGGER.error(f"Failed to get device status: {e}")
            self._drop_device()
            raise KKTConnectionError(operation="get_status", device_id=self.device_id[:8], reason=str(e)) from e

    async def async_update_status(self) -> None:
        """Update device status asynchronously with timeout protection."""
        await self.async_ensure_connected()

        if not self._device:
            raise KKTConnectionError(
                operation="update_status", device_id=self.device_id[:8], reason="Device not connected"
            )

        try:
            # Explicit status() call with timeout protection
            status = await self._async_device_call(self._device.status, timeout=10.0)

            if isinstance(status, dict) and _tinytuya_error_code(status) is None and "dps" in status:
                self._status = status
                _LOGGER.debug(f"Status updated with {len(status.get('dps', {}))} data points")
            else:
                _LOGGER.warning("Received invalid status during update")

        except asyncio.CancelledError:
            # Handle cancellation - cleanup but re-raise
            self._drop_device()
            _LOGGER.debug(f"update_status cancelled for device at {self.ip_address}")
            raise

        except TimeoutError as timeout_err:
            self._drop_device()
            raise KKTTimeoutError(
                operation="update_status", device_id=self.device_id[:8], timeout=10.0
            ) from timeout_err
        except Exception as e:
            _LOGGER.error(f"Failed to update device status: {e}")
            self._drop_device()
            raise KKTConnectionError(operation="update_status", device_id=self.device_id[:8], reason=str(e)) from e

    async def async_set_dp(self, dp: int, value: Any) -> bool:
        """Write a data point and make sure the device took the value.

        Some firmwares acknowledge a write and ignore it (e.g. while the hood
        is operated at its own panel). If the reply does not report the new
        value, the state is read back; a DP that still holds its old value is
        written once more and then reported as failed.

        Raises:
            KKTDataPointError: The write failed or the device ignored it.
        """
        await self.async_ensure_connected()
        before = self.get_dp_value(dp)

        for attempt in range(1, SET_DP_ATTEMPTS + 1):
            result = await self._async_write_dp(dp, value)
            self._publish_pushed(result)
            if self._reports_dp(result, dp, value):
                _LOGGER.debug("Set DP %s to %s", dp, value)
                return True
            if before is None or same_dp_value(before, value) or dp in self.momentary_dps:
                # Nothing to compare with: the old value is unknown, equal to
                # the new one, or expected to come back
                _LOGGER.debug("Device acknowledged DP %s = %s without reporting a change", dp, value)
                return True
            if not await self._async_dp_unchanged(dp, before):
                return True
            _LOGGER.debug("Device ignored DP %s = %s (attempt %d of %d)", dp, value, attempt, SET_DP_ATTEMPTS)

        raise KKTDataPointError(
            operation="set_dp",
            device_id=self.device_id[:8],
            data_point=dp,
            reason=f"the device ignored the value {value} and kept {before}",
        )

    @staticmethod
    def _reports_dp(result: Any, dp: int, value: Any) -> bool:
        """Return True if a reply reports the DP with the given value."""
        dps = result.get("dps") if isinstance(result, dict) else None
        return isinstance(dps, dict) and same_dp_value(dps.get(str(dp), dps.get(dp)), value)

    async def _async_dp_unchanged(self, dp: int, before: Any) -> bool:
        """Return True if the device still reports the value from before a write.

        Any other value counts as accepted: a device may adjust what it was
        sent, and a zone bitfield also changes when another zone does. A
        failed read says nothing about the write, which was acknowledged.
        """
        await asyncio.sleep(SET_DP_VERIFY_DELAY)
        if not same_dp_value(self.get_dp_value(dp), before):
            # Already reported as a pushed frame
            return False
        if self._device is None:
            return False
        try:
            status = await self._async_device_call(self._device.status, timeout=10.0)
        except asyncio.CancelledError:
            self._drop_device()
            raise
        except Exception as err:
            _LOGGER.debug("Could not read DP %s back from %s: %s", dp, self.device_id[:8], err)
            self._drop_device()
            return False
        self._publish_pushed(status)
        return self._reports_dp(status, dp, before)

    async def _async_write_dp(self, dp: int, value: Any) -> Any:
        """Send one write and return tinytuya's reply; raise if it failed."""
        if not self._device:
            raise KKTConnectionError(operation="set_dp", device_id=self.device_id[:8], reason="Device not connected")

        try:
            # Explicit set_value() call with timeout protection
            result = await self._async_device_call(self._device.set_value, dp, value, timeout=8.0)
        except asyncio.CancelledError:
            # Handle cancellation - cleanup but re-raise
            self._drop_device()
            _LOGGER.debug(f"set_dp cancelled for DP {dp} on device at {self.ip_address}")
            raise

        except TimeoutError as timeout_err:
            self._drop_device()
            raise KKTTimeoutError(
                operation="set_dp", device_id=self.device_id[:8], data_point=dp, timeout=8.0
            ) from timeout_err
        except Exception as e:
            _LOGGER.error(f"Failed to set DP {dp} to {value}: {e}")
            self._drop_device()
            raise KKTDataPointError(
                operation="set_dp", device_id=self.device_id[:8], data_point=dp, reason=str(e)
            ) from e

        # tinytuya reports transport failures (timeout, no connection, bad
        # payload) as an error dict instead of raising. Treat that as a failed
        # write so the pending value is rolled back and the caller sees it.
        error_code = _tinytuya_error_code(result)
        if error_code is not None:
            self._drop_device()
            reason = result.get("Error") or f"tinytuya error {error_code}"
            raise KKTDataPointError(operation="set_dp", device_id=self.device_id[:8], data_point=dp, reason=reason)
        return result
