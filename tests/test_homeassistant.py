"""Exercise the installed integration in an isolated Home Assistant core."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
import pytest_asyncio
from homeassistant import bootstrap, config_entries, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType

from custom_components.hems.budget import BUDGET_URL

NOW = datetime(2027, 1, 1, 11, 15, tzinfo=UTC)
STARTS = [(NOW.replace(minute=0) + timedelta(hours=i)).isoformat() for i in range(4)]
SOURCES = {
    "load_sensor": "sensor.house",
    "solar_sensor": "sensor.solis",
    "soc_sensor": "sensor.marstek",
    "forecast_entry": "forecast_id",
}


@pytest_asyncio.fixture
async def hass(tmp_path):
    """Run the real loader, registries and state machine without a user config."""
    with patch(
        "socket.socket.connect", side_effect=AssertionError("offline test")
    ) as connect:
        instance = HomeAssistant(str(tmp_path))
        instance.config.skip_pip = True
        loader.async_setup(instance)
        instance.config_entries = config_entries.ConfigEntries(instance, {})
        try:
            assert await bootstrap.async_load_base_functionality(instance)
            await instance.async_start()
            with patch("custom_components.hems.coordinator.dt_util") as clock:
                clock.utcnow.return_value = NOW
                yield instance
        finally:
            await instance.async_stop(force=True)
        connect.assert_not_called()


def _measurements(hass):
    for entity_id, power in (("sensor.house", "750"), ("sensor.solis", "300")):
        hass.states.async_set(
            entity_id,
            power,
            {"unit_of_measurement": "W", "device_class": "power"},
            timestamp=NOW.timestamp(),
        )
    hass.states.async_set(
        "sensor.marstek", "50", {"unit_of_measurement": "%"}, timestamp=NOW.timestamp()
    )
    forecast = AsyncMock(return_value={"wh_period": dict.fromkeys(STARTS, 1000)})
    hass.services.async_register(
        "forecast_solar",
        "get_forecast",
        forecast,
        supports_response=SupportsResponse.ONLY,
    )
    return forecast


@pytest.mark.asyncio
async def test_contract_flow(hass):
    """Validate the inputs and recalculate bonus eligibility on cached rates."""
    _measurements(hass)
    hass.states.async_set("sensor.exported", "10", {"unit_of_measurement": "kWh"})
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    assert form["step_id"] == "user"
    flow_id = form["flow_id"]
    duplicate = await flow.async_configure(
        flow_id, SOURCES | {"solar_sensor": "sensor.house"}
    )
    assert duplicate["errors"] == {"base": "duplicate_sensor"}
    incomplete = await flow.async_configure(
        flow_id, SOURCES | {"ev_mode": "sensor.zaptec"}
    )
    assert incomplete["errors"] == {"base": "missing_ev"}
    equipment = await flow.async_configure(flow_id, SOURCES)
    assert equipment["step_id"] == "equipment"
    missing_ev = await flow.async_configure(flow_id, {"ev_target": 5})
    assert missing_ev["errors"] == {"ev_target": "missing_ev"}
    contract = await flow.async_configure(flow_id, {})
    assert contract["step_id"] == "contract"
    row = {
        "Start": "2027-01-01 12:00:00",
        "End": "2027-01-01 13:00:00",
        "Commodity": {"AmountNet": 0.1},
        "EnergyTax": {"AmountNet": 0.09},
    }
    data = {"props": {"pageProps": {"tariffDays": [{"ElectricityTariffs": [row]}]}}}
    html = f'<script id="__NEXT_DATA__">{json.dumps(data)}</script>'
    with patch("custom_components.hems.coordinator.async_get_clientsession") as session:
        get = session.return_value.get
        get.return_value.__aenter__.return_value = Mock(
            text=AsyncMock(return_value=html)
        )
        result = await flow.async_configure(
            flow_id, {"fee_net": 0.01, "export_meter": "sensor.exported"}
        )
        entry = result["result"]
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert float(
            hass.states.get("sensor.hems_import_price").state
        ) == pytest.approx(0.242)
        assert float(
            hass.states.get("sensor.hems_export_price").state
        ) == pytest.approx(0.13)
        hass.states.async_set("sensor.exported", "5000", {"unit_of_measurement": "kWh"})
        await entry.runtime_data.async_refresh()
        assert float(
            hass.states.get("sensor.hems_export_price").state
        ) == pytest.approx(0.10)
        get.assert_called_once_with(BUDGET_URL)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_setup_plan_and_unload(hass):
    """Use paired local rates, live measurements and a Forecast.Solar response."""
    forecast = _measurements(hass)
    prices = [{"start": stamp, "buy": 0.30, "sell": 0.15} for stamp in STARTS]
    hass.states.async_set("sensor.prices", "0.30", {"prices": prices})

    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    equipment = await flow.async_configure(
        form["flow_id"], SOURCES | {"prices_sensor": "sensor.prices"}
    )
    assert equipment["step_id"] == "equipment"
    result = await flow.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    forecast.assert_awaited_once()
    assert forecast.await_args.args[0].data["config_entry"] == SOURCES["forecast_entry"]
    assert float(hass.states.get("sensor.hems_import_price").state) == pytest.approx(
        0.30
    )
    plan = hass.states.get("sensor.hems_plan")
    assert plan.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    assert plan.attributes["mode"] == "shadow"
    assert plan.attributes["soc_pct"] == 50
    steps = plan.attributes["steps"]
    assert steps[0]["load_kw"] == 0.75
    assert steps[1]["solar_kw"] == 1.0
    assert steps[1]["sell"] == 0.15

    revised = [prices[0] | {"buy": -0.02}, *prices[1:]]
    hass.states.async_set("sensor.prices", "-0.02", {"prices": revised})
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.hems_import_price").state) == pytest.approx(
        -0.02
    )

    # Stale battery data must invalidate the recommendation until it recovers.
    hass.states.async_set(
        "sensor.marstek",
        "40",
        {"unit_of_measurement": "%"},
        timestamp=(NOW - timedelta(hours=1)).timestamp(),
    )
    await entry.runtime_data.async_refresh()
    assert hass.states.is_state("sensor.hems_plan", STATE_UNAVAILABLE)
    hass.states.async_set(
        "sensor.marstek", "40", {"unit_of_measurement": "%"}, timestamp=NOW.timestamp()
    )
    await entry.runtime_data.async_refresh()
    assert hass.states.get("sensor.hems_plan").attributes["soc_pct"] == 40

    duplicate = await flow.async_init("hems", context={"source": "user"})
    assert duplicate["reason"] == "single_instance_allowed"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.is_state("sensor.hems_plan", STATE_UNAVAILABLE)


@pytest.mark.asyncio
async def test_measured_charging_replans_without_mode_change(hass):
    """The power sensor alone must suspend a discharge recommendation."""
    _measurements(hass)
    hass.states.async_set(
        "sensor.solis", "0", {"unit_of_measurement": "W"}, timestamp=NOW.timestamp()
    )
    hass.states.async_set("sensor.ev", "0", {"unit_of_measurement": "W"})
    prices = [
        {"start": stamp, "buy": buy, "sell": 0.05}
        for stamp, buy in zip(STARTS, (0.85, 0.2, 0.1, 0.1), strict=True)
    ]
    hass.states.async_set("sensor.prices", "0.85", {"prices": prices})
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    await flow.async_configure(
        form["flow_id"],
        SOURCES | {"prices_sensor": "sensor.prices", "ev_power": "sensor.ev"},
    )
    result = await flow.async_configure(form["flow_id"], {})
    await hass.async_block_till_done()
    entry = result["result"]
    battery = "sensor.hems_planned_battery_power"
    assert float(hass.states.get(battery).state) < 0
    hass.states.async_set(
        "sensor.house", "2250", {"unit_of_measurement": "W"}, timestamp=NOW.timestamp()
    )
    hass.states.async_set("sensor.ev", "1500", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert float(hass.states.get(battery).state) >= 0
    assert any(
        "blocked" in text
        for text in hass.states.get("sensor.hems_plan").attributes["warnings"]
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_local_budget_sensor_uses_hour_and_contract_instead_of_stale_state(hass):
    _measurements(hass)
    rows = [
        {"start": start, "end": end, "price": 0.99, "site_price": 0.2299}
        for start, end in zip(STARTS[:-1], STARTS[1:], strict=True)
    ]
    hass.states.async_set(
        "sensor.budget", "0.99", {"raw_today": rows, "raw_tomorrow": []}
    )
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    flow_id = form["flow_id"]
    await flow.async_configure(flow_id, SOURCES)
    await flow.async_configure(flow_id, {})
    contract = {"fee_net": 0.01, "budget_sensor": "sensor.budget"}
    error = await flow.async_configure(flow_id, contract)
    assert error["errors"] == {"tax_net": "missing_tax"}
    result = await flow.async_configure(flow_id, contract | {"tax_net": 0.09})
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert float(hass.states.get("sensor.hems_import_price").state) == pytest.approx(
        0.242
    )
    assert float(hass.states.get("sensor.hems_export_price").state) == pytest.approx(
        0.1
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
