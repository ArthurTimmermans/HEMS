import assert from "node:assert/strict";
import test from "node:test";
import { periods, replay, returns } from "../custom_components/hems/frontend/savings.mjs";

const HOUR = 3600000;
const START = Date.parse("2027-01-15T00:00:00+01:00");
const config = {
  capacity_kwh: 1, reserve_pct: 0, efficiency: 1, wear_per_kwh: 0,
  charge_kw: 1, discharge_kw: 1, grid_kw: 10, curtail: true, ev_max_kw: 7,
};
const near = (a, b) => assert.ok(Number.isFinite(a) && Math.abs(a - b) < 1e-8, `${a} != ${b}`);

// Missing rows stay missing. A short sequence represents part of a complete
// calendar day, including for the test of annualisation below.
function history(inputs, hours = 24) {
  const values = typeof inputs === "function" ? Array.from({ length: hours }, (_, i) => inputs(i)) : inputs;
  const rows = values.flatMap((reading, i) => reading === null ? [] : [{
    start: START + i * HOUR, buy: .2, sell: .05, solar: 0, load: 0, ev: 0,
    soc: 0, charge: 0, discharge: 0, importKwh: null, exportKwh: null, ...reading,
  }]);
  return { start: START, end: START + hours * HOUR, expectedHours: hours, rows };
}

test("measured battery benefit uses net meter changes, lost exports, losses and wear once", async () => {
  const data = history([
    { solar: 1.5, load: .5, charge: 1, importKwh: .4, exportKwh: .4 },
    { load: 1, buy: .4, discharge: .81, importKwh: .39, exportKwh: .2 },
  ]);
  const report = await replay(data, { ...config, efficiency: .81, wear_per_kwh: .03 });
  const wear = .81 * .03;
  const gross = .81 * .4 - .05;
  assert.equal(report.meterHours, 2);
  assert.equal(report.matched, 2);
  near(report.adjustment, 0);
  near(report.observedWear, wear);
  near(report.realized, gross - wear);
  near(report.gross, gross);
  near(report.net, gross - wear);
  near(report.battery, report.net);
  near(report.missed, 0);
  near(report.solarKwh, 1);
});

test("missed savings retain both signs, even when past dispatch beats current limits", async () => {
  const idle = await replay(history([{ buy: .1 }, { load: 1, buy: .4 }]), config);
  near(idle.realized, 0);
  near(idle.missed, .3);
  const actual = await replay(history([
    { buy: .1, charge: 1 }, { load: 1, buy: .4, discharge: 1 },
  ]), { ...config, charge_kw: 0 });
  assert.equal(actual.meterHours, 0); // Reconstruct from load, PV and battery power.
  near(actual.net, 0);
  near(actual.realized, .3);
  near(actual.missed, -.3);
});

test("the observed balance prices opening inventory and credits unused energy", async () => {
  const draw = await replay(history([
    { buy: .4, load: 1, discharge: .81 }, { buy: -.2 },
  ]), { ...config, efficiency: .81, wear_per_kwh: .03 });
  near(draw.adjustment, .2); // 1 kWh replacement at mean nonnegative price.
  near(draw.realized, .81 * (.4 - .03) - .2);
  const stored = await replay(history([{ buy: .1, charge: 1 }, { buy: .3 }]), config);
  near(stored.adjustment, -.2);
  near(stored.realized, .1);
});

test("only complete battery observations count towards matched opportunity", async () => {
  const report = await replay(history([
    { buy: .1 }, { load: 1, buy: .4 }, { buy: null },
    { buy: .1, charge: null, soc: null }, { load: 1, buy: .9 },
  ]), config);
  assert.equal(report.hours, 4);
  assert.equal(report.expected, 24);
  assert.equal(report.matched, 2);
  assert.equal(report.fallbacks, 1);
  near(report.net, 1.1);
  near(report.matchedNet, .3);
  near(report.realized, 0);
  near(report.missed, .3);
  assert.equal(returns(report, 500, true).years, null);
  const noFlows = await replay(history([{ discharge: null }, { load: 1, buy: .4 }]), config);
  assert.equal(noFlows.matched, 0);
  assert.equal(noFlows.realized, null);
  assert.equal(noFlows.missed, null);
  assert.equal(returns(noFlows, 500, true), null);
  assert.equal(periods(noFlows.days, true)[0].realized, null);
});

test("gaps, missing EV readings, duplicates and invalid rates break both schedules", async () => {
  for (const gap of [null, { ev: null }, { buy: NaN }, { sell: null }, { solar: null }, { load: -1 }, "duplicate"]) {
    const data = history([{ buy: .1, load: 1, ev: 1 }, gap === "duplicate" ? {} : gap,
      { buy: .01 }, null, { load: 1, buy: .8 }]);
    if (gap === "duplicate") data.rows.push({ ...data.rows[1] });
    const report = await replay(data, config);
    assert.equal(report.hours, 3);
    near(report.baseline, .9);
    near(report.evKwh, 1);
    near(report.shiftedKwh, 0);
    near(report.chargeKwh, 0);
    near(report.net, 0);
  }
  const empty = await replay(history([{ ev: null }, null, { load: 12 }]), config);
  assert.equal(empty.hours, 0);
  assert.equal(empty.infeasible, 1);
  assert.equal(empty.realized, null);
  assert.equal(returns(empty, 100), null);
});

