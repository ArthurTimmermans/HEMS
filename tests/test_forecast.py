"""Tests for time-weighted demand, solar adapters and short-term correction."""

from datetime import UTC, datetime, timedelta
from unittest import TestCase
from zoneinfo import ZoneInfo

from custom_components.hems.forecast import forecast, load_profile, solar_profile

HOUR = timedelta(hours=1)
AMSTERDAM = ZoneInfo("Europe/Amsterdam")
START = datetime(2027, 1, 1, 10, tzinfo=UTC)  # 11:00 in the Netherlands


class LoadProfileTest(TestCase):
    def test_irregular_sampling_and_hour_boundaries(self):
        readings = [
            (START + timedelta(minutes=45), 3),
            (START + timedelta(minutes=15), 1),
            (START, 1),
            (START + timedelta(minutes=90), 5),
            (START + 2 * HOUR, 15),  # current incomplete hour
        ]
        now = START + timedelta(hours=2, minutes=20)
        self.assertEqual(load_profile(readings, now), {11: 1.5, 12: 4})

    def test_missing_and_invalid_intervals_do_not_become_zeroes(self):
        readings = [
            (START, 1),
            (START + HOUR, -10),
            (START + 2 * HOUR, float("nan")),
            (START + 3 * HOUR, 0),
            (START + 24 * HOUR, 3),
        ]
        self.assertEqual(load_profile(readings, START + 25 * HOUR), {11: 2, 14: 0})

    def test_clocks_go_forward(self):
        spring = datetime(2027, 3, 28, tzinfo=UTC)
        readings = [(spring, 1), (spring + HOUR, 2)]
        self.assertEqual(load_profile(readings, spring + 2 * HOUR), {1: 1, 3: 2})

    def test_clocks_go_back(self):
        autumn = datetime(2027, 10, 31, 2, tzinfo=AMSTERDAM)
        readings = [(autumn, 1), (autumn.replace(fold=1), 3)]
        self.assertEqual(load_profile(readings, autumn + HOUR), {2: 2})


class SolarProfileTest(TestCase):
    def test_forecast_solar_uses_wh_preferentially(self):
        raw = {
            "watts": {"2027-01-01T11:00:00+01:00": 300},
            "wh_period": {
                "2027-01-01T11:00:00+01:00": 500,
                "2027-01-01T11:30:00+01:00": 700,
            },
        }
        self.assertAlmostEqual(solar_profile(raw)[START], 1.2)
        self.assertEqual(solar_profile({"watts": raw["watts"]}), {START: 0.3})

    def test_solcast_kw_averaged_across_half_hours(self):
        rows = [
            {"period_start": START, "pv_estimate": 2},
            {"period_start": "2027-01-01T10:30:00Z", "pv_estimate": 4},
        ]
        self.assertEqual(solar_profile({"detailedForecast": rows}), {START: 3})
        self.assertEqual(solar_profile(rows + [rows[0]]), {START: 3})

    def test_simple_local_mapping_and_malformed_data(self):
        self.assertEqual(
            solar_profile(
                {
                    "2027-01-01 11:00:00": "0.85",
                    "2027-01-01 12:00:00": 0,
                    "2027-01-01 13:00:00": "unavailable",
                    "2027-01-01 14:00:00": float("inf"),
                    "2027-01-01 15:00:00": -1,
                    "2027-03-28 02:00:00": 2,
                    "2027-10-31 02:00:00": 2,
                    "invalid": 5,
                }
            ),
            {START: 0.85, START + HOUR: 0},
        )

    def test_distinct_utc_offsets_at_clock_change(self):
        autumn = datetime(2027, 10, 31, tzinfo=UTC)
        raw = {"2027-10-31T02:00:00+02:00": 1, "2027-10-31T02:00:00+01:00": 2}
        self.assertEqual(solar_profile(raw), {autumn: 1, autumn + HOUR: 2})


class ForecastTest(TestCase):
    def test_live_correction_only_during_current_hour(self):
        self.assertEqual(
            forecast(
                [START, START + HOUR],
                START + timedelta(minutes=30),
                {11: 1, 12: 1.5},
                {START: 3, START + HOUR: 4},
                2,
                1,
            ),
            [(1.5, 2), (1.5, 4)],
        )

    def test_late_update_and_gaps(self):
        self.assertEqual(
            forecast(
                [START, START + HOUR],
                START + timedelta(minutes=59),
                {11: 1, 13: 3, 14: 12},
                {START: 3},
                4,
                2,
            ),
            [(4, 2), (3, 0)],
        )

    def test_cold_start(self):
        self.assertEqual(
            forecast([START, START + HOUR], START, {}, {}, 1, 2),
            [(1, 2), (1, 0)],
        )

    def test_bad_live_measurements(self):
        with self.assertRaises(ValueError):
            forecast([START], START, {}, {}, float("nan"), 2)
        with self.assertRaises(ValueError):
            forecast([START], START.replace(tzinfo=None), {}, {}, 1, 2)
