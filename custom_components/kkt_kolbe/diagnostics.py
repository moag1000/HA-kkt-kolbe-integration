"""Diagnostics support for KKT Kolbe integration."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .const import VERSION
from .coordinator import KKTKolbeUpdateCoordinator
from .device_context import DeviceContext
from .device_context import device_contexts
from .device_context import is_account_entry
from .hybrid_coordinator import KKTKolbeHybridCoordinator

if TYPE_CHECKING:
    from .data import KKTKolbeConfigEntry

# Keep in sync with hacs.json ("homeassistant")
HA_MINIMUM_VERSION = "2026.9.0"


# Keys whose values never belong in a diagnostics file, wherever they show up
# (config entry data, device_info, the SmartLife device dump).
TO_REDACT = {
    "local_key",
    "localKey",
    "api_client_secret",
    "client_secret",
    "access_token",
    "refresh_token",
    "token_info",
    "smartlife_token_info",
    "terminal_id",
    "uid",
    "ip",
    "ip_address",
    "lat",
    "lon",
}

# Longer strings (raw payloads) are cut so a file stays readable
MAX_STRING_LENGTH = 512


def _dps_value(value: Any) -> Any:
    """A data point value as it goes into the file.

    Data point values (power, fan level, light, timer, zone bitfields) carry
    nothing personal, and the actual values are what tells why an entity
    shows the wrong state, so they are kept. Bytes become hex.
    """
    if isinstance(value, (bytes, bytearray)):
        value = value.hex()
    if isinstance(value, str) and len(value) > MAX_STRING_LENGTH:
        return value[:MAX_STRING_LENGTH] + "..."
    return value


def _get_dps_diagnostics(data: dict[str, Any] | None) -> dict[str, Any]:
    """Get diagnostics for DPS data with sanitized values."""
    if not data:
        return {"available": False, "count": 0, "data_points": {}}

    # Get the DPS dictionary - coordinator may return data with DPs under 'dps' key
    dps_data = data.get("dps", data)

    return {
        "available": True,
        "count": len(dps_data),
        "source": data.get("source", "unknown"),
        "timestamp": data.get("timestamp"),
        "data_points": {
            str(dp): {"type": type(value).__name__, "value": _dps_value(value)}
            for dp, value in dps_data.items()
            if dp not in ("source", "timestamp", "available")
        },
    }


def _iso(value: Any) -> Any:
    """Return ISO format for datetimes, the value unchanged otherwise."""
    return value.isoformat() if isinstance(value, datetime) else value


def _integration_diagnostics(entry: KKTKolbeConfigEntry) -> dict[str, Any]:
    return {
        "version": VERSION,
        "domain": entry.domain,
        "ha_minimum_version": HA_MINIMUM_VERSION,
    }


def _entry_diagnostics(entry: KKTKolbeConfigEntry) -> dict[str, Any]:
    return {
        "title": entry.title,
        "version": entry.version,
        "unique_id": entry.unique_id,
        "domain": entry.domain,
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: KKTKolbeConfigEntry) -> dict[str, Any]:
    """Return diagnostics for a config entry (every device of a SmartLife account)."""
    if not is_account_entry(entry):
        return _device_diagnostics(DeviceContext(entry))
    return {
        "integration": _integration_diagnostics(entry),
        "entry": {**_entry_diagnostics(entry), "account": True},
        "devices": [_device_diagnostics(device) for device in device_contexts(entry)],
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: KKTKolbeConfigEntry, device_entry: dr.DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for one device (download button on the device page)."""
    tuya_ids = {identifier for domain, identifier in device_entry.identifiers if domain == DOMAIN}
    for device in device_contexts(entry):
        if device.device_id in tuya_ids:
            return _device_diagnostics(device)
    return await async_get_config_entry_diagnostics(hass, entry)


