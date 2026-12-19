"""Replay the frozen test poses through the live worker without sending alerts."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

from live_worker import Feed


def verify():
    baseline = json.loads(Path("held-out.json").read_text())
    cases = baseline["clips"]
    if len(cases) != 35 or len({r["clip"] for r in cases}) != 35:
        raise ValueError("Expected all 35 distinct holdout clips")
    outcomes = Counter()
    missed = []
    for row in cases:
        clip = row["clip"]
        frames = json.loads((Path("samples/rgb6") / (clip + ".json")).read_text())
        flags = []
        feed = Feed(
            None,
            "replay",
            clip,
            lambda device, name, reason, flags=flags: flags.append(reason),
        )
        for frame in frames:
            width, height = frame["size"]
            image = np.empty((height, width, 3), dtype=np.uint8)
            feed.process(frame["t"], image, lambda im, frame=frame: frame["people"])
        if (
            flags != [event["reason"] for event in row["events"]]
            or feed.processed != row["frames"]
        ):
            raise ValueError(f"Live decisions differ on {clip}")
        if row["fall"]:
            outcomes[flags[0] if flags else "missed"] += 1
            if not flags:
                missed.append(clip)
        else:
            outcomes["false_flag" if flags else "quiet"] += 1
    hits = sum(row["fall"] and bool(row["events"]) for row in cases)
    falls = sum(row["fall"] for row in cases)
    ci = binomtest(hits, falls).proportion_ci()
    return {
        "clips_verified": len(cases),
        "fall_clips_flagged": hits,
        "fall_clips": falls,
        "exact_95pct_binomial_interval": [round(x, 4) for x in ci],
        "outcomes": dict(outcomes),
        "missed_clips": missed,
        "nonfall_seconds": baseline["summary"]["approx_nonfall_seconds"],
        "scope": "Replay of cached 6 Hz poses. No live camera, inference timing, push delivery or new independent data.",
    }


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
