"""Build standalone Plan and Compare previews with synthetic inputs."""

import json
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


# Only the standalone comparison page has a simulated history source. Vary the
# full day of the example by season, cloud cover and an occasional EV charge.
DEMO_HISTORY = """
demoHass.demoHistory = (days) => {
  const hour = 3600000;
  const end = Date.parse("2027-06-14T00:00:00+02:00");
  const expectedHours = 24 * days;
  const start = end - expectedHours * hour;
  const profile = demoHass.states["sensor.hems_plan"].attributes.steps.slice(-24);
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Amsterdam", hour: "numeric", hourCycle: "h23"
  });
  const rows = Array.from({length: expectedHours}, (_, i) => {
    const time = start + i * hour;
    const h = Number(clock.format(time));
    const day = Math.floor((expectedHours - 1 - i) / 24);
    const season = Math.cos(2 * Math.PI * day / 365);
    const sun = (0.6 + 0.4 * season) * (0.75 + 0.25 * Math.sin(day * 2));
    const ev = day % 3 === 0 && h < 3 ? 2.4 : 0;
    const grid = profile[h].load_kw * (1.1 - 0.1 * season) + ev - profile[h].solar_kw * sun;
    const spot = profile[h].spot + 0.015 * Math.sin(day) + 0.025 * (1 - season);
    return {
      start: time, hours: 1, importKwh: Math.max(grid, 0), exportKwh: Math.max(-grid, 0),
      buy: days === 365 ? null : (spot + 0.014 + 0.09) * 1.21,
      sell: days === 365 ? null : spot, spot: days === 365 ? null : spot,
    };
  });
  return {start, end, expectedHours, rows};
};
"""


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
preview.setConfig({json.dumps(config)});
const demoHass = {{states:{{"sensor.hems_plan":{state}}}, themes:{{darkMode:matchMedia("(prefers-color-scheme: dark)").matches}}}};
{history}
preview.hass = demoHass;
</script></body></html>"""


def _inline(card, *dependencies):
    """Keep local previews usable from file URLs without a network connection."""
    code = (FRONTEND / card).read_text(encoding="utf-8")
    for name in dependencies:
        encoded = b64encode((FRONTEND / name).read_bytes()).decode("ascii")
        code = code.replace(f"./{name}", f"data:text/javascript;base64,{encoded}")
    return code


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
        _inline("hems-plan-card.js", "charging-windows.mjs"),
        {"entity": "sensor.hems_plan"},
        serialized,
    )
    comparison = _page(
        "Compare",
        "hems-comparison-card",
        _inline("hems-comparison-card.mjs", "comparison.mjs", "comparison-history.mjs"),
        {
            "plan": "sensor.hems_plan",
            "tax_net": 0.09,
            "export_mode": "budget",
            "demo": True,
        },
        serialized,
        DEMO_HISTORY,
    )
    OUT.parent.mkdir(exist_ok=True)
    for path, html in ((OUT, plan), (OUT.with_name("hems-compare.html"), comparison)):
        path.write_text(html, encoding="utf-8")
        print(path)


if __name__ == "__main__":
    main()
