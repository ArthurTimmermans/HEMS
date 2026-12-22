"""Synthetic, independent vehicle meter and SOC histories."""

import pytest

from custom_components.hems.vehicle_history import estimate_capacity

DAY = 86400
START = 1_800_000_000


def runs(*capacities, interval=DAY, offset=0, baseline=0):
    """Five readings per charge, rising by 20 percentage points in total."""
    levels, energy = [], []
    for i, capacity in enumerate(capacities):
        for j in range(5):
            stamp = START + interval * i + j * 1200
            levels.append((stamp, 20 + 5 * j))
            energy.append((stamp + offset, baseline + capacity * j / 20))
    return levels, energy


@pytest.mark.parametrize("offset", [-165, 0, 230])
def test_agreeing_charges_are_paired_by_timestamp_in_either_order(offset):
    levels, energy = runs(70, 72, offset=offset)
    assert estimate_capacity(levels[::-1], energy[::-1]) == (71, 2)


def test_wall_losses_applied_once_and_only_when_requested():
    history = runs(80, 80)
    assert estimate_capacity(*history, efficiency=0.9) == (72, 2)
    assert estimate_capacity(*history) == (80, 2)


def test_cumulative_energy_sparse_levels_and_dense_meter_are_paired_once():
    levels, energy = [], []
    for i in range(2):
        start = START + i * DAY
        levels.extend((start + j * 1200, 10 + 5 * j) for j in range(4))
        energy.extend(
            (start + j * 120 + 20, 2000 + i * 50 + j * 0.3) for j in range(31)
        )
    assert estimate_capacity(levels, energy) == (60, 2)


def test_sparse_meter_and_dense_levels_keep_the_closest_pair():
    levels, energy = [], []
    for i in range(2):
        start = START + i * DAY
        levels.extend((start + j * 180 + 10, 10 + j) for j in range(25))
        energy.extend((start + j * 1800, 6 * j) for j in range(3))
    assert estimate_capacity(levels, energy) == (60, 2)


def test_meter_reset_separates_runs_without_requiring_an_overnight_pause():
    history = runs(70, 70, interval=6000)
    assert estimate_capacity(*history) == (70, 2)


@pytest.mark.parametrize("offset", [-120, 0, 120])
def test_three_pairs_survive_a_reset_or_a_long_cumulative_pause(offset):
    levels, energy = runs(70, 70, interval=6000, offset=offset)
    selected = (0, 2, 4, 5, 7, 9)
    assert estimate_capacity(
        [levels[i] for i in selected], [energy[i] for i in selected]
    ) == (70, 2)
    levels, energy = runs(70, 70)
    cumulative = [(t, x + (14 if t >= START + DAY else 0)) for t, x in energy]
    assert estimate_capacity(
        [levels[i] for i in selected], [cumulative[i] for i in selected]
    ) == (70, 2)


def test_small_meter_correction_is_not_a_second_charging_session():
    levels = [(START + i * 300, 10 + 5 * i) for i in range(10)]
    energy = [(t, 3 * i if i < 5 else 3 * i - 3.1) for i, (t, _) in enumerate(levels)]
    assert estimate_capacity(levels, energy) == (None, 1)


def test_dont_extrapolate_single_charge_short_spans_or_stale_pairs():
    assert estimate_capacity([], []) == (None, 0)
    assert estimate_capacity(*runs(60)) == (None, 1)
    levels, energy = runs(60, 60)
    assert estimate_capacity(levels[::4], energy[::4]) == (None, 0)
    assert estimate_capacity([(t, y / 2) for t, y in levels], energy) == (None, 0)
    assert estimate_capacity(*runs(60, 60, offset=360)) == (None, 0)


@pytest.mark.parametrize("broken", [None, float("nan"), -1, 200])
def test_level_outages_do_not_bridge_or_invent_sessions(broken):
    levels, energy = runs(60, 60)
    levels[2] = (levels[2][0], broken)
    assert estimate_capacity(levels, energy) == (None, 1)


def test_discharge_breaks_an_estimate_and_intermediate_values_must_agree():
    levels, energy = runs(70, 70)
    levels[2] = (levels[2][0], 24)
    assert estimate_capacity(levels, energy) == (None, 1)
    levels[2] = (levels[2][0], 27)
    assert estimate_capacity(levels, energy) == (None, 1)


def test_outage_and_recovery_within_one_charge_are_only_one_session():
    levels = [(START + i * 300, 10 + 5 * i) for i in range(10)]
    energy = [(START + i * 300, 3 * i if i != 4 else None) for i in range(10)]
    assert estimate_capacity(levels, energy) == (None, 1)


def test_conflicting_duplicates_are_treated_as_missing():
    levels, energy = runs(60, 60)
    energy.append((energy[2][0], 1))
    assert estimate_capacity(levels, energy) == (None, 1)


def test_robust_majority_ignores_outliers_and_rejects_ambiguous_clusters():
    assert estimate_capacity(*runs(68, 70, 72, 125)) == (70, 3)
    assert estimate_capacity(*runs(75, 120)) == (None, 2)
    assert estimate_capacity(*runs(60, 60, 75, 75)) == (None, 4)
    assert estimate_capacity(*runs(60, 65, 69)) == (None, 3)
    assert estimate_capacity(*runs(60, 90, 130, 130)) == (None, 4)


def test_invalid_efficiency_and_implausible_capacities_never_yield_estimates():
    history = runs(60, 60)
    for invalid in [0, -0.5, 90, float("nan"), True]:
        assert estimate_capacity(*history, efficiency=invalid) == (None, 0)
    assert estimate_capacity(*runs(2, 2, 300, 300)) == (None, 0)
