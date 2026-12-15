"""Exercise the installed integration in an isolated Home Assistant core."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from homeassistant import bootstrap, config_entries, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType, InvalidData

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
            with (
                patch("custom_components.hems.coordinator.dt_util") as clock,
                patch("custom_components.hems.config_flow.dt_util") as setup_clock,
            ):
                clock.utcnow.return_value = setup_clock.utcnow.return_value = NOW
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


def _price(hass, entity, value, **attributes):
    hass.states.async_set(
        entity,
        str(value),
        {"unit_of_measurement": "EUR/kWh", **attributes},
        timestamp=NOW.timestamp(),
    )


def _rows(offset, count, price, **fields):
    first = NOW.replace(minute=0) + timedelta(hours=offset)
    return [
        {
            "start": (first + timedelta(hours=i)).isoformat(),
            "end": (first + timedelta(hours=i + 1)).isoformat(),
            "price": price,
            **fields,
        }
        for i in range(count)
    ]


async def _configure(hass, prices, export=None, *, sources=SOURCES, reconfigure=None):
    """Walk through the actual forms, including the conditional export step."""
    flow = hass.config_entries.flow
    context = {"source": "user"}
    if reconfigure:
        context = {"source": "reconfigure", "entry_id": reconfigure.entry_id}
    form = await flow.async_init("hems", context=context)
    flow_id = form["flow_id"]
    equipment = await flow.async_configure(flow_id, sources)
    assert equipment["step_id"] == "equipment"
    rates = await flow.async_configure(flow_id, {})
    assert rates["step_id"] == "prices"
    result = await flow.async_configure(flow_id, prices)
    if export is not None:
        assert result["step_id"] == "export"
        result = await flow.async_configure(flow_id, export)
    if reconfigure:
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        entry = reconfigure
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


def _rate(hass, side):
    return float(hass.states.get(f"sensor.hems_{side}_price").state)


@pytest.mark.asyncio
async def test_contract_flow(hass):
    """Catch invalid equipment and rates before saving the entry."""
    _measurements(hass)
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
    prices = await flow.async_configure(flow_id, {})
    assert prices["step_id"] == "prices"
    paired = {"import_sensor": "sensor.prices", "export_mode": "paired"}
    duplicate = await flow.async_configure(
        flow_id, paired | {"import_forecast": "sensor.prices"}
    )
    assert duplicate["errors"] == {"base": "duplicate_sensor"}
    _price(hass, "sensor.prices", 0.25)
    invalid = await flow.async_configure(flow_id, paired)
    assert invalid["errors"] == {"base": "invalid_prices"}
    assert not hass.config_entries.async_entries("hems")
    _price(
        hass,
        "sensor.prices",
        0.25,
        prices=[{"start": STARTS[0], "buy": 0.25, "sell": 0.07}],
    )
    result = await flow.async_configure(flow_id, paired)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(result["result"].entry_id)


@pytest.mark.asyncio
async def test_setup_plan_and_unload(hass):
    """Use paired local rates, live measurements and a Forecast.Solar response."""
    forecast = _measurements(hass)
    prices = [{"start": stamp, "buy": 0.30, "sell": 0.15} for stamp in STARTS]
    _price(hass, "sensor.prices", 0.30, prices=prices)
    entry = await _configure(
        hass, {"import_sensor": "sensor.prices", "export_mode": "paired"}
    )
    forecast.assert_awaited_once()
    assert forecast.await_args.args[0].data["config_entry"] == SOURCES["forecast_entry"]
    assert _rate(hass, "import") == pytest.approx(0.30)
    plan = hass.states.get("sensor.hems_plan")
    assert plan.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    assert plan.attributes["mode"] == "shadow"
    assert plan.attributes["soc_pct"] == 50
    steps = plan.attributes["steps"]
    assert steps[0]["load_kw"] == 0.75
    assert steps[1]["solar_kw"] == 1.0
    assert steps[1]["sell"] == 0.15

    revised = [prices[0] | {"buy": -0.02}, *prices[1:]]
    _price(hass, "sensor.prices", -0.02, prices=revised)
    await hass.async_block_till_done()
    assert _rate(hass, "import") == pytest.approx(-0.02)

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

    duplicate = await hass.config_entries.flow.async_init(
        "hems", context={"source": "user"}
    )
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
    _price(hass, "sensor.prices", 0.85, prices=prices)
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.prices", "export_mode": "paired"},
        sources=SOURCES | {"ev_power": "sensor.ev"},
    )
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
    """Already-inclusive import prices and reconstructed market exports."""
    _measurements(hass)
    _price(
        hass,
        "sensor.budget",
        0.99,
        raw_today=_rows(0, 3, 0.242, site_price=0.2299),
        raw_tomorrow=[],
    )
    hass.states.async_set("sensor.exported", "10", {"unit_of_measurement": "kWh"})
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    flow_id = form["flow_id"]
    await flow.async_configure(flow_id, SOURCES)
    await flow.async_configure(flow_id, {})
    export = await flow.async_configure(
        flow_id,
        {"import_sensor": "sensor.budget", "export_mode": "budget"},
    )
    assert export["step_id"] == "export"
    with pytest.raises(InvalidData) as error:
        await flow.async_configure(flow_id, {"export_meter": "sensor.exported"})
    assert "tax_net" in error.value.schema_errors
    result = await flow.async_configure(
        flow_id, {"tax_net": 0.09, "export_meter": "sensor.exported"}
    )
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert _rate(hass, "import") == pytest.approx(0.242)
    assert _rate(hass, "export") == pytest.approx(0.13)
    hass.states.async_set("sensor.exported", "5000", {"unit_of_measurement": "kWh"})
    await entry.runtime_data.async_refresh()
    assert _rate(hass, "export") == pytest.approx(0.10)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["import", "export"])
async def test_separate_price_change_is_observed(hass, side):
    """Either current-only feed can trigger a new plan without waiting for a tick."""
    _measurements(hass)
    _price(hass, "sensor.import", 0.31)
    _price(hass, "sensor.export", 0.09)
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.import", "export_mode": "sensor"},
        {"export_sensor": "sensor.export"},
    )
    assert len(hass.states.get("sensor.hems_plan").attributes["steps"]) == 1
    expected = {"import": 0.31, "export": 0.09}
    assert _rate(hass, side) == pytest.approx(expected[side])
    expected[side] = -0.05
    _price(hass, f"sensor.{side}", expected[side])
    await hass.async_block_till_done()
    for key, value in expected.items():
        assert _rate(hass, key) == pytest.approx(value)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("late", ["import", "export"])
async def test_separate_tomorrow_forecast_extends_plan_when_available(hass, late):
    """No guessed hours while the two sources publish tomorrow asynchronously."""
    _measurements(hass)
    # NOW falls at 12:15 Dutch time. Twelve slots remain until local midnight.
    for side, today, tomorrow in (("import", 0.31, 0.21), ("export", 0.09, 0.04)):
        _price(hass, f"sensor.{side}", today, raw_today=_rows(0, 12, today))
        entity = f"sensor.{side}_tomorrow"
        if side == late:
            _price(hass, entity, STATE_UNAVAILABLE)
        else:
            _price(hass, entity, tomorrow, raw_tomorrow=_rows(12, 2, tomorrow))
    entry = await _configure(
        hass,
        {
            "import_sensor": "sensor.import",
            "import_forecast": "sensor.import_tomorrow",
            "export_mode": "sensor",
        },
        {"export_sensor": "sensor.export", "export_forecast": "sensor.export_tomorrow"},
    )
    plan = hass.states.get("sensor.hems_plan").attributes
    assert len(plan["steps"]) == 12
    assert any("forecast unavailable" in message for message in plan["warnings"])
    value = 0.21 if late == "import" else 0.04
    _price(hass, f"sensor.{late}_tomorrow", value, raw_tomorrow=_rows(12, 2, value))
    await hass.async_block_till_done()
    updated = hass.states.get("sensor.hems_plan").attributes
    assert len(updated["steps"]) == 14
    assert updated["steps"][12]["start"] == "2027-01-02T00:00:00+01:00"
    assert updated["steps"][12]["buy"] == 0.21
    assert updated["steps"][12]["sell"] == 0.04
    assert not any("forecast unavailable" in message for message in updated["warnings"])
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_reconfigure_changes_supplier_and_replaces_listeners(hass):
    """Preserve the entry while retiring the old source and contract data."""
    forecast = _measurements(hass)
    _price(hass, "sensor.budget", 0.99, raw_today=_rows(0, 3, 0.242, site_price=0.2299))
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.budget", "export_mode": "budget"},
        {"tax_net": 0.09},
    )
    assert _rate(hass, "export") == pytest.approx(0.10)  # No bonus meter.
    _price(hass, "sensor.new_supplier", 0.33)
    await _configure(
        hass,
        {"import_sensor": "sensor.new_supplier", "export_mode": "fixed"},
        {"fixed_export": 0.06},
        reconfigure=entry,
    )
    assert hass.config_entries.async_entries("hems") == [entry]
    assert "tax_net" not in entry.data
    assert _rate(hass, "import") == pytest.approx(0.33)
    assert _rate(hass, "export") == pytest.approx(0.06)
    forecast.reset_mock()
    _price(hass, "sensor.budget", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    forecast.assert_not_awaited()
    _price(hass, "sensor.new_supplier", 0.12)
    await hass.async_block_till_done()
    assert _rate(hass, "import") == pytest.approx(0.12)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_flex_uses_market_sensor_for_export_only(hass):
    _measurements(hass)
    _price(hass, "sensor.import", 0.35)
    _price(hass, "sensor.market", 0.121)
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.import", "export_mode": "flex"},
        {
            "market_sensor": "sensor.market",
            "market_includes_vat": True,
            "purchase_fee_net": 0.02,
            "sale_fee_gross": 0.005,
        },
    )
    assert _rate(hass, "import") == pytest.approx(0.35)
    assert _rate(hass, "export") == pytest.approx(0.095)
    _price(hass, "sensor.market", 0)
    await hass.async_block_till_done()
    assert _rate(hass, "export") == pytest.approx(0.005)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", ["budget_sensor", "prices_sensor", "web"])
async def test_migrate_price_configuration(hass, legacy):
    """Reuse the previous entry and never fall back to a web request."""
    from types import MappingProxyType

    from custom_components.hems.config_flow import EQUIPMENT

    _measurements(hass)
    data = SOURCES | EQUIPMENT({}) | {"fee_net": 0.01}
    if legacy == "budget_sensor":
        data.update(budget_sensor="sensor.budget", tax_net=0.09)
        _price(
            hass, "sensor.budget", 0.8, raw_today=_rows(0, 3, 0.272, site_price=0.2299)
        )
    if legacy == "prices_sensor":
        data.update(prices_sensor="sensor.paired")
        _price(hass, "sensor.paired", 0.8, prices=_rows(0, 3, 0.8, buy=0.272, sell=0.1))
    entry = config_entries.ConfigEntry(
        version=1,
        minor_version=1,
        domain="hems",
        title="HEMS",
        unique_id=None,
        data=data,
        options={},
        source="user",
        discovery_keys=MappingProxyType({}),
        subentries_data=[],
    )
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    assert "fee_net" not in entry.data
    if legacy == "web":
        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert "import_sensor" not in entry.data
        _price(hass, "sensor.replacement", 0.272)
        await _configure(
            hass,
            {"import_sensor": "sensor.replacement", "export_mode": "fixed"},
            {"fixed_export": 0.1},
            reconfigure=entry,
        )
    assert entry.state is ConfigEntryState.LOADED
    assert _rate(hass, "import") == pytest.approx(0.272)
    assert _rate(hass, "export") == pytest.approx(0.1)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_bad_import_can_be_fixed_without_leaving_price_form(hass):
    _measurements(hass)
    _price(hass, "sensor.bad", "1", unit_of_measurement="kW")
    _price(hass, "sensor.ok", "0.12")
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.ok", "export_mode": "fixed"},
        {"fixed_export": 0.04},
    )
    flow = hass.config_entries.flow
    result = await flow.async_init(
        "hems", context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    key = result["flow_id"]
    await flow.async_configure(key, SOURCES)
    await flow.async_configure(key, {})
    wrong = await flow.async_configure(
        key, {"import_sensor": "sensor.bad", "export_mode": "fixed"}
    )
    assert wrong["step_id"] == "prices"
    assert wrong["errors"] == {"import_sensor": "invalid_prices"}
    own = await flow.async_configure(
        key, {"import_sensor": "sensor.hems_import_price", "export_mode": "fixed"}
    )
    assert own["errors"] == {"base": "own_sensor"}
    assert (
        await flow.async_configure(
            key, {"import_sensor": "sensor.ok", "export_mode": "fixed"}
        )
    )["step_id"] == "export"
    flow.async_abort(key)
    assert await hass.config_entries.async_unload(entry.entry_id)
