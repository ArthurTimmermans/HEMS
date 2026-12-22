"""Read optional vehicle telemetry independently of the household EV request."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from sqlalchemy.exc import SQLAlchemyError

from . import VEHICLES
from .measurements import ENERGY, PERCENT, reading
from .vehicle_history import estimate_capacity

_LOGGER = logging.getLogger(__name__)


def _samples(states, units):
    """Preserve outages and invalid units to keep separate charges separate."""
    for state in states:
        try:
            value = reading(state, "car history", units)
        except (ValueError, TypeError):
            value = None
        yield state.last_updated.timestamp(), value


def _learn(hass, now, profiles):
    """Read only the selected vehicle pairs, in the Recorder executor."""
    sensors = [
        car[key] for car in profiles.values() for key in ("soc_sensor", "energy_sensor")
    ]
    rows = get_significant_states(
        hass, now - timedelta(days=30), now, sensors, include_start_time_state=False
    )
    return {
        key: estimate_capacity(
            list(_samples(rows.get(car["soc_sensor"], []), PERCENT)),
            list(_samples(rows.get(car["energy_sensor"], []), ENERGY)),
            efficiency=car["efficiency_pct"] / 100 if car["energy_at_wall"] else 1.0,
        )
        for key, car in profiles.items()
    }


class VehicleProfiles:
    """Expose car estimates only to the Plan card. Never write vehicle data."""

    def __init__(self, hass: HomeAssistant, settings) -> None:
        self.hass = hass
        self.cars = {key: settings[key] for key in VEHICLES if key in settings}
        self.charger_kw = settings.get("ev_max_kw", 43)
        self._hour = None
        self._estimates = {}

    def listeners(self) -> list[str]:
        # Energy counters are historical inputs only. Do not recalculate the
        # whole house plan for every fraction of a kWh delivered to a car.
        return [
            car[key]
            for car in self.cars.values()
            for key in ("soc_sensor", "target_sensor", "capacity_sensor")
            if key in car
        ]

    async def refresh_history(self, now: datetime) -> None:
        hour = now.replace(minute=0, second=0, microsecond=0)
        if self._hour == hour or "recorder" not in self.hass.config.components:
            return
        selected = {
            key: car for key, car in self.cars.items() if "energy_sensor" in car
        }
        if not selected:
            return
        self._hour = hour
        try:
            async with asyncio.timeout(8):
                self._estimates = await get_instance(self.hass).async_add_executor_job(
                    _learn, self.hass, now, selected
                )
        except (TimeoutError, HomeAssistantError, SQLAlchemyError, ValueError):
            # Leave the main plan available when the optional history is offline.
            self._estimates = {}
            _LOGGER.debug("Could not read car charging history", exc_info=True)

    def _value(self, car, field, now, warnings):
        if field not in car:
            return None
        state = self.hass.states.get(car[field])
        try:
            if field == "capacity_sensor":
                capacity = reading(state, field, ENERGY)
                if 5 <= capacity <= 200:
                    return capacity
            elif (level := reading(state, field, PERCENT)) <= 100:
                if field == "soc_sensor":
                    age = now - state.last_reported
                    if age > timedelta(hours=24):
                        warnings.append("Charge reading is over a day old.")
                        return None
                    if age > timedelta(hours=1):
                        warnings.append(
                            "Check the charge level. Last report is over an hour old."
                        )
                return level
        except (ValueError, TypeError):
            pass
        warnings.append(
            {
                "soc_sensor": "Charge reading unavailable.",
                "target_sensor": "Charge limit unavailable. Using the profile target.",
                "capacity_sensor": "Usable capacity sensor unavailable.",
            }[field]
        )
        return None

    def snapshot(self, now: datetime) -> list[dict]:
        result = []
        for key, car in self.cars.items():
            warnings = []
            level = self._value(car, "soc_sensor", now, warnings)
            target = self._value(car, "target_sensor", now, warnings)
            capacity = self._value(car, "capacity_sensor", now, warnings)
            estimate, samples = self._estimates.get(key, (None, 0))
            source = "sensor"
            if capacity is None:
                if estimate is not None:
                    capacity, source = estimate, "history"
                else:
                    capacity = car.get("capacity_kwh")
                    source = "manual" if capacity is not None else "unknown"
                    if "energy_sensor" in car:
                        warnings.append(
                            "Capacity learning needs two consistent charging sessions."
                        )
            result.append(
                {
                    "name": car.get("name", f"Car {key[-1]}"),
                    "soc_pct": level,
                    "target_pct": target if target is not None else car["target_pct"],
                    "capacity_kwh": capacity,
                    "source": source,
                    "samples": samples,
                    "max_kw": min(car["max_kw"], self.charger_kw),
                    "efficiency_pct": car["efficiency_pct"],
                    "warning": " ".join(warnings) or None,
                }
            )
        return result
