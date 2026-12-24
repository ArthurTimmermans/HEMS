"""Finite-horizon, joint battery and EV planning in AC kW, kWh and euros.

The search keeps the cheapest path to each pair of stored and delivered
energies. Discretising those states bounds the work on a Home Assistant host.
These are interval averages for a shadow plan, never instantaneous setpoints.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from math import ceil, isfinite, sqrt

_EPS = 1e-9


@dataclass(frozen=True)
class Slot:
    start: datetime
    hours: float
    buy: float
    sell: float
    solar_kw: float
    load_kw: float
    discharge_blocked: bool = False
    solar_storage: bool = True


@dataclass(frozen=True)
class Config:
    capacity_kwh: float = 5.12
    reserve_pct: float = 10.0
    charge_kw: float = 0.8
    discharge_kw: float = 0.8
    efficiency: float = 0.9  # AC round trip
    wear_per_kwh: float = 0.03  # per AC kWh discharged
    grid_kw: float = 11.0
    curtail: bool = True


@dataclass(frozen=True)
class EV:
    remaining_kwh: float
    deadline: datetime
    max_kw: float


@dataclass(frozen=True)
class Step:
    slot: Slot
    battery_kw: float  # positive charging
    ev_kw: float
    pv_kw: float
    grid_kw: float  # positive importing
    soc_pct: float  # end of slot
    cost: float  # grid purchases minus export revenue plus wear


@dataclass(frozen=True)
class Plan:
    steps: list[Step]
    cost: float  # sum of step costs plus terminal_adjustment
    baseline: float
    unmet_kwh: float
    terminal_adjustment: float = 0.0


def _validate(slots: list[Slot], soc: float, cfg: Config, ev: EV | None) -> None:
    if not slots:
        raise ValueError("No price slots available")
    if (
        not all(
            isfinite(x) and x >= 0
            for x in (
                soc,
                cfg.capacity_kwh,
                cfg.reserve_pct,
                cfg.charge_kw,
                cfg.discharge_kw,
                cfg.efficiency,
                cfg.wear_per_kwh,
                cfg.grid_kw,
            )
        )
        or max(soc, cfg.reserve_pct) > 100
        or not 0 < cfg.efficiency <= 1
        or min(cfg.capacity_kwh, cfg.grid_kw) <= 0
    ):
        raise ValueError("Invalid battery, state of charge or grid limits")
    if ev and (
        ev.deadline.utcoffset() is None
        or not all(isfinite(x) and x >= 0 for x in (ev.remaining_kwh, ev.max_kw))
    ):
        raise ValueError("Invalid EV energy, power or departure time")
    end = None
    for s in slots:
        if (
            s.start.utcoffset() is None
            or not all(
                isfinite(x) for x in (s.buy, s.sell, s.hours, s.load_kw, s.solar_kw)
            )
            or s.hours <= 0
            or min(s.load_kw, s.solar_kw) < 0
        ):
            raise ValueError("Invalid slot time, tariff or forecast")
        start = s.start.astimezone(UTC)
        if end is not None and end != start:
            raise ValueError("Price slots must be contiguous and ordered")
        end = start + timedelta(hours=s.hours)


def _ev_hours(s: Slot, ev: EV | None) -> float:
    if ev is None:
        return 0.0
    hours = (
        ev.deadline.astimezone(UTC) - s.start.astimezone(UTC)
    ).total_seconds() / 3600
    return max(0.0, min(s.hours, hours))


def _energy_levels(
    slots: list[Slot], initial: float, cfg: Config, ev: EV | None
) -> tuple[list[float], list[float], list[float]]:
    """Include physical boundaries and exact fast/late charging paths."""
    reserve = cfg.capacity_kwh * cfg.reserve_pct / 100
    eta = sqrt(cfg.efficiency)
    elapsed = sum(s.hours for s in slots)
    floor = min(initial, max(reserve, initial - cfg.discharge_kw * elapsed / eta))
    ceiling = min(cfg.capacity_kwh, initial + cfg.charge_kw * elapsed * eta)
    battery = {initial, floor, ceiling}
    if floor <= reserve <= ceiling:
        battery.add(reserve)
    # Anchor on actual SoC. Keep exact first-slot extrema even for the last
    # few minutes of the hour or a very small household load.
    width = ceiling - floor
    if width:
        quantum = width / 40
        typical = slots[-1].hours
        full = cfg.charge_kw * typical * eta
        if full >= quantum:
            quantum = full / int(full / quantum)
        for i in range(-40, 41):
            point = initial + i * quantum
            if floor < point < ceiling:
                battery.add(point)
        first = slots[0]
        residual = max(0.0, first.load_kw - first.solar_kw)
        battery.add(
            max(floor, initial - min(residual, cfg.discharge_kw) * first.hours / eta)
        )
        headroom = max(0.0, cfg.grid_kw - first.load_kw + first.solar_kw)
        battery.add(
            min(ceiling, initial + min(headroom, cfg.charge_kw) * first.hours * eta)
        )

    limits = [
        min(ev.max_kw, max(0.0, cfg.grid_kw - s.load_kw + s.solar_kw))
        * _ev_hours(s, ev)
        if ev
        else 0.0
        for s in slots
    ]
    target = min(ev.remaining_kwh, sum(limits)) if ev else 0.0
    count = max(1, min(18, ceil(target / 0.5)))
    delivered = {target} | {target * i / count for i in range(count)}
    for reverse in (False, True):
        total = 0.0
        for amount in reversed(limits) if reverse else limits:
            total += amount
            if total >= target:
                break
            delivered.add(target - total if reverse else total)
    return sorted(battery), sorted(delivered), limits


def _power(delta_kwh: float, hours: float, eta: float) -> float:
    return (delta_kwh / eta if delta_kwh > 0 else delta_kwh * eta) / hours


def _spend(s: Slot, grid: float) -> float:
    return grid * (s.buy if grid >= 0 else s.sell) * s.hours


def _idle_cost(s: Slot, car: float, cfg: Config) -> float:
    """Keep the battery idle and use all PV up to the export limit."""
    return _spend(s, max(-cfg.grid_kw, s.load_kw + car - s.solar_kw))


def _dispatch(
    s: Slot, battery: float, car: float, cfg: Config
) -> tuple[float, float] | None:
    """Minimise cost over feasible PV output at fixed battery and EV power."""
    demand = s.load_kw + battery + car
    lo = max(-cfg.grid_kw, demand - s.solar_kw)
    if not s.solar_storage and battery > 0:
        # In the comparison run, all charging must come from the grid.
        # A surplus must be curtailed or makes this transition infeasible.
        lo = max(lo, battery)
    hi = min(cfg.grid_kw, demand if cfg.curtail else demand - s.solar_kw)
    if lo > hi + _EPS:
        return None
    # Grid cost is piecewise linear, with its only kink at zero exchange.
    grid = lo
    if lo < 0 < hi and s.sell < 0:
        grid = 0.0
    if _spend(s, hi) < _spend(s, grid):
        grid = hi
    cost = _spend(s, grid) + max(0.0, -battery) * cfg.wear_per_kwh * s.hours
    return grid, cost


@dataclass(slots=True)
class _Path:
    stored: float
    delivered: float
    score: float
    previous: _Path | None


def _ev_options(
    s: Slot,
    cfg: Config,
    kw: float,
    already: float,
    limit: float,
    delivered: list[float],
) -> list[tuple[float, float]]:
    """Return possible cumulative EV energy totals and this slot's costs."""
    actions = []
    for index in range(bisect_left(delivered, already), len(delivered)):
        total = delivered[index]
        delta = total - already
        if delta > limit + _EPS or (delta > 0 and limit == 0):
            break
        dispatch = _dispatch(s, kw, delta / s.hours, cfg)
        if dispatch is not None:
            # Break exact price ties in favour of less cycling.
            actions.append((total, dispatch[1] + abs(kw) * s.hours * 1e-10))
    return actions


