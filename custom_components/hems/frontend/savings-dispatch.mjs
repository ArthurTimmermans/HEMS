/** Read-only hindsight simulation. Each row represents one complete elapsed hour. */
const HOUR = 3600000;
const EPS = 1e-9;

const spend = (row, grid) => grid * (grid < 0 ? row.sell : row.buy);
const fullSolar = (row, cfg, load = row.load) => spend(row, Math.max(-cfg.grid_kw, load - row.solar));
const feasible = (load, solar, cfg) =>
  load - solar <= cfg.grid_kw + EPS && (cfg.curtail || solar - load <= cfg.grid_kw + EPS);

// Delay the recorded profile intact. The replay assumes the car can stay
// connected for up to delay hours longer. Never overlap the next observed
// session or cross a missing interval or midnight. Keep ties at the original time.
function delaySessions(rows, cfg, delay) {
  const shifted = rows.map((row) => ({ ...row }));
  for (let first = 0; first < rows.length; first++) {
    if (!rows[first].ev) continue;
    let end = first;
    while (end < rows.length && rows[end].ev > 0) end++;
    const session = rows.slice(first, end);
    if (!session.some((r) => r.ev > r.load + EPS || r.ev > cfg.ev_max_kw + EPS)) {
      let until = end;
      while (until < rows.length && until < end + delay && !rows[until].ev) until++;
      let best = 0, least = Infinity;
      for (let offset = 0; offset <= until - end; offset++) {
        let cost = 0;
        for (let i = first; i < until; i++) {
          const row = rows[i];
          const load = row.load - row.ev + (session[i - first - offset]?.ev ?? 0);
          if (!feasible(load, row.solar, cfg)) {
            cost = Infinity;
            break;
          }
          cost += fullSolar(row, cfg, load);
        }
        if (cost < least - EPS) {
          best = offset;
          least = cost;
        }
      }
      if (best) {
        for (let i = first; i < end + best; i++) {
          const ev = session[i - first - best]?.ev ?? 0;
          shifted[i].load = rows[i].load - rows[i].ev + ev;
          shifted[i].ev = ev;
        }
      }
    }
    first = end - 1;
  }
  return shifted;
}

// For fixed battery power the grid cost is linear on either side of zero.
// Check the endpoints and zero, including negative import and export tariffs.
function gridPower(row, cfg, battery) {
  const demand = row.load + battery;
  const low = Math.max(-cfg.grid_kw, demand - row.solar);
  if (!cfg.curtail) return low;
  const high = Math.min(cfg.grid_kw, demand);
  if (low < 0 && high >= 0 && row.sell < 0 && row.buy >= 0) return 0;
  return spend(row, high) < spend(row, low) ? high : low;
}

// Limit the discretisation to energy that could be both stored and released.
// Keep exact starting charge, reachable boundaries, and one-hour transitions
// at the hardware, grid and PV-surplus limits for small loads and short runs.
function levelsFor(hours, cfg, initial, reserve, eta) {
  const levels = new Set([initial]);
  if (initial < reserve) return [initial];
  const span = Math.min(
    hours.reduce((sum, h) => sum + h.up, 0),
    hours.reduce((sum, h) => sum + h.down, 0),
  );
  const low = Math.max(reserve, initial - span);
  const high = Math.min(cfg.capacity_kwh, initial + span);
  if (high - low < EPS) return [initial];
  levels.add(low);
  levels.add(high);
  for (let i = 1; i < 48; i++) levels.add(low + (high - low) * i / 48);
  for (const { row, up, down } of hours) {
    const surplus = Math.min(up, Math.max(0, row.solar - row.load) * eta);
    for (const delta of [up, down, surplus]) {
      if (initial + delta < high) levels.add(initial + delta);
      if (initial - delta > low) levels.add(initial - delta);
    }
  }
  return [...levels].sort((a, b) => a - b);
}

function layer(n) {
  return {
    cost: new Float64Array(n).fill(Infinity),
    gridOnly: new Float64Array(n).fill(Infinity),
    charge: new Float64Array(n),
    solar: new Float64Array(n),
    idleHours: new Uint8Array(n),
    standbyCost: new Float64Array(n),
  };
}

