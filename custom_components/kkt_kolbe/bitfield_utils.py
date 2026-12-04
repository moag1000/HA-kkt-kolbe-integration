"""Bitfield utilities for KKT Kolbe RAW data point handling."""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .pending_writes import async_write_dp
from .pending_writes import effective_dps

_LOGGER = logging.getLogger(__name__)


def is_hex_string(data: str) -> bool:
    """Check if a string is a hex-encoded byte string."""
    # Hex strings have even length and only contain hex characters
    if len(data) % 2 != 0:
        return False
    return bool(re.match(r"^[0-9a-fA-F]+$", data))


def is_base64_string(data: str) -> bool:
    """Check if a string is likely Base64-encoded."""
    # Base64 strings have specific characteristics
    if len(data) < 4:
        return False
    # Base64 uses A-Z, a-z, 0-9, +, /, and = for padding
    if not re.match(r"^[A-Za-z0-9+/]+=*$", data):
        return False
    # Length should be multiple of 4 (with padding)
    return len(data) % 4 == 0


def decode_raw_data_to_bytes(raw_data: str | bytes | bytearray) -> bytes:
    """
    Decode RAW data to bytes, handling multiple formats.

    Tuya devices can send RAW data in different formats:
    1. Hex string: "0000001900" (local protocol)
    2. Base64 string: "AAAAGQA=" (cloud API)
    3. Raw bytes/bytearray (direct)

    Args:
        raw_data: The raw data in any supported format

    Returns:
        Decoded bytes
    """
    # Handle bytes/bytearray directly
    if isinstance(raw_data, (bytes, bytearray)):
        _LOGGER.debug(f"Raw data is bytes/bytearray: {raw_data.hex()}")
        return bytes(raw_data)

    # Handle string data
    if isinstance(raw_data, str):
        if not raw_data:
            return b""

        # Try hex string first (most common for local Tuya protocol)
        if is_hex_string(raw_data):
            try:
                decoded = bytes.fromhex(raw_data)
                _LOGGER.debug(f"Decoded hex string '{raw_data}' to bytes: {decoded.hex()}")
                return decoded
            except ValueError as e:
                _LOGGER.debug(f"Hex decode failed for '{raw_data}': {e}")

        # Try Base64 (common for cloud API)
        if is_base64_string(raw_data):
            try:
                decoded = base64.b64decode(raw_data)
                _LOGGER.debug(f"Decoded Base64 string '{raw_data}' to bytes: {decoded.hex()}")
                return decoded
            except Exception as e:
                _LOGGER.debug(f"Base64 decode failed for '{raw_data}': {e}")

        # Fallback: try Base64 anyway (some strings might not match pattern)
        try:
            decoded = base64.b64decode(raw_data)
            _LOGGER.debug(f"Fallback Base64 decode of '{raw_data}' to bytes: {decoded.hex()}")
            return decoded
        except Exception:
            pass

        _LOGGER.warning(f"Could not decode raw data string '{raw_data}' (len={len(raw_data)})")
        return b""

    _LOGGER.warning(f"Unsupported raw data type: {type(raw_data)}")
    return b""


def decode_base64_to_bytes(base64_data: str) -> bytes:
    """Decode Base64 string to bytes (legacy function, use decode_raw_data_to_bytes instead)."""
    return decode_raw_data_to_bytes(base64_data)


def encode_bytes_to_base64(data: bytes) -> str:
    """Encode bytes to Base64 string."""
    try:
        return base64.b64encode(data).decode("utf-8")
    except Exception as e:
        _LOGGER.error(f"Failed to encode bytes to Base64: {e}")
        return ""


def encode_bytes_to_hex(data: bytes) -> str:
    """Encode bytes to hex string (for local Tuya protocol)."""
    try:
        return data.hex()
    except Exception as e:
        _LOGGER.error(f"Failed to encode bytes to hex: {e}")
        return ""


