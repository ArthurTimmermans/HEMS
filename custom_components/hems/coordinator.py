"""Read existing measurements, prices, forecasts and statistics. No device writes."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from math import isfinite

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_utc_time_change,
)
from homeassistant.helpers.sun import is_up
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .budget import BONUS_LIMIT_KWH
from .engine import HOUR, Readings, calculate, household_history
from .forecast import solar_profile
from .measurements import (
    ENERGY,
    FORECAST_INPUTS,
    LIMITS,
    POWER,
    available,
    battery_percent,
    reading,
    solar_series,
)
from .prices import PRICE_INPUTS, entity_prices
from .vehicles import VehicleProfiles

_LOGGER = logging.getLogger(__name__)
EV_INPUTS = ("ev_mode", "ev_power", "ev_energy", "ev_remaining")


def _charging(state) -> bool | None:
    """Detect start, stop and outages without replanning on every watt."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value > 0 if isfinite(value) and value >= 0 else None


class HemsCoordinator(DataUpdateCoordinator[tuple[str, dict]]):
    """Refresh on Dutch tariff boundaries and on changes to charging status."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry)
        self.settings = entry.data
        self.vehicles = VehicleProfiles(hass, self.settings)
        self._profile: dict[int, float] = {}
        self._profile_hour: datetime | None = None

    @callback
    def start_listeners(self) -> None:
        async def tick(_now):
            await self.async_refresh()

        async def changed(event):
            if event.data["entity_id"] == self.settings.get("ev_power"):
                if _charging(event.data.get("old_state")) == _charging(
                    event.data.get("new_state")
                ):
                    return
            await self.async_request_refresh()

        self.config_entry.async_on_unload(
            async_track_utc_time_change(
                self.hass, tick, minute=[0, 15, 30, 45], second=0
            )
        )
        watched = [
            self.settings[k]
            for k in (*EV_INPUTS, *FORECAST_INPUTS, *LIMITS, *PRICE_INPUTS)
            if k in self.settings
        ]
        watched.extend(self.vehicles.listeners())
        if watched:
            self.config_entry.async_on_unload(
                async_track_state_change_event(self.hass, watched, changed)
            )

    def _state(self, key: str):
        return self.hass.states.get(self.settings[key])

    def _production(self, now: datetime, warnings: list[str]) -> float:
        pv = 0.0
        for entity_id in self.settings["solar_sensor"]:
            try:
                pv += reading(
                    self.hass.states.get(entity_id),
                    "solar_sensor",
                    POWER,
                    now=now,
                    inverted=self.settings["solar_inverted"],
                )
            except ValueError:
                if is_up(self.hass, now):
                    raise
                message = "Missing inverter readings after sunset are treated as zero."
                if message not in warnings:
                    warnings.append(message)
        return pv

    def _readings(self, now: datetime, warnings: list[str]) -> Readings:
        data = self.settings
        active = False
        if "ev_remaining" in data or data.get("ev_target", 0) > 0:
            mode = self._state("ev_mode")
            if not available(mode):
                raise ValueError("No EV charging request state")
            active = mode.state in data["ev_active_states"]
        return Readings(
            load_kw=reading(self._state("load_sensor"), "load_sensor", POWER, now=now),
            solar_kw=self._production(now, warnings),
            soc_pct=battery_percent(
                self._state("soc_sensor"), data["capacity_kwh"], now
            ),
            ev_kw=reading(self._state("ev_power"), "ev_power", POWER)
            if "ev_power" in data
            else 0,
            connected=active,
            session_kwh=reading(self._state("ev_energy"), "ev_energy", ENERGY)
            if active and "ev_energy" in data
            else 0,
        )

    def _planning_settings(self, readings: Readings, warnings: list[str]) -> dict:
        """Apply live constraints to a single plan, preserving configured maxima."""
        settings = dict(self.settings)
        if readings.connected and "ev_remaining" in settings:
            # Remaining demand is already net of any energy delivered.
            settings["ev_target"] = reading(
                self._state("ev_remaining"), "ev_remaining", ENERGY
            )
        for key, limit in LIMITS.items():
            if key not in settings:
                continue
            try:
                settings[limit] = min(
                    settings[limit], reading(self._state(key), key, POWER)
                )
            except ValueError:
                settings[limit] = 0.0
                action = "charging" if limit == "charge_kw" else "discharging"
                warnings.append(
                    f"Battery limit unavailable. No battery {action} planned."
                )
        return settings

    async def _history(self, now: datetime) -> dict[int, float]:
        if "recorder" not in self.hass.config.components:
            return {}
        hour = now.replace(minute=0, second=0, microsecond=0)
        if self._profile_hour == hour:
            return self._profile
        load = self.settings["load_sensor"]
        ev = self.settings.get("ev_power")
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            hour - timedelta(days=28),
            hour,
            {load, ev} if ev else {load},
            "hour",
            {"power": "kW"},
            {"mean"},
        )
        self._profile = household_history(rows, load, ev, now)
        self._profile_hour = hour
        return self._profile

    async def _solar(self, warnings: list[str]) -> dict[datetime, float]:
        if self.settings["forecast_source"] == "none":
            return {}
        if self.settings["forecast_source"] == "entity":
            solar = {}
            for key in FORECAST_INPUTS:
                if key not in self.settings:
                    continue
                series = solar_series(self._state(key), self.settings)
                if not series:
                    label = "Tomorrow’s" if key == "forecast_tomorrow" else "Primary"
                    warnings.append(f"{label} solar forecast unavailable or invalid.")
                # Separate tomorrow data only fills gaps in the primary series.
                solar = series | solar
            return solar
        try:
            async with asyncio.timeout(10):
                data = await self.hass.services.async_call(
                    "forecast_solar",
                    "get_forecast",
                    {
                        "config_entry": self.settings["forecast_entry"],
                        "resolution": "hourly",
                    },
                    blocking=True,
                    return_response=True,
                )
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.debug("Could not read the solar forecast: %s", err)
            return {}
        return solar_profile(data or {})

    async def _async_update_data(self) -> tuple[str, dict]:
        now = dt_util.utcnow()
        warnings = []
        try:
            exported = 0.0
            if "export_meter" in self.settings:
                try:
                    exported = reading(
                        self._state("export_meter"), "export_meter", ENERGY
                    )
                except ValueError:
                    exported = BONUS_LIMIT_KWH
                    warnings.append("Export meter unavailable. ZonneBonus excluded.")
            prices = entity_prices(
                self.settings, self.hass.states.get, now, warnings, exported
            )
            history, solar, _ = await asyncio.gather(
                self._history(now),
                self._solar(warnings),
                self.vehicles.refresh_history(now),
            )
            readings = self._readings(now, warnings)
            # Never serve a previous-hour recommendation if a request crossed the boundary.
            if dt_util.utcnow() >= prices[0].start + HOUR:
                raise ValueError(
                    "Price changed during refresh. Recalculating at the next update."
                )
            data = await self.hass.async_add_executor_job(
                calculate,
                self._planning_settings(readings, warnings),
                now,
                prices,
                readings,
                history,
                solar,
                warnings,
                exported,
            )
        except (ValueError, TimeoutError, HomeAssistantError) as err:
            raise UpdateFailed(
                f"Cannot calculate a current shadow plan: {err}"
            ) from err
        if self.vehicles.cars:
            data[1]["vehicles"] = self.vehicles.snapshot(now)
        step = data[1]["steps"][0]
        _LOGGER.info(
            "Shadow plan: %s. Import %.4f, export %.4f EUR/kWh. Grid %+.2f kW, battery %+.2f kW, EV %.2f kW",
            data[0],
            step["buy"],
            step["sell"],
            step["grid_kw"],
            step["battery_kw"],
            step["ev_kw"],
        )
        return data
