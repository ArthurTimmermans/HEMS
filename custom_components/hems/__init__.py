"""A read-only Home Assistant energy planner."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "hems"
PLATFORMS = ["sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Start the planner. Keep the pure planning modules usable outside HA."""
    module = await hass.async_add_import_executor_job(
        import_module, ".coordinator", __package__
    )
    coordinator = module.HemsCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await coordinator.async_config_entry_first_refresh()
    coordinator.start_listeners()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the sensors and their listeners."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
