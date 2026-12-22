"""Estimate a usable EV pack from that vehicle's own recorded charging runs."""

from bisect import bisect_left, bisect_right
from itertools import groupby
from math import inf, isfinite
from operator import itemgetter
from statistics import median

_PAIR_SECONDS = 5 * 60
_PAUSE_SECONDS = 2 * 60 * 60
_MIN_SPAN = 15  # percentage points
_LEVEL, _ENERGY = 0, 1


def _number(value) -> bool:
    return type(value) in (float, int) and isfinite(value)


def _changes(records, kind):
    """Keep actual changes. Invalid or conflicting values mark an outage."""
    events = {}
    maximum = 100 if kind == _LEVEL else inf
    for stamp, value in records:
        if not _number(stamp):
            continue
        if not _number(value) or not 0 <= value <= maximum:
            value = None
        if stamp in events and value != events[stamp]:
            value = None
        events[stamp] = value
    previous = last_seen = None
    for stamp, value in sorted(events.items()):
        # A fresh baseline after a long pause may match a cumulative meter's
        # previous value. Frequent identical updates are not extra evidence.
        if value != previous or (
            last_seen is not None and stamp - last_seen >= _PAUSE_SECONDS
        ):
            yield stamp, kind, value
        previous, last_seen = value, stamp


def _segments(events):
    """An outage or SOC drop breaks pairing but cannot create extra sessions."""
    session = 0
    last_time = meter = None
    tracks = ([], [])
    for stamp, batch in groupby(sorted(events), key=itemgetter(0)):
        # Process simultaneous updates together so a reset keeps the new SOC.
        values = {kind: value for _, kind, value in batch}
        reading = values.get(_ENERGY)
        # A small meter correction interrupts a sample, but is too ambiguous
        # to count a second session. Look for a reset to below half the total.
        reset = meter is not None and reading is not None and reading < meter / 2
        new = reset or (last_time is not None and stamp - last_time >= _PAUSE_SECONDS)
        if new or any(
            value is None or (tracks[kind] and value < tracks[kind][-1][1])
            for kind, value in values.items()
        ):
            yield session, *tracks
            # A starting SOC may arrive just before the meter resets. Retain
            # only an unpaired level so samples never share observations.
            keep_level = reset and _LEVEL not in values and not tracks[_ENERGY]
            tracks = (tracks[_LEVEL][-1:] if keep_level else [], [])
            if new:
                session += 1
                meter = None
        if None in values.values():
            continue
        for kind, value in values.items():
            tracks[kind].append((stamp, value))
        last_time = stamp
        meter = values.get(_ENERGY, meter)
    yield session, *tracks


def _sample(levels, energy, efficiency):
    """Pair nearby changes once, retaining the closest level per meter reading."""
    if min(len(levels), len(energy)) < 3:
        return None
    matched = {}
    for stamp, level in levels:
        i = bisect_left(energy, (stamp,))
        nearby = energy[max(0, i - 1) : i + 1]
        time, kwh = min(nearby, key=lambda row: abs(row[0] - stamp))
        skew = abs(time - stamp)
        if skew <= _PAIR_SECONDS and (time not in matched or skew < matched[time][0]):
            matched[time] = (skew, level, kwh)

    if len(matched) < 3:
        return None
    points = list(matched.values())
    _, first, start = points[0]
    _, last, end = points[-1]
    span = last - first
    if span < _MIN_SPAN or end <= start:
        return None
    # Check that intermediate observations support the endpoint slope.
    # Allow for integer SOC steps and asynchronous reporting.
    for _, level, kwh in points[1:-1]:
        predicted = first + span * (kwh - start) / (end - start)
        if abs(level - predicted) > max(2, 0.05 * span):
            return None
    usable = (end - start) * efficiency * 100 / span
    return (span, usable) if 5 <= usable <= 200 else None


def estimate_capacity(
    levels: list[tuple[float, float | None]],
    energy: list[tuple[float, float | None]],
    *,
    efficiency: float = 1.0,
) -> tuple[float | None, int]:
    """Return estimated usable kWh and supporting sessions, or None and the
    number of usable sessions when there is insufficient agreement.

    Use epoch seconds, percent and per-vehicle session or cumulative kWh.
    Use efficiency 1 for energy added to the pack, or a fraction for AC input.
    Count only the largest clean SOC span per reset or two-hour idle gap.
    Require a unique majority of at least two estimates within 10% of each
    other. A single event or a shared wallbox cannot identify a car's pack.
    """
    if not _number(efficiency) or not 0 < efficiency <= 1:
        return None, 0
    events = [*_changes(levels, _LEVEL), *_changes(energy, _ENERGY)]
    sessions = {}
    for key, soc, meter in _segments(events):
        sample = _sample(soc, meter, efficiency)
        if sample and (key not in sessions or sample[0] > sessions[key][0]):
            sessions[key] = sample
    values = sorted(kwh for _, kwh in sessions.values())
    count = len(values)
    if count < 2:
        return None, count
    # Check every candidate lower bound to avoid chaining dissimilar packs
    # via an intermediate value, or picking a winner between tied clusters.
    groups = [(bisect_right(values, low * 1.10) - i, i) for i, low in enumerate(values)]
    (size, start), (runner_up, _) = sorted(groups, reverse=True)[:2]
    if size * 2 <= count or size == runner_up:
        return None, count
    return round(median(values[start : start + size]), 1), size
