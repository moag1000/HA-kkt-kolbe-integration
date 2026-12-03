"""Runtime data types for the KKT Kolbe integration.

Based on the data.py pattern from https://github.com/ludeeus/integration_blueprint
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any

from homeassistant.config_entries import ConfigEntry

if TYPE_CHECKING:
    from .api import TuyaCloudClient
    from .coordinator import KKTKolbeUpdateCoordinator
    from .hybrid_coordinator import KKTKolbeHybridCoordinator
    from .tuya_device import KKTKolbeTuyaDevice


type KKTCoordinator = KKTKolbeUpdateCoordinator | KKTKolbeHybridCoordinator
"""Either coordinator flavour a device entry can run (local-only or hybrid)."""


@dataclass
class KKTKolbeRuntimeData:
    """Runtime data for KKT Kolbe device entries."""

    coordinator: KKTCoordinator
    device: KKTKolbeTuyaDevice | None
    api_client: TuyaCloudClient | None
    device_info: dict[str, Any]
    product_name: str
    device_type: str
    integration_mode: str
    smartlife_extended_info: dict[str, Any] = field(default_factory=dict)


@dataclass
class KKTKolbeAccountRuntimeData:
    """Runtime data for SmartLife account entries.

    The account's devices are subentries; each one that is set up has its
    runtime data in ``devices`` (keyed by subentry id), see DeviceContext.
    """

    token_info: dict[str, Any]
    user_code: str
    app_schema: str  # "smartlife" or "tuyaSmart"
    smartlife_client: Any | None = None  # TuyaSharingClient shared by all devices
    devices: dict[str, KKTKolbeRuntimeData] = field(default_factory=dict)
    platforms: list[str] = field(default_factory=list)  # forwarded platforms (union of all devices)


type KKTKolbeConfigEntry = ConfigEntry[KKTKolbeRuntimeData]
type KKTKolbeAccountConfigEntry = ConfigEntry[KKTKolbeAccountRuntimeData]
