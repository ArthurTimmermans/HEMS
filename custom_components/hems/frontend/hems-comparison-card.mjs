/** Local offer editor. Home Assistant access is limited to state and history reads. */
import { annualProfile, compare, planProfile, totals } from "./comparison.mjs";
import { readGridHistory } from "./comparison-history.mjs";

const money = new Intl.NumberFormat("en-NL", { style: "currency", currency: "EUR" });
const when = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Amsterdam", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});
const date = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Amsterdam", day: "numeric", month: "short", year: "numeric",
});
const euro = (n) => Number.isFinite(n) ? money.format(Math.abs(n) < .005 ? 0 : n) : "—";
const kwh = (n) => n.toLocaleString("en-GB", { maximumFractionDigits: 2 });
const esc = (s) => String(s).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const types = {
  hems: "HEMS rates",
  fixed: "Fixed price",
  relative: "HEMS rates + differences",
  budget: "Budget Thuis Dynamic",
  flex: "Vattenfall FlexPrijsStroom",
};
const times = { plan: "Plan", week: "7 days", month: "30 days", year: "Annual" };
const offer = (name, type = "fixed", values = {}) =>
  ({ name, type, buy: "", sell: "", purchase: "", sale: "", monthly: "0", credit: "0", ...values });
const field = (key, label, value, unit = "") => `<label>${label}
  <span class="input"><input aria-label="${label}" data-key="${key}" value="${esc(value)}"
    maxlength="${unit ? 14 : 42}" inputmode="${unit ? "decimal" : "text"}" autocomplete="off"
    placeholder="${unit ? "—" : "Provider name"}">${unit ? `<small>${unit}</small>` : ""}</span></label>`;

