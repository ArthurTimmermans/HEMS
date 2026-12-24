/** Pure electricity tariff replay. Prices internally in EUR/kWh, energy in kWh. */
const YEAR_HOURS = 365 * 24;
const finite = Number.isFinite;
const year = new Intl.DateTimeFormat("en", { timeZone: "Europe/Amsterdam", year: "numeric" });

export function decimal(value, label, min = 0, max = 1_000_000) {
  const raw = String(value ?? "").trim().replace(",", ".");
  if (!raw) throw new Error(`Enter a value for ${label}.`);
  const n = Number(raw);
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw) || !finite(n) || n < min || n > max) {
    throw new Error(`Enter ${label} between ${min} and ${max}.`);
  }
  return n;
}

export function planProfile(state) {
  const steps = state?.attributes?.steps;
  if (!state || ["unavailable", "unknown"].includes(state.state) || !Array.isArray(steps) || !steps.length) {
    throw new Error("No current plan. Try meter history or enter annual usage.");
  }
  let end;
  const rows = steps.map(({ start: iso, hours, grid_kw, buy, sell, spot }) => {
    const start = typeof iso === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(iso) ? Date.parse(iso) : NaN;
    if (![start, hours, grid_kw, buy, sell].every(finite) || hours <= 0 || hours > 1 ||
        (end !== undefined && Math.abs(start - end) > 1100)) {
      throw new Error("The current plan has a gap or an invalid interval.");
    }
    end = start + hours * 3600000;
    return {
      start, hours, buy, sell, spot: finite(spot) ? spot : null,
      importKwh: Math.max(grid_kw, 0) * hours,
      exportKwh: Math.max(-grid_kw, 0) * hours,
    };
  });
  return { start: rows[0].start, end: Math.round(end / 60000) * 60000, rows };
}

export function annualProfile(imports, exports) {
  return { annual: true, rows: [{
    hours: YEAR_HOURS,
    importKwh: decimal(imports, "annual import"),
    exportKwh: decimal(exports, "annual export"),
  }] };
}

export function totals(rows) {
  let imported = 0, exported = 0, hours = 0;
  for (const row of rows) {
    const { importKwh, exportKwh } = row;
    if (![row.hours, importKwh, exportKwh].every(finite) ||
        row.hours <= 0 || importKwh < 0 || exportKwh < 0) {
      throw new Error("Check the energy and duration of each interval.");
    }
    hours += row.hours;
    imported += importKwh;
    exported += exportKwh;
  }
  return { hours, imported, exported };
}

// Input values use cents/kWh and euros for recurring costs and discounts.
// Never treat a blank rate or a missing historical reading as a zero rate.
function tariff(offer, tax, annual) {
  const { type } = offer;
  const cents = (field, label, min = -1000) => decimal(offer[field], label, min, 1000) / 100;
  const fees = decimal(offer.monthly, "monthly fees") * 12 - decimal(offer.credit, "yearly credit");
  const values = { fees };
  if (!offer.name.trim()) throw new Error("Enter an offer name.");
  if (type === "fixed") {
    const buy = cents("buy", "import rate"), sell = cents("sell", "export rate");
    return { ...values, rates: () => [buy, sell] };
  }
  if (annual) throw new Error("Annual comparisons need average rates from your quote.");
  if (type === "hems" || type === "relative") {
    const buy = type === "hems" ? 0 : cents("buy", "import difference");
    const sell = type === "hems" ? 0 : cents("sell", "export difference");
    return {
      ...values, source: "hems",
      rates: (row) => [row.buy + buy, row.sell + sell],
    };
  }
  if (type !== "budget" && type !== "flex") throw new Error("Select a tariff type.");
  const netTax = decimal(tax, "energy tax", 0, 1000) / 100;
  const purchase = cents("purchase", "purchase fee", 0);
  const sale = type === "flex" ? cents("sale", "sale fee", 0) : 0;
  return {
    ...values, source: "spot",
    rates: ({ spot, start }) => {
      // As in HEMS, preview post-netting terms even for earlier samples.
      const gross = (spot + purchase + netTax) * 1.21;
      const payout = type === "flex" && +year.format(start) < 2030
        ? Math.max(spot, (spot + purchase) / 2) : spot;
      return [gross, payout - sale];
    },
  };
}

const hasRates = (row) => finite(row.buy) && finite(row.sell);
const hasSpot = (row) => finite(row.spot) && finite(row.start);

export function compare(profile, offers, tax) {
  const { rows, annual } = profile;
  if (!rows.length) throw new Error("No complete grid readings. Choose another period or enter annual usage.");
  const entries = offers.map((offer, index) => {
    try {
      const rate = tariff(offer, tax, annual);
      if (rate.source === "hems" && !rows.some(hasRates)) {
        throw new Error("No paired HEMS prices for this period.");
      }
      if (rate.source === "spot" && !rows.some(hasSpot)) {
        throw new Error("No net spot prices here. Try the plan or a different tariff.");
      }
      return { index, rate };
    } catch (error) {
      return { index, error: error.message };
    }
  });
  // Every ranked offer must cover exactly the same instants, including standing fees.
  const requires = (source) => entries.some((item) => item.rate?.source === source);
  const needRates = requires("hems"), needSpot = requires("spot");
  const common = rows.filter((row) => (!needRates || hasRates(row)) && (!needSpot || hasSpot(row)));
  if (!common.length) throw new Error("No shared hours with all required rates. Change the period or offer type.");
  const usage = totals(common);
  for (const item of entries) {
    if (!item.rate) continue;
    let purchases = 0, returns = 0;
    for (const row of common) {
      const [buy, sell] = item.rate.rates(row);
      purchases += row.importKwh * buy;
      returns += row.exportKwh * sell;
    }
    const fees = item.rate.fees * usage.hours / YEAR_HOURS;
    Object.assign(item, {
      purchases, returns, fees, total: purchases - returns + fees,
      averageBuy: usage.imported > 0 ? purchases / usage.imported : undefined,
      averageSell: usage.exported > 0 ? returns / usage.exported : undefined,
    });
  }
  const reference = entries[0]?.total;
  const ranked = entries.filter((entry) => finite(entry.total)).sort((a, b) => a.total - b.total);
  for (const entry of ranked) {
    if (finite(reference)) {
      entry.saving = reference - entry.total;
      if (entry.index && usage.imported > 0 && offers[entry.index].type === "fixed") {
        entry.breakEven = (reference + entry.returns - entry.fees) / usage.imported;
      }
    }
  }
  return { ...usage, entries, ranked, reference, included: common.length };
}