def _advance(
    s: Slot,
    paths: dict[float, dict[float, _Path]],
    battery: list[float],
    delivered: list[float],
    cfg: Config,
    ev: EV | None,
) -> dict[float, dict[float, _Path]]:
    eta = sqrt(cfg.efficiency)
    reserve = cfg.capacity_kwh * cfg.reserve_pct / 100
    max_discharge = min(cfg.discharge_kw, max(0.0, s.load_kw - s.solar_kw))
    if s.discharge_blocked:
        max_discharge = 0.0
    available = _ev_hours(s, ev)
    result: dict[float, dict[float, _Path]] = {}
    # Keep an exact transition for unavoidable grid peaks. Rounding to the
    # next SoC bin could otherwise falsely make consecutive peaks infeasible.
    net = s.load_kw - s.solar_kw
    forced = -max(0.0, net - cfg.grid_kw) * s.hours / eta
    if not cfg.curtail and net < -cfg.grid_kw:
        forced = (-cfg.grid_kw - net) * s.hours * eta
    # Many battery state pairs have the same AC power. Reuse EV transition
    # costs across those pairs within this slot only.
    cache: dict[tuple[float, bool, float], list[tuple[float, float]]] = {}
    for before, choices in paths.items():
        boundary = min(cfg.capacity_kwh, max(min(before, reserve), before + forced))
        candidates = battery if boundary in battery else [*battery, boundary]
        for after in candidates:
            kw = _power(after - before, s.hours, eta)
            if kw > cfg.charge_kw + _EPS or kw < -max_discharge - _EPS:
                continue
            if kw < 0 and (after < reserve or max_discharge == 0):
                continue
            headroom = max(0.0, cfg.grid_kw - s.load_kw + s.solar_kw - kw)
            limit = min(headroom, ev.max_kw) * available if ev and kw >= 0 else 0.0
            next_choices = result.setdefault(after, {})
            power_key = round(kw, 10)
            for already, path in choices.items():
                key = (power_key, kw < 0, already)
                if key not in cache:
                    cache[key] = _ev_options(s, cfg, kw, already, limit, delivered)
                for total, price in cache[key]:
                    score = path.score + price
                    current = next_choices.get(total)
                    if current is None or score < current.score:
                        next_choices[total] = _Path(after, total, score, path)
    result = {k: v for k, v in result.items() if v}
    if not result:
        raise ValueError(
            f"No feasible plan within grid and battery limits at {s.start}"
        )
    return result


