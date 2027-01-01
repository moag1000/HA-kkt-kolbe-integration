"""Test KKTKolbeTuyaDevice protocol detection."""

from __future__ import annotations

import pytest

from custom_components.kkt_kolbe.tuya_device import KKTKolbeTuyaDevice


@pytest.mark.asyncio
async def test_auto_detect_protocol_includes_3_5():
    """Auto-detection must try Tuya protocol 3.5.

    Regression: Issue #8, dernick79 reported Error 914 on all detected
    versions. tinytuya scan of his Ploom hood revealed it speaks 3.5,
    but our auto-detection loop only tested [3.3, 3.4, 3.1, 3.2].
    Devices on 3.5 firmware (newer Tuya devices since ~2024) cannot
    connect locally without 3.5 in the test list.
    """
    import inspect

    source = inspect.getsource(KKTKolbeTuyaDevice._perform_connection)
    # The version test list must include 3.5 alongside the older versions.
    assert "3.5" in source, (
        "Protocol 3.5 missing from auto-detect list — devices on 3.5 firmware "
        "(e.g. Ploom hoods, some 2024+ models) cannot connect"
    )


# --- Local connection keep-alive -------------------------------------------

import asyncio  # noqa: E402
import socket as socket_module  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

from custom_components.kkt_kolbe import tuya_device as tuya_device_module  # noqa: E402
from custom_components.kkt_kolbe.exceptions import KKTConnectionError  # noqa: E402


def _connected_device() -> tuple[KKTKolbeTuyaDevice, MagicMock]:
    device = KKTKolbeTuyaDevice("bf735dfe2ad64fba7cpyhn", "192.168.1.100", "1234567890abcdef", version="3.3")
    raw = MagicMock()
    raw.socket = None
    raw.status.return_value = {"dps": {"1": True}}
    device._device = raw
    device._connected = True
    return device, raw


@pytest.mark.asyncio
async def test_drop_device_closes_socket() -> None:
    """Dropping a connection must close tinytuya's socket (no half-open leftovers)."""
    device, raw = _connected_device()
    device._drop_device()
    raw.close.assert_called_once()
    assert device.is_connected is False


@pytest.mark.asyncio
async def test_status_failure_closes_socket() -> None:
    """An exception during status closes the socket before reconnecting."""
    device, raw = _connected_device()
    raw.status.side_effect = OSError("reset by peer")
    with pytest.raises(KKTConnectionError):
        await device.async_get_status()
    raw.close.assert_called_once()
    assert device.is_connected is False


@pytest.mark.asyncio
async def test_device_calls_are_serialized() -> None:
    """Status and writes never run on the socket at the same time."""
    device, raw = _connected_device()
    active = 0
    max_active = 0
    lock = threading.Lock()

    def slow(*_args):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return {"dps": {"1": True}}

    raw.status.side_effect = slow
    raw.set_value.side_effect = slow
    await asyncio.gather(device.async_get_status(), device.async_set_dp(1, True), device.async_get_status())
    assert max_active == 1


@pytest.mark.asyncio
async def test_keepalive_configured_on_tinytuya_socket() -> None:
    """TCP keep-alive is set on ``device.socket`` (tinytuya's attribute), once per socket."""
    device, raw = _connected_device()
    sock = MagicMock()
    raw.socket = sock
    await device.async_get_status()
    await device.async_get_status()
    sock.setsockopt.assert_any_call(socket_module.SOL_SOCKET, socket_module.SO_KEEPALIVE, 1)
    keepalive_calls = [c for c in sock.setsockopt.call_args_list if c.args[1] == socket_module.SO_KEEPALIVE]
    assert len(keepalive_calls) == 1

    raw.socket = MagicMock()  # tinytuya reconnected -> new socket gets configured too
    await device.async_get_status()
    raw.socket.setsockopt.assert_any_call(socket_module.SOL_SOCKET, socket_module.SO_KEEPALIVE, 1)


