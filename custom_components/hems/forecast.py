"""Hourly household and PV forecasts. All powers are AC kW."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import isfinite
from statistics import fmean, median
from zoneinfo import ZoneInfo

_LOCAL = ZoneInfo("Europe/Amsterdam")
_HOUR = timedelta(hours=1)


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
    return _utc(stamp)


def solar_profile(raw: list | dict) -> dict[datetime, float]:
    """Normalize start-labelled solar estimates to UTC hour -> mean kW.

    Forecast.Solar's get_forecast response provides interval energy in Wh
    and power in W. Prefer the energy series. Solcast's detailedForecast
    and detailedHourly contain mean kW. A bare timestamp map uses kW.
    """
    energy = False
    scale = 1.0
    if isinstance(raw, Mapping):
        if raw.get("wh_period"):
            raw, energy, scale = raw["wh_period"], True, 0.001
        elif "watts" in raw:
            raw, scale = raw["watts"], 0.001
        elif "detailedHourly" in raw or "detailedForecast" in raw:
            raw = raw.get("detailedHourly") or raw.get("detailedForecast", [])

    rows: Iterable[tuple[object, object]]
    if isinstance(raw, Mapping):
        rows = raw.items()
    elif isinstance(raw, list):
        rows = (
            (row.get("period_start"), row.get("pv_estimate"))
            for row in raw
            if isinstance(row, Mapping)
        )
    else:
        return {}

    # Deduplicate before aggregating. Different UTC offsets at the autumn
    # clock change identify distinct hours even when local times match.
    points = {}
    for timestamp, value in rows:
        stamp = _solar_time(timestamp)
        amount = _power(value)
        if stamp is not None and amount is not None:
            points[stamp] = amount * scale

    buckets: dict[datetime, list[float]] = defaultdict(list)
    for stamp, amount in points.items():
        buckets[_hour(stamp)].append(amount)
    combine = sum if energy else fmean
    return {start: combine(values) for start, values in buckets.items()}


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
