"""Budget Thuis marginal export prices and optional ZonneBonus."""

from datetime import UTC, datetime
from unittest import TestCase

from custom_components.hems.budget import budget_export

START = datetime(2027, 1, 1, 11, tzinfo=UTC)


class BudgetExportTest(TestCase):
    def test_bonus_is_opt_in(self):
        self.assertEqual(budget_export(START, 0.1), (0.1, 0.0))

    def test_nonpositive_market_is_preserved(self):
        for market in (-0.20, -0.02, 0.0):
            self.assertEqual(
                budget_export(START, market, bonus_enabled=True), (market, 0.0)
            )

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
            price, bonus = budget_export(start, 0.1, bonus_enabled=True)
            self.assertAlmostEqual(bonus, value, msg=moment)
            self.assertAlmostEqual(price, 0.1 + value, msg=moment)

    def test_price_and_delivery_year_caps(self):
        for exported, expected in [(4999, 0.06), (5000, 0.0), (5001, 0.0)]:
            price, bonus = budget_export(
                START, 0.25, exported_kwh=exported, bonus_enabled=True
            )
            self.assertAlmostEqual(bonus, expected)
            self.assertAlmostEqual(price, 0.25 + expected)

    def test_rejects_bad_inputs(self):
        for value in (float("nan"), float("inf"), -float("inf"), False, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                budget_export(START, value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                budget_export(START, 0.1, exported_kwh=value)
        with self.assertRaises(ValueError):
            budget_export(START, 0.1, exported_kwh=-1)
        with self.assertRaises(ValueError):
            budget_export(START.replace(tzinfo=None), 0.1)
