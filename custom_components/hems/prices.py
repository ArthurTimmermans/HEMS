"""Normalise selected Home Assistant price entities to hourly EUR/kWh.

Each source owns its contract import prices. Export valuation is explicit and
independent. No provider API, credentials, static entity IDs or web requests.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from .budget import budget_export

NL = ZoneInfo("Europe/Amsterdam")
HOUR = timedelta(hours=1)
PRICE_INPUTS = (
    "import_sensor",
    "import_forecast",
    "export_sensor",
    "export_forecast",
    "market_sensor",
)


class PriceState(Protocol):
    state: str
    attributes: Mapping[str, Any]
    last_reported: datetime


@dataclass(frozen=True, slots=True)
class Price:
    start: datetime
    import_price: float
    export_price: float
    bonus: float = 0
    spot: float | None = None  # EUR/kWh excluding VAT, before supplier adjustments


def _amount(raw, unit: str | None = None) -> float:
    """Normalise explicit units. Unlabelled hourly records default to EUR/kWh."""
    try:
        if isinstance(raw, bool):
            raise ValueError
        value = float(raw)
        if not isfinite(value):
            raise ValueError
    except (ValueError, TypeError, OverflowError) as err:
        raise ValueError("Invalid electricity price") from err
    label = str(unit or "EUR/kWh").lower().replace(" ", "").replace("€", "eur")
    if label == "eur/kwh":
        return value
    if label == "eur/mwh":
        return value / 1000
    if label in ("ct/kwh", "cent/kwh", "cents/kwh", "¢/kwh", "c/kwh"):
        return value / 100
    raise ValueError(f"Unsupported electricity price unit: {unit}")


def _timestamp(value) -> datetime:
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        if stamp.utcoffset() is None:
            raise ValueError
        stamp = stamp.astimezone(UTC)
        if stamp.minute or stamp.second or stamp.microsecond:
            raise ValueError
        return stamp
    except (ValueError, TypeError, OverflowError) as err:
        raise ValueError("Expected an hourly timestamp with a UTC offset") from err


def _records(attrs: Mapping) -> list | None:
    """Use one format per entity. Some integrations duplicate the same series."""
    for names in (
        ("raw_today", "raw_tomorrow"),
        ("hourly_prices",),
        ("forecast_blocks",),
        ("prices",),
        ("forecast",),
        ("today_prices", "tomorrow_prices"),
    ):
        if not any(key in attrs for key in names):
            continue
        rows = []
        for key in names:
            if "tomorrow" in key and attrs.get("tomorrow_valid") is False:
                continue
            values = attrs.get(key)
            if values is None:
                continue
            if not isinstance(values, (list, tuple)):
                raise ValueError(f"Expected a list in {key}")
            rows.extend(values)
        return rows
    return None


def _schedule(state: PriceState, field: str, hour: datetime) -> dict[datetime, float]:
    """Never use a stale scalar to repair a gap in an advertised schedule."""
    attrs = state.attributes
    rows = _records(attrs)
    unit = attrs.get("unit_of_measurement")
    if rows is None:
        if field not in ("import", "export", "market"):
            raise ValueError("This pricing method requires timestamped rows")
        if not unit:
            raise ValueError(
                "A current-only sensor must declare its electricity price unit"
            )
        if state.last_reported < hour:
            return {}
        return {hour: _amount(state.state, unit)}

    tomorrow = hour.astimezone(NL).date() + timedelta(days=1)
    rates = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("Expected timestamped electricity price rows")
        start = _timestamp(row.get("start", row.get("from")))
        if start < hour or start.astimezone(NL).date() > tomorrow:
            continue
        if start in rates:
            raise ValueError("Duplicate hourly electricity price")
        end = row.get("end", row.get("to"))
        if end is not None and _timestamp(end) - start != HOUR:
            raise ValueError("Only one-hour price intervals are supported")
        if field in ("import", "export", "market"):
            key = {"import": "buy", "export": "sell", "market": "market"}[field]
            raw = row.get(key, row.get("price", row.get("value")))
        else:
            raw = row.get(field)
        rates[start] = _amount(raw, row.get("unit") or unit)
    return rates


def _flex_export(stamp: datetime, spot: float, settings: Mapping) -> float:
    """Apply FlexPrijsStroom §13.3 to the spot price excluding VAT."""
    if stamp.astimezone(NL).year < 2030:
        spot = max(spot, (spot + _amount(settings["purchase_fee_net"])) / 2)
    return spot - _amount(settings["sale_fee_gross"])


def read_series(
    settings: Mapping,
    get_state: Callable[[str], PriceState | None],
    now: datetime,
    warnings: list[str],
    side: str,
    field: str,
) -> dict[datetime, float]:
    """Merge a primary sensor and optional forecast, favouring dated prices."""
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    primary = settings[f"{side}_sensor"]
    state = get_state(primary)
    if state is None or state.state in ("unavailable", "unknown"):
        raise ValueError(f"Unavailable {side} price sensor")
    rates = _schedule(state, field, hour)
    if extra := settings.get(f"{side}_forecast"):
        forecast = get_state(extra)
        if forecast is None or forecast.state in ("unavailable", "unknown"):
            message = f"Separate {side} forecast unavailable."
            if message not in warnings:
                warnings.append(message)
        else:
            if _records(forecast.attributes) is None:
                raise ValueError("A forecast must provide timestamped prices")
            future = _schedule(forecast, field, hour)
            # The primary entity owns its published hours. A dated forecast
            # outranks a scalar which may still reflect the previous hour.
            if _records(state.attributes) is None:
                rates.update(future)
            else:
                rates = future | rates
    if hour not in rates:
        raise ValueError(f"No {side} rate for the current hour")
    return rates


def entity_prices(
    settings: Mapping,
    get_state: Callable[[str], PriceState | None],
    now: datetime,
    warnings: list[str],
    exported_kwh: float = 0,
) -> list[Price]:
    """Join independently selected series by instant and stop at the first gap."""
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    mode = settings["export_mode"]

    def series(side, field):
        return read_series(settings, get_state, now, warnings, side, field)

    buys = series("import", "buy" if mode == "paired" else "import")
    if mode == "paired":
        sells = series("import", "sell")
    elif mode == "sensor":
        sells = series("export", "export")
    elif mode == "fixed":
        sells = dict.fromkeys(buys, _amount(settings["fixed_export"]))
    elif mode == "budget":
        sells = series("import", "site_price")
    elif mode == "flex":
        sells = series("market", "market")
    else:
        raise ValueError("Unknown export pricing method")

    prices = []
    while hour in buys and hour in sells:
        sell, bonus = sells[hour], 0
        spot = None
        if mode == "budget":
            spot = round(sell / 1.21 - _amount(settings["tax_net"]), 8)
            sell, bonus = budget_export(
                hour,
                spot,
                bonus_enabled="export_meter" in settings,
                exported_kwh=exported_kwh,
            )
        elif mode == "flex":
            spot = sell / 1.21 if settings["market_includes_vat"] else sell
            sell = _flex_export(hour, spot, settings)
        prices.append(Price(hour, buys[hour], sell, bonus, spot))
        hour += HOUR
    if len(prices) == 1:
        warnings.append(
            "Only the current hour has both rates. No future prices were assumed."
        )
    return prices