@pytest.mark.asyncio
async def test_heartbeat_sent_when_idle_and_stopped_on_disconnect(monkeypatch) -> None:
    """An idle connection gets HEART_BEATs; disconnect stops the loop."""
    monkeypatch.setattr(tuya_device_module, "HEARTBEAT_INTERVAL", 0.01)
    device, raw = _connected_device()
    device._last_io = 0.0
    device._start_heartbeat()
    for _ in range(50):
        if raw.heartbeat.called:
            break
        await asyncio.sleep(0.01)
    raw.heartbeat.assert_called_with(True)

    await device.async_disconnect()
    assert device._heartbeat_task is None
    raw.close.assert_called()


@pytest.mark.asyncio
async def test_failed_heartbeat_drops_connection(monkeypatch) -> None:
    """A failing heartbeat marks the device disconnected so the next poll reconnects."""
    monkeypatch.setattr(tuya_device_module, "HEARTBEAT_INTERVAL", 0.01)
    device, raw = _connected_device()
    raw.heartbeat.side_effect = OSError("broken pipe")
    device._last_io = 0.0
    device._start_heartbeat()
    for _ in range(50):
        if not device.is_connected:
            break
        await asyncio.sleep(0.01)
    assert device.is_connected is False
    raw.close.assert_called_once()
    device._stop_heartbeat()


# --- Local push (status frames the device sends on its own) ----------------


def _socketpair_device() -> tuple[KKTKolbeTuyaDevice, MagicMock, socket_module.socket, socket_module.socket]:
    """Connected device whose tinytuya socket is a real socket we can write to."""
    device, raw = _connected_device()
    ours, theirs = socket_module.socketpair()
    raw.socket = ours
    return device, raw, ours, theirs


@pytest.mark.asyncio
async def test_pushed_status_frame_reaches_listeners(monkeypatch) -> None:
    """A STATUS frame waiting on the socket is read and handed to the listeners."""
    monkeypatch.setattr(tuya_device_module, "LOCAL_PUSH_CHECK_INTERVAL", 0.01)
    device, raw, ours, theirs = _socketpair_device()
    received: list[dict] = []
    device.add_status_listener(received.append)

    def fake_receive():
        ours.recv(1024)  # consume the frame like tinytuya does
        return {"dps": {"4": True}, "t": 1}

    raw.receive.side_effect = fake_receive
    device._last_io = time.monotonic()
    device._start_heartbeat()
    try:
        theirs.sendall(b"frame")
        for _ in range(100):
            if received:
                break
            await asyncio.sleep(0.01)
        assert received == [{"4": True}]
        assert device.get_dp_value(4) is True
        # short timeout while reading the push, runtime timeout restored afterwards
        timeouts = [c.args[0] for c in raw.set_socketTimeout.call_args_list]
        assert timeouts[:2] == [tuya_device_module.LOCAL_PUSH_READ_TIMEOUT, tuya_device_module.RUNTIME_SOCKET_TIMEOUT]
        raw.heartbeat.assert_not_called()
    finally:
        device._stop_heartbeat()
        ours.close()
        theirs.close()


@pytest.mark.asyncio
async def test_frame_without_dps_is_ignored(monkeypatch) -> None:
    """Heartbeat acks and error frames do not reach the listeners."""
    monkeypatch.setattr(tuya_device_module, "LOCAL_PUSH_CHECK_INTERVAL", 0.01)
    device, raw, ours, theirs = _socketpair_device()
    listener = MagicMock()
    device.add_status_listener(listener)
    calls = 0

    def fake_receive():
        nonlocal calls
        calls += 1
        ours.recv(1024)

    raw.receive.side_effect = fake_receive
    device._last_io = time.monotonic()
    device._start_heartbeat()
    try:
        theirs.sendall(b"ack")
        for _ in range(100):
            if calls:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.03)
        assert calls == 1
        listener.assert_not_called()
    finally:
        device._stop_heartbeat()
        ours.close()
        theirs.close()


@pytest.mark.asyncio
async def test_no_read_without_pending_data() -> None:
    """Nothing waiting on the socket -> receive() is never called (no blocking read)."""
    device, raw, ours, theirs = _socketpair_device()
    try:
        assert device._socket_has_data(raw) is False
        await device._async_device_call(None, timeout=1.0)
        raw.receive.assert_not_called()
    finally:
        ours.close()
        theirs.close()


