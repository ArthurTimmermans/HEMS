/** Read-only plan card served by the HEMS integration. */
import { dailyWindows, chargeNeeds, quantity } from "./charging-windows.mjs";

const timeZone = "Europe/Amsterdam";
const local = (options) => new Intl.DateTimeFormat("en-GB", { timeZone, ...options }).format;
const day = local({ day: "numeric", month: "short" });
const clock = local({ hour: "2-digit", minute: "2-digit" });
const zonedClock = local({ hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" });
// The sensor serializes starts to seconds and durations to six decimals.
// Round the interval boundary so a partial hour never displays as e.g. 13:59.
const endTime = (step) => Math.round(Date.parse(step.start) / 60000 + step.hours * 60) * 60000;
const amount = (n, digits) => (Math.abs(n) < 0.5 * 10 ** -digits ? 0 : n).toFixed(digits);
const eur = (n, digits = 2) => amount(n, digits).replace(/^(-?)/, "$1€").replace("-", "−");
const tiny = (n) => n !== 0 && Math.abs(n) < .01;
const power = (n) => `${amount(Math.abs(n), 2)} kW`;

const paths = {
  energy: "M3 19V9l9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z M13 8l-4 6h6l-4 5",
  eye: "M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  battery: "M4 6h13a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Z M22 10v4M6 10v4m4-4v4",
  car: "M3 11l2-5a2 2 0 0 1 2-1h10a2 2 0 0 1 2 1l2 5v7H3v-7Zm0 0h18M5 18v2m14-2v2M6 14.5h2m8 0h2",
  grid: "M5 22 11 2h2l6 20M5 7h14M3 12h18M7 21l9-9m-8 0 9 9",
  left: "m14.5 6-6 6 6 6",
  right: "m9.5 6 6 6-6 6",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v5m0-9v.5",
};
const icon = (name) => `<svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24"
  fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"
  stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;

const css = `
  :host {
    display:block; container-type:inline-size;
    --ink:#172e32; --sub:#566c70; --paper:#fff; --edge:#e0e8e7;
    --tint:#f3f7f6; --accent:#007966; --secondary:#5e6abe; --sun:#b76a04;
    --alert:#895002; --gap:clamp(16px,3cqw,38px);
  }
  :host([dark]) {
    --ink:#ecf5f4; --sub:#aabfbd; --paper:#182528; --edge:#344647;
    --tint:#223436; --accent:#61d3b6; --secondary:#a5afff; --sun:#ffc26d;
    --alert:#ffd38b;
  }
  * { box-sizing:border-box }
  ha-card {
    display:block; color:var(--ink); background:var(--paper); padding:var(--gap);
    border-radius:20px; border:1px solid var(--edge);
    box-shadow:0 4px 18px #0f393407;
    font: 400 14px/1.45 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
    font-variant-numeric:tabular-nums;
  }
  [hidden] {display:none!important}
  h2,h3,p {margin:0}
  h2 {font-size:clamp(21px,2.4cqw,28px); letter-spacing:-.04em; font-weight:650; line-height:1.2}
  h3 {font-size:18px; font-weight:640; letter-spacing:-.025em}
  .row,button,.mode,.mark,.device,.device > span,.legend > span,.recommend {
    display:flex; align-items:center;
  }
  .row {justify-content:space-between; gap:12px}
  .title {display:flex; align-items:center; gap:14px}
  .mark,.device > span,.mode,button {justify-content:center; flex-shrink:0}
  .mark {height:48px; width:48px; border-radius:15px; background:#006f5e; color:white}
  .mark svg {width:27px; height:27px}
  .sub,.device p,.legend,footer,.metric {color:var(--sub)}
  .sub,.device p,footer {font-size:13px}
  #range {margin-top:4px}
  .mode {
    gap:7px; color:var(--accent); background:color-mix(in srgb,var(--accent) 9%,transparent);
    padding:7px 12px; font-size:13px; font-weight:600; border-radius:20px;
  }
  .mode svg,footer svg {width:17px; height:17px; flex:none}
  .metrics {
    display:grid; grid-template-columns:repeat(4,1fr);
    margin-block:clamp(24px,3cqw,36px); row-gap:18px;
  }
  .metric {font-size:14px; font-weight:500; line-height:1.35}
  .metric + .metric {border-left:1px solid var(--edge); padding-left:var(--gap)}
  .metric strong {
    margin-top:5px; display:block; color:var(--ink);
    font-size:clamp(24px,3.2cqw,36px); font-weight:590; letter-spacing:-.04em;
  }
  .metric small {font-size: .5em; font-weight:520; letter-spacing:0; color:var(--sub)}
  #savings {color:var(--accent)}
  #savings.loss {color:var(--alert)}
  #breakdown {margin:-14px 0 16px; font-size:13px}
  #breakdown summary {
    width:fit-content; color:var(--accent); font-weight:550; padding:7px 0; cursor:pointer;
  }
  #breakdown summary:focus-visible {outline:3px solid var(--secondary); border-radius:6px}
  .calculation {
    display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr));
    gap:var(--gap); background:var(--tint); padding:16px; margin-top:5px; border-radius:14px;
  }
  .calculation dl {display:grid; grid-template-columns:1fr auto; gap:6px 12px; margin:0}
  .calculation dd {margin:0; text-align:right; font-weight:550}
  .calculation .subtotal {border-top:1px solid var(--edge); padding-top:6px; font-weight:650}
  .calculation p {margin-top:10px}
  .layout {
    display:grid; grid-template-columns:minmax(0,1fr) clamp(302px,31%,360px);
    gap:var(--gap); border-top:1px solid var(--edge); padding-top:var(--gap);
  }
  section {min-width:0; display:flex; flex-direction:column}
  button {
    background:transparent; color:var(--sub); border:0; border-radius:8px;
    min-height:34px; font:inherit; font-weight:550; font-size:13px; cursor:pointer;
  }
  button:disabled {opacity:.35; cursor:default}
  button:focus-visible,.plot:focus-visible {outline:3px solid var(--secondary); outline-offset:3px}
  button:not(:disabled):hover {color:var(--accent)}
  .switch,.arrows {display:flex; gap:2px}
  .switch {background:var(--tint); border-radius:11px; padding:3px}
  .switch button {padding:0 15px}
  .switch button[aria-pressed=true] {
    color:var(--ink); background:var(--paper); box-shadow:0 1px 5px #0b393721;
  }
  .legend {
    display:flex; gap:10px 24px; flex-wrap:wrap; margin-block:16px 22px;
    font-size:13px;
  }
  .legend > span {gap:7px}
  .legend > span:before {content:""; width:17px; border-top:3px solid var(--first)}
  .legend > span + span:before {border-top:3px dashed var(--secondary)}
  .legend b {font-weight:620; color:var(--ink)}
  section {--first:var(--accent)}
  section.power {--first:var(--sun)}
  .plot {
    position:relative; flex:1; min-height:clamp(154px,18cqw,220px);
    margin:4px 3px 39px 48px; font-size:12px; color:var(--sub);
    touch-action:pan-y; cursor:crosshair; user-select:none; -webkit-user-select:none;
  }
  .graph,.grid,.bar,.point,.tick,.line {position:absolute; pointer-events:none}
  .graph,.grid {inset:0; width:100%; height:100%}
  .graph {overflow:visible}
  .graph path {vector-effect:non-scaling-stroke}
  .line {width:100%; height:1px; background:var(--edge)}
  .line.zero {background:color-mix(in srgb,var(--sub) 50%,transparent)}
  .line span {position:absolute; right:calc(100% + 10px); transform:translateY(-50%); white-space:nowrap}
  .tick {top:calc(100% + 11px); transform:translateX(-50%)}
  .midnight {position:absolute; inset-block:0; border-left:1px dashed var(--sub); opacity:.5}
  .tick.date {color:var(--ink); font-weight:600; white-space:nowrap}
  .bar {
    height:100%; background:color-mix(in srgb,var(--first) 10%,transparent);
    left:var(--x); width:var(--w);
  }
  .bar:after {content:""; position:absolute; left:50%; top:0; bottom:0; border-left:1px solid var(--first)}
  .point {
    height:11px; width:11px; background:var(--first); border:2px solid var(--paper);
    border-radius:50%; left:calc(var(--x) + var(--w)/2); transform:translate(-50%,-50%);
  }
  #second {background:var(--secondary)}
  .recommend {gap:12px; align-items:flex-start; font-weight:540; margin-top:5px}
  #reason {font-size:13px; font-weight:400; color:var(--sub); margin-top:3px}
  #at {
    font-size:13px; background:var(--tint); font-weight:640; color:var(--accent);
    padding:5px 9px; border-radius:7px; flex:none;
  }
  aside {background:var(--tint); padding:20px 22px 10px; border-radius:16px}
  .arrows button {background:var(--paper); color:var(--ink); width:36px; height:36px}
  .arrows button svg {width:18px}
  .arrows {gap:6px}
  #period {font-size:19px; line-height:1.3}
  .device {gap:12px; padding:14px 0}
  .device + .device {border-top:1px solid var(--edge)}
  .device > span {
    color:var(--accent); background:var(--paper); width:38px; height:38px; border-radius:12px;
  }
  #sun > span {color:var(--sun)}
  #car > span {color:var(--secondary)}
  #grid > span {color:var(--sub)}
  .device strong,.device b {font-weight:600}
  .device b {margin-left:auto; white-space:nowrap; letter-spacing:-.015em}
  .device p {margin-top:1px; font-size:12px}
  #charging {margin-top:var(--gap); border-top:1px solid var(--edge); padding-top:var(--gap)}
  #charging > .sub {margin-top:4px}
  #vehicles {
    display:grid; gap:16px; margin-top:16px;
    grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));
  }
  #vehicles article {
    min-width:0; padding:clamp(14px,2cqw,22px); border:1px solid var(--edge);
    border-radius:16px; overflow-wrap:anywhere;
  }
  #vehicles .row {flex-wrap:wrap; gap:2px 10px}
  #vehicles h4 {font-size:16px; font-weight:630; margin:0; letter-spacing:-.015em}
  #vehicles .level {color:var(--secondary); font-weight:620}
  #vehicles details {margin-top:8px; font-size:13px}
  #vehicles summary {color:var(--accent); cursor:pointer; padding:6px 0; font-weight:550}
  #vehicles summary:focus-visible,#vehicles input:focus-visible {
    outline:3px solid var(--secondary); outline-offset:2px; border-radius:6px
  }
  #vehicles .inputs {
    display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; align-items:end;
    background:var(--tint); border-radius:12px; padding:12px;
  }
  #vehicles label {font-size:12px; font-weight:550}
  #vehicles input {
    display:block; width:100%; min-width:0; background:var(--paper); color:var(--ink);
    border:1px solid var(--edge); border-radius:8px; padding:8px; margin-top:4px;
    font:inherit; font-size:16px;
  }
  #vehicles input.manual {border-color:var(--secondary)}
  #vehicles .inputs .row {grid-column:1/-1; color:var(--sub); font-size:12px}
  #vehicles .inputs button {background:var(--paper); padding:0 12px; color:var(--accent)}
  .charge-track {display:flex; height:7px; background:var(--tint); margin:10px 0; border-radius:6px; overflow:hidden}
  .charge-target {background:color-mix(in srgb,var(--secondary) 34%,transparent); height:100%}
  .charge-current {background:var(--secondary); height:100%}
  .energy-needed {margin-top:10px; font-weight:560}
  #vehicles .warning {color:var(--alert); margin-top:7px}
  .charge-window {margin-top:14px; padding-top:12px; border-top:1px solid var(--edge)}
  .charge-window .slot {font-size:17px; font-weight:620; letter-spacing:-.02em; margin:3px 0}
  .charge-window strong,.target-met {color:var(--accent); font-weight:620}
  .target-met {margin-top:12px}
  #vehicles .shortfall {color:var(--alert)}
  footer {display:flex; align-items:flex-start; gap:9px; margin-top:22px}
  footer svg {margin-top:1px}
  #alerts {color:var(--alert); margin-top:18px; overflow-wrap:anywhere}
  #empty {padding-top:20px; overflow-wrap:anywhere}
  @container (max-width:820px) {
    .layout {grid-template-columns:1fr}
    aside {padding:16px 18px 6px}
    .device {padding:11px 0}
    .metric {font-size:13px}
  }
  @container (max-width:620px) {
    .metrics {grid-template-columns:repeat(2,1fr)}
    .metric:nth-child(3) {padding:0; border:0}
    .metric strong {font-size:26px; margin-top:2px}
    #updated,.mark {display:none}
    header {position:relative}
    header > .row {align-self:flex-start}
    .mode {padding:6px 9px; font-size:12px}
    .title {min-width:0}
    #range {white-space:nowrap; font-size:12px}
    .switch button {padding:0 12px}
    .legend {gap:6px 14px; font-size:12px}
    .legend > span {gap:5px}
    .legend > span:before {width:12px}
    .tick.alt {display:none}
    .plot {font-size:11px; margin-left:46px}
    .recommend {font-size:13px; gap:8px}
    .device {gap:10px}
  }
  @container (max-width:390px) {
    h2 {font-size:19px}
    h3 {font-size:16px}
    .metric strong {font-size:23px}
    .mode svg {display:none}
    .switch button {padding:0 9px}
    .device > span {width:31px;height:31px}
    .device {gap:7px; font-size:13px}
    aside {padding-inline:12px}
    .arrows {gap:3px}
    #period {font-size:16px}
    .legend {gap:5px 10px}
    .legend > span:before {width:9px}
  }
