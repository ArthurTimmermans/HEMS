"""Exercise the installed integration in an isolated Home Assistant core."""

import json
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from homeassistant import bootstrap, config_entries, loader
from homeassistant.components import frontend, lovelace
from homeassistant.components.http.config import _DEFAULT_CONFIG
from homeassistant.components.http.cors import setup_cors
from homeassistant.components.http.server import make_server
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import json_bytes

from custom_components.hems import dashboard as hems_dashboard
from custom_components.hems.dashboard import DASHBOARD_PATH

NOW = datetime(2027, 1, 1, 11, 15, tzinfo=UTC)
STARTS = [(NOW.replace(minute=0) + timedelta(hours=i)).isoformat() for i in range(4)]
SOURCES = {
    "load_sensor": "sensor.house",
    "solar_sensor": ["sensor.solis"],
    "soc_sensor": "sensor.marstek",
    "forecast_source": "forecast_solar",
}
FORECAST = {"forecast_entry": "forecast_id"}
LEGACY = {
    "load_sensor": "sensor.house",
    "solar_sensor": "sensor.solis",
    "soc_sensor": "sensor.marstek",
    "forecast_entry": "forecast_id",
    "ev_target": 0,
    "ev_max_kw": 11,
    "ready_by": "07:00:00",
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


async def _configure(
    hass,
    prices,
    export=None,
    *,
    sources=SOURCES,
    forecast=FORECAST,
    equipment=None,
    charger=None,
    reconfigure=None,
):
    """Walk through the actual forms, including the conditional export step."""
    flow = hass.config_entries.flow
    context = {"source": "user"}
    if reconfigure:
        context = {"source": "reconfigure", "entry_id": reconfigure.entry_id}
    form = await flow.async_init("hems", context=context)
    flow_id = form["flow_id"]
    form = await flow.async_configure(flow_id, sources)
    if sources.get("forecast_source") != "none":
        assert form["step_id"] == "forecast", form.get("errors")
        form = await flow.async_configure(flow_id, forecast)
    assert form["step_id"] == "equipment", form.get("errors")
    form = await flow.async_configure(flow_id, equipment or {})
    if charger is not None:
        assert form["step_id"] == "charger", form.get("errors")
        form = await flow.async_configure(flow_id, charger)
    assert form["step_id"] == "prices", form.get("errors")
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
        flow_id, SOURCES | {"solar_sensor": ["sensor.house"]}
    )
    assert duplicate["errors"] == {"base": "duplicate_sensor"}
    incomplete = await flow.async_configure(
        flow_id, SOURCES | {"ev_mode": "sensor.zaptec"}
    )
    assert incomplete["errors"] == {"base": "missing_ev"}
    forecast = await flow.async_configure(flow_id, SOURCES)
    assert forecast["step_id"] == "forecast"
    equipment = await flow.async_configure(flow_id, FORECAST)
    assert equipment["step_id"] == "equipment"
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
    assert (
        forecast.await_args.args[0].data["config_entry"] == FORECAST["forecast_entry"]
    )
    assert _rate(hass, "import") == pytest.approx(0.30)
    plan = hass.states.get("sensor.hems_plan")
    assert plan.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    assert plan.attributes["mode"] == "shadow"
    assert plan.attributes["soc_pct"] == 50
    steps = plan.attributes["steps"]
    assert "spot" not in steps[0]
    assert hass.states.get("sensor.hems_net_spot_price") is None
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
    await flow.async_configure(flow_id, FORECAST)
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
    assert _rate(hass, "net_spot") == pytest.approx(0.10)
    assert hass.states.get("sensor.hems_plan").attributes["steps"][0]["spot"] == 0.1
    hass.states.async_set("sensor.exported", "5000", {"unit_of_measurement": "kWh"})
    await entry.runtime_data.async_refresh()
    assert _rate(hass, "export") == pytest.approx(0.10)
    assert _rate(hass, "net_spot") == pytest.approx(0.10)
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
    boards, forecast = _frontend(hass)
    _price(hass, "sensor.budget", 0.99, raw_today=_rows(0, 3, 0.242, site_price=0.2299))
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.budget", "export_mode": "budget"},
        {"tax_net": 0.09},
    )
    assert _rate(hass, "export") == pytest.approx(0.10)  # No bonus meter.
    card = await _comparison(boards)
    assert card["spot"] == "sensor.hems_net_spot_price"
    assert card["tax_net"] == 0.09
    assert card["export_mode"] == "budget"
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
    # The old spot entity can remain in the registry after changing suppliers.
    assert await _comparison(boards) == card | {
        "spot": None,
        "tax_net": None,
        "export_mode": "fixed",
    }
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
    boards, _ = _frontend(hass)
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
    assert _rate(hass, "net_spot") == pytest.approx(0.10)
    card = await _comparison(boards)
    assert card == {
        "type": "custom:hems-comparison-card",
        "grid_options": {"columns": "full", "rows": "auto"},
        "plan": "sensor.hems_plan",
        "buy": "sensor.hems_import_price",
        "sell": "sensor.hems_export_price",
        "spot": "sensor.hems_net_spot_price",
        "export_mode": "flex",
        "tax_net": None,
    }
    assert hass.states.get(card["spot"]).attributes["unit_of_measurement"] == "EUR/kWh"
    _price(hass, "sensor.market", 0)
    await hass.async_block_till_done()
    assert _rate(hass, "export") == pytest.approx(0.005)
    assert _rate(hass, "net_spot") == 0
    registry = er.async_get(hass)
    registry.async_update_entity(card["spot"], new_entity_id="sensor.renamed_spot")
    assert (await _comparison(boards))["spot"] == "sensor.renamed_spot"
    registry.async_update_entity(
        "sensor.renamed_spot", disabled_by=er.RegistryEntryDisabler.USER
    )
    assert (await _comparison(boards))["spot"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def _add_legacy(hass, minor_version, data):
    entry = config_entries.ConfigEntry(
        version=1,
        minor_version=minor_version,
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
    return entry


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", ["budget_sensor", "prices_sensor", "web"])
async def test_migrate_price_configuration(hass, legacy):
    """Reuse the previous entry and never fall back to a web request."""
    from custom_components.hems.config_flow import EQUIPMENT

    _measurements(hass)
    data = LEGACY | EQUIPMENT({}) | {"fee_net": 0.01}
    if legacy == "budget_sensor":
        data.update(budget_sensor="sensor.budget", tax_net=0.09)
        _price(
            hass, "sensor.budget", 0.8, raw_today=_rows(0, 3, 0.272, site_price=0.2299)
        )
    if legacy == "prices_sensor":
        data.update(prices_sensor="sensor.paired")
        _price(hass, "sensor.paired", 0.8, prices=_rows(0, 3, 0.8, buy=0.272, sell=0.1))
    entry = await _add_legacy(hass, 1, data)
    assert entry.minor_version == 3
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
    await flow.async_configure(key, FORECAST)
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "mode", "change", "before", "after"),
    [
        ("ev_energy", "waiting", "Waiting", 0, 2.75),
        ("ev_remaining", "Charging", "Finished", 1.25, 0),
        ("ev_energy", "Charging", None, 2.75, 1),
        ("ev_remaining", "Waiting", None, 1.25, 3),
    ],
)
async def test_ev_mode_and_energy_updates(hass, source, mode, change, before, after):
    """Match exact charger states and replan on either input without a timer."""
    _measurements(hass)
    _price(hass, "sensor.prices", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    hass.states.async_set(
        "sensor.ev", "0", {"unit_of_measurement": "W"}, timestamp=NOW.timestamp()
    )
    hass.states.async_set("sensor.request", mode, timestamp=NOW.timestamp())
    hass.states.async_set(
        "sensor.energy",
        "1250",
        {"unit_of_measurement": "Wh"},
        timestamp=NOW.timestamp(),
    )
    charger = {
        "ev_active_states": ["Waiting", "Charging"],
        "ev_max_kw": 5,
        "ready_by": "15:00:00",
    }
    if source == "ev_energy":
        charger["ev_target"] = 4
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.prices", "export_mode": "paired"},
        sources=SOURCES
        | {
            "ev_power": "sensor.ev",
            "ev_mode": "sensor.request",
            source: "sensor.energy",
        },
        charger=charger,
    )

    def planned_kwh():
        plan = hass.states.get("sensor.hems_plan")
        assert plan.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        steps = plan.attributes["steps"]
        assert steps[-1]["ev_kw"] == 0  # Last slot starts at the 15:00 departure.
        return sum(step["ev_kw"] * step["hours"] for step in steps)

    assert planned_kwh() == pytest.approx(before, abs=0.0002)
    if change is not None:
        hass.states.async_set("sensor.request", change, timestamp=NOW.timestamp())
    else:
        hass.states.async_set(
            "sensor.energy",
            "3",
            {"unit_of_measurement": "kWh"},
            timestamp=NOW.timestamp(),
        )
    await hass.async_block_till_done()
    assert planned_kwh() == pytest.approx(after, abs=0.0002)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_ev_sources_and_active_state_validation(hass):
    """Require one energy convention and reject unavailable or empty modes."""
    _measurements(hass)
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    key = form["flow_id"]
    sources = SOURCES | {"ev_power": "sensor.ev", "ev_mode": "sensor.request"}
    delivered = sources | {"ev_energy": "sensor.delivered"}
    for invalid in (sources, delivered | {"ev_remaining": "sensor.remaining"}):
        result = await flow.async_configure(key, invalid)
        assert result["errors"] == {"base": "missing_ev"}
    assert (await flow.async_configure(key, delivered))["step_id"] == "forecast"
    assert (await flow.async_configure(key, FORECAST))["step_id"] == "equipment"
    assert (await flow.async_configure(key, {}))["step_id"] == "charger"
    charger = {"ev_target": 4, "ev_max_kw": 5, "ready_by": "15:00:00"}
    for states in ([], [STATE_UNKNOWN], ["Waiting", STATE_UNAVAILABLE]):
        result = await flow.async_configure(key, charger | {"ev_active_states": states})
        assert result["errors"] == {"ev_active_states": "invalid_ev_states"}
    result = await flow.async_configure(
        key, charger | {"ev_active_states": ["Waiting"]}
    )
    assert result["step_id"] == "prices"
    flow.async_abort(key)


