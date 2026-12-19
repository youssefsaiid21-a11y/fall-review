"""Compare the live and experimental rules on identical local URFD poses."""

import json
import random

from detector import analyze
from robust_pose import cases, extract


def schedules(frames):
    yield "original", frames
    for offset in range(2):
        yield "3hz", frames[offset::2]
    rng = random.Random(913)
    for _ in range(10):
        yield "dropped", [f for f in frames if rng.random() > 0.2]


def compare(clips):
    counts = {}
    for name, fall, _ in cases():
        for scenario, frames in schedules(clips[name]):
            row = counts.setdefault(scenario, {}).setdefault(
                "fall" if fall else "ordinary",
                dict(runs=0, default_flags=0, experimental_flags=0, lost=0, gained=0),
            )
            row["runs"] += 1
            default, candidate = (
                bool(frames and analyze(frames, extended=flag)["events"])
                for flag in (False, True)
            )
            row["default_flags"] += default
            row["experimental_flags"] += candidate
            row["lost"] += default and not candidate
            row["gained"] += candidate and not default
    return counts


if __name__ == "__main__":
    clips, _ = extract()
    print(json.dumps(compare(clips), indent=2))
