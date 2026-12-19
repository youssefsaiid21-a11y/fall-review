"""Synthetic boundaries for the offline low-posture timing comparison."""

from robustness.dwell import DWELLS, first_flags


def test_transient_ends_before_next_low_observation():
    times = [round(i * 1000 / 6) for i in range(6 * 16)]
    for duration in DWELLS:
        flags = first_flags(times, 0, duration * 1000)
        assert flags == {d: d * 1000 if d < duration else None for d in DWELLS}


def test_idle_time_does_not_advance_dwell_and_large_gap_restarts_timer():
    times = [*range(100, 5100, 250), *range(5500, 30000, 250)]
    assert first_flags(times, 0) == {d: 5500 + d * 1000 for d in DWELLS}
    assert first_flags(times, 5500) == {d: d * 1000 for d in DWELLS}
    assert all(v is None for v in first_flags([], 0).values())
