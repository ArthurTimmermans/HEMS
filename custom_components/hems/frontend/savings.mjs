/** Compare counterfactuals on the same recorded hours. No Home Assistant access. */
import { simulateDay } from "./savings-dispatch.mjs";

const HOUR = 3600000;
const day = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Europe/Amsterdam", year: "numeric", month: "2-digit", day: "2-digit",
});
const valid = (value) => Number.isFinite(value) && value >= 0;
const spend = (r, net) => net * (net >= 0 ? r.buy : r.sell);

// Separate two-way meter totals include intrahour trading. Only compare the
// *difference* between two hourly net flows, so this never gets counted as
// battery savings. If grid meters are missing use gross home power and PV.
function observed(rows, config) {
  if (!rows.every((r) => valid(r.charge) && valid(r.discharge))) return null;
  // A what-if replay must not rewrite the observed reference.
  const efficiency = config.observedEfficiency ?? config.efficiency;
  let gross = 0, wear = 0, balance = 0, price = 0, meterHours = 0, observedStandby = 0;
  for (const r of rows) {
    const delta = r.charge - r.discharge;
    const metered = valid(r.importKwh) && valid(r.exportKwh);
    const grid = metered ? r.importKwh - r.exportKwh : r.load - r.solar + delta;
    if (metered) meterHours++;
    if (r.charge + r.discharge < 1e-9) {
      observedStandby += spend(r, grid + (config.standby_w ?? 0) / 1000) - spend(r, grid);
    }
    gross += spend(r, grid - delta) - spend(r, grid);
    wear += r.discharge * config.wear_per_kwh;
    // AC kWh needed to replace any net draw on the opening inventory.
    balance += r.discharge / efficiency - r.charge;
    price += Math.max(0, r.buy);
  }
  const adjustment = balance * price / rows.length;
  return { realized: gross - wear - adjustment, adjustment, meterHours, observedWear: wear, observedStandby };
}

const keys = [
  "hours", "expected", "baseline", "optimized", "gross", "net", "wear",
  "solarSavings", "solarKwh", "chargeKwh", "dischargeKwh", "evSavings",
  "curtailSavings", "evKwh", "shiftedKwh", "realized", "matched", "matchedNet",
  "meterHours", "adjustment", "observedWear", "fallbacks", "infeasible",
  "idleHours", "standbyCost", "observedStandby",
];
const empty = () => Object.fromEntries(keys.map((k) => [k, 0]));
function add(to, from) {
  for (const key of keys) to[key] += from[key] ?? 0;
  return to;
}

function finish(t) {
  t.battery = t.net - t.evSavings - t.curtailSavings;
  if (!t.matched) t.realized = null;
  // Preserve negative results. An observed strategy can beat a simulation
  // with stricter availability, hourly dispatch and daily storage constraints.
  t.missed = t.matched ? t.matchedNet - t.realized : null;
  return t;
}

function blocks(profile) {
  const { rows, start, end, expectedHours } = profile;
  if (!Number.isInteger(expectedHours) || expectedHours < 1 || expectedHours > 8785 ||
      end - start !== expectedHours * HOUR || !Number.isFinite(start)) {
    throw new Error("Invalid history window.");
  }
  const at = new Map();
  for (const row of rows) at.set(row.start, at.has(row.start) ? null : row);
  const days = [];
  let previous, run;
  for (let time = start; time < end; time += HOUR) {
    const date = day.format(time);
    if (date !== previous) {
      days.push({ ...empty(), date, start: time, runs: [] });
      previous = date;
      run = null;
    }
    const current = days.at(-1);
    current.expected++;
    const row = at.get(time);
    if (!row || ![row.load, row.solar, row.ev].every(valid) ||
        !Number.isFinite(row.buy) || !Number.isFinite(row.sell)) {
      run = null;
      continue;
    }
    if (!run) current.runs.push(run = []);
    run.push(row);
  }
  return days;
}

// Yield between groups of days so a longer replay can be superseded on mobile.
export async function replay(profile, config, delayHours = 4, active = () => true) {
  const days = blocks(profile);
  const total = empty();
  let tick = performance.now();
  for (const d of days) {
    if (!active()) return null;
    for (const rows of d.runs) {
      const result = simulateDay(rows, config, delayHours);
      if (!result) {
        d.infeasible += rows.length;
        continue;
      }
      add(d, result);
      d.hours += rows.length;
      if (!Number.isFinite(rows[0].soc)) d.fallbacks++;
      const actual = observed(rows, config);
      if (actual) {
        add(d, actual);
        d.matched += rows.length;
        d.matchedNet += result.net;
      }
    }
    delete d.runs;
    finish(d);
    add(total, d);
    if (performance.now() - tick > 24) {
      await new Promise((resolve) => setTimeout(resolve, 0));
      tick = performance.now();
    }
  }
  return { ...finish(total), days };
}

// Keep the first/last partial month separate on a rolling year.
export function periods(days, monthly) {
  if (!monthly) return days;
  const months = new Map();
  for (const d of days) {
    const date = d.date.slice(0, 7);
    if (!months.has(date)) months.set(date, { ...empty(), date, start: d.start });
    add(months.get(date), d);
  }
  return Array.from(months.values(), finish);
}

export function returns(report, cost, measured = false) {
  const source = measured ? "realized" : "battery";
  const benefit = (row) => row[source] - (measured ? row.observedStandby : row.standbyCost);
  const hours = measured ? "matched" : "hours";
  if (!Number.isFinite(cost) || cost <= 0 || !report[hours]) return null;
  // The period return always uses only recorded hours. The run rate uses
  // complete local days, never extrapolating from scattered hourly fragments.
  const complete = report.days.filter((d) => d[hours] === d.expected);
  const saved = complete.reduce((sum, d) => sum + benefit(d), 0);
  return {
    percent: 100 * benefit(report) / cost,
    complete: complete.length,
    years: saved > 1e-8 ? cost * complete.length / (365 * saved) : null,
  };
}
