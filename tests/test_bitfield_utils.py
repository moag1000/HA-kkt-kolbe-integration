"""Tests for the cooktop zone bitfields (bitfield_utils.py).

Several cooktop data points hold one value per zone in a single RAW DP, e.g.
DP 162 = power level of all five zones, one byte each. Writing one zone means
rebuilding the whole DP, so a decoding mistake changes the other zones.
"""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.kkt_kolbe.bitfield_utils import BITFIELD_CONFIG
from custom_components.kkt_kolbe.bitfield_utils import build_zone_bitfield
from custom_components.kkt_kolbe.bitfield_utils import decode_raw_data_to_bytes
from custom_components.kkt_kolbe.bitfield_utils import extract_zone_bit_from_bitfield
from custom_components.kkt_kolbe.bitfield_utils import extract_zone_value_from_bitfield
from custom_components.kkt_kolbe.bitfield_utils import get_zone_value_from_coordinator
from custom_components.kkt_kolbe.bitfield_utils import is_base64_string
from custom_components.kkt_kolbe.bitfield_utils import is_hex_string
from custom_components.kkt_kolbe.bitfield_utils import set_zone_value_in_coordinator
from custom_components.kkt_kolbe.bitfield_utils import update_zone_bit_in_bitfield
from custom_components.kkt_kolbe.bitfield_utils import update_zone_value_in_bitfield

# Zone levels 9, 0, 14, 0, 25 as the cloud and the device report them
LEVELS = bytes([9, 0, 14, 0, 25])
LEVELS_B64 = "CQAOABk="
LEVELS_HEX = "09000e0019"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _levels(encoded: Any) -> list[int]:
    return list(decode_raw_data_to_bytes(encoded))


# ---------------------------------------------------------------------------
# Format detection and decoding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (LEVELS_B64, LEVELS),
        (LEVELS_HEX, LEVELS),
        (LEVELS, LEVELS),
        (bytearray(LEVELS), LEVELS),
        ("BA==", bytes([4])),
        ("", b""),
        ("not base64 at all!", b""),
    ],
)
def test_decode_raw_data_to_bytes(raw: Any, expected: bytes) -> None:
    """Base64 (cloud and local), hex and raw bytes decode to the same bytes."""
    assert decode_raw_data_to_bytes(raw) == expected


def test_decode_rejects_other_types() -> None:
    """A non-string, non-bytes value decodes to nothing instead of raising."""
    assert decode_raw_data_to_bytes(162) == b""  # type: ignore[arg-type]


def test_format_detection() -> None:
    """Five zones in Base64 always end in padding, so they are never read as hex."""
    assert is_hex_string(LEVELS_HEX)
    assert not is_hex_string("abc")  # odd length
    assert not is_hex_string(LEVELS_B64)
    assert is_base64_string(LEVELS_B64)
    assert not is_base64_string("abc")
    assert not is_base64_string("ab$=")
    for levels in ([0] * 5, [9] * 5, [0, 0, 0, 0, 0xAA], list(range(5))):
        assert not is_hex_string(_b64(bytes(levels)))


# ---------------------------------------------------------------------------
# Reading zones
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [LEVELS_B64, LEVELS_HEX, LEVELS])
def test_extract_every_zone_value(raw: Any) -> None:
    """Zone 1 is the first byte, zone 5 the last, in every format."""
    assert [extract_zone_value_from_bitfield(raw, zone) for zone in range(1, 6)] == list(LEVELS)


def test_extract_zone_value_beyond_data_is_zero() -> None:
    """A shorter bitfield (fewer zones) reads as 0 for the missing zones."""
    assert extract_zone_value_from_bitfield(_b64(bytes([5, 6])), 3) == 0
    assert extract_zone_value_from_bitfield("", 1) == 0
    assert extract_zone_value_from_bitfield("not base64 at all!", 1) == 0


def test_extract_zone_bits() -> None:
    """Zone n is bit n-1 of the first byte (0b10100 = zones 3 and 5)."""
    raw = _b64(bytes([0b10100]))
    assert [extract_zone_bit_from_bitfield(raw, zone) for zone in range(1, 6)] == [False, False, True, False, True]
    assert extract_zone_bit_from_bitfield("", 1) is False
    assert extract_zone_bit_from_bitfield(_b64(bytes([0xFF])), 9) is False  # second byte missing


