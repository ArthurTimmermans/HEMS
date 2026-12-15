"""Optional Budget Thuis export valuation under the January 2027 terms."""

import math
from datetime import datetime
from zoneinfo import ZoneInfo

BONUS_LIMIT_KWH = 5_000.0
_NL = ZoneInfo("Europe/Amsterdam")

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


def budget_export(
    start: datetime,
    market: float,
    *,
    bonus_enabled: bool = False,
    exported_kwh: float = 0.0,
) -> tuple[float, float]:
    """Return the marginal direct solar export price and bonus in EUR/kWh.

    Count all exports so far this delivery year toward the limit. The bonus
    excludes battery sales. Keep negative hourly prices because the zero
    floor applies to the month as a whole.
    """
    if start.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required")
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in (market, exported_kwh)
    ):
        raise ValueError("Expected finite market price and exported energy")
    if exported_kwh < 0:
        raise ValueError("Exported energy must be non-negative")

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
    return market + bonus, bonus
