"""Configure household measurements separately from equipment and rates."""

from math import inf, isfinite
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    EntitySelector,
    NumberSelector,
    SelectSelector,
    TextSelector,
    TimeSelector,
)
from homeassistant.util import dt as dt_util

from . import CONFIG_MINOR_VERSION, DOMAIN, VEHICLES
from .measurements import (
    CHARGE,
    ENERGY,
    FORECAST_INPUTS,
    LIMITS,
    PERCENT,
    POWER,
    UNAVAILABLE,
    available,
    battery_percent,
    reading,
    solar_series,
)
from .planner import Config
from .prices import PRICE_INPUTS, entity_prices, read_series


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


NUMERIC_DOMAINS = ["sensor", "number", "input_number"]
SENSOR = EntitySelector({"filter": {"domain": "sensor"}})
NUMERIC = EntitySelector({"filter": {"domain": NUMERIC_DOMAINS}})
DASHBOARD_SENSORS = {
    "grid_power_sensor": (POWER, "invalid_power"),
    "battery_charge_sensor": (POWER, "invalid_power"),
    "battery_discharge_sensor": (POWER, "invalid_power"),
    "stored_energy_sensor": (ENERGY, "invalid_energy"),
    "solar_tomorrow_sensor": (ENERGY, "invalid_energy"),
}
VEHICLE_SENSORS = {
    "soc_sensor": (PERCENT, 0, 100, "invalid_vehicle_pct"),
    "target_sensor": (PERCENT, 0, 100, "invalid_vehicle_pct"),
    "capacity_sensor": (ENERGY, 5, 200, "invalid_vehicle_capacity"),
    "energy_sensor": (ENERGY, 0, inf, "invalid_vehicle_energy"),
}
VEHICLE = vol.Schema(
    {
        vol.Optional("name"): TextSelector(),
        vol.Optional("soc_sensor"): NUMERIC,
        vol.Optional("target_sensor"): NUMERIC,
        vol.Required("target_pct", default=80): number("%", 100, step=1),
        vol.Optional("capacity_sensor"): SENSOR,
        vol.Optional("capacity_kwh"): number("kWh", 200, 5),
        vol.Optional("energy_sensor"): SENSOR,
        vol.Required("energy_at_wall", default=False): BooleanSelector(),
        vol.Required("efficiency_pct", default=90): number("%", 100, 50, step=1),
        vol.Required("max_kw", default=11): number("kW", 43, 0.1),
    }
)
SOURCES = vol.Schema(
    {
        vol.Required("load_sensor"): SENSOR,
        vol.Required("solar_sensor"): EntitySelector(
            {"filter": {"domain": "sensor"}, "multiple": True}
        ),
        vol.Required("solar_inverted", default=False): BooleanSelector(),
        vol.Required("soc_sensor"): SENSOR,
        vol.Required("forecast_source", default="entity"): SelectSelector(
            {
                "options": ["entity", "forecast_solar", "none"],
                "translation_key": "forecast_source",
                "mode": "dropdown",
            }
        ),
        vol.Optional("ev_power"): SENSOR,
        vol.Optional("ev_mode"): EntitySelector(
            {
                "filter": {
                    "domain": [
                        "sensor",
                        "binary_sensor",
                        "select",
                        "input_select",
                        "input_boolean",
                    ]
                }
            }
        ),
        vol.Optional("ev_energy"): SENSOR,
        vol.Optional("ev_remaining"): NUMERIC,
        vol.Optional("dashboard", default={}): section(
            vol.Schema({vol.Optional(key): SENSOR for key in DASHBOARD_SENSORS}),
            {"collapsed": True},
        ),
        **{
            vol.Optional(key, default={}): section(VEHICLE, {"collapsed": True})
            for key in VEHICLES
        },
    }
)
FORECAST = {
    "entity": vol.Schema(
        {
            vol.Required("forecast_sensor"): SENSOR,
            vol.Optional("forecast_tomorrow"): SENSOR,
            vol.Optional("forecast_attribute"): TextSelector(),
            vol.Required("forecast_unit", default="kW"): SelectSelector(
                {"options": [*POWER, *ENERGY], "mode": "dropdown"}
            ),
        }
    ),
    "forecast_solar": vol.Schema(
        {
            vol.Required("forecast_entry"): ConfigEntrySelector(
                {"integration": "forecast_solar"}
            )
        }
    ),
}
MEASUREMENTS = {
    "load_sensor": (POWER, "invalid_power"),
    "solar_sensor": (POWER, "invalid_power"),
    "soc_sensor": (CHARGE, "invalid_soc"),
    "ev_power": (POWER, "invalid_power"),
    "ev_energy": (ENERGY, "invalid_energy"),
    "ev_remaining": (ENERGY, "invalid_energy"),
    **DASHBOARD_SENSORS,
    **{key: (POWER, "invalid_power") for key in LIMITS},
}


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
        vol.Optional("charge_limit_sensor"): NUMERIC,
        vol.Optional("discharge_limit_sensor"): NUMERIC,
        vol.Required("efficiency", default=DEFAULTS.efficiency): number("", 1, 0.1),
        vol.Required("wear_per_kwh", default=DEFAULTS.wear_per_kwh): number(
            "€/kWh", 1, step=0.001
        ),
        vol.Required("grid_kw", default=DEFAULTS.grid_kw): number("kW", 100, 0.1),
        vol.Required("curtail", default=True): BooleanSelector(),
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

    MINOR_VERSION = CONFIG_MINOR_VERSION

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
            if step == "user":
                existing["dashboard"] = {
                    key: existing[key] for key in DASHBOARD_SENSORS if key in existing
                }
            if step == "charger" and self.settings["ev_mode"] != existing.get(
                "ev_mode"
            ):
                existing.pop("ev_active_states", None)
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                schema, existing | (values or {})
            ),
            errors=errors or {},
        )

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self.async_step_user(user_input)

    def _vehicle_error(self, profile: dict) -> str | None:
        """Check readings when available, allowing sleeping vehicles at setup."""
        if "energy_sensor" in profile and "soc_sensor" not in profile:
            return "missing_vehicle_soc"
        for key in ("target_pct", "capacity_kwh", "efficiency_pct", "max_kw"):
            if key in profile and not isfinite(profile[key]):
                return "invalid_vehicle_number"
        for key, (units, low, high, error) in VEHICLE_SENSORS.items():
            if key not in profile:
                continue
            entity_id = profile[key]
            domains = NUMERIC_DOMAINS if units is PERCENT else ("sensor",)
            if entity_id.partition(".")[0] not in domains:
                return error
            state = self.hass.states.get(entity_id)
            if not available(state):
                continue
            try:
                if not low <= reading(state, key, units) <= high:
                    return error
            except ValueError:
                return error
        return None

    def _measurement_errors(self, data: dict) -> dict[str, str]:
        """Validate units directly, including sensors without a device class."""
        # Include earlier selections in duplicate checks, but only validate
        # readings that are editable on this step.
        selected = self.settings | data
        ids = []
        errors = {}
        names = set()
        for key in VEHICLES:
            if key not in selected:
                continue
            profile = selected[key]
            if name := profile.get("name"):
                if name.casefold() in names:
                    return {"base": "duplicate_vehicle"}
                names.add(name.casefold())
            ids.extend(profile[k] for k in VEHICLE_SENSORS if k in profile)
            if key in data and (error := self._vehicle_error(profile)):
                errors[key] = error
        for key in (*MEASUREMENTS, "ev_mode"):
            if key not in selected:
                continue
            entities = selected[key] if key == "solar_sensor" else [selected[key]]
            ids.extend(entities)
            if key not in data or key == "ev_mode":
                continue
            units, error = MEASUREMENTS[key]
            if not entities:
                errors[key] = error
            for entity_id in entities:
                state = self.hass.states.get(entity_id)
                # A sleeping inverter or disconnected car may have no reading yet.
                if not available(state):
                    continue
                try:
                    inverted = key == "solar_sensor" and data["solar_inverted"]
                    if key in DASHBOARD_SENSORS and units is POWER:
                        # Validate the magnitude. Live displays the original sign.
                        inverted = float(state.state) < 0
                    value = reading(state, key, units, inverted=inverted)
                    if (
                        key == "soc_sensor"
                        and state.attributes["unit_of_measurement"] == "%"
                        and value > 100
                    ):
                        errors[key] = error
                except ValueError:
                    errors["dashboard" if key in DASHBOARD_SENSORS else key] = error
        if len(set(ids)) != len(ids):
            return {"base": "duplicate_sensor"}
        if self._has_own_sensor(ids):
            return {"base": "own_sensor"}
        return errors

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("user", SOURCES)
        energy = {"ev_energy", "ev_remaining"}.intersection(user_input)
        if (energy or "ev_mode" in user_input) and (
            len(energy) != 1
            or "ev_power" not in user_input
            or "ev_mode" not in user_input
        ):
            return self._form("user", SOURCES, {"base": "missing_ev"}, user_input)
        measurements = dict(user_input)
        measurements.update(measurements.pop("dashboard", {}))
        for key in VEHICLES:
            # Default limits alone do not create a vehicle. Rebuild the profiles
            # from the submitted form so cleared selections stay removed.
            profile = dict(measurements.pop(key, {}))
            if name := profile.pop("name", "").strip():
                profile["name"] = name
            if profile.keys() & {"name", "capacity_kwh", *VEHICLE_SENSORS}:
                measurements[key] = profile
        if errors := self._measurement_errors(measurements):
            return self._form("user", SOURCES, errors, user_input)
        self.settings = measurements
        if self.settings["forecast_source"] == "none":
            return await self.async_step_equipment()
        return await self.async_step_forecast()

    async def async_step_forecast(self, user_input=None) -> ConfigFlowResult:
        schema = FORECAST[self.settings["forecast_source"]]
        if user_input is None:
            return self._form("forecast", schema)
        ids = [user_input[key] for key in FORECAST_INPUTS if key in user_input]
        if len(set(ids)) != len(ids):
            return self._form(
                "forecast", schema, {"base": "duplicate_sensor"}, user_input
            )
        if self._has_own_sensor(ids):
            return self._form("forecast", schema, {"base": "own_sensor"}, user_input)
        for key in FORECAST_INPUTS:
            if key not in user_input:
                continue
            state = self.hass.states.get(user_input[key])
            if key == "forecast_tomorrow" and not available(state):
                continue
            if not solar_series(state, user_input):
                return self._form(
                    "forecast", schema, {key: "invalid_forecast"}, user_input
                )
        self.settings.update(user_input)
        return await self.async_step_equipment()

    async def async_step_equipment(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._form("equipment", EQUIPMENT)
        if errors := self._measurement_errors(user_input):
            return self._form("equipment", EQUIPMENT, errors, user_input)
        state = self.hass.states.get(self.settings["soc_sensor"])
        if available(state) and state.attributes.get("unit_of_measurement") in ENERGY:
            try:
                battery_percent(state, user_input["capacity_kwh"])
            except ValueError:
                return self._form(
                    "equipment",
                    EQUIPMENT,
                    {"capacity_kwh": "invalid_capacity"},
                    user_input,
                )
        self.settings.update(user_input)
        if "ev_mode" in self.settings:
            return await self.async_step_charger()
        return await self.async_step_prices()

    def _charger_schema(self) -> vol.Schema:
        """Suggest the integration's own raw states, allowing custom strings."""
        mode = self.settings["ev_mode"]
        state = self.hass.states.get(mode)
        binary = mode.startswith(("binary_sensor.", "input_boolean."))
        options = ["on", "off"] if binary else []
        if not binary and state:
            choices = state.attributes.get("options")
            if isinstance(choices, (list, tuple)):
                options = [
                    value
                    for value in choices
                    if isinstance(value, str) and value not in UNAVAILABLE
                ]
            if available(state) and state.state not in options:
                options.append(state.state)
        fields = {
            vol.Required(
                "ev_active_states", default=["on"] if binary else vol.UNDEFINED
            ): SelectSelector(
                {
                    "options": options,
                    "mode": "dropdown",
                    "multiple": True,
                    "custom_value": not binary,
                }
            )
        }
        if "ev_energy" in self.settings:
            fields[vol.Required("ev_target", default=0)] = number("kWh", 200, step=0.1)
        fields[vol.Required("ev_max_kw", default=11)] = number("kW", 43, 0.1)
        fields[vol.Required("ready_by", default="07:00:00")] = TimeSelector()
        return vol.Schema(fields)

    async def async_step_charger(self, user_input=None) -> ConfigFlowResult:
        schema = self._charger_schema()
        if user_input is None:
            return self._form("charger", schema)
        states = user_input["ev_active_states"]
        if not states or any(
            not value.strip() or value in UNAVAILABLE for value in states
        ):
            return self._form(
                "charger", schema, {"ev_active_states": "invalid_ev_states"}, user_input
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
