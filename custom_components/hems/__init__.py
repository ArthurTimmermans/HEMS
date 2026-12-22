"""A read-only Home Assistant energy planner."""

from __future__ import annotations

import logging
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "hems"
VEHICLES = ("vehicle_1", "vehicle_2")
CONFIG_MINOR_VERSION = 3
PLATFORMS = ["sensor"]
_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Preserve existing entity mappings. A former web source needs user selection."""
    if entry.version != 1 or entry.minor_version >= CONFIG_MINOR_VERSION:
        return
    data = dict(entry.data)
    if entry.minor_version == 1:
        if old := data.pop("prices_sensor", None):
            data.update(import_sensor=old, export_mode="paired")
        elif old := data.pop("budget_sensor", None):
            data.update(import_sensor=old, export_mode="budget")
        data.pop("fee_net", None)

    # Through 0.2 the setup accepted one inverter and a Forecast.Solar entry.
    data.update(
        forecast_source="forecast_solar",
        solar_sensor=[data["solar_sensor"]],
        solar_inverted=False,
    )
    if mode := data.get("ev_mode"):
        data["ev_active_states"] = (
            ["on"]
            if mode.startswith("binary_sensor.")
            else ["on", "connected_charging", "connected_requesting"]
        )
    hass.config_entries.async_update_entry(
        entry, data=data, minor_version=CONFIG_MINOR_VERSION
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Start the planner. Keep the pure planning modules usable outside HA."""
    if "import_sensor" not in entry.data:
        from homeassistant.exceptions import ConfigEntryError

        raise ConfigEntryError(
            "Direct web pricing has been removed. Reconfigure HEMS to select price entities."
        )
    module = await hass.async_add_import_executor_job(
        import_module, ".coordinator", __package__
    )
    coordinator = module.HemsCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await coordinator.async_config_entry_first_refresh()
    coordinator.start_listeners()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if "frontend" in hass.config.components and not (
        hass.config.safe_mode or hass.config.recovery_mode
    ):
        # Lovelace is optional. A frontend API change must never stop planning.
        try:
            dashboard = await hass.async_add_import_executor_job(
                import_module, ".dashboard", __package__
            )
            await dashboard.async_setup_dashboard(hass, entry)
        except Exception:
            _LOGGER.exception("Could not register the HEMS dashboard")


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the sensors and their listeners."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
