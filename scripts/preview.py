"""Build standalone Plan, Compare and Savings previews with synthetic inputs."""

import json
import re
from base64 import b64encode
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.hems.engine import NL, Config, Readings, calculate
from custom_components.hems.prices import Price

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "custom_components/hems/frontend"
OUT = ROOT / "dist" / "hems-preview.html"


def example():
    """Simulate a sunny day, a negative price window and an early EV departure."""
    now = datetime(2027, 6, 14, 13, 15, tzinfo=NL).astimezone(UTC)
    first = now.replace(minute=0)
    # From 13:00 to midnight, followed by all 24 hours of tomorrow.
    market = [
        -0.15,
        -0.12,
        -0.05,
        0.02,
        0.10,
        0.19,
        0.25,
        0.24,
        0.20,
        0.14,
        0.12,
        0.08,
        0.06,
        0.04,
        0.03,
        0.05,
        0.08,
        0.12,
        0.16,
        0.14,
        0.11,
        0.05,
        0.02,
        -0.02,
        -0.04,
        -0.01,
        0.03,
        0.06,
        0.09,
        0.15,
        0.23,
        0.19,
        0.15,
        0.11,
        0.08,
    ]
    pv = [
        0,
        0,
        0,
        0,
        0,
        0.03,
        0.12,
        0.38,
        0.86,
        1.5,
        2.3,
        3.1,
        3.6,
        3.9,
        3.7,
        3.2,
        2.5,
        1.6,
        0.8,
        0.37,
        0.14,
        0.05,
        0,
        0,
    ]
    household = dict(
        enumerate(
            [
                0.32,
                0.28,
                0.26,
                0.31,
                0.28,
                0.3,
                0.4,
                1.3,
                0.9,
                0.42,
                0.5,
                0.65,
                1.1,
                0.6,
                0.45,
                0.39,
                0.64,
                0.95,
                2.3,
                1.7,
                0.9,
                0.72,
                0.6,
                0.4,
            ]
        )
    )
    prices = []
    for i, spot in enumerate(market):
        start = first + timedelta(hours=i)
        # Synthetic all-in imports and spot-price exports, without a supplier bonus.
        buy = (spot + 0.014 + 0.09) * 1.21
        prices.append(Price(start, buy, spot, spot=spot))
    forecast = {p.start: pv[p.start.astimezone(NL).hour] for p in prices}
    settings = asdict(Config()) | {
        "ev_target": 23,
        "ready_by": "07:00:00",
        "ev_max_kw": 7.4,
    }
    title, data = calculate(
        settings,
        now,
        prices,
        Readings(0.5, 3.6, 37, connected=True),
        household,
        forecast,
        [],
    )
    data["mode"] = "demo"
    return {"state": title, "attributes": data}


# All three supported windows begin and end in Dutch summer time. Derive
# the intermediate days locally to keep 23- and 25-hour days intact.
DEMO_DAYS = """
function demoDays(days, sample) {
  const hour = 3600000;
  const end = Date.parse("2027-06-14T00:00:00+02:00");
  const expectedHours = 24 * days;
  const start = end - expectedHours * hour;
  const profile = demoHass.states["sensor.hems_plan"].attributes.steps.slice(-24);
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Amsterdam", hour: "numeric", hourCycle: "h23"
  });
  let day = days;
  const rows = Array.from({length: expectedHours}, (_, i) => {
    const time = start + i * hour;
    const h = Number(clock.format(time));
    if (h === 0) day--;
    const season = Math.cos(2 * Math.PI * day / 365);
    const sun = (0.6 + 0.4 * season) * (0.75 + 0.25 * Math.sin(day * 2));
    const home = profile[h].load_kw * (1.1 - 0.1 * season);
    const spot = profile[h].spot + 0.015 * Math.sin(day) + 0.025 * (1 - season);
    return sample(time, day, h, home, profile[h].solar_kw * sun, spot);
  });
  return {start, end, expectedHours, rows, notes: []};
}
"""

DEMO_HISTORY = (
    DEMO_DAYS
    + """
demoHass.demoHistory = (days) => {
  return demoDays(days, (time, day, h, home, solar, spot) => {
    const ev = day % 3 === 0 && h < 3 ? 2.4 : 0;
    const grid = home + ev - solar;
    return {
      start: time, hours: 1, importKwh: Math.max(grid, 0), exportKwh: Math.max(-grid, 0),
      buy: days === 365 ? null : (spot + 0.014 + 0.09) * 1.21,
      sell: days === 365 ? null : spot, spot: days === 365 ? null : spot,
    };
  });
};
"""
)

