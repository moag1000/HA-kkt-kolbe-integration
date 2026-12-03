"""Fixtures for KKT Kolbe integration tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

# Import config_flow to ensure it's registered
import custom_components.kkt_kolbe.config_flow  # noqa: F401
from custom_components.kkt_kolbe.const import DOMAIN

from .flow_translations import check_flow_result


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations for all tests."""
    yield


@pytest.fixture(autouse=True)
def check_flow_translations():
    """Fail a test when one of the integration's flow results lacks a translation."""
    from homeassistant import config_entries
    from homeassistant import data_entry_flow

    original = data_entry_flow.FlowManager._async_handle_step

    async def checked(self, flow, step_id, user_input):
        result = await original(self, flow, step_id, user_input)
        if type(flow).__module__.startswith("custom_components.kkt_kolbe"):
            if isinstance(flow, config_entries.ConfigSubentryFlow):
                section = ("config_subentries", flow.handler[1])
            elif isinstance(flow, config_entries.OptionsFlow):
                section = ("options",)
            else:
                section = ("config",)
            check_flow_result(result, section)
        return result

    with patch.object(data_entry_flow.FlowManager, "_async_handle_step", checked):
        yield


@pytest.fixture(autouse=True)
def mock_zeroconf_setup():
    """Mock zeroconf component setup to avoid socket issues in tests."""

    async def mock_async_setup(hass, config):
        """Mock zeroconf async_setup."""
        hass.data["zeroconf"] = MagicMock()
        return True

    with patch(
        "homeassistant.components.zeroconf.async_setup",
        side_effect=mock_async_setup,
    ):
        yield


@pytest.fixture(autouse=True)
def mock_device_tracker_and_discovery():
    """Mock device tracker and discovery to avoid timer and socket issues in tests."""
    # Reset the global tracker instance before each test
    import custom_components.kkt_kolbe.device_tracker as dt

    dt._tracker_instance = None

    # Mock the StaleDeviceTracker class itself to prevent timer creation
    mock_tracker = MagicMock()
    mock_tracker.async_start = AsyncMock()
    mock_tracker.async_stop = AsyncMock()

    with patch.object(dt, "StaleDeviceTracker", return_value=mock_tracker):
        with patch(
            "custom_components.kkt_kolbe.discovery.async_start_discovery",
            new_callable=AsyncMock,
        ):
            with patch(
                "custom_components.kkt_kolbe.discovery.async_stop_discovery",
                new_callable=AsyncMock,
            ):
                yield
                # Reset after test
                dt._tracker_instance = None


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Create a mock config entry for testing."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test KKT Hood",
        data={
            "device_id": "bf735dfe2ad64fba7cpyhn",
            "ip_address": "192.168.1.100",
            "local_key": "1234567890abcdef",
            "integration_mode": "manual",
            "product_name": "hermes_style_hood",
            "device_type": "hermes_style_hood",
        },
        unique_id="bf735dfe2ad64fba7cpyhn",
        version=1,
    )


@pytest.fixture
def mock_config_entry_with_api() -> MockConfigEntry:
    """Create a mock config entry with API credentials."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test KKT Hood (Hybrid)",
        data={
            "device_id": "bf735dfe2ad64fba7cpyhn",
            "ip_address": "192.168.1.100",
            "local_key": "1234567890abcdef",
            "integration_mode": "hybrid",
            "product_name": "hermes_style_hood",
            "device_type": "hermes_style_hood",
            "api_enabled": True,
            "api_client_id": "test_client_id_123",
            "api_client_secret": "test_client_secret_456",
            "api_endpoint": "https://openapi.tuyaeu.com",
        },
        unique_id="bf735dfe2ad64fba7cpyhn",
        version=1,
    )


@pytest.fixture
def mock_cooktop_config_entry() -> MockConfigEntry:
    """Create a mock config entry for cooktop testing."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test KKT Cooktop",
        data={
            "device_id": "bf5592b47738c5b46evzff",
            "ip_address": "192.168.1.101",
            "local_key": "abcdef1234567890",
            "integration_mode": "manual",
            "product_name": "ind7705hc_cooktop",
            "device_type": "ind7705hc_cooktop",
        },
        unique_id="bf5592b47738c5b46evzff",
        version=1,
    )


@pytest.fixture
def mock_tuya_device() -> Generator[MagicMock]:
    """Mock the KKTKolbeTuyaDevice class."""
    with patch(
        "custom_components.kkt_kolbe.tuya_device.KKTKolbeTuyaDevice",
        autospec=True,
    ) as mock_device_class:
        mock_device = MagicMock()
        mock_device.device_id = "bf735dfe2ad64fba7cpyhn"
        mock_device.ip_address = "192.168.1.100"
        mock_device.is_connected = True
        mock_device.version = "3.3"

        # Mock async methods
        mock_device.async_connect = AsyncMock(return_value=True)
        mock_device.async_get_status = AsyncMock(
            return_value={
                "1": True,  # Power
                "4": False,  # Light
                "10": "off",  # Fan speed
            }
        )
        mock_device.async_set_dp = AsyncMock(return_value=True)

        mock_device_class.return_value = mock_device
        yield mock_device


