import assert from "node:assert/strict";
import test from "node:test";
import { readGridHistory } from "../custom_components/hems/frontend/comparison-history.mjs";

const HOUR = 3_600_000;
const NOW = Date.parse("2027-01-08T12:15:00Z");
const START = Date.parse("2026-12-31T23:00:00Z");
const PRICES = { buy: "sensor.buy", sell: "sensor.sell", spot: "sensor.spot" };
const GRID = { type: "grid", stat_energy_from: "sensor.in", stat_energy_to: "sensor.out" };
const rate = (hour, value, delay = 0, unit = "EUR/kWh") => ({
  lu: (START + hour * HOUR) / 1000 + delay, s: String(value), a: { unit_of_measurement: unit },
});

function fixture({ sources = [GRID], unit = "Wh", history = {}, adjust } = {}) {
  const calls = [];
  return {
    calls,
    async callWS(message) {
      calls.push(message);
      const { type, statistic_ids: ids } = message;
      if (type === "energy/get_prefs") return { energy_sources: sources };
      if (type === "recorder/get_statistics_metadata") {
        return ids.map((statistic_id) => ({
          statistic_id, has_sum: true, statistics_unit_of_measurement: unit,
        }));
      }
      if (type === "history/history_during_period") {
        if (history instanceof Error) throw history;
        return history;
      }
      assert.equal(type, "recorder/statistics_during_period");
      const stats = {};
      for (const id of ids) {
        const change = id === "sensor.out" ? 0.125 : 0.5;
        const rows = stats[id] = [];
        for (let start = Date.parse(message.start_time); start < Date.parse(message.end_time); start += HOUR) {
          rows.push({ start, end: start + HOUR, sum: 3 + rows.length * change, change });
        }
      }
      adjust?.(stats);
      return stats;
    },
  };
}

test("requests hourly kWh changes across all unique grid connections and preserves signed prices", async () => {
  const hass = fixture({
    sources: [GRID, { type: "solar", stat_energy_from: "sensor.pv" }, GRID,
      { type: "grid", stat_energy_from: "utility:second", stat_energy_to: null },
      { type: "grid", stat_rate: "sensor.power" }],
    history: {
      [PRICES.buy]: [rate(0, 0.123456, 2.5)],
      [PRICES.sell]: [rate(0, -0.02)],
      [PRICES.spot]: [rate(0, -0.04, 5), rate(1, "unavailable")],
    },
  });
  const { start, end, expectedHours, rows } = await readGridHistory(hass, PRICES, 7, NOW);
  assert.equal(start, START);
  assert.equal(end, START + 168 * HOUR);
  assert.equal(rows.length, expectedHours);
  assert.deepEqual(rows[0], {
    start, hours: 1, importKwh: 1, exportKwh: 0.125, buy: 0.123456, sell: -0.02, spot: -0.04,
  });
  assert.equal(rows[1].spot, null);
  assert.equal(rows[1].buy, 0.123456);
  assert.deepEqual(hass.calls[2], {
    type: "recorder/statistics_during_period", statistic_ids: ["sensor.in", "utility:second", "sensor.out"],
    start_time: new Date(start - HOUR).toISOString(), end_time: new Date(end).toISOString(),
    period: "hour", units: { energy: "kWh" }, types: ["change", "sum"],
  });
  assert.equal(hass.calls.length, 4);
  assert.deepEqual(hass.calls[3].entity_ids, Object.values(PRICES));
  assert.equal(Date.parse(hass.calls[3].start_time), start - 1);
  assert.equal(Date.parse(hass.calls[3].end_time), end);
  assert.equal(hass.calls[3].include_start_time_state, true);
  assert.equal(hass.calls[3].no_attributes, false);
});

