"""Hourly Budget Thuis prices for planning under the January 2027 terms.

The public page omits the personal purchase fee. The export valuation excludes
annual netting, even for previews before 2027. Negative hours are meaningful
because the zero floor applies to the month as a whole.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

BUDGET_URL = (
    "https://www.budgetthuis.nl/energie/klantenservice/actuele-dynamische-tarieven"
)
BONUS_LIMIT_KWH = 5_000.0
_NL = ZoneInfo("Europe/Amsterdam")
_HOUR = timedelta(hours=1)
_NEXT_DATA = re.compile(
    r"""<script\b[^>]*\bid\s*=\s*["']__NEXT_DATA__["'][^>]*>(.*?)</script>""",
    re.DOTALL | re.IGNORECASE,
)

# Local time, exclusive end. https://www.budgetthuis.nl/docs/Actievoorwaarden_ZonneBonus.pdf
_BONUS_HOURS = (
    (9, 17),
    (8, 18),
    (7, 19),
    (7, 21),
    (6, 21),
    (5, 22),
    (6, 22),
    (6, 21),
    (7, 20),
    (8, 19),
    (8, 17),
    (9, 17),
)


@dataclass(frozen=True, slots=True)
class Price:
    """UTC interval start and marginal prices in EUR/kWh for direct PV export."""

    start: datetime
    market: float
    import_price: float
    export_price: float
    bonus: float


def _utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required")
    return timestamp.astimezone(UTC)


def budget_price(
    start: datetime,
    market: float,
    *,
    fee_net: float,
    tax_net: float,
    vat: float = 0.21,
    bonus_enabled: bool = False,
    exported_kwh: float = 0.0,
) -> Price:
    """Value the next kWh given total exports so far in this delivery year.

    All input prices exclude VAT. The caller must only enable the bonus for
    eligible direct solar exports. It does not apply to battery sales.
    """
    start = _utc(start)
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in (market, fee_net, tax_net, vat, exported_kwh)
    ):
        raise ValueError("Expected finite numeric price components")
    if not 0 <= vat <= 1 or min(fee_net, tax_net, exported_kwh) < 0:
        raise ValueError("Invalid VAT fraction, purchase fee, tax or exported energy")
    local = start.astimezone(_NL)
    first, end = _BONUS_HOURS[local.month - 1]
    bonus = 0.0
    if (
        bonus_enabled
        and local.year >= 2027
        and first <= local.hour < end
        and market > 0
        and exported_kwh < BONUS_LIMIT_KWH
    ):
        bonus = 0.30 * min(market, 0.20)
    gross = (market + fee_net + tax_net) * (1 + vat)
    if not math.isfinite(gross):
        raise ValueError("Invalid import price")
    return Price(start, market, gross, market + bonus, bonus)


def _hourly_rows(html: str, today: datetime) -> dict[datetime, dict]:
    """Resolve Budget's unzoned local timestamps, preserving both autumn hours."""
    script = _NEXT_DATA.search(html)
    if script is None:
        raise ValueError("Missing Budget tariff page data")
    days = json.loads(script[1])["props"]["pageProps"]["tariffDays"]
    grouped = defaultdict(list)
    for day in days:
        for row in day["ElectricityTariffs"] or ():
            wall = datetime.fromisoformat(row["Start"])
            if not 0 <= (wall.date() - today.date()).days <= 1:
                continue
            if (
                wall.tzinfo is not None
                or wall.minute
                or wall.second
                or wall.microsecond
            ):
                raise ValueError("Expected hourly Dutch local times")
            grouped[wall].append(row)

    hours = {}
    for wall, rows in grouped.items():
        # A local timestamp has zero, one or two valid UTC instants. Reject
        # incomplete/duplicate hours instead of guessing which price applies.
        candidates = {
            wall.replace(tzinfo=_NL, fold=fold).astimezone(UTC) for fold in (0, 1)
        }
        starts = sorted(
            dt for dt in candidates if dt.astimezone(_NL).replace(tzinfo=None) == wall
        )
        if len(starts) != len(rows):
            raise ValueError(f"Ambiguous or invalid Budget hour {wall}")
        for start, row in zip(starts, rows, strict=True):
            end = (start + _HOUR).astimezone(_NL).replace(tzinfo=None)
            if datetime.fromisoformat(row["End"]) != end:
                raise ValueError(f"Invalid Budget interval ending at {row['End']}")
            hours[start] = row
    return hours


def parse_budget(
    html: str,
    now: datetime,
    *,
    fee_net: float,
    tax_net: float | None = None,
    vat: float = 0.21,
    bonus_enabled: bool = False,
    exported_kwh: float = 0.0,
) -> list[Price]:
    """Read consecutive public rates from this hour through tomorrow if published.

    The energy tax comes from each hour unless overridden. Missing prices never
    carry forward. The annual bonus entitlement is a snapshot at planning time.
    """
    hour = _utc(now).replace(minute=0, second=0, microsecond=0)
    prices = []
    try:
        hours = _hourly_rows(html, hour.astimezone(_NL))
        while hour in hours:
            row = hours[hour]
            price = budget_price(
                hour,
                row["Commodity"]["AmountNet"],
                fee_net=fee_net,
                tax_net=row["EnergyTax"]["AmountNet"] if tax_net is None else tax_net,
                vat=vat,
                bonus_enabled=bonus_enabled,
                exported_kwh=exported_kwh,
            )
            prices.append(price)
            hour += _HOUR
    except (KeyError, TypeError, OverflowError) as err:
        raise ValueError("Malformed Budget electricity tariff data") from err
    if not prices:
        raise ValueError("Budget has no price for the current hour")
    return prices


def parse_budget_sensor(
    attributes: dict,
    now: datetime,
    *,
    fee_net: float,
    tax_net: float,
    bonus_enabled: bool = False,
    exported_kwh: float = 0.0,
) -> list[Price]:
    """Read Budget Thuis Dynamic Prices without trusting its last scalar state.

    In this sensor's hourly rows, site_price includes energy tax and VAT but
    excludes the purchase surcharge. Use the same personal fee as the web path.
    """
    hour = _utc(now).replace(minute=0, second=0, microsecond=0)
    tomorrow = hour.astimezone(_NL).date() + timedelta(days=1)
    rates = {}
    try:
        for key in ("raw_today", "raw_tomorrow"):
            for row in attributes.get(key) or []:
                start = _utc(datetime.fromisoformat(row["start"]))
                if start < hour or start.astimezone(_NL).date() > tomorrow:
                    continue
                end = _utc(datetime.fromisoformat(row["end"]))
                if (
                    start in rates
                    or end - start != _HOUR
                    or start.minute
                    or start.second
                    or start.microsecond
                ):
                    raise ValueError("Expected distinct hourly Budget prices")
                # The public feed quotes prices to a fraction of a cent.
                market = round(float(row["site_price"]) / 1.21 - tax_net, 8)
                rates[start] = budget_price(
                    start,
                    market,
                    fee_net=fee_net,
                    tax_net=tax_net,
                    bonus_enabled=bonus_enabled,
                    exported_kwh=exported_kwh,
                )
    except (KeyError, TypeError, OverflowError) as err:
        raise ValueError("Missing or invalid Budget sensor tariff data") from err
    result = []
    while hour in rates:
        result.append(rates[hour])
        hour += _HOUR
    if not result:
        raise ValueError("No current hour in Budget sensor attributes")
    return result
