"""The local key must never reach the log (Tuya encrypts all LAN traffic with it)."""

from __future__ import annotations

import logging

import pytest

from custom_components.kkt_kolbe.tuya_device import KKTKolbeTuyaDevice

KEY = "a1B2c3D4e5F6g7H8"


@pytest.mark.parametrize("key", [KEY, "short", "ä1B2c3D4e5F6g7H8"])
def test_local_key_is_not_logged(hass, caplog: pytest.LogCaptureFixture, key: str) -> None:
    caplog.set_level(logging.DEBUG)
    KKTKolbeTuyaDevice("bf735dfe2ad64fba7cpyhn", "192.168.1.50", key, hass=hass)
    log = caplog.text
    assert key not in log
    assert key.encode("utf-8").hex()[:16] not in log
    assert str([ord(c) for c in key][:4])[1:-1] not in log


def test_suspicious_key_warns_without_content(hass, caplog: pytest.LogCaptureFixture) -> None:
    KKTKolbeTuyaDevice("bf735dfe2ad64fba7cpyhn", "192.168.1.50", "short", hass=hass)
    assert "has 5 characters" in caplog.text
