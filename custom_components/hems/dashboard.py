"""Expose a read-only Lovelace dashboard for the loaded HEMS entry."""

from __future__ import annotations

from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, lovelace
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import MODE_YAML
from homeassistant.components.lovelace.dashboard import LovelaceConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import cached_json_fragment, json_fragment
from homeassistant.util.hass_dict import HassKey

from . import DOMAIN
from .measurements import ENERGY

CARD_FILE = Path(__file__).parent / "frontend" / "hems-plan-card.js"
PLAN_FILES = (CARD_FILE, CARD_FILE.with_name("charging-windows.mjs"))
COMPARISON_FILES = (
    CARD_FILE.with_name("hems-comparison-card.mjs"),
    CARD_FILE.with_name("comparison.mjs"),
    CARD_FILE.with_name("comparison-history.mjs"),
)
SAVINGS_FILES = (
    CARD_FILE.with_name("hems-savings-card.mjs"),
    CARD_FILE.with_name("savings-history.mjs"),
    CARD_FILE.with_name("comparison-history.mjs"),
    CARD_FILE.with_name("savings-dispatch.mjs"),
    CARD_FILE.with_name("savings.mjs"),
)
_MODULE_ROUTES = HassKey[set[str]]("hems_module_routes")
DASHBOARD_PATH = "hems-energy"
ICON = "mdi:home-lightning-bolt"
SERIES_COLORS = {
    "teal": "#13a497",
    "blue": "#4589d4",
    "amber": "#e6a325",
    "purple": "#9671d7",
    "indigo": "#8270d2",
}


def _module_base(files: tuple[Path, ...]) -> str:
    """Version the entire module graph so relative imports share the cache key."""
    digest = sha256()
    for path in files:
        digest.update(path.name.encode())
        digest.update(sha256(path.read_bytes()).digest())
    return f"/hems-assets/{digest.hexdigest()[:16]}"


async def _async_serve_card(hass: HomeAssistant, files: tuple[Path, ...]) -> str:
    """Serve only these modules, reusing existing routes across entry reloads."""
    base = await hass.async_add_executor_job(_module_base, files)
    registered = hass.data.setdefault(_MODULE_ROUTES, set())
    if base not in registered:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(f"{base}/{path.name}", str(path), True) for path in files]
        )
        registered.add(base)
    return f"{base}/{files[0].name}"