# ---------------------------------------------------------------------------
# Writing one zone keeps the others
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("zone", range(1, 6))
@pytest.mark.parametrize("new_level", [0, 1, 9, 25, 255])
def test_update_zone_value_keeps_other_zones(zone: int, new_level: int) -> None:
    """Changing one zone changes exactly that byte."""
    result = update_zone_value_in_bitfield(LEVELS_B64, zone, new_level)
    expected = list(LEVELS)
    expected[zone - 1] = new_level
    assert _levels(result) == expected


def test_update_zone_value_keeps_the_format() -> None:
    """A hex DP is written back as hex and a Base64 DP as Base64."""
    assert update_zone_value_in_bitfield(LEVELS_HEX, 2, 7) == "09070e0019"
    assert update_zone_value_in_bitfield(LEVELS_B64, 2, 7) == _b64(bytes([9, 7, 14, 0, 25]))
    # Raw bytes go out as Base64, which the cloud and local protocol accept
    assert update_zone_value_in_bitfield(LEVELS, 2, 7) == _b64(bytes([9, 7, 14, 0, 25]))


def test_update_zone_value_extends_short_data() -> None:
    """Writing a zone past the end pads the missing zones with 0."""
    assert _levels(update_zone_value_in_bitfield(_b64(bytes([1, 2])), 4, 9)) == [1, 2, 0, 9]
    assert _levels(update_zone_value_in_bitfield("", 3, 9)) == [0, 0, 9, 0, 0]


@pytest.mark.parametrize("zone", range(1, 6))
def test_update_zone_bit_keeps_other_zones(zone: int) -> None:
    """Setting and clearing one zone bit leaves the other bits alone."""
    start = bytes([0b01010])
    on = update_zone_bit_in_bitfield(_b64(start), zone, True)
    assert decode_raw_data_to_bytes(on)[0] == start[0] | (1 << (zone - 1))
    off = update_zone_bit_in_bitfield(on, zone, False)
    assert decode_raw_data_to_bytes(off)[0] == start[0] & ~(1 << (zone - 1))


def test_update_zone_bit_hex_and_empty() -> None:
    """Hex bit fields stay hex; an empty one starts from all zones off."""
    assert update_zone_bit_in_bitfield("01", 3, True) == "05"
    assert update_zone_bit_in_bitfield("", 2, True) == _b64(bytes([0b10]))


def test_round_trip_of_all_zones() -> None:
    """Writing every zone in turn ends with exactly the written levels."""
    raw: str = _b64(bytes(5))
    wanted = [3, 7, 0, 9, 1]
    for zone, level in enumerate(wanted, start=1):
        raw = build_zone_bitfield(raw, 162, zone, level)
    assert _levels(raw) == wanted


# ---------------------------------------------------------------------------
# build_zone_bitfield: refuse instead of guessing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("current", [None, "", b"", "not base64 at all!"])
def test_build_refuses_unknown_or_undecodable_state(current: Any) -> None:
    """Without the current zones a write would reset all other zones to 0."""
    with pytest.raises(HomeAssistantError) as err:
        build_zone_bitfield(current, 162, 1, 5)
    assert err.value.translation_key == "zone_state_unknown"
    assert err.value.translation_placeholders == {"data_point": "162"}


@pytest.mark.parametrize("value", [-1, 256, 300])
def test_build_refuses_values_above_one_byte(value: int) -> None:
    """300 would wrap to 44 instead of failing."""
    with pytest.raises(ValueError, match="one byte"):
        build_zone_bitfield(LEVELS_B64, 162, 1, value)


@pytest.mark.parametrize("zone", [0, -1, 9])
def test_build_refuses_zones_out_of_range(zone: int) -> None:
    """Zone 0 would write the last byte (index -1)."""
    with pytest.raises(ValueError, match="out of range"):
        build_zone_bitfield(LEVELS_B64, 162, zone, 1)


def test_build_refuses_dp_without_bitfield() -> None:
    """Only configured bitfield DPs can be built."""
    with pytest.raises(ValueError, match="No bitfield configuration"):
        build_zone_bitfield(LEVELS_B64, 1, 1, 1)


