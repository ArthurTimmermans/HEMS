# HEMS for Home Assistant

HEMS plans when to use solar energy, charge or discharge a home battery, and charge an EV. It recalculates at each quarter hour using the current price and all consecutive published hours through tomorrow, in Europe/Amsterdam time.

**This release runs in shadow mode.** It creates sensors and records recommendations. It never writes to the inverter, battery, charger or heat pump. Existing controllers continue to operate independently.

![HEMS dashboard with synthetic prices and device recommendations](docs/preview.png)

## Try the dashboard offline

With Python 3.13 or 3.14 and timezone data installed, run `python -m scripts.preview` from the repository root. Open `dist/hems-preview.html` in a browser. The planner uses synthetic data for two June days, including negative import prices and a 07:00 departure. Select an interval or use the arrow keys to explore device actions. Switch to **Power** to compare solar production with household demand. In **Car charging**, enter a current percentage for the second example car and try different targets to see when each car could charge.

Open `dist/hems-compare.html` to try the provider calculator. Change the prices and fees, select different periods and inspect the cost breakdown. All meter readings, rates and offers in this offline example are fictional.

Open `dist/hems-savings.html` to try the historical simulation with synthetic power, prices, meter readings and an example battery cost. All three previews run locally without a Home Assistant connection.

## Install