def extract_zone_value_from_bitfield(raw_data: str | bytes | bytearray, zone: int, bits_per_zone: int = 8) -> int:
    """
    Extract zone-specific value from bitfield data.

    Supports multiple data formats:
    - Hex string: "0000001900" (local Tuya protocol)
    - Base64 string: "AAAAGQA=" (cloud API)
    - Raw bytes/bytearray

    Args:
        raw_data: Encoded bitfield data (hex, Base64, or bytes)
        zone: Zone number (1-5)
        bits_per_zone: Number of bits per zone (default 8)

    Returns:
        Zone-specific value (0-255 for 8-bit zones)
    """
    if not raw_data:
        return 0

    try:
        # Decode to bytes using unified decoder
        data = decode_raw_data_to_bytes(raw_data)
        if not data:
            _LOGGER.debug(f"Zone {zone}: No data after decoding raw_data (type={type(raw_data).__name__})")
            return 0

        # Calculate byte index for zone (zone 1 = index 0)
        byte_index = zone - 1

        # Check if we have enough data
        if byte_index >= len(data):
            _LOGGER.debug(
                f"Zone {zone} byte index {byte_index} exceeds data length {len(data)}, data hex: {data.hex()}"
            )
            return 0

        # Extract byte value for the zone
        value = data[byte_index]
        _LOGGER.debug(f"Zone {zone}: extracted value {value} from byte index {byte_index}, full data hex: {data.hex()}")
        return value

    except Exception as e:
        _LOGGER.error(f"Failed to extract zone {zone} value from bitfield (type={type(raw_data).__name__}): {e}")
        return 0


def extract_zone_bit_from_bitfield(raw_data: str | bytes | bytearray, zone: int) -> bool:
    """
    Extract zone-specific bit from bitfield data (for boolean states).

    Supports multiple data formats:
    - Hex string: "1f" (local Tuya protocol)
    - Base64 string (cloud API)
    - Raw bytes/bytearray

    Args:
        raw_data: Encoded bitfield data (hex, Base64, or bytes)
        zone: Zone number (1-5)

    Returns:
        True if zone bit is set, False otherwise
    """
    if not raw_data:
        return False

    try:
        # Decode to bytes using unified decoder
        data = decode_raw_data_to_bytes(raw_data)
        if not data:
            _LOGGER.debug(f"Zone {zone}: No data after decoding for bit extraction")
            return False

        # For bit-based fields, zones are individual bits
        # Zone 1 = bit 0, Zone 2 = bit 1, etc.
        bit_index = zone - 1
        byte_index = bit_index // 8
        bit_position = bit_index % 8

        # Check if we have enough data
        if byte_index >= len(data):
            _LOGGER.debug(
                f"Zone {zone} byte index {byte_index} exceeds data length {len(data)}, data hex: {data.hex()}"
            )
            return False

        # Extract bit value
        byte_value = data[byte_index]
        bit_value = bool(byte_value & (1 << bit_position))
        _LOGGER.debug(
            f"Zone {zone}: extracted bit {bit_value} from byte 0x{byte_value:02x} bit position {bit_position}"
        )
        return bit_value

    except Exception as e:
        _LOGGER.error(f"Failed to extract zone {zone} bit from bitfield (type={type(raw_data).__name__}): {e}")
        return False


def update_zone_value_in_bitfield(
    raw_data: str | bytes | bytearray, zone: int, new_value: int, bits_per_zone: int = 8, output_format: str = "base64"
) -> str:
    """
    Update zone-specific value in bitfield data.

    Args:
        raw_data: Encoded bitfield data (hex, Base64, or bytes)
        zone: Zone number (1-5)
        new_value: New value for the zone (0-255 for 8-bit zones)
        bits_per_zone: Number of bits per zone (default 8)
        output_format: "base64" or "hex" (default: "base64" for cloud compatibility)

    Returns:
        Updated encoded bitfield data in the specified format
    """
    try:
        # Detect input format for output format matching
        detected_format = output_format
        if isinstance(raw_data, str) and raw_data:
            if is_hex_string(raw_data):
                detected_format = "hex"
            elif is_base64_string(raw_data):
                detected_format = "base64"

        # Decode existing data or create new
        if raw_data:
            data = bytearray(decode_raw_data_to_bytes(raw_data))
        else:
            data = bytearray(5)  # 5 zones = 5 bytes for 8-bit zones

        # Ensure we have enough bytes for the zone
        byte_index = zone - 1
        while len(data) <= byte_index:
            data.append(0)

        # Update the zone value
        data[byte_index] = new_value & 0xFF  # Ensure 8-bit value

        # Encode back in the detected or specified format
        if detected_format == "hex":
            result = encode_bytes_to_hex(bytes(data))
        else:
            result = encode_bytes_to_base64(bytes(data))

        _LOGGER.debug(f"Zone {zone}: updated value to {new_value}, new bitfield ({detected_format}): {result}")
        return result

    except Exception as e:
        _LOGGER.error(f"Failed to update zone {zone} value {new_value} in bitfield: {e}")
        return str(raw_data) if raw_data else ""


