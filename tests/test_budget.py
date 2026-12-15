"""Offline tests for Budget's public page format and January 2027 terms."""

import json
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from zoneinfo import ZoneInfo

from custom_components.hems.budget import budget_price, parse_budget

NL = ZoneInfo("Europe/Amsterdam")
HOUR = timedelta(hours=1)
START = datetime(2027, 1, 1, 11, tzinfo=UTC)


def _row(start: datetime, market=0.1, tax=0.09):
    return {
        "Start": start.astimezone(NL).strftime("%Y-%m-%d %H:%M:%S"),
        "End": (start + HOUR).astimezone(NL).strftime("%Y-%m-%d %H:%M:%S"),
        "Commodity": {"AmountNet": market},
        "EnergyTax": {"AmountNet": tax},
        "TotalTariff": {"AmountGross": 99.0},
    }


def _page(*days):
    data = [{"ElectricityTariffs": rows} for rows in days]
    script = json.dumps({"props": {"pageProps": {"tariffDays": data}}})
    return f'<script id="__NEXT_DATA__" type="application/json">{script}</script>'


class BudgetPageTest(TestCase):
    def test_from_current_hour_including_next_day_with_own_tax(self):
        evening = datetime(2026, 12, 31, 22, tzinfo=UTC)
        html = _page(
            [_row(evening - HOUR), _row(evening, market=0.10)],
            [_row(evening + HOUR, market=0.11, tax=0.08)],
        )
        prices = parse_budget(html, evening + timedelta(minutes=45), fee_net=0.015)
        self.assertEqual([p.start for p in prices], [evening, evening + HOUR])
        self.assertAlmostEqual(prices[0].import_price, (0.10 + 0.015 + 0.09) * 1.21)
        self.assertAlmostEqual(prices[1].import_price, (0.11 + 0.015 + 0.08) * 1.21)
        self.assertAlmostEqual(prices[1].export_price, 0.11)

    def test_tax_override_and_unpublished_tomorrow(self):
        html = _page([_row(START, tax=None)], None)
        prices = parse_budget(html, START, fee_net=0.01, tax_net=0.07, vat=0.10)
        self.assertEqual(len(prices), 1)
        self.assertAlmostEqual(prices[0].import_price, 0.18 * 1.1)

    def test_no_interpolation_through_gap(self):
        html = _page([_row(START), _row(START + HOUR * 2)])
        self.assertEqual(len(parse_budget(html, START, fee_net=0)), 1)

    def test_invalid_tariffs_and_stale_page(self):
        for html in (
            "<html></html>",
            _page(),
            _page([_row(START - HOUR)]),
            _page([_row(START), _row(START)]),
            _page([_row(START, market=float("nan"))]),
            _page([_row(START, tax=None)]),
            _page([_row(START) | {"End": "2027-01-01 12:15:00"}]),
            _page([{"Start": "2027-01-01 12:00:00"}]),
        ):
            with self.subTest(html=html), self.assertRaises(ValueError):
                parse_budget(html, START, fee_net=0)

    def test_daylight_saving_changes(self):
        for month, day, count in [(3, 28, 23), (10, 31, 25)]:
            midnight = datetime(2027, month, day, tzinfo=NL).astimezone(UTC)
            rows = [_row(midnight + i * HOUR, i / 100) for i in range(count)]
            prices = parse_budget(_page(rows), midnight, fee_net=0)
            self.assertEqual(len(prices), count)
            for i, price in enumerate(prices):
                self.assertEqual(price.start, midnight + i * HOUR)
                self.assertAlmostEqual(price.market, i / 100)

    def test_one_of_two_repeated_hours_missing(self):
        autumn = datetime(2027, 10, 31, 1, tzinfo=UTC)
        with self.assertRaises(ValueError):
            parse_budget(_page([_row(autumn)]), autumn, fee_net=0)


class BudgetTariffTest(TestCase):
    def test_negative_market_is_distinct_from_negative_import(self):
        prices = parse_budget(
            _page([_row(START, -0.02), _row(START + HOUR, -0.20)]),
            START,
            fee_net=0.01,
            bonus_enabled=True,
        )
        self.assertGreater(prices[0].import_price, 0)
        self.assertLess(prices[1].import_price, 0)
        self.assertEqual([p.export_price for p in prices], [-0.02, -0.20])
        self.assertEqual([p.bonus for p in prices], [0, 0])

    def test_bonus_local_windows_and_launch(self):
        for moment, value in (
            ("2026-12-31T12:00Z", 0.0),
            ("2027-01-01T07:00Z", 0.0),
            ("2027-01-01T08:00Z", 0.03),
            ("2027-01-01T16:00Z", 0.0),
            ("2027-06-01T03:00Z", 0.03),
            ("2027-06-01T20:00Z", 0.0),
        ):
            start = datetime.fromisoformat(moment)
            price = budget_price(start, 0.1, fee_net=0, tax_net=0, bonus_enabled=True)
            self.assertAlmostEqual(price.bonus, value, msg=moment)

    def test_bonus_opt_in_and_caps(self):
        html = _page([_row(START, 0.25)])
        self.assertEqual(parse_budget(html, START, fee_net=0)[0].bonus, 0)
        for exported, value in [(4999, 0.31), (5000, 0.25)]:
            price = parse_budget(
                html, START, fee_net=0, exported_kwh=exported, bonus_enabled=True
            )[0]
            self.assertAlmostEqual(price.export_price, value)

    def test_rejects_bad_contract_parameters_and_naive_time(self):
        with self.assertRaises(ValueError):
            budget_price(START, 0.1, fee_net=0, tax_net=0.09, vat=21)
        with self.assertRaises(ValueError):
            budget_price(START.replace(tzinfo=None), 0.1, fee_net=0, tax_net=0.09)