def test_build_bit_dp_accepts_bools() -> None:
    """Bit DPs (boost, keep warm, selection) take True/False."""
    result = build_zone_bitfield("BA==", 163, 1, True)  # zone 3 boosted, boost zone 1 too
    assert decode_raw_data_to_bytes(result) == bytes([0b101])


def test_every_configured_dp_has_a_known_type() -> None:
    """build_zone_bitfield and the readers handle exactly these two types."""
    assert {config["type"] for config in BITFIELD_CONFIG.values()} == {"value", "bit"}


# ---------------------------------------------------------------------------
# Coordinator integration
# ---------------------------------------------------------------------------


def _coordinator(dps: dict[Any, Any]) -> MagicMock:
    coordinator = MagicMock()
    coordinator.data = dps
    return coordinator


def test_get_zone_value_reads_int_and_str_keys() -> None:
    """Coordinators store DPs under str keys (local) or int keys (cloud)."""
    with patch("custom_components.kkt_kolbe.bitfield_utils.effective_dps", side_effect=lambda c: c.data):
        assert get_zone_value_from_coordinator(_coordinator({"162": LEVELS_B64}), 162, 3) == 14
        assert get_zone_value_from_coordinator(_coordinator({162: LEVELS_B64}), 162, 5) == 25
        assert get_zone_value_from_coordinator(_coordinator({"163": "BA=="}), 163, 3) is True
        assert get_zone_value_from_coordinator(_coordinator({}), 162, 1) is None
        assert get_zone_value_from_coordinator(_coordinator({"1": True}), 162, 1) is None


async def test_set_zone_value_writes_whole_bitfield() -> None:
    """The write sends the full DP with only the chosen zone changed."""
    coordinator = _coordinator({"162": LEVELS_B64})
    with (
        patch("custom_components.kkt_kolbe.bitfield_utils.effective_dps", side_effect=lambda c: c.data),
        patch("custom_components.kkt_kolbe.bitfield_utils.async_write_dp", new_callable=AsyncMock) as write,
    ):
        await set_zone_value_in_coordinator(coordinator, 162, 2, 6)
    write.assert_awaited_once()
    _, dp_id, value = write.await_args.args
    assert dp_id == 162
    assert _levels(value) == [9, 6, 14, 0, 25]


async def test_set_zone_value_refuses_unknown_state() -> None:
    """Nothing is written while DP 162 has not been reported."""
    coordinator = _coordinator({"1": True})
    with (
        patch("custom_components.kkt_kolbe.bitfield_utils.effective_dps", side_effect=lambda c: c.data),
        patch("custom_components.kkt_kolbe.bitfield_utils.async_write_dp", new_callable=AsyncMock) as write,
        pytest.raises(HomeAssistantError),
    ):
        await set_zone_value_in_coordinator(coordinator, 162, 1, 5)
    write.assert_not_awaited()


async def test_set_zone_value_propagates_write_errors() -> None:
    """A failed write is not reported as success."""
    coordinator = _coordinator({"162": LEVELS_B64})
    with (
        patch("custom_components.kkt_kolbe.bitfield_utils.effective_dps", side_effect=lambda c: c.data),
        patch(
            "custom_components.kkt_kolbe.bitfield_utils.async_write_dp",
            new_callable=AsyncMock,
            side_effect=HomeAssistantError("offline"),
        ),
        pytest.raises(HomeAssistantError, match="offline"),
    ):
        await set_zone_value_in_coordinator(coordinator, 162, 1, 5)


def test_unexpected_errors_are_not_swallowed() -> None:
    """Only decode errors are expected; a programming error must surface."""
    with (
        patch("custom_components.kkt_kolbe.bitfield_utils.decode_raw_data_to_bytes", side_effect=RuntimeError("bug")),
        pytest.raises(RuntimeError),
    ):
        extract_zone_value_from_bitfield("AAAAGQA=", 1)


def test_garbage_string_decodes_to_nothing() -> None:
    assert decode_raw_data_to_bytes("!!not base64 or hex!!") == b""
    assert extract_zone_value_from_bitfield("!!not base64 or hex!!", 1) == 0
