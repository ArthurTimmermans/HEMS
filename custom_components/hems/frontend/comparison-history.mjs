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

export function completedWindow(days, now) {
  if (![7, 30, 365].includes(days)) throw new RangeError("Choose 7, 30 or 365 completed days.");
  const { year, month, day } = localParts(now);
  const start = midnight(Date.UTC(year, month - 1, day - days));
  const end = midnight(Date.UTC(year, month - 1, day));
  return { start, end, expectedHours: (end - start) / HOUR };
}

export async function gridMeters(hass) {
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

export function meterSeries(rows) {
  const byTime = new Map();
  for (const row of rows ?? []) {
    byTime.set(row.start, byTime.has(row.start) ? null : row);
  }
  return byTime;
}

export function total(meters, time) {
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

function hourlyRates(states, start, end, carry, maxAge) {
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
    const update = updates[next - 1];
    // A later change or outage means we cannot price the whole hour.
    if (updates[next]?.time < hour + HOUR || (update && !Number.isFinite(update.price))) {
      // An explicit gap overrides even a partially populated hourly mean.
      if (carry) rates.set(hour, null);
    } else if (update && carry && update.time < hour) {
      // Replays prefer a known hourly mean over a carried price. Store the
      // latter separately, with a bound on how long it may cover silent gaps.
      if (hour - Math.floor(update.time / HOUR) * HOUR < maxAge) carry.set(hour, update.price);
    } else if (update) {
      rates.set(hour, update.price);
    }
  }
  return rates;
}

export async function readRates(hass, { buy, sell, spot } = {}, start, end, maxAge = 0) {
  const ids = [buy, sell, spot].filter((id) => /^sensor\.[a-z0-9_]+$/.test(id));
  if (!ids.length) return {};
  let history;
  try {
    history = await hass.callWS({
      type: "history/history_during_period",
      // History queries use strict < and > for the prior state and changes.
      // Include midnight changes. For bounded replays, look back far enough
      // to avoid treating an old initial state as a fresh price change.
      start_time: new Date(start - maxAge - 1).toISOString(),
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
  const carried = maxAge ? { buy: new Map(), sell: new Map() } : {};
  return {
    buy: hourlyRates(history[buy], start, end, carried.buy, maxAge),
    sell: hourlyRates(history[sell], start, end, carried.sell, maxAge),
    spot: spot !== buy && spot !== sell ? hourlyRates(history[spot], start, end) : null,
    carried,
  };
}

export async function readGridHistory(hass, sensors, days = 7, now = Date.now()) {
  const { start, end, expectedHours } = completedWindow(days, now);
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
  return { start, end, expectedHours, rows };
}