@pytest.fixture
def mock_coordinator() -> Generator[MagicMock]:
    """Mock the KKTKolbeUpdateCoordinator class."""
    with patch(
        "custom_components.kkt_kolbe.coordinator.KKTKolbeUpdateCoordinator",
        autospec=True,
    ) as mock_coordinator_class:
        mock_coordinator = MagicMock()
        mock_coordinator.data = {
            "1": True,  # Power
            "4": False,  # Light
            "10": "off",  # Fan speed
        }
        mock_coordinator.last_update_success = True
        mock_coordinator.last_update_success_time = None
        mock_coordinator._initial_connect_done = True

        # Mock async methods
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()
        mock_coordinator.async_refresh = AsyncMock()

        mock_coordinator_class.return_value = mock_coordinator
        yield mock_coordinator


@pytest.fixture
def mock_api_client() -> Generator[MagicMock]:
    """Mock the TuyaCloudClient class."""
    with patch(
        "custom_components.kkt_kolbe.api.TuyaCloudClient",
        autospec=True,
    ) as mock_client_class:
        mock_client = MagicMock()
        mock_client.is_authenticated = True
        mock_client._access_token = "mock_token"

        # Mock async methods
        mock_client.test_connection = AsyncMock(return_value=True)
        mock_client.get_device_status = AsyncMock(
            return_value={
                "1": True,
                "4": False,
                "10": "off",
            }
        )
        mock_client.get_device_local_key = AsyncMock(return_value="1234567890abcdef")

        mock_client_class.return_value = mock_client
        yield mock_client


@pytest.fixture
def mock_discovery() -> Generator[MagicMock]:
    """Mock the discovery module."""
    with patch(
        "custom_components.kkt_kolbe.discovery.async_start_discovery",
        new_callable=AsyncMock,
    ) as mock_start:
        with patch(
            "custom_components.kkt_kolbe.discovery.async_stop_discovery",
            new_callable=AsyncMock,
        ) as mock_stop:
            yield {"start": mock_start, "stop": mock_stop}


@pytest.fixture
def mock_device_tracker() -> Generator[AsyncMock]:
    """Mock the device tracker module."""
    with patch(
        "custom_components.kkt_kolbe.device_tracker.async_start_tracker",
        new_callable=AsyncMock,
    ) as mock_tracker:
        yield mock_tracker


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Mock successful setup of the config entry."""
    with patch(
        "custom_components.kkt_kolbe.async_setup_entry",
        return_value=True,
    ) as mock_setup:
        yield mock_setup


# === SMARTLIFE FIXTURES ===


@pytest.fixture
def mock_smartlife_account_entry() -> MockConfigEntry:
    """Create a mock SmartLife account config entry (parent entry)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="SmartLife Account",
        data={
            "entry_type": "account",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "smartlife",
            "smartlife_token_info": {
                "terminal_id": "terminal_001",
                "endpoint": "https://openapi.tuyaeu.com",
                "access_token": "access_token_abc123",
                "refresh_token": "refresh_token_xyz789",
                "expire_time": 7200,
                "uid": "user_123456",
                "user_code": "EU12345678",
                "app_schema": "smartlife",
                "timestamp": 1700000000,
            },
        },
        unique_id="smartlife_account_user_123456",
        version=1,
    )


