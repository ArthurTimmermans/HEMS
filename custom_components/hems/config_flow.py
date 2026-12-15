"""Configure household measurements separately from equipment and rates."""

from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    EntitySelector,
    NumberSelector,
    SelectSelector,
    TimeSelector,
)
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .planner import Config
from .prices import PRICE_INPUTS, entity_prices, read_series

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
PRICES = vol.Schema(
    {
        vol.Required("import_sensor"): SENSOR,
        vol.Optional("import_forecast"): SENSOR,
        vol.Required("export_mode", default="sensor"): SelectSelector(
            {
                "options": ["sensor", "paired", "fixed", "budget", "flex"],
                "translation_key": "export_mode",
                "mode": "dropdown",
            }
        ),
    }
)

EXPORT = {
    "sensor": vol.Schema(
        {
            vol.Required("export_sensor"): SENSOR,
            vol.Optional("export_forecast"): SENSOR,
        }
    ),
    "fixed": vol.Schema(
        {vol.Required("fixed_export"): number("€/kWh", 10, -10, step="any")}
    ),
    "budget": vol.Schema(
        {
            vol.Required("tax_net"): number("€/kWh", 1, step="any"),
            vol.Optional("export_meter"): SENSOR,
        }
    ),
    "flex": vol.Schema(
        {
            vol.Required("market_sensor"): SENSOR,
            vol.Required("market_includes_vat", default=True): BooleanSelector(),
            vol.Required("purchase_fee_net"): number("€/kWh", 1, step="any"),
            vol.Required("sale_fee_gross"): number("€/kWh", 1, step="any"),
        }
    ),
}


class HemsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Use the same forms for initial setup and reconfiguration."""

    MINOR_VERSION = 2

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}

    def _has_own_sensor(self, ids: list[str]) -> bool:
        registry = er.async_get(self.hass)
        return any(
            (entry := registry.async_get(entity_id)) and entry.platform == DOMAIN
            for entity_id in ids
        )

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
        if self._has_own_sensor(selected):
            return self._form("user", SOURCES, {"base": "own_sensor"}, user_input)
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
        return await self.async_step_prices()

    async def async_step_prices(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("prices", PRICES)
        if user_input.get("import_forecast") == user_input["import_sensor"]:
            return self._form(
                "prices", PRICES, {"base": "duplicate_sensor"}, user_input
            )
        if self._has_own_sensor(
            [user_input[k] for k in PRICE_INPUTS if k in user_input]
        ):
            return self._form("prices", PRICES, {"base": "own_sensor"}, user_input)
        if user_input["export_mode"] == "paired":
            return self._finish("prices", PRICES, user_input)
        # Diagnose bad source selections while the import field is still editable.
        now = dt_util.utcnow()
        try:
            read_series(user_input, self.hass.states.get, now, [], "import", "import")
            if user_input["export_mode"] == "budget":
                read_series(
                    user_input, self.hass.states.get, now, [], "import", "site_price"
                )
        except ValueError:
            return self._form(
                "prices", PRICES, {"import_sensor": "invalid_prices"}, user_input
            )
        self.settings.update(user_input)
        return await self.async_step_export()

    async def async_step_export(self, user_input=None) -> ConfigFlowResult:
        schema = EXPORT[self.settings["export_mode"]]
        if user_input is None:
            return self._form("export", schema)
        return self._finish("export", schema, user_input)

    def _finish(self, step, schema, user_input) -> ConfigFlowResult:
        data = self.settings | user_input
        ids = [data[k] for k in (*PRICE_INPUTS, "export_meter") if k in data]
        if len(set(ids)) != len(ids):
            return self._form(step, schema, {"base": "duplicate_sensor"}, user_input)
        if self._has_own_sensor(ids):
            return self._form(step, schema, {"base": "own_sensor"}, user_input)
        try:
            entity_prices(data, self.hass.states.get, dt_util.utcnow(), [])
        except ValueError:
            return self._form(step, schema, {"base": "invalid_prices"}, user_input)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data=data
            )
        return self.async_create_entry(title="HEMS", data=data)
