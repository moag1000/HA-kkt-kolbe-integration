"""Options flow for KKT Kolbe device entries."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.helpers import selector

from .common import DEFAULT_DEVICE_OPTIONS


def device_options_schema(current: dict[str, Any]) -> vol.Schema:
    """Form with the options of one device."""
    values = {**DEFAULT_DEVICE_OPTIONS, **current}
    return vol.Schema(
        {
            vol.Required(
                "enable_advanced_entities", default=bool(values["enable_advanced_entities"])
            ): selector.BooleanSelector(),
            vol.Required(
                "disable_fan_auto_start", default=bool(values["disable_fan_auto_start"])
            ): selector.BooleanSelector(),
        }
    )


class KKTKolbeOptionsFlow(OptionsFlowWithReload):
    """Options of a device entry.

    Connection settings (address, local key, Tuya IoT Platform) live in
    entry.data and are changed with "Reconfigure"; the SmartLife login of an
    account with "Reconfigure" on the account. OptionsFlowWithReload reloads
    the entry when the options change.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and store the device options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=device_options_schema(dict(self.config_entry.options)),
            description_placeholders={"device_name": self.config_entry.title},
        )
