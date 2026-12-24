import assert from "node:assert/strict";
import test from "node:test";
import { chargeNeeds, dailyWindows } from "../custom_components/hems/frontend/charging-windows.mjs";

const HOUR = 3600000;
const NOW = Date.parse("2027-01-15T17:00:00Z"); // 18:00 in Amsterdam
const step = (offset = 0, buy = 0.25, fields = {}, origin = NOW) => ({
  start: new Date(origin + offset * HOUR).toISOString(),
  hours: 1, buy, sell: 0.04, grid_kw: 0, battery_kw: 0, ev_kw: 0, ...fields,
});

test("battery capacity gives usable energy and efficiency accounts for wall losses once", () => {
  assert.deepEqual(chargeNeeds(20, 80, 60, 90), { battery_kwh: 36, wall_kwh: 40 });
  assert.deepEqual(chargeNeeds(" 20,5 ", "80.5", "60", "90"), { battery_kwh: 36, wall_kwh: 40 });
  assert.deepEqual(chargeNeeds(0, 100, 64, 100), { battery_kwh: 64, wall_kwh: 64 });
  for (const soc of [80, 95]) {
    assert.deepEqual(chargeNeeds(soc, 80, 72, 90), { battery_kwh: 0, wall_kwh: 0 });
  }
});

test("missing and invalid levels, targets, capacities and efficiencies never become zero readings", () => {
  for (const value of ["", " ", "unknown", "5 kWh", "1.5,2", null, undefined, true, -1, NaN, Infinity]) {
    for (let i = 0; i < 4; i++) {
      const inputs = [30, 80, 60, 90];
      inputs[i] = value;
      assert.throws(() => chargeNeeds(...inputs), /battery|efficiency/);
    }
  }
  assert.throws(() => chargeNeeds(101, 80, 60, 90), /level/);
  assert.throws(() => chargeNeeds(20, 101, 60, 90), /target/);
  assert.throws(() => chargeNeeds(20, 80, 0, 90), /capacity/);
  assert.throws(() => chargeNeeds(20, 80, 60, 0), /efficiency/);
  assert.throws(() => chargeNeeds(20, 80, 60, 101), /efficiency/);
});

test("a session can begin partway through a slot to end at a boundary", () => {
  const steps = [step(0, 0.30), step(1, 0.10)];
  const original = structuredClone(steps);
  const [best] = dailyWindows(steps, 6, 4, 11);
  assert.deepEqual(best, {
    date: "2027-01-15",
    start: "2027-01-15T18:30:00+01:00",
    end: "2027-01-15T20:00:00+01:00",
    kwh: 6, cost: 1, missing_kwh: 0, hours: 1.5, coverage_hours: 2, savings: 0.4,
  });
  assert.deepEqual(steps, original);
  assert.deepEqual(JSON.parse(JSON.stringify(best)), best);
});

test("a partial current hour and negative prices do not overcharge", () => {
  const steps = [step(0.75, -0.10, { hours: 0.25 }), step(1, 0.05)];
  const [best] = dailyWindows(steps, 1.5, 4, 11);
  assert.equal(best.start, "2027-01-15T18:45:00+01:00");
  assert.equal(best.end, "2027-01-15T19:07:30+01:00");
  assert.equal(best.kwh, 1.5);
  assert.equal(best.coverage_hours, 1.25);
  assert.equal(best.cost, -0.075);
  assert.equal(best.savings, 0);
});

test("second-precision plan timestamps and fractional durations stay connected", () => {
  const steps = [step(0.75, 0.25, { hours: +((900 - 0.7) / 3600).toFixed(6) }), step(1)];
  const [best] = dailyWindows(steps, 5, 4, 11);
  assert.ok(Math.abs(best.kwh - (5 - 4 * 0.7 / 3600)) < 0.0001);
  assert.ok(best.missing_kwh > 0);
  assert.equal(best.end, "2027-01-15T20:00:00+01:00");
});

test("solar export opportunity cost can beat a lower purchase rate", () => {
  for (const [sell, cost, saving] of [[0.04, 0.68, 0.12], [-0.04, 0.52, 0.28]]) {
    const steps = [step(0, 0.20), step(1, 0.30, { grid_kw: -2, sell })];
    const [best] = dailyWindows(steps, 4, 4, 11);
    assert.equal(best.start, "2027-01-15T19:00:00+01:00");
    assert.equal(best.cost, cost);
    assert.equal(best.savings, saving);
  }
});