def plan(
    slots: list[Slot], soc_pct: float, config: Config, ev: EV | None = None
) -> Plan:
    """Maximise EV delivery, then restore starting SoC and minimise cost.

    If physical constraints preclude returning to the starting SoC, account
    for net storage change at the mean non-negative grid replacement rate.
    The reference case charges the same EV energy immediately, without a
    battery or voluntary curtailment. No prices are extrapolated.
    """
    _validate(slots, soc_pct, config, ev)
    initial = config.capacity_kwh * soc_pct / 100
    eta = sqrt(config.efficiency)
    battery, delivered, limits = _energy_levels(slots, initial, config, ev)
    paths = {initial: {0.0: _Path(initial, 0.0, 0.0, None)}}
    # If doing nothing with the battery is feasible, the maximum EV delivery
    # is known. Discard paths that cannot reach it even using all later slots.
    idle_feasible = all(_dispatch(s, 0, 0, config) is not None for s in slots)
    last_charge = max((i for i, limit in enumerate(limits) if limit), default=-1)
    for i, s in enumerate(slots):
        choices = delivered
        if idle_feasible and ev:
            minimum = delivered[-1] - sum(limits[i + 1 :])
            choices = delivered[bisect_left(delivered, minimum - _EPS) :]
        paths = _advance(s, paths, battery, choices, config, ev)
        if i == last_charge:
            # At equal SoC a smaller delivery cannot catch up after departure.
            paths = {k: {max(v): v[max(v)]} for k, v in paths.items()}

    end = min(
        (p for choices in paths.values() for p in choices.values()),
        key=lambda p: (-p.delivered, abs(p.stored - initial), p.score),
    )
    rate = sum(max(0.0, s.buy) * s.hours for s in slots) / sum(s.hours for s in slots)
    adjustment = (initial - end.stored) * rate / eta
    unmet = max(0.0, ev.remaining_kwh - end.delivered) if ev else 0.0
    baseline = 0.0
    remaining = end.delivered
    for s, limit in zip(slots, limits, strict=True):
        immediate = min(limit, remaining)
        remaining -= immediate
        baseline += _idle_cost(s, immediate / s.hours, config)

    steps = []
    for s in reversed(slots):
        prev = end.previous
        assert prev is not None
        kw = _power(end.stored - prev.stored, s.hours, eta)
        car = (end.delivered - prev.delivered) / s.hours
        dispatch = _dispatch(s, kw, car, config)
        assert dispatch is not None
        grid, cost = dispatch
        pv = min(s.solar_kw, max(0.0, s.load_kw + kw + car - grid))
        steps.append(
            Step(s, kw, car, pv, grid, end.stored / config.capacity_kwh * 100, cost)
        )
        end = prev
    steps.reverse()
    return Plan(
        steps,
        sum(step.cost for step in steps) + adjustment,
        baseline,
        unmet,
        adjustment,
    )


