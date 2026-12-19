"""Replay the same previously seen URFD clips with two fixed image degradations.

Run POSE_THREADS=1 .venv/bin/python robust_image.py after local model and clip setup.
The only persistent image-derived data are public research pose caches and metrics.
"""

import hashlib
import inspect
from pathlib import Path

import cv2

from robust_pose import extract


def dark_mono(image):
    """BGR to gray, 35% intensity, JPEG quality 30, decode to BGR."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    dim = cv2.convertScaleAbs(gray, alpha=0.35)
    ok, encoded = cv2.imencode(".jpg", dim, [cv2.IMWRITE_JPEG_QUALITY, 30])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return cv2.imdecode(encoded, cv2.IMREAD_COLOR)


def reduced_blur(image):
    """Area resize to 96x72, 5x5 Gaussian blur sigma 1, bilinear resize to 320x240."""
    low = cv2.resize(image, (96, 72), interpolation=cv2.INTER_AREA)
    blurred = cv2.GaussianBlur(low, (5, 5), 1.0)
    return cv2.resize(blurred, (320, 240), interpolation=cv2.INTER_LINEAR)


def transformed(transform):
    version = hashlib.sha256(inspect.getsource(transform).encode()).hexdigest()
    return extract(transform, f"{transform.__name__}_{version[:16]}")


def summarize(rows, name):
    groups = {}
    for fall, key in [(True, "fall"), (False, "adl")]:
        selected = [row for row in rows if row["fall"] == fall]
        results = [row[name] for row in selected]
        groups[key] = {
            "runs": len(results),
            "flagged": sum(bool(r["events"]) for r in results),
            "no_pose": sum(not r["frames_with_pose"] for r in results),
            "frames": sum(r["frames"] for r in results),
            "frames_with_pose": sum(r["frames_with_pose"] for r in results),
            "errors": [
                row["clip"] for row in selected if bool(row[name]["events"]) != fall
            ],
            "lost_flags": [
                row["clip"]
                for row in selected
                if row["clean"]["events"] and not row[name]["events"]
            ],
            "new_flags": [
                row["clip"]
                for row in selected
                if not row["clean"]["events"] and row[name]["events"]
            ],
        }
    return groups


def evaluate():
    import detector
    import live_worker
    from robust_pose import cases, digest, replay

    transforms = (dark_mono, reduced_blur)
    report = {
        "dataset": "URFD camera 0. Previously seen odd development and even held-out clips.",
        "scope": [
            "Fixed image simulations before wide model inference. No camera, network or notification tests.",
            "Synthetic image loss is not a measurement of night vision, lens performance or live compression.",
            "Same 6 Hz samples per variant. No room masks, onset scoring or post-inference perturbations.",
            "Any flag in a clip counts. Zero usable pose clips stay in the denominator.",
            "Error IDs are misses for fall clips and false flags for daily activity (adl) clips.",
        ],
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "methods": {f.__name__: f.__doc__ for f in transforms},
        "splits": {},
    }
    datasets = {"clean": extract()}
    for transform in transforms:
        datasets[transform.__name__] = transformed(transform)
    report["inference"] = {name: source for name, (_, source) in datasets.items()}
    for split in ("development", "held-out"):
        rows = []
        for clip, fall, group in cases():
            if split != group:
                continue
            row = {"clip": clip, "fall": fall}
            timestamps = [f["t"] for f in datasets["clean"][0][clip]]
            for name, (clips, source) in datasets.items():
                if source["dataset_sha256"] != datasets["clean"][1]["dataset_sha256"]:
                    raise ValueError("Source clips changed during replay")
                if [f["t"] for f in clips[clip]] != timestamps:
                    raise ValueError(f"Sample times changed for {name} / {clip}")
                row[name] = replay(clips[clip])
            rows.append(row)
        report["splits"][split] = {
            "summary": {name: summarize(rows, name) for name in datasets},
            "clips": rows,
        }
    return report


def main():
    import argparse
    import json

    from robust_pose import OUTPUT

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT / "image-current.json")
    args = parser.parse_args()
    report = evaluate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    for name, split in report["splits"].items():
        for method, groups in split["summary"].items():
            print(
                name,
                method,
                *(f"{label} {g['flagged']}/{g['runs']}" for label, g in groups.items()),
            )


if __name__ == "__main__":
    main()
