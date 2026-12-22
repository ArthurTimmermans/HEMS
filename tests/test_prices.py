"""Supplier formats and independent rate horizons, using synthetic HA states."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.hems.prices import HOUR, NL, entity_prices

NOW = datetime(2027, 1, 1, 22, tzinfo=UTC)
FIXED = {"import_sensor": "in", "export_mode": "fixed", "fixed_export": 0.1}
FLEX = {
    "import_sensor": "in",
    "export_mode": "flex",
    "market_sensor": "spot",
    "purchase_fee_net": 0.02,
    "sale_fee_gross": 0.005,
    "market_includes_vat": True,
}


def sensor(state="0.28", reported=NOW, **attributes):
    return SimpleNamespace(state=state, last_reported=reported, attributes=attributes)


def row(stamp, **data):
    return {
        "start": stamp.astimezone(NL).isoformat(),
        "end": (stamp + HOUR).astimezone(NL).isoformat(),
        **data,
    }


def test_budget_uses_contract_price_and_date_even_with_stale_scalar():
    rates = {
        "in": sensor(
            "0.55",
            raw_today=[row(NOW, price=0.27, site_price=0.2299)],
            raw_tomorrow=[row(NOW + HOUR, price=0.02, site_price=0.0121)],
            tomorrow_valid=True,
        )
    }
    result = entity_prices(
        {"import_sensor": "in", "export_mode": "budget", "tax_net": 0.09},
        rates.get,
        NOW,
        [],
    )
    assert [p.import_price for p in result] == [0.27, 0.02]
    assert [p.export_price for p in result] == pytest.approx([0.1, -0.08])
    assert [p.spot for p in result] == pytest.approx([0.1, -0.08])
    rates["in"].attributes["tomorrow_valid"] = False
    assert len(entity_prices(FIXED, rates.get, NOW, [])) == 1


def test_budget_spot_excludes_bonus_and_personal_import_charges():
    noon = NOW.replace(hour=11)
    state = sensor(raw_today=[row(noon, price=0.28, site_price=0.2299)])
    settings = {
        "import_sensor": "in",
        "export_mode": "budget",
        "tax_net": 0.09,
        "export_meter": "exported",
    }
    (price,) = entity_prices(settings, lambda _: state, noon, [])
    assert price.import_price == 0.28
    assert price.spot == pytest.approx(0.10)
    assert price.bonus == pytest.approx(0.03)
    assert price.export_price == pytest.approx(0.13)


@pytest.mark.parametrize("includes_vat", [True, False])
def test_vattenfall_forecast_aliases_and_separate_spot_schedule(includes_vat):
    # The forecast entity carries display text and two names for the same list.
    imports = [row(NOW + i * HOUR, value=0.25, unit="€/kWh") for i in range(3)]
    values = [0.121, 0, -0.121] if includes_vat else [0.1, 0, -0.1]
    market = [row(NOW + i * HOUR, value=v, unit="€/kWh") for i, v in enumerate(values)]
    rates = {
        "in": sensor("23:00-00:00", forecast_blocks=imports, forecast=imports),
        "spot": sensor("23:00-00:00", forecast=market),
    }
    result = entity_prices(
        FLEX | {"market_includes_vat": includes_vat}, rates.get, NOW, []
    )
    assert [p.import_price for p in result] == [0.25] * 3
    assert [p.spot for p in result] == pytest.approx([0.1, 0, -0.1])
    assert [p.export_price for p in result] == pytest.approx([0.095, 0.005, -0.045])


@pytest.mark.parametrize(
    "settings",
    [
        FIXED,
        {"import_sensor": "in", "export_mode": "paired"},
        {"import_sensor": "in", "export_mode": "sensor", "export_sensor": "out"},
    ],
)
def test_generic_rates_do_not_infer_spot_from_other_fields(settings):
    source = sensor(prices=[row(NOW, buy=0.3, sell=0.1, market=0.05, site_price=0.2)])
    (price,) = entity_prices(settings, lambda _: source, NOW, [])
    assert price.spot is None


@pytest.mark.parametrize(
    "settings",
    [FLEX, {"import_sensor": "in", "export_mode": "budget", "tax_net": 0.09}],
)
def test_missing_market_source_never_falls_back_to_buy_or_sell(settings):
    rates = {"in": sensor(prices=[row(NOW, buy=0.3, sell=0.1)])}
    with pytest.raises(ValueError):
        entity_prices(settings, rates.get, NOW, [])


def test_flex_minimum_expires_in_2030():
    now = datetime(2029, 12, 31, 22, tzinfo=UTC)
    rows = [row(now + i * HOUR, price=0.01) for i in range(2)]
    rates = {"in": sensor(prices=rows), "spot": sensor(prices=rows)}
    result = entity_prices(FLEX | {"market_includes_vat": False}, rates.get, now, [])
    assert [p.export_price for p in result] == pytest.approx([0.010, 0.005])


def test_vattenfall_hourly_prices_and_net_export_feed_have_different_units():
    hours = [
        {
            "from": (NOW + i * HOUR).isoformat(),
            "to": (NOW + (i + 1) * HOUR).isoformat(),
            "price": 0.33,
            "price_excl_vat": 0.27,
        }
        for i in range(3)
    ]
    states = {
        "in": sensor(hourly_prices=hours, unit_of_measurement="EUR/kWh"),
        "out": sensor(
            prices=[row(NOW, value=5), row(NOW + HOUR, value=-1)],
            unit_of_measurement="ct/kWh",
        ),
    }
    settings = {"import_sensor": "in", "export_mode": "sensor", "export_sensor": "out"}
    data = entity_prices(settings, states.get, NOW, [])
    assert [p.import_price for p in data] == [0.33, 0.33]
    assert [p.export_price for p in data] == [0.05, -0.01]


@pytest.mark.parametrize(("month", "day", "hours"), [(3, 28, 23), (10, 31, 25)])
def test_dst_settlement_hours_are_distinct(month, day, hours):
    start = datetime(2027, month, day, tzinfo=NL).astimezone(UTC)
    rows = [row(start + i * HOUR, price=i) for i in range(hours)]
    prices = entity_prices(FIXED, lambda _: sensor(raw_today=rows), start, [])
    assert [p.import_price for p in prices] == list(range(hours))


@pytest.mark.parametrize(
    "bad",
    [
        sensor("unavailable"),
        sensor(reported=NOW - HOUR, unit_of_measurement="EUR/kWh"),
        sensor("0.12", unit_of_measurement="USD/kWh"),
        sensor("abc"),
        sensor(raw_today=[]),
        sensor(raw_today=[row(NOW, price=None)]),
        sensor(raw_today=[row(NOW, price=True)]),
        sensor(
            forecast_blocks=[
                row(NOW, value=0.2, end=(NOW + timedelta(minutes=15)).isoformat())
            ]
        ),
        sensor(
            hourly_prices=[
                {
                    "from": NOW.isoformat(),
                    "to": (NOW + HOUR * 2).isoformat(),
                    "price": 0.1,
                }
            ]
        ),
    ],
)
def test_bad_unavailable_or_expired_rates_are_not_extrapolated(bad):
    with pytest.raises(ValueError):
        entity_prices(FIXED, lambda _: bad, NOW, [])


def test_dated_forecast_precedes_current_only_scalar():
    states = {
        "in": sensor("0.42", unit_of_measurement="€/kWh"),
        "future": sensor(
            prices=[row(NOW, price=220), row(NOW + HOUR, price=110)],
            unit_of_measurement="EUR/MWh",
        ),
    }
    result = entity_prices(FIXED | {"import_forecast": "future"}, states.get, NOW, [])
    assert [r.import_price for r in result] == [0.22, 0.11]
    assert [r.export_price for r in result] == [0.1, 0.1]
