"""Financial and physical invariants for the shadow planner."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import sqrt
from unittest import TestCase
from zoneinfo import ZoneInfo

from custom_components.hems.planner import EV, Config, Slot, plan, savings

START = datetime(2027, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
CHEAP = Slot(START, 1, 0.1, 0.02, 0, 1)
EXPENSIVE = Slot(START + HOUR, 1, 0.5, 0.3, 0, 1)


class PlannerTest(TestCase):
    def test_round_trip_wear_and_matching_end_energy(self):
        outcome = plan([CHEAP, EXPENSIVE], 50, Config())
        charge, discharge = outcome.steps
        self.assertAlmostEqual(charge.battery_kw, 0.8)
        self.assertAlmostEqual(discharge.battery_kw, -0.8 * 0.9)
        self.assertAlmostEqual(discharge.soc_pct, 50)
        self.assertEqual(outcome.terminal_adjustment, 0)
        self.assertAlmostEqual(outcome.cost, 1.8 * 0.1 + 0.28 * 0.5 + 0.72 * 0.03)
        self.assertAlmostEqual(outcome.baseline, 0.6)

    def test_small_spread_does_not_cover_losses_and_wear(self):
        outcome = plan([CHEAP, replace(EXPENSIVE, buy=0.13)], 51.3, Config())
        self.assertEqual([x.battery_kw for x in outcome.steps], [0, 0])
        self.assertAlmostEqual(outcome.cost, outcome.baseline)

    def test_negative_export_curtails_only_surplus(self):
        slot = replace(CHEAP, sell=-0.05, solar_kw=3)
        outcome = plan([slot], 50, Config())
        self.assertEqual(outcome.steps[0].pv_kw, 1)
        self.assertEqual(outcome.steps[0].grid_kw, 0)
        self.assertAlmostEqual(outcome.baseline, 0.1)
        unrestricted = plan([slot], 50, Config(curtail=False))
        self.assertEqual(unrestricted.steps[0].pv_kw, 3)
        self.assertAlmostEqual(unrestricted.cost, 0.1)

    def test_negative_import_price_curtails_within_grid_cap(self):
        slot = replace(CHEAP, buy=-0.05, sell=-0.12, solar_kw=4, load_kw=3)
        outcome = plan([slot], 50, Config(grid_kw=2))
        self.assertAlmostEqual(outcome.steps[0].pv_kw, 1)
        self.assertAlmostEqual(outcome.cost, -0.1)

    def test_battery_never_increases_exports(self):
        lucrative = replace(CHEAP, buy=1.5, sell=1, solar_kw=2)
        outcome = plan([lucrative, EXPENSIVE], 90, Config())
        self.assertEqual(outcome.steps[0].grid_kw, -1)
        self.assertEqual(outcome.steps[0].battery_kw, 0)

    def test_ev_prefers_surplus_solar_to_cheaper_grid(self):
        sunny = replace(EXPENSIVE, solar_kw=3, sell=0.02)
        ev = EV(2, START + 2 * HOUR, 3)
        outcome = plan([CHEAP, sunny], 50, Config(), ev)
        self.assertEqual(outcome.unmet_kwh, 0)
        self.assertEqual([x.ev_kw for x in outcome.steps], [0, 2])
        self.assertAlmostEqual(outcome.cost, 0.1)
        self.assertAlmostEqual(outcome.baseline, 3 * 0.1 - 2 * 0.02)
        details = savings(outcome, 50, Config())
        self.assertEqual(details["ev"], 0.16)
        self.assertEqual(details["solar"], 0.0)
        self.assertEqual(details["solar_kwh"], 0.0)

    def test_solar_storage_value_compares_equal_charge_and_respects_curtailment(self):
        sunny = replace(CHEAP, solar_kw=2)
        for curtail in (True, False):
            cfg = Config(curtail=curtail)
            outcome = plan([sunny, EXPENSIVE], 50, cfg)
            details = savings(outcome, 50, cfg)
            self.assertEqual(details["solar_kwh"], 0.8)
            self.assertEqual(details["net"], 0.3224)
            # Without surplus storage, charging from the grid still helps if
            # the inverter can curtail. Otherwise this cycle must be skipped.
            self.assertEqual(details["solar"], 0.084 if curtail else 0.3224)

    def test_no_solar_credit_for_grid_charging_during_curtailment(self):
        sunny = replace(CHEAP, buy=-0.2, sell=-0.1, solar_kw=3)
        details = savings(plan([sunny, EXPENSIVE], 50, Config()), 50, Config())
        self.assertEqual(details["charge_kwh"], 0.8)
        self.assertEqual(details["solar_kwh"], 0.0)
        self.assertEqual(details["solar"], 0.0)

    def test_forced_solar_storage_has_no_comparable_alternative(self):
        sunny = replace(CHEAP, solar_kw=2.3)
        cfg = Config(curtail=False, grid_kw=1)
        outcome = plan([sunny], 50, cfg)
        details = savings(outcome, 50, cfg)
        self.assertEqual(details["solar_kwh"], 0.3)
        self.assertIsNone(details["solar"])
        self.assertAlmostEqual(details["net"], -outcome.terminal_adjustment)

    def test_ev_and_measured_charging_each_block_discharge(self):
        expensive = replace(CHEAP, buy=0.8)
        cheap = replace(EXPENSIVE, buy=0.04)
        self.assertLess(plan([expensive, cheap], 90, Config()).steps[0].battery_kw, 0)
        outcome = plan([expensive, cheap], 90, Config(), EV(1, START + HOUR, 1))
        self.assertEqual(outcome.steps[0].ev_kw, 1)
        self.assertEqual(outcome.steps[0].battery_kw, 0)
        measured = replace(expensive, discharge_blocked=True)
        self.assertEqual(plan([measured, cheap], 90, Config()).steps[0].battery_kw, 0)

    def test_ev_partial_hour_deadline_grid_limit_and_shortfall(self):
        first = replace(CHEAP, start=START + HOUR / 2, hours=0.5)
        ev = EV(3, START + 1.25 * HOUR, 11)
        outcome = plan([first, EXPENSIVE], 80, Config(grid_kw=3), ev)
        # 2 kW headroom for 30 minutes now and 15 minutes next hour.
        self.assertAlmostEqual(outcome.steps[0].ev_kw, 2)
        self.assertAlmostEqual(outcome.steps[1].ev_kw, 0.5)
        self.assertAlmostEqual(outcome.unmet_kwh, 1.5)
        self.assertAlmostEqual(outcome.baseline, 3 * 0.5 * 0.1 + 1.5 * 0.5)

    def test_no_phantom_supply_outside_horizon_or_after_departure(self):
        late = plan([CHEAP], 50, Config(), EV(8, START + 4 * HOUR, 2.5))
        self.assertAlmostEqual(late.unmet_kwh, 5.5)
        gone = plan([CHEAP], 50, Config(), EV(8, START, 2.5))
        self.assertEqual(gone.unmet_kwh, 8)
        self.assertEqual(gone.steps[0].ev_kw, 0)

    def test_reserve_and_small_first_slot(self):
        short = replace(CHEAP, buy=0.9, start=START + 0.99 * HOUR, hours=0.01)
        low = plan([short, EXPENSIVE], 10.1, Config()).steps[0]
        self.assertGreaterEqual(low.soc_pct, 10 - 1e-8)
        self.assertLess(low.battery_kw, 0)
        for initial in (3, 10):
            step = plan([short, EXPENSIVE], initial, Config()).steps[0]
            self.assertGreaterEqual(step.battery_kw, 0)

    def test_forced_discharge_prices_missing_terminal_energy(self):
        overloaded = replace(CHEAP, load_kw=1.5)
        outcome = plan([overloaded], 80, Config(grid_kw=1))
        self.assertAlmostEqual(outcome.steps[0].grid_kw, 1)
        self.assertAlmostEqual(outcome.terminal_adjustment, 0.5 / 0.9 * 0.1)
        self.assertAlmostEqual(
            outcome.cost, outcome.steps[0].cost + outcome.terminal_adjustment
        )
        details = savings(outcome, 80, Config(grid_kw=1))
        self.assertAlmostEqual(details["gross"], round(0.05 - 0.5 / 0.9 * 0.1, 5))
        self.assertEqual(details["wear"], 0.015)
        with self.assertRaisesRegex(ValueError, "No feasible"):
            plan([overloaded], 10, Config(grid_kw=1))

    def test_consecutive_peaks_at_full_discharge_power(self):
        slots = [
            replace(CHEAP, start=START + i * HOUR, load_kw=load)
            for i, load in enumerate([0.8, 0.8, 1.8, 1.8, 0.8])
        ]
        result = plan(slots, 85, Config(grid_kw=1))
        for step in result.steps[2:4]:
            self.assertAlmostEqual(step.battery_kw, -0.8)
            self.assertAlmostEqual(step.grid_kw, 1)

    def test_daily_energy_and_cost_balance(self):
        slots = [
            Slot(
                START + i * HOUR,
                1,
                0.03 * i - 0.12,
                0.03 * i - 0.22,
                5 if 8 <= i <= 16 else 0,
                0.4 + (i % 3) * 0.3,
            )
            for i in range(24)
        ]
        cfg = Config(grid_kw=3)
        ev = EV(11.13, START + HOUR * 14, 2.2)
        outcome = plan(slots, 68, cfg, ev)
        stored = cfg.capacity_kwh * 0.68
        eta = sqrt(cfg.efficiency)
        charged = 0.0
        for s, step in zip(slots, outcome.steps, strict=True):
            self.assertEqual(step.slot, s)
            self.assertAlmostEqual(
                step.grid_kw + step.pv_kw,
                s.load_kw + step.battery_kw + step.ev_kw,
            )
            self.assertLessEqual(abs(step.grid_kw), cfg.grid_kw + 1e-8)
            self.assertGreaterEqual(step.pv_kw, -1e-8)
            self.assertLessEqual(step.pv_kw, s.solar_kw + 1e-8)
            self.assertGreaterEqual(step.battery_kw, -cfg.discharge_kw - 1e-8)
            self.assertLessEqual(step.battery_kw, cfg.charge_kw + 1e-8)
            self.assertFalse(step.ev_kw > 0 and step.battery_kw < 0)
            self.assertFalse(step.grid_kw < -1e-8 and step.battery_kw < 0)
            charged += step.ev_kw * s.hours
            stored += (
                step.battery_kw * s.hours * (eta if step.battery_kw > 0 else 1 / eta)
            )
            self.assertAlmostEqual(step.soc_pct, 100 * stored / cfg.capacity_kwh)
            self.assertGreaterEqual(step.soc_pct, cfg.reserve_pct - 1e-8)
            self.assertLessEqual(step.soc_pct, 100 + 1e-8)
        self.assertAlmostEqual(charged, ev.remaining_kwh)
        self.assertAlmostEqual(outcome.steps[-1].soc_pct, 68)
        self.assertLess(outcome.cost, outcome.baseline)

    def test_autumn_repeated_hour_ev_deadline(self):
        first = datetime(2027, 10, 31, 2, tzinfo=ZoneInfo("Europe/Amsterdam"))
        second = first.replace(fold=1)
        slots = [replace(CHEAP, start=first), replace(EXPENSIVE, start=second)]
        outcome = plan(slots, 30, Config(), EV(2, second, 1))
        self.assertEqual(outcome.unmet_kwh, 1)
        self.assertEqual([x.ev_kw for x in outcome.steps], [1, 0])

    def test_bad_inputs(self):
        for slots, soc, config, ev in [
            ([], 50, Config(), None),
            ([CHEAP], 101, Config(), None),
            ([CHEAP], 50, Config(efficiency=0), None),
            ([CHEAP], 50, Config(grid_kw=float("inf")), None),
            ([CHEAP], 50, Config(), EV(1, START.replace(tzinfo=None), 11)),
            ([replace(CHEAP, buy=float("nan"))], 50, Config(), None),
            ([replace(CHEAP, solar_kw=-1)], 50, Config(), None),
            ([CHEAP, CHEAP], 50, Config(), None),
        ]:
            with (
                self.subTest(slots=slots, config=config, soc=soc, ev=ev),
                self.assertRaises(ValueError),
            ):
                plan(slots, soc, config, ev)
