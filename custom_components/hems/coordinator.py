"""Read existing measurements, prices, forecasts and statistics. No device writes."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from math import isfinite

from aiohttp import ClientError
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_utc_time_change,
)
from homeassistant.helpers.sun import is_up
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .budget import (
    BONUS_LIMIT_KWH,
    BUDGET_URL,
    Price,
    parse_budget,
    parse_budget_sensor,
)
from .engine import HOUR, Readings, calculate, household_history, sensor_prices
from .forecast import solar_profile

_LOGGER = logging.getLogger(__name__)
POWER = {"W": 0.001, "kW": 1.0}
ENERGY = {"Wh": 0.001, "kWh": 1.0}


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
        self._profile: dict[int, float] = {}
        self._profile_hour: datetime | None = None
        self._cached_page: tuple[datetime, str] | None = None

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
            for k in ("ev_mode", "ev_power", "prices_sensor", "budget_sensor")
            if k in self.settings
        ]
        if watched:
            self.config_entry.async_on_unload(
                async_track_state_change_event(self.hass, watched, changed)
            )

    def _state(self, key: str):
        state = self.hass.states.get(self.settings[key])
        if not state or state.state in ("unknown", "unavailable"):
            raise ValueError(f"No reading for {key}")
        return state

    def _reading(self, key: str, units: dict[str, float], now: datetime) -> float:
        state = self._state(key)
        unit = state.attributes.get("unit_of_measurement")
        if unit not in units:
            raise ValueError(
                f"Unexpected unit for {key}. Expected {' or '.join(units)}"
            )
        if key in ("solar_sensor", "load_sensor", "soc_sensor") and (
            now - state.last_reported > timedelta(minutes=30)
        ):
            raise ValueError(f"Stale reading for {key}")
        value = float(state.state) * units[unit]
        if not isfinite(value) or value < 0:
            raise ValueError(f"Invalid reading for {key}")
        return value

    def _readings(self, now: datetime, warnings: list[str]) -> Readings:
        data = self.settings
        mode = self._state("ev_mode").state if data["ev_target"] > 0 else "off"
        if mode not in (
            "on",
            "off",
            "connected_charging",
            "connected_requesting",
            "connected_finished",
            "disconnected",
        ):
            raise ValueError("Unsupported EV connection state")
        active = mode in ("on", "connected_charging", "connected_requesting")
        try:
            pv = self._reading("solar_sensor", POWER, now)
        except ValueError:
            if is_up(self.hass, now):
                raise
            warnings.append(
                "Inverter offline after sunset. Current production assumed zero."
            )
            pv = 0.0
        return Readings(
            self._reading("load_sensor", POWER, now),
            pv,
            self._reading("soc_sensor", {"%": 1}, now),
            self._reading("ev_power", POWER, now) if "ev_power" in data else 0,
            active,
            self._reading("ev_energy", ENERGY, now) if active else 0,
        )

    async def _prices(self, now, warnings, exported) -> list[Price]:
        if "prices_sensor" in self.settings:
            return sensor_prices(
                self._state("prices_sensor").attributes.get("prices", []), now
            )
        if "budget_sensor" in self.settings:
            return parse_budget_sensor(
                self._state("budget_sensor").attributes,
                now,
                fee_net=self.settings["fee_net"],
                tax_net=self.settings["tax_net"],
                bonus_enabled="export_meter" in self.settings,
                exported_kwh=exported,
            )

        def parse(html):
            return parse_budget(
                html,
                now,
                fee_net=self.settings["fee_net"],
                tax_net=self.settings.get("tax_net"),
                bonus_enabled="export_meter" in self.settings,
                exported_kwh=exported,
            )

        page = self._cached_page
        if (
            not page
            or now - page[0] >= timedelta(minutes=14)
            or page[0].hour != now.hour
        ):
            try:
                async with asyncio.timeout(12):
                    async with async_get_clientsession(self.hass).get(
                        BUDGET_URL
                    ) as response:
                        response.raise_for_status()
                        html = await response.text()
                rates = await self.hass.async_add_executor_job(parse, html)
            except (ClientError, TimeoutError, ValueError):
                if not page or now - page[0] > 24 * HOUR:
                    raise
                warnings.append(
                    "Budget refresh failed. Using previously published hourly rates."
                )
            else:
                self._cached_page = (now, html)
                return rates
        # Always re-parse relative to the current hour and bonus entitlement.
        return await self.hass.async_add_executor_job(parse, page[1])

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

    async def _solar(self) -> dict[datetime, float]:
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
                    exported = self._reading("export_meter", ENERGY, now)
                except ValueError:
                    exported = BONUS_LIMIT_KWH
                    warnings.append("Export meter unavailable. ZonneBonus excluded.")
            prices = await self._prices(now, warnings, exported)
            history, solar = await asyncio.gather(self._history(now), self._solar())
            readings = self._readings(now, warnings)
            # Never serve a previous-hour recommendation if a request crossed the boundary.
            if dt_util.utcnow() >= prices[0].start + HOUR:
                raise ValueError(
                    "Price changed during refresh. Recalculating at the next update."
                )
            data = await self.hass.async_add_executor_job(
                calculate,
                self.settings,
                now,
                prices,
                readings,
                history,
                solar,
                warnings,
                exported,
            )
        except (ValueError, ClientError, TimeoutError, HomeAssistantError) as err:
            raise UpdateFailed(
                f"Cannot calculate a current shadow plan: {err}"
            ) from err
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
