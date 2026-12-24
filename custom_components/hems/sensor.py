"""Read-only recommendations. Recorder logs decisions but excludes full schedules."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN
from .coordinator import HemsCoordinator

PARALLEL_UPDATES = 0

SENSORS = (
    SensorEntityDescription(key="plan", name="Plan", icon="mdi:calendar-clock"),
    SensorEntityDescription(
        key="buy",
        name="Import price",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        icon="mdi:transmission-tower-import",
        suggested_display_precision=4,
    ),
    SensorEntityDescription(
        key="sell",
        name="Export price",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        icon="mdi:transmission-tower-export",
        suggested_display_precision=4,
    ),
    SensorEntityDescription(
        key="spot",
        name="Net spot price",
        native_unit_of_measurement="EUR/kWh",
        icon="mdi:chart-line",
        suggested_display_precision=6,
    ),
    SensorEntityDescription(
        key="savings",
        name="Projected savings",
        native_unit_of_measurement="EUR",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
    ),
    SensorEntityDescription(
        key="unmet_kwh",
        name="Unscheduled EV energy",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
    ),
    *(
        SensorEntityDescription(
            key=key,
            name=name,
            native_unit_of_measurement="kW",
            device_class=SensorDeviceClass.POWER,
            suggested_display_precision=2,
        )
        for key, name in (
            ("battery_kw", "Planned battery power"),
            ("ev_kw", "Planned EV power"),
            ("pv_kw", "Planned solar power"),
            ("grid_kw", "Planned grid power"),
            ("solar_kw", "Expected solar power"),
            ("load_kw", "Expected household power"),
        )
    ),
)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        HemsSensor(entry.runtime_data, description)
        for description in SENSORS
        if description.key != "spot"
        or entry.data.get("export_mode") in ("budget", "flex")
    )


class HemsSensor(CoordinatorEntity[HemsCoordinator], SensorEntity):
    """Project one field of a common snapshot."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"steps", "vehicles"})

    def __init__(
        self, coordinator: HemsCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            entry_type=DeviceEntryType.SERVICE,
            name="HEMS",
        )

    @property
    def native_value(self):
        title, data = self.coordinator.data
        key = self.entity_description.key
        if key == "plan":
            return title
        if key == "savings":
            return round(data["baseline"] - data["cost"], 5)
        if key == "unmet_kwh":
            return data[key]
        if key == "spot":
            return data["steps"][0].get("spot")
        return data["steps"][0][key]

    @property
    def extra_state_attributes(self):
        if self.entity_description.key == "plan":
            return self.coordinator.data[1]
        return None