test("EV delay and avoiding negative exports contribute to total, never battery ROI", async () => {
  const data = history([
    { load: 1, ev: 1, buy: .4 }, { buy: .1 }, { solar: 1, sell: -.2 },
  ]);
  const report = await replay(data, { ...config, charge_kw: 0 }, 1);
  near(report.net, .5);
  near(report.evSavings, .3);
  near(report.curtailSavings, .2);
  near(report.battery, 0);
  near(returns(report, 100).percent, 0);
  near((await replay(data, config, 0)).evSavings, 0);
});

test("standby reduces period ROI, while payback uses only complete days", async () => {
  const data = history(Array.from({ length: 26 }, (_, hour) => {
    if (hour % 24 === 0) return { buy: .1, charge: 1 };
    if (hour % 24 === 1) return { load: 1, buy: hour === 1 ? .5 : 1, discharge: 1 };
    return {};
  }), 48);
  const report = await replay(data, { ...config, standby_w: 10 });
  const standby = 22 * .01 * .2;
  assert.equal(report.idleHours, 22);
  near(report.net, 1.3);
  near(report.standbyCost, standby);
  near(report.observedStandby, standby);
  for (const measured of [true, false]) {
    const roi = returns(report, 500, measured);
    assert.equal(roi.complete, 1);
    near(roi.percent, 100 * (1.3 - standby) / 500);
    near(roi.years, 500 / (365 * (.4 - standby)));
  }
  for (const cost of [undefined, null, 0, -20, Infinity, NaN]) assert.equal(returns(report, cost), null);
});

test("negative standby-adjusted returns keep their sign without promising payback", async () => {
  const report = await replay(history(() => ({ load: 1 })), { ...config, standby_w: 50 });
  for (const measured of [true, false]) {
    const roi = returns(report, 100, measured);
    assert.equal(roi.complete, 1);
    near(roi.percent, -24 * .05 * .2);
    assert.equal(roi.years, null);
  }
});

test("7- and 30-day totals never carry a cycle or EV session across local midnight", async () => {
  for (const days of [7, 30]) {
    const data = history((hour) => {
      if (hour % 24 === 23) return { ev: 1, load: 1, buy: .5 };
      return { buy: .1 };
    }, days * 24);
    const report = await replay(data, config);
    assert.equal(report.days.length, days);
    near(report.evKwh, days);
    near(report.shiftedKwh, 0);
    near(report.baseline, .5 * days);
    near(report.net, 0);
  }
});

test("measured payback skips days with missing battery data even if the simulation is complete", async () => {
  const data = history((hour) => {
    if (hour % 24 === 0) return { buy: .1, charge: 1 };
    if (hour % 24 === 1) return { load: 1, buy: .5, discharge: 1 };
    return hour === 31 ? { discharge: null } : {};
  }, 48);
  const report = await replay(data, config);
  assert.equal(returns(report, 500).complete, 2);
  assert.equal(returns(report, 500, true).complete, 1);
  near(returns(report, 500, true).percent, 100 * .4 / 500);
  const [month] = periods(report.days, true);
  assert.equal(month.matched, 24);
  assert.equal(month.hours, 48);
  near(month.missed, 0);
  near(month.realized, .4);
  near(month.net, .8);
});

test("365 Dutch days retain DST boundaries, unique months and complete coverage", async () => {
  const hours = 365 * 24;
  const report = await replay(history(() => ({ load: 1 }), hours), { ...config, charge_kw: 0 });
  assert.equal(report.days.length, 365);
  assert.equal(report.hours, hours);
  assert.equal(report.matched, hours);
  near(report.baseline, .2 * hours);
  assert.equal(report.days.find((d) => d.date === "2027-03-28").hours, 23);
  assert.equal(report.days.find((d) => d.date === "2027-10-31").hours, 25);
  assert.equal(returns(report, 500).complete, 365);
  assert.equal(periods(report.days, false), report.days);
  const monthly = periods(report.days, true);
  assert.equal(monthly.length, 13);
  assert.equal(monthly[0].date, "2027-01");
  assert.equal(monthly.at(-1).date, "2028-01");
  assert.equal(monthly.reduce((n, m) => n + m.expected, 0), hours);
  near(monthly.reduce((n, m) => n + m.optimized, 0), report.optimized);
});

test("reject malformed spans and stop a superseded replay without partial totals", async () => {
  const data = history(() => ({}), 48);
  for (const expectedHours of [0, 47, Infinity]) {
    await assert.rejects(replay({ ...data, expectedHours }, config), /history window/);
  }
  let checks = 0;
  assert.equal(await replay(data, config, 4, () => ++checks === 1), null);
});

test("Marstek efficiency scenarios only affect the simulation, with no second one-way loss", async () => {
  const profile = history([
    { load: 0, buy: .09, charge: 1 },
    { load: 1, buy: .5, discharge: .83 },
  ]);
  const run = (efficiency) => replay(profile, { ...config, efficiency, observedEfficiency: .83 });
  for (const rate of [.825, .83, .77, .89]) {
    const r = await run(rate);
    near(r.realized, .83 * .5 - .09);
    near(r.net, rate * .5 - .09);
    near(r.dischargeKwh, rate);
  }
});