test("replace planned or measured charging once and keep household and battery loads", () => {
  for (const [planned, measured] of [[5, 0], [0, 5]]) {
    const steps = [
      step(0, 0.25, { grid_kw: 8, battery_kw: 1, ev_kw: planned }),
      step(1, 0.25, { grid_kw: 5, battery_kw: -2 }),
    ];
    const [best] = dailyWindows(steps, 8, 7, 8, measured);
    // Spare import power is 5 kW in hour one, then only 1 kW without
    // battery discharge. Measured car load only affects hour one.
    assert.equal(best.kwh, 6);
    assert.equal(best.cost, 1.50);
    assert.equal(best.missing_kwh, 2);
    assert.equal(best.savings, null);
  }
});

test("replacing a planned EV cannot create exports above the grid cap", () => {
  const [best] = dailyWindows([step(0, 0.25, { grid_kw: -3, ev_kw: 2 })], 3, 3, 3);
  assert.equal(best.cost, 0.04); // Only 1 kWh of the 3 kWh displaces paid exports.
});

test("missing or blocked intervals break a continuous session", () => {
  for (const gap of [[], [step(1, 0.25, { grid_kw: 5 })]]) {
    const steps = [step(0, -0.3, { grid_kw: 2 }), ...gap, step(2, 0.25), step(3, 0.20)];
    const [best] = dailyWindows(steps, 10, 4, 5);
    assert.equal(best.start, "2027-01-15T20:00:00+01:00");
    assert.equal(best.kwh, 8);
    assert.equal(best.missing_kwh, 2);
    assert.equal(best.coverage_hours, steps.length);
    assert.equal(best.savings, null);
  }
});

test("each day starts from the same demand and never uses another day", () => {
  const days = dailyWindows([step(5), step(6), step(7), step(30)], 6, 4, 11);
  assert.equal(days.length, 2);
  const [first, second] = days;
  assert.equal(first.date, "2027-01-15");
  assert.equal(first.end, "2027-01-16T00:00:00+01:00");
  assert.equal(first.missing_kwh, 2);
  assert.equal(second.date, "2027-01-16");
  assert.equal(second.start, first.end);
  assert.equal(second.kwh, 6);
  assert.equal(second.missing_kwh, 0);
});

test("Dutch clock changes preserve elapsed hours and unambiguous UTC offsets", () => {
  for (const [origin, hours, cheapest, begin, finish] of [
    ["2027-03-27T23:00Z", 23, 1, "2027-03-28T01:00:00+01:00", "2027-03-28T03:00:00+02:00"],
    ["2027-10-30T22:00Z", 25, 2, "2027-10-31T02:00:00+02:00", "2027-10-31T02:00:00+01:00"],
  ]) {
    const steps = Array.from({ length: hours }, (_, i) =>
      step(i, i === cheapest ? 0 : 0.1, {}, Date.parse(origin)));
    const [best] = dailyWindows(steps, 4, 4, 11);
    assert.equal(best.coverage_hours, hours);
    assert.equal(best.start, begin);
    assert.equal(best.end, finish);
    assert.equal(best.hours, 1);
    assert.equal(best.cost, 0);
  }
});

test("no prices, no demand or no headroom yields no proposed charging time", () => {
  assert.deepEqual(dailyWindows([], 1, 4, 11), []);
  for (const [required, grid_kw] of [[0, 0], [1, 11]]) {
    const [best] = dailyWindows([step(0, 0.2, { grid_kw })], required, 4, 11);
    assert.equal(best.start, null);
    assert.equal(best.end, null);
    assert.equal(best.savings, null);
    assert.equal(best.missing_kwh, required);
    assert.equal(best.kwh, 0);
    assert.equal(best.cost, 0);
    assert.equal(best.hours, 0);
  }
});

test("invalid inputs never yield recommendations", () => {
  for (const steps of [
    [step(), step()], [step(0.5)], [step(0, 0.1, { start: "2027-01-15T18:00:00" })],
    [step(0, NaN)], [step(0, 0.1, { grid_kw: null })],
  ]) assert.throws(() => dailyWindows(steps, 0.5, 4, 11), /interval/);
  for (const invalid of [-1, Infinity, NaN, null, ""]) {
    assert.throws(() => dailyWindows([step()], invalid, 4, 11), /demand/);
    assert.throws(() => dailyWindows([step()], 1, invalid, 11), /limit/);
  }
});
