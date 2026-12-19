"""Exercise prolonged lying with synthetic poses at real receiver timestamps."""

import argparse
import json
import math
from bisect import bisect_left
from pathlib import Path

import numpy as np

import detector
import live_worker
from robust_pose import OUTPUT, digest
from robustness.timing import coverage

# Normalized floor and furniture in an imaginary view, never from a real home.
ROOM = {
    "floor": [[[0, 0.65], [1, 0.65], [1, 1], [0, 1]]],
    "support": [[[0, 0.38], [1, 0.38], [1, 0.62], [0, 0.62]]],
}
SPAN = 30_000
OFFSETS = 60


def horizontal(y):
    joints = [[0, 0, 0] for _ in range(17)]
    for index, x in ((5, 95), (6, 99), (11, 155), (12, 159)):
        joints[index] = [x, y, 0.9]
    return [{"score": 0.95, "box": [62, y - 22, 205, 44], "joints": joints}]


def simulate(times, start, *, y=180, room=None, occlusion=False, limit=None):
    """Return detector flags in ms relative to start. No delivery code is run."""
    events = []
    image = np.zeros((240, 320, 3), dtype=np.uint8)
    poses = horizontal(y)

    def capture(_device, _name, reason):
        assert reason == "persistent_low_pose"
        events.append(round((feed.last_processed - 1) * 1000))

    feed = live_worker.Feed(None, "synthetic", "offline", capture, room=room)
    for i in range(bisect_left(times, start), len(times)):
        elapsed = times[i] - start
        if limit is not None and elapsed >= limit:
            break
        visible = not occlusion or elapsed % 6000 < 5000
        feed.process(
            1 + elapsed / 1000, image, lambda _, seen=visible: poses if seen else []
        )
        if events and limit is not None:
            break
    return events


def evaluate(trace):
    coverage(trace)
    duration, times = trace["duration_ms"], trace["analyses_ms"]
    if duration < SPAN:
        raise ValueError("Need a trace of at least 30 seconds")
    first = []
    for i in range(OFFSETS):
        start = round((duration - SPAN) * (i + 0.5) / OFFSETS)
        trial = simulate(times, start, limit=SPAN)
        if trial:
            first.append(trial[0])
    first.sort()
    return {
        "duration_ms": duration,
        "starts": OFFSETS,
        "by_10s": sum(x <= 10000 for x in first),
        "by_15s": sum(x <= 15000 for x in first),
        "within_30s": len(first),
        "first_flag_p95_ms": first[math.ceil(len(first) * 0.95) - 1] if first else None,
        "first_flag_max_ms": max(first, default=None),
        "floor_unmapped_ms": simulate(times, 0),
        "floor_mapped_ms": simulate(times, 0, room=ROOM),
        "floor_hidden_1s_in_6_ms": simulate(times, 0, occlusion=True),
        "bed_unmapped_ms": simulate(times, 0, y=120),
        "bed_mapped_ms": simulate(times, 0, y=120, room=ROOM),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=OUTPUT / "followup-input.json")
    parser.add_argument("--output", type=Path, default=OUTPUT / "posture.json")
    args = parser.parse_args()
    result = {
        "scope": [
            "Synthetic horizontal landmarks using receiver timestamps only. No image inference, network or actual delivery.",
            "Each start assumes an already horizontal person with ideal visible landmarks and measures the first flag in 30 seconds.",
            "Whole trace counts include repeated flags after tracker resets for one person. Delivery may combine or suppress them.",
            "Hidden condition removes all poses during the final second of each six-second cycle. Furniture polygons are synthetic.",
        ],
        "input_sha256": digest(args.input),
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "cameras": [evaluate(trace) for trace in json.loads(args.input.read_text())],
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