@pytest.mark.asyncio
async def test_status_listener_can_be_removed() -> None:
    """The function returned by add_status_listener unsubscribes the callback."""
    device, _raw = _connected_device()
    listener = MagicMock()
    remove = device.add_status_listener(listener)
    remove()
    remove()  # idempotent
    assert device._status_listeners == []


# --- DPs missing from the status reply (cooktop RAW zone bitfields) --------


@pytest.mark.asyncio
async def test_missing_expected_dps_are_requested_once_per_interval() -> None:
    """DPs left out of the status reply are requested with UPDATEDPS, throttled."""
    device, raw = _connected_device()
    device.async_ensure_connected = MagicMock(return_value=asyncio.sleep(0))
    device.expected_dps = [1, 162, 163]

    dps = await device.async_get_status()
    assert dps == {"1": True}
    raw.updatedps.assert_called_once_with([162, 163], True)

    device.async_ensure_connected = MagicMock(return_value=asyncio.sleep(0))
    await device.async_get_status()
    raw.updatedps.assert_called_once()  # throttled


@pytest.mark.asyncio
async def test_pushed_dps_survive_the_next_poll() -> None:
    """A DP that only arrived as a pushed frame stays in the status after a poll."""
    device, raw = _connected_device()
    device.async_ensure_connected = MagicMock(return_value=asyncio.sleep(0))
    device.expected_dps = [1, 162]
    device._status = {"dps": {"162": "AAAACQA="}}

    dps = await device.async_get_status()
    assert dps == {"1": True, "162": "AAAACQA="}
    raw.updatedps.assert_not_called()


# --- Write results from tinytuya (Issue #45) -------------------------------

from custom_components.kkt_kolbe.exceptions import KKTDataPointError  # noqa: E402


@pytest.mark.asyncio
async def test_set_dp_tinytuya_error_dict_is_a_failure() -> None:
    """tinytuya returns an error dict on timeout/no connection; that is no success."""
    device, raw = _connected_device()
    raw.set_value.return_value = {"Error": "Timeout Waiting for Device", "Err": "902", "Payload": None}
    with pytest.raises(KKTDataPointError, match="Timeout Waiting for Device"):
        await device.async_set_dp(102, 0)
    raw.close.assert_called_once()
    assert device.is_connected is False


@pytest.mark.asyncio
async def test_set_dp_ack_without_change_is_not_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    """A bare ACK (value unchanged or ignored by the firmware) is no error and no warning."""
    device, raw = _connected_device()
    raw.set_value.return_value = None
    assert await device.async_set_dp(102, 0) is True
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
    assert device.is_connected is True


@pytest.mark.asyncio
async def test_set_dp_with_status_reply_succeeds() -> None:
    """A status reply from the device is a successful write."""
    device, raw = _connected_device()
    raw.set_value.return_value = {"dps": {"102": 3}}
    assert await device.async_set_dp(102, 3) is True
    raw.set_value.assert_called_once_with(102, 3)


# --- Writes the device acknowledges but ignores ----------------------------