`;

const devices = { sun: "Solar panels", battery: "Home battery", car: "EV charger", grid: "Grid" };
const template = document.createElement("template");
template.innerHTML = `
<style>${css}</style>
<ha-card>
  <header class="row">
    <div class="title"><span class="mark">${icon("energy")}</span>
      <div><h2>Home energy plan</h2><p class="sub" id="range"></p></div>
    </div>
    <div class="row"><span id="updated" class="sub"></span>
      <span class="mode">${icon("eye")}<span id="mode"></span></span>
    </div>
  </header>
  <p id="empty" role="status">Waiting for the plan…</p>
  <div id="body" hidden>
    <div class="metrics">
      <div class="metric">Projected savings<strong id="savings"></strong></div>
      <div class="metric">Estimated cost<strong id="cost"></strong></div>
      <div class="metric">Solar forecast<strong><span id="solar"></span> <small>kWh</small></strong></div>
      <div class="metric">Home demand<strong><span id="load"></span> <small>kWh</small></strong></div>
    </div>
    <details id="breakdown" hidden>
      <summary>How savings are calculated</summary>
      <div class="calculation">
        <div>
          <dl>
            <dt>Baseline cost</dt><dd id="baseline"></dd>
            <dt>Planned grid cost</dt><dd id="grid-cost"></dd>
            <dt id="adjustment-label">Stored energy adjustment</dt><dd id="adjustment"></dd>
            <dt class="subtotal">Gross savings</dt><dd class="subtotal" id="gross"></dd>
            <dt id="wear-label">Battery wear</dt><dd id="wear"></dd>
            <dt class="subtotal">Net savings</dt><dd class="subtotal" id="net"></dd>
          </dl>
          <p class="sub" id="baseline-note"></p>
        </div>
        <div>
          <dl>
            <dt>EV timing savings</dt><dd id="ev-saving"></dd>
            <dt>Solar storage savings</dt><dd id="solar-saving"></dd>
            <dt class="subtotal">Battery input</dt><dd class="subtotal" id="charge-kwh"></dd>
            <dt>From surplus solar</dt><dd id="solar-kwh"></dd>
            <dt>Battery output</dt><dd id="discharge-kwh"></dd>
            <dt>Round-trip efficiency</dt><dd id="round-trip"></dd>
          </dl>
          <p class="sub" id="source-note"></p>
        </div>
      </div>
    </details>
    <div class="layout">
      <section>
        <div class="row"><h3>Hourly outlook</h3>
          <div class="switch" role="group" aria-label="Chart">
            <button id="prices">Prices</button><button id="power">Power</button>
          </div>
        </div>
        <div class="legend">
          <span><span id="label1"></span><b id="value1"></b></span>
          <span><span id="label2"></span><b id="value2"></b></span>
        </div>
        <div class="plot" role="slider" tabindex="0" aria-label="Plan interval"
             aria-valuemin="1" aria-describedby="actions" title="Drag or use the arrow keys to explore the plan">
          <div class="grid" aria-hidden="true"></div>
          <div class="bar"></div>
          <svg aria-hidden="true" class="graph" viewBox="0 0 1000 200" preserveAspectRatio="none">
            <defs><linearGradient id="wash" x1="0" y1="0" x2="0" y2="1">
              <stop stop-color="var(--first)" stop-opacity=".16"/>
              <stop offset="1" stop-color="var(--first)" stop-opacity=".02"/>
            </linearGradient></defs>
            <path id="area" fill="url(#wash)"/>
            <g stroke-width="2.4" fill="none" stroke-linejoin="round">
              <path id="series1" stroke="var(--first)"/>
              <path id="series2" stroke="var(--secondary)" stroke-dasharray="5 4"/>
            </g>
          </svg>
          <div class="point" id="first"></div><div class="point" id="second"></div>
        </div>
        <div class="recommend" aria-live="polite">
          <span id="at"></span><div><span id="headline"></span><p id="reason"></p></div>
        </div>
      </section>
      <aside id="actions" aria-label="Proposed device actions">
        <div class="row">
          <div><p id="day" class="sub"></p><h3 id="period"></h3></div>
          <div class="arrows">
            <button aria-label="Previous interval" id="prev">${icon("left")}</button>
            <button aria-label="Next interval" id="next">${icon("right")}</button>
          </div>
        </div>
        ${Object.entries(devices)
          .map(
            ([key, title]) => `<div class="device" id="${key}">
          <span>${icon(key)}</span><div><strong>${title}</strong><p></p></div><b></b>
        </div>`,
          )
          .join("")}
      </aside>
    </div>
    <div id="alerts" role="status"></div>
    <section id="charging" aria-labelledby="charging-title" hidden>
      <h3 id="charging-title">Car charging</h3>
      <p class="sub">Each day shows the cheapest continuous charge to target or the largest possible top-up.
        Estimates include lost export income. Options start from the current charge and can overlap.
        No sessions are booked.</p>
      <div id="vehicles"></div>
    </section>
    <footer>${icon("info")}<p id="details"></p></footer>
  </div>