const css = `
:host {
  display:block; container-type:inline-size;
  --ink:#172e32; --sub:#536a6e; --paper:#fff; --edge:#dce6e4; --tint:#f3f7f6;
  --accent:#007664; --wash:#e3f4ee; --secondary:#6c77cb; --alert:#915009; --gap:clamp(16px,3cqw,38px);
}
:host([dark]) {
  color-scheme:dark; --ink:#ecf5f4; --sub:#aabfbd; --paper:#182528; --edge:#34484a;
  --tint:#223436; --accent:#68dabb; --wash:#203f3a; --secondary:#a5afff; --alert:#ffcd86;
}
* {box-sizing:border-box}
[hidden] {display:none!important}
ha-card {
  display:block; background:var(--paper); color:var(--ink); padding:var(--gap);
  border-radius:20px; border:1px solid var(--edge); box-shadow:0 4px 18px #0f393407;
  font:400 14px/1.45 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  font-variant-numeric:tabular-nums;
}
h2,h3,p {margin:0}
h2 {font-size:clamp(21px,2.4cqw,28px); letter-spacing:-.04em; font-weight:650; line-height:1.2}
h3 {font-size:18px; letter-spacing:-.025em; font-weight:640}
.row,.title,.switch,.input {display:flex; align-items:center}
.row {justify-content:space-between; gap:12px}
.title {gap:14px}
.mark {width:48px; height:48px; flex:none; display:grid; place-items:center; background:#006f5e; color:white; border-radius:15px}
.muted, small, .info, details, .line, .label {color:var(--sub)}
.muted, .line, details, .info {font-size:13px}
header .muted {margin-top:5px}
button,input,select {font:inherit; color:inherit}
button {border:0; background:none; cursor:pointer; padding:0; font-size:13px; font-weight:600; border-radius:9px; min-height:36px}
button:active {transform:scale(.98)}
button:disabled {opacity:.55; cursor:default; transform:none}
button:focus-visible,summary:focus-visible,select:focus-visible,.input:focus-within {outline:3px solid var(--secondary); outline-offset:2px}
.switch {background:var(--tint); padding:4px; border-radius:12px; gap:2px; flex:none}
.switch button {color:var(--sub); padding:0 15px}
.switch [aria-pressed=true] {background:var(--paper); box-shadow:0 1px 5px #0b393721; color:var(--ink)}
.positive,.link {color:var(--accent)}
.warning {color:var(--alert)}
.metrics {display:grid; grid-template-columns:repeat(4,1fr); margin:28px 0 0; gap:18px 0}
.stat {padding:0 10px 0 var(--gap); border-left:1px solid var(--edge)}
.stat:first-child {padding-left:0; border-left:0}
.label {font-size:13px; font-weight:500}
.stat strong {display:block; font-size:clamp(22px,3cqw,34px); font-weight:610; line-height:1.3; letter-spacing:-.045em; overflow-wrap:anywhere}
.stat small {font-size:.52em; font-weight:550; letter-spacing:0}
.message {margin-top:14px; font-size:13px}
.main {display:grid; grid-template-columns:minmax(0,1fr) clamp(315px,33%,385px); gap:var(--gap);
 border-top:1px solid var(--edge); margin-top:24px; padding-top:var(--gap); align-items:start}
section,aside,label,.input {min-width:0}
aside {padding:20px; border-radius:16px; background:var(--tint)}
label {display:block; font-size:13px; font-weight:550}
.input,select {width:100%; min-height:42px; margin-top:6px; background:var(--paper); border:1px solid var(--edge);
 border-radius:9px; padding:0 11px; font-size:15px; font-weight:500}
.input input {min-width:0; width:100%; background:transparent; border:0; padding:9px 0; outline:0}
.input small {white-space:nowrap; padding-left:6px}
.fields {display:grid; gap:14px; margin-top:14px}
.pair {display:grid; gap:12px; grid-template-columns:1fr 1fr}
.annual {display:flex; gap:16px; flex-wrap:wrap; align-items:end; margin-top:22px}
.annual label {width: min(220px,100%); flex:1 1 140px}
.add {background:var(--wash); color:var(--accent); padding:0 14px}
.list {display:grid; gap:7px; margin:14px 0 20px}
.choice {width:100%; text-align:left; border:1px solid var(--edge); padding:13px 15px; border-radius:12px}
.choice[aria-pressed=true] {border-color:var(--accent); background:color-mix(in srgb,var(--wash) 53%,transparent)}
.choice .name {font-size:15px; overflow-wrap:anywhere; min-width:0; font-weight:620}
.choice .net {font-size:18px; font-weight:630; letter-spacing:-.025em; white-space:nowrap}
.line {font-size:12px; font-weight:470; margin-top:2px}
.line span:last-child {text-align:right}
.track {position:relative; height:6px; border-radius:4px; background:var(--edge); margin-top:12px}
.track i {position:absolute; height:100%; border-radius:4px; background:var(--secondary)}
.track b {position:absolute; top:-2px; height:10px; width:1px; background:var(--sub)}
.choice.best i {background:var(--accent)}
.best .net {color:var(--accent)}
.tip {display:block; border-radius:10px; padding:12px 14px; background:var(--wash); color:var(--accent); font-size:13px; margin-top:14px}
table {border-collapse:collapse; width:100%; margin-top:10px; table-layout:fixed; font-size:13px}
th,td {padding:8px 0; border-bottom:1px solid var(--edge); text-align:right; overflow-wrap:anywhere}
th {font-weight:550; color:var(--sub)}
td small {display:block; font-size:11px}
th:first-child,td:first-child {text-align:left; width:40%}
tr:last-child td {font-weight:650; border:0}
details {margin-top:24px; border-top:1px solid var(--edge); padding-top:16px}
summary {cursor:pointer; font-weight:550; color:var(--ink)}
details p {margin-top:8px; max-width:110ch}
@media (hover:hover) and (pointer:fine) {
  .choice:hover {border-color:var(--accent)} .link:hover,.switch button:hover {color:var(--ink)}
  .add:hover {box-shadow:inset 0 0 0 1px var(--accent)}
}
@container(max-width:850px) {
  header {flex-direction:column; align-items:stretch!important} .switch button {flex:1}
  .main {grid-template-columns:1fr} .input input,select {font-size:16px}
}
@container(max-width:620px) {
  .metrics {grid-template-columns:repeat(2,1fr); margin-top:20px}
  .stat:nth-child(3) {padding-left:0; border-left:0}
  .mark {display:none} .switch button {padding:0 4px; min-height:40px}
  aside {padding:15px} .choice {padding:12px} .choice .net {font-size:16px}
  .choice .name {font-size:14px} .label {font-size:12px}
  .main {padding-top:16px; margin-top:16px}
  .pair {gap:9px} .input {padding:0 8px} .input small {font-size:11px}
  .line {font-size:11.5px} th,td {font-size:12px}
}
@container(max-width:360px) {
  .pair {grid-template-columns:1fr} .switch button {font-size:12px}
  .choice .row {gap:5px} .choice .net {font-size:14px} .stat strong {font-size:20px}
}
`;

