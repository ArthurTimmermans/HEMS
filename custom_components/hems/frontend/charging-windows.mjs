/** Pure estimates for an individual car, without changing the existing plan. */
const HOUR = 3600000;
const EPS = 1e-9;
const rounded = (value, places) => Number(value.toFixed(places));
const local = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Amsterdam", timeZoneName: "longOffset", hourCycle: "h23",
  year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});

// Use elapsed UTC time throughout. Include the local offset to distinguish
// the two 02:00 hours on the autumn clock change.
function dutchIso(time) {
  const { year, month, day, hour, minute, second, timeZoneName } = Object.fromEntries(
    local.formatToParts(Math.round(time)).map(({ type, value }) => [type, value]),
  );
  return `${year}-${month}-${day}T${hour}:${minute}:${second}${timeZoneName.slice(3)}`;
}

export function quantity(value) {
  if (typeof value !== "string") return value;
  const raw = value.trim().replace(",", ".");
  return /^(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw) ? Number(raw) : NaN;
}

/** Battery energy from usable pack capacity, plus charging losses at the wall. */
export function chargeNeeds(level, target, capacity, efficiencyPct) {
  const [soc, limit, kwh, efficiency] = [level, target, capacity, efficiencyPct].map(quantity);
  if (![soc, limit].every((n) => Number.isFinite(n) && n >= 0 && n <= 100)) {
    throw new Error("Enter a battery level and target between 0 and 100%.");
  }
  if (!Number.isFinite(kwh) || kwh <= 0) throw new Error("Enter a positive usable battery capacity.");
  if (!Number.isFinite(efficiency) || efficiency <= 0 || efficiency > 100) {
    throw new Error("Enter charging efficiency above 0 and up to 100%.");
  }
  const battery = kwh * (Math.max(0, limit - soc) / 100);
  const wall = battery / (efficiency / 100);
  if (!Number.isFinite(wall)) throw new Error("Check battery capacity and charging efficiency.");
  return { battery_kwh: battery, wall_kwh: wall };
}

function interval(step, maxKw, limit, observed) {
  const { start: iso, hours, buy, sell, grid_kw, battery_kw, ev_kw } = step;
  let start = typeof iso === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(iso) ? Date.parse(iso) : NaN;
  if (![start, hours, buy, sell, grid_kw, battery_kw, ev_kw].every(Number.isFinite) ||
      hours <= 0 || hours > 1 || ev_kw < 0) {
    throw new Error("Invalid charging interval.");
  }
  // The plan timestamps omit fractional seconds but the first interval's
  // duration retains them. Its tariff ends on the hour.
  const boundary = (Math.floor(start / HOUR) + 1) * HOUR;
  let end = start + hours * HOUR;
  if (Math.abs(end - boundary) <= 1010) {
    end = boundary;
    start = Math.max(start, end - hours * HOUR);
  }
  if (end > boundary) throw new Error("Charging interval crosses a tariff boundary.");

  // Keep the plan's PV and battery charging. Remove the planned car or the
  // first interval's measured load and never rely on battery discharge.
  const base = grid_kw - (ev_kw || observed) - Math.min(0, battery_kw);
  const kw = Math.min(maxKw, Math.max(0, limit - base));
  // Removing the original EV can expose PV beyond the export limit.
  const cost = (grid) => Math.max(grid, -limit) * (grid >= 0 ? buy : sell);
  return { start, end, kw, costPerHour: cost(base + kw) - cost(base) };
}

// The car takes the available power while charging. Sliding a session by a
// kWh changes cost linearly until its start or end crosses a boundary. Check
// both directions to include optima that start partway through an hour.
function sessions(slots, target) {
  const candidates = [];
  if (!target) return candidates;
  for (const reverse of [false, true]) {
    const order = reverse ? [...slots].reverse() : slots;
    for (const [i, anchor] of order.entries()) {
      let start = reverse ? anchor.end : anchor.start;
      let end = start, kwh = 0, cost = 0;
      for (let j = i; j < order.length; j++) {
        const slot = order[j];
        const adjacent = reverse ? slot.end === start : slot.start === end;
        if (!adjacent || slot.kw <= 0) break;
        const hours = Math.min((target - kwh) / slot.kw, (slot.end - slot.start) / HOUR);
        kwh += hours * slot.kw;
        cost += hours * slot.costPerHour;
        if (reverse) start = slot.end - hours * HOUR;
        else end = slot.start + hours * HOUR;
        if (target - kwh < EPS) break;
      }
      if (kwh > 0) candidates.push({ start, end, kwh, cost });
    }
  }
  return candidates;
}

function bestSession(date, slots, required) {
  // Prefer greatest feasible energy, then lowest incremental cost including
  // lost exports, then earliest start. Savings require two complete sessions.
  const candidates = sessions(slots, required);
  const best = candidates.sort((a, b) => rounded(b.kwh - a.kwh, 9) ||
    rounded(a.cost - b.cost, 9) || a.start - b.start)[0];
  const earliest = candidates.filter((s) => required - s.kwh < EPS).sort((a, b) => a.start - b.start)[0];
  const coverage = slots.reduce((hours, slot) => hours + (slot.end - slot.start) / HOUR, 0);
  return {
    date,
    start: best ? dutchIso(best.start) : null,
    end: best ? dutchIso(best.end) : null,
    kwh: rounded(best?.kwh ?? 0, 4),
    cost: rounded(best?.cost ?? 0, 5),
    missing_kwh: rounded(Math.max(0, required - (best?.kwh ?? 0)), 4),
    hours: best ? rounded((best.end - best.start) / HOUR, 6) : 0,
    coverage_hours: rounded(coverage, 6),
    savings: earliest ? rounded(Math.max(0, earliest.cost - best.cost), 5) : null,
  };
}

/** Independent continuous charging alternatives for today and tomorrow. */
export function dailyWindows(steps, requiredKwh, maxKw, gridLimitKw, observedEvKw = 0) {
  if (![requiredKwh, maxKw, gridLimitKw, observedEvKw].every((n) => Number.isFinite(n) && n >= 0)) {
    throw new Error("Invalid charging demand or power limit.");
  }
  const days = new Map();
  let previousEnd, tomorrow;
  for (const [i, step] of steps.entries()) {
    const slot = interval(step, maxKw, gridLimitKw, i === 0 ? observedEvKw : 0);
    if (slot.start < previousEnd) throw new Error("Overlapping or unordered charging intervals.");
    previousEnd = slot.end;
    const date = dutchIso(slot.start).slice(0, 10);
    // Compare local calendar dates independent of 23- or 25-hour elapsed days.
    if (!i) tomorrow = Date.parse(date) + 24 * HOUR;
    if (Date.parse(date) > tomorrow) break;
    if (!days.has(date)) days.set(date, []);
    days.get(date).push(slot);
  }
  return [...days].map(([date, slots]) => bestSession(date, slots, requiredKwh));
}
