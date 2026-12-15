"""Hourly household and PV forecasts. All powers are AC kW."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import isfinite
from statistics import fmean, median
from zoneinfo import ZoneInfo

_LOCAL = ZoneInfo("Europe/Amsterdam")
_HOUR = timedelta(hours=1)
_NATIVE_UNITS = {
    "wh_period": "Wh",
    "watts": "W",
    "detailedHourly": "kW",
    "detailedForecast": "kW",
}


def _utc(stamp: datetime) -> datetime:
    if stamp.utcoffset() is None:
        raise ValueError("An offset-aware timestamp is required")
    return stamp.astimezone(UTC)


def _hour(stamp: datetime) -> datetime:
    return _utc(stamp).replace(minute=0, second=0, microsecond=0)


def _power(value: object) -> float | None:
    """Keep outages distinct from measured zeroes."""
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if isfinite(number) and number >= 0 else None


def load_profile(
    samples: list[tuple[datetime, float]], now: datetime
) -> dict[int, float]:
    """Time-weight past household power by Dutch clock hour.

    Inputs can be recorder state changes or hourly mean values keyed by
    interval start. Only use completed hours. Hold a sample until the next
    reading for at most one hour, so recorder gaps do not fill entire days.
    """
    cutoff = _hour(now)
    readings = {_utc(stamp): _power(value) for stamp, value in samples}
    starts = sorted(stamp for stamp in readings if stamp < cutoff)
    starts.append(cutoff)
    energy: dict[int, float] = defaultdict(float)
    duration: dict[int, float] = defaultdict(float)
    for start, following in pairwise(starts):
        kw = readings[start]
        if kw is None:
            continue
        end = min(start + _HOUR, following)
        # Split in UTC. Both autumn 02:00 hours contribute their real duration.
        while start < end:
            boundary = min(_hour(start) + _HOUR, end)
            hour = start.astimezone(_LOCAL).hour
            hours = (boundary - start) / _HOUR
            energy[hour] += kw * hours
            duration[hour] += hours
            start = boundary
    return {hour: kwh / duration[hour] for hour, kwh in energy.items()}


def _solar_time(value: object) -> datetime | None:
    """Parse provider times, ignoring ambiguous or impossible local hours."""
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str) and len(value) >= 13:
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    if stamp.utcoffset() is None:
        stamp = stamp.replace(tzinfo=_LOCAL, fold=0)
        if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
            return None
    try:
        return _utc(stamp)
    except (ValueError, OverflowError):
        return None


def _solar_series(raw: object, unit: str) -> dict[datetime, float]:
    """Convert one start-labelled series to mean kW per UTC hour."""
    rows: Iterable[tuple[object, object, object]]
    if isinstance(raw, Mapping):
        rows = ((start, value, None) for start, value in raw.items())
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        records = [row for row in raw if isinstance(row, Mapping)]
        if any("period_start" in r and "pv_estimate" in r for r in records):
            # Solcast reports average kW, even for half-hour periods.
            rows = (
                (r.get("period_start"), r.get("pv_estimate"), None) for r in records
            )
            unit = "kW"
        else:
            rows = ((r.get("start"), r.get("value"), r.get("end")) for r in records)
    else:
        return {}
    if unit not in ("W", "kW", "Wh", "kWh"):
        return {}
    scale = 0.001 if unit in ("W", "Wh") else 1.0

    # Deduplicate before aggregating. Different UTC offsets at the autumn
    # clock change identify distinct hours even when local times match.
    points = {}
    for timestamp, value, end in rows:
        stamp = _solar_time(timestamp)
        amount = _power(value)
        if stamp is None or amount is None:
            continue
        if end is not None:
            # A daily total cannot be assigned to the first hour of the day.
            stop = _solar_time(end)
            if stop is None or stop <= stamp or stop - stamp > _HOUR:
                continue
        points[stamp] = amount * scale

    buckets: dict[datetime, list[float]] = defaultdict(list)
    for stamp, amount in points.items():
        buckets[_hour(stamp)].append(amount)
    combine = sum if unit in ("Wh", "kWh") else fmean
    result = {}
    for start, values in buckets.items():
        try:
            kw = combine(values)
        except OverflowError:
            continue
        if isfinite(kw):
            result[start] = kw
    return result


def entity_solar(
    attributes: Mapping, attribute: str = "", unit: str = "kW"
) -> dict[datetime, float]:
    """Read a solar sensor's forecast attributes without using its daily total.

    An explicit attribute selects just that series. Otherwise try native
    Forecast.Solar and Solcast series before a generic forecast. Generic
    timestamp maps and sequences of {start, value} use the supplied unit.
    """
    if not isinstance(attributes, Mapping) or not isinstance(attribute, str):
        return {}
    attribute = attribute.strip()
    names = (attribute,) if attribute else (*_NATIVE_UNITS, "forecast")
    for key in names:
        if key in attributes:
            series = _solar_series(attributes[key], _NATIVE_UNITS.get(key, unit))
            if series:
                return series
    return {}


def solar_profile(raw: list | dict) -> dict[datetime, float]:
    """Normalize a Forecast.Solar response or a bare kW series to UTC hours."""
    if isinstance(raw, Mapping) and any(name in raw for name in _NATIVE_UNITS):
        return entity_solar(raw)
    return _solar_series(raw, "kW")


def forecast(
    starts: list[datetime],
    now: datetime,
    profile: dict[int, float],
    solar: dict[datetime, float],
    load_kw: float,
    pv_kw: float,
) -> list[tuple[float, float]]:
    """Estimate mean load and PV power for each requested hour.

    Use live observations for the next 15 minutes within the current hour.
    Missing current estimates use live readings throughout. For later gaps
    assume no solar and typical load, or current load on a cold start.
    The planner separately applies the remaining fraction of the hour.
    """
    if not all(isfinite(kw) and kw >= 0 for kw in (load_kw, pv_kw)):
        raise ValueError("Live power must be finite and non-negative")
    current = _hour(now)
    remaining = current + _HOUR - _utc(now)
    live_share = min(1.0, timedelta(minutes=15) / remaining)
    typical = median(profile.values()) if profile else load_kw
    result = []
    for stamp in starts:
        start = _hour(stamp)
        hour = start.astimezone(_LOCAL).hour
        if start == current:
            demand = live_share * load_kw + (1 - live_share) * profile.get(
                hour, load_kw
            )
            pv = live_share * pv_kw + (1 - live_share) * solar.get(start, pv_kw)
        else:
            demand = profile.get(hour, typical)
            pv = solar.get(start, 0.0)
        result.append((demand, pv))
    return result