@pytest.mark.asyncio
async def test_multiple_inverters_stored_energy_and_custom_forecast(hass):
    """Use other brands' entities, including power sensors without device classes."""
    forecast = _measurements(hass)
    sources = {
        "load_sensor": "sensor.house",
        "solar_sensor": ["sensor.east", "sensor.west"],
        "solar_inverted": True,
        "soc_sensor": "sensor.stored",
    }
    for entity, value, unit in [
        ("sensor.east", "-600", "W"),
        ("sensor.west", "-0.3", "kW"),
        ("sensor.stored", "2500", "Wh"),
    ]:
        hass.states.async_set(
            entity, value, {"unit_of_measurement": unit}, timestamp=NOW.timestamp()
        )
    hass.states.async_set(
        "sensor.pv",
        "8",
        {"unit_of_measurement": "kWh", "outlook": dict.fromkeys(STARTS, 1500)},
    )
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.rates", "export_mode": "paired"},
        sources=sources,
        forecast={
            "forecast_sensor": "sensor.pv",
            "forecast_attribute": "outlook",
            "forecast_unit": "W",
        },
        equipment={"capacity_kwh": 10},
    )
    plan = hass.states.get("sensor.hems_plan").attributes
    assert plan["soc_pct"] == 25
    # 15 of 45 minutes at 0.9 kW live and 30 at the forecast 1.5 kW.
    assert plan["steps"][0]["solar_kw"] == 1.3
    assert plan["steps"][1]["solar_kw"] == 1.5
    hass.states.async_set("sensor.pv", "8", {"outlook": {STARTS[1]: 2000}})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.hems_plan").attributes["steps"][1]["solar_kw"] == 2

    hass.states.async_set("sensor.west", STATE_UNAVAILABLE)
    with patch("custom_components.hems.coordinator.is_up", return_value=True):
        await entry.runtime_data.async_refresh()
        assert hass.states.is_state("sensor.hems_plan", STATE_UNAVAILABLE)
    with patch("custom_components.hems.coordinator.is_up", return_value=False):
        await entry.runtime_data.async_refresh()
        plan = hass.states.get("sensor.hems_plan").attributes
        assert plan["steps"][0]["solar_kw"] == 0.6
        assert any("inverter" in w for w in plan["warnings"])
    forecast.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_split_solar_forecast_reconfiguration_and_fallback(hass):
    """Late arrival, overlapping dates and switching off forecast listeners."""
    native = _measurements(hass)
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 14, 0.3, buy=0.3, sell=0.1))
    rates = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    hass.states.async_set(
        "sensor.today",
        "19",
        {"detailedHourly": [{"period_start": STARTS[1], "pv_estimate": 1.25}]},
    )
    hass.states.async_set("sensor.tomorrow", STATE_UNAVAILABLE)
    entry = await _configure(
        hass,
        rates,
        sources=SOURCES | {"forecast_source": "entity"},
        forecast={
            "forecast_sensor": "sensor.today",
            "forecast_tomorrow": "sensor.tomorrow",
        },
    )
    plan = hass.states.get("sensor.hems_plan").attributes
    assert plan["steps"][1]["solar_kw"] == 1.25
    assert plan["steps"][12]["solar_kw"] == 0
    assert any("Tomorrow’s solar" in w for w in plan["warnings"])
    hass.states.async_set(
        "sensor.tomorrow",
        "9",
        {"wh_period": {STARTS[1]: 6000, _rows(12, 1, 0)[0]["start"]: 340}},
    )
    await hass.async_block_till_done()
    plan = hass.states.get("sensor.hems_plan").attributes
    assert plan["steps"][1]["solar_kw"] == 1.25
    assert plan["steps"][12]["solar_kw"] == 0.34
    assert not any("Tomorrow’s solar" in w for w in plan["warnings"])
    native.assert_not_awaited()

    await _configure(
        hass, rates, sources=SOURCES | {"forecast_source": "none"}, reconfigure=entry
    )
    plan = hass.states.get("sensor.hems_plan").attributes
    assert "forecast_sensor" not in entry.data and "forecast_tomorrow" not in entry.data
    assert plan["steps"][0]["solar_kw"] == 0.3
    assert plan["steps"][1]["solar_kw"] == 0
    native.assert_not_awaited()
    await _configure(hass, rates, reconfigure=entry)
    native.assert_awaited_once()
    hass.states.async_set("sensor.tomorrow", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    native.assert_awaited_once()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_battery_limits_cap_and_block_power_when_unavailable(hass):
    native = _measurements(hass)
    prices = [
        {"start": stamp, "buy": buy, "sell": 0.05}
        for stamp, buy in zip(STARTS, (0.85, 0.2, 0.1, 0.1), strict=True)
    ]
    _price(hass, "sensor.prices", 0.85, prices=prices)
    hass.states.async_set("number.max_out", "300", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.max_in", "2", {"unit_of_measurement": "kW"})
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.prices", "export_mode": "paired"},
        sources=SOURCES | {"forecast_source": "none"},
        equipment={
            "charge_kw": 0.2,
            "charge_limit_sensor": "sensor.max_in",
            "discharge_limit_sensor": "number.max_out",
        },
    )
    plan = hass.states.get("sensor.hems_plan").attributes
    powers = [s["battery_kw"] for s in plan["steps"]]
    assert -0.3 <= min(powers) < 0 < max(powers) <= 0.2
    hass.states.async_set("number.max_out", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    plan = hass.states.get("sensor.hems_plan").attributes
    assert all(s["battery_kw"] >= 0 for s in plan["steps"])
    assert any("No battery discharging" in w for w in plan["warnings"])
    assert entry.data["discharge_kw"] == 0.8
    native.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_invalid_measurements_and_scalar_forecast(hass):
    """Keep feedback on the step with the incorrect entity."""
    _measurements(hass)
    hass.states.async_set("sensor.total", "12", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.pv", "120", {"unit_of_measurement": "W"})
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    key = form["flow_id"]
    for field, value, error in [
        ("solar_sensor", [], "invalid_power"),
        ("solar_sensor", ["sensor.total"], "invalid_power"),
        ("soc_sensor", "sensor.pv", "invalid_soc"),
        ("ev_power", "sensor.total", "invalid_power"),
    ]:
        result = await flow.async_configure(key, SOURCES | {field: value})
        assert result["errors"] == {field: error}
    form = await flow.async_configure(key, SOURCES | {"forecast_source": "entity"})
    assert form["step_id"] == "forecast"
    form = await flow.async_configure(key, {"forecast_sensor": "sensor.total"})
    assert form["errors"] == {"forecast_sensor": "invalid_forecast"}
    hass.states.async_set(
        "sensor.outlook", "4", {"forecast": [{"start": STARTS[0], "value": 4}]}
    )
    form = await flow.async_configure(key, {"forecast_sensor": "sensor.outlook"})
    assert form["step_id"] == "equipment"
    form = await flow.async_configure(key, {"charge_limit_sensor": "sensor.total"})
    assert form["errors"] == {"charge_limit_sensor": "invalid_power"}
    flow.async_abort(key)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,active",
    [("sensor.status", "connected_requesting"), ("binary_sensor.connected", "on")],
)
async def test_migrate_device_mappings(hass, mode, active):
    """Reuse an installed 0.2 entry, including the original active EV states."""
    from custom_components.hems.config_flow import EQUIPMENT

    native = _measurements(hass)
    hass.states.async_set(mode, active)
    hass.states.async_set("sensor.ev", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.session", "1.25", {"unit_of_measurement": "kWh"})
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    entry = await _add_legacy(
        hass,
        2,
        LEGACY
        | EQUIPMENT({})
        | {
            "import_sensor": "sensor.rates",
            "export_mode": "paired",
            "ev_power": "sensor.ev",
            "ev_mode": mode,
            "ev_energy": "sensor.session",
            "ev_target": 3.25,
            "ready_by": "15:00:00",
        },
    )
    assert entry.minor_version == 3
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["solar_sensor"] == ["sensor.solis"]
    assert entry.data["forecast_source"] == "forecast_solar"
    assert active in entry.data["ev_active_states"]
    native.assert_awaited_once()
    steps = hass.states.get("sensor.hems_plan").attributes["steps"]
    assert sum(s["ev_kw"] * s["hours"] for s in steps) == pytest.approx(2, abs=0.0002)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_reconfigure_to_a_binary_ev_request(hass):
    """Clear the former charger's active states, target and energy convention."""
    _measurements(hass)
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    hass.states.async_set("sensor.ev", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.session", "0.5", {"unit_of_measurement": "kWh"})
    hass.states.async_set(
        "select.status", "Waiting", {"options": ["Waiting", "Finished"]}
    )
    entry = await _configure(
        hass,
        prices,
        sources=SOURCES
        | {
            "ev_power": "sensor.ev",
            "ev_mode": "select.status",
            "ev_energy": "sensor.session",
        },
        charger={
            "ev_active_states": ["Waiting"],
            "ev_target": 2,
            "ready_by": "15:00:00",
        },
    )
    hass.states.async_set("binary_sensor.request", "on")
    hass.states.async_set("input_number.need", "4", {"unit_of_measurement": "kWh"})
    await _configure(
        hass,
        prices,
        sources=SOURCES
        | {
            "ev_power": "sensor.ev",
            "ev_mode": "binary_sensor.request",
            "ev_remaining": "input_number.need",
        },
        charger={"ready_by": "15:00:00"},
        reconfigure=entry,
    )
    assert entry.data["ev_active_states"] == ["on"]
    assert "ev_energy" not in entry.data and "ev_target" not in entry.data
    steps = hass.states.get("sensor.hems_plan").attributes["steps"]
    assert sum(s["ev_kw"] * s["hours"] for s in steps) == pytest.approx(4, abs=0.0002)
    hass.states.async_set("binary_sensor.request", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert hass.states.is_state("sensor.hems_plan", STATE_UNAVAILABLE)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_stored_energy_must_fit_capacity_and_limits_are_independent(hass):
    _measurements(hass)
    hass.states.async_set(
        "sensor.stored",
        "4600",
        {"unit_of_measurement": "Wh"},
        timestamp=NOW.timestamp(),
    )
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    flow = hass.config_entries.flow
    form = await flow.async_init("hems", context={"source": "user"})
    key = form["flow_id"]
    await flow.async_configure(key, SOURCES | {"soc_sensor": "sensor.stored"})
    await flow.async_configure(key, FORECAST)
    form = await flow.async_configure(key, {"capacity_kwh": 4.5})
    assert form["errors"] == {"capacity_kwh": "invalid_capacity"}
    for entity_id in ("sensor.house", "sensor.solis"):
        form = await flow.async_configure(key, {"charge_limit_sensor": entity_id})
        assert form["errors"] == {"base": "duplicate_sensor"}
    await flow.async_configure(key, {"capacity_kwh": 4.6})
    result = await flow.async_configure(
        key, {"import_sensor": "sensor.rates", "export_mode": "paired"}
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.hems_plan").attributes["soc_pct"] == 100
    assert await hass.config_entries.async_unload(result["result"].entry_id)


@pytest.mark.asyncio
async def test_optional_dashboard_measurements(hass):
    """Live sensors survive reconfiguration and cannot change the shadow plan."""
    boards, forecast = _frontend(hass)
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    dashboard = {
        "grid_power_sensor": "sensor.grid",
        "battery_charge_sensor": "sensor.charge",
        "battery_discharge_sensor": "sensor.discharge",
        "stored_energy_sensor": "sensor.stored",
        "solar_tomorrow_sensor": "sensor.total",
    }
    for sensor, value, unit in (
        ("sensor.grid", "-350", "W"),
        ("sensor.charge", "0", "W"),
        ("sensor.discharge", "-0.8", "kW"),
        ("sensor.stored", "2540", "Wh"),
        ("sensor.total", "8.9", "kWh"),
    ):
        hass.states.async_set(sensor, value, {"unit_of_measurement": unit})
    entry = await _configure(hass, prices, sources=SOURCES | {"dashboard": dashboard})
    assert "dashboard" not in entry.data
    assert dashboard.items() <= entry.data.items()
    live = (await boards[DASHBOARD_PATH].async_load(False))["views"][1]
    assert set(dashboard.values()) <= _tiles(live).keys()
    plan = hass.states.get("sensor.hems_plan")
    hass.states.async_set("sensor.grid", STATE_UNAVAILABLE)
    hass.states.async_set("sensor.total", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    forecast.assert_awaited_once()
    assert hass.states.get("sensor.hems_plan") is plan

    flow = hass.config_entries.flow
    form = await flow.async_init(
        "hems", context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    section = form["data_schema"].schema["dashboard"]
    assert section.options["collapsed"]
    assert {
        key.schema: key.description["suggested_value"] for key in section.schema.schema
    } == dashboard
    key = form["flow_id"]
    for field, value, error in [
        ("grid_power_sensor", "sensor.stored", {"dashboard": "invalid_power"}),
        ("stored_energy_sensor", "sensor.charge", {"dashboard": "invalid_energy"}),
        ("battery_charge_sensor", "sensor.house", {"base": "duplicate_sensor"}),
        ("grid_power_sensor", "sensor.hems_planned_grid_power", {"base": "own_sensor"}),
    ]:
        form = await flow.async_configure(key, SOURCES | {"dashboard": {field: value}})
        assert form["errors"] == error
    flow.async_abort(key)

    await _configure(
        hass, prices, sources=SOURCES | {"dashboard": {}}, reconfigure=entry
    )
    assert dashboard.keys().isdisjoint(entry.data)
    live = (await boards[DASHBOARD_PATH].async_load(False))["views"][1]
    assert set(dashboard.values()).isdisjoint(_tiles(live))
    assert await hass.config_entries.async_unload(entry.entry_id)


def _frontend(hass, mode="storage"):
    """Use HA's real HTTP router, panel and Lovelace registries without a socket."""
    hass.http = make_server(hass, _DEFAULT_CONFIG)
    setup_cors(hass.http.app, [])
    hass.data[frontend.DATA_EXTRA_MODULE_URL] = frontend.UrlManager(
        lambda *_: None, ["/local/user.js"]
    )
    ui = hass.data[lovelace.LOVELACE_DATA] = lovelace.LovelaceData(mode, {}, None, {})
    hass.config.components.add("frontend")
    forecast = _measurements(hass)
    _price(hass, "sensor.rates", 0.3, prices=_rows(0, 4, 0.3, buy=0.3, sell=0.1))
    return ui.dashboards, forecast


def _tiles(view):
    return {
        card["entity"]: card
        for section in view["sections"]
        for card in section["cards"]
        if card["type"] == "tile"
    }


async def _comparison(dashboards):
    config = await dashboards[DASHBOARD_PATH].async_load(False)
    return config["views"][2]["sections"][0]["cards"][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["storage", "yaml"])
async def test_managed_dashboard_lifecycle(hass, mode):
    """Follow entity selections and registry IDs across reconfigure and removal."""
    dashboards, _ = _frontend(hass, mode)
    modules = hass.data[frontend.DATA_EXTRA_MODULE_URL]
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", "other", "unrelated", suggested_object_id="hems_plan"
    )
    registry.async_get_or_create(
        "sensor",
        "forecast_solar",
        "forecast_id_energy_production_tomorrow",
        suggested_object_id="roof_estimate",
    )
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    entry = await _configure(hass, prices)
    board = dashboards[DASHBOARD_PATH]
    panel = hass.data[frontend.DATA_PANELS][DASHBOARD_PATH]
    assert panel.component_name == "lovelace" and panel.show_in_sidebar
    assert panel.sidebar_title == "HEMS" and panel.config == {"mode": "yaml"}
    assert await board.async_get_info() == {"mode": "yaml", "views": 4}
    with pytest.raises(HomeAssistantError):
        await board.async_save({})
    (module,) = (url for url in modules.urls if url.endswith("/hems-plan-card.js"))
    plan_base = module.rsplit("/", 1)[0]
    assert plan_base.startswith("/hems-assets/")
    (savings,) = (url for url in modules.urls if url.endswith("hems-savings-card.mjs"))
    savings_base = savings.rsplit("/", 1)[0]
    (comparison,) = modules.urls - {"/local/user.js", module, savings}
    base, name = comparison.rsplit("/", 1)
    assert name == "hems-comparison-card.mjs"
    assert base.startswith("/hems-assets/")
    assert modules.urls == {"/local/user.js", module, comparison, savings}
    config = json.loads(json_bytes(await board.async_json(False)))
    plan, live, compare, replay = config["views"]
    assert [view["path"] for view in config["views"]] == [
        "plan",
        "live",
        "compare",
        "savings",
    ]
    replay_card = replay["sections"][0]["cards"][0]
    assert replay_card["type"] == "custom:hems-savings-card"
    assert replay_card["load_sensor"] == "sensor.house"
    assert replay_card["solar_sensor"] == ["sensor.solis"]
    assert replay_card["capacity_kwh"] == entry.data["capacity_kwh"]
    assert "forecast_entry" not in replay_card and "vehicle_1" not in replay_card
    for side in ("buy", "sell"):
        assert (
            hass.states.get(replay_card[side]).attributes["state_class"]
            == "measurement"
        )
    assert compare["title"] == "Compare" and compare["type"] == "sections"
    (section,) = compare["sections"]
    assert section["column_span"] == compare["max_columns"] == 3
    (comparison_card,) = section["cards"]
    card = plan["sections"][0]["cards"][0]
    assert card["type"] == "custom:hems-managed-plan-card"
    assert card["charger"] == "none"
    assert card["entity"] != "sensor.hems_plan"
    assert comparison_card["plan"] == card["entity"]
    assert comparison_card["spot"] is None
    assert comparison_card["tax_net"] is None
    assert hass.states.get(card["entity"]).attributes["mode"] == "shadow"
    assert set(_tiles(live)) == {
        "sensor.house",
        "sensor.solis",
        "sensor.marstek",
        "sensor.roof_estimate",
        "sensor.hems_import_price",
        "sensor.hems_export_price",
    }
    assert len(live["sections"]) == 2
    assert "history-graph" not in json.dumps(live)

    registry.async_update_entity(card["entity"], new_entity_id="sensor.renamed_plan")
    registry.async_update_entity(
        "sensor.hems_import_price", new_entity_id="sensor.renamed_rate"
    )
    plan, live, _, _ = (await board.async_load(False))["views"]
    assert plan["sections"][0]["cards"][0]["entity"] == "sensor.renamed_plan"
    assert "sensor.renamed_rate" in _tiles(live)
    assert await _comparison(dashboards) == comparison_card | {
        "plan": "sensor.renamed_plan",
        "buy": "sensor.renamed_rate",
    }

    hass.config.components.add("history")
    for entity in ("sensor.east", "sensor.west", "sensor.charging", "sensor.grid"):
        hass.states.async_set(
            entity, "0", {"unit_of_measurement": "W"}, timestamp=NOW.timestamp()
        )
    await _configure(
        hass,
        prices,
        reconfigure=entry,
        sources=SOURCES
        | {
            "solar_sensor": ["sensor.east", "sensor.west"],
            "forecast_source": "none",
            "ev_power": "sensor.charging",
            "dashboard": {"grid_power_sensor": "sensor.grid"},
        },
    )
    assert list(dashboards) == [DASHBOARD_PATH]
    assert modules.urls == {"/local/user.js", module, comparison, savings}
    routes = [r.canonical for r in hass.http.app.router.resources()]
    assert sorted(routes) == sorted(
        [
            module,
            f"{plan_base}/charging-windows.mjs",
            comparison,
            f"{base}/comparison.mjs",
            f"{base}/comparison-history.mjs",
            *[f"{savings_base}/{file.name}" for file in hems_dashboard.SAVINGS_FILES],
        ]
    )
    plan, live, _, _ = (await dashboards[DASHBOARD_PATH].async_load(True))["views"]
    assert plan["sections"][0]["cards"][0]["entity"] == "sensor.renamed_plan"
    assert plan["sections"][0]["cards"][0]["charger"] == "observe"
    assert set(_tiles(live)) == {
        "sensor.house",
        "sensor.grid",
        "sensor.east",
        "sensor.west",
        "sensor.marstek",
        "sensor.renamed_rate",
        "sensor.hems_export_price",
        "sensor.charging",
    }
    updated = (await board.async_load(False))["views"][3]["sections"][0]["cards"][0]
    assert updated["buy"] == "sensor.renamed_rate"
    assert updated["solar_sensor"] == ["sensor.east", "sensor.west"]
    assert updated["ev_power"] == "sensor.charging"
    assert "observe only" in live["sections"][2]["cards"][0]["heading"]
    charts = [section["cards"][-1] for section in live["sections"]]
    assert all(
        c["type"] == "history-graph" and c["hours_to_show"] == 24 for c in charts
    )
    assert [[v["entity"] for v in c["entities"]] for c in charts] == [
        ["sensor.house", "sensor.grid"],
        ["sensor.east", "sensor.west"],
        ["sensor.charging"],
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not dashboards and not frontend.async_panel_exists(hass, DASHBOARD_PATH)
    assert modules.urls == {"/local/user.js"}


@pytest.mark.asyncio
async def test_manual_comparison_with_disabled_sensors(hass):
    """Keep annual inputs available, without passing disabled entities to the card."""
    boards, _ = _frontend(hass)
    entry = await _configure(
        hass, {"import_sensor": "sensor.rates", "export_mode": "paired"}
    )
    registry = er.async_get(hass)
    initial = await _comparison(boards)
    for key in ("plan", "buy", "sell"):
        registry.async_update_entity(
            initial[key], disabled_by=er.RegistryEntryDisabler.USER
        )
    plan, _, compare, replay = (await boards[DASHBOARD_PATH].async_load(False))["views"]
    assert plan["sections"][0]["cards"][0]["type"] == "markdown"
    assert replay["sections"][0]["cards"][0]["buy"] is None
    assert compare["sections"][0]["cards"] == [
        initial | {"plan": None, "buy": None, "sell": None}
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("bundle", ["COMPARISON_FILES", "PLAN_FILES", "SAVINGS_FILES"])
async def test_dependency_changes_invalidate_all_modules(
    hass, tmp_path, monkeypatch, bundle
):
    """Version the entry point and all relative imports on any file change."""
    _frontend(hass)
    files = tuple(tmp_path / path.name for path in getattr(hems_dashboard, bundle))
    for path in files:
        path.write_text("export default 0")
    monkeypatch.setattr(hems_dashboard, bundle, files)
    modules = hass.data[frontend.DATA_EXTRA_MODULE_URL]
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    entry = await _configure(hass, prices)
    original = modules.urls
    bases = set()
    for index in range(len(files) + 1):
        if index:
            files[index - 1].write_text("export default 1")
            await _configure(hass, prices, reconfigure=entry)
        (url,) = (url for url in modules.urls if url.endswith(files[0].name))
        base = url.rsplit("/", 1)[0]
        assert base not in bases
        bases.add(base)
        routes = {route.canonical for route in hass.http.app.router.resources()}
        assert {f"{base}/{file.name}" for file in files} <= routes
        assert modules.urls == {url} | {
            m for m in original if not m.endswith(files[0].name)
        }
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_existing_frontend_module_survives_unload(hass):
    """A module registered by the user belongs to the user across entry reloads."""
    _frontend(hass)
    modules = hass.data[frontend.DATA_EXTRA_MODULE_URL]
    prices = {"import_sensor": "sensor.rates", "export_mode": "paired"}
    entry = await _configure(hass, prices)
    (comparison,) = (
        url for url in modules.urls if url.endswith("hems-comparison-card.mjs")
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
    frontend.add_extra_js_url(hass, comparison)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert modules.urls == {"/local/user.js", comparison}


@pytest.mark.asyncio
async def test_existing_dashboard_and_read_only_charger(hass):
    """A user-created dashboard and writable input helpers must stay untouched."""
    dashboards, _ = _frontend(hass)
    owned = LovelaceStorage(
        hass, {"id": "existing", "title": "HEMS", "url_path": DASHBOARD_PATH}
    )
    dashboards[DASHBOARD_PATH] = owned
    frontend.async_register_built_in_panel(
        hass, "other", frontend_url_path=f"{DASHBOARD_PATH}-2"
    )
    hass.states.async_set("input_boolean.request", "on")
    hass.states.async_set("input_number.needed", "1", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.car", "0", {"unit_of_measurement": "W"})
    entry = await _configure(
        hass,
        {"import_sensor": "sensor.rates", "export_mode": "paired"},
        sources=SOURCES
        | {
            "ev_power": "sensor.car",
            "ev_mode": "input_boolean.request",
            "ev_remaining": "input_number.needed",
        },
        charger={"ev_active_states": ["on"]},
    )
    board = dashboards[f"{DASHBOARD_PATH}-3"]
    assert board.config["title"] == "HEMS (managed)"
    plan, live, _, _ = (await board.async_load(False))["views"]
    assert plan["sections"][0]["cards"][0]["charger"] == "schedule"
    assert live["sections"][2]["cards"][0]["heading"] == "EV charger"
    for helper in ("input_boolean.request", "input_number.needed"):
        tile = _tiles(live)[helper]
        assert tile["tap_action"] == tile["icon_tap_action"] == {"action": "none"}
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert dashboards == {DASHBOARD_PATH: owned}
    assert frontend.async_panel_exists(hass, f"{DASHBOARD_PATH}-2")


@pytest.mark.asyncio
async def test_dashboard_error_leaves_sensors_available(hass, caplog):
    """An incompatible UI must not disable sensor updates or leave a stale card."""
    dashboards, _ = _frontend(hass)
    with patch.object(
        frontend, "async_register_built_in_panel", side_effect=ValueError("collision")
    ):
        entry = await _configure(
            hass, {"import_sensor": "sensor.rates", "export_mode": "paired"}
        )
    assert "Could not register the HEMS dashboard" in caplog.text
    assert not dashboards
    assert hass.data[frontend.DATA_EXTRA_MODULE_URL].urls == {"/local/user.js"}
    assert _rate(hass, "import") == 0.3
    assert await hass.config_entries.async_unload(entry.entry_id)
