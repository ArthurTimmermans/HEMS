import assert from "node:assert/strict";
import test from "node:test";
import { simulateDay } from "../custom_components/hems/frontend/savings-dispatch.mjs";

const config = {
  capacity_kwh: 4, reserve_pct: 0, efficiency: 1, wear_per_kwh: 0,
  charge_kw: 2, discharge_kw: 2, grid_kw: 10, curtail: true, ev_max_kw: 7,
};
const rows = (...hours) => hours.map((values, i) => ({
  start: Date.parse("2027-01-01T23:00Z") + i * 3600000, load: 0, solar: 0,
  buy: .25, sell: .05, ev: 0, soc: 0, ...values,
}));
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-8, `${a} != ${b}`);

test("grid arbitrage includes conversion losses once, then wear only on delivered kWh", () => {
  const day = rows({ buy: .1 }, { load: 2, buy: .4 });
  const result = simulateDay(day, { ...config, efficiency: .81, wear_per_kwh: .03 });
  near(result.baseline, .8);
  near(result.chargeKwh, 2);
  near(result.dischargeKwh, 1.62);
  near(result.wear, 1.62 * .03);
  near(result.gross, 1.62 * .4 - 2 * .1);
  near(result.net, result.gross - result.wear);
  near(result.optimized, result.baseline - result.net);
  near(result.solarSavings, 0);
  near(result.solarKwh, 0);
  for (const settings of [{ wear_per_kwh: .35 }, { charge_kw: 0 }, { discharge_kw: 0 }]) {
    near(simulateDay(day, { ...config, ...settings }).chargeKwh, 0);
  }
});

test("return to starting charge even for short fragments, respecting reserve and power limits", () => {
  const day = rows({ load: 3, buy: .4, soc: 50 }, { buy: .1 });
  near(simulateDay(day.slice(0, 1), config).net, 0);
  const cfg = { ...config, reserve_pct: 25 };
  near(simulateDay(day, cfg).net, .3); // Only 1 kWh above reserve.
  near(simulateDay(day, { ...cfg, discharge_kw: .1 }).net, .03);
  near(simulateDay(day, { ...cfg, charge_kw: .07 }).net, .021);
  day[0].soc = null;
  near(simulateDay(day, cfg).net, 0);
  day[0].soc = 10;
  near(simulateDay(day, cfg).net, 0);
  day[0].soc = 90;
  day[1].load = 9.5;
  near(simulateDay(day, cfg).net, .15); // 0.5 kWh import headroom.
});

test("standby prices only idle intervals and leaves the chosen battery cycle and net unchanged", () => {
  const day = rows({ buy: .1 }, { load: 2, buy: .4 }, { load: 1, buy: .2 });
  const result = simulateDay(day, config);
  assert.equal(result.idleHours, 1);
  assert.equal(result.standbyCost, 0);
  const standby = simulateDay(day, { ...config, standby_w: 25 });
  near(standby.standbyCost, .025 * .2);
  assert.deepEqual({ ...standby, standbyCost: 0 }, result);
});

test("idle AC draw offsets exports before incurring imports, preserving negative prices", () => {
  const day = rows({ solar: 1 }, { solar: .01 }, { load: 1, buy: -.1 });
  const result = simulateDay(day, { ...config, charge_kw: 0, standby_w: 30 });
  assert.equal(result.idleHours, 3);
  near(result.standbyCost, .03 * .05 + .01 * .05 + .02 * .25 - .03 * .1);
  near(result.net, 0);
});

test("solar value accounts for lost exports and cheaper grid charging alternatives", () => {
  const day = rows({ solar: 3, load: 1, buy: .3 }, { buy: .2 }, { load: 2, buy: .4 });
  const result = simulateDay(day, { ...config, capacity_kwh: 2 });
  near(result.solarKwh, 2);
  near(result.baseline, .7);
  near(result.net, .7);
  near(result.solarSavings, .3); // The grid-only battery can still save .4.
  near(result.curtailSavings, 0);
  day[0].buy = -.1;
  const cheap = simulateDay(day, config);
  near(cheap.solarKwh, 0);
  near(cheap.solarSavings, 0);
  near(cheap.net, 1);
  // Disabling curtailment forces any charging at noon to consume surplus.
  const fixed = simulateDay(day, { ...config, curtail: false, capacity_kwh: 2 });
  near(fixed.solarSavings, .3);
  near(fixed.solarKwh, 2);
});