async def async_setup_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Install a sidebar panel without writing to user dashboards or resources."""
    dashboards = hass.data[lovelace.LOVELACE_DATA].dashboards
    modules = (
        await _async_serve_card(hass, PLAN_FILES),
        await _async_serve_card(hass, COMPARISON_FILES),
        await _async_serve_card(hass, SAVINGS_FILES),
    )
    path = DASHBOARD_PATH
    suffix = 1
    while path in dashboards or frontend.async_panel_exists(hass, path):
        suffix += 1
        path = f"{DASHBOARD_PATH}-{suffix}"

    title = "HEMS"
    if any((board.config or {}).get("title") == title for board in dashboards.values()):
        title = "HEMS (managed)"
    board = HemsDashboard(hass, path, title, entry)
    owned_modules = []

    @callback
    def remove() -> None:
        if dashboards.get(path) is board:
            del dashboards[path]
            frontend.async_remove_panel(hass, path)
        for module in owned_modules:
            frontend.remove_extra_js_url(hass, module)

    try:
        for module in modules:
            if module not in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls:
                owned_modules.append(module)
                frontend.add_extra_js_url(hass, module)
        frontend.async_register_built_in_panel(
            hass,
            lovelace.DOMAIN,
            sidebar_title=title,
            sidebar_icon=ICON,
            frontend_url_path=path,
            config={"mode": board.mode},
        )
        dashboards[path] = board
        board.notify_updated()
    except Exception:
        remove()
        raise

    entry.async_on_unload(remove)


def _card_view(title: str, path: str, card: dict) -> dict:
    """Give each custom card the full width of a responsive section."""
    card["grid_options"] = {"columns": "full", "rows": "auto"}
    return {
        "title": title,
        "path": path,
        "type": "sections",
        "max_columns": 3,
        "sections": [{"type": "grid", "column_span": 3, "cards": [card]}],
    }


class HemsDashboard(LovelaceConfig):
    """Generate views on demand, including renamed HEMS sensors."""

    def __init__(
        self, hass: HomeAssistant, path: str, title: str, entry: ConfigEntry
    ) -> None:
        super().__init__(
            hass,
            path,
            {
                "title": title,
                "mode": self.mode,
                "icon": ICON,
                "show_in_sidebar": True,
                "require_admin": False,
            },
        )
        self.entry = entry

    @property
    def mode(self) -> str:
        # Use the same read-only UI as YAML dashboards. No file is written.
        return MODE_YAML

    @callback
    def notify_updated(self) -> None:
        """Invalidate the frontend's cached layout after reconfiguration."""
        self._config_updated()

    async def async_get_info(self) -> dict[str, Any]:
        return {"mode": self.mode, "views": 4}

    async def async_json(self, force: bool) -> json_fragment:
        return cached_json_fragment(await self.async_load(force))

    def _sensor(self, key: str, platform: str = DOMAIN) -> str | None:
        """Resolve registered outputs by unique ID, including name collisions."""
        entry_id = (
            self.entry.entry_id
            if platform == DOMAIN
            else self.entry.data["forecast_entry"]
        )
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", platform, f"{entry_id}_{key}"
        )
        if entity_id and not registry.async_get(entity_id).disabled:
            return entity_id
        return None

    def _charger(self) -> str:
        """Match the planner's distinction between monitoring and scheduling."""
        data = self.entry.data
        if not data.get("ev_power"):
            return "none"
        if "ev_remaining" in data or data.get("ev_target", 0) > 0:
            return "schedule"
        return "observe"

    async def async_load(self, force: bool) -> dict[str, Any]:
        """Resolve the current selections every time Lovelace requests the view."""
        if plan := self._sensor("plan"):
            card = {
                "type": "custom:hems-managed-plan-card",
                "entity": plan,
                "charger": self._charger(),
            }
        else:
            card = {
                "type": "markdown",
                "content": "Enable the HEMS Plan sensor to see the schedule.",
            }
        # Manual annual comparisons remain usable without any history or plan.
        mode = self.entry.data["export_mode"]
        tax = self.entry.data.get("tax_net")
        comparison = {
            "type": "custom:hems-comparison-card",
            "plan": plan,
            "buy": self._sensor("buy"),
            "sell": self._sensor("sell"),
            "spot": self._sensor("spot") if mode in ("budget", "flex") else None,
            "export_mode": mode,
            "tax_net": tax if type(tax) in (int, float) and isfinite(tax) else None,
        }
        # Only pass the measurements and physical limits needed for replay.
        data = self.entry.data
        savings = {
            "type": "custom:hems-savings-card",
            "buy": comparison["buy"],
            "sell": comparison["sell"],
            **{
                key: data[key]
                for key in (
                    "load_sensor",
                    "solar_sensor",
                    "solar_inverted",
                    "soc_sensor",
                    "ev_power",
                    "ev_max_kw",
                    "battery_charge_sensor",
                    "battery_discharge_sensor",
                    "capacity_kwh",
                    "reserve_pct",
                    "charge_kw",
                    "discharge_kw",
                    "grid_kw",
                    "efficiency",
                    "wear_per_kwh",
                    "curtail",
                )
                if key in data
            },
        }
        sections = self._live_sections()
        return {
            "title": "HEMS",
            "views": [
                _card_view("Plan", "plan", card),
                {
                    "title": "Live",
                    "path": "live",
                    "type": "sections",
                    "max_columns": len(sections),
                    "sections": sections,
                },
                _card_view("Compare", "compare", comparison),
                _card_view("Savings", "savings", savings),
            ],
        }

    def _tomorrow(self) -> str | None:
        """A separate daily total overrides any discoverable forecast total."""
        data = self.entry.data
        if total := data.get("solar_tomorrow_sensor"):
            return total
        if data["forecast_source"] == "forecast_solar":
            return self._sensor("energy_production_tomorrow", "forecast_solar")
        if entity := data.get("forecast_tomorrow"):
            state = self.hass.states.get(entity)
            if (
                state is not None
                and state.attributes.get("unit_of_measurement") in ENERGY
            ):
                return entity
        return None

    def _live_sections(self) -> list[dict]:
        """Keep measured values separate from the planner's simulated power."""
        data = self.entry.data
        history = "history" in self.hass.config.components
        home = _Section("Home & prices", "home-lightning-bolt", history)
        home.power(
            data["load_sensor"], "Home use", "home-lightning-bolt-outline", "teal"
        )
        home.power(
            data.get("grid_power_sensor"), "Grid power", "transmission-tower", "blue"
        )
        home.tile(self._sensor("buy"), "Import price", "cash-minus", "teal")
        estimated = data["export_mode"] in ("budget", "flex")
        home.tile(
            self._sensor("sell"),
            "Est. export" if estimated else "Export price",
            "cash-plus",
            "blue",
        )

        solar = _Section("Solar & battery", "solar-power", history)
        inverters = data["solar_sensor"]
        for index, entity in enumerate(inverters, 1):
            name = "Solar output" if len(inverters) == 1 else f"Inverter {index}"
            solar.power(entity, name, "solar-power", "amber")
        solar.tile(self._tomorrow(), "PV tomorrow", "weather-sunny", "amber")
        solar.tile(data["soc_sensor"], "Battery level", "battery", "green")
        solar.tile(
            data.get("stored_energy_sensor"), "Stored", "battery-charging", "green"
        )
        solar.power(data.get("battery_charge_sensor"), "Charge", "battery-plus", "teal")
        solar.power(
            data.get("battery_discharge_sensor"), "Discharge", "battery-minus", "purple"
        )

        sections = [home.build(), solar.build()]
        if ev_power := data.get("ev_power"):
            ev = _Section(
                "EV charger" if self._charger() == "schedule" else "EV · observe only",
                "ev-station",
                history,
            )
            ev.tile(
                data.get("ev_mode"),
                "Charger status",
                "ev-plug-type2",
                "indigo",
                full=True,
            )
            ev.power(ev_power, "Charging", "car-electric", "indigo")
            ev.tile(data.get("ev_energy"), "Session", "counter", "indigo")
            ev.tile(data.get("ev_remaining"), "Remaining", "battery-clock", "indigo")
            sections.append(ev.build())
        return sections