Tested with Home Assistant Core 2026.12.2. The repository uses the [HACS integration layout](https://www.hacs.xyz/docs/publish/integration/). The **Verify HEMS** workflow provides an installation ZIP and three standalone HTML previews in the successful run’s **Artifacts** section. To build the ZIP locally, run `python -m scripts.package`. The ZIP contains the integration, all four dashboard views and their cards under `custom_components/hems`.

1. Extract the installation ZIP into the Home Assistant configuration directory, or copy the complete `custom_components/hems` directory under the Home Assistant configuration directory, keeping the path `custom_components/hems/manifest.json`. Restart Home Assistant after copying the files.
2. Set up your existing price, equipment and optional solar forecast integrations in Home Assistant. Enable Recorder statistics on household and charger power for demand forecasting.
3. Go to **Settings → Devices & services → Add integration → HEMS**. The setup forms support Dutch and English. Choose **Reconfigure** on the HEMS entry to adjust settings later.
4. Open **HEMS** in the sidebar. Check the warnings on **Plan**, compare the prices with your contract and check **Live** against your equipment.

### Built-in dashboard

When HEMS loads, it adds a read-only dashboard to Home Assistant. The dashboard and its [plan card](custom_components/hems/frontend/hems-plan-card.js) ship with the integration. No separate frontend download, resource registration or YAML configuration is needed.

- **Plan** shows the hourly price and power charts, forecast totals, expected costs, warnings and proposed device actions. It uses the Plan sensor assigned to this HEMS entry.
- **Live** shows the selected household meter, each inverter, battery level and the current import and export rates calculated by HEMS. It uses the original units and signs of the measurements. With Home Assistant History enabled, it includes 24-hour power graphs. The charger section appears only when EV power is configured. Both views distinguish observation from scheduling.
- **Compare** estimates what different electricity offers would cost for the same usage. The calculator runs in your browser. Edits are temporary and cannot change HEMS, apply a tariff or control a device.
- **Savings** replays 7, 30 or 365 completed local days. Compare what the battery appears to have saved with what a different battery and charging schedule might have saved. Temporary inputs stay in the browser.
- **Extra dashboard readings (optional)** on the first setup or reconfiguration screen adds net grid power, measured battery charge and discharge power, stored energy and tomorrow’s total solar forecast. These readings only affect the display. HEMS can find tomorrow’s energy sensor automatically for the selected Forecast.Solar installation or use a separate tomorrow forecast sensor with a Wh or kWh state.

Change devices via **Settings → Devices & services → HEMS → Reconfigure**. The dashboard follows these settings and looks up HEMS outputs in the entity registry, so another home can use different entity names. When an upstream input gets a new entity ID, select it again in HEMS. Disabling or removing HEMS removes its sidebar panel. The sensors can also run on an installation without the frontend.

**Upgrading HEMS.** Update HEMS and restart Home Assistant. The dashboard is generated from the installed version and the browser gets a new card URL whenever its contents change. Refresh an already open tab if it still shows the previous version. HEMS leaves existing dashboards, files and resources alone. If a dashboard already has the title HEMS, the new sidebar entry is **HEMS (managed)**. Its normal paths are `/hems-energy/plan`, `/hems-energy/live`, `/hems-energy/compare` and `/hems-energy/savings`. If that dashboard address is taken, HEMS chooses a free numbered suffix.

### Replay historical savings

Open **HEMS → Savings** and choose **7 days**, **30 days** or **365 days**. Each period ends at midnight today in Europe/Amsterdam. Select a bar or use the arrow keys to inspect a day or month. The refresh button reads the latest completed days. Use **Simulation settings** to try another battery efficiency or limit how long a car can stay connected. Choose **Run simulation** to recalculate without fetching the same history again.

| Figure | How to read it |
| --- | --- |
| Gross savings | Idle-battery cost at recorded charging times minus simulated grid cost. Both include import costs and export income. The simulated power flows already include conversion losses. |
| Simulated net | Gross savings less the configured wear cost per kWh supplied by the battery. |
| EV charging savings | Benefit of delaying recorded charging with the battery idle. The same charging profile must fit before a gap, the next session or midnight. The default allows up to four additional hours plugged in. Choose **Keep charging times** to remove that assumption. |
| Battery savings | Simulated net less the benefit of shifting EV charging and limiting solar output alone. |
| Solar storage | The part of battery savings attributable to storing surplus PV. HEMS compares against a second battery simulation with surplus storage disabled and identical EV timing and end charge. Counting this again would overstate the total. |
| Realised estimate | Estimated benefit of measured battery operation compared with an idle battery and unchanged household and EV demand. This is a counterfactual estimate, separate from the bill and from any effect of HEMS itself. |
| Missed savings | Simulated net minus the realised estimate, compared only on matching hours. **Ahead of replay** means the observed battery did better. |
| Period ROI and payback | Enter the installed cost to see battery-only savings as a percentage of that cost and simple payback in years. EV timing and solar curtailment are excluded. Payback uses the average of complete days only. An incomplete or seasonal period can be unrepresentative. |

**History and gaps.** Enable Recorder for gross home power, all inverter outputs, HEMS import and export prices, and any configured charger power. HEMS 0.6 adds long-term hourly statistics to the two price sensors. It can also use older retained price history. A recorded change at the hour boundary takes priority, followed by that hour’s mean and then a carried price under 24 hours old. An explicit outage or mid-hour rate change excludes the hour. Silent gaps may look like unchanged rates. Statistics cannot recover prices from before installation or after deletion. A 365-day request can therefore have much less than a year of coverage.

**Simulation limits.** The browser reads history in monthly batches. It uses recorded solar production and household power with the benefit of hindsight, including 23- and 25-hour days. It evaluates a delayed EV schedule and the recorded schedule, then keeps the better result after optimising battery use. Each contiguous run within a day must return to its starting charge, estimated from the previous hour's mean or the reserve. Missing required inputs split the run. The replay uses the current configured battery and grid limits, without reconstructing past limit changes. It cannot infer unrecorded solar potential, actual plug-in availability or a particular car's identity from shared charger power.

**Measured operation.** Select separate AC battery charge and discharge power under **Extra dashboard readings** for realised and missed estimates. A run needs both readings throughout. HEMS compares the cost of hourly net grid energy with and without those flows. It uses Home Assistant Energy import and export meters when available, otherwise household and solar power plus measured battery flows. It deducts wear and prices changes in stored energy at the mean non-negative import rate. The replacement energy equals discharged kWh divided by configured round-trip efficiency minus charged kWh. This estimate stays fixed when testing a different efficiency. Hourly averages can hide short peaks and simultaneous import and export.

**Battery assumptions.** The simulation starts with the efficiency configured in HEMS. The Marstek examples use [82.5%](https://thuisbatterijgids.net/thuisbatterij/marstek-venus-e-gen-3-0/), [83%](https://www.eerlijkoverthuisbatterijen.nl/kennisbank/marstek-venus-e-3-0/) or [77% at 200 W](https://tweakers.net/reviews/15302/marstek-venus-e-30-thuisbatterij-platte-thuisbatterij-voor-klein-prijsje.html). Each scenario uses a constant cycle efficiency across the replay. A one-way inverter rating would count part of the losses twice. **Extra standby** defaults to zero. Enter watts only for an additional idle load outside your readings and efficiency. For example, 10 W over 1,000 idle hours adds 10 kWh. Return estimates price this load only in idle hours at the incremental cost of imports or lost export income. It leaves the dispatch and savings comparison unchanged.

### Compare electricity offers

1. Choose a usage period in **HEMS → Compare**. Select the **Reference** row to enter your current contract's monthly fees and yearly credit. Zero omits that item.
2. Select **New offer** and choose its tariff. Enter prices in cents per kWh and standing fees and discounts in euros. Use your own contract or quote. HEMS does not fetch personal offers. **Add offer** lets you compare up to six contracts including the reference.
3. Check how many hours were priced. Offers are sorted by estimated cost. Select one to see its cost components, usage-weighted rates and, for fixed offers with grid imports, the import rate that would match the reference.

| Period | Usage and prices |
| --- | --- |
| Plan | Reuses the current schedule and the remaining fraction of the first hour. Every offer sees the same grid flows. The calculator does not reschedule the battery or EV. It excludes wear and changes in stored energy, so the total can differ from Plan. |
| 7 or 30 days | Reads separate grid import and export meters from Home Assistant Energy for completed Amsterdam days. Requires cumulative Recorder statistics. Hourly tariffs also need the relevant HEMS sensor history. |
| Annual | Enter grid imports and exports yourself or choose **Load 365 days**. Only complete meter history replaces your entries. Enter fixed rates or separate import and export averages weighted by the kWh in each hour. This mode does not extrapolate a few days of dynamic prices. |

Use grid energy bought and sold, in kWh. Adding gross solar production or EV charging again would double count energy. **HEMS rates** uses the configured all-in purchase price and export payment. **Fixed price** takes the two rates directly. **HEMS rates + differences** adds a signed amount to each rate. A positive export difference increases income. A negative net export rate means you pay to export.

**Budget Thuis Dynamic** and **Vattenfall FlexPrijsStroom** estimate post-netting prices from the same hourly market series. The **Net spot price** sensor and plan steps provide that series only when the Budget or Flex export method is configured. Its history starts after installation. Enter the purchase fee and shared energy tax excluding VAT. The calculator adds 21% VAT to the sum of those amounts and net spot for imports. Enter the Flex sale fee including VAT. See [Budget's contract terms](https://www.budgetthuis.nl/docs/productvoorwaarden_dynamisch_contract.pdf) and [FlexPrijsStroom §13.3](https://www.vattenfall.nl/media/_0vattenfall/voorwaarden/productvoorwaarden/2026_02_19/6373_005-pvw-flexprijsstroom.pdf#page=8) for how exports are valued.

**Coverage and limits.** Every ranked offer uses the same hours. Missing meter intervals and identified price gaps are excluded. History carries a price forward until a change or an unavailable state, so a silent Recorder outage can look like an unchanged rate. Short retention can reduce coverage. An offer with no usable prices is excluded. Standing fees including any fixed feed-in costs and yearly credits are prorated over 8,760 hours. The estimates omit common grid charges, tax credits, pre-2027 netting and monthly settlement floors. The supplier templates omit additional bonuses. The HEMS reference retains adjustments already in its rates. Check your contract against a representative period before drawing conclusions.

### Equipment and forecast entities

Choose the entities that represent each physical quantity under **Settings → Devices & services → HEMS → Reconfigure**. Check their raw states, units and attributes in **Developer tools → States**. The brand and entity IDs can differ on every installation. HEMS reads these inputs and never changes their values.

| Input | When needed | What to select |
| --- | --- | --- |
| Household consumption | Required | Gross household power in W or kW, including EV charging and excluding battery charging. A P1 net grid reading alone cannot measure this. |
| Solar AC output | Required | One total or several non-overlapping measured inverter outputs in W or kW. HEMS adds them. Enable the negative generation option if all selected sensors report production as negative. |
| Battery charge or remaining energy | Required | State of charge in % or energy currently stored in Wh or kWh. For energy, enter the matching full capacity in the planning limits. |
| Solar forecast | Choose a source | A forecast sensor for today or both days, an existing Forecast.Solar installation, or live readings only. See below. |
| Battery charge and discharge limits | Optional, independently | A sensor, number or input number in W or kW for each available power **limit**. A measured flow is unsuitable. Each limit can only lower its configured maximum. |
| EV charging power | Optional for observation, required for scheduling | Actual charging power in W or kW. The sensor must report zero when idle. An unavailable reading makes the plan unavailable. HEMS subtracts it from household demand history and blocks battery discharge during measured charging. |
| EV charging request | Required for scheduling | A binary sensor, sensor, select, input select or input boolean. Choose which raw states mean the vehicle needs energy. |
| EV energy | Choose one for scheduling | A session meter in Wh or kWh **or** the remaining AC energy needed in Wh or kWh. The latter also accepts a number or input number. |

For a Solis, Marstek Venus E3 and Zaptec Go 2 installation, for example, select the inverter’s total AC output, the battery’s charge percentage, and the charger’s actual power, mode and current session energy. When switching integrations, replace the relevant selections and verify the units. A Home Assistant template sensor can adapt a different sign convention, unit or forecast structure.

**Planning limits.** Confirm the example values for the installation. The defaults assume 5.12 kWh capacity, a 10% reserve, 0.8 kW maximum charge and discharge, 90% round-trip efficiency, €0.03 wear per discharged kWh and an 11 kW symmetric net grid limit. Disable simulated curtailment if the inverter cannot limit production. HEMS applies each selected battery limit to the planning window until the next update. If a selected limit becomes unavailable or invalid, the plan blocks that direction and displays a warning.

#### Solar forecast

- **Home Assistant forecast sensor** reads a timestamped series from an existing sensor. For [Solcast](https://github.com/BJReplay/ha-solcast-solar), select the daily sensors for today and tomorrow with `detailedHourly` or `detailedForecast` enabled. Leave the second selector empty if one sensor has both days. The primary series wins when hours overlap. A daily kWh total alone cannot supply an hourly forecast.
- **Forecast.Solar** uses the existing integration's [hourly forecast action](https://www.home-assistant.io/actions/forecast_solar.get_forecast/). HEMS calls this action only when you choose this option.
- **Live readings only** uses measured production for the rest of the current hour and assumes zero production afterwards. This limits planning for tomorrow.

Leave **Forecast attribute** blank for automatic detection. HEMS tries `wh_period` (Wh), `watts` (W), `detailedHourly` and `detailedForecast` (rows with `period_start` and `pv_estimate` in kW), then `forecast`. Enter a different attribute name for a custom series. Both sensors share the attribute and unit settings.

For a generic series, select W or kW for average power, Wh or kWh for interval energy. Use a map from ISO start timestamps to numbers, or rows like these in the selected attribute. The following example uses kW.

```json
[
  {"start": "2027-01-15T11:00:00+01:00", "value": 1.8},
  {"start": "2027-01-15T12:00:00+01:00", "value": 2.4}
]
```

Use regular intervals of one hour or less, aligned to the hour. HEMS averages power and sums energy within each hour. Include UTC offsets to distinguish both autumn hours. Timestamps without an offset use Amsterdam time and skip ambiguous or nonexistent times. Missing future hours contribute zero solar power.

#### Daily charging advice for two cars

Open **Settings → Devices & services → HEMS → Reconfigure**. On the first screen expand **Car 1** or **Car 2**. Each optional profile adds a card under **Plan → Car charging**. This works with the charger in observation mode. It never sets a charge limit, wakes a vehicle, starts or stops charging, or changes the household schedule.

| Profile input | What to use |
| --- | --- |
| Current charge | The car's battery percentage. Without a sensor, enter the current percentage directly on Plan. A reading over one hour old gets a warning. A reading over 24 hours old requires manual entry. |
| Charge limit | An optional percentage sensor or number. Otherwise HEMS uses the profile target, initially 80%. Set it to the target you want to compare. |
| Usable capacity | HEMS prefers a full usable capacity sensor in Wh or kWh, then a reliable estimate from charging history, then the manual profile value. Use usable capacity at 100% charge. Gross pack size and current stored energy can differ from this value. |
| Energy added | Optional session or lifetime counter specific to this car. For a car reporting energy added to its battery, leave **Energy measured at the charger** off. Enable it for a dedicated AC meter so HEMS accounts for losses. Avoid using a shared charger's session meter to identify a car. |
| Power and efficiency | Enter the lower of the car and charger AC ratings, and the estimated percentage of charger energy that reaches the pack. Initial assumptions are 11 kW and 90%. Any lower configured EV scheduling power limit also applies. |

For example, pair Tesla Fleet's **Battery level** with **Charge energy added** and **Charge limit**. For a car without live telemetry, set a name and usable capacity. Enter its level in Plan when you want advice. **Try different levels** changes the current percentage, target or capacity only in the open card. **Reset** returns to the latest readings. No edits are sent to Home Assistant.

**Learning capacity.** Once per hour HEMS checks up to 30 days of retained Recorder state changes for each selected pair. It matches readings within five minutes and uses at least three pairs spanning 15 percentage points or more per session. A large meter reset or two hours without changes separates sessions. Gaps, decreases in charge and inconsistent samples interrupt the measurement. HEMS divides the energy added to the battery by the fraction of charge gained. It uses the median of a consistent majority of at least two sessions agreeing within 10%. The card shows the source and supporting session count. Keep a manual fallback if Recorder retains only a few sessions.

**Choosing a time.** Each car and day is an independent alternative starting at the same current charge. The browser finds a continuous window within published Amsterdam tariff hours, including partial hours. It prioritises reaching the target, then lowest incremental cost, then the earliest start. The estimate accounts for household demand, lost solar export income, planned solar output and home battery charging. It removes any existing EV demand from the comparison and assumes no home battery discharge while charging. Power can fall below the configured maximum to stay within the grid limit.

If a full charge will not fit, the card shows the largest feasible top-up and remaining shortfall. Costs assume the car is available for that window. The two cars can have overlapping suggestions on a shared charger. Each day starts fresh and stops at midnight. The advice does not model charging taper, a departure deadline or an overnight session. Use the separate EV schedule below for a departure-based household plan.

#### EV scheduling

Leave the EV inputs empty for a home without a charger. Select only power for observation. For scheduling, also choose the charging request and exactly one energy source.

- **Energy delivered this session** needs a counter that resets on each connection. Set a target in AC kWh per session. A 15 kWh target with 4 kWh already delivered leaves 11 kWh to plan. Set the target to zero to disable scheduling.
- **Energy still needed** supplies the remaining amount directly. It replaces the fixed session target. The source must decrease as charging progresses.

On the EV planning screen select or enter the exact, case-sensitive states that indicate a request to charge, including active charging. For example, choose `connected_requesting` and `connected_charging` for a charger using those states. Binary inputs default to `on`. Other known states are idle. An unavailable request during scheduling makes the plan unavailable. Set maximum charging power and the next daily departure in Amsterdam time.

Upgrading from 0.2.0 preserves the selected inverter, battery, Forecast.Solar entry, charger and price mappings. Use **Reconfigure** to switch sources. Changing the charging request entity clears the old state choices.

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

### Using the card on another dashboard

While HEMS is loaded you can also add a **Manual** card to another dashboard. Use the actual Plan entity ID shown under **Settings → Devices & services → HEMS**. A wide section or panel view gives the chart more room. Existing `custom:hems-plan-card` cards remain compatible. The managed dashboard uses its own element name so an older manual resource cannot replace its card.

```yaml
type: custom:hems-managed-plan-card
entity: sensor.hems_plan
```

## Reading a plan

- **Plan** gives the current recommendation. Its `steps` attribute contains the full schedule. Times include a Dutch UTC offset. The first interval covers only the rest of the current hour. The remaining intervals follow actual elapsed hours, including daylight-saving changes. The card displays estimates across the entire shown window.
- **Import price** and **Export price** are the marginal €/kWh rates. **Planned battery power** is positive while charging. **Planned grid power** is positive while importing. **Expected solar power** is available PV before curtailment. **Planned solar power** is the proposed output.
- **Projected savings** compares this plan with leaving the battery idle and charging the same EV energy as early as feasible. Expand **How savings are calculated** for gross and net savings, wear, energy stored and delivered, EV timing, incremental solar storage benefit and any change in stored energy. Sub-cent results use extra precision. Independent charging suggestions for the car profiles stay outside this figure. Forecasts overlap on each refresh. Never sum them as realised savings.
- **Unscheduled EV energy** reports demand the plan cannot meet in the priced window. The separate `deferred_kwh` attribute shows energy provisionally left for unpriced hours before departure, limited by estimated grid headroom. Once prices arrive the planner recalculates.
- Home Assistant Recorder can retain the decision and numeric sensor history. The integration excludes the large `steps` attribute from Recorder and emits a summary at INFO level.

## Planning and limitations

HEMS builds a 28-day average for each local hour from Recorder's hourly means. When an EV power sensor is selected, it pairs the household and charger readings by timestamp. Missing hours use typical demand or a live reading on a cold start. Live demand and PV correct up to the next 15 minutes within the current hour. Missing future solar falls back to zero. Missing current prices, stale household or battery readings, and infeasible plans make recommendations unavailable. Inverter readings older than 30 minutes are rejected during daylight. At night the planner can substitute zero with a warning.

A bounded dynamic program jointly searches battery energy and delivered EV energy. It prioritises meeting the scheduled EV target, returning to the starting battery level and then minimising cost. If the grid constraint prevents restoring the original charge, the estimate accounts for the storage change at the average nonnegative import price including charging losses. Battery discharge is blocked during planned charging and during measured charging in the current interval. Changes to price and forecast entities, battery limits, EV request or energy, and starting or stopping a charge trigger a refresh.

Power values are approximate interval averages. They do not model per-phase limits, switching delays or minimum charger current. They must not be used directly as hardware setpoints. Equipment control and Viessmann heat-pump scheduling are outside this release. Heat-pump demand currently contributes to the household forecast.

## Development

Use Python 3.14 for the Home Assistant tests. From a virtual environment run the following commands.

```sh
python -m pip install -r requirements-dev.txt
ruff check .
ruff format --check .
python -m pytest -q
node --check custom_components/hems/frontend/hems-plan-card.js
node --check custom_components/hems/frontend/hems-comparison-card.mjs
node --check custom_components/hems/frontend/hems-savings-card.mjs
node --test tests/*.test.mjs
python -m scripts.preview
python -m scripts.package
```

The tests use synthetic data, start an isolated Home Assistant core for configuration and sensor tests, and prevent outbound connections in the lifecycle tests. The planner and preview need only the Python standard library.
