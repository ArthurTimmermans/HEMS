"""Run the real planner with synthetic inputs and build a self-contained HTML preview."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.hems.budget import budget_export
from custom_components.hems.engine import NL, Config, Readings, calculate
from custom_components.hems.prices import Price

ROOT = Path(__file__).resolve().parents[1]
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
        # Simulate final supplier rates. The live integration reads these from HA.
        buy = (spot + 0.014 + 0.09) * 1.21
        sell, bonus = budget_export(start, spot, bonus_enabled=True)
        prices.append(Price(start, buy, sell, bonus))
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


def main():
    card = (ROOT / "dashboard/hems-plan-card.js").read_text()
    state = json.dumps(example(), ensure_ascii=False).replace("<", "\\u003c")
    html = f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HEMS · Plan preview</title>
<style>
  body {{ margin:0; background:#eff3f2; }}
  main {{ max-width:1100px; margin:auto; padding:clamp(8px,4vw,70px) clamp(8px,3vw,40px); }}
  @media (prefers-color-scheme:dark) {{ body {{ background:#10191b }} }}
</style>
</head><body>
<main><hems-plan-card></hems-plan-card></main>
<script type="module">
{card}
const preview = document.querySelector("hems-plan-card");
preview.setConfig({{entity:"sensor.hems_plan"}});
preview.hass = {{states:{{"sensor.hems_plan":{state}}}, themes:{{darkMode:matchMedia("(prefers-color-scheme: dark)").matches}}}};
</script></body></html>"""
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(html)
    print(OUT)


if __name__ == "__main__":
    main()
