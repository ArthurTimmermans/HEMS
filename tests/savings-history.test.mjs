import assert from "node:assert/strict";
import test from "node:test";
import { readSavingsHistory } from "../custom_components/hems/frontend/savings-history.mjs";

const HOUR = 3_600_000;
const NOW = Date.parse("2028-01-08T09:00:00Z");
const START = Date.parse("2027-12-31T23:00:00Z");
const CONFIG = {
  load_sensor: "sensor.home", solar_sensor: ["sensor.east", "sensor.west"], solar_inverted: true,
  ev_power: "sensor.car", battery_charge_sensor: "sensor.charge", battery_discharge_sensor: "sensor.discharge",
  soc_sensor: "sensor.level", capacity_kwh: 10, buy: "sensor.buy", sell: "sensor.sell",
};
const GRID = { type: "grid", stat_energy_from: "sensor.import", stat_energy_to: "sensor.export" };
const prices = (i, s, delay = 0, unit = "EUR/kWh") => ({
  lu: (START + i * HOUR) / 1000 + delay, s: String(s), a: { unit_of_measurement: unit },
});

function fixture({ metadata, adjust, raw = {}, grid = true } = {}) {
  const calls = [];
  // The recorder returns hourly means in the requested power and energy units.
  const signals = {
    "sensor.home": ["W", 800], "sensor.east": ["kW", -0.5], "sensor.west": ["W", -250],
    "sensor.car": ["W", 400], "sensor.charge": ["W", -25], "sensor.discharge": ["kW", 0],
    "sensor.level": ["%", 52], "sensor.buy": ["EUR/kWh", 0.21], "sensor.sell": ["EUR/kWh", -0.05],
    "sensor.import": ["Wh"], "sensor.export": ["kWh"],
  };
  return {
    calls,
    async callWS(message) {
      calls.push(message);
      const { type, statistic_ids: ids } = message;
      if (type === "energy/get_prefs") {
        if (!grid) throw new Error("Energy unavailable");
        return { energy_sources: [GRID] };
      }
      if (type === "recorder/get_statistics_metadata") {
        return ids.map((statistic_id) => {
          const [unit, value] = signals[statistic_id];
          const entry = {
            statistic_id, statistics_unit_of_measurement: unit,
            mean_type: value === undefined ? 0 : 1, has_sum: value === undefined,
          };
          metadata?.(entry);
          return entry;
        });
      }
      if (type === "history/history_during_period") {
        if (raw instanceof Error) throw raw;
        return raw;
      }
      assert.equal(type, "recorder/statistics_during_period");
      assert.deepEqual(message.units, { power: "kW", energy: "kWh" });
      assert.deepEqual(message.types, ["mean", "change", "sum"]);
      assert.equal(message.period, "hour");
      const stats = {};
      for (const id of ids) {
        const [unit, value] = signals[id];
        const rows = stats[id] = [];
        for (let t = Date.parse(message.start_time); t < Date.parse(message.end_time); t += HOUR) {
          const change = id === "sensor.import" ? 0.09 : 0.015;
          const values = value === undefined
            ? { change, sum: 10 + rows.length * change }
            : { mean: unit === "W" ? value / 1000 : value };
          rows.push({ start: t, end: t + HOUR, ...values });
        }
      }
      adjust?.(stats);
      return stats;
    },
  };
}

test("assembles normalised readings, directional flows and opening levels with only read calls", async () => {
  const hass = fixture({
    adjust(s) { s["sensor.level"][0].mean = 48; },
    raw: { "sensor.buy": [prices(0, -0.04, 0.6)], "sensor.sell": [prices(0, 0)] },
  });
  const result = await readSavingsHistory(hass, CONFIG, 7, NOW);
  assert.deepEqual(result.rows[0], {
    start: START, load: 0.8, solar: 0.75, ev: 0.4, buy: -0.04, sell: 0,
    charge: 0.025, discharge: 0, soc: 48, importKwh: 0.09, exportKwh: 0.015,
  });
  assert.equal(result.rows[1].soc, 52);
  assert.equal(result.rows[1].buy, 0.21);
  assert.equal(result.rows[1].sell, -0.05);
  assert.match(result.notes.join(" "), /mean charge/);
  assert.match(result.notes.join(" "), /mean rates/);
  assert.equal(result.rows.length, 168);
  assert.equal(hass.calls.length, 5);
  const history = hass.calls.find((c) => c.type.startsWith("history/"));
  assert.deepEqual(history.entity_ids, ["sensor.buy", "sensor.sell"]);
  assert.equal(Date.parse(history.start_time), START - 24 * HOUR - 1);
  const stats = hass.calls.find((c) => c.type === "recorder/statistics_during_period");
  assert.equal(Date.parse(stats.start_time), START - HOUR);
});

