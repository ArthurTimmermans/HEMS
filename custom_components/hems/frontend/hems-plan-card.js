/** Read-only plan card served by the HEMS integration. */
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
    this.text("savings", eur(a.baseline - a.cost));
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
    const evBaseline = a.steps.some((step) => step.ev_kw > 0)
      ? " and charges the same EV energy as early as possible"
      : "";
    this.text(
      "details",
      `Read-only forecast. The ${eur(a.baseline)} baseline keeps the battery idle${evBaseline}. Plan cost includes battery wear${a.terminal_adjustment ? " and the change in stored energy" : ""}.`,
    );

    // Time-proportional widths keep the first partial hour honest.
    this.bounds = a.steps.map((s) => ((Date.parse(s.start) - first) * 100) / (last - first));
    this.bounds.push(100);
    this.draw(this.showPower);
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
