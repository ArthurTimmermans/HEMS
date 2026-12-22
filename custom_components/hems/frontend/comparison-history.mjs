/** Read completed Dutch tariff days from Home Assistant's Energy and Recorder APIs. */
const HOUR = 3_600_000;
const RATE_GRACE = 60_000;
// Recorder converts known energy units to the requested kWh. Unsupported
// units are returned unchanged, so verify them before using any numbers.
const ENERGY_UNITS = new Set([
  "mWh", "Wh", "kWh", "MWh", "GWh", "TWh", "J", "kJ", "MJ", "GJ",
  "cal", "kcal", "Mcal", "Gcal", "thm",
]);
const dutchClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Amsterdam", year: "numeric", month: "numeric", day: "numeric",
  hour: "numeric", hourCycle: "h23",
});

function localParts(time) {
  return Object.fromEntries(dutchClock.formatToParts(time).map(({ type, value }) => [type, +value]));
}

function midnight(date) {
  // At UTC midnight Amsterdam is one or two hours ahead. The clock change on
  // transition days happens later, so this is also the offset at local midnight.
  return date - localParts(date).hour * HOUR;
}

async function gridMeters(hass) {
  const setup = "Configure separate grid import and export energy meters in Home Assistant Energy.";
  let prefs;
  try {
    prefs = await hass.callWS({ type: "energy/get_prefs" });
  } catch (error) {
    if (error?.code === "not_found" || error?.code === "unknown_command") throw new Error(setup);
    throw error;
  }
  const grids = (prefs?.energy_sources ?? []).filter((source) => source.type === "grid");
  const ids = (key) => [...new Set(grids.map((source) => source[key]).filter(Boolean))];
  const imports = ids("stat_energy_from");
  const exports = ids("stat_energy_to");
  if (!imports.length || !exports.length || imports.some((id) => exports.includes(id))) {
    throw new Error(setup);
  }
  const all = [...imports, ...exports];
  const metadata = await hass.callWS({ type: "recorder/get_statistics_metadata", statistic_ids: all });
  for (const id of all) {
    const meter = metadata.find((item) => item.statistic_id === id);
    if (!meter?.has_sum || !ENERGY_UNITS.has(meter.statistics_unit_of_measurement)) {
      throw new Error("Check grid meter energy units and cumulative statistics in Home Assistant.");
    }
  }
  return { imports, exports, all };
}

function meterSeries(rows) {
  const byTime = new Map();
  for (const row of rows ?? []) {
    byTime.set(row.start, byTime.has(row.start) ? null : row);
  }
  return byTime;
}

function total(meters, time) {
  let kwh = 0;
  for (const meter of meters) {
    const current = meter.get(time);
    const previous = meter.get(time - HOUR);
    // Recorder subtracts the last available sum, even across a gap, and
    // assumes a starting sum of zero if the previous reading is missing.
    if (previous?.end !== time || current?.end !== time + HOUR ||
        !Number.isFinite(previous.sum) || !Number.isFinite(current.sum) ||
        !Number.isFinite(current.change) || current.change < -1e-9) return null;
    kwh += Math.max(0, current.change);
  }
  return kwh;
}

function hourlyRates(states, start, end) {
  const rates = new Map();
  if (!states?.length || states.some((s) => !Number.isFinite(s.lu))) return rates;
  // Compressed history uses seconds. Recorder statistics use milliseconds.
  const updates = states.map(({ lu, s, a }) => ({
    time: lu * 1000,
    price: a?.unit_of_measurement === "EUR/kWh" && typeof s === "string" && s.trim()
      ? Number(s) : null,
  })).sort((a, b) => a.time - b.time);
  let next = 0;
  for (let hour = start; hour < end; hour += HOUR) {
    // HEMS refreshes just after the boundary. An unchanged sensor remains
    // valid until another event, including an explicit unavailable state.
    while (updates[next]?.time <= hour + RATE_GRACE) next++;
    const price = updates[next - 1]?.price;
    // A later change or outage means we cannot price the whole hour.
    if (Number.isFinite(price) && (next === updates.length || updates[next].time >= hour + HOUR)) {
      rates.set(hour, price);
    }
  }
  return rates;
}

async function readRates(hass, { buy, sell, spot } = {}, start, end) {
  const ids = [buy, sell, spot].filter((id) => /^sensor\.[a-z0-9_]+$/.test(id));
  if (!ids.length) return {};
  let history;
  try {
    history = await hass.callWS({
      type: "history/history_during_period",
      // History queries use strict < and > for the prior state and changes.
      // Include a price update stamped at exactly midnight.
      start_time: new Date(start - 1).toISOString(),
      end_time: new Date(end).toISOString(),
      entity_ids: [...new Set(ids)],
      include_start_time_state: true,
      significant_changes_only: true,
      minimal_response: false,
      no_attributes: false,
    });
  } catch {
    // History is optional, even when long-term meter statistics are available.
    return {};
  }
  return {
    buy: hourlyRates(history[buy], start, end),
    sell: hourlyRates(history[sell], start, end),
    spot: spot !== buy && spot !== sell ? hourlyRates(history[spot], start, end) : null,
  };
}

export async function readGridHistory(hass, sensors, days = 7, now = Date.now()) {
  if (![7, 30, 365].includes(days)) throw new RangeError("Choose 7, 30 or 365 completed days.");
  const { year, month, day } = localParts(now);
  const start = midnight(Date.UTC(year, month - 1, day - days));
  const end = midnight(Date.UTC(year, month - 1, day));
  const { imports, exports, all } = await gridMeters(hass);
  const [stats, prices] = await Promise.all([
    hass.callWS({
      type: "recorder/statistics_during_period",
      start_time: new Date(start - HOUR).toISOString(),
      end_time: new Date(end).toISOString(),
      statistic_ids: all,
      period: "hour",
      units: { energy: "kWh" },
      types: ["change", "sum"],
    }),
    days === 365 ? {} : readRates(hass, sensors, start, end),
  ]);
  const from = imports.map((id) => meterSeries(stats[id]));
  const to = exports.map((id) => meterSeries(stats[id]));
  const rows = [];
  for (let time = start; time < end; time += HOUR) {
    const importKwh = total(from, time);
    const exportKwh = total(to, time);
    if (importKwh === null || exportKwh === null) continue;
    const buy = prices.buy?.get(time);
    const sell = prices.sell?.get(time);
    const paired = buy !== undefined && sell !== undefined;
    rows.push({
      start: time, hours: 1, importKwh, exportKwh,
      buy: paired ? buy : null, sell: paired ? sell : null,
      spot: prices.spot?.get(time) ?? null,
    });
  }
  return { start, end, expectedHours: (end - start) / HOUR, rows };
}