@pytest.fixture
def no_verify_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the state back without waiting."""
    monkeypatch.setattr(tuya_device_module, "SET_DP_VERIFY_DELAY", 0)


@pytest.mark.asyncio
async def test_ignored_write_is_sent_again_and_then_fails(no_verify_delay: None) -> None:
    """An EASY/PLOOM hood keeps DP 1 on after it was operated at its panel."""
    device, raw = _connected_device()
    await device.async_get_status()
    raw.set_value.return_value = None
    with pytest.raises(KKTDataPointError, match="ignored the value False"):
        await device.async_set_dp(1, False)
    assert raw.set_value.call_count == 2
    assert device.is_connected is True  # the link is fine, only the value was refused


@pytest.mark.asyncio
async def test_old_value_in_the_reply_is_no_confirmation(no_verify_delay: None) -> None:
    """A reply that still shows the old value must not count as success."""
    device, raw = _connected_device()
    await device.async_get_status()
    raw.set_value.return_value = {"dps": {"1": True}}
    with pytest.raises(KKTDataPointError, match="ignored"):
        await device.async_set_dp(1, False)


@pytest.mark.asyncio
async def test_second_attempt_can_succeed(no_verify_delay: None) -> None:
    """The device takes the value on the second try."""
    device, raw = _connected_device()
    await device.async_get_status()
    raw.set_value.side_effect = [None, {"dps": {"1": False}}]
    assert await device.async_set_dp(1, False) is True
    assert device.get_dp_value(1) is False


@pytest.mark.asyncio
async def test_late_report_confirms_the_write(no_verify_delay: None) -> None:
    """The new value shows up when the state is read back."""
    device, raw = _connected_device()
    await device.async_get_status()
    raw.set_value.return_value = None
    raw.status.return_value = {"dps": {"1": False}}
    assert await device.async_set_dp(1, False) is True
    raw.set_value.assert_called_once()


@pytest.mark.asyncio
async def test_adjusted_value_is_accepted(no_verify_delay: None) -> None:
    """Writing again would overwrite what the device made of the value."""
    device, raw = _connected_device()
    raw.status.return_value = {"dps": {"162": "AAAA"}}
    await device.async_get_status()
    raw.set_value.return_value = None
    raw.status.return_value = {"dps": {"162": "AQUA"}}
    assert await device.async_set_dp(162, "AQAA") is True
    raw.set_value.assert_called_once()


@pytest.mark.asyncio
async def test_momentary_dp_may_fall_back(no_verify_delay: None) -> None:
    """The filter reset returns to False on its own; do not trigger it twice."""
    device, raw = _connected_device()
    device.momentary_dps = frozenset({15})
    raw.status.return_value = {"dps": {"15": False}}
    await device.async_get_status()
    raw.set_value.return_value = None
    assert await device.async_set_dp(15, True) is True
    raw.set_value.assert_called_once()


def test_filter_reset_is_momentary_in_every_profile() -> None:
    """Every profile with a filter reset marks its DP as momentary."""
    from custom_components.kkt_kolbe import _momentary_dps
    from custom_components.kkt_kolbe.device_types import KNOWN_DEVICES

    with_reset = [
        name
        for name, profile in KNOWN_DEVICES.items()
        if "filter_reset" in str(profile.get("data_points", {}).values()) and profile["entities"].get("switch")
    ]
    assert with_reset
    for name in with_reset:
        assert _momentary_dps(KNOWN_DEVICES[name]) == {15}, name


@pytest.mark.asyncio
async def test_failed_read_back_keeps_the_acknowledged_write(no_verify_delay: None) -> None:
    """The device acknowledged the write; a lost connection afterwards is no refusal."""
    device, raw = _connected_device()
    await device.async_get_status()
    raw.set_value.return_value = None
    raw.status.side_effect = OSError("connection reset")
    assert await device.async_set_dp(1, False) is True


@pytest.mark.asyncio
async def test_waiting_frame_is_not_taken_for_the_reply() -> None:
    """tinytuya returns the next message on the socket, whatever it answers.

    The fake device works like that: a status frame it sent on its own waits
    on the socket when the next request goes out.
    """
    device, raw, ours, theirs = _socketpair_device()
    received: list[dict] = []
    device.add_status_listener(received.append)
    frames = {b"P": {"dps": {"4": True}}, b"R": {"dps": {"1": False}}}

    def read_next():
        return frames[ours.recv(1)]

    def set_value(_dp, _value):
        theirs.sendall(b"R")
        return read_next()

    raw.receive.side_effect = read_next
    raw.set_value.side_effect = set_value
    try:
        theirs.sendall(b"P")
        assert await device.async_set_dp(1, False) is True
        assert received == [{"4": True}, {"1": False}]
        assert device._socket_has_data(raw) is False
    finally:
        ours.close()
        theirs.close()


# --- Logging while the device is switched off ------------------------------


@pytest.mark.asyncio
async def test_unreachable_device_does_not_warn_on_every_poll(caplog: pytest.LogCaptureFixture) -> None:
    """The coordinator logs an outage once; each poll must not add a warning."""
    from unittest.mock import AsyncMock

    device = KKTKolbeTuyaDevice("bf735dfe2ad64fba7cpyhn", "192.168.1.100", "1234567890abcdef", version="3.3")
    device.async_quick_check = AsyncMock(return_value=False)  # type: ignore[method-assign]
    for _ in range(3):
        with pytest.raises(KKTConnectionError, match="not reachable"):
            await device.async_connect()
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