class _Section:
    """A responsive group of native Lovelace tiles and measured power history."""

    def __init__(self, title: str, icon: str, history: bool) -> None:
        self.history = history
        self.cards = [
            {
                "type": "heading",
                "heading": title,
                "icon": f"mdi:{icon}",
                "heading_style": "title",
            }
        ]
        self.series = []

    def tile(
        self,
        entity: str | None,
        name: str,
        icon: str,
        color: str,
        *,
        full: bool = False,
    ) -> None:
        if not entity:
            return
        # A request or remaining-energy helper may be a writable select or number.
        action = (
            "more-info" if entity.startswith(("sensor.", "binary_sensor.")) else "none"
        )
        self.cards.append(
            {
                "type": "tile",
                "entity": entity,
                "name": name,
                "icon": f"mdi:{icon}",
                "color": color,
                "grid_options": {"columns": "full" if full else 6, "rows": 1},
                "tap_action": {"action": action},
                "icon_tap_action": {"action": action},
                "hold_action": {"action": "none"},
                "icon_hold_action": {"action": "none"},
            }
        )

    def power(self, entity: str | None, name: str, icon: str, color: str) -> None:
        if entity:
            self.tile(entity, name, icon, color)
            self.series.append(
                {"entity": entity, "name": name, "color": SERIES_COLORS[color]}
            )

    def build(self) -> dict:
        tiles = [
            card for card in self.cards[1:] if card["grid_options"]["columns"] == 6
        ]
        if len(tiles) % 2:
            tiles[0]["grid_options"]["columns"] = "full"
        if self.history:
            if len(self.series) > 1:
                # Use distinct default chart colours for multiple inverters.
                colors = [line["color"] for line in self.series]
                for line in self.series:
                    if colors.count(line["color"]) > 1:
                        del line["color"]
            self.cards.append(
                {
                    "type": "history-graph",
                    "title": "Power · 24 h",
                    "hours_to_show": 24,
                    "grid_options": {"columns": "full", "rows": 5},
                    "entities": self.series,
                }
            )
        return {"type": "grid", "cards": self.cards}