test("curtailment and solar storage are distinct increments, with no paid exports from storage", () => {
  const day = rows({ solar: 3, sell: -.05 }, { load: 1, buy: .4, sell: 5 });
  const result = simulateDay(day, config);
  near(result.curtailSavings, .15);
  near(result.solarKwh, 1);
  near(result.chargeKwh, 1);
  near(result.solarSavings, .25);
  near(result.net, .55);
  near(simulateDay(day, { ...config, curtail: false }).curtailSavings, 0);
});

test("EV delay preserves the observed contiguous charging profile and never borrows earlier hours", () => {
  const day = rows({ buy: -1 }, { ev: 2, load: 3, buy: .4 }, { ev: 1, load: 2, buy: .3 },
    { buy: .1 }, { buy: .2 });
  const before = structuredClone(day);
  const cfg = { ...config, charge_kw: 0 };
  const result = simulateDay(day, cfg);
  assert.deepEqual(day, before);
  near(result.baseline, 1.8);
  near(result.evKwh, 3);
  near(result.shiftedKwh, 3);
  near(result.evSavings, .7);
  near(result.net, result.evSavings);
  const oneHour = simulateDay(day, cfg, 1);
  near(oneHour.shiftedKwh, 2);
  near(oneHour.evSavings, .4);
  near(simulateDay(day, cfg, 0).net, 0);
  near(simulateDay(day, { ...cfg, ev_max_kw: undefined }).net, 0);
  near(simulateDay(day, { ...cfg, ev_max_kw: 0 }).net, 0);
});

test("a cheaper EV session is rejected when it blocks more valuable household discharge", () => {
  const day = rows({ buy: -.01 }, { ev: 1, load: 1, buy: .5 }, { load: 2, buy: .49 });
  near(simulateDay(day, { ...config, charge_kw: 0 }).evSavings, .01);
  const result = simulateDay(day, config);
  assert.deepEqual(result, simulateDay(day, config, 0));
  near(result.evSavings, 0);
  near(result.net, 1);
});

test("charger availability ends at the next session and respects import headroom", () => {
  const day = rows({ ev: 3, load: 3, buy: .4 }, { load: 8, buy: .1 },
    { ev: 2, load: 2, buy: .2 }, { buy: .05 });
  const result = simulateDay(day, { ...config, charge_kw: 0 });
  near(result.shiftedKwh, 2);
  near(result.evSavings, .3);
  const charged = rows({ ev: 4, load: 4, buy: .5 }, { buy: .15 });
  near(simulateDay(charged, { ...config, ev_max_kw: 3 }).evSavings, 0);
  charged[0].load = 3;
  near(simulateDay(charged, config).evSavings, 0);
});

test("EV charging can use surplus directly, with no duplicate solar credit or battery discharge", () => {
  const day = rows({ ev: 2, load: 2 }, { solar: 2, buy: .35 });
  const result = simulateDay(day, config);
  near(result.evSavings, .4); // 2 kWh displaced at .25, giving up .05 of exports per kWh.
  near(result.net, .4);
  near(result.solarSavings, 0);
  near(result.solarKwh, 0);
  const charging = rows({ buy: .1 }, { ev: 1, load: 3, buy: .5 });
  near(simulateDay(charging, config).net, 0);
});

test("23- and 25-hour days include exactly the supplied intervals", () => {
  for (const length of [23, 25]) {
    const day = rows(...Array.from({ length }, () => ({ load: 1 })));
    near(simulateDay(day, config).baseline, length / 4);
    near(simulateDay(day, config).chargeKwh, 0);
  }
});

test("skip gaps, invalid inputs and impossible idle baselines instead of inventing energy", () => {
  const good = rows({ load: 1 }, { load: 2 });
  for (const invalid of [[], [null], [...good].reverse(), rows({ start: NaN }), rows({ ev: null }),
    rows({ load: 11 }), rows({ solar: -1 }), rows({ buy: null }), rows({ sell: Infinity }),
    rows({}, { start: good[1].start + 3600000 })]) {
    assert.equal(simulateDay(invalid, config), null);
  }
  for (const invalid of [{ capacity_kwh: 0 }, { efficiency: 0 }, { reserve_pct: 110 },
    { discharge_kw: -1 }, { charge_kw: NaN }, { wear_per_kwh: null }, { grid_kw: 0 },
    { standby_w: -1 }, { standby_w: Infinity }]) {
    assert.equal(simulateDay(good, { ...config, ...invalid }), null);
  }
  assert.equal(simulateDay(good, config, -1), null);
  assert.equal(simulateDay(rows({ solar: 11 }), { ...config, curtail: false }), null);
  near(simulateDay(rows({ solar: 11 }), config).baseline, -.5);
});
