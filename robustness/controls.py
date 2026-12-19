"""Two fixed image controls. Run POSE_THREADS=1 .venv/bin/python -m robustness.controls."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2

from robust_image import dark_mono, summarize, transformed
from robust_pose import OUTPUT, cases, digest, extract, replay


def mono_only(image):
    """Full brightness, BGR to grayscale and back to BGR. No additional encoding."""
    return cv2.cvtColor(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def jpeg_only(image):
    """Full brightness color, JPEG quality 30, decode to BGR."""
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 30])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return cv2.imdecode(encoded, cv2.IMREAD_COLOR)


def evaluate():
    import detector
    import live_worker

    controls = (mono_only, jpeg_only)
    with ThreadPoolExecutor(max_workers=2) as workers:
        trials = dict(
            zip((f.__name__ for f in controls), workers.map(transformed, controls))
        )
    trials = {"clean": extract(), **trials, "dark_mono": transformed(dark_mono)}
    if len({meta["dataset_sha256"] for _, meta in trials.values()}) != 1:
        raise ValueError("Source data changed between conditions")
    result = {
        "dataset": "Previously used URFD camera 0 RGB half. Development odd, held-out even.",
        "scope": [
            "Fixed offline simulations at 6 Hz. A flag anywhere in a clip counts.",
            "Each new control changes just one aspect of the decoded color frame.",
            "The combined simulation confounds dimming with grayscale and JPEG. This comparison does not identify interaction effects or isolate dimming.",
            "Zero-pose clips remain in the denominator. Gains and losses compare with the same clean clip.",
        ],
        "methods": {f.__name__: f.__doc__ for f in (*controls, dark_mono)},
        "inference": {key: meta for key, (_, meta) in trials.items()},
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "splits": {},
    }
    for split in ("development", "held-out"):
        rows = []
        for clip, fall, group in cases():
            if group != split:
                continue
            row = {"clip": clip, "fall": fall}
            expected = [f["t"] for f in trials["clean"][0][clip]]
            for key, (clips, _) in trials.items():
                if [f["t"] for f in clips[clip]] != expected:
                    raise ValueError(f"Unexpected sampling in {clip}")
                row[key] = replay(clips[clip])
            rows.append(row)
        summary = {key: summarize(rows, key) for key in trials}
        result["splits"][split] = {"summary": summary, "clips": rows}
    return result


if __name__ == "__main__":
    report = evaluate()
    (OUTPUT / "controls.json").write_text(
        json.dumps(report, separators=(",", ":")) + "\n"
    )
    for key, split in report["splits"].items():
        for variant, group in split["summary"].items():
            fall, adl = group["fall"], group["adl"]
            print(
                key,
                variant,
                "fall",
                fall["flagged"],
                "ADL",
                adl["flagged"],
                "fall frames",
                fall["frames_with_pose"],
                "/",
                fall["frames"],
            )
