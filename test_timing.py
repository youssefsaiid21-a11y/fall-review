"""Timing checks with synthetic timestamps and poses only."""

import pytest

from robustness import timing
from test_robust_pose import frames


def trace(duration, *times):
    return {"duration_ms": duration, "analyses_ms": list(times)}


def test_leading_and_trailing_gaps_contribute_to_blind_windows():
    result = timing.coverage(trace(10_000, 2000, 2900, 7000))
    assert result["analysis_hz"] == 0.3
    assert result["longest_blind_ms"] == 4100
    assert result["blind_fraction_1s"] == pytest.approx((1000 + 3100 + 2000) / 9000)
    assert result["blind_fraction_3s"] == pytest.approx(1100 / 7000)
    assert result["outages_ms"] == [[2900, 7000]]


def test_short_record_and_entirely_blind_trace():
    assert timing.coverage(trace(2000))["blind_fraction_3s"] is None
    assert timing.coverage(trace(3000))["blind_fraction_3s"] == 1
    assert timing.coverage(trace(3000, 0))["blind_fraction_3s"] == 0
    assert timing.coverage(trace(10_000))["blind_fraction_1s"] == 1
    with pytest.raises(ValueError):
        timing.coverage(trace(5000, 1200, 1000))


def test_replay_keeps_gap_endpoints_and_reuses_identical_inputs():
    data = frames(7)
    cache = {(): timing.replay(data)}
    totals = timing.counts()
    timing.sweep(timing.coverage(trace(7000, 3000, 4000)), data, cache, totals)
    assert list(cache) == [(), (1, 2, 3, 4, 5)]
    assert cache[(1, 2, 3, 4, 5)]["resets"] == 1
    assert totals["affected"] == totals["runs"] == timing.OFFSETS
    assert totals["no_frames"] == 0


def test_blind_trials_stay_in_denominator_and_no_span_is_skipped(monkeypatch):
    monkeypatch.setattr(timing, "cases", lambda: [("demo", True, "held-out")])
    traces = [trace(5000, 0, 5000), trace(5000), trace(5000, *range(0, 5001, 500))]
    report = timing.evaluate(traces, {"demo": frames(4)}, {})
    blind, skipped, clean = [c["splits"]["held-out"]["fall"] for c in report["cameras"]]
    assert blind["runs"] == blind["affected"] == blind["no_frames"] == timing.OFFSETS
    assert skipped["runs"] == 0 and skipped["skipped_clips"] == 1
    assert clean["runs"] == timing.OFFSETS and clean["affected"] == 0