@pytest.fixture
def mock_smartlife_device_entry() -> MockConfigEntry:
    """Create a mock SmartLife device config entry (child entry)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="KKT HERMES Hood (SmartLife)",
        data={
            "entry_type": "device",
            "device_id": "bf735dfe2ad64fba7cpyhn",
            "ip_address": "192.168.1.100",
            "local_key": "1234567890abcdef",
            "integration_mode": "smartlife",
            "product_name": "hermes_style_hood",
            "device_type": "hermes_style_hood",
            "smartlife_user_code": "EU12345678",
            "smartlife_app_schema": "smartlife",
            "parent_entry_id": "smartlife_account_user_123456",
        },
        unique_id="bf735dfe2ad64fba7cpyhn",
        version=1,
    )


@pytest.fixture
def mock_tuya_sharing_client() -> Generator[MagicMock]:
    """Mock the TuyaSharingClient class for config flow tests."""
    with patch(
        "custom_components.kkt_kolbe.clients.tuya_sharing_client.TuyaSharingClient",
    ) as mock_client_class:
        mock_client = MagicMock()
        mock_client.user_code = "EU12345678"
        mock_client.app_schema = "smartlife"
        mock_client.is_authenticated = True

        # Mock async methods
        mock_client.async_generate_qr_code = AsyncMock(return_value="tuyaSmart--qrLogin?token=test_qr_token")
        mock_client.async_poll_login_result = AsyncMock(
            return_value=MagicMock(
                success=True,
                user_id="user_123456",
                terminal_id="terminal_001",
                endpoint="https://openapi.tuyaeu.com",
                access_token="access_token_abc",
                refresh_token="refresh_token_xyz",
                expire_time=7200,
                timestamp=1700000000,
            )
        )

        # Mock device list with KKT devices
        mock_kkt_device = MagicMock()
        mock_kkt_device.device_id = "bf735dfe2ad64fba7cpyhn"
        mock_kkt_device.name = "KKT HERMES Hood"
        mock_kkt_device.local_key = "1234567890abcdef"
        mock_kkt_device.product_id = "ypaixllljc2dcpae"
        mock_kkt_device.product_name = "KKT Kolbe HERMES"
        mock_kkt_device.category = "yyj"
        mock_kkt_device.ip = "192.168.1.100"
        mock_kkt_device.online = True
        mock_kkt_device.support_local = True
        mock_kkt_device.kkt_device_type = "hermes_style_hood"
        mock_kkt_device.kkt_product_name = "HERMES & STYLE"
        mock_kkt_device.icon = None

        mock_client.async_get_devices = AsyncMock(return_value=[mock_kkt_device])
        mock_client.get_token_info_for_storage = MagicMock(
            return_value={
                "terminal_id": "terminal_001",
                "endpoint": "https://openapi.tuyaeu.com",
                "access_token": "access_token_abc",
                "refresh_token": "refresh_token_xyz",
                "expire_time": 7200,
                "uid": "user_123456",
                "user_code": "EU12345678",
                "app_schema": "smartlife",
                "timestamp": 1700000000,
            }
        )
        mock_client.async_close = AsyncMock()

        mock_client_class.return_value = mock_client
        mock_client_class.async_from_stored_tokens = AsyncMock(return_value=mock_client)
        mock_client.client_class = mock_client_class
        yield mock_client


@pytest.fixture
def mock_tuya_sharing_client_no_kkt() -> Generator[MagicMock]:
    """Mock TuyaSharingClient that returns no KKT devices."""
    with patch(
        "custom_components.kkt_kolbe.clients.tuya_sharing_client.TuyaSharingClient",
    ) as mock_client_class:
        mock_client = MagicMock()
        mock_client.user_code = "EU12345678"
        mock_client.app_schema = "smartlife"
        mock_client.is_authenticated = True

        mock_client.async_generate_qr_code = AsyncMock(return_value="tuyaSmart--qrLogin?token=test_qr_token")
        mock_client.async_poll_login_result = AsyncMock(
            return_value=MagicMock(
                success=True,
                user_id="user_999999",
                terminal_id="terminal_002",
                endpoint="https://openapi.tuyaeu.com",
                access_token="access_token_xyz",
                refresh_token="refresh_token_abc",
                expire_time=7200,
                timestamp=1700000000,
            )
        )

        # Return non-KKT device
        mock_non_kkt_device = MagicMock()
        mock_non_kkt_device.device_id = "other_device_123"
        mock_non_kkt_device.name = "Generic Light"
        mock_non_kkt_device.local_key = "abcdef1234567890"
        mock_non_kkt_device.product_id = "generic_product"
        mock_non_kkt_device.product_name = "Generic Smart Light"
        mock_non_kkt_device.category = "dj"  # Light, not yyj/dcl
        mock_non_kkt_device.ip = "192.168.1.200"
        mock_non_kkt_device.online = True
        mock_non_kkt_device.support_local = True
        mock_non_kkt_device.kkt_device_type = None
        mock_non_kkt_device.kkt_product_name = None
        mock_non_kkt_device.icon = None

        mock_client.async_get_devices = AsyncMock(return_value=[mock_non_kkt_device])
        mock_client.async_close = AsyncMock()

        mock_client_class.return_value = mock_client
        mock_client_class.async_from_stored_tokens = AsyncMock(return_value=mock_client)
        mock_client.client_class = mock_client_class
        yield mock_client


@pytest.fixture
def mock_tuya_sharing_device():
    """Create a mock TuyaSharingDevice for testing."""
    from custom_components.kkt_kolbe.clients.tuya_sharing_client import TuyaSharingDevice

    return TuyaSharingDevice(
        device_id="bf735dfe2ad64fba7cpyhn",
        name="KKT HERMES Hood",
        local_key="1234567890abcdef",
        product_id="ypaixllljc2dcpae",
        product_name="KKT Kolbe HERMES",
        category="yyj",
        ip="192.168.1.100",
        online=True,
        support_local=True,
        kkt_device_type="hermes_style_hood",
        kkt_product_name="HERMES & STYLE",
    )