const template = document.createElement("template");
template.innerHTML = `
<style>${css}</style>
<ha-card>
  <header class="row">
    <div class="title">
      <span class="mark"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M3 5h17l-3-3m3 17H3l3 3M5 10v4m5-5v5m5-3v3m5-5v5"/></svg></span>
      <div><h2>Compare electricity offers</h2><p class="muted" id="source"></p></div>
    </div>
    <div class="switch" role="group" aria-label="Usage period">
      ${Object.entries(times).map(([key, text]) => `<button data-period="${key}">${text}</button>`).join("")}
    </div>
  </header>
  <div class="annual" hidden></div>
  <div class="metrics"></div>
  <p class="message" role="status"></p>
  <p class="info" id="history-note" hidden>Recorded prices carry forward until a change or an unavailable reading.
    A silent recording gap can look like an unchanged price.</p>
  <div class="main">
    <section>
      <div class="row"><h3>Estimated cost</h3><button class="add" data-action="add">+ Add offer</button></div>
      <div class="list" aria-label="Electricity offers"></div>
      <div class="breakdown"></div>
    </section>
    <aside><div class="row"><h3 tabindex="-1">Offer details</h3><button class="link" data-action="remove">Remove</button></div>
      <div class="fields"></div>
    </aside>
  </div>
  <details><summary>How estimates work</summary>
    <p>Every offer uses the same grid imports and exports. The plan includes the proposed battery and EV schedule.
    Changing an offer here never changes the schedule or controls equipment. Costs exclude battery wear and the
    value of any change in stored energy.</p>
    <p>Use all-in import rates and net export payments in cents per kWh. A negative export rate costs you money.
    Include recurring supplier and feed-in costs under monthly fees. Fees and yearly credits are spread over
    8,760 hours. Zero means excluded. Common grid charges and tax credits are omitted.</p>
    <p>Budget and Vattenfall estimates use net hourly spot prices plus purchase fee and energy tax, with 21% VAT.
    Budget pays spot. Through 2029, Flex uses the higher of spot and half the sum of spot and the net purchase fee,
    then deducts the sale fee. From 2030 the minimum drops away. These previews assume post-netting terms.
    They exclude monthly settlement floors and extra bonuses. Recorded HEMS prices retain their own adjustments.</p>
    <p>Meter history uses complete Amsterdam days. Missing readings reduce coverage for every ranked offer.
    Each average price is weighted by the kWh imported or exported in each interval. A positive export price
    reduces your total. Amounts are rounded for display after calculating totals.
    Annual mode uses the totals and rates you enter. For a dynamic contract use separate consumption-weighted
    and export-weighted averages from the same year.</p>
    <p>Edits stay in this card until it is closed or reloaded. No contract or Home Assistant settings are saved.</p>
  </details>
</ha-card>`;

const MAX_OFFERS = 6;
const stat = (title, value) => `<div class="stat"><span class="label">${title}</span>
  <strong>${value}</strong></div>`;
const energy = (value) => Number.isFinite(value) ? `${kwh(value)} <small>kWh</small>` : "—";