// Two searches share the same state grid. In the second, charging from
// surplus PV is forbidden, but the battery can still charge from the grid
// if the inverter can curtail that surplus. No simultaneous import/export.
function batterySearch(rows, cfg) {
  const standby = (cfg.standby_w ?? 0) / 1000;
  const reserve = cfg.capacity_kwh * cfg.reserve_pct / 100;
  const soc = rows[0].soc;
  const initial = Number.isFinite(soc) && soc >= 0 && soc <= 100
    ? cfg.capacity_kwh * soc / 100 : reserve;
  const eta = Math.sqrt(cfg.efficiency);
  const hours = rows.map((row) => ({
    row,
    up: Math.max(0, Math.min(cfg.charge_kw, cfg.grid_kw + row.solar - row.load)) * eta,
    down: row.ev > 0 ? 0 : Math.min(cfg.discharge_kw, Math.max(0, row.load - row.solar)) / eta,
  }));
  const levels = levelsFor(hours, cfg, initial, reserve, eta);
  const origin = levels.indexOf(initial);
  let prev = layer(levels.length), next = layer(levels.length);
  prev.cost[origin] = prev.gridOnly[origin] = 0;
  for (const { row, up, down } of hours) {
    next.cost.fill(Infinity);
    next.gridOnly.fill(Infinity);
    // Attribute standby only to idle hours on the chosen schedule. This
    // separate ownership cost never changes the dispatch or its score.
    const idleGrid = gridPower(row, cfg, 0);
    const idleCost = spend(row, idleGrid + standby) - spend(row, idleGrid);
    let first = 0;
    for (let i = 0; i < levels.length; i++) {
      if (!Number.isFinite(prev.cost[i])) continue;
      while (levels[first] < levels[i] - down - EPS) first++;
      for (let j = first; j < levels.length && levels[j] <= levels[i] + up + EPS; j++) {
        const change = levels[j] - levels[i];
        const power = change > 0 ? change / eta : change * eta;
        const grid = gridPower(row, cfg, power);
        const cost = spend(row, grid) + Math.max(0, -power) * cfg.wear_per_kwh;
        const total = prev.cost[i] + cost;
        const charge = prev.charge[i] + Math.max(0, power);
        if (total < next.cost[j] - EPS ||
            (Math.abs(total - next.cost[j]) <= EPS && charge < next.charge[j])) {
          next.cost[j] = total;
          next.charge[j] = charge;
          next.solar[j] = prev.solar[i] + Math.max(0, power - Math.max(0, grid));
          const idle = Math.abs(power) < EPS;
          next.idleHours[j] = prev.idleHours[i] + (idle ? 1 : 0);
          next.standbyCost[j] = prev.standbyCost[i] + (idle ? idleCost : 0);
        }
        let alternative = cost;
        if (power > 0 && grid + EPS < power) {
          if (!cfg.curtail || power > cfg.grid_kw + EPS) continue;
          // A negative purchase rate already favours maximum import. If
          // exporting is even better, removing surplus can switch that choice.
          const imported = row.buy < 0 ? Math.min(cfg.grid_kw, row.load + power) : power;
          alternative = imported * row.buy;
        }
        next.gridOnly[j] = Math.min(next.gridOnly[j], prev.gridOnly[i] + alternative);
      }
    }
    [prev, next] = [next, prev];
  }
  // Equal start and end charge means delivered energy is the AC input
  // multiplied by round-trip efficiency. Losses are already in the grid bill.
  return {
    optimized: prev.cost[origin],
    solarSavings: Math.max(0, prev.gridOnly[origin] - prev.cost[origin]),
    chargeKwh: prev.charge[origin], dischargeKwh: prev.charge[origin] * cfg.efficiency,
    solarKwh: prev.solar[origin],
    idleHours: prev.idleHours[origin], standbyCost: prev.standbyCost[origin],
  };
}

function scenario(rows, delayed, config) {
  let baseline = 0, shifted = 0, idle = 0, evKwh = 0, shiftedKwh = 0;
  for (const [i, row] of delayed.entries()) {
    baseline += fullSolar(rows[i], config);
    shifted += fullSolar(row, config);
    idle += spend(row, gridPower(row, config, 0));
    evKwh += row.ev;
    shiftedKwh += Math.max(0, row.ev - rows[i].ev);
  }
  const battery = batterySearch(delayed, config);
  const net = baseline - battery.optimized;
  const wear = battery.dischargeKwh * config.wear_per_kwh;
  return {
    ...battery, baseline, net, wear, gross: net + wear, evKwh, shiftedKwh,
    evSavings: baseline - shifted, curtailSavings: shifted - idle,
  };
}

/** One contiguous run within one Dutch day. Exclude hours that cannot be
 * compared against an idle battery. Keep EV timing fixed when delay is zero. */
export function simulateDay(rows, config, delayHours = 4) {
  if (!Array.isArray(rows) || !rows.length || rows.length > 25 ||
      !Number.isInteger(delayHours) || delayHours < 0 || !config) return null;
  const { capacity_kwh, efficiency, grid_kw, reserve_pct, charge_kw, discharge_kw, wear_per_kwh } = config;
  if (![capacity_kwh, efficiency, grid_kw].every((n) => Number.isFinite(n) && n > 0) ||
      ![reserve_pct, charge_kw, discharge_kw, wear_per_kwh, config.standby_w ?? 0]
        .every((n) => Number.isFinite(n) && n >= 0) ||
      reserve_pct > 100 || efficiency > 1 || typeof config.curtail !== "boolean") return null;
  for (const [i, r] of rows.entries()) {
    if (!r || ![r.start, r.buy, r.sell].every(Number.isFinite) ||
        ![r.solar, r.load, r.ev].every((n) => Number.isFinite(n) && n >= 0) ||
        r.start !== rows[0].start + i * HOUR || !feasible(r.load, r.solar, config)) return null;
  }
  // Sequential approximation: try the cheapest intact delayed sessions,
  // then optimize storage. Delays can block a valuable discharge or use up
  // import headroom, so always retain the original timing as an alternative.
  const original = scenario(rows, rows, config);
  if (!delayHours || !Number.isFinite(config.ev_max_kw) || config.ev_max_kw <= 0) return original;
  const delayed = delaySessions(rows, config, delayHours);
  if (!delayed.some((row, i) => row.ev !== rows[i].ev)) return original;
  const flexible = scenario(rows, delayed, config);
  return flexible.net > original.net + EPS ? flexible : original;
}
