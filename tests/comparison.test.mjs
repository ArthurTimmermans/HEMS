import assert from "node:assert/strict";
import test from "node:test";
import {
  annualProfile, compare, planProfile, totals,
} from "../custom_components/hems/frontend/comparison.mjs";

const START = Date.parse("2027-01-02T11:00:00+01:00");
const HOUR = 3_600_000;
const offer = (type, options = {}) => ({ type, name: type, monthly: 0, credit: 0, ...options });
const fixed = offer("fixed", { buy: 30, sell: 5 });
const hems = offer("hems");
const budget = offer("budget", { purchase: 1.5 });
const flex = offer("flex", { purchase: 2, sale: 0.605 });
const plan = (...steps) => ({ state: "ready", attributes: { steps } });
const step = (hour, grid_kw, buy, sell, hours = 1) => ({
  start: new Date(START + hour * HOUR).toISOString(), hours, grid_kw, buy, sell,
});
const row = (hour, options = {}) => ({
  start: START + hour * HOUR, hours: 1, importKwh: 1, exportKwh: 0, ...options,
});
const close = (actual, expected) =>
  assert.ok(Math.abs(actual - expected) < 1e-10, `Expected ${expected}, got ${actual}`);

test("partial plan hours convert signed kW to kWh and weight prices by the matching flow", () => {
  const state = plan(
    step(-0.25, 2.4, 0.40, 0.20, 0.25),
    step(0, 1.5, 0.18, 0.05),
    step(1, -1.8, 0.12, -0.02),
    step(2, -0.4, 0.24, 0.07),
  );
  const profile = planProfile(state);
  assert.equal(profile.start, START - HOUR / 4);
  assert.equal(profile.end, START + 3 * HOUR);
  assert.deepEqual(profile.rows.map(r => [r.importKwh, r.exportKwh]), [
    [0.6, 0], [1.5, 0], [0, 1.8], [0, 0.4],
  ]);
  const result = compare(profile, [hems, offer("relative", { buy: "1,5", sell: "-0.5" })]);
  assert.equal(result.hours, 3.25);
  close(result.imported, 2.1);
  close(result.exported, 2.2);
  const [base, adjusted] = result.entries;
  close(base.purchases, 0.51);
  close(base.returns, -0.008);
  close(base.averageBuy, 0.51 / 2.1);
  close(base.averageSell, -0.008 / 2.2);
  close(adjusted.purchases, 0.51 + 2.1 * 0.015);
  close(adjusted.returns, -0.008 - 2.2 * 0.005);
  close(adjusted.saving, -0.0425);
});

test("all ranked offers share exactly the same rated intervals, even for zero and negative prices", () => {
  const rows = [
    row(0, { buy: 0.5, sell: 0.2, spot: null }),
    row(1, { buy: 0.2, sell: null, spot: 0.1 }),
    row(2, { buy: null, sell: 0.1, spot: 0.1 }),
    row(3, { buy: 0, sell: 0, spot: 0, exportKwh: 0.25 }),
    row(4, { buy: -0.02, sell: -0.11, spot: -0.14, importKwh: 2, exportKwh: 0.5 }),
    row(5, { buy: 0.2, sell: 0.1, spot: NaN }),
  ];
  const result = compare({ rows }, [{ ...fixed, monthly: 8, credit: 12 }, hems, budget], 8);
  assert.equal(result.included, 2);
  assert.equal(result.hours, 2);
  assert.equal(result.imported, 3);
  assert.equal(result.exported, 0.75);
  const [flat, actual, dynamic] = result.entries;
  close(flat.fees, 84 * 2 / 8760);
  close(flat.total, 0.90 - 0.0375 + flat.fees);
  close(actual.purchases, -0.04);
  close(actual.returns, -0.055);
  close(dynamic.purchases, (0.095 - 2 * 0.045) * 1.21);
  assert.throws(() => compare({ rows: rows.slice(0, 3) }, [fixed, hems, budget], 8), /shared hours/);
});

test("absent prices invalidate only the dependent offers and never imply zero savings", () => {
  const profile = { rows: [row(0), row(1, { spot: 0, start: null })] };
  const result = compare(profile, [hems, fixed, budget], 0);
  assert.match(result.entries[0].error, /paired HEMS prices/);
  assert.match(result.entries[2].error, /net spot prices/);
  assert.deepEqual(result.ranked.map(r => r.index), [1]);
  close(result.ranked[0].total, 0.6);
  assert.equal(result.reference, undefined);
  assert.equal(result.ranked[0].saving, undefined);
  assert.equal(result.ranked[0].breakEven, undefined);
});

test("annual comparison includes credits, standing fees, export and the break-even import price", () => {
  const profile = annualProfile(" 3000,00 ", "800");
  const quotes = [
    offer("fixed", { buy: 31, sell: 8, monthly: "7,50", credit: 30 }),
    offer("fixed", { buy: 28, sell: 5, monthly: 10, credit: 20 }),
  ];
  const result = compare(profile, quotes);
  assert.equal(result.hours, 8760);
  assert.deepEqual(result.ranked.map(r => r.index), [1, 0]);
  close(result.reference, 926);
  const winner = result.entries[1];
  close(winner.fees, 100);
  close(winner.total, 900);
  close(winner.saving, 26);
  close(winner.breakEven, 866 / 3000);
  const tied = compare(profile, [quotes[0], { ...quotes[1], buy: winner.breakEven * 100 }]);
  close(tied.entries[1].saving, 0);
  const exportOnly = compare(annualProfile("0", "800.5"), quotes);
  assert.equal(exportOnly.entries[1].breakEven, undefined);
  assert.equal(exportOnly.entries[1].averageBuy, undefined);
  assert.equal(compare(annualProfile("1", "0"), quotes).entries[0].averageSell, undefined);
});