</ha-card>`;

function reason(s) {
  if (s.buy < 0 && s.grid_kw > 0) return "The import price is negative, so drawing power from the grid earns a credit.";
  if (s.sell < 0 && s.solar_kw > s.pv_kw + .005) return "Exporting surplus solar power would cost money this hour.";
  if (s.solar_kw > s.pv_kw + .005) return "Solar output is limited to keep exports within the grid limit.";
  if (s.ev_kw > .005) return "Battery discharge is blocked while the car charges.";
  if (s.battery_kw < -.005) return "Stored energy offsets purchases at " + eur(s.buy, 3) + "/kWh.";
  if (s.battery_kw > .005) return "The battery stores energy for later use, allowing for conversion losses and wear.";
  if (s.grid_kw < -.005) return "Solar generation exceeds the expected demand at home.";
  return "The plan accounts for battery wear, losses and the required end charge.";
}

function summary(s) {
  if (s.solar_kw > s.pv_kw + 0.005) return "Limit solar output";
  if (s.battery_kw < -0.005) return "Power the home from the battery";
  if (s.battery_kw > 0.005) return s.ev_kw > 0.005 ? "Charge the battery and EV" : "Charge the battery";
  if (s.ev_kw > 0.005) return "Charge the EV with the battery idle";
  if (s.grid_kw < -0.005) return "Export surplus solar power";
  return "Keep the battery idle";
}

// Round to an easy-to-read axis including zero and all negative prices.
function scale(values) {
  const min = Math.min(0, ...values);
  const max = Math.max(0, ...values);
  const target = Math.max(max - min, 0.04) / 4;
  const unit = 10 ** Math.floor(Math.log10(target));
  const gap = [1, 2, 2.5, 5, 10].find((n) => n * unit >= target) * unit;
  const low = Math.floor(min / gap);
  const high = Math.max(low + 1, Math.ceil(max / gap));
  const ticks = Array.from({ length: high - low + 1 }, (_, i) => (low + i) * gap);
  return { ticks, y: (value) => ((high - value / gap) * 100) / (high - low) };
}

// These alternatives belong to the whole forecast, independent of the selected chart hour.
const isoDay = new Intl.DateTimeFormat("sv-SE", { timeZone }).format;
const known = Number.isFinite;
const kwh = (value) => `${value > 0 && value < .05 ? "<0.1" : amount(value, 1)} kWh`;
const pct = (value) => known(value) ? `${+amount(value, 1)}%` : "—";

function duration(hours) {
  const minutes = Math.round(hours * 60);
  if (!minutes) return hours > 0 ? "<1 min" : "0 min";
  return [minutes >= 60 && `${Math.floor(minutes / 60)}h`, minutes % 60 && `${minutes % 60}m`]
    .filter(Boolean).join(" ");
}

function sessionTime(start, end) {
  if (end - start >= 60000) {
    start = Math.round(start / 60000) * 60000;
    end = Math.round(end / 60000) * 60000;
  }
  // Show offsets for repeated Amsterdam hours, even if both endpoints are in the same fold.
  const ambiguous = (t) => clock(t - 3600000) === clock(t) || clock(t + 3600000) === clock(t);
  const zone = ambiguous(start) || ambiguous(end) ||
    zonedClock(start).split(" ")[1] !== zonedClock(end).split(" ")[1];
  const format = end - start < 60000
    ? local({ hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: zone ? "shortOffset" : undefined })
    : zone ? zonedClock : clock;
  return `${format(start)} – ${isoDay(end) === isoDay(start) ? format(end) : "24:00"}`;
}

function element(tag, className = "", text) {
  const el = document.createElement(tag);
  el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function chargingWindow(label, window) {
  const block = element("div", "charge-window");
  const title = element("div", "row");
  title.append(element("b", "", label));
  block.append(title);
  if (!window) {
    title.append(element("span", "sub", "No prices available"));
    return block;
  }
  title.append(element("span", "sub", `${duration(window.coverage_hours)} priced`));
  const start = Date.parse(window.start), end = Date.parse(window.end);
  if (!known(start) || !known(end) || end <= start) {
    block.append(element("p", "sub shortfall", "No charging capacity in these hours."));
    return block;
  }
  const slot = element("div", "row slot");
  slot.append(element("span", "", sessionTime(start, end)), element("strong", "", eur(window.cost)));
  block.append(slot);
  const details = [duration(window.hours), kwh(window.kwh)];
  const partial = window.missing_kwh > 0;
  if (partial) details.push(`${kwh(window.missing_kwh)} more needed from charger`);
  else if (window.savings >= .005) details.push(`${eur(window.savings)} less than earliest start`);
  block.append(element("p", partial ? "sub shortfall" : "sub", details.join(" · ")));
  return block;
}

const fields = {
  soc_pct: "Current (%)",
  target_pct: "Target (%)",
  capacity_kwh: "Usable (kWh)",
};

// A live plan can be almost a quarter hour old when the user types a level.
// Price only the time still available, leaving the chart and demo intact.
function availableSteps(plan) {
  const [first, ...later] = plan.steps;
  const now = Date.now();
  if (plan.mode !== "shadow" || now <= Date.parse(first.start)) return plan.steps;
  const hours = (endTime(first) - now) / 3600000;
  if (hours <= 0) throw new Error("Waiting for a fresh plan for this hour.");
  return [{ ...first, start: new Date(now).toISOString(), hours }, ...later];
}

// Keep the inputs mounted during plan updates. Only fields edited in this
// instance stay fixed. All others follow the latest Home Assistant values.
class VehiclePanel {
  constructor(name) {
    this.name = name;
    this.panel = element("article");
    this.panel.setAttribute("aria-label", name);
    const title = element("div", "row");
    this.level = element("span", "level");
    title.append(element("h4", "", name), this.level);
    this.track = element("div", "charge-track");
    this.track.setAttribute("aria-hidden", "true");
    this.current = element("div", "charge-current");
    this.extra = element("div", "charge-target");
    this.track.append(this.current, this.extra);
    this.capacity = element("p", "sub");
    this.warning = element("p", "sub warning");
    this.output = element("div");
    this.output.setAttribute("aria-live", "polite");
    this.editor = element("details");
    this.summary = element("summary");
    const inputs = element("div", "inputs");
    this.inputs = {};
    this.manual = new Set();
    for (const [key, caption] of Object.entries(fields)) {
      const label = element("label", "", caption);
      const input = this.inputs[key] = element("input");
      input.inputMode = "decimal";
      input.autocomplete = "off";
      input.maxLength = 9;
      input.placeholder = "—";
      input.oninput = () => {
        this.manual.add(key);
        input.classList.add("manual");
        this.estimate();
      };
      label.append(input);
      inputs.append(label);
    }
    const note = element("div", "row");
    this.reset = element("button", "", "Reset");
    this.reset.type = "button";
    this.reset.onclick = () => {
      this.manual.clear();
      this.update(this.car, this.plan);
      this.summary.focus();
    };
    note.append(element("span", "", "Edits last until reload."), this.reset);
    inputs.append(note);
    this.editor.append(this.summary, inputs);
    this.panel.append(title, this.track, this.capacity, this.warning, this.editor, this.output);
  }

  update(car, plan) {
    this.car = car;
    this.plan = plan;
    this.warning.textContent = car.warning || "";
    this.warning.hidden = !car.warning;
    for (const [key, input] of Object.entries(this.inputs)) {
      if (this.manual.has(key)) continue;
      input.classList.remove("manual");
      const value = known(car[key]) ? String(car[key]) : "";
      if (input.value !== value) input.value = value;
      if (!value) this.editor.open = true;
    }
    this.estimate();
  }

  estimate() {
    const { car, plan } = this;
    const [level, target, capacity] = Object.values(this.inputs).map((input) => quantity(input.value));
    const valid = (value) => known(value) && value >= 0 && value <= 100;
    const overrides = [...this.manual].map((key) => ({
      soc_pct: "level", target_pct: "target", capacity_kwh: "capacity",
    })[key]);
    this.summary.textContent = overrides.length
      ? `Manual preview · ${overrides.join(", ")}`
      : Object.keys(fields).every((key) => known(car[key])) ? "Try different levels" : "Enter missing values";
    this.reset.hidden = !overrides.length;
    this.level.textContent = valid(level) && valid(target)
      ? `${pct(level)} → ${pct(target)} target`
      : valid(level) ? `${pct(level)} charged` : valid(target) ? `${pct(target)} target` : "Level unavailable";
    this.track.hidden = !valid(level);
    this.current.style.width = `${valid(level) ? level : 0}%`;
    this.extra.style.width = `${valid(level) && valid(target) ? Math.max(0, target - level) : 0}%`;
    this.capacity.hidden = !known(capacity) || capacity <= 0;
    if (!this.capacity.hidden) {
      const source = this.manual.has("capacity_kwh") ? "manual entry" : {
        history: `estimated from ${car.samples} ${car.samples === 1 ? "session" : "sessions"}`,
        sensor: "sensor reading", manual: "profile setting",
      }[car.source];
      const full = valid(level) && `${kwh(capacity * (100 - level) / 100)} to full`;
      this.capacity.textContent = [`${kwh(capacity)} usable`, source, full].filter(Boolean).join(" · ");
    }
    this.output.replaceChildren();
    if (valid(level) && valid(target) && level >= target) {
      this.output.append(element("p", "target-met", "Target reached"));
      return;
    }
    if (!this.inputs.soc_pct.value.trim()) {
      this.output.append(element("p", "sub", "Enter the current charge to see the best times."));
      return;
    }
    try {
      const { battery_kwh, wall_kwh } = chargeNeeds(level, target, capacity, car.efficiency_pct);
      const windows = dailyWindows(availableSteps(plan), wall_kwh, car.max_kw, plan.vehicle_grid_kw, plan.vehicle_observed_kw);
      const today = isoDay(Date.parse(plan.steps[0].start));
      // Advance the calendar date at noon so 23- and 25-hour days both work.
      const tomorrow = isoDay(Date.parse(today + "T12:00:00Z") + 86400000);
      const find = (date) => windows.find((entry) => entry.date === date);
      this.output.append(
        element("p", "energy-needed", `${kwh(battery_kwh)} to battery · ${kwh(wall_kwh)} from charger`),
        element("p", "sub", `Up to ${+amount(car.max_kw, 2)} kW · ${pct(car.efficiency_pct)} efficiency`),
        chargingWindow("Today", find(today)), chargingWindow("Tomorrow", find(tomorrow)),
      );
    } catch (error) {
      this.output.append(element("p", "sub warning", error.message));
    }
  }
}

class HemsPlanCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
    this.index = 0;
    this.showPower = false;
    this.$("#prev").onclick = () => this.select(this.index - 1);
    this.$("#next").onclick = () => this.select(this.index + 1);
    this.$("#prices").onclick = () => this.draw(false);
    this.$("#power").onclick = () => this.draw(true);
    const plot = this.$(".plot");
    const scrub = (e) => {
      const box = plot.getBoundingClientRect();
      const position = ((e.clientX - box.left) * 100) / box.width;
      const i = this.bounds.findIndex((n) => n > position);
      this.select(i < 0 ? this.steps.length - 1 : i - 1);
    };
    plot.onpointerdown = (e) => {
      if (e.button !== 0 || !e.isPrimary) return;
      plot.setPointerCapture(e.pointerId);
      scrub(e);
    };
    plot.onpointermove = (e) => {
      if (plot.hasPointerCapture(e.pointerId)) scrub(e);
    };
    plot.onkeydown = (e) => {
      const i = this.index;
      const target = {
        ArrowLeft: i - 1,
        ArrowDown: i - 1,
        ArrowRight: i + 1,
        ArrowUp: i + 1,
        Home: 0,
        End: this.steps.length - 1,
        PageUp: i + 6,
        PageDown: i - 6,
      }[e.key];
      if (typeof target === "number") {
        e.preventDefault();
        this.select(target);
      }
    };
  }

  $(selector) {
    return this.shadowRoot.querySelector(selector);
  }
  text(id, value) {
    this.$("#" + id).textContent = value;
  }
  getCardSize() {
    return Math.ceil(this.offsetHeight / 50) || 14;
  }
  getGridOptions() {
    return { columns: "full", rows: "auto" };
  }
  setConfig(config) {
    if (!config.entity) throw new Error("Specify the plan entity, e.g. sensor.hems_plan");
    if (this.entity !== config.entity) this.vehiclePanels = [];
    this.entity = config.entity;
    this.charger = config.charger;
    this.$("#car").hidden = this.charger === "none";
    this.$("#car b").hidden = this.charger === "observe";
    this.state = null;
    this.index = 0;
    if (this.states) this.render();
  }
  set hass(hass) {
    this.toggleAttribute("dark", !!hass.themes?.darkMode);
    this.states = hass.states;
    if (this.entity && this.state !== this.states[this.entity]) this.render();
  }

  render() {
    const selected = this.index && this.steps?.[this.index]?.start;
    this.state = this.states[this.entity];
    const a = this.state?.attributes;
    const valid =
      this.state &&
      !["unknown", "unavailable"].includes(this.state.state) &&
      Array.isArray(a?.steps) &&
      a.steps.length;
    this.$("#empty").hidden = !!valid;
    this.$("#body").hidden = !valid;
    this.text("mode", !valid ? "Offline" : a.mode === "demo" ? "Demo data" : "Shadow mode");
    if (!valid) {
      this.text("range", "");
      this.text("updated", "");
      this.text("empty", this.state ? "No current plan available." : `Cannot find ${this.entity}.`);
      return;
    }
    this.steps = a.steps;
    this.index = selected
      ? Math.max(
          0,
          a.steps.findIndex((s) => s.start === selected),
        )
      : 0;
    const first = Date.parse(a.steps[0].start);
    const last = endTime(a.steps.at(-1));
    this.text("range", `${day(first)}, ${clock(first)} – ${day(last)}, ${clock(last)}`);
    this.text("updated", `Updated ${clock(Date.parse(a.updated))}`);
    this.showSavings(a);
    this.text("cost", eur(a.cost));
    for (const key of ["solar", "load"]) {
      this.text(
        key,
        amount(
          a.steps.reduce((sum, s) => sum + s[key + "_kw"] * s.hours, 0),
          1,
        ),
      );
    }
    const warnings = [...(a.warnings || [])];
    if (a.unmet_kwh > 0.005 && !warnings.some((w) => w.startsWith("EV target short"))) {
      warnings.push(`EV shortfall of ${amount(a.unmet_kwh, 2)} kWh within the priced window.`);
    }
    this.$("#alerts").hidden = !warnings.length;
    this.text("alerts", warnings.join(" "));
    const cars = Array.isArray(a.vehicles) ? a.vehicles.filter(Boolean) : [];
    this.$("#charging").hidden = !cars.length;
    if (this.vehiclePanels.length !== cars.length || cars.some((car, i) => car.name !== this.vehiclePanels[i].name)) {
      this.vehiclePanels = cars.map((car) => new VehiclePanel(car.name));
      this.$("#vehicles").replaceChildren(...this.vehiclePanels.map((view) => view.panel));
    }
    this.vehiclePanels.forEach((view, i) => view.update(cars[i], a));
    this.text(
      "details",
      "Read-only forecast. Projected savings include battery losses and wear. Forecasts overlap on refresh, so adding them together would double-count savings.",
    );

    // Time-proportional widths keep the first partial hour honest.
    this.bounds = a.steps.map((s) => ((Date.parse(s.start) - first) * 100) / (last - first));
    this.bounds.push(100);
    this.draw(this.showPower);
  }

  showSavings(a) {
    const s = a.savings;
    const net = s?.net ?? +amount(a.baseline - a.cost, 5);
    this.text("savings", eur(net, tiny(net) ? 5 : 2));
    this.$("#savings").classList.toggle("loss", net < 0);
    this.$("#breakdown").hidden = !s;
    if (!s) return;
    // Keep fine precision throughout a close comparison so the ledger adds up.
    const adjustment = a.terminal_adjustment || 0;
    const grid = a.cost - s.wear - adjustment;
    const cents = (n) => Math.round(+amount(n, 2) * 100);
    const precise = [net, s.gross, s.wear, adjustment].some(tiny) ||
      cents(a.baseline) - cents(grid) - cents(adjustment) !== cents(s.gross) ||
      cents(s.gross) - cents(s.wear) !== cents(net);
    const money = (n) => eur(n, precise || tiny(n) ? 5 : 2);
    this.text("baseline", money(a.baseline));
    this.text("grid-cost", money(grid));
    this.$("#adjustment-label").hidden = this.$("#adjustment").hidden = !adjustment;
    this.text("adjustment", money(adjustment));
    this.text("gross", money(s.gross));
    this.text("wear-label", `Battery wear · ${+amount(s.wear_per_kwh * 100, 3)} ct/kWh discharged`);
    this.text("wear", money(-s.wear));
    this.text("net", money(net));
    const scheduled = known(s.ev);
    const early = scheduled ? " and charges the same EV energy as early as possible" : "";
    const storage = adjustment ? " Gross savings also account for the change in stored energy." : "";
    this.text("baseline-note",
      `The baseline keeps the battery idle${early}. Gross savings are the difference in grid costs, including export income.${storage}`);
    this.text("ev-saving", scheduled ? money(s.ev) : this.charger === "observe" ? "Observe only" : "No EV plan");
    this.text("solar-saving", known(s.solar) ? money(s.solar) : "Unavailable");
    const energy = (n) => `${tiny(n) ? "<0.01" : amount(n, 2)} kWh`;
    this.text("charge-kwh", energy(s.charge_kwh));
    this.text("solar-kwh", energy(s.solar_kwh));
    this.text("discharge-kwh", energy(s.discharge_kwh));
    this.text("round-trip", pct(100 * s.efficiency));
    const ev = scheduled
      ? "EV savings compare charging times with the home battery idle."
      : "Charging suggestions for individual cars are separate from this total.";
    const solar = known(s.solar)
      ? "Solar savings show the extra benefit of storing surplus solar at the same final charge."
      : "A plan without solar storage could not reach the same battery end level.";
    this.text("source-note", `${ev} ${solar}`);
  }

  draw(showPower) {
    this.showPower = showPower;
    this.$("section").classList.toggle("power", showPower);
    this.$("#prices").setAttribute("aria-pressed", String(!showPower));
    this.$("#power").setAttribute("aria-pressed", String(showPower));
    this.text("label1", showPower ? "Solar" : "Import");
    this.text("label2", showPower ? "Home" : "Export");
    const left = this.steps.map((s) => (showPower ? s.solar_kw : s.buy));
    const right = this.steps.map((s) => (showPower ? s.load_kw : s.sell));
    const { ticks, y } = scale([...left, ...right]);
    this.y = y;
    const line = (data) =>
      data.map((v, i) => `${i ? "V" : "M0 "}${2 * y(v)}H${10 * this.bounds[i + 1]}`).join("");
    this.$("#series1").setAttribute("d", line(left));
    this.$("#series2").setAttribute("d", line(right));
    this.$("#area").setAttribute("d", `${line(left)}V${2 * y(0)}H0Z`);

    const grid = this.$(".grid");
    grid.replaceChildren();
    const midnight = this.steps.findIndex((s, i) => i > 0 && clock(Date.parse(s.start)) === "00:00");
    if (midnight !== -1) {
      const divider = document.createElement("div");
      divider.className = "midnight";
      divider.style.left = this.bounds[midnight] + "%";
      grid.append(divider);
    }
    for (const tick of ticks) {
      const rule = document.createElement("div");
      rule.className = tick === 0 ? "line zero" : "line";
      rule.style.top = y(tick) + "%";
      const label = document.createElement("span");
      label.textContent = showPower
        ? String(+tick.toFixed(3))
        : eur(tick, +tick.toFixed(2) === +tick.toFixed(3) ? 2 : 3);
      rule.append(label);
      grid.append(rule);
    }
    let previous = -100,
      count = 0;
    this.steps.forEach((s, i) => {
      const x = this.bounds[i];
      const labelDate = i === midnight && x >= 14;
      if (x > 95 || (!labelDate && x - previous < 14)) return;
      if (i > 0 && i < midnight && this.bounds[midnight] - x < 14) return;
      const tick = document.createElement("span");
      if (labelDate) count = 0;
      tick.className = count++ % 2 ? "tick alt" : labelDate ? "tick date" : "tick";
      tick.style.left = x + "%";
      tick.textContent = (labelDate ? day : clock)(Date.parse(s.start));
      grid.append(tick);
      previous = x;
    });
    this.select(this.index);
  }

  select(index) {
    const i = (this.index = Math.min(this.steps.length - 1, Math.max(0, index)));
    const s = this.steps[i];
    const a = this.state.attributes;
    const start = Date.parse(s.start),
      end = endTime(s);
    const plot = this.$(".plot");
    plot.style.setProperty("--x", this.bounds[i] + "%");
    plot.style.setProperty("--w", this.bounds[i + 1] - this.bounds[i] + "%");
    this.$("#first").style.top = this.y(this.showPower ? s.solar_kw : s.buy) + "%";
    this.$("#second").style.top = this.y(this.showPower ? s.load_kw : s.sell) + "%";
    const value1 = this.showPower ? power(s.solar_kw) : eur(s.buy, 3) + "/kWh";
    const value2 = this.showPower ? power(s.load_kw) : eur(s.sell, 3) + "/kWh";
    this.text("value1", value1);
    this.text("value2", value2);
    this.text("at", clock(start));
    this.text("headline", i === 0 ? this.state.state : summary(s));
    this.text("reason", reason(s));
    this.text("day", day(start));
    this.text("period", clock(start) + " – " + clock(end));
    if (clock(start) >= clock(end) && day(start) === day(end))
      this.text(
        "day",
        day(start) + " · " + zonedClock(start).split(" ")[1] + " → " + zonedClock(end).split(" ")[1],
      );
    this.$("#prev").disabled = i === 0;
    this.$("#next").disabled = i === this.steps.length - 1;
    const soc = i ? this.steps[i - 1].soc_pct : a.soc_pct;
    const charging = s.battery_kw > 0.005;
    const discharge = s.battery_kw < -0.005;
    const limited = s.solar_kw > s.pv_kw + 0.005;
    const device = (name, action, kw) => {
      this.text(name + " p", action);
      this.text(name + " b", power(kw));
    };
    device("sun", limited ? "Limited output" : s.solar_kw > 0.005 ? "Full output" : "No generation", s.pv_kw);
    const level = Math.round(soc),
      target = Math.round(s.soc_pct);
    const activity = charging ? "Charge" : discharge ? "Discharge" : "Idle";
    device("battery", `${activity} · ${level === target ? level : level + "→" + target}%`, s.battery_kw);
    if (this.charger === "observe") {
      this.text("car p", "Observe only");
    } else {
      device("car", s.ev_kw > 0.005 ? "Charge" : "Idle", s.ev_kw);
    }
    device("grid", s.grid_kw > 0.005 ? "Import" : s.grid_kw < -0.005 ? "Export" : "Balanced", s.grid_kw);
    plot.setAttribute("aria-valuemax", String(this.steps.length));
    plot.setAttribute("aria-valuenow", String(i + 1));
    plot.setAttribute(
      "aria-valuetext",
      `${day(start)} ${zonedClock(start)}, ${this.$("#label1").textContent} ${value1}, ${this.$("#label2").textContent} ${value2}`,
    );
  }
}

// A manually installed 0.3 card may already own the original element name.
// Always give the integration's dashboard its own copy of this implementation.
if (!customElements.get("hems-managed-plan-card")) {
  customElements.define("hems-managed-plan-card", HemsPlanCard);
}
if (!customElements.get("hems-plan-card")) {
  customElements.define("hems-plan-card", class extends HemsPlanCard {});
}
