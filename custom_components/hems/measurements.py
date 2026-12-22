"""Normalise readings from the selected Home Assistant entities."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from math import isfinite
from typing import TypeGuard

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State

from .forecast import entity_solar

POWER = {"W": 0.001, "kW": 1.0}
ENERGY = {"Wh": 0.001, "kWh": 1.0}
PERCENT = {"%": 1.0}
CHARGE = {**PERCENT, **ENERGY}
LIMITS = {"charge_limit_sensor": "charge_kw", "discharge_limit_sensor": "discharge_kw"}
FORECAST_INPUTS = ("forecast_sensor", "forecast_tomorrow")
UNAVAILABLE = (STATE_UNKNOWN, STATE_UNAVAILABLE)


def available(state: State | None) -> TypeGuard[State]:
    return state is not None and state.state not in UNAVAILABLE


def reading(
    state: State | None,
    key: str,
    units: dict[str, float],
    *,
    now: datetime | None = None,
    inverted: bool = False,
) -> float:
    """Convert to kW, kWh or percent. Require fresh data for live measurements."""
    if not available(state):
        raise ValueError(f"No reading for {key}")
    unit = state.attributes.get("unit_of_measurement")
    if unit not in units:
        raise ValueError(f"Unexpected unit for {key}. Expected {' or '.join(units)}")
    if now is not None and now - state.last_reported > timedelta(minutes=30):
        raise ValueError(f"Stale reading for {key}")
    value = float(state.state) * units[unit]
    if inverted:
        value = -value
    if not isfinite(value) or value < 0:
        raise ValueError(f"Invalid reading for {key}")
    return value


def battery_percent(
    state: State | None, capacity: float, now: datetime | None = None
) -> float:
    """Stored energy and configured capacity must describe the same battery."""
    level = reading(state, "soc_sensor", CHARGE, now=now)
    if state is not None and state.attributes["unit_of_measurement"] != "%":
        level = level / capacity * 100
    # Converting 4600 Wh against 4.60 kWh can yield slightly over 100%.
    if level > 100 + 1e-9:
        raise ValueError("Battery level exceeds the configured capacity")
    return min(level, 100.0)


def solar_series(state: State | None, settings: Mapping) -> dict[datetime, float]:
    if not available(state):
        return {}
    return entity_solar(
        state.attributes,
        settings.get("forecast_attribute", ""),
        settings.get("forecast_unit", "kW"),
    )