def _device_diagnostics(entry: DeviceContext) -> dict[str, Any]:
    """Return diagnostics for one configured device."""
    if not entry.loaded:
        return {
            "integration": _integration_diagnostics(entry.config_entry),
            "entry": {**_entry_diagnostics(entry.config_entry), "device_title": entry.title},
            "loaded": False,
        }
    runtime_data = entry.runtime_data

    # Get coordinator data from runtime_data
    coordinator = runtime_data.coordinator
    device = runtime_data.device
    api_client = runtime_data.api_client

    # Build diagnostics data
    diagnostics_data: dict[str, Any] = {
        "integration": _integration_diagnostics(entry.config_entry),
        "entry": {**_entry_diagnostics(entry.config_entry), "device_title": entry.title},
        "config": {
            "integration_mode": runtime_data.integration_mode,
            "product_name": runtime_data.product_name,
            "device_type": runtime_data.device_type,
            "product_id": entry.data.get("product_id"),
            "category": entry.data.get("category") or entry.data.get("tuya_category"),
            "api_enabled": entry.data.get("api_enabled", False),
            # Redact sensitive information
            "device_id": (entry.data.get("device_id", "")[:8] + "...") if entry.data.get("device_id") else "not_set",
            "has_ip_address": bool(entry.data.get("ip_address")),
            "has_local_key": bool(entry.data.get("local_key")),
            "has_api_credentials": bool(entry.data.get("api_client_id")),
        },
        "coordinator": {},
        "device": {},
        "api": {},
        "dps": {},
        "error_history": [],
    }

    # Add coordinator diagnostics
    if coordinator:
        diagnostics_data["coordinator"] = {
            "last_update_success": coordinator.last_update_success,
            "last_update_success_time": coordinator.last_update_success_time.isoformat()
            if coordinator.last_update_success_time
            else None,
            "update_interval": str(coordinator.update_interval),
            "data_available": bool(coordinator.data),
            "data_point_count": len(coordinator.data) if coordinator.data else 0,
        }

        # Both coordinators (local and hybrid) expose the same connection interface
        conn_info = coordinator.connection_info
        diagnostics_data["coordinator"]["connection_state"] = conn_info.get("state", "unknown")
        diagnostics_data["coordinator"]["consecutive_failures"] = conn_info.get("consecutive_failures", 0)
        diagnostics_data["coordinator"]["last_successful_update"] = _iso(conn_info.get("last_update"))

        # Add circuit breaker info if using ReconnectCoordinator
        if "circuit_breaker_retries" in conn_info:
            diagnostics_data["coordinator"]["circuit_breaker"] = {
                "retries": conn_info.get("circuit_breaker_retries", 0),
                "next_retry": (_iso(conn_info.get("circuit_breaker_next_retry"))),
                "adaptive_interval_active": conn_info.get("adaptive_interval_active", False),
            }

        diagnostics_data["coordinator"]["device_state"] = coordinator.device_state.value
        diagnostics_data["coordinator"]["is_device_available"] = coordinator.is_device_available

        # Add available data points (values redacted for privacy)
        if coordinator.data:
            diagnostics_data["coordinator"]["available_data_points"] = list(coordinator.data.keys())

        # Add detailed DPS diagnostics with sanitized values
        diagnostics_data["dps"] = _get_dps_diagnostics(coordinator.data)

        diagnostics_data["dps"]["cache_count"] = len(coordinator._dps_cache)
        diagnostics_data["dps"]["cached_dps"] = list(coordinator._dps_cache.keys())

        # Only the local coordinator keeps an error history
        if isinstance(coordinator, KKTKolbeUpdateCoordinator):
            diagnostics_data["error_history"] = [
                {
                    "timestamp": _iso(err.get("timestamp")),
                    "error_type": err.get("error_type", "unknown"),
                    "message": err.get("message", "")[:100],  # Truncate for privacy
                    "recoverable": err.get("recoverable", True),
                }
                for err in coordinator._error_history[-10:]  # Last 10 errors
            ]

    # Add device diagnostics
    if device:
        diagnostics_data["device"] = {
            "connected": device.is_connected,
            "protocol_version": device.version,
            "device_id_prefix": device.device_id[:8] + "...",
            "has_ip_address": bool(device.ip_address),
        }

        stats = device.connection_stats
        diagnostics_data["device"]["connection_statistics"] = {
            "total_connects": stats.get("total_connects", 0),
            "total_disconnects": stats.get("total_disconnects", 0),
            "total_reconnects": stats.get("total_reconnects", 0),
            "total_timeouts": stats.get("total_timeouts", 0),
            "total_errors": stats.get("total_errors", 0),
            "last_connect_time": stats.get("last_connect_time"),
            "last_disconnect_time": stats.get("last_disconnect_time"),
            "protocol_version_detected": stats.get("protocol_version_detected"),
        }

    # Add API client diagnostics
    if api_client:
        diagnostics_data["api"] = {
            "enabled": True,
            "endpoint": entry.data.get("api_endpoint", "unknown"),
            "has_client_id": bool(entry.data.get("api_client_id")),
            "has_client_secret": bool(entry.data.get("api_client_secret")),
        }
    else:
        diagnostics_data["api"] = {
            "enabled": False,
        }

    # Add device info from runtime_data
    diagnostics_data["device_info"] = async_redact_data(runtime_data.device_info, TO_REDACT)

    # Add SmartLife device dump if available — exposes the cloud's view of the
    # device (function codes, status_range, local_strategy). Critical for
    # diagnosing error 2008 ("command not supported") where the device's
    # actual code list differs from our hardcoded mappings. Mirrors what
    # HA-Core's official Tuya integration includes in its diagnostics.
    smartlife_client = coordinator.smartlife_client if isinstance(coordinator, KKTKolbeHybridCoordinator) else None
    if smartlife_client:
        device_id = entry.data.get("device_id", "")
        if device_id:
            diagnostics_data["smartlife_device"] = async_redact_data(
                smartlife_client.get_device_diagnostics(device_id), TO_REDACT
            )

    return diagnostics_data
