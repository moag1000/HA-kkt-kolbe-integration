"""Guards against patterns Home Assistant warns about in the log."""

from __future__ import annotations

import subprocess
import sys
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.kkt_kolbe import base_entity


def test_icons_are_read_when_the_package_is_imported() -> None:
    """HA imports the package in an executor thread; later imports run in the event loop.

    base_entity reads icons.json at import, so importing it only in
    ``async_setup`` was a blocking call in the event loop.
    """
    code = "import sys, custom_components.kkt_kolbe; sys.exit('custom_components.kkt_kolbe.base_entity' not in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


@pytest.mark.parametrize(
    ("device_type", "model", "model_id"),
    [("hermes_style_hood", True, True), ("auto", False, False)],
)
def test_device_info_is_built_in_one_go(
    monkeypatch: pytest.MonkeyPatch, device_type: str, model: bool, model_id: bool
) -> None:
    """From HA 2026.12 on DeviceInfo is a dataclass; setting keys afterwards is deprecated."""

    def frozen(**fields: Any) -> MappingProxyType[str, Any]:
        return MappingProxyType(fields)

    monkeypatch.setattr(base_entity, "DeviceInfo", frozen)
    entity = MagicMock(spec=base_entity.KKTBaseEntity)
    entity._runtime_attr.return_value = device_type
    entity._entry = MagicMock(data={"device_id": "bf735dfe2ad64fba7cpyhn"})
    entity._get_software_version.return_value = "3.3"

    info = base_entity.KKTBaseEntity._build_device_info(entity)

    assert info["identifiers"] == {("kkt_kolbe", "bf735dfe2ad64fba7cpyhn")}
    assert (info["model"] is not None, info["model_id"] is not None) == (model, model_id)
