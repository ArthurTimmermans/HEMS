/** Assemble complete Amsterdam days of measured inputs. Never fill gaps with forecasts. */
import { completedWindow, gridMeters, meterSeries, readRates, total } from "./comparison-history.mjs";

const HOUR = 3_600_000;
const MAX_RATE_AGE = 24 * HOUR;
const BATCH = 30 * 24 * HOUR;
const POWER = ["W", "kW"];
const RATE = ["EUR/kWh"];
const LEVEL = ["%", "Wh", "kWh"];

function hourlyMeans(metadata, config) {
  // Recorder converts recognised power and energy units to the requested kW
  // and kWh. Verify metadata first because invalid units pass through unchanged.
  const units = new Map(metadata
    .filter((m) => m.mean_type === 1 || (m.mean_type == null && m.has_mean))
    .map((m) => [m.statistic_id, m.statistics_unit_of_measurement]));
  const ids = new Set();
  function valid(id, allowed) {
    if (!allowed.includes(units.get(id))) return null;
    ids.add(id);
    return id;
  }
  const sources = {
    load: valid(config.load_sensor, POWER),
    solar: (config.solar_sensor ?? []).map((id) => valid(id, POWER)),
    ev: valid(config.ev_power, POWER),
    charge: valid(config.battery_charge_sensor, POWER),
    discharge: valid(config.battery_discharge_sensor, POWER),
    soc: valid(config.soc_sensor, LEVEL),
    buy: valid(config.buy, RATE),
    sell: valid(config.sell, RATE),
  };
  return { ids, sources, levelUnit: units.get(config.soc_sensor) };
}

function mean(series, id, time) {
  const row = series.get(id)?.get(time);
  return row?.end === time + HOUR && Number.isFinite(row.mean) ? row.mean : null;
}

function nonnegative(value) {
  return value !== null && value >= 0 ? value : null;
}

function magnitude(value) {
  // These are separate directional sensors, either sign convention is valid.
  return value === null ? null : Math.abs(value);
}

function level(value, unit, capacity) {
  if (value === null || value < 0) return null;
  if (unit !== "%") {
    if (!Number.isFinite(capacity) || capacity <= 0) return null;
    value = 100 * value / capacity;
  }
  return value <= 100 + 1e-9 ? Math.min(value, 100) : null;
}

function production(series, solar, inverted, time) {
  if (!solar.length) return null;
  let value = 0;
  for (const id of solar) {
    const power = mean(series, id, time);
    if (power === null || (inverted ? power > 0 : power < 0)) return null;
    value += inverted ? -power : power;
  }
  return value;
}

async function statistics(hass, ids, start, end) {
  if (!ids.length) return {};
  return hass.callWS({
    type: "recorder/statistics_during_period",
    // The previous hour is needed for both the meter delta and opening charge.
    start_time: new Date(start - HOUR).toISOString(),
    end_time: new Date(end).toISOString(),
    statistic_ids: ids,
    period: "hour",
    units: { power: "kW", energy: "kWh" },
    types: ["mean", "change", "sum"],
  });
}

export async function readSavingsHistory(hass, config, days = 7, now = Date.now(), active = () => true) {
  const period = completedWindow(days, now);
  if (!active()) return null;
  const { start, end } = period;
  const notes = [];
  const selected = [...new Set([
    config.load_sensor, ...(config.solar_sensor ?? []), config.ev_power,
    config.battery_charge_sensor, config.battery_discharge_sensor,
    config.soc_sensor, config.buy, config.sell,
  ].filter(Boolean))];
  if (!selected.length) throw new Error("Configure HEMS sensors before loading savings.");
  const [metadata, grid] = await Promise.all([
    hass.callWS({ type: "recorder/get_statistics_metadata", statistic_ids: selected }),
    gridMeters(hass).catch(() => null),
  ]);
  if (!active()) return null;
  if (!grid) notes.push("Separate import and export meter statistics are unavailable in Home Assistant Energy.");
  const { ids, sources, levelUnit } = hourlyMeans(metadata, config);
  const all = [...ids, ...(grid?.all ?? [])];
  const rows = [];
  let usedMeanRate = false;
  let usedCarry = false;
  // Limit each response to a month, even for an annual replay. Raw history
  // is restricted to the two price entities, never high-frequency power.
  for (let from = start; from < end; from += BATCH) {
    const to = Math.min(end, from + BATCH);
    const [stats, prices] = await Promise.all([
      statistics(hass, all, from, to),
      readRates(hass, { buy: config.buy, sell: config.sell }, from, to, MAX_RATE_AGE),
    ]);
    // Let an obsolete request finish its current batch only.
    if (!active()) return null;
    const series = new Map(all.map((id) => [id, meterSeries(stats[id])]));
    const imports = grid?.imports.map((id) => series.get(id));
    const exports = grid?.exports.map((id) => series.get(id));
    const soc = (time) => level(mean(series, sources.soc, time), levelUnit, config.capacity_kwh);
    function rate(key, time) {
      // Keep explicit outages. If raw history has expired or a tariff stayed
      // constant, use that specific hour's long-term statistic, never today's rate.
      if (prices[key]?.has(time)) return prices[key].get(time);
      const value = mean(series, sources[key], time);
      if (value !== null) {
        usedMeanRate = true;
        return value;
      }
      const previous = prices.carried?.[key]?.get(time);
      if (previous !== undefined) usedCarry = true;
      return previous ?? null;
    }
    for (let time = from; time < to; time += HOUR) {
      rows.push({
        start: time,
        load: nonnegative(mean(series, sources.load, time)),
        solar: production(series, sources.solar, config.solar_inverted, time),
        ev: config.ev_power ? nonnegative(mean(series, sources.ev, time)) : 0,
        buy: rate("buy", time),
        sell: rate("sell", time),
        charge: magnitude(mean(series, sources.charge, time)),
        discharge: magnitude(mean(series, sources.discharge, time)),
        soc: soc(time - HOUR),
        importKwh: grid ? total(imports, time) : null,
        exportKwh: grid ? total(exports, time) : null,
      });
    }
  }
  if (rows.some((row) => row.soc !== null)) {
    notes.push("Opening battery levels use the preceding hour’s mean charge.");
  }
  if (usedMeanRate) notes.push("Where price changes were unavailable, HEMS used recorded hourly mean rates.");
  if (usedCarry) notes.push("Some unchanged prices rely on a reading within 24 hours. Silent gaps may look unchanged.");
  const absent = [["load", "home use"], ["solar", "solar output"], ["ev", "charger power"],
    ["buy", "import rates"], ["sell", "export rates"]]
    .filter(([key]) => rows.every((row) => row[key] === null))
    .map(([, label]) => label);
  if (absent.length) notes.push(`No usable hourly history for ${absent.join(", ")}. Check Recorder and the mapped sensors.`);
  return { ...period, rows, notes };
}
