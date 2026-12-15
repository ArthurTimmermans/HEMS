"""Configure household measurements separately from equipment and rates."""

from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    EntitySelector,
    NumberSelector,
    TimeSelector,
)

from . import DOMAIN
from .planner import Config

POWER = EntitySelector({"filter": {"domain": "sensor", "device_class": "power"}})
SENSOR = EntitySelector({"filter": {"domain": "sensor"}})
SOURCES = vol.Schema(
    {
        vol.Required("load_sensor"): POWER,
        vol.Required("solar_sensor"): POWER,
        vol.Required("soc_sensor"): SENSOR,
        vol.Required("forecast_entry"): ConfigEntrySelector(
            {"integration": "forecast_solar"}
        ),
        vol.Optional("ev_power"): POWER,
        vol.Optional("ev_mode"): EntitySelector(
            {"filter": {"domain": ["sensor", "binary_sensor"]}}
        ),
        vol.Optional("ev_energy"): SENSOR,
        vol.Optional("prices_sensor"): SENSOR,
    }
)


def number(
    unit: str, high: float, low: float = 0, step: float | str = 0.01
) -> NumberSelector:
    return NumberSelector(
        {
            "min": low,
            "max": high,
            "step": step,
            "unit_of_measurement": unit,
            "mode": "box",
        }
    )


DEFAULTS = Config()
EQUIPMENT = vol.Schema(
    {
        vol.Required("capacity_kwh", default=DEFAULTS.capacity_kwh): number(
            "kWh", 200, 0.1
        ),
        vol.Required("reserve_pct", default=DEFAULTS.reserve_pct): number(
            "%", 100, step=1
        ),
        vol.Required("charge_kw", default=DEFAULTS.charge_kw): number("kW", 50),
        vol.Required("discharge_kw", default=DEFAULTS.discharge_kw): number("kW", 50),
        vol.Required("efficiency", default=DEFAULTS.efficiency): number("", 1, 0.1),
        vol.Required("wear_per_kwh", default=DEFAULTS.wear_per_kwh): number(
            "€/kWh", 1, step=0.001
        ),
        vol.Required("grid_kw", default=DEFAULTS.grid_kw): number("kW", 100, 0.1),
        vol.Required("curtail", default=True): BooleanSelector(),
        vol.Required("ev_target", default=0): number("kWh", 200, step=0.1),
        vol.Required("ev_max_kw", default=11): number("kW", 43, 0.1),
        vol.Required("ready_by", default="07:00:00"): TimeSelector(),
    }
)
CONTRACT = vol.Schema(
    {
        vol.Required("fee_net"): number("€/kWh", 1, step="any"),
        vol.Optional("budget_sensor"): SENSOR,
        vol.Optional("tax_net"): number("€/kWh", 1, step="any"),
        vol.Optional("export_meter"): SENSOR,
    }
)


class HemsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Use the same forms for initial setup and reconfiguration."""

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}

    def _form(self, step, schema, errors=None, values=None) -> ConfigFlowResult:
        existing = {}
        if self.source == SOURCE_RECONFIGURE:
            existing = dict(self._get_reconfigure_entry().data)
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                schema, existing | (values or {})
            ),
            errors=errors or {},
        )

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self.async_step_user(user_input)

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("user", SOURCES)
        selected = [
            value for key, value in user_input.items() if key != "forecast_entry"
        ]
        if len(set(selected)) != len(selected):
            return self._form("user", SOURCES, {"base": "duplicate_sensor"}, user_input)
        if any(key in user_input for key in ("ev_mode", "ev_energy")) and not all(
            key in user_input for key in ("ev_mode", "ev_energy", "ev_power")
        ):
            return self._form("user", SOURCES, {"base": "missing_ev"}, user_input)
        self.settings = dict(user_input)
        return await self.async_step_equipment()

    async def async_step_equipment(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("equipment", EQUIPMENT)
        if user_input["ev_target"] > 0 and "ev_mode" not in self.settings:
            return self._form(
                "equipment", EQUIPMENT, {"ev_target": "missing_ev"}, user_input
            )
        self.settings.update(user_input)
        if "prices_sensor" in self.settings:
            return self._finish()
        return await self.async_step_contract()

    async def async_step_contract(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("contract", CONTRACT)
        if "budget_sensor" in user_input and "tax_net" not in user_input:
            return self._form(
                "contract", CONTRACT, {"tax_net": "missing_tax"}, user_input
            )
        self.settings.update(user_input)
        return self._finish()

    def _finish(self) -> ConfigFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data=self.settings
            )
        return self.async_create_entry(title="HEMS", data=self.settings)
