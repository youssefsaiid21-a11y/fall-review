"""Offline duration sweep for the first persistent low-pose flag."""

import json
from bisect import bisect_left
from pathlib import Path

import detector
import live_worker
from robust_pose import OUTPUT, digest
from robustness.posture import OFFSETS, SPAN, coverage, simulate

DWELLS = (6, 8, 10, 12, 15)


def first_flags(times, start, limit=SPAN):
    """An ideal horizontal pose has only one relevant timer before its first flag."""
    flags = dict.fromkeys(DWELLS)
    previous = None
    for i in range(bisect_left(times, start), len(times)):
        elapsed = times[i] - start
        if elapsed >= limit:
            break
        # Match posture.simulate's time origin and Track.update's gap handling.
        t = 1 + elapsed / 1000
        if previous is None or t - previous > 0.51:
            down_since = t
        previous = t
        for dwell in DWELLS:
            if flags[dwell] is None and t - down_since >= dwell:
                flags[dwell] = elapsed
    return flags


def evaluate(traces):
    results = {d: [] for d in DWELLS}
    for trace in traces:
        coverage(trace)
        duration, times = trace["duration_ms"], trace["analyses_ms"]
        if duration < SPAN:
            raise ValueError("A complete 30-second window is required")
        trials = []
        for i in range(OFFSETS):
            start = round((duration - SPAN) * (i + 0.5) / OFFSETS)
            trial = first_flags(times, start)
            actual = simulate(times, start, limit=SPAN)
            if actual != ([] if trial[8] is None else [trial[8]]):
                raise ValueError("Eight-second baseline differs from Feed replay")
            trials.append(trial)
        for dwell in DWELLS:
            hits = [t[dwell] for t in trials if t[dwell] is not None]
            results[dwell].append(
                {
                    "starts": len(trials),
                    "by_10s": sum(t <= 10000 for t in hits),
                    "by_15s": sum(t <= 15000 for t in hits),
                    "within_30s": len(hits),
                }
            )

    regular = [round(i * 1000 / 6) for i in range(6 * max(DWELLS))]
    transients = {s: first_flags(regular, 0, s * 1000) for s in DWELLS}
    return [
        {
            "dwell_s": dwell,
            "totals": {k: sum(c[k] for c in cameras) for k in cameras[0]},
            "cameras": cameras,
            "benign_low_durations_flagged_s": [
                s for s in DWELLS if transients[s][dwell] is not None
            ],
        }
        for dwell, cameras in results.items()
    ]


def main():
    source = OUTPUT / "followup-input.json"
    result = {
        "scope": [
            "Ideal visible horizontal landmarks at every analysis. No upright history, room calibration, motion cues or delivery.",
            "Same overlapping 30-second windows as posture.py. Each starts fresh. Count first flags by 10 and 15 seconds inclusive and strictly before 30 seconds.",
            "The low timer starts at first observation and restarts after gaps above 0.51 seconds. Every 8-second result is checked against the unmodified Feed.",
            "Benign examples are low on [0, duration) at 6 Hz starting at zero and upright from the exact endpoint. Durations in seconds are 6, 8, 10, 12 and 15.",
            "These deterministic examples measure timing sensitivity only. They cannot estimate real event detection or false alert rates.",
        ],
        "input_sha256": digest(source),
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "results": evaluate(json.loads(source.read_text())),
    }
    (OUTPUT / "dwell.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