def update_zone_bit_in_bitfield(
    raw_data: str | bytes | bytearray, zone: int, new_value: bool, output_format: str = "base64"
) -> str:
    """
    Update zone-specific bit in bitfield data.

    Args:
        raw_data: Encoded bitfield data (hex, Base64, or bytes)
        zone: Zone number (1-5)
        new_value: New bit value for the zone
        output_format: "base64" or "hex" (default: "base64" for cloud compatibility)

    Returns:
        Updated encoded bitfield data in the specified format
    """
    try:
        # Detect input format for output format matching
        detected_format = output_format
        if isinstance(raw_data, str) and raw_data:
            if is_hex_string(raw_data):
                detected_format = "hex"
            elif is_base64_string(raw_data):
                detected_format = "base64"

        # Decode existing data or create new
        if raw_data:
            data = bytearray(decode_raw_data_to_bytes(raw_data))
        else:
            data = bytearray(1)  # At least 1 byte for 5 bits

        # Calculate bit position
        bit_index = zone - 1
        byte_index = bit_index // 8
        bit_position = bit_index % 8

        # Ensure we have enough bytes
        while len(data) <= byte_index:
            data.append(0)

        # Update the bit
        if new_value:
            data[byte_index] |= 1 << bit_position  # Set bit
        else:
            data[byte_index] &= ~(1 << bit_position)  # Clear bit

        # Encode back in the detected or specified format
        if detected_format == "hex":
            result = encode_bytes_to_hex(bytes(data))
        else:
            result = encode_bytes_to_base64(bytes(data))

        _LOGGER.debug(f"Zone {zone}: updated bit to {new_value}, new bitfield ({detected_format}): {result}")
        return result

    except Exception as e:
        _LOGGER.error(f"Failed to update zone {zone} bit {new_value} in bitfield: {e}")
        return str(raw_data) if raw_data else ""


# Bitfield configuration for IND7705HC data points
BITFIELD_CONFIG: dict[int, dict[str, Any]] = {
    # Value-based bitfields (8 bits per zone)
    162: {  # oem_hob_level_num - Zone power levels
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 -> hob1, bit8-15 -> hob2, bit16-23 -> hob3, bit24-31 -> hob4, bit32-39 -> hob5",
    },
    167: {  # oem_hob_timer_num - Zone timers
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 -> hob1, bit8-15 -> hob2, bit16-23 -> hob3, bit24-31 -> hob4, bit32-39 -> hob5",
    },
    168: {  # oem_hob_set_core_sensor - Zone core sensor settings
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 -> hob1, bit8-15 -> hob2, bit16-23 -> hob3, bit24-31 -> hob4, bit32-39 -> hob5",
    },
    169: {  # oem_hob_disp_coresensor - Zone core sensor display
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 -> hob1, bit8-15 -> hob2, bit16-23 -> hob3, bit24-31 -> hob4, bit32-39 -> hob5",
    },
    # Bit-based bitfields (1 bit per zone)
    161: {  # oem_hob_selected_switch - Zone selection
        "type": "bit",
        "description": "bit0->hob1 bit1->hob2 bit2->hob3 bit3->hob4 bit4->hob5",
    },
    163: {  # oem_hob_boost_switch - Zone boost status
        "type": "bit",
        "description": "bit0->hob1 bit1->hob2 bit2->hob3 bit3->hob4 bit4->hob5",
    },
    164: {  # oem_hob_warm_switch - Zone keep warm status
        "type": "bit",
        "description": "bit0->hob1 bit1->hob2 bit2->hob3 bit3->hob4 bit4->hob5",
    },
    165: {  # oem_hob_flex_switch - Flex zone status
        "type": "bit",
        "description": "bit0->left bit1->right",
    },
    166: {  # oem_hob_bbq_switch - BBQ mode status
        "type": "bit",
        "description": "bit0->left bit1->right",
    },
    # Special bitfields for errors (boolean states)
    105: {  # oem_hob_error_num - Zone errors
        "type": "bit",
        "description": "bit0->hob1 bit1->hob2 bit2->hob3 bit3->hob4 bit4->hob5",
    },
    106: {  # oem_device_chef_level - Chef function levels
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 -> hob1, bit8-15 -> hob2, bit16-23 -> hob3, bit24-31 -> hob4, bit32-39 -> hob5",
    },
    107: {  # oem_hob_bbq_timer - BBQ timer
        "type": "value",
        "bits_per_zone": 8,
        "description": "bit0-7 left_bbq, bit8-15 right_bbq",
    },
}


def _as_raw(raw_data: Any) -> str | bytes | bytearray:
    """Keep bytes as bytes; str() on bytes would yield "b'...'" garbage."""
    if isinstance(raw_data, (bytes, bytearray, str)):
        return raw_data
    return str(raw_data)


