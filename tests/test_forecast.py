"""Tests for time-weighted demand, solar adapters and short-term correction."""

from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from unittest import TestCase
from zoneinfo import ZoneInfo

from custom_components.hems.forecast import (
    entity_solar,
    forecast,
    load_profile,
    solar_profile,
)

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


class EntitySolarTest(TestCase):
    def test_native_priority_and_explicit_selection(self):
        attrs = {
            "wh_period": {START.isoformat(): 700},
            "watts": {START.isoformat(): 500},
            "forecast": {START.isoformat(): 2},
        }
        self.assertAlmostEqual(entity_solar(attrs)[START], 0.7)
        self.assertEqual(entity_solar(attrs, "watts"), {START: 0.5})
        self.assertEqual(entity_solar(attrs, " forecast "), {START: 2})
        self.assertEqual(entity_solar(attrs, "missing"), {})
        self.assertEqual(entity_solar(attrs | {"wh_period": {}}), {START: 0.5})

    def test_solcast_read_only_attributes(self):
        half_hourly = (
            MappingProxyType({"period_start": START, "pv_estimate": 1}),
            MappingProxyType({"period_start": START + HOUR / 2, "pv_estimate": 3}),
        )
        attrs = MappingProxyType(
            {
                "detailedHourly": ({"period_start": START, "pv_estimate": 1.99},),
                "detailedForecast": half_hourly,
                "custom": half_hourly,
            }
        )
        self.assertEqual(entity_solar(attrs), {START: 1.99})
        self.assertEqual(entity_solar(attrs, "detailedForecast"), {START: 2})
        self.assertEqual(entity_solar(attrs, "custom", "Wh"), {START: 2})
        self.assertEqual(entity_solar({"detailedForecast": half_hourly}), {START: 2})

    def test_generic_maps_and_lists_in_power_or_interval_energy(self):
        for unit, result in (("W", 0.75), ("kW", 750), ("Wh", 1.5), ("kWh", 1500)):
            with self.subTest(unit=unit):
                samples = {
                    "2027-01-01T11:00:00+01:00": "500",
                    "2027-01-01T10:30Z": 1000,
                }
                rows = [{"start": t, "value": v} for t, v in samples.items()]
                self.assertEqual(
                    entity_solar({"forecast": samples}, unit=unit), {START: result}
                )
                self.assertEqual(
                    entity_solar({"pv": rows}, "pv", unit), {START: result}
                )
                self.assertEqual(
                    entity_solar({"forecast": rows + [rows[-1]]}, unit=unit),
                    {START: result},
                )

    def test_repeated_dutch_hours_and_invalid_local_hours(self):
        autumn = datetime(2027, 10, 31, tzinfo=UTC)
        rows = [
            {"start": "2027-10-31T02:00:00+02:00", "value": 500},
            {"start": "2027-10-31T02:00:00+01:00", "value": 1000},
            {"start": "2027-10-31T02:00:00", "value": 300},
            {"start": "2027-03-28T02:00:00", "value": 300},
        ]
        self.assertEqual(
            entity_solar({"forecast": rows}, unit="W"), {autumn: 0.5, autumn + HOUR: 1}
        )

    def test_ignore_unusable_data_and_preserve_known_zero(self):
        for raw in (None, "unknown", 14.5, {"2027-01-01": 20}, [], [12, 14]):
            with self.subTest(raw=raw):
                self.assertEqual(entity_solar({"forecast": raw}), {})
        self.assertEqual(entity_solar({"forecast": {START: 8}}, unit="MW"), {})
        self.assertEqual(entity_solar({"total_today": 5}), {})
        rows = [
            {"start": START, "value": 0},
            {"start": "0001-01-01T00:00+01:00", "value": 1},
            {"start": "invalid", "value": 1},
            {"value": 2},
            None,
        ]
        for value in (True, None, "NaN", "inf", -1, "unavailable"):
            rows.append({"start": START + HOUR, "value": value})
        self.assertEqual(entity_solar({"forecast": rows}), {START: 0})

    def test_skip_daily_totals_and_overflowing_hours(self):
        rows = [
            {"start": START, "end": START + 24 * HOUR, "value": 10},
            {"start": START + HOUR, "value": 1e308},
            {"start": START + HOUR * 1.5, "value": 1e308},
            {"start": START + HOUR * 2, "end": START + HOUR * 3, "value": 1},
        ]
        for unit in ("kWh", "kW"):
            self.assertEqual(
                entity_solar({"forecast": rows}, unit=unit), {START + 2 * HOUR: 1}
            )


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