DEMO_SAVINGS = (
    DEMO_DAYS
    + """
demoHass.demoSavings = (days) => {
  const {capacity_kwh, reserve_pct, efficiency} = demoConfig;
  const eta = Math.sqrt(efficiency);
  const reserve = capacity_kwh * reserve_pct / 100;
  let stored = reserve;
  return demoDays(days, (start, day, h, home, pv, spot) => {
    // Alternate morning, evening and no charging, with occasional overcast days.
    const ev = day % 4 === 0 && h >= 8 && h < 11 ? 4.8
      : day % 8 === 6 && h >= 17 && h < 20 ? 3.6
      : day % 8 === 2 && h >= 21 ? 3.6 : 0;
    const load = home * (1 + 0.12 * Math.cos(day * 1.7)) + ev;
    const solar = pv * (day % 5 === 1 ? 0.25 : 1);
    const sell = 0.1 + (spot - 0.1) * (0.65 + 0.3 * Math.cos(day * 1.15)) + 0.02 * (1 - solar / 3.9);
    const buy = (sell + 0.014 + 0.09) * 1.21;
    // A simple observed solar self-consumption strategy with a conservative
    // upper limit leaves room for the replay to improve timing and throughput.
    const soc = 100 * stored / capacity_kwh;
    const charge = Math.max(0, Math.min(1, solar - load, (0.65 * capacity_kwh - stored) / eta));
    const discharge = h >= 18 && !ev
      ? Math.max(0, Math.min(1.2, load - solar, (stored - reserve) * eta)) : 0;
    stored = Math.max(reserve, stored + charge * eta - discharge / eta);
    const grid = load - solar + charge - discharge;
    return {
      start, load, solar, ev, buy, sell, charge, discharge, soc,
      importKwh: Math.max(grid, 0), exportKwh: Math.max(-grid, 0),
    };
  });
};
"""
)


def _page(title, tag, card, config, state, history=""):
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HEMS · {title} preview</title>
<style>
  body {{ margin:0; background:#eff3f2; }}
  main {{ max-width:1100px; margin:auto; padding:clamp(8px,4vw,70px) clamp(8px,3vw,40px); }}
  @media (prefers-color-scheme:dark) {{ body {{ background:#10191b }} }}
</style>
</head><body>
<main><{tag}></{tag}></main>
<script type="module">
{card}
const preview = document.querySelector("{tag}");
const demoConfig = {json.dumps(config)};
preview.setConfig(demoConfig);
const demoHass = {{states:{{"sensor.hems_plan":{state}}}, themes:{{darkMode:matchMedia("(prefers-color-scheme: dark)").matches}}}};
{history}
preview.hass = demoHass;
</script></body></html>"""


def _inline(card):
    """Keep local previews usable from file URLs without a network connection."""

    def embed(match):
        source = _inline(match[1]).encode("utf-8")
        return "data:text/javascript;base64," + b64encode(source).decode("ascii")

    code = (FRONTEND / card).read_text(encoding="utf-8")
    return re.sub(r"""(?<=["'])\./([\w.-]+\.m?js)(?=["'])""", embed, code)


def main():
    state = example()
    state["attributes"].update(
        vehicle_grid_kw=Config().grid_kw,
        vehicle_observed_kw=0,
        vehicles=[
            {
                "name": "City car",
                "soc_pct": 24,
                "target_pct": 80,
                "capacity_kwh": 54,
                "source": "history",
                "samples": 4,
                "max_kw": 11,
                "efficiency_pct": 90,
            },
            {
                "name": "Family car",
                "soc_pct": None,
                "target_pct": 90,
                "capacity_kwh": 73,
                "source": "manual",
                "samples": 0,
                "max_kw": 7.4,
                "efficiency_pct": 92,
            },
        ],
    )
    serialized = json.dumps(state, ensure_ascii=False).replace("<", "\\u003c")
    plan = _page(
        "Plan",
        "hems-managed-plan-card",
        _inline("hems-plan-card.js"),
        {"entity": "sensor.hems_plan"},
        serialized,
    )
    comparison = _page(
        "Compare",
        "hems-comparison-card",
        _inline("hems-comparison-card.mjs"),
        {
            "plan": "sensor.hems_plan",
            "tax_net": 0.09,
            "export_mode": "budget",
            "demo": True,
        },
        serialized,
        DEMO_HISTORY,
    )
    savings = _page(
        "Savings",
        "hems-savings-card",
        _inline("hems-savings-card.mjs"),
        asdict(Config())
        | {
            "charge_kw": 2.5,
            "discharge_kw": 1.5,
            "ev_power": "sensor.charger",
            "ev_max_kw": 7.4,
            "demo": True,
        },
        serialized,
        DEMO_SAVINGS,
    )
    OUT.parent.mkdir(exist_ok=True)
    for path, html in (
        (OUT, plan),
        (OUT.with_name("hems-compare.html"), comparison),
        (OUT.with_name("hems-savings.html"), savings),
    ):
        path.write_text(html, encoding="utf-8")
        print(path)


if __name__ == "__main__":
    main()