test("rejects partial, duplicate or invalid samples and never bridges meter gaps", async () => {
  const hass = fixture({
    adjust(stats) {
      stats["sensor.home"][1].end -= 60_000;
      stats["sensor.home"][2].mean = -3;
      stats["sensor.east"][1].mean = 0.5;
      stats["sensor.west"].push(stats["sensor.west"][2]);
      stats["sensor.east"].splice(3, 1);
      stats["sensor.level"][0].mean = 110;
      stats["sensor.charge"][1].mean = NaN;
      stats["sensor.discharge"][2].mean = null;
      stats["sensor.car"][2].mean = -1;
      stats["sensor.import"].splice(1, 1);
      stats["sensor.export"][2].change = -5;
      stats["sensor.buy"][1].mean = Infinity;
    },
  });
  const { rows } = await readSavingsHistory(hass, CONFIG, 7, NOW);
  assert.deepEqual(rows.slice(0, 3).map((r) => r.solar), [null, null, null]);
  assert.deepEqual(rows.slice(0, 3).map((r) => r.load), [null, null, 0.8]);
  assert.deepEqual(rows.slice(0, 3).map((r) => r.importKwh), [null, null, 0.09]);
  assert.equal(rows[1].exportKwh, null);
  assert.equal(rows[0].soc, null);
  assert.equal(rows[0].charge, null);
  assert.equal(rows[1].discharge, null);
  assert.equal(rows[1].ev, null);
  assert.equal(rows[0].buy, null);
});

test("explicit price outages override partial means while expired price history uses statistics", async () => {
  const hass = fixture({
    raw: {
      "sensor.buy": [prices(0, 0.15), prices(1, "unavailable"), prices(3, 0.25, 300),
        prices(5, 0.1, 0, "USD/kWh"), prices(6, 0.19), prices(6, 0.21, 2400), prices(7, 0.22, 30)],
    },
  });
  const { rows } = await readSavingsHistory(hass, CONFIG, 7, NOW);
  assert.deepEqual(rows.slice(0, 8).map((r) => r.buy), [0.15, null, null, null, 0.21, null, null, 0.22]);
  assert.ok(rows.every((r) => r.sell === -0.05));
});

test("handles missing price statistics, invalid units and no Energy setup without fabricating readings", async () => {
  const hass = fixture({
    metadata(m) {
      if (m.statistic_id === "sensor.home") m.statistics_unit_of_measurement = "kWh";
      if (m.statistic_id === "sensor.buy") m.mean_type = 0;
      if (m.statistic_id === "sensor.sell") m.statistics_unit_of_measurement = "ct/kWh";
      if (m.statistic_id === "sensor.car") m.mean_type = 2;
    },
    raw: { "sensor.buy": [prices(0, 0.15)] },
    grid: false,
  });
  const { rows, notes } = await readSavingsHistory(hass, CONFIG, 7, NOW);
  assert.equal(rows[0].buy, 0.15);
  assert.equal(rows[1].buy, 0.15);
  assert.equal(rows[23].buy, 0.15);
  assert.equal(rows[24].buy, null);
  assert.match(notes.join(" "), /24 hours/);
  assert.ok(rows.every((r) => [r.load, r.ev, r.sell, r.importKwh, r.exportKwh].every((v) => v === null)));
  assert.match(notes.join(" "), /home use, charger power, export rates/);
  assert.match(notes.join(" "), /meter statistics/);
  assert.equal(rows[1].solar, 0.75);
});

test("supports stored energy as charge level, unconfigured EVs, positive PV and no raw history", async () => {
  const hass = fixture({
    metadata(m) {
      if (m.statistic_id === "sensor.level") m.statistics_unit_of_measurement = "Wh";
      if (m.mean_type === 1) {
        delete m.mean_type;
        m.has_mean = true;
      }
    },
    adjust(stats) {
      stats["sensor.level"][0].mean = 4;
      stats["sensor.east"][1].mean = 1.5;
    },
    raw: new Error("No history"),
  });
  const config = { ...CONFIG, ev_power: null, solar_sensor: ["sensor.east"], solar_inverted: false };
  const { rows } = await readSavingsHistory(hass, config, 7, NOW);
  assert.equal(rows[0].soc, 40);
  assert.equal(rows[0].ev, 0);
  assert.equal(rows[0].buy, 0.21);
  assert.equal(rows[0].solar, 1.5);
});

test("bounds annual reads and preserves every elapsed hour on both Amsterdam clock changes", async () => {
  for (const [days, now, first, last, expected] of [
    [7, "2027-03-31T22:30Z", "2027-03-24T23:00Z", "2027-03-31T22:00Z", 167],
    [30, "2027-10-31T23:05Z", "2027-10-01T22:00Z", "2027-10-31T23:00Z", 721],
    [365, "2028-03-01T10:00Z", "2027-03-01T23:00Z", "2028-02-29T23:00Z", 8760],
  ]) {
    const hass = fixture();
    const result = await readSavingsHistory(hass, CONFIG, days, Date.parse(now));
    assert.equal(result.start, Date.parse(first));
    assert.equal(result.end, Date.parse(last));
    assert.equal(result.expectedHours, expected);
    assert.equal(result.rows.length, expected);
    assert.ok(result.rows.every((row, i) => row.start === result.start + i * HOUR &&
      row.importKwh === 0.09 && row.soc === 52 && row.buy === 0.21));
    const calls = hass.calls.filter((c) => c.start_time);
    assert.equal(calls.length, 2 * Math.ceil(expected / (30 * 24)));
    assert.ok(calls.every((c) => Date.parse(c.end_time) - Date.parse(c.start_time) <= (31 * 24 + 1) * HOUR));
  }
  const hass = fixture();
  await assert.rejects(readSavingsHistory(hass, CONFIG, 90, NOW), RangeError);
  assert.equal(hass.calls.length, 0);
});

test("stops a superseded annual read after its in-flight batch", async () => {
  let active = true;
  const hass = fixture({ adjust() { active = false; } });
  assert.equal(await readSavingsHistory(hass, CONFIG, 365, NOW, () => active), null);
  assert.equal(hass.calls.filter((c) => c.type === "recorder/statistics_during_period").length, 1);
});
