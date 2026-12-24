/** Savings are calculated on this device. No service calls or persisted settings. */
import { readSavingsHistory } from "./savings-history.mjs";
import { replay, periods, returns } from "./savings.mjs";

const euro = new Intl.NumberFormat("en-NL", { style: "currency", currency: "EUR" });
const number = (n, digits = 2) => n.toLocaleString("en-GB", { maximumFractionDigits: digits });
const money = (n) => !Number.isFinite(n) ? "—"
  : Math.abs(n) < 0.000005 ? euro.format(0)
  : Math.abs(n) < .01 ? number(n * 100, 3) + " ct" : euro.format(n);
const date = (time, options = { day: "numeric", month: "short", year: "numeric" }) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Amsterdam", ...options }).format(time);
const numeric = (input) => /^\d+(?:[.,]\d+)?$/.test(input.trim()) ? Number(input.trim().replace(",", ".")) : NaN;
const esc = (s) => String(s).replace(/[&<>"']/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const line = (label, amount, hint = "") => `<div class="line"><div>${label}${hint ? `<small>${hint}</small>` : ""}</div><b>${amount}</b></div>`;
const icon = (path) => `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor"
 stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;

const css = `
:host {
  display:block; container-type:inline-size;
  --ink:#172e32; --sub:#536a6e; --paper:#fff; --edge:#dce6e4; --tint:#f3f7f6;
  --accent:#007664; --wash:#e3f4ee; --secondary:#7174c8; --alert:#915009; --gap:clamp(16px,3cqw,38px);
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
.row,.title,.switch,.controls,.legend {display:flex; align-items:center}
.row {justify-content:space-between; gap:12px}
.title {gap:14px}
.mark {width:48px; height:48px; flex:none; display:grid; place-items:center; background:#006f5e; color:white; border-radius:15px}
p,small,details,.legend,.stat {color:var(--sub); font-size:13px}
small {display:block; font-size:12px; margin-top:3px}
header p,.intro {margin-top:5px}
button,input,select {font:inherit; color:inherit}
button,summary {cursor:pointer; font-weight:590; color:var(--ink)}
button {border:0; background:none; padding:0; font-size:13px; border-radius:9px; min-height:36px}
button:focus-visible,summary:focus-visible,input:focus-visible,select:focus-visible {outline:3px solid var(--secondary); outline-offset:2px}
.switch {background:var(--tint); padding:4px; border-radius:12px; gap:2px; flex:none}
.switch button {color:var(--sub); padding:0 15px}
.switch [aria-pressed=true] {background:var(--paper); box-shadow:0 1px 5px #0b393721; color:var(--ink)}
.secondary {color:var(--accent); background:var(--wash); padding:0 12px}
#reload {display:grid; place-items:center; width:38px; color:var(--sub)}
#reload svg {width:18px}
#reload:hover,.bar:hover {background:var(--tint)}
#notice {margin-top:18px}
#notice:not(:empty) {padding:12px 14px; border-radius:10px; background:var(--tint)}
#notice.warning {color:var(--alert)}
.metrics,.grid,.inputs {display:grid}
.metrics {grid-template-columns:repeat(4,minmax(0,1fr)); margin-top:26px; row-gap:18px}
.stat {padding:0 10px 0 var(--gap); border-left:1px solid var(--edge); font-weight:520}
.stat:first-child {padding-left:0; border-left:0}
.stat strong {display:block; font-size:clamp(22px,3cqw,34px); font-weight:630; line-height:1.3; letter-spacing:-.045em; overflow-wrap:anywhere; color:var(--ink)}
.stat:first-child strong,.line.total {color:var(--accent)}
.stat small {font-weight:430}
.grid {grid-template-columns:minmax(0,1.55fr) minmax(310px,1fr); gap:var(--gap); padding-top:24px; margin-top:24px; border-top:1px solid var(--edge)}
.grid + .grid {grid-template-columns:repeat(2,minmax(0,1fr))}
section,aside,label {min-width:0}
aside {padding:20px; border-radius:16px; background:var(--tint)}
.line {display:flex; justify-content:space-between; align-items:baseline; gap:12px; padding:10px 0; border-bottom:1px solid var(--edge)}
.line b {text-align:right; font-weight:610; overflow-wrap:anywhere}
.line:last-child {border:0; padding-bottom:0}
.line.total {font-weight:600; font-size:16px}
.line small {font-weight:430}
.legend {gap:15px; flex-wrap:wrap; margin-top:10px}
.legend span:before {content:""; display:inline-block; background:var(--accent); width:10px; height:10px; border-radius:3px; margin-right:6px}
.legend span+span:before,.bar i+i {background:var(--secondary)}
.chart {margin-top:26px; display:flex; gap:8px; align-items:start}
.scale,.bars {height:155px; position:relative}
.scale {min-width:42px}
.scale span,.bar span {font-size:11px; position:absolute; color:var(--sub); white-space:nowrap; pointer-events:none}
.scale span {transform:translateY(-50%); right:0}
.bars {display:flex; flex:1; min-width:0; isolation:isolate}
.rule {position:absolute; left:0; right:0; border-top:1px dashed var(--edge); z-index:-1}
.zero {border-top:1px solid var(--sub)}
.bar {height:100%; flex:1; position:relative; border-radius:5px; min-width:0}
.bar i {border-radius:3px 3px 0 0; width:min(35%,19px); right:52%; position:absolute; background:var(--accent); pointer-events:none}
.bar i+i {left:52%}
.bar i.minus {border-radius:0 0 3px 3px}
.bar span {top:calc(100% + 6px); left:50%; transform:translateX(-50%); font-weight:500}
.bar[aria-pressed=true] {background:color-mix(in srgb,var(--accent) 10%,transparent)}
.bar[aria-pressed=true] span {color:var(--accent); font-weight:700}
.bar.empty:before {content:"×"; color:var(--sub)}
#detail {margin-top:34px; min-height:45px; font-size:13px}
#detail b {font-weight:630}
#detail span {display:block; color:var(--sub); margin-top:4px}
.inputs {grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; margin:15px 0}
label {display:block; font-size:13px; font-weight:560}
input,select {background:var(--paper); width:100%; margin-top:5px; height:40px; padding:0 10px; border:1px solid var(--edge); border-radius:9px; font-size:15px}
#roi {margin:12px 0 0}
#roi table {width:100%; text-align:right; table-layout:fixed; border-collapse:collapse; font-size:13px}
#roi th,#roi td {font-weight:500; overflow-wrap:anywhere; padding:5px 0}
#roi th:first-child {text-align:left}
#roi thead {color:var(--sub); border-bottom:1px solid var(--edge)}
#roi small {margin-top:8px}
details {margin-top:18px; border-top:1px solid var(--edge); padding-top:16px}
summary {font-size:14px}
details p {margin-top:10px}
#assumptions {padding-top:12px; margin-top:12px; border:0}
#assumptions .inputs {grid-template-columns:1fr 1fr}
#assumptions button {margin-right:8px}
#invalid {color:var(--alert)}
@container(max-width:850px) {
  header {flex-direction:column; align-items:stretch!important} .switch {flex:1} .switch button {flex:1}
  .grid,.grid + .grid {grid-template-columns:1fr} input,select {font-size:16px}
}
@container(max-width:620px) {
  .metrics {grid-template-columns:repeat(2,minmax(0,1fr)); margin-top:20px}
  .stat:nth-child(3) {padding-left:0; border-left:0}
  .mark {display:none} .switch button {padding:0 4px; min-height:40px}
  aside {padding:15px} .stat {font-size:12px} .stat small {font-size:11px}
  .grid {margin-top:18px; padding-top:18px}
  .legend {font-size:12px}
  .bar span,.scale span {font-size:10px}
}
@container(max-width:375px) {
  .inputs,#assumptions .inputs {grid-template-columns:1fr}
  .bar span {font-size:9px}
  .scale {min-width:34px}
  .stat strong {font-size:20px}
}
`;

const template = document.createElement("template");
template.innerHTML = `
<style>${css}</style>
<ha-card>
  <header class="row">
    <div class="title">
      <span class="mark">${icon("M3 20h18M5 16v-3m5 3V9m5 7v-5m5 5V5M4 8l6-5 5 3 6-4")}</span>
      <div><h2>Energy savings</h2><p id="range"></p></div>
    </div>
    <div class="controls">
      <div class="switch" role="group" aria-label="Completed days">
        ${[7, 30, 365].map((n) => `<button data-days="${n}">${n} days</button>`).join("")}
      </div>
      <button id="reload" title="Refresh history" aria-label="Refresh history">${icon("M20 5v6h-6M4 19v-6h6M5 9a8 8 0 0 1 14-2l1 4M4 13l1 4a8 8 0 0 0 14-2")}</button>
    </div>
  </header>
  <p role="status" id="notice"></p>
  <div id="results" hidden>
    <div class="metrics"></div>
    <div class="grid">
      <section>
        <h3 id="chart-name"></h3>
        <div class="legend"><span>Simulated net</span><span>Realised estimate</span></div>
        <div class="chart">
          <div class="scale" aria-hidden="true"></div>
          <div class="bars" aria-label="Inspect a period" role="group"></div>
        </div>
        <div id="detail" aria-live="polite"></div>
      </section>
      <aside><h3>Cost breakdown</h3><div id="breakdown"></div></aside>
    </div>
    <div class="grid">
      <section>
        <h3>What drives the savings?</h3>
        <p class="intro">The baseline keeps the battery idle and uses recorded EV charging times.</p>
        <div id="sources"></div>
        <details id="assumptions">
          <summary>Simulation settings</summary>
          <div class="inputs">
            <label>Round-trip efficiency
              <select id="rte">
                <option value="configured"></option>
                <option value="0.825">82.5% · Marstek</option>
                <option value="0.83">83% · Marstek</option>
                <option value="0.77">77% · Low power</option>
                <option value="custom">Custom</option>
              </select>
            </label>
            <label id="flex">Extra time plugged in
              <select id="delay">
                <option value="0">Keep charging times</option>
                <option value="2">Up to 2 hours</option>
                <option value="4" selected>Up to 4 hours</option>
                <option value="8">Up to 8 hours</option>
              </select>
            </label>
            <label id="custom" hidden>Custom efficiency (%)
              <input id="efficiency" inputmode="decimal" maxlength="7" autocomplete="off">
            </label>
          </div>
          <p>Each scenario uses one round-trip efficiency across all loads. The 77% option models a low-power cycle at 200 W. These choices only affect this replay.</p>
          <p id="invalid" role="alert"></p>
          <button class="secondary" id="apply">Run simulation</button>
          <button id="reset">Reset</button>
        </details>
      </section>
      <aside>
        <h3>Battery return</h3>
        <div class="inputs">
          <label>Installed cost (€)<input id="cost" autocomplete="off" placeholder="Enter cost" inputmode="decimal" maxlength="12"></label>
          <label>Extra standby (W)<input id="standby" autocomplete="off" inputmode="decimal" maxlength="6" value="0"></label>
        </div>
        <p>Leave standby at zero if already included in your readings or efficiency. Edits last until reload.</p>
        <div id="roi" aria-live="polite"></div>
      </aside>
    </div>
  </div>
  <details id="method">
    <summary>Data coverage and calculations</summary>
    <div id="coverage"></div>
    <p>HEMS replays recorded home use, solar production and prices in hourly steps with hindsight. Each Amsterdam day starts a new simulation. Missing hours split the day into separate runs. Each run ends at its starting charge. The reserve is used if the opening level is missing.</p>
    <p>EV savings come from delaying a recorded charging session with the same power and duration. It must fit before the next charge, a gap or midnight. Extra connection time is an assumption. HEMS then models battery use and keeps the original EV timing if it works out cheaper.</p>
    <p>Solar storage savings compare the same EV schedule with and without storing surplus solar. This amount is part of battery savings. Gross savings include conversion losses. Net savings also deduct wear.</p>
    <p>Realised savings estimate the effect of measured battery flows at recorded rates. HEMS removes those flows from hourly net grid energy, or reconstructs grid use from household and solar power when meters are missing. It deducts wear and values changes in stored energy at the run’s average non-negative import rate, using your configured efficiency. Changing the replay efficiency leaves the observed reference unchanged.</p>
    <p>Missed savings compare simulated and realised estimates only for runs with both battery readings throughout. Negative differences mean recorded operation did better. The chart pairs bars only for equal coverage. Gaps are excluded from all totals.</p>
    <p>Battery ROI excludes EV timing and solar curtailment. Optional standby adds an idle load at the hourly marginal price only for return calculations. Simple payback assumes complete days repeat, without financing or future changes in performance. Short periods can be seasonal.</p>
    <p>These read-only calculations cannot operate devices or change your HEMS settings.</p>
  </details>
</ha-card>`;

const stat = (title, value, caption) =>
  `<div class="stat">${title}<strong>${money(value)}</strong><small>${caption}</small></div>`;

function drawChart(root, report, days) {
  const monthly = days === 365;
  const points = periods(report.days, monthly);
  const title = (p) => monthly ? date(p.start, { month: "long", year: "numeric" }) : date(p.start);
  const values = points.flatMap((p) => p.matched === p.hours ? [p.net, p.realized] : [p.net]);
  const max = Math.max(.01, ...values);
  const min = Math.min(0, ...values);
  const y = (v) => 100 * (max - v) / (max - min);
  const axis = min < 0 ? [max, 0, min] : [max, max / 2, 0];
  const bars = root.querySelector(".bars");
  const scale = root.querySelector(".scale");
  const setAxis = (width) => {
    const ticks = axis.filter((v) => !v || Math.abs(y(v) - y(0)) >= 11);
    scale.innerHTML = ticks.map((v) => `<span style="top:${y(v)}%">${money(v)}</span>`).join("");
    const skip = Math.max(1, Math.ceil(32 * points.length / Math.max(width, 1)));
    for (const [i, label] of bars.querySelectorAll("span").entries()) label.hidden = i % skip !== 0;
  };
  const rect = (v) => `<i class="${v < 0 ? "minus" : ""}" style="top:${y(Math.max(0, v))}%;height:${Math.abs(y(v) - y(0))}%"></i>`;
  root.querySelector("#chart-name").textContent = monthly ? "Savings by month" : "Savings by day";
  const summary = (p) => !p.hours ? "No usable hours" :
    `${money(p.net)} simulated · ${p.matched ? money(p.realized) + " realised over " + p.matched + " h" : "No battery readings"}`;
  bars.innerHTML = axis.map((v) =>
    `<div class="rule ${v ? "" : "zero"}" style="top:${y(v)}%"></div>`).join("") +
    points.map((p, i) => {
      const label = date(p.start, monthly ? { month: "short" } : days === 7 ? { weekday: "short" } : { day: "numeric" });
      return `<button class="bar${p.hours ? "" : " empty"}" data-index="${i}" aria-label="${title(p)} · ${summary(p)}">
        ${p.hours ? rect(p.net) : ""}${p.matched && p.matched === p.hours ? rect(p.realized) : ""}<span>${label}</span></button>`;
    }).join("");
  const inspect = (index) => {
    const p = points[index];
    for (const b of bars.querySelectorAll("button")) {
      const current = Number(b.dataset.index) === index;
      b.setAttribute("aria-pressed", current);
      b.tabIndex = current ? 0 : -1;
    }
    root.querySelector("#detail").innerHTML =
      `<b>${title(p)}</b> · ${p.hours} of ${p.expected} hours<span>${summary(p)}</span>`;
  };
  bars.onkeydown = (event) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!move) return;
    event.preventDefault();
    const next = Math.max(0, Math.min(points.length - 1, Number(event.target.dataset.index) + move));
    inspect(next);
    bars.querySelector(`[data-index="${next}"]`).focus();
  };
  bars.onclick = (event) => {
    const index = event.target.closest("button")?.dataset.index;
    if (index !== undefined) inspect(Number(index));
  };
  inspect(points.findLastIndex((p) => p.hours > 0));
  const observer = new ResizeObserver(([entry]) => setAxis(entry.contentRect.width));
  observer.observe(bars);
  return observer;
}

class HemsSavingsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
    this.revision = 0;
    this.days = 7;
    for (const b of this.shadowRoot.querySelectorAll("[data-days]")) {
      b.onclick = () => {
        if (this.days !== Number(b.dataset.days)) {
          this.days = Number(b.dataset.days);
          this.run(true);
        }
      };
    }
    this.get("#reload").onclick = () => this.run(true);
    this.get("#cost").oninput = () => this.renderROI();
    this.get("#standby").oninput = () => {
      clearTimeout(this.idleTimer);
      this.idleTimer = setTimeout(() => this.run(false), 350);
    };
    this.get("#rte").onchange = () => {
      this.get("#custom").hidden = this.get("#rte").value !== "custom";
    };
    this.get("#apply").onclick = () => {
      const choice = this.get("#rte").value;
      const efficiency = choice === "configured" ? this.config.efficiency
        : choice === "custom" ? numeric(this.get("#efficiency").value) / 100 : Number(choice);
      this.get("#invalid").textContent = "";
      if (!(efficiency > 0 && efficiency <= 1)) {
        this.get("#invalid").textContent = "Enter an efficiency above 0 and up to 100%.";
        return;
      }
      this.efficiency = efficiency;
      this.delay = Number(this.get("#delay").value);
      this.run(false);
    };
    this.get("#reset").onclick = () => {
      this.defaults();
      this.run(false);
    };
  }

  get(selector) {
    return this.shadowRoot.querySelector(selector);
  }

  defaults() {
    this.efficiency = this.config.efficiency;
    this.delay = this.config.ev_power && this.config.ev_max_kw ? 4 : 0;
    this.get("#flex").hidden = !this.delay;
    this.get("#delay").value = String(this.delay);
    this.get("#rte").value = "configured";
    this.get("#rte").options[0].textContent = `${number(this.efficiency * 100)}% · HEMS`;
    this.get("#efficiency").value = String(+(100 * this.efficiency).toFixed(4));
    this.get("#custom").hidden = true;
    this.get("#invalid").textContent = "";
  }

  setConfig(config) {
    this.config = config;
    this.defaults();
    this.get("#cost").value = config.demo ? "1200" : "";
    this.get("#standby").value = "0";
    this.started = false;
    this.start();
  }

  connectedCallback() { this.start(); }

  disconnectedCallback() {
    clearTimeout(this.idleTimer);
    this.revision++;
    this.observer?.disconnect();
    this.started = false;
  }

  set hass(hass) {
    this.ha = hass;
    this.toggleAttribute("dark", !!hass.themes?.darkMode);
    this.start();
  }

  start() {
    if (!this.isConnected || !this.ha || !this.config || this.started) return;
    this.started = true;
    this.run(true);
  }

  async run(refresh) {
    clearTimeout(this.idleTimer);
    const id = ++this.revision;
    const active = () => this.isConnected && this.revision === id;
    const notice = this.get("#notice");
    const results = this.get("#results");
    this.observer?.disconnect();
    if (refresh) {
      this.profile = null;
      this.report = null;
      results.hidden = true;
      this.get("#coverage").replaceChildren();
      this.get("#range").textContent = "Completed days · Europe/Amsterdam";
    }
    for (const b of this.shadowRoot.querySelectorAll("[data-days]")) {
      b.setAttribute("aria-pressed", Number(b.dataset.days) === this.days);
    }
    notice.classList.remove("warning");
    notice.textContent = refresh ? "Reading hourly history…" : "Replaying recorded hours…";
    results.setAttribute("aria-busy", "true");
    const watts = numeric(this.get("#standby").value || "0");
    const config = {
      ...this.config, efficiency: this.efficiency, observedEfficiency: this.config.efficiency,
      standby_w: Number.isFinite(watts) ? watts : 0,
    };
    try {
      if (!this.profile) {
        const profile = this.config.demo ? this.ha.demoSavings(this.days)
          : await readSavingsHistory(this.ha, config, this.days, Date.now(), active);
        if (!active()) return;
        this.profile = profile;
      }
      const report = await replay(this.profile, config, this.delay, active);
      if (!active()) return;
      this.report = report;
      this.watts = config.standby_w;
      this.render();
    } catch (error) {
      if (!active()) return;
      results.hidden = true;
      notice.classList.add("warning");
      notice.textContent = error?.message || "Unable to read recorded hours. Check Recorder and refresh.";
    } finally {
      if (active()) results.setAttribute("aria-busy", "false");
    }
  }

  render() {
    const r = this.report;
    const cfg = this.config;
    const { start, end, notes = [] } = this.profile;
    const coverage = `${number(r.hours)} of ${number(r.expected)} hours`;
    this.get("#range").textContent = (cfg.demo ? "Demo · " : "Read-only · ") +
      `${date(start)} – ${date(end - 1)} · ${coverage}`;
    const complete = r.days.filter((d) => d.hours === d.expected).length;
    const messages = [`${complete} of ${r.days.length} days have complete inputs. The replay uses ${coverage}. It applies the HEMS power limits configured now, without reconstructing past changes to those limits.`, ...notes];
    if (r.infeasible) messages.push(`${r.infeasible} hours excluded because the idle comparison exceeds the configured limits.`);
    if (r.fallbacks) messages.push(`The reserve replaced a missing starting level in ${r.fallbacks} runs.`);
    if (r.hours && r.matched < r.hours) messages.push("Realised and missed savings need both measured charge and discharge power. Select them in HEMS under Extra dashboard readings.");
    if (r.matched) messages.push(`Of ${number(r.matched)} matched hours, ${number(r.meterHours)} use net grid meter readings. Observed wear costs ${money(r.observedWear)} and the storage cost adjustment is ${money(r.adjustment)}. Simulated net on those hours is ${money(r.matchedNet)}.`);
    this.get("#coverage").innerHTML = messages.map((s) => `<p>${esc(s)}</p>`).join("");
    const notice = this.get("#notice");
    notice.classList.toggle("warning", r.hours < r.expected);
    this.get("#results").hidden = !r.hours;
    if (!r.hours) {
      notice.textContent = "No comparable hours. Check your recorded household, solar, charger and HEMS price history. New price statistics accumulate after installation.";
      this.get("#method").open = true;
      return;
    }
    notice.textContent = r.hours < r.expected
      ? "Partial history. Totals cover only hours with readings and prices. See data coverage below." : "";
    const matched = r.matched ? number(r.matched) + " matched hours" : "Needs battery readings";
    this.get(".metrics").innerHTML =
      stat("Simulated net", r.net, "After battery wear") +
      stat("Gross savings", r.gross, "Before battery wear") +
      stat("Realised estimate", r.realized, matched) +
      (r.missed < -0.000005 ? stat("Ahead of replay", -r.missed, matched)
        : stat("Missed savings", r.missed, matched));
    this.observer = drawChart(this.shadowRoot, r, this.days);
    this.get("#breakdown").innerHTML =
      line("Idle battery", money(r.baseline)) +
      line("Simulated grid cost", money(r.optimized - r.wear)) +
      line("Battery wear", money(r.wear), `${number(cfg.wear_per_kwh * 100, 3)} ct/kWh discharged`) +
      line("Total with wear", money(r.optimized)) +
      `<div class="line total">Net savings<b>${money(r.net)}</b></div>`;
    this.get("#sources").innerHTML =
      line("Battery savings", money(r.battery), `${number(r.dischargeKwh)} kWh delivered · ${number(this.efficiency * 100)}% efficiency`) +
      line("Solar storage", money(r.solarSavings), `${number(r.solarKwh)} kWh stored · included in battery savings`) +
      line("EV charging savings", cfg.ev_power ? money(r.evSavings) : "—",
        !cfg.ev_power ? "No charger configured" : !this.delay ? "Recorded charging times" :
          `${number(r.shiftedKwh)} of ${number(r.evKwh)} kWh shifted · up to ${this.delay} h later`) +
      (Math.abs(r.curtailSavings) > .000005 ? line("Solar curtailment", money(r.curtailSavings)) : "");
    this.renderROI();
  }

  renderROI() {
    const r = this.report;
    if (!r?.hours) return;
    const raw = this.get("#cost").value;
    const cost = numeric(raw);
    const target = this.get("#roi");
    if (!Number.isFinite(numeric(this.get("#standby").value || "0"))) {
      target.textContent = "Enter zero or a positive standby power in watts.";
      return;
    }
    const estimate = returns(r, cost);
    const actual = returns(r, cost, true);
    const years = (value) => !value?.complete ? "—" : value.years === null ? "No payback"
      : value.years > 100 ? ">100 yr" : `${number(value.years, 1)} yr`;
    const pct = (value) => value ? number(value.percent, 3) + "%" : "—";
    const row = (name, a, b) => `<tr><th scope="row">${name}</th><td>${a}</td><td>${b}</td></tr>`;
    target.innerHTML = `<table aria-label="Battery return"><thead><tr><th></th><th>Simulated</th><th>Realised</th></tr></thead><tbody>
      ${this.watts ? row("Standby", money(r.standbyCost), money(r.matched ? r.observedStandby : null)) : ""}
      ${row("Benefit", money(r.battery - r.standbyCost), money(r.matched ? r.realized - r.observedStandby : null))}
      ${row("Period ROI", pct(estimate), pct(actual))}
      ${row("Payback", years(estimate), years(actual))}
      </tbody></table>
      <small>${estimate ? `Payback uses ${estimate.complete} complete simulated days${actual ? " and " + actual.complete + " measured days" : ""}. Short periods may be unrepresentative.`
        : raw ? "Enter a positive installed cost." : "Enter the installed cost for period ROI and simple payback."}</small>
      ${this.watts ? `<small>Extra standby over ${r.idleHours} simulated idle hours uses ${number(this.watts * r.idleHours / 1000)} kWh.</small>` : ""}`;
  }
}

if (!customElements.get("hems-savings-card")) {
  customElements.define("hems-savings-card", HemsSavingsCard);
}
