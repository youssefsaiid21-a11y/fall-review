"""Summarize observed analysis times and replay only bounded gaps on public poses."""

import argparse
import json
from bisect import bisect_left, bisect_right
from itertools import pairwise
from pathlib import Path

import detector
import live_worker
from robust_pose import OUTPUT, cases, digest, extract, replay

OFFSETS = 60


def coverage(trace):
    duration, times = trace["duration_ms"], trace["analyses_ms"]
    if (
        type(duration) is not int
        or duration <= 0
        or not isinstance(times, list)
        or any(type(t) is not int or not 0 <= t <= duration for t in times)
        or times != sorted(times)
    ):
        raise ValueError("Expected ordered timestamps in a positive millisecond span")
    gaps = [b - a for a, b in pairwise([0, *times, duration])]

    def blind_fraction(width):
        # In a gap of length g, starts with no analysis occupy max(g-width, 0).
        if duration < width:
            return None
        if duration == width:
            return float(not times)
        return sum(max(g - width, 0) for g in gaps) / (duration - width)

    return {
        "duration_ms": duration,
        "analyses": len(times),
        "analysis_hz": 1000 * len(times) / duration,
        "leading_ms": gaps[0],
        "trailing_ms": gaps[-1],
        "longest_blind_ms": max(gaps),
        "longest_inter_analysis_ms": max(gaps[1:-1], default=None),
        "blind_fraction_1s": blind_fraction(1000),
        "blind_fraction_3s": blind_fraction(3000),
        "outages_ms": [[a, b] for a, b in pairwise(times) if b - a > 900],
    }


def counts():
    return dict.fromkeys(
        (
            "runs",
            "flagged",
            "affected",
            "affected_flagged",
            "clean_flagged",
            "lost_flags",
            "new_flags",
            "no_frames",
            "no_pose",
            "skipped_clips",
        ),
        0,
    )


def sweep(camera, sequence, cache, totals):
    """Keep both observed endpoints of each gap, removing only interior samples."""
    times = [round(f["t"] * 1_000_000) for f in sequence]
    first = camera["leading_ms"] * 1000
    last_start = (camera["duration_ms"] - camera["trailing_ms"]) * 1000 - times[-1]
    if camera["analyses"] < 2 or first > last_start:
        totals["skipped_clips"] += 1
        return
    clean_flagged = bool(cache[()]["events"])
    for i in range(OFFSETS):
        start = first + round((last_start - first) * (i + 0.5) / OFFSETS)
        removed = set()
        for a, b in camera["outages_ms"]:
            left = bisect_right(times, a * 1000 - start)
            right = bisect_left(times, b * 1000 - start)
            removed.update(range(left, right))
        key = tuple(sorted(removed))
        if key not in cache:
            cache[key] = replay([f for j, f in enumerate(sequence) if j not in removed])
        result = cache[key]
        flagged = bool(result["events"])
        totals["runs"] += 1
        totals["flagged"] += flagged
        totals["clean_flagged"] += clean_flagged
        totals["affected"] += bool(key)
        totals["affected_flagged"] += bool(key) and flagged
        totals["lost_flags"] += clean_flagged and not flagged
        totals["new_flags"] += flagged and not clean_flagged
        totals["no_frames"] += not result["frames"]
        totals["no_pose"] += not result["frames_with_pose"]


def evaluate(traces, clips, metadata):
    cameras = []
    for index, trace in enumerate(traces, 1):
        splits = {
            group: {"fall": counts(), "adl": counts()}
            for group in ("development", "held-out")
        }
        cameras.append(dict(camera=index, **coverage(trace), splits=splits))
    for clip, fall, group in cases():
        sequence = clips[clip]
        cache = {(): replay(sequence)}
        for camera in cameras:
            totals = camera["splits"][group]["fall" if fall else "adl"]
            sweep(camera, sequence, cache, totals)
    return {
        "scope": [
            "Cameras follow input order. Analysis timestamps alone give no pose or scene visibility guarantee.",
            "Blind fractions use uniform window starts over the full trace, including both edges. Null means the window cannot fit.",
            "Illustrative replay of previously seen URFD clips. Repeated offsets are dependent and cannot estimate real-world accuracy.",
            "Clip starts use evenly spaced bin centers between first analysis and last feasible start. Clips too long for this span are skipped.",
            "Only samples strictly inside bounded inter-analysis gaps above 900 ms are removed. Edge gaps and jitter are excluded from replay.",
            "Any clip flag counts. Affected means one or more samples removed, including fully blind trials. Clean flags count the same placements without gaps.",
        ],
        "offsets_per_clip": OFFSETS,
        "inference": metadata,
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "cameras": cameras,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=OUTPUT / "timing-input.json")
    parser.add_argument("--output", type=Path, default=OUTPUT / "timing-result.json")
    args = parser.parse_args()
    traces = json.loads(args.input.read_text())
    if not isinstance(traces, list) or not traces:
        raise ValueError("Expected a nonempty list of camera timing traces")
    report = evaluate(traces, *extract())
    report["input_sha256"] = digest(args.input)
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
