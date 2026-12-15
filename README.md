# HEMS for Home Assistant

HEMS plans when to use solar energy, charge or discharge a home battery, and charge an EV. It recalculates at each quarter hour using the current price and all consecutive published hours through tomorrow, in Europe/Amsterdam time.

**This release runs in shadow mode.** It creates sensors and records recommendations. It never writes to the inverter, battery, charger or heat pump. Existing controllers continue to operate independently.

![HEMS dashboard with synthetic prices and device recommendations](docs/preview.png)

## Try the dashboard offline

With Python 3.13 or 3.14 and timezone data installed, run `python -m scripts.preview` from the repository root. Open `dist/hems-preview.html` in a browser. The planner uses synthetic data for two June days, including negative import prices and a 07:00 departure. Select an interval or use the arrow keys to explore device actions. Switch to **Power** to compare solar production with household demand.

## Install

Tested with Home Assistant Core 2026.12.2. The repository uses the [HACS integration layout](https://www.hacs.xyz/docs/publish/integration/). The **Verify HEMS** workflow provides an installation ZIP and a standalone HTML preview in the successful run’s **Artifacts** section. To build the ZIP locally, run `python -m scripts.package`. It includes the integration and optional dashboard card with paths relative to the Home Assistant configuration directory.

1. Extract the installation ZIP into the Home Assistant configuration directory, or copy the complete `custom_components/hems` directory under the Home Assistant configuration directory, keeping the path `custom_components/hems/manifest.json`. Restart Home Assistant after copying the files.
2. Set up your supplier’s Home Assistant integration and [Forecast.Solar](https://www.home-assistant.io/integrations/forecast_solar/) for your installation. Enable Recorder statistics on household and charger power for demand forecasting.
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

### Electricity price entities

HEMS reads prices exclusively from Home Assistant. The supplier integration handles fetching data and applying the contract's import charges. Change the mapping under **Settings → Devices & services → HEMS → Reconfigure**. The planner, dashboard and measurement sensors stay the same when you switch suppliers.

| Setting | What to select |
| --- | --- |
| **Electricity import price** | Required. All-in electricity purchase price including tax, fees and VAT. Prefer a sensor that also carries today's and tomorrow's hourly data. |
| **Separate import price forecast** | Optional. A second entity with timestamped prices when the first sensor only reports the current rate or today's schedule. |
| **How to determine the export price** | Required. Choose one of the methods below. Only the relevant fields appear on the next screen. |

| Export method | Additional inputs |
| --- | --- |
| **Separate sensor** | Net amount received per kWh, including any export charges. Optionally select a separate timestamped export forecast. |
| **Same sensor** | No other inputs. Each row on the import entity supplies both `buy` and `sell`. |
| **Fixed** | Enter a contractual constant in €/kWh. HEMS uses it throughout the import schedule. |
| **Budget Thuis estimate** | Use the existing Budget entity and enter the energy tax excluding VAT per kWh. Optionally select the delivery-year export meter for ZonneBonus. |
| **FlexPrijsStroom** | Select a spot-price entity, indicate whether its price includes 21% VAT, and enter the contractual purchase fee excluding VAT and sale fee including VAT per kWh. This estimates marginal export rates for Dutch household contracts from 2027. |

#### Budget Energie

For [Budget Thuis Dynamic Prices](https://github.com/lvaoliveira/ha-budgetthuis-prices), select its **Current price** sensor as the import entity. Leave the separate forecast blank. HEMS uses each timestamped `price` in `raw_today` and `raw_tomorrow` exactly as supplied. Set the purchase fee in the Budget integration once. The next-hour, average, cheapest-hour and highest-price sensors are unnecessary.

Choose a separate net export sensor if available. Otherwise, **Budget Thuis estimate** derives the market price as `site_price / 1.21 - energy_tax_ex_vat`. This assumes the site's displayed price includes VAT and energy tax and excludes the personal surcharge. Update the tax setting when it changes. This calculation affects only export. A negative market price can still coincide with a positive all-in purchase price.

**ZonneBonus is opt-in.** Check [Budget's conditions](https://www.budgetthuis.nl/docs/Actievoorwaarden_ZonneBonus.pdf), including meter consent. Select a meter for total exports since the current delivery-year anniversary, counting from 1 January 2027 at the earliest. The planner adds 30% of positive market prices in eligible Dutch hours, up to €0.06/kWh, within the first 5,000 kWh of exports. It excludes the bonus if the meter is missing or the projected maximum PV surplus could exhaust the allowance in that hour. This conservative estimate can understate the final bonus. The planner never exports battery energy or discharges to increase PV exports.

#### Vattenfall

With [Vattenfall Dynamic Prices](https://github.com/MiranoVerhoef/Vattenfall-HomeAssistant), choose **Stroom All-in forecast 24 uur** as the import sensor. Its timestamped `forecast_blocks` include the current period. The text shown as its state is ignored. Alternatively the [Freshcoders integration](https://github.com/freshcoders/ha-vattenfall) exposes an electricity sensor with `hourly_prices`. Confirm that your selected import feed matches your personal all-in price.

For export, choose a net export sensor, a fixed contractual rate, or the optional FlexPrijsStroom estimate. For the latter, select **Stroom Beurs forecast 24 uur** or another hourly spot feed. Verify its VAT basis. A wholesale spot price alone does not include your selling fee. Under [FlexPrijsStroom §13.3](https://www.vattenfall.nl/media/_0vattenfall/voorwaarden/productvoorwaarden/2026_02_19/6373_005-pvw-flexprijsstroom.pdf#page=8), the 2027–2029 estimate uses the higher of the net spot price and half the sum of net spot and net purchase fee, then subtracts the gross sale fee. From 2030 the hourly minimum drops away.

Both optional estimates preview post-netting terms for dates before 2027. They retain negative hours. They exclude fixed charges, pre-2027 netting and monthly settlement, including [Budget's monthly zero floor](https://www.budgetthuis.nl/energie/maandelijks-aanpassen-variabele-tarieven). Verify these estimates against your contract before relying on them.

#### Other providers and data requirements

No special integration name or entity ID is required. HEMS accepts the following arrays of hourly records in an entity's attributes.

| Attribute | Time fields | Price fields |
| --- | --- | --- |
| `prices` | `start`, optional `end` | `buy` and `sell` together, or `price` or `value` for one side |
| `raw_today`, `raw_tomorrow` | `start`, `end` | `price`, plus `site_price` only for the Budget estimate |
| `hourly_prices` or `today_prices`, `tomorrow_prices` | `from`, `to` | `price` |
| `forecast_blocks` or `forecast` | `start`, `end` | `value` |

For example, the following is a `prices` attribute for the **Same sensor** method. Amounts are in €/kWh.

```json
[
  {"start": "2027-01-15T23:00:00+01:00", "buy": 0.21, "sell": 0.08},
  {"start": "2027-01-16T00:00:00+01:00", "buy": 0.12, "sell": -0.02}
]
```

- Use hourly ISO timestamps with UTC offsets. The two repeated autumn hours have different offsets. Sub-hourly records require upstream conversion to the contract's hourly rates.
- HEMS accepts EUR/kWh, €/kWh, ct/kWh and EUR/MWh. Row `unit` takes precedence over the entity's `unit_of_measurement`. Rows without either use EUR/kWh. A numeric current-only sensor must declare a supported unit and report in the current hour.
- Timestamped data takes precedence over a scalar. When two schedules overlap, the primary schedule wins. HEMS joins the two sides by timestamp, starts at the current hour and stops at the first missing price or the end of tomorrow. It never repeats today's rates into tomorrow.
- Price and forecast changes trigger a refresh. If a separate forecast goes offline, the plan uses the remaining matched hours and reports a warning. A missing current rate makes the plan unavailable. With only current rates, expect a single interval and limited battery scheduling.
- Upgrading from 0.1.0 preserves paired and Budget sensor selections. A previous direct web configuration needs **Reconfigure** to select a Home Assistant price entity. The old HEMS purchase surcharge is discarded.

### Optional dashboard card

If installing from a checkout, copy [hems-plan-card.js](dashboard/hems-plan-card.js) to `www/hems-plan-card.js` in the Home Assistant configuration directory before restarting. Under **Settings → Dashboards → Resources**, register `/local/hems-plan-card.js?v=0.2.0` as a JavaScript module. Enable advanced mode in your profile if Resources is hidden. In a dashboard, add a **Manual** card with the following configuration. Change the entity ID if Home Assistant assigned a different one. A wide section or panel view gives the chart more room.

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
