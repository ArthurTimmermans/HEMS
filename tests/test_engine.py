"""End-to-end planning cases independent of the HA runtime."""

import json
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.hems.engine import (
    HOUR,
    NL,
    Readings,
    calculate,
    household_history,
    next_departure,
)
from custom_components.hems.planner import Config
from custom_components.hems.prices import Price, entity_prices
from scripts.preview import example

NOW = datetime(2027, 1, 15, 19, tzinfo=UTC)  # 20:00 CET
SETTINGS = asdict(Config(grid_kw=3)) | {
    "ev_max_kw": 11,
    "ready_by": "01:00",
    "ev_target": 12,
}
READINGS = Readings(0.5, 0, 60, connected=True, session_kwh=2)
HISTORY = dict.fromkeys(range(24), 0.5)


def sensor_prices(rows, now):
    state = SimpleNamespace(state="0.5", attributes={"prices": rows})
    return entity_prices(
        {"import_sensor": "sensor.paired", "export_mode": "paired"},
        lambda _: state,
        now,
        [],
    )


def rates(count=4):
    return [Price(NOW + i * HOUR, 0.25, 0.1) for i in range(count)]


def test_deferral_respects_grid_and_household_before_departure():
    _, data = calculate(SETTINGS, NOW, rates(), READINGS, HISTORY, {}, [])
    # Only one unpriced hour before departure. Charger power exceeds site capacity.
    assert data["deferred_kwh"] == 2.5
    assert sum(s["ev_kw"] for s in data["steps"]) == pytest.approx(7.5)
    assert data["unmet_kwh"] == 0
    assert any("Tomorrow" in message for message in data["warnings"])


def test_published_tomorrow_unblocks_cheapest_slot():
    prices = rates(6)
    prices[4] = replace(prices[4], import_price=-0.08)
    _, data = calculate(SETTINGS, NOW, prices, READINGS, HISTORY, {}, [])
    assert data["deferred_kwh"] == 0
    assert data["steps"][4]["ev_kw"] == pytest.approx(2.5)
    assert sum(s["ev_kw"] for s in data["steps"]) == pytest.approx(10)
    assert data["steps"][5]["ev_kw"] == 0  # after departure


def test_ev_not_requested_skips_session():
    for reading in (
        replace(READINGS, connected=False),
        replace(READINGS, session_kwh=12),
    ):
        _, data = calculate(SETTINGS, NOW, rates(), reading, HISTORY, {}, [])
        assert all(s["ev_kw"] == 0 for s in data["steps"])
        assert data["savings"]["ev"] is None


def test_subcent_projected_savings_keep_wear_and_conversion_losses_separate():
    prices = [Price(NOW, 0.1, 0.02), Price(NOW + HOUR, 0.145, 0.05)]
    _, data = calculate(
        SETTINGS,
        NOW,
        prices,
        Readings(1, 0, 50),
        dict.fromkeys(range(24), 1),
        {},
        [],
    )
    # 0.8 kWh bought, 0.72 kWh returned, wear only on energy delivered.
    assert data["savings"] == {
        "charge_kwh": 0.8,
        "discharge_kwh": 0.72,
        "solar_kwh": 0.0,
        "gross": 0.0244,
        "wear": 0.0216,
        "wear_per_kwh": 0.03,
        "efficiency": 0.9,
        "net": 0.0028,
        "ev": None,
        "solar": 0.0,
    }
    assert data["savings"]["net"] == round(data["baseline"] - data["cost"], 5)


def test_prices_stop_at_gap_and_first_interval_is_partial():
    stamp = NOW.astimezone(NL)
    raw = [
        {"start": (stamp + i * HOUR).isoformat(), "buy": -0.02, "sell": -0.1}
        for i in (-1, 0, 1, 3)
    ]
    now = NOW + timedelta(minutes=45)
    prices = sensor_prices(raw, now)
    assert [p.start for p in prices] == [NOW, NOW + HOUR]
    _, data = calculate(
        SETTINGS | {"ev_target": 14}, now, prices, READINGS, HISTORY, {}, []
    )
    assert data["steps"][0]["hours"] == 0.25
    assert data["steps"][0]["start"] == now.astimezone(NL).isoformat()
    assert data["unmet_kwh"] > 0
    assert any(
        "gap" in message.lower() or "missing hour" in message
        for message in data["warnings"]
    )


