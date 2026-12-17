"""Tuya Sharing SDK client for SmartLife/Tuya Smart app integration.

This client wraps the tuya-device-sharing-sdk library to provide QR-code based
authentication without requiring a Tuya IoT Developer account.

Authentication Flow:
1. User provides their User Code from SmartLife/Tuya Smart app
2. Client generates a QR code token via Tuya Cloud
3. User scans QR code with their app and authorizes
4. Client polls for authorization result
5. On success, client can fetch all devices including local_key

Reference implementations:
- tuya-local (make-all): https://github.com/make-all/tuya-local
- HA Core Tuya: https://github.com/home-assistant/core/tree/dev/homeassistant/components/tuya
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from ..const import QR_CODE_FORMAT
from ..const import QR_LOGIN_POLL_INTERVAL
from ..const import QR_LOGIN_TIMEOUT
from ..const import SMARTLIFE_CLIENT_ID
from ..const import SMARTLIFE_SCHEMA
from ..exceptions import KKTAuthenticationError
from ..exceptions import KKTConnectionError
from ..exceptions import KKTTimeoutError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Type alias for MQTT push callbacks dispatched by TuyaSharingClient.
# Signature: callback(updated_dps, report_type) where:
#   - updated_dps: dict mapping DP-id strings (e.g. "1", "4") to the new value
#   - report_type: currently always "report" (the SDK's Manager.on_message
#     filters PROTOCOL_DEVICE_REPORT internally and only invokes the listener
#     for actual device-pushed status reports). The parameter is retained for
#     forward compatibility with future report kinds.
PushCallback = Callable[[dict[str, Any], str], None]


@dataclass
class TuyaSharingDevice:
    """Representation of a device from Tuya Sharing API.

    This dataclass holds all relevant device information retrieved
    from the SmartLife/Tuya Smart cloud, including the crucial local_key
    needed for local device control.

    Attributes:
        device_id: Unique Tuya device identifier (20-22 characters)
        name: User-assigned device name from the app
        local_key: Encryption key for local LAN communication
        product_id: Tuya product identifier
        product_name: Product name (e.g., "KKT Kolbe HERMES")
        category: Device category (yyj=hood, dcl=cooktop)
        ip: Local IP address if available
        online: Whether device is currently online
        support_local: Whether device supports local control
        uuid: Unique device identifier (different from device_id)
        active_time: Last pairing timestamp (Unix epoch)
        create_time: First pairing timestamp (Unix epoch)
        update_time: Last status update timestamp (Unix epoch)
        time_zone: Device timezone string
        icon: Device icon URL
        kkt_device_type: Detected KKT device type key (set during filtering)
        kkt_product_name: Matched product name (set during filtering)
    """

    device_id: str
    name: str
    local_key: str
    product_id: str
    product_name: str
    category: str
    ip: str | None = None
    online: bool = False
    support_local: bool = True
    # Extended device info from SmartLife
    uuid: str | None = None
    active_time: int | None = None
    create_time: int | None = None
    update_time: int | None = None
    time_zone: str | None = None
    icon: str | None = None
    # Fields set during KKT device detection
    kkt_device_type: str | None = None
    kkt_product_name: str | None = None

    @classmethod
    def from_customer_device(cls, device: Any) -> TuyaSharingDevice:
        """Create TuyaSharingDevice from tuya_sharing.CustomerDevice.

        Args:
            device: CustomerDevice instance from tuya_sharing library

        Returns:
            New TuyaSharingDevice with data extracted from CustomerDevice
        """
        return cls(
            device_id=device.id,
            name=device.name,
            local_key=getattr(device, "local_key", "") or "",
            product_id=device.product_id,
            product_name=getattr(device, "product_name", "") or "",
            category=device.category,
            ip=getattr(device, "ip", None),
            online=getattr(device, "online", False),
            support_local=getattr(device, "support_local", True),
            # Extended device info
            uuid=getattr(device, "uuid", None),
            active_time=getattr(device, "active_time", None),
            create_time=getattr(device, "create_time", None),
            update_time=getattr(device, "update_time", None),
            time_zone=getattr(device, "time_zone", None),
            icon=getattr(device, "icon", None),
        )


@dataclass
class TuyaSharingAuthResult:
    """Result of QR code authentication.

    Contains all tokens and identifiers needed to maintain
    an authenticated session with the Tuya cloud.

    Attributes:
        success: Whether authentication was successful
        user_id: Tuya user ID (uid)
        terminal_id: Unique terminal identifier for this session
        endpoint: API endpoint URL (region-specific)
        access_token: OAuth access token
        refresh_token: Token for refreshing access_token
        expire_time: Unix timestamp when access_token expires
        timestamp: Server timestamp from authentication response
        error_message: Error description if authentication failed
    """

    success: bool
    user_id: str | None = None
    terminal_id: str | None = None
    endpoint: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    expire_time: int = 0
    timestamp: int = 0
    error_message: str | None = None


class TuyaSharingClient:
    """Client for interacting with Tuya Sharing API.

    This client provides QR-code based authentication flow that works
    with consumer SmartLife/Tuya Smart apps without requiring a
    Tuya IoT Developer account.

    The authentication flow:
    1. Initialize client with user_code from app
    2. Call async_generate_qr_code() to get QR code string
    3. Display QR code for user to scan with app
    4. Call async_poll_login_result() to wait for authorization
    5. Call async_get_devices() to retrieve device list with local_key

    For subsequent sessions, use async_from_stored_tokens() to restore
    authentication from stored token_info.

    Example:
        ```python
        # Initial setup
        client = TuyaSharingClient(hass, "EU12345678", "smartlife")
        qr_code = await client.async_generate_qr_code()
        # Display qr_code to user...
        auth_result = await client.async_poll_login_result()
        devices = await client.async_get_devices()
        token_info = client.get_token_info_for_storage()

        # Later restoration
        client = await TuyaSharingClient.async_from_stored_tokens(
            hass, token_info
        )
        devices = await client.async_get_devices()
        ```
    """

    def __init__(
        self,
        hass: HomeAssistant,
        user_code: str,
        app_schema: str = SMARTLIFE_SCHEMA,
    ) -> None:
        """Initialize the client.

        Args:
            hass: Home Assistant instance for async executor
            user_code: User code from SmartLife/Tuya Smart app
                       (found in: Me -> Settings -> Account and Security -> User Code)
            app_schema: App identifier - "smartlife" or "tuyaSmart"
        """
        self.hass = hass
        self._user_code = user_code
        self._app_schema = app_schema
        # tuya_sharing SDK objects are untyped; None until initialised
        self._login_control: Any = None
        self._manager: Any = None
        self._qr_token: str | None = None
        self._token_info: dict[str, Any] = {}
        self._auth_result: TuyaSharingAuthResult | None = None
        self._token_update_callback: Any | None = None  # Callback for token persistence
        self._auth_failed_logged: bool = False  # Rate-limit sign invalid logging
        # MQTT push dispatcher state (Task 1: v4.7 push listener).
        # _push_callbacks: device_id -> list of registered PushCallbacks
        # _sdk_listener: lazily created _KKTSharingDeviceListener; registered
        # with the SDK Manager exactly once while any callbacks exist, and
        # removed when the last callback is unregistered.
        self._push_callbacks: dict[str, list[PushCallback]] = {}
        self._sdk_listener: Any = None

    def set_token_update_callback(
        self,
        callback: Any,  # Callable[[dict[str, Any]], Awaitable[None]]
    ) -> None:
        """Set callback for when tokens are refreshed.

        The callback will be called with the new token_info dict whenever
        the SDK refreshes tokens. Use this to persist tokens to config entry.

        Args:
            callback: Async function that takes token_info dict
        """
        self._token_update_callback = callback
        _LOGGER.debug("Token update callback registered")

    # === MQTT push dispatcher (Task 1: v4.7 push listener) ===

    def register_push_callback(self, device_id: str, callback: PushCallback) -> None:
        """Register a callback for MQTT push updates for a device.

        On the first registration the SDK listener is created lazily and
        attached to the SDK Manager via add_device_listener. Subsequent
        registrations reuse the same listener.

        Synchronous-callback contract:
            The callback is invoked synchronously on the HA event loop via
            ``hass.loop.call_soon_threadsafe`` -> ``_dispatch_push`` ->
            ``callback(...)``. It MUST NOT block, await, or perform I/O
            directly. Decorate the callback with
            ``homeassistant.core.callback`` and keep it cheap. To trigger
            async work from inside the callback, schedule it with
            ``hass.async_create_task(...)``.

        Args:
            device_id: The Tuya device ID to subscribe to.
            callback: Synchronous callable invoked on the HA event loop with
                      (updated_dps, report_type). updated_dps is keyed by
                      DP-id strings (e.g. {"1": True}), report_type is "report".
        """
        if self._sdk_listener is None:
            self._sdk_listener = _KKTSharingDeviceListener(self)
            if self._manager is not None:
                self._manager.add_device_listener(self._sdk_listener)
            else:
                _LOGGER.warning(
                    "Push callback for device %s registered but Manager not yet "
                    "initialized - listener will not receive MQTT updates. "
                    "Ensure register_push_callback is called after async_get_devices().",
                    device_id[:8],
                )

        self._push_callbacks.setdefault(device_id, []).append(callback)
        _LOGGER.debug(
            "Registered push callback for device %s (total: %d)",
            device_id[:8],
            len(self._push_callbacks[device_id]),
        )

    def unregister_push_callback(self, device_id: str, callback: PushCallback) -> None:
        """Unregister a previously registered push callback.

        When the last callback for the last device is removed, the SDK
        listener is detached from the Manager and dropped.

        Args:
            device_id: The device ID whose callback should be removed.
            callback: The exact callable previously passed to register_push_callback.
        """
        callbacks = self._push_callbacks.get(device_id)
        if not callbacks:
            return
        try:
            callbacks.remove(callback)
        except ValueError:
            return
        if not callbacks:
            del self._push_callbacks[device_id]

        if not self._push_callbacks and self._sdk_listener is not None:
            if self._manager is not None:
                try:
                    self._manager.remove_device_listener(self._sdk_listener)
                except Exception as err:
                    _LOGGER.debug("remove_device_listener raised: %s", err)
            self._sdk_listener = None
            _LOGGER.debug("Removed SDK push listener (no remaining callbacks)")

    def _dispatch_push(
        self,
        device_id: str,
        updated_dps: dict[str, Any],
        report_type: str,
    ) -> None:
        """Dispatch an MQTT push to all registered callbacks for a device.

        Called on the HA event loop (the listener bridge uses
        loop.call_soon_threadsafe to hop from the SDK MQTT thread). Exceptions
        from individual callbacks are logged and isolated so one bad consumer
        cannot break delivery to the others.

        Args:
            device_id: The originating device ID.
            updated_dps: DP-id-keyed dict of changed data points.
            report_type: Currently always "report" (see PushCallback docstring).
        """
        for callback in list(self._push_callbacks.get(device_id, [])):
            try:
                callback(updated_dps, report_type)
            except Exception:
                # Never let one bad callback break delivery to others
                _LOGGER.exception(
                    "Push callback raised for device %s",
                    device_id[:8],
                )

    @property
    def user_code(self) -> str:
        """Get the user code."""
        return self._user_code

    @property
    def app_schema(self) -> str:
        """Get the app schema (smartlife or tuyaSmart)."""
        return self._app_schema

    @property
    def is_authenticated(self) -> bool:
        """Check if client has valid authentication."""
        return self._auth_result is not None and self._auth_result.success

    async def async_generate_qr_code(self) -> str:
        """Generate QR code token for app scanning.

        This initiates the authentication flow by requesting a QR code
        token from the Tuya cloud. The returned string should be encoded
        as a QR code and displayed to the user for scanning.

        Returns:
            QR code URL string in format "tuyaSmart--qrLogin?token=xxx"

        Raises:
            KKTConnectionError: If unable to connect to Tuya cloud
            KKTAuthenticationError: If user_code is invalid or rejected
        """
        from tuya_sharing import LoginControl

        def _generate() -> dict[str, Any]:
            self._login_control = LoginControl()
            result: dict[str, Any] = self._login_control.qr_code(
                SMARTLIFE_CLIENT_ID,
                self._app_schema,
                self._user_code,
            )
            return result

        try:
            response = await self.hass.async_add_executor_job(_generate)
        except Exception as err:
            _LOGGER.error("Failed to generate QR code: %s", err)
            raise KKTConnectionError(
                operation="qr_code_generation",
                reason=str(err),
            ) from err

        if not response.get("success"):
            error_code = response.get("code", "unknown")
            error_msg = response.get("msg", "Unknown error")
            _LOGGER.error("QR code generation failed: %s (code: %s)", error_msg, error_code)
            raise KKTAuthenticationError(
                message=f"QR code generation failed: {error_msg} (code: {error_code})",
            )

        self._qr_token = response.get("result", {}).get("qrcode")
        if not self._qr_token:
            raise KKTAuthenticationError(
                message="No QR token received in response",
            )

        qr_code_string = QR_CODE_FORMAT.format(token=self._qr_token)
        _LOGGER.debug("Generated QR code token (length: %d)", len(self._qr_token))
        return qr_code_string

    async def async_poll_login_result(
        self,
        timeout: float = QR_LOGIN_TIMEOUT,
        poll_interval: float = QR_LOGIN_POLL_INTERVAL,
    ) -> TuyaSharingAuthResult:
        """Poll for login result after QR code scan.

        This method polls the Tuya cloud for the authentication result
        after the user scans the QR code and authorizes in the app.

        Args:
            timeout: Maximum time to wait for authorization (seconds)
            poll_interval: Time between poll requests (seconds)

        Returns:
            Authentication result with tokens and session info

        Raises:
            KKTAuthenticationError: If not ready to poll or auth denied
            KKTTimeoutError: If user doesn't complete within timeout
        """
        if not self._qr_token or not self._login_control:
            raise KKTAuthenticationError(
                message="Must call async_generate_qr_code() first",
            )

        def _poll() -> tuple[bool, dict[str, Any]]:
            result: tuple[bool, dict[str, Any]] = self._login_control.login_result(
                self._qr_token,
                SMARTLIFE_CLIENT_ID,
                self._user_code,
            )
            return result

        start_time = asyncio.get_running_loop().time()
        poll_count = 0

        while True:
            elapsed = asyncio.get_running_loop().time() - start_time
            if elapsed >= timeout:
                _LOGGER.warning(
                    "QR code login timed out after %.1fs (%d polls)",
                    elapsed,
                    poll_count,
                )
                raise KKTTimeoutError(
                    operation="qr_login",
                    timeout=timeout,
                )

            try:
                poll_count += 1
                success, result = await self.hass.async_add_executor_job(_poll)
            except Exception as err:
                _LOGGER.debug("Poll attempt %d failed (retrying): %s", poll_count, err)
                await asyncio.sleep(poll_interval)
                continue

            if success:
                # Authentication successful
                # Note: API returns tokens at top level, not in nested token_info
                token_info = result.get("token_info") or {}
                _LOGGER.debug("QR login result keys: %s", list(result.keys()))

                # Get values from top level first, fall back to token_info
                user_id = result.get("uid") or token_info.get("uid")
                access_token = result.get("access_token") or token_info.get("access_token")
                refresh_token = result.get("refresh_token") or token_info.get("refresh_token")
                raw_expire_time = result.get("expire_time") or token_info.get("expire_time", 0)

                # Convert relative expire_time to absolute Unix timestamp if needed
                # Tuya API returns expire_time as seconds until expiry (e.g., 7200 for 2 hours)
                # We need to store as absolute timestamp for proper comparison later
                import time

                if raw_expire_time < 1000000000:  # Less than year 2001 = probably relative
                    expire_time = int(time.time()) + raw_expire_time
                    _LOGGER.debug(
                        "Converted relative expire_time %d to absolute timestamp %d", raw_expire_time, expire_time
                    )
                else:
                    expire_time = raw_expire_time

                if not user_id:
                    _LOGGER.warning("No user_id found in auth result, using terminal_id as fallback")
                    user_id = result.get("terminal_id", "unknown")

                self._auth_result = TuyaSharingAuthResult(
                    success=True,
                    user_id=user_id,
                    terminal_id=result.get("terminal_id"),
                    endpoint=result.get("endpoint"),
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expire_time=expire_time,
                    timestamp=result.get("t", 0),
                )

                # Store for later use
                self._token_info = {
                    "terminal_id": self._auth_result.terminal_id,
                    "endpoint": self._auth_result.endpoint,
                    "access_token": self._auth_result.access_token,
                    "refresh_token": self._auth_result.refresh_token,
                    "expire_time": self._auth_result.expire_time,
                    "uid": self._auth_result.user_id,
                    "t": self._auth_result.timestamp,
                }

                _LOGGER.info(
                    "QR code login successful after %.1fs (%d polls)",
                    elapsed,
                    poll_count,
                )
                return self._auth_result

            # Check for specific error codes indicating failure
            error_code = result.get("code")
            error_msg = result.get("msg", "")

            if error_code == "login_failed" or "denied" in error_msg.lower():
                _LOGGER.error("User denied authorization: %s", error_msg)
                self._auth_result = TuyaSharingAuthResult(
                    success=False,
                    error_message="User denied authorization",
                )
                raise KKTAuthenticationError(
                    message="User denied authorization in app",
                )

            # Not yet authorized, continue polling
            _LOGGER.debug(
                "Poll %d: awaiting authorization (%.1fs elapsed)",
                poll_count,
                elapsed,
            )
            await asyncio.sleep(poll_interval)

    async def async_get_devices(self) -> list[TuyaSharingDevice]:
        """Get all devices from the account.

        Retrieves all devices associated with the authenticated
        SmartLife/Tuya Smart account, including the local_key needed
        for local LAN communication.

        Returns:
            List of devices with local_key populated

        Raises:
            KKTAuthenticationError: If client is not authenticated
            KKTConnectionError: If unable to fetch devices from cloud
        """
        if not self._auth_result or not self._auth_result.success:
            raise KKTAuthenticationError(
                message="Must authenticate first via QR code",
            )

        # NOTE: tuya_sharing imports are inside _init_manager (executor thread)
        # to avoid blocking I/O in the event loop (HA 2025.12+ strict mode)
        client_ref = self  # Capture for use inside executor

        def _init_manager() -> Any:
            """Initialize the SDK Manager in executor thread.

            Imports tuya_sharing here to avoid blocking I/O in the event loop.
            """
            from tuya_sharing import Manager
            from tuya_sharing import SharingTokenListener

            class TokenListener(SharingTokenListener):  # type: ignore[misc]
                """Listener for token updates from the SDK."""

                def __init__(self, client: TuyaSharingClient) -> None:
                    self._client = client

                def update_token(self, token_info: dict[str, Any]) -> None:
                    """Handle token refresh events."""
                    _LOGGER.info("Token refreshed by SDK - persisting new tokens")

                    import time

                    raw_expire_time = token_info.get("expire_time", 0)
                    if raw_expire_time < 1000000000:
                        absolute_expire_time = int(time.time()) + raw_expire_time
                        token_info = dict(token_info)
                        token_info["expire_time"] = absolute_expire_time
                        _LOGGER.debug(
                            "Converted relative expire_time %d to absolute timestamp %d",
                            raw_expire_time,
                            absolute_expire_time,
                        )

                    self._client._token_info.update(token_info)
                    if self._client._auth_result:
                        self._client._auth_result.access_token = token_info.get("access_token")
                        self._client._auth_result.refresh_token = token_info.get("refresh_token")
                        self._client._auth_result.expire_time = token_info.get("expire_time", 0)

                    if self._client._token_update_callback:
                        full_token_info = self._client.get_token_info_for_storage()
                        try:
                            asyncio.run_coroutine_threadsafe(
                                self._client._token_update_callback(full_token_info),
                                self._client.hass.loop,
                            )
                            _LOGGER.debug("Token persistence callback scheduled")
                        except Exception as err:
                            _LOGGER.warning("Failed to schedule token persistence: %s", err)

            auth = client_ref._auth_result
            if auth is None:
                raise KKTAuthenticationError(message="SmartLife client is not authenticated")
            token_info = {
                "access_token": auth.access_token,
                "refresh_token": auth.refresh_token,
                "expire_time": auth.expire_time,
                "uid": auth.user_id,
            }
            return Manager(
                SMARTLIFE_CLIENT_ID,
                client_ref._user_code,
                auth.terminal_id,
                auth.endpoint,
                token_info,
                TokenListener(client_ref),
            )

        def _fetch_devices() -> list[Any]:
            """Fetch devices from cloud in executor thread."""
            self._manager.update_device_cache()
            return list(self._manager.device_map.values())

        try:
            if not self._manager:
                self._manager = await self.hass.async_add_executor_job(_init_manager)
            raw_devices = await self.hass.async_add_executor_job(_fetch_devices)
        except Exception as err:
            _LOGGER.error("Failed to fetch devices: %s", err)
            raise KKTConnectionError(
                operation="fetch_devices",
                reason=str(err),
            ) from err

        devices: list[TuyaSharingDevice] = []
        for raw_device in raw_devices:
            device = TuyaSharingDevice.from_customer_device(raw_device)
            devices.append(device)

            # Log device info for debugging
            if device.local_key:
                _LOGGER.debug(
                    "Device '%s' (%s...): local_key available, category=%s, online=%s",
                    device.name,
                    device.device_id[:8],
                    device.category,
                    device.online,
                )
                # Log extended info if available
                if device.uuid or device.create_time:
                    _LOGGER.debug(
                        "  Extended info: uuid=%s, create_time=%s, active_time=%s, update_time=%s, tz=%s",
                        device.uuid,
                        device.create_time,
                        device.active_time,
                        device.update_time,
                        device.time_zone,
                    )
            else:
                _LOGGER.warning(
                    "Device '%s' (%s...): local_key NOT available - may be a hub device or restricted",
                    device.name,
                    device.device_id[:8],
                )

        _LOGGER.info("Retrieved %d devices from SmartLife account", len(devices))
        return devices

    async def async_refresh_device(self, device_id: str) -> TuyaSharingDevice | None:
        """Refresh a single device's data from cloud.

        Useful for updating local_key if it has been rotated.

        Args:
            device_id: The device ID to refresh

        Returns:
            Updated TuyaSharingDevice or None if not found
        """
        devices = await self.async_get_devices()
        for device in devices:
            if device.device_id == device_id:
                return device
        return None

    def get_token_info_for_storage(self) -> dict[str, Any]:
        """Get token info for storing in config entry.

        Returns a dictionary containing all authentication information
        needed to restore the client session later without requiring
        a new QR code scan.

        Returns:
            Dictionary suitable for storing in ConfigEntry.data
        """
        if not self._auth_result or not self._auth_result.success:
            return {}

        return {
            "terminal_id": self._auth_result.terminal_id,
            "endpoint": self._auth_result.endpoint,
            "access_token": self._auth_result.access_token,
            "refresh_token": self._auth_result.refresh_token,
            "expire_time": self._auth_result.expire_time,
            "uid": self._auth_result.user_id,
            "user_code": self._user_code,
            "app_schema": self._app_schema,
            "timestamp": self._auth_result.timestamp,
        }

    @classmethod
    async def async_from_stored_tokens(
        cls,
        hass: HomeAssistant,
        token_info: dict[str, Any],
    ) -> TuyaSharingClient:
        """Create client from stored tokens.

        Use this to restore a client session from previously stored
        token information, avoiding the need for a new QR code scan.

        Args:
            hass: Home Assistant instance
            token_info: Previously stored token info from get_token_info_for_storage()

        Returns:
            Initialized TuyaSharingClient ready to fetch devices

        Raises:
            KKTAuthenticationError: If token_info is missing required fields
        """
        user_code = token_info.get("user_code")
        if not user_code:
            raise KKTAuthenticationError(
                message="Missing user_code in stored token info",
            )

        app_schema = token_info.get("app_schema", SMARTLIFE_SCHEMA)
        client = cls(hass=hass, user_code=user_code, app_schema=app_schema)

        # Restore authentication result
        client._auth_result = TuyaSharingAuthResult(
            success=True,
            user_id=token_info.get("uid"),
            terminal_id=token_info.get("terminal_id"),
            endpoint=token_info.get("endpoint"),
            access_token=token_info.get("access_token"),
            refresh_token=token_info.get("refresh_token"),
            expire_time=token_info.get("expire_time", 0),
            timestamp=token_info.get("timestamp", 0),
        )

        # Store token info
        client._token_info = dict(token_info)

        _LOGGER.debug(
            "Restored TuyaSharingClient from stored tokens (user_code=%s...)",
            user_code[:4] if len(user_code) > 4 else user_code,
        )

        return client

    async def async_restore_tokens(self, token_info: dict[str, Any]) -> None:
        """Restore authentication from stored token info.

        This is an instance method version of async_from_stored_tokens,
        useful when you already have a client instance and want to restore
        its authentication state from stored tokens.

        Args:
            token_info: Previously stored token info from get_token_info_for_storage()

        Raises:
            KKTAuthenticationError: If token_info is missing required fields
        """
        access_token = token_info.get("access_token")
        if not access_token:
            raise KKTAuthenticationError(
                message="Missing access_token in stored token info",
            )

        # Restore authentication result
        self._auth_result = TuyaSharingAuthResult(
            success=True,
            user_id=token_info.get("uid"),
            terminal_id=token_info.get("terminal_id"),
            endpoint=token_info.get("endpoint"),
            access_token=access_token,
            refresh_token=token_info.get("refresh_token"),
            expire_time=token_info.get("expire_time", 0),
            timestamp=token_info.get("timestamp", 0),
        )

        # Store token info
        self._token_info = dict(token_info)

        # Update user_code and app_schema if available in token_info
        if token_info.get("user_code"):
            self._user_code = token_info["user_code"]
        if token_info.get("app_schema"):
            self._app_schema = token_info["app_schema"]

        _LOGGER.debug(
            "Restored authentication from stored tokens (user_id=%s...)",
            self._auth_result.user_id[:8] if self._auth_result.user_id else "unknown",
        )

    async def async_validate_tokens(self) -> bool:
        """Validate that stored tokens are still valid.

        Attempts to fetch devices to verify token validity.

        Returns:
            True if tokens are valid, False otherwise
        """
        if not self._auth_result or not self._auth_result.success:
            return False

        try:
            await self.async_get_devices()
            return True
        except (KKTAuthenticationError, KKTConnectionError) as err:
            _LOGGER.warning("Token validation failed: %s", err)
            return False

    async def async_get_device_status(self, device_id: str) -> list[dict[str, Any]]:
        """Get current status of a device.

        This method provides cloud-fallback functionality for the HybridCoordinator.
        Uses the SDK Manager to fetch device status from Tuya cloud.

        Args:
            device_id: The device ID to get status for

        Returns:
            List of status items with 'code' and 'value' keys

        Raises:
            KKTAuthenticationError: If not authenticated
            KKTConnectionError: If unable to fetch status or the device is offline
        """
        if not self._auth_result or not self._auth_result.success:
            raise KKTAuthenticationError(
                message="Must authenticate first via QR code",
            )

        # Ensure manager is initialized
        if not self._manager:
            await self.async_get_devices()  # This initializes the manager

        def _get_status() -> list[dict[str, Any]]:
            """Get device status in executor thread."""
            # Update device cache to get fresh data
            self._manager.update_device_cache()

            # Find the device in device_map
            device = self._manager.device_map.get(device_id)
            if not device:
                raise KKTConnectionError(
                    operation="get_device_status", reason="device missing in the cloud's device list"
                )
            # An offline device comes back with its last known values or none
            # at all. Passing them on would present it as reachable.
            if getattr(device, "online", None) is False:
                raise KKTConnectionError(operation="get_device_status", reason="device is offline (Tuya cloud)")

            # Extract status from device
            status_list: list[dict[str, Any]] = []
            if hasattr(device, "status") and device.status:
                for code, value in device.status.items():
                    status_list.append({"code": code, "value": value})

            return status_list

        try:
            status = await self.hass.async_add_executor_job(_get_status)
            _LOGGER.debug("Retrieved %d status items for device %s via SmartLife", len(status), device_id[:8])
            return status
        except KKTConnectionError:
            raise
        except Exception as err:
            err_str = str(err)
            # Detect auth/token errors that require re-authentication
            if "sign invalid" in err_str or "token" in err_str.lower() or "-9999999" in err_str:
                if not self._auth_failed_logged:
                    _LOGGER.error(
                        "SmartLife authentication expired for device %s: %s. "
                        "Please re-authenticate via the integration options.",
                        device_id[:8],
                        err,
                    )
                    self._auth_failed_logged = True
                else:
                    _LOGGER.debug(
                        "SmartLife auth still expired for device %s (suppressing repeated error)",
                        device_id[:8],
                    )
                from homeassistant.exceptions import ConfigEntryAuthFailed

                raise ConfigEntryAuthFailed(f"SmartLife token expired: {err}. Re-authentication required.") from err
            # Raised on every poll of an outage; the coordinator logs it once
            _LOGGER.debug("Failed to get device status: %s", err)
            raise KKTConnectionError(
                operation="get_device_status",
                reason=err_str,
            ) from err

    async def async_send_commands(self, device_id: str, commands: list[dict[str, Any]]) -> bool:
        """Send commands to a device via SmartLife cloud.

        This method provides cloud-fallback functionality for the HybridCoordinator.

        Args:
            device_id: The device ID to send commands to
            commands: List of commands, each with 'code' and 'value' keys
                     Example: [{"code": "switch", "value": True}]

        Returns:
            True if command was sent successfully, False otherwise

        Raises:
            KKTAuthenticationError: If not authenticated
        """
        if not self._auth_result or not self._auth_result.success:
            raise KKTAuthenticationError(
                message="Must authenticate first via QR code",
            )

        # Ensure manager is initialized
        if not self._manager:
            await self.async_get_devices()  # This initializes the manager

        def _send_commands() -> tuple[bool, str | None]:
            """Send commands in executor thread.

            Returns (success, error_message). On failure, error_message contains
            the underlying SDK exception so the caller can surface it to users
            instead of a generic "command returned failure" message.
            """
            device = self._manager.device_map.get(device_id)
            if not device:
                msg = f"device {device_id[:8]} not found in manager cache"
                _LOGGER.warning("Device %s not found in manager cache", device_id[:8])
                return False, msg

            methods_tried: list[str] = []
            errors: list[str] = []

            # The tuya_sharing library's device might have a send_commands method
            if hasattr(device, "send_commands"):
                methods_tried.append("device.send_commands")
                try:
                    device.send_commands(commands)
                    return True, None
                except Exception as err:
                    errors.append(f"device.send_commands: {err}")
                    _LOGGER.warning("device.send_commands failed for %s: %s", device_id[:8], err)

            # Alternative: Use manager's device control method if available
            if hasattr(self._manager, "send_commands"):
                methods_tried.append("manager.send_commands")
                try:
                    self._manager.send_commands(device_id, commands)
                    return True, None
                except Exception as err:
                    errors.append(f"manager.send_commands: {err}")
                    _LOGGER.warning("manager.send_commands failed for %s: %s", device_id[:8], err)

            if methods_tried:
                msg = "; ".join(errors) if errors else f"all methods failed (tried: {', '.join(methods_tried)})"
                _LOGGER.warning(
                    "All SmartLife command methods failed for device %s: %s",
                    device_id[:8],
                    msg,
                )
                return False, msg

            msg = "no send_commands method available on SDK device or manager"
            _LOGGER.warning("No command sending method available for device %s", device_id[:8])
            return False, msg

        try:
            success, error_msg = await self.hass.async_add_executor_job(_send_commands)
            if success:
                _LOGGER.info("Commands sent successfully to device %s via SmartLife", device_id[:8])
                return True
            # Raise so the HybridCoordinator's try/except path captures the actual reason
            # instead of a generic "command returned failure" message.
            raise KKTConnectionError(
                operation="smartlife_send_commands",
                device_id=device_id[:8],
                reason=error_msg or "unknown SDK failure",
            )
        except KKTConnectionError:
            raise
        except Exception as err:
            _LOGGER.error("Failed to send commands: %s", err)
            raise

    def get_device_diagnostics(self, device_id: str) -> dict[str, Any]:
        """Return comprehensive SmartLife device data for diagnostics.

        Exposes ``device.function`` (the codes the device actually accepts),
        ``device.status`` (current state, code-keyed), ``device.status_range``
        (types + allowed values), ``device.local_strategy`` (DP→code map), and
        ``device.online`` (connectivity per Tuya cloud).

        Used by ``diagnostics.async_get_config_entry_diagnostics`` to give
        users a one-click dump that exposes Tuya cloud's view of the device.
        Critical for debugging error 2008 ("command not supported") where
        the device's actual code list differs from our hardcoded mapping.
        """
        if not self._manager or not hasattr(self._manager, "device_map"):
            return {"available": False, "reason": "manager not initialized"}
        device = self._manager.device_map.get(device_id)
        if not device:
            return {"available": False, "reason": "device not in manager cache"}

        def _serialize(value: Any) -> Any:
            """Convert SDK objects (DeviceFunction, DeviceStatusRange) to dicts."""
            if hasattr(value, "__dict__"):
                return {k: v for k, v in vars(value).items() if not k.startswith("_")}
            return value

        return {
            "available": True,
            "online": getattr(device, "online", None),
            "product_id": getattr(device, "product_id", None),
            "product_name": getattr(device, "product_name", None),
            "category": getattr(device, "category", None),
            "function": {code: _serialize(fn) for code, fn in getattr(device, "function", {}).items()},
            "status": dict(getattr(device, "status", {})),
            "status_range": {code: _serialize(sr) for code, sr in getattr(device, "status_range", {}).items()},
            "local_strategy": {str(dp): _serialize(s) for dp, s in getattr(device, "local_strategy", {}).items()},
        }

    async def async_refresh_device_cache(self) -> bool:
        """Force-refresh the SDK's device cache (function/status_range/local_strategy).

        Calls ``Manager.update_device_cache()`` in an executor thread (it makes
        blocking HTTP calls). Use this when the cached spec might be stale —
        e.g. after a firmware update that changed codes or before retrying a
        failed command on the assumption the cached spec is wrong.

        Returns True on success, False otherwise.
        """
        if not self._manager:
            return False
        try:
            await self.hass.async_add_executor_job(self._manager.update_device_cache)
            _LOGGER.info("SmartLife device cache refreshed")
            return True
        except Exception as err:
            _LOGGER.warning("Failed to refresh device cache: %s", err)
            return False

    def get_device_codes(self, device_id: str) -> dict[int, str]:
        """Return live ``{dp_id: status_code}`` mapping for a device.

        Tuya Sharing API rejects commands whose ``code`` is not in the device's
        ``function`` definition (error 2008 — "command not supported"). Hardcoded
        codes in ``device_types.py`` may drift from a specific device's actual
        spec (firmware variant, region, vendor customisation). This method
        returns the ground-truth mapping built from ``device.local_strategy``,
        which is what the SDK itself uses.

        Returns an empty dict if the manager is not initialised or the device
        is unknown — caller should fall back to the hardcoded mapping.
        """
        if not self._manager:
            return {}
        device = self._manager.device_map.get(device_id) if hasattr(self._manager, "device_map") else None
        if not device or not getattr(device, "local_strategy", None):
            return {}
        result: dict[int, str] = {}
        for dp_id, entry in device.local_strategy.items():
            code = entry.get("status_code") if isinstance(entry, dict) else getattr(entry, "status_code", None)
            if code:
                result[int(dp_id)] = code
        return result

    async def async_send_dp_commands(self, device_id: str, dps: dict[str, Any]) -> bool:
        """Send DP (Data Point) commands to a device via SmartLife cloud.

        Args:
            device_id: The device ID to send commands to
            dps: Dictionary of DP ID to value, e.g., {"1": True, "2": 50}

        Returns:
            True if command was sent successfully, False otherwise
        """
        # Convert DPs to commands format
        # Note: This requires mapping DP IDs to property codes
        # For now, try sending as-is and let the API figure it out
        commands = [{"code": str(dp_id), "value": value} for dp_id, value in dps.items()]
        return await self.async_send_commands(device_id, commands)

    async def async_get_firmware_info(self, device_id: str) -> list[dict[str, Any]] | None:
        """Get firmware information for a device via SmartLife API.

        This attempts to call the Tuya firmware upgrade-info endpoint
        using the SmartLife authentication. Note: This may not work
        if the SmartLife token lacks permission for this endpoint.

        Args:
            device_id: The device ID to get firmware info for

        Returns:
            List of firmware module info dicts, or None if not available.
            Each dict contains: module_type, current_version, upgrade_status,
            last_upgrade_time, module_desc, control_type
        """
        if not self._auth_result or not self._auth_result.success:
            _LOGGER.warning("Cannot get firmware info: not authenticated")
            return None

        # Ensure manager is initialized
        if not self._manager:
            await self.async_get_devices()

        def _get_firmware() -> dict[str, Any] | None:
            """Get firmware info in executor thread."""
            if not hasattr(self._manager, "customer_api"):
                _LOGGER.warning("Manager has no customer_api attribute")
                return None

            try:
                # Try the standard Tuya firmware endpoint
                response: dict[str, Any] | None = self._manager.customer_api.get(
                    f"/v1.0/iot-03/devices/{device_id}/upgrade-infos", None
                )
                _LOGGER.debug("Firmware API response for %s: %s", device_id[:8], response)
                return response
            except Exception as err:
                _LOGGER.debug("Firmware API call failed for %s: %s", device_id[:8], err)
                return None

        try:
            response = await self.hass.async_add_executor_job(_get_firmware)

            if response is None:
                return None

            # Check if response indicates success
            if isinstance(response, dict):
                if response.get("success") is False:
                    error_code = response.get("code", "unknown")
                    error_msg = response.get("msg", "Unknown error")
                    _LOGGER.info("Firmware API not available for SmartLife token: %s (%s)", error_msg, error_code)
                    return None

                # Extract result
                result = response.get("result")
                if isinstance(result, list):
                    _LOGGER.info("Got firmware info for %s: %d modules", device_id[:8], len(result))
                    return result

            # If response is directly a list
            if isinstance(response, list):
                return response

            _LOGGER.debug("Unexpected firmware response format: %s", type(response))
            return None

        except Exception as err:
            _LOGGER.debug("Failed to get firmware info: %s", err)
            return None

    async def async_get_device_specifications(self, device_id: str) -> dict[str, Any] | None:
        """Get device specifications via SmartLife API.

        Calls the SmartLife specifications endpoint to get device
        functions, status ranges, and potentially version info.

        Args:
            device_id: The device ID to get specifications for

        Returns:
            Dict with specifications, or None if not available
        """
        if not self._auth_result or not self._auth_result.success:
            return None

        if not self._manager:
            await self.async_get_devices()

        def _get_specifications() -> dict[str, Any] | None:
            """Get specifications in executor thread."""
            if not hasattr(self._manager, "customer_api"):
                return None

            try:
                # SmartLife specifications endpoint
                response: dict[str, Any] | None = self._manager.customer_api.get(
                    f"/v1.1/m/life/{device_id}/specifications", None
                )
                _LOGGER.info("SmartLife specifications for %s: %s", device_id[:8], response)
                return response
            except Exception as err:
                _LOGGER.info("SmartLife specifications API failed for %s: %s", device_id[:8], err)
                return None

        try:
            response = await self.hass.async_add_executor_job(_get_specifications)

            if response is None:
                return None

            if isinstance(response, dict):
                if response.get("success") is False:
                    error_msg = response.get("msg", "Unknown")
                    error_code = response.get("code", "?")
                    _LOGGER.info(
                        "SmartLife specifications not available for %s: %s (%s)", device_id[:8], error_msg, error_code
                    )
                    return None
                return response.get("result") or response

            return None

        except Exception as err:
            _LOGGER.info("Failed to get specifications: %s", err)
            return None

    async def async_get_device_status_details(self, device_id: str) -> dict[str, Any] | None:
        """Get device status details via SmartLife API.

        Calls the SmartLife status endpoint to get device strategy
        information and local support details.

        Args:
            device_id: The device ID to get status for

        Returns:
            Dict with status details, or None if not available
        """
        if not self._auth_result or not self._auth_result.success:
            return None

        if not self._manager:
            await self.async_get_devices()

        def _get_status() -> dict[str, Any] | None:
            """Get status in executor thread."""
            if not hasattr(self._manager, "customer_api"):
                return None

            try:
                # SmartLife status endpoint
                response: dict[str, Any] | None = self._manager.customer_api.get(
                    f"/v1.0/m/life/devices/{device_id}/status", None
                )
                _LOGGER.info("SmartLife status details for %s: %s", device_id[:8], response)
                return response
            except Exception as err:
                _LOGGER.info("SmartLife status API failed for %s: %s", device_id[:8], err)
                return None

        try:
            response = await self.hass.async_add_executor_job(_get_status)

            if response is None:
                return None

            if isinstance(response, dict):
                if response.get("success") is False:
                    error_msg = response.get("msg", "Unknown")
                    error_code = response.get("code", "?")
                    _LOGGER.info("SmartLife status not available for %s: %s (%s)", device_id[:8], error_msg, error_code)
                    return None
                return response.get("result") or response

            return None

        except Exception as err:
            _LOGGER.info("Failed to get status details: %s", err)
            return None

    async def async_get_device_info(self, device_id: str) -> dict[str, Any] | None:
        """Get extended device information via SmartLife API.

        Attempts to call additional Tuya API endpoints to get more
        device metadata than what's available in the standard device list.

        Args:
            device_id: The device ID to get info for

        Returns:
            Dict with device info, or None if not available
        """
        if not self._auth_result or not self._auth_result.success:
            return None

        if not self._manager:
            await self.async_get_devices()

        def _get_device_info() -> dict[str, Any] | None:
            """Get device info in executor thread."""
            if not hasattr(self._manager, "customer_api"):
                return None

            try:
                response: dict[str, Any] | None = self._manager.customer_api.get(f"/v1.0/devices/{device_id}", None)
                _LOGGER.debug("Device info API response for %s: %s", device_id[:8], response)
                return response
            except Exception as err:
                _LOGGER.debug("Device info API call failed for %s: %s", device_id[:8], err)
                return None

        try:
            response = await self.hass.async_add_executor_job(_get_device_info)

            if response is None:
                return None

            if isinstance(response, dict):
                if response.get("success") is False:
                    return None
                return response.get("result") or response

            return None

        except Exception as err:
            _LOGGER.debug("Failed to get device info: %s", err)
            return None

    async def async_test_connection(self) -> bool:
        """Test connection and validate tokens.

        Attempts to fetch devices to verify the connection is working.

        Returns:
            True if connection is valid, False otherwise
        """
        return await self.async_validate_tokens()

    async def async_close(self) -> None:
        """Close the client and cleanup resources.

        Should be called when the client is no longer needed to
        properly cleanup the SDK Manager.
        """
        if self._manager:
            try:
                # Manager might have an unload method
                if hasattr(self._manager, "unload"):
                    await self.hass.async_add_executor_job(self._manager.unload)
            except Exception as err:
                _LOGGER.debug("Error during manager cleanup: %s", err)
            finally:
                self._manager = None

        self._login_control = None
        _LOGGER.debug("TuyaSharingClient closed")

    def __repr__(self) -> str:
        """Return string representation."""
        user_code_masked = f"{self._user_code[:4]}..." if len(self._user_code) > 4 else self._user_code
        return (
            f"TuyaSharingClient(user_code={user_code_masked}, "
            f"app_schema={self._app_schema}, "
            f"authenticated={self.is_authenticated})"
        )


class _KKTSharingDeviceListener:
    """Bridge between the tuya_sharing SDK push listener and TuyaSharingClient.

    The SDK calls `update_device(device, updated_status_properties, dp_timestamps)`
    from the MQTT background thread (`SharingMQ` extends `threading.Thread`), so
    callbacks registered with the client must be hopped onto the HA event loop
    before they touch coordinator state.

    The SDK exposes the post-update device.status keyed by status code strings
    (e.g. {"switch_1": True, "fan_speed": "low"}), but the KKT coordinators
    store DPs keyed by DP-id strings. This listener performs the reverse lookup
    via `device.local_strategy[dp_id]["status_code"]` and dispatches a
    DP-id-keyed dict.

    Implements the duck-typed SharingDeviceListener interface (the SDK does not
    require a strict ABC subclass for `Manager.add_device_listener`).
    """

    def __init__(self, client: TuyaSharingClient) -> None:
        """Store a back-reference to the owning client."""
        self._client = client

    def update_device(
        self,
        device: Any,
        updated_status_properties: list[str] | None = None,
        dp_timestamps: dict[str, Any] | None = None,
    ) -> None:
        """Translate a code-keyed device update into a DP-id-keyed dispatch.

        Runs on the SDK MQTT thread. Builds the updated_dps dict and schedules
        `_dispatch_push` on the HA event loop via call_soon_threadsafe.
        """
        if not updated_status_properties:
            return

        # Reverse map: status_code -> dp_id (int). local_strategy is a
        # dict[int, dict[str, Any]] where each entry has a "status_code" key.
        local_strategy = getattr(device, "local_strategy", None) or {}
        code_to_dp: dict[str, int] = {}
        for dp_id, entry in local_strategy.items():
            if not isinstance(entry, dict):
                continue
            code = entry.get("status_code")
            if code is None:
                continue
            code_to_dp[code] = dp_id

        device_status = getattr(device, "status", None) or {}
        updated_dps: dict[str, Any] = {}
        for code in updated_status_properties:
            dp_id = code_to_dp.get(code)
            if dp_id is None:
                # Unknown code (no local_strategy entry); silently skip
                continue
            updated_dps[str(dp_id)] = device_status.get(code)

        if not updated_dps:
            return

        # Bounce to HA loop before touching coordinator-bound callbacks
        self._client.hass.loop.call_soon_threadsafe(
            self._client._dispatch_push,
            device.id,
            updated_dps,
            "report",
        )

    def add_device(self, device: Any) -> None:
        """Handle device-added events from the SDK (no-op for push dispatcher)."""

    def remove_device(self, device_id: str) -> None:
        """Handle device-removed events from the SDK (no-op for push dispatcher)."""
