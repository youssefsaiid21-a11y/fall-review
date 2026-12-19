"""Run one preselected offline luminance experiment on odd development clips only.

Run POSE_THREADS=1 .venv/bin/python -m robustness.luminance from the project root.
No model or detector thresholds change. No camera or notification connection.
"""

import hashlib
import inspect
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

import vision
from robust_image import dark_mono, summarize
from robust_pose import OUTPUT, RATE, SAMPLES, cases, digest, extract, replay

SPLIT = "development"


def decision(image):
    """Classify an 8-bit BGR frame without looking at any detections."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if gray.mean() > 70 or np.ptp(image, axis=2).mean() > 5:
        return "unchanged"
    low, high = np.percentile(gray, [5, 95])
    if high > 110:
        return "unchanged"
    return "low_contrast" if high - low < 20 else "lift"


def lift(image):
    if decision(image) == "lift":
        return cv2.convertScaleAbs(image, alpha=2.5)
    return image


def dim_lift(image):
    return lift(dark_mono(image))


def prepare():
    """Keep every input split restricted to odd numbers, including pose extraction."""
    dark_hash = hashlib.sha256(inspect.getsource(dark_mono).encode()).hexdigest()
    source = "".join(
        inspect.getsource(f) for f in (decision, lift, dim_lift, dark_mono)
    )
    version = hashlib.sha256(source.encode()).hexdigest()[:16]
    return {
        "clean": extract(split=SPLIT),
        "dim": extract(dark_mono, f"dark_mono_{dark_hash[:16]}", split=SPLIT),
        "dim_lift": extract(dim_lift, f"dim_lift_{version}", split=SPLIT),
        "clean_lift": extract(lift, f"clean_lift_{version}", split=SPLIT),
    }


def count_actions(clip):
    """Count branch decisions independently of detections and pose caching."""
    counts = {"clean": Counter(), "dim": Counter()}

    def inspect_image(composite):
        image = composite[:, composite.shape[1] // 2 :]
        counts["clean"][decision(image)] += 1
        counts["dim"][decision(dark_mono(image))] += 1
        return []

    for _ in vision.frames(SAMPLES / f"{clip}.mp4", inspect_image, rate=RATE):
        pass
    return counts


def evaluate():
    import detector
    import live_worker

    data = prepare()
    rows = []
    decisions = {"clean": Counter(), "dim": Counter()}
    for clip, fall, group in cases():
        if group != SPLIT:
            continue
        actions = count_actions(clip)
        row = {"clip": clip, "fall": fall, "actions": actions}
        times = [frame["t"] for frame in data["clean"][0][clip]]
        for key, counts in actions.items():
            if counts.total() != len(times):
                raise ValueError(f"Inconsistent action count in {clip}")
            decisions[key].update(counts)
        for key, (sequences, metadata) in data.items():
            if metadata["dataset_sha256"] != data["clean"][1]["dataset_sha256"]:
                raise ValueError("Dataset changed during replay")
            if [f["t"] for f in sequences[clip]] != times:
                raise ValueError(f"Inconsistent sampling in {clip}")
            row[key] = replay(sequences[clip])
        rows.append(row)
    # Reuse the image summary, pairing each correction to its actual input.
    summary = {}
    for key in data:
        paired = [dict(r, clean=r["dim"]) for r in rows] if key == "dim_lift" else rows
        summary[key] = summarize(paired, key)
    return {
        "scope": [
            "URFD camera 0 RGB half, odd development only. Each clip counts once per condition.",
            "A dim simulation uses 35% intensity monochrome with JPEG quality 30.",
            "An 8-bit frame with mean luminance <=70, p95 <=110 and mean channel spread <=5 is eligible.",
            "If p95 minus p5 is below 20 record low_contrast and keep original input. Otherwise multiply by 2.5 with saturation.",
            "Clip flags use Feed.process with no room maps. No cameras or notification tests.",
            "Gains and losses compare dim_lift to dim and other conditions to clean.",
            "Synthetic degradation and hand-selected thresholds can overstate generalization to real conditions.",
        ],
        "split": SPLIT,
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "inference": {name: source for name, (_, source) in data.items()},
        "actions": decisions,
        "summary": summary,
        "clips": rows,
    }


if __name__ == "__main__":
    result = evaluate()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "luminance-development.json").write_text(
        json.dumps(result, separators=(",", ":")) + "\n"
    )
    print(result["actions"])
    for key, group in result["summary"].items():
        print(key, group)