test("completed Amsterdam dates use both midnight offsets and an extra or skipped hour", async () => {
  for (const [days, now, first, last, expected] of [
    [7, "2027-03-31T22:30Z", "2027-03-24T23:00Z", "2027-03-31T22:00Z", 167],
    [30, "2027-10-31T23:05Z", "2027-10-01T22:00Z", "2027-10-31T23:00Z", 721],
    [365, "2028-03-01T10:00Z", "2027-03-01T23:00Z", "2028-02-29T23:00Z", 8760],
  ]) {
    const hass = fixture();
    const result = await readGridHistory(hass, PRICES, days, Date.parse(now));
    assert.equal(result.start, Date.parse(first));
    assert.equal(result.end, Date.parse(last));
    assert.equal(result.expectedHours, expected);
    assert.equal(result.rows.length, expected);
    assert.ok(result.rows.every((row, i) => row.start === result.start + i * HOUR));
    assert.equal(hass.calls.length, days === 365 ? 3 : 4);
  }
});

test("omits missing and post-gap changes, invalid corrections, duplicate and partial statistics", async () => {
  const hass = fixture({
    adjust(stats) {
      const grid = stats["sensor.in"];
      grid[0].sum = null;
      grid[4].change = null;
      grid[6].change = -5;
      grid[7].change = -1e-12;
      grid.push(grid[8]);
      grid[10].end -= 60_000;
      stats["sensor.out"].splice(2, 1);
    },
  });
  const { rows } = await readGridHistory(hass, PRICES, 7, NOW);
  assert.deepEqual(rows.slice(0, 3).map((row) => (row.start - START) / HOUR), [4, 6, 11]);
  assert.equal(rows[1].importKwh, 0);
});

test("preserves metered hours through missing, invalid, delayed and mid-hour rate changes", async () => {
  const hass = fixture({ history: {
    [PRICES.buy]: [rate(1, 0.2, 4), rate(2, "unknown"), rate(4, 0, 90), rate(6, -0.1, 5),
      rate(7, 0.2, 0, "ct/kWh"), rate(8, ""), rate(9, "unavailable"), rate(10, 0.3)],
    [PRICES.sell]: [rate(0, 0.01), rate(10, 0.1, 1800)],
  } });
  const { rows } = await readGridHistory(hass, PRICES, 7, NOW);
  const prices = [null, 0.2, null, null, null, 0, -0.1, null, null, null, null, 0.3];
  assert.equal(rows.length, 168);
  assert.deepEqual(rows.slice(0, prices.length).map((row) => row.buy), prices);
  assert.ok(rows.every((row) => (row.buy === null) === (row.sell === null) && row.spot === null));
});

test("missing History leaves meter coverage intact and never invents prices", async () => {
  const hass = fixture({ history: new Error("History disabled") });
  const { rows } = await readGridHistory(hass, { buy: PRICES.buy, sell: PRICES.sell }, 7, NOW);
  assert.equal(rows.length, 168);
  assert.ok(rows.every(({ buy, sell, spot }) => buy === null && sell === null && spot === null));
  assert.deepEqual(hass.calls[3].entity_ids, [PRICES.buy, PRICES.sell]);
});

test("spot coverage is independent and an import rate can never double as a spot rate", async () => {
  const history = {
    [PRICES.buy]: [rate(0, 0.19)],
    [PRICES.spot]: [rate(0, -0.01, 3), rate(1, 0.03, 1, "EUR/MWh")],
  };
  const { rows } = await readGridHistory(fixture({ history }), PRICES, 7, NOW);
  assert.equal(rows[0].spot, -0.01);
  assert.equal(rows[0].buy, null);
  assert.equal(rows[1].spot, null);
  const alias = await readGridHistory(fixture({ history }), { ...PRICES, spot: PRICES.buy }, 7, NOW);
  assert.equal(alias.rows[0].spot, null);
});

test("requires distinct import and export energy meters", async () => {
  for (const sources of [[], [{ ...GRID, stat_energy_to: null }], [{ ...GRID, stat_energy_to: GRID.stat_energy_from }]]) {
    await assert.rejects(readGridHistory(fixture({ sources }), PRICES), /import and export/);
  }
  await assert.rejects(readGridHistory(fixture({ unit: "kW" }), PRICES), /energy units/);
  await assert.rejects(readGridHistory(fixture(), PRICES, 99), RangeError);
});