test("annual input requires explicit nonnegative volumes and average tariffs", () => {
  for (const bad of [null, undefined, "", " ", -0.1, "1e3", "12 kWh", "1.2,3", Infinity, 1_000_001]) {
    assert.throws(() => annualProfile(bad, 0), /annual import/);
    assert.throws(() => annualProfile(0, bad), /annual export/);
  }
  const result = compare(annualProfile(0, 0), [fixed, hems, budget, flex]);
  assert.equal(result.ranked.length, 1);
  assert.equal(result.reference, 0);
  for (const entry of result.entries.slice(1)) assert.match(entry.error, /average rates/);
});

test("Budget and Flex charge import VAT once, pay net spot and apply the Flex floor before gross sale fees", () => {
  const rows = [
    row(0, { spot: 0.10, importKwh: 1.5, exportKwh: 1 }),
    row(1, { spot: 0, importKwh: 0.5, exportKwh: 0.25 }),
    row(2, { spot: -0.04, importKwh: 0, exportKwh: 0.5 }),
  ];
  const [a, b] = compare({ rows }, [budget, flex], "8,802").entries;
  close(a.purchases, (0.15 + 2 * (0.015 + 0.08802)) * 1.21);
  close(b.purchases, (0.15 + 2 * (0.020 + 0.08802)) * 1.21);
  close(a.returns, 0.10 - 0.5 * 0.04);
  close(b.returns, 0.10 + 0.25 * 0.01 - 0.5 * 0.01 - 1.75 * 0.00605);
});

test("Flex hourly minimum expires at Amsterdam midnight on 1 January 2030", () => {
  const end = Date.parse("2029-12-31T23:00:00Z");
  for (const [start, payout] of [[end - HOUR, 0.01], [end, 0]]) {
    const rows = [row(0, { start, spot: 0, importKwh: 0, exportKwh: 1 })];
    close(compare({ rows }, [flex], 0).reference, 0.00605 - payout);
  }
});

test("explicit zero rates are valid, missing fees and malformed offers stay unranked", () => {
  const profile = { rows: [row(0, { spot: 0 })] };
  const invalid = [
    { ...fixed, buy: "" }, { ...fixed, sell: null }, { ...fixed, monthly: "" },
    { ...fixed, credit: undefined }, { ...fixed, name: " " }, offer("invalid"),
    { ...budget, purchase: null }, { ...flex, sale: "" }, { ...flex, sale: -1 },
  ];
  const zeros = [offer("fixed", { buy: "0", sell: 0 }), offer("flex", { purchase: 0, sale: "0" })];
  const result = compare(profile, [...zeros, ...invalid], 0);
  assert.deepEqual(result.ranked.map(r => r.total), [0, 0]);
  for (const entry of result.entries.slice(2)) assert.ok(entry.error);
  assert.match(compare(profile, [budget], "").entries[0].error, /energy tax/);
});

test("replaying a plan leaves source steps, interval prices and quote order untouched", () => {
  const state = plan({ ...step(0, 2, 0.31, 0.12), spot: 0.1 });
  const original = structuredClone(state);
  const profile = planProfile(state);
  const quotes = [hems, fixed, budget];
  const before = structuredClone({ profile, quotes });
  const first = compare(profile, quotes, 8);
  assert.deepEqual(first.ranked.map(r => r.index), [2, 1, 0]);
  const amounts = result => result.ranked.map(({ index, total, saving }) => [index, total, saving]);
  assert.deepEqual(amounts(compare(profile, quotes, 8)), amounts(first));
  assert.deepEqual(state, original);
  assert.deepEqual({ profile, quotes }, before);
});

test("missing plans, gaps, overlaps and malformed energy intervals fail clearly", () => {
  const valid = step(0, 2, 0.3, 0.1);
  for (const input of [null, plan(), { ...plan(valid), state: "unavailable" }]) {
    assert.throws(() => planProfile(input), /No current plan/);
  }
  for (const invalid of [{ hours: 0 }, { hours: 2 }, { grid_kw: NaN }, { buy: null }, { start: "?" },
    { start: "2027-01-02T11:00:00" }, { start: 0 }]) {
    assert.throws(() => planProfile(plan({ ...valid, ...invalid })), /invalid interval/);
  }
  for (const hour of [0.5, 2]) {
    assert.throws(() => planProfile(plan(valid, step(hour, 1, 0.2, 0.1))), /gap/);
  }
  assert.throws(() => compare({ rows: [] }, [fixed]), /grid readings/);
  for (const invalid of [{ importKwh: -1 }, { exportKwh: null }, { hours: Infinity }, { hours: 0 }]) {
    assert.throws(() => totals([row(0, invalid)]), /energy and duration/);
  }
});
