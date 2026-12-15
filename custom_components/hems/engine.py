"""Convert readings and price horizons into a supplier-independent shadow plan."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import UTC, datetime, time, timedelta
from math import ceil, isfinite
from zoneinfo import ZoneInfo

from .budget import BONUS_LIMIT_KWH, Price
from .forecast import forecast, load_profile
from .planner import EV, Config, Plan, Slot, Step, plan

NL = ZoneInfo("Europe/Amsterdam")
HOUR = timedelta(hours=1)


@dataclass(frozen=True)
class Readings:
    load_kw: float  # gross home consumption, including EV but excluding battery
    solar_kw: float
    soc_pct: float
    ev_kw: float = 0.0
    connected: bool = False
    session_kwh: float = 0.0


def sensor_prices(rows: list[dict], now: datetime) -> list[Price]:
    """Accept an alternative supplier's final hourly buy/sell prices in EUR/kWh."""
    start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    tomorrow = start.astimezone(NL).date() + timedelta(days=1)
    rates = {}
    try:
        for row in rows:
            stamp = datetime.fromisoformat(row["start"])
            if (
                stamp.utcoffset() is None
                or stamp.minute
                or stamp.second
                or stamp.microsecond
            ):
                raise ValueError("Expected offset-aware hourly price timestamps")
            stamp = stamp.astimezone(UTC)
            if stamp < start or stamp.astimezone(NL).date() > tomorrow:
                continue
            buy, sell = float(row["buy"]), float(row["sell"])
            if stamp in rates or not isfinite(buy) or not isfinite(sell):
                raise ValueError("Duplicate or invalid price")
            rates[stamp] = Price(stamp, sell, buy, sell, 0)
    except (TypeError, KeyError, OverflowError) as err:
        raise ValueError("Missing or malformed hourly prices") from err
    result = []
    while start in rates:
        result.append(rates[start])
        start += HOUR
    if not result:
        raise ValueError("No current hourly price")
    return result


def household_history(
    rows: dict, load: str, ev: str | None, now: datetime
) -> dict[int, float]:
    """Recorder returns UTC epoch seconds and hourly means in requested kW."""

    def series(key):
        return {
            r["start"]: r["mean"]
            for r in rows.get(key, [])
            if r.get("mean") is not None
        }

    car = series(ev) if ev else {}
    samples = [
        (datetime.fromtimestamp(start, UTC), max(0, kw - car.get(start, 0)))
        for start, kw in series(load).items()
        if not ev or start in car
    ]
    return load_profile(samples, now)


def next_departure(now: datetime, clock: str) -> datetime:
    """Next Dutch local departure. Take the earlier fold and skip spring gaps."""
    today = now.astimezone(NL).date()
    for day in (today, today + timedelta(days=1)):
        wall = datetime.combine(day, time.fromisoformat(clock))
        # Advance a nonexistent departure to the first real minute after the gap.
        for _ in range(61):
            utc = wall.replace(tzinfo=NL).astimezone(UTC)
            if utc.astimezone(NL).replace(tzinfo=None) == wall:
                if utc > now:
                    return utc
                break
            wall += timedelta(minutes=1)
    raise ValueError("Invalid departure time")


def headline(step: Step) -> str:
    """Summarise the first recommended interval."""
    actions = []
    if step.pv_kw < step.slot.solar_kw - 0.001:
        actions.append("limit solar output")
    if step.battery_kw > 0.001:
        actions.append(
            "charge the battery and EV" if step.ev_kw > 0.001 else "charge the battery"
        )
    elif step.battery_kw < -0.001:
        actions.append("power the home from the battery")
    elif step.ev_kw > 0.001:
        actions.append("charge the EV")
    if not actions:
        return (
            "Export surplus solar power"
            if step.grid_kw < -0.001
            else "Keep the battery idle"
        )
    text = " and ".join(actions)
    return text[0].upper() + text[1:]


def describe(
    result: Plan, readings: Readings, warnings: list[str], mode="shadow"
) -> dict:
    """JSON-friendly view shared by the HA plan sensor and offline preview."""

    def item(s: Step) -> dict:
        return {
            "start": s.slot.start.astimezone(NL).isoformat(timespec="seconds"),
            "hours": round(s.slot.hours, 6),
            "buy": round(s.slot.buy, 6),
            "sell": round(s.slot.sell, 6),
            "solar_kw": round(s.slot.solar_kw, 4),
            "load_kw": round(s.slot.load_kw, 4),
            "pv_kw": round(s.pv_kw, 4),
            "ev_kw": round(s.ev_kw, 4),
            "battery_kw": round(s.battery_kw, 4),
            "grid_kw": round(s.grid_kw, 4),
            "soc_pct": round(s.soc_pct, 2),
            "cost": round(s.cost, 5),
        }

    steps = [item(s) for s in result.steps]
    return {
        "mode": mode,
        "updated": steps[0]["start"],
        "soc_pct": readings.soc_pct,
        "cost": round(result.cost, 5),
        "baseline": round(result.baseline, 5),
        "terminal_adjustment": round(result.terminal_adjustment, 5),
        "unmet_kwh": round(result.unmet_kwh, 3),
        "warnings": warnings,
        "steps": steps,
    }


