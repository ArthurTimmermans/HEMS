"""Verify optional car advice profiles through the offline Home Assistant flow."""

import pytest
from homeassistant.data_entry_flow import InvalidData
from test_homeassistant import NOW, SOURCES, STARTS, _configure, _measurements, _price
from test_homeassistant import hass as hass


@pytest.mark.asyncio
async def test_vehicle_profiles_and_reconfiguration(hass):
    """Keep vehicle measurements separate from the home battery and EV schedule."""
    _measurements(hass)
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    _price(
        hass,
        "sensor.rates",
        0.30,
        prices=[{"start": STARTS[0], "buy": 0.30, "sell": 0.05}],
    )
    for entity, value, unit in (
        ("input_number.car_soc", "45", "%"),
        ("number.car_limit", "90", "%"),
        ("sensor.usable", "64000", "Wh"),
        ("sensor.added", "2134", "kWh"),
    ):
        hass.states.async_set(
            entity,
            value,
            {"unit_of_measurement": unit},
            timestamp=NOW.timestamp() - 86400,
        )
    vehicle = {
        "soc_sensor": "input_number.car_soc",
        "target_sensor": "number.car_limit",
        "target_pct": 85,
        "capacity_sensor": "sensor.usable",
        "capacity_kwh": 65,
        "energy_sensor": "sensor.added",
        "energy_at_wall": True,
        "efficiency_pct": 95,
        "max_kw": 7.4,
    }
    manual = {"name": "  Manual  ", "capacity_kwh": 47.5}
    entry = await _configure(
        hass, prices, sources=SOURCES | {"vehicle_1": vehicle, "vehicle_2": manual}
    )
    assert entry.data["vehicle_1"] == vehicle
    assert entry.data["vehicle_2"] == {
        "name": "Manual",
        "capacity_kwh": 47.5,
        "target_pct": 80,
        "energy_at_wall": False,
        "efficiency_pct": 90,
        "max_kw": 11,
    }
    assert entry.data["soc_sensor"] == SOURCES["soc_sensor"]
    assert "ev_mode" not in entry.data
    assert all(
        step["ev_kw"] == 0
        for step in hass.states.get("sensor.hems_plan").attributes["steps"]
    )

    flow = hass.config_entries.flow
    form = await flow.async_init(
        "hems", context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    for key in ("vehicle_1", "vehicle_2"):
        section = form["data_schema"].schema[key]
        assert section.options["collapsed"]
        assert {
            field.schema: field.description["suggested_value"]
            for field in section.schema.schema
            if field.description
        } == entry.data[key]
    invalid = await flow.async_configure(
        form["flow_id"], SOURCES | {"vehicle_2": {"soc_sensor": "sensor.hems_plan"}}
    )
    assert invalid["errors"] == {"base": "own_sensor"}
    flow.async_abort(form["flow_id"])
    cleared = {"vehicle_1": {"name": " ", "max_kw": 7.4}, "vehicle_2": {}}
    await _configure(hass, prices, sources=SOURCES | cleared, reconfigure=entry)
    assert {"vehicle_1", "vehicle_2"}.isdisjoint(entry.data)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_vehicle_inputs_are_independent(hass):
    """Do not learn from a shared meter or confuse two cars."""
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    key = form["flow_id"]
    charger = {
        "ev_power": "sensor.power",
        "ev_mode": "binary_sensor.connected",
        "ev_energy": "sensor.session",
    }
    car = {"soc_sensor": "sensor.car", "energy_sensor": "sensor.counter"}
    for inputs, expected in (
        (
            {"vehicle_1": {"name": "One"}, "vehicle_2": {"name": " one "}},
            "duplicate_vehicle",
        ),
        (
            {"vehicle_1": car, "vehicle_2": {"soc_sensor": "sensor.car"}},
            "duplicate_sensor",
        ),
        (
            {"vehicle_1": car, "vehicle_2": car | {"soc_sensor": "sensor.other"}},
            "duplicate_sensor",
        ),
        ({"vehicle_1": {"soc_sensor": SOURCES["soc_sensor"]}}, "duplicate_sensor"),
        (
            charger | {"vehicle_1": car | {"energy_sensor": "sensor.session"}},
            "duplicate_sensor",
        ),
    ):
        result = await flow.async_configure(key, SOURCES | inputs)
        assert result["errors"] == {"base": expected}

    hass.states.async_set("sensor.car", "unavailable")
    form = await flow.async_configure(
        key,
        SOURCES
        | charger
        | {"vehicle_1": car, "vehicle_2": {"soc_sensor": "sensor.other"}},
    )
    assert form["step_id"] == "forecast"
    await flow.async_configure(key, {"forecast_entry": "forecast_id"})
    form = await flow.async_configure(key, {})
    assert form["step_id"] == "charger"
    assert "ev_target" in form["data_schema"].schema
    flow.async_abort(key)


@pytest.mark.asyncio
async def test_vehicle_readings_and_limits(hass):
    """Validate units and ranges only for the selected vehicle."""
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    key = form["flow_id"]
    form = await flow.async_configure(
        key, SOURCES | {"vehicle_2": {"energy_sensor": "sensor.added"}}
    )
    assert form["errors"] == {"vehicle_2": "missing_vehicle_soc"}
    for field, value, unit, expected in (
        ("soc_sensor", "52", "kWh", "invalid_vehicle_pct"),
        ("target_sensor", "101", "%", "invalid_vehicle_pct"),
        ("capacity_sensor", "4999", "Wh", "invalid_vehicle_capacity"),
        ("capacity_sensor", "201", "kWh", "invalid_vehicle_capacity"),
        ("energy_sensor", "21", "kW", "invalid_vehicle_energy"),
        ("energy_sensor", "-2", "Wh", "invalid_vehicle_energy"),
    ):
        hass.states.async_set("sensor.input", value, {"unit_of_measurement": unit})
        vehicle = {"soc_sensor": "sensor.car", field: "sensor.input"}
        result = await flow.async_configure(key, SOURCES | {"vehicle_2": vehicle})
        assert result["errors"] == {"vehicle_2": expected}
    for field, value in (
        ("target_pct", 101),
        ("efficiency_pct", 49),
        ("capacity_kwh", 4),
        ("max_kw", 44),
    ):
        with pytest.raises(InvalidData):
            await flow.async_configure(
                key, SOURCES | {"vehicle_1": {"name": "Car", field: value}}
            )
    flow.async_abort(key)


@pytest.mark.asyncio
async def test_vehicle_history_reaches_plan_and_isolated_from_household(hass):
    """Learn only from the selected car, keeping the other profile manual."""
    from datetime import timedelta
    from unittest.mock import patch

    from homeassistant.core import State

    _measurements(hass)
    _price(
        hass,
        "sensor.rates",
        0.2,
        prices=[{"start": start, "buy": 0.20, "sell": 0.08} for start in STARTS],
    )
    for sensor, value, unit in (
        ("sensor.vehicle_soc", 40, "%"),
        ("number.vehicle_limit", 92, "%"),
        ("sensor.vehicle_energy", 12, "kWh"),
        ("sensor.charger", 100, "W"),
    ):
        hass.states.async_set(
            sensor, str(value), {"unit_of_measurement": unit}, timestamp=NOW.timestamp()
        )
    profile = {
        "soc_sensor": "sensor.vehicle_soc",
        "target_sensor": "number.vehicle_limit",
        "energy_sensor": "sensor.vehicle_energy",
        "capacity_kwh": 50,
        "efficiency_pct": 90,
        "energy_at_wall": True,
    }
    sources = SOURCES | {
        "ev_power": "sensor.charger",
        "vehicle_1": profile,
        "vehicle_2": {"name": "Second car", "capacity_kwh": 70},
    }

    def history(entity, values, unit):
        return [
            State(
                entity,
                str(val),
                attributes={"unit_of_measurement": unit},
                last_updated=NOW - timedelta(days=day, minutes=60 - 30 * i),
            )
            for day in (4, 2)
            for i, val in enumerate(values)
        ]

    rows = {
        "sensor.vehicle_soc": history("sensor.vehicle_soc", [20, 30, 40], "%"),
        "sensor.vehicle_energy": history(
            "sensor.vehicle_energy", [0, 6000, 12000], "Wh"
        ),
    }
    hass.config.components.add("recorder")
    with (
        patch(
            "custom_components.hems.coordinator.HemsCoordinator._history",
            return_value={},
        ),
        patch("custom_components.hems.vehicles.get_instance", return_value=hass),
        patch(
            "custom_components.hems.vehicles.get_significant_states", return_value=rows
        ) as read,
    ):
        entry = await _configure(
            hass,
            {"import_sensor": "sensor.rates", "export_mode": "paired"},
            sources=sources,
        )
        read.assert_called_once_with(
            hass,
            NOW - timedelta(days=30),
            NOW,
            ["sensor.vehicle_soc", "sensor.vehicle_energy"],
            include_start_time_state=False,
        )
        plan = hass.states.get("sensor.hems_plan").attributes
        first, second = plan["vehicles"]
        assert first["soc_pct"] == 40
        assert first["target_pct"] == 92
        assert first["source"] == "history"
        assert first["capacity_kwh"] == 54
        assert first["samples"] == 2
        assert second["soc_pct"] is None
        assert second["source"] == "manual"
        assert second["capacity_kwh"] == 70
        assert plan["vehicle_grid_kw"] == 11
        assert plan["vehicle_observed_kw"] == pytest.approx(0.1)
        assert all(not step["ev_kw"] for step in plan["steps"])
        assert "sensor." not in str(plan["vehicles"])
        hass.states.async_set("sensor.vehicle_soc", "unavailable")
        await entry.runtime_data.async_refresh()
        assert read.call_count == 1
        updated = hass.states.get("sensor.hems_plan").attributes
        assert updated["vehicles"][0]["soc_pct"] is None
        assert updated["vehicles"][0]["warning"]
        assert updated["steps"] == plan["steps"]
        assert updated["vehicles"][1] == second
        assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config.components.remove("recorder")


@pytest.mark.asyncio
async def test_vehicle_inputs_after_recorder_failure(hass):
    """Degrade to manual capacity and target. Stale SOC cannot imply zero."""
    from unittest.mock import AsyncMock, patch

    from custom_components.hems.vehicles import VehicleProfiles

    car = {
        "soc_sensor": "sensor.level",
        "energy_sensor": "sensor.added",
        "capacity_sensor": "sensor.full",
        "capacity_kwh": 70,
        "target_sensor": "number.limit",
        "target_pct": 75,
        "max_kw": 11,
        "efficiency_pct": 90,
        "energy_at_wall": False,
    }
    profiles = VehicleProfiles(hass, {"vehicle_2": car, "ev_max_kw": 7.4})
    assert set(profiles.listeners()) == {"sensor.level", "number.limit", "sensor.full"}
    hass.config.components.add("recorder")
    with patch("custom_components.hems.vehicles.get_instance") as recorder:
        recorder.return_value.async_add_executor_job = AsyncMock(
            side_effect=TimeoutError
        )
        await profiles.refresh_history(NOW)
    hass.config.components.remove("recorder")
    hass.states.async_set(
        "sensor.level",
        "61",
        {"unit_of_measurement": "%"},
        timestamp=NOW.timestamp() - 90000,
    )
    (first,) = profiles.snapshot(NOW)
    assert first["source"] == "manual" and first["capacity_kwh"] == 70
    assert first["target_pct"] == 75 and first["soc_pct"] is None
    assert first["warning"] and first["max_kw"] == 7.4
    hass.states.async_set("sensor.full", "69000", {"unit_of_measurement": "Wh"})
    hass.states.async_set("number.limit", "0", {"unit_of_measurement": "%"})
    hass.states.async_set(
        "sensor.level", "0", {"unit_of_measurement": "%"}, timestamp=NOW.timestamp()
    )
    (updated,) = profiles.snapshot(NOW)
    assert updated["source"] == "sensor" and updated["capacity_kwh"] == 69
    assert updated["target_pct"] == updated["soc_pct"] == 0 and not updated["warning"]