def get_zone_value_from_coordinator(coordinator: Any, dp_id: int, zone: int) -> int | bool | None:
    """
    Get zone-specific value from coordinator data.

    Args:
        coordinator: KKT Kolbe coordinator instance
        dp_id: Data point ID
        zone: Zone number (1-5)

    Returns:
        Zone-specific value, or None while the DP has not been reported yet
        (entities then show "unknown" instead of a made-up 0 / off).
    """
    try:
        # Early return if coordinator has no data yet
        if not coordinator.data:
            _LOGGER.debug("Coordinator data is None/empty, skipping zone value extraction")
            return None

        _LOGGER.debug(f"Coordinator data keys: {list(coordinator.data.keys())}")

        # Reported DPs with unconfirmed writes overlaid, so every zone entity
        # shows a just-written zone value at once (see pending_writes.py)
        dps_data = effective_dps(coordinator)

        # Try both string and integer keys (fix falsy value bug)
        raw_data = dps_data.get(str(dp_id))
        if raw_data is None:
            raw_data = dps_data.get(dp_id)
        if raw_data is None:
            _LOGGER.debug(f"DP {dp_id} not reported by the device yet (tried both str and int keys).")
            return None

        _LOGGER.debug(f"DP {dp_id} raw data: {raw_data} (type: {type(raw_data)})")

        # Get bitfield configuration
        config = BITFIELD_CONFIG.get(dp_id)
        if not config:
            _LOGGER.warning(f"No bitfield configuration for DP {dp_id}")
            return 0 if isinstance(raw_data, (int, float)) else False

        # Extract zone value based on type
        if config["type"] == "value":
            return extract_zone_value_from_bitfield(_as_raw(raw_data), zone, config.get("bits_per_zone", 8))
        elif config["type"] == "bit":
            return extract_zone_bit_from_bitfield(_as_raw(raw_data), zone)
        else:
            return 0

    except Exception as e:
        _LOGGER.error(f"Failed to get zone {zone} value for DP {dp_id}: {e}")
        return None


def build_zone_bitfield(current_data: Any, dp_id: int, zone: int, value: int | bool) -> Any:
    """Return ``current_data`` (a zone bitfield DP) with one zone changed.

    The other zones keep their values, so the current bitfield must be known:
    building on a DP the device has not reported yet would write 0 / off for
    every other zone. Raises HomeAssistantError (translated) in that case or
    when the bitfield cannot be decoded, and ValueError for a DP without
    bitfield configuration, a zone out of range or a value above one byte.
    """
    config = BITFIELD_CONFIG.get(dp_id)
    if not config:
        raise ValueError(f"No bitfield configuration for DP {dp_id}")
    if not 1 <= zone <= 8:
        raise ValueError(f"Zone {zone} out of range for DP {dp_id}")
    if config["type"] == "value" and not 0 <= int(value) <= 0xFF:
        # The byte would silently wrap (e.g. 300 -> 44)
        raise ValueError(f"Value {value} for zone {zone} of DP {dp_id} does not fit in one byte")
    raw = _as_raw(current_data) if current_data is not None else ""
    if not raw or not decode_raw_data_to_bytes(raw):
        # Unknown or undecodable: building on it would write 0 / off for
        # every other zone
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="zone_state_unknown",
            translation_placeholders={"data_point": str(dp_id)},
        )
    if config["type"] == "value":
        return update_zone_value_in_bitfield(raw, zone, int(value), config.get("bits_per_zone", 8))
    if config["type"] == "bit":
        return update_zone_bit_in_bitfield(raw, zone, bool(value))
    raise ValueError(f"Unsupported bitfield type for DP {dp_id}: {config['type']}")


async def set_zone_value_in_coordinator(coordinator: Any, dp_id: int, zone: int, value: int | bool) -> None:
    """Write one zone's value to a zone bitfield DP.

    The bitfield is built from the effective DP value (reported value with
    pending writes overlaid), so writes for two zones in quick succession do
    not undo each other. The write is recorded as pending until the device
    confirms it; on failure it is rolled back and the error propagates.
    """
    dps_data = effective_dps(coordinator)
    current_data = dps_data.get(str(dp_id))
    if current_data is None:
        current_data = dps_data.get(dp_id)
    new_data = build_zone_bitfield(current_data, dp_id, zone, value)

    try:
        await async_write_dp(coordinator, dp_id, new_data)
    except Exception as e:
        _LOGGER.error(f"Failed to set zone {zone} value {value} for DP {dp_id}: {e}")
        raise
    _LOGGER.info(f"Set zone {zone} DP {dp_id} to {value}, new bitfield: {new_data}")