def calculate(
    settings: dict,
    now: datetime,
    prices: list[Price],
    readings: Readings,
    history: dict[int, float],
    solar: dict[datetime, float],
    warnings: list[str],
    exported_kwh: float = 0,
) -> tuple[str, dict]:
    """Replan over only the contiguous part of the published price window."""
    now = now.astimezone(UTC)
    first = now.replace(minute=0, second=0, microsecond=0)
    if not prices or prices[0].start != first:
        raise ValueError("No price for the current hour")
    end = prices[-1].start + HOUR
    today = now.astimezone(NL).date()
    if prices[-1].start.astimezone(NL).date() == today:
        warnings.append("Tomorrow’s prices are not available yet.")
    if end.astimezone(NL).hour != 0:
        warnings.append(
            "Price coverage ends early. The plan stops at the first missing hour."
        )
    if len(history) < 24:
        warnings.append(
            "Incomplete load history. Missing hours use typical or current demand."
        )
    if not any(t >= first and t < end for t in solar):
        warnings.append(
            "No solar forecast in this window. Future production assumed zero."
        )
    elif any(
        p.start not in solar and 10 <= p.start.astimezone(NL).hour < 15 for p in prices
    ):
        warnings.append("Gaps in the daytime solar forecast are treated as zero.")

    config = Config(**{f.name: settings[f.name] for f in fields(Config)})
    current_load = max(0.0, readings.load_kw - readings.ev_kw)
    estimates = forecast(
        [p.start for p in prices], now, history, solar, current_load, readings.solar_kw
    )
    ev = None
    deferred = 0.0
    if readings.connected and settings["ev_target"] > readings.session_kwh:
        departure = next_departure(now, settings["ready_by"])
        energy = settings["ev_target"] - readings.session_kwh
        if departure > end:
            # Do not front-load the whole session just because tomorrow is unpublished.
            future = [end + i * HOUR for i in range(ceil((departure - end) / HOUR))]
            future_power = forecast(
                future, now, history, solar, current_load, readings.solar_kw
            )
            possible = sum(
                min(settings["ev_max_kw"], max(0, config.grid_kw + pv - load))
                * min(1.0, (departure - start) / HOUR)
                for start, (load, pv) in zip(future, future_power, strict=True)
            )
            deferred = min(energy, possible)
            energy -= deferred
            warnings.append(
                f"Departure is beyond known prices. Recheck {deferred:.1f} kWh later."
            )
        if energy > 0:
            ev = EV(energy, departure, settings["ev_max_kw"])
    if readings.ev_kw > 0 and not ev:
        warnings.append(
            "EV is charging outside the plan. Battery discharge is blocked now."
        )

    # Before solving, bound the most that could be exported by *all* PV across
    # the horizon. Disable the marginal bonus past this bound to avoid exceeding
    # the remaining annual entitlement regardless of dispatch.
    remaining = max(0.0, BONUS_LIMIT_KWH - exported_kwh)
    capped = False
    slots = []
    for price, (load, pv) in zip(prices, estimates, strict=True):
        start = max(price.start, now)
        hours = (price.start + HOUR - start) / HOUR
        if start == now and readings.ev_kw > 0 and not ev:
            load += readings.ev_kw
        if start.astimezone(NL).year >= 2027:
            remaining -= max(0.0, pv - load) * hours
        sell = price.export_price
        if price.bonus and remaining < 0:
            capped = True
            sell -= price.bonus
        slots.append(
            Slot(
                start,
                hours,
                price.import_price,
                sell,
                pv,
                load,
                discharge_blocked=start == now and readings.ev_kw > 0,
            )
        )
    if capped:
        warnings.append(
            "ZonneBonus excluded where projected exports could exceed the annual cap."
        )
    result = plan(slots, readings.soc_pct, config, ev)
    if result.unmet_kwh > 0.001:
        warnings.append(
            f"EV target short by {result.unmet_kwh:.1f} kWh within the priced window."
        )
    snapshot = describe(result, readings, warnings)
    snapshot["deferred_kwh"] = round(deferred, 3)
    return headline(result.steps[0]), snapshot
