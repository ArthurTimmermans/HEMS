# HEMS for Home Assistant

HEMS plans when to use solar energy, charge or discharge a home battery, and charge an EV. It recalculates at each quarter hour using the current price and all consecutive published hours through tomorrow, in Europe/Amsterdam time.

**This release runs in shadow mode.** It creates sensors and records recommendations. It never writes to the inverter, battery, charger or heat pump. Existing controllers continue to operate independently.

![HEMS dashboard with synthetic prices and device recommendations](docs/preview.png)

## Try the dashboard offline

With Python 3.13 or 3.14 and timezone data installed, run `python -m scripts.preview` from the repository root. Open `dist/hems-preview.html` in a browser. The planner uses synthetic data for two June days, including negative import prices and a 07:00 departure. Select an interval or use the arrow keys to explore device actions. Switch to **Power** to compare solar production with household demand.

## Install

Tested with Home Assistant Core 2026.12.2. The repository uses the [HACS integration layout](https://www.hacs.xyz/docs/publish/integration/). The **Verify HEMS** workflow provides an installation ZIP and a standalone HTML preview in the successful run’s **Artifacts** section. To build the ZIP locally, run `python -m scripts.package`. It includes the integration and optional dashboard card with paths relative to the Home Assistant configuration directory.

1. Extract the installation ZIP into the Home Assistant configuration directory, or copy the complete `custom_components/hems` directory under the Home Assistant configuration directory, keeping the path `custom_components/hems/manifest.json`. Restart Home Assistant after copying the files.
2. Configure [Forecast.Solar](https://www.home-assistant.io/integrations/forecast_solar/) for your installation. Enable Recorder statistics on household and charger power for demand forecasting.
3. Go to **Settings → Devices & services → Add integration → HEMS**. The setup forms support Dutch and English. Choose **Reconfigure** on the HEMS entry to adjust settings later.
4. Check the Plan sensor, its warnings, import and export prices against your contract, and forecast values against the device sensors. The optional card below displays the same data.

### Measurements

| Field | What to select |
| --- | --- |
| Household consumption | Gross household power in W or kW, including the car and excluding battery charging. An example is Omnibattery household consumption. A signed P1 grid reading alone cannot measure this. |
| Solar AC output | Measured Solis AC output total power in W or kW. Use the actual inverter reading. |
| Battery charge | Marstek Venus E3 battery state of charge in percent. |
| Forecast | Your Forecast.Solar entry. HEMS requests the [hourly forecast](https://www.home-assistant.io/actions/forecast_solar.get_forecast/) and consumes the interval Wh values. |
| EV power | Zaptec charging power in W or kW. Select this even for observation only. HEMS subtracts it from household demand history and blocks battery discharge during measured charging. |
| Charger mode | Zaptec charger mode or a binary sensor indicating an active charging request. |
| Session energy | Zaptec current session total in Wh or kWh. Verify that it resets for each connection. A lifetime meter or the last completed session would give the wrong target. |

EV scheduling is optional. Leave the session target at zero for observation only. With all three EV inputs selected, set a target in **AC kWh per session**, maximum charging power and the next daily departure time. The plan subtracts energy already delivered and schedules only in `connected_requesting`, `connected_charging` or binary `on`. The timer uses Amsterdam time and rolls over at the selected time. A finished or disconnected vehicle has no new demand.

Confirm the example values for the actual installation. The defaults assume 5.12 kWh capacity, a 10% reserve, 0.8 kW maximum charge and discharge, 90% round-trip efficiency, €0.03 wear per discharged kWh and an 11 kW symmetric net grid limit. Disable simulated curtailment if the inverter cannot limit production.

### Tariffs from January 2027

For Budget Energie, leave **Alternative hourly price sensor** blank. Enter the personal electricity purchase surcharge, excluding VAT, in €/kWh. Choose one Budget source.

- **Public page** — leave the Budget sensor blank. The integration reads [Budget's hourly table](https://www.budgetthuis.nl/energie/klantenservice/actuele-dynamische-tarieven). It uses each hour's market price and energy tax. Leave the tax override blank to follow the published tax. This feed uses embedded page data and may change. Cached prices remain usable for up to 24 hours only if they explicitly cover the current hour.
- **Budget Thuis Dynamic Prices** — choose its Current price sensor and enter the applicable energy tax excluding VAT. HEMS reads `raw_today` and `raw_tomorrow` and matches timestamped intervals. It derives the market price from `site_price / 1.21 - tax`. The selected sensor must expose this page price including VAT and tax but excluding the personal surcharge. Update the tax setting when it changes. This option makes no separate request to Budget.

Both use [Budget's import pricing](https://www.budgetthuis.nl/energie/klantenservice/dynamische-tarieven) of (market + purchase fee + energy tax) × 1.21. Export uses the hourly market price plus any eligible solar bonus. A negative market price can still mean a positive import price. The model preserves negative export rates because the [zero floor applies to the whole month](https://www.budgetthuis.nl/energie/maandelijks-aanpassen-variabele-tarieven). It estimates marginal cost, excluding monthly settlement, pre-2027 netting and fixed charges. Runs before January 2027 preview the post-netting model with the bonus disabled.

**ZonneBonus is opt-in.** Check [Budget's conditions](https://www.budgetthuis.nl/docs/Actievoorwaarden_ZonneBonus.pdf), including meter consent. Select a meter for total exports since the current delivery-year anniversary, counting from 1 January 2027 at the earliest. The planner adds 30% of positive market prices in eligible Dutch hours, up to €0.06/kWh, within the first 5,000 kWh of exports. It excludes the bonus if the meter is missing or the projected maximum PV surplus could exhaust the allowance in that hour. This conservative estimate can understate the final bonus. The planner never exports battery energy or discharges to increase PV exports.

For another supplier, choose **Alternative hourly price sensor** on the first screen. This skips the Budget step. The sensor must have a `prices` attribute with an array of final EUR/kWh rates, one per hour, including an explicit UTC offset. For example, a single hour could be represented as follows.

```json
[{"start":"2027-01-15T13:00:00+01:00","buy":0.21,"sell":0.08}]
```

### Optional dashboard card

If installing from a checkout, copy [hems-plan-card.js](dashboard/hems-plan-card.js) to `www/hems-plan-card.js` in the Home Assistant configuration directory before restarting. Under **Settings → Dashboards → Resources**, register `/local/hems-plan-card.js?v=0.1.0` as a JavaScript module. Enable advanced mode in your profile if Resources is hidden. In a dashboard, add a **Manual** card with the following configuration. Change the entity ID if Home Assistant assigned a different one. A wide section or panel view gives the chart more room.

```yaml
type: custom:hems-plan-card
entity: sensor.hems_plan
```

## Reading a plan

- **Plan** gives the current recommendation. Its `steps` attribute contains the full schedule. Times include a Dutch UTC offset. The first interval covers only the rest of the current hour. The remaining intervals follow actual elapsed hours, including daylight-saving changes. The card displays estimates across the entire shown window.
- **Import price** and **Export price** are the marginal €/kWh rates. **Planned battery power** is positive while charging. **Planned grid power** is positive while importing. **Expected solar power** is available PV before curtailment. **Planned solar power** is the proposed output.
- **Projected savings** compares this plan with leaving the battery idle and charging the same EV energy as early as feasible. The plan includes wear and battery losses. Forecasts overlap on each refresh. Never sum them as realised savings.
- **Unscheduled EV energy** reports demand the plan cannot meet in the priced window. The separate `deferred_kwh` attribute shows energy provisionally left for unpriced hours before departure, limited by estimated grid headroom. Once prices arrive the planner recalculates.
- Home Assistant Recorder can retain the decision and numeric sensor history. The integration excludes the large `steps` attribute from Recorder and emits a summary at INFO level.

## Planning and limitations

HEMS builds a 28-day average for each local hour from Recorder's hourly means. When an EV power sensor is selected, it pairs the household and charger readings by timestamp. Missing hours use typical demand or a live reading on a cold start. Live demand and PV correct up to the next 15 minutes within the current hour. Missing future solar falls back to zero. Missing current prices, stale household or battery readings, and infeasible plans make recommendations unavailable. Inverter readings older than 30 minutes are rejected during daylight. At night the planner can substitute zero with a warning.

A bounded dynamic program jointly searches battery energy and delivered EV energy. It prioritises meeting the scheduled EV target, returning to the starting battery level and then minimising cost. If the grid constraint prevents restoring the original charge, the estimate accounts for the storage change at the average nonnegative import price including charging losses. Battery discharge is blocked during planned charging and during measured charging in the current interval. Starting or stopping a charge and changes to a selected price sensor trigger a refresh.

Power values are approximate interval averages. They do not model per-phase limits, switching delays or minimum charger current. They must not be used directly as hardware setpoints. Actual equipment control, realised savings and Viessmann heat-pump scheduling are outside this release. Heat-pump demand currently contributes to the household forecast.

## Development

Use Python 3.14 for the Home Assistant tests. From a virtual environment run the following commands.

```sh
python -m pip install -r requirements-dev.txt
ruff check .
ruff format --check .
python -m pytest -q
node --check dashboard/hems-plan-card.js
python -m scripts.preview
```

The tests use synthetic data, start an isolated Home Assistant core for configuration and sensor tests, and prevent outbound connections in the lifecycle tests. The planner and preview need only the Python standard library.