def _solar_savings(result: Plan, initial: float, cfg: Config) -> float | None:
    """Re-price the best battery schedule without surplus storage.

    Hold EV timing and both battery endpoints fixed. Reuse the same energy
    levels, but omit the EV search. A forced charge can make a fair comparison
    impossible, in which case leave this attribution unavailable.
    """
    slots = [step.slot for step in result.steps]
    battery, delivered, _ = _energy_levels(slots, initial, cfg, None)
    paths = {initial: {0.0: _Path(initial, 0.0, 0.0, None)}}
    for step in result.steps:
        fixed = replace(
            step.slot,
            load_kw=step.slot.load_kw + step.ev_kw,
            discharge_blocked=step.slot.discharge_blocked or step.ev_kw > 0,
            solar_storage=False,
        )
        try:
            paths = _advance(fixed, paths, battery, delivered, cfg, None)
        except ValueError:
            return None
    final = result.steps[-1].soc_pct / 100 * cfg.capacity_kwh
    end = next((p[0.0] for k, p in paths.items() if abs(k - final) < _EPS), None)
    if end is None:
        return None
    # Both plans have the same terminal adjustment, so it cancels.
    return round(end.score - sum(step.cost for step in result.steps), 5)


def savings(result: Plan, soc_pct: float, cfg: Config) -> dict[str, float | None]:
    """Explain a plan without changing its cost or adding up overlapping plans."""
    charge = discharge = solar = 0.0
    for step in result.steps:
        s = step.slot
        charge += max(0.0, step.battery_kw) * s.hours
        discharge += max(0.0, -step.battery_kw) * s.hours
        surplus = step.pv_kw - s.load_kw - step.ev_kw
        solar += max(0.0, min(step.battery_kw, surplus)) * s.hours

    # Isolate the effect of timing with an idle battery on both sides.
    ev = None
    if any(step.ev_kw > 0 for step in result.steps):
        shifted = sum(_idle_cost(step.slot, step.ev_kw, cfg) for step in result.steps)
        ev = round(result.baseline - shifted, 5)

    # Match the projected savings sensor, including its rounding convention.
    net = round(round(result.baseline, 5) - round(result.cost, 5), 5)
    wear = round(discharge * cfg.wear_per_kwh, 5)
    return {
        "gross": round(net + wear, 5),
        "wear": wear,
        "wear_per_kwh": cfg.wear_per_kwh,
        "efficiency": cfg.efficiency,
        "net": net,
        "ev": ev,
        "solar": _solar_savings(result, cfg.capacity_kwh * soc_pct / 100, cfg)
        if solar > _EPS
        else 0.0,
        "solar_kwh": round(solar, 4),
        "charge_kwh": round(charge, 4),
        "discharge_kwh": round(discharge, 4),
    }