@pytest.mark.parametrize(
    "value",
    [
        [],
        [{"start": "2027-01-15T20:00:00", "buy": 0.5, "sell": 0.1}],
        [{"start": NOW.isoformat(), "buy": float("inf"), "sell": 1}],
        [{"start": NOW.isoformat(), "buy": 0.2, "sell": 0.1}] * 2,
    ],
)
def test_bad_sensor_prices(value):
    with pytest.raises(ValueError):
        sensor_prices(value, NOW)


def test_bonus_conservative_when_near_delivery_year_cap():
    now = NOW - 8 * HOUR
    prices = [Price(now + HOUR * i, 0.2541, 0.13, 0.03, spot=0.1) for i in range(2)]
    _, data = calculate(
        SETTINGS,
        now,
        prices,
        Readings(0.5, 2, 60),
        HISTORY,
        {p.start: 2 for p in prices},
        [],
        4998,
    )
    assert [s["sell"] for s in data["steps"]] == [0.13, 0.1]
    assert [s["spot"] for s in data["steps"]] == [0.1, 0.1]
    assert any("ZonneBonus" in w for w in data["warnings"])


def test_spot_is_optional_per_interval_and_does_not_change_dispatch_or_cost():
    now = NOW + timedelta(minutes=15)
    prices = rates()
    spots = [-0.12345678, 0, None, 0.23456789]
    enriched = [replace(p, spot=v) for p, v in zip(prices, spots, strict=True)]
    expected = calculate(SETTINGS, now, prices, READINGS, HISTORY, {}, [])
    title, data = calculate(SETTINGS, now, enriched, READINGS, HISTORY, {}, [])
    for step, spot in zip(data["steps"], spots, strict=True):
        if spot is None:
            assert "spot" not in step
        else:
            assert step.pop("spot") == spot
    assert (title, data) == expected


def test_profile_removes_car_and_rejects_hours_without_matching_ev_data():
    start = NOW.timestamp() - 2 * 3600
    rows = {
        "house": [{"start": start, "mean": 8}, {"start": start + 3600, "mean": 10}],
        "car": [{"start": start, "mean": 7.5}],
    }
    assert household_history(rows, "house", "car", NOW) == {18: 0.5}
    assert household_history(rows, "house", None, NOW) == {18: 8, 19: 10}


def test_departure_clock_changes():
    assert next_departure(datetime(2027, 3, 28, tzinfo=UTC), "02:30") == datetime(
        2027, 3, 28, 1, tzinfo=UTC
    )
    assert next_departure(datetime(2027, 10, 31, tzinfo=UTC), "02:30") == datetime(
        2027, 10, 31, 0, 30, tzinfo=UTC
    )


def test_preview_is_an_actual_two_day_simulation():
    data = example()["attributes"]
    assert data["mode"] == "demo"
    assert data["steps"][0]["buy"] < 0
    assert data["steps"][0]["pv_kw"] == 0
    assert data["cost"] < data["baseline"]
    assert data["unmet_kwh"] == 0
    assert all(s["battery_kw"] >= 0 for s in data["steps"] if s["ev_kw"])
    assert data["steps"][-1]["soc_pct"] == data["soc_pct"]
    savings = data["savings"]
    assert savings["solar"] > 0
    assert savings["solar_kwh"] < savings["charge_kwh"]
    assert savings["ev"] == 0  # EV energy is already delivered as early as possible
    assert savings["net"] == pytest.approx(savings["gross"] - savings["wear"])
    json.dumps(data, allow_nan=False)


@pytest.mark.parametrize("connected", [True, False])
def test_vehicle_advice_never_changes_schedule_or_double_counts_ev(connected):
    readings = replace(READINGS, load_kw=1.5, ev_kw=1.0, connected=connected)
    args = (NOW, rates(), readings, HISTORY, {})
    original = calculate(SETTINGS, *args, [])
    title, data = calculate(SETTINGS | {"vehicle_2": {"max_kw": 7}}, *args, [])
    assert data.pop("vehicle_grid_kw") == 3
    assert data.pop("vehicle_observed_kw") == (0 if connected else 1.0)
    assert (title, data) == original