function choices(offers, selected, report) {
  const valid = report?.ranked ?? [];
  const all = report?.entries ?? offers.map((_, index) => ({ index }));
  const sorted = [...valid, ...all.filter((item) => !Number.isFinite(item.total))];
  const min = Math.min(0, valid[0]?.total ?? 0), max = Math.max(0, valid.at(-1)?.total ?? 0);
  const scale = 100 / (max - min || 1);
  return sorted.map(({ index, total, saving, error }) => {
    const item = offers[index];
    const best = valid.length > 1 && total === valid[0].total;
    const label = index ? types[item.type] : "Reference";
    let delta = best ? "Lowest cost" : "";
    if (index && Number.isFinite(saving)) {
      delta = Math.abs(saving) < .005 ? "Same cost" :
        `${euro(Math.abs(saving))} ${saving > 0 ? "less" : "more"}`;
    }
    const bar = Number.isFinite(total) ? `<div class="track" aria-hidden="true">
      <i style="left:${(Math.min(total, 0) - min) * scale}%;width:${Math.abs(total) * scale}%"></i>
      ${min < 0 && max > 0 ? `<b style="left:${-min * scale}%"></b>` : ""}
    </div>` : "";
    return `<button data-index="${index}" class="choice ${best ? "best" : ""}" aria-pressed="${index === selected}">
      <div class="row"><span class="name">${esc(item.name.trim() || "Unnamed offer")}</span>
        <span class="net">${euro(total)}</span></div>
      <div class="row line"><span>${label}</span>
        <span class="${error || saving < -.005 ? "warning" : "positive"}">${error ? "Incomplete" : delta}</span></div>
      ${bar}</button>`;
  }).join("");
}

function breakdown(offers, selected, report) {
  if (!report) return "";
  const current = report.entries[selected];
  if (current.error) return `<p class="info warning">${esc(current.error)}</p>`;
  const columns = selected && Number.isFinite(report.reference)
    ? [report.entries[0], current] : [current];
  const row = (label, value, average) => `<tr><td>${label}</td>${columns.map((item) => {
    const price = item[average];
    const detail = Number.isFinite(price)
      ? `<small>avg ${(price * 100).toFixed(2)} ct/kWh</small>` : "";
    return `<td>${euro(value(item))}${detail}</td>`;
  }).join("")}</tr>`;
  const tip = Number.isFinite(current.breakEven) ? `<div class="tip">
    ${esc(offers[selected].name)} matches the reference at <b>${(current.breakEven * 100).toFixed(2)} ct/kWh</b>
    for imports. A lower rate saves money if the other terms stay the same.</div>` : "";
  return `<table aria-label="Cost breakdown"><thead><tr><th>Breakdown</th>
    ${columns.map(({index}) => `<th>${esc(offers[index].name)}</th>`).join("")}</tr></thead><tbody>
    ${row("Grid import", (item) => item.purchases, "averageBuy")}
    ${row("Grid export", (item) => -item.returns, "averageSell")}
    ${row("Fees − credits", (item) => item.fees)}
    ${row("Total", (item) => item.total)}
    </tbody></table>${tip}`;
}

function editor(item, tax, annual) {
  const { type } = item;
  const rate = (key, label) => field(key, label, item[key], "ct/kWh");
  let fields = field("name", "Offer name", item.name);
  if (!annual && type !== "hems") {
    fields += `<label>Tariff<select aria-label="Tariff" data-key="type">
      ${Object.entries(types).filter(([id]) => id !== "hems").map(([id, title]) =>
        `<option value="${id}" ${id === type ? "selected" : ""}>${title}</option>`).join("")}
    </select></label>`;
  }
  if (type === "hems") {
    fields += `<p class="info">Uses HEMS import and export prices. Enter any additional fees or credits for your current contract.</p>`;
  } else if (type === "fixed" || type === "relative") {
    const relative = type === "relative";
    fields += `<div class="pair">${rate("buy", relative ? "Import change" : "Import rate")}
      ${rate("sell", relative ? "Export change" : "Export rate")}</div>
      <p class="info">${relative
        ? "Add or subtract cents from each HEMS price. A positive export change increases your payment."
        : "Enter all-in import costs and net export payments. Use 0 for no export payment."}</p>`;
  } else {
    fields += `${rate("purchase", "Purchase fee excl. VAT")}
      ${type === "flex" ? rate("sale", "Sale fee incl. VAT") : ""}
      ${field("tax", "Shared energy tax excl. VAT", tax, "ct/kWh")}
      <p class="info">Check your contract for personal fees. Tax applies to all Budget and Vattenfall estimates. HEMS rates stay unchanged.</p>`;
  }
  return fields + `<div class="pair">${field("monthly", "Monthly fees", item.monthly, "€")}
    ${field("credit", "Yearly credit", item.credit, "€")}</div>
    <p class="info">Include fixed supply and feed-in costs. Zero excludes them. Edits are temporary.</p>`;
}


class HemsComparisonCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
    this.request = 0;
    this.shadowRoot.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (button && !button.disabled) this.clickButton(button.dataset);
    });
    this.shadowRoot.addEventListener("input", ({ target }) => {
      const { key } = target.dataset;
      if (!key || key === "type") return;
      if (key === "imports" || key === "exports") {
        this[key] = target.value;
        this.annualSource = "";
        this.historyError = "";
      } else if (key === "tax") {
        this.tax = target.value;
      } else {
        this.offers[this.selected][key] = target.value;
      }
      this.render();
    });
    this.shadowRoot.addEventListener("change", ({ target }) => {
      if (target.dataset.key !== "type") return;
      const item = this.offers[this.selected];
      // Never reuse an absolute price as an adjustment to hourly prices.
      if (target.value === "relative" || item.type === "relative") item.buy = item.sell = "";
      item.type = target.value;
      this.edit();
      this.get("select").focus();
    });
  }

  get(selector) {
    return this.shadowRoot.querySelector(selector);
  }

  setConfig(config) {
    this.config = config;
    this.tax = Number.isFinite(config.tax_net) ? String(+(config.tax_net * 100).toFixed(6)) : "";
    this.hourly = [offer("HEMS rates", "hems"), offer("New offer")];
    this.annual = [offer("Current contract"), offer("New offer")];
    this.imports = this.exports = this.annualSource = "";
    if (config.demo) {
      this.hourly = [
        offer("Budget Thuis", "hems", { monthly: "6" }),
        offer("Vattenfall Flex", "flex", { purchase: "1.8", sale: "0.5", monthly: "7" }),
        offer("Fixed offer", "fixed", { buy: "26", sell: "7", monthly: "8", credit: "120" }),
      ];
      this.imports = "3400";
      this.exports = "1400";
      Object.assign(this.annual[0], { buy: "27", sell: "6", monthly: "6" });
      Object.assign(this.annual[1], { buy: "25.5", sell: "5", monthly: "9", credit: "70" });
    }
    this.period = null;
    this.switchTo("plan");
  }

  set hass(hass) {
    this._hass = hass;
    this.toggleAttribute("dark", !!hass.themes?.darkMode);
    if (this.period === "plan" && this.state !== hass.states[this.config.plan]) this.render();
  }

  get offers() {
    return this.period === "year" ? this.annual : this.hourly;
  }

  switchTo(period) {
    this.request++;
    this.loading = false;
    this.historyError = "";
    this.history = null;
    const annual = period === "year";
    if (!this.period || annual !== (this.period === "year")) {
      this.selected = annual ? 0 : this.hourly.length - 1;
    }
    this.period = period;
    for (const button of this.shadowRoot.querySelectorAll("[data-period]")) {
      button.setAttribute("aria-pressed", String(period === button.dataset.period));
    }
    this.get(".annual").hidden = !annual;
    if (annual) {
      this.get(".annual").innerHTML = `${field("imports", "Yearly grid import", this.imports, "kWh")}
        ${field("exports", "Yearly grid export", this.exports, "kWh")}
        <button class="add" data-action="load">Load 365 days</button>`;
    }
    if (period === "week" || period === "month") this.loadHistory(period === "week" ? 7 : 30);
    this.edit();
  }

  async loadHistory(days) {
    const id = ++this.request;
    this.loading = true;
    this.historyError = "";
    this.render();
    try {
      const profile = await (this.config.demo
        ? this._hass.demoHistory(days)
        : readGridHistory(this._hass, this.config, days));
      if (id !== this.request) return;
      if (days === 365) {
        if (profile.rows.length !== profile.expectedHours) {
          throw new Error(`Only ${profile.rows.length} of ${profile.expectedHours} hours available. Annual figures unchanged.`);
        }
        const { imported, exported } = totals(profile.rows);
        this.imports = imported.toFixed(3);
        this.exports = exported.toFixed(3);
        this.get("[data-key=imports]").value = this.imports;
        this.get("[data-key=exports]").value = this.exports;
        this.annualSource = `365 metered days · ${date.format(profile.start)} – ${date.format(profile.end - 1)}`;
      } else {
        this.history = profile;
      }
    } catch (error) {
      if (id === this.request) {
        this.historyError = error?.message || "Grid history unavailable. Check Recorder or use Annual.";
      }
    } finally {
      if (id === this.request) {
        this.loading = false;
        this.render();
      }
    }
  }

  clickButton({ period, action, index }) {
    if (period) return this.switchTo(period);
    if (action === "load") return this.loadHistory(365);
    if (action === "add" && this.offers.length < MAX_OFFERS) {
      this.selected = this.offers.push(offer(`Offer ${this.offers.length + 1}`)) - 1;
    } else if (action === "remove" && this.selected > 0) {
      this.offers.splice(this.selected, 1);
      this.selected--;
    } else if (index !== undefined) {
      this.selected = Number(index);
    } else {
      return;
    }
    this.edit();
    const editor = this.get("aside");
    if (this.getBoundingClientRect().width <= 850) {
      editor.scrollIntoView({ block: "nearest" });
    }
    this.get("aside h3").focus({ preventScroll: true });
  }

  edit() {
    this.get("[data-action=remove]").hidden = !this.selected;
    this.get("[data-action=add]").disabled = this.offers.length >= MAX_OFFERS;
    this.get(".fields").innerHTML = editor(this.offers[this.selected], this.tax, this.period === "year");
    this.render();
  }


  render() {
    const annual = this.period === "year";
    let profile, report, warning = this.historyError;
    let source = annual ? this.annualSource || "Annual usage · entered totals" :
      this.period === "plan" ? "HEMS forecast" : "Metered usage";
    if (annual) {
      for (const element of this.get(".annual").querySelectorAll("input,button")) {
        element.disabled = this.loading;
      }
    }
    try {
      if (annual) {
        profile = annualProfile(this.imports, this.exports);
      } else if (this.period === "plan") {
        this.state = this._hass?.states[this.config.plan];
        profile = planProfile(this.state);
        if (!this.config.demo && Date.now() >= profile.end) {
          throw new Error("The plan has expired. Try meter history or Annual.");
        }
      } else {
        profile = this.history;
      }
      if (profile) {
        if (!annual) source += ` · ${when.format(profile.start)} – ${when.format(profile.end)}`;
        report = compare(profile, this.offers, this.tax);
        if (profile.expectedHours) {
          const coverage = `${report.included} of ${profile.expectedHours} hours`;
          if (report.included < profile.expectedHours) {
            warning = `Partial estimate · ${coverage} have all required readings. Totals cover only those hours.`;
          } else {
            source += ` · ${coverage}`;
          }
        }
      }
    } catch (error) {
      warning ||= error.message;
    }
    const demo = this.config.demo ? "Demo · Synthetic usage and rates · " : "";
    this.get("#source").textContent = demo + source;
    this.get("#history-note").hidden = !this.history ||
      !report?.ranked.some((entry) => entry.rate.source);
    const message = this.get(".message");
    const count = report?.ranked.length ?? 0;
    message.classList.toggle("warning", !!warning && !this.loading);
    message.textContent = this.loading ? "Reading grid history…" : warning ||
      (count < 2 ? "Enter the offer details to compare costs. Select the reference to include its fees." :
       "Select an offer to edit it. Costs include the fees and credits entered for each offer.");
    const cheapest = count > 1 ? report.ranked[0] : null;
    this.get(".metrics").innerHTML =
      stat("Grid import", energy(report?.imported)) +
      stat("Grid export", energy(report?.exported)) +
      stat("Lowest cost", euro(cheapest?.total)) +
      stat("Potential saving", euro(cheapest?.saving));
    this.get(".list").innerHTML = choices(this.offers, this.selected, report);
    this.get(".breakdown").innerHTML = breakdown(this.offers, this.selected, report);
  }
}

if (!customElements.get("hems-comparison-card")) {
  customElements.define("hems-comparison-card", HemsComparisonCard);
}
