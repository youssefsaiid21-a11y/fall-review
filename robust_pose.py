"""Re-evaluate the CPU wide pose model on the 70 previously used URFD clips, offline."""

import hashlib
import json
import os
from pathlib import Path

import cv2
import onnxruntime as ort

import vision

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "samples"
CACHE = SAMPLES / "wide6"
OUTPUT = ROOT / "robustness"
RATE = 6


def cases():
    for kind, count in (("fall", 30), ("adl", 40)):
        for i in range(1, count + 1):
            yield (
                f"{kind}-{i:02}",
                kind == "fall",
                "development" if i % 2 else "held-out",
            )


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract(transform=None, variant=None, *, split=None):
    """Cache RGB-half detections only, keyed by clip, model and preprocessing."""
    os.environ["POSE_THREADS"] = "1"
    model = vision.Pose(wide=True)
    metadata = {
        "model_sha256": vision.WIDE_SHA,
        "input_wh": [model.width, model.height],
        "providers": model.session.get_providers(),
        "pose_threads": 1,
        "rate_hz": RATE,
        "crop": "right half RGB",
        "vision_sha256": digest(Path(vision.__file__)),
        "opencv": cv2.__version__,
        "onnxruntime": ort.__version__,
    }
    directory = CACHE
    if transform is not None:
        if not variant or not variant.isidentifier():
            raise ValueError("Every image transform requires a distinct cache key")
        directory = CACHE / variant
        metadata["image_transform"] = variant
    directory.mkdir(parents=True, exist_ok=True)

    def infer(composite):
        rgb = composite[:, composite.shape[1] // 2 :]
        return model(transform(rgb) if transform is not None else rgb)

    clips, hashes = {}, {}
    for clip, _, group in cases():
        if split is not None and split != group:
            continue
        path = SAMPLES / f"{clip}.mp4"
        hashes[clip] = digest(path)
        stamp = dict(metadata, clip_sha256=hashes[clip])
        cache = directory / f"{clip}.json"
        if cache.exists():
            try:
                saved = json.loads(cache.read_text())
                if saved["source"] == stamp and saved["frames"]:
                    clips[clip] = saved["frames"]
                    continue
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
        sequence = list(vision.frames(path, infer, rate=RATE))
        for frame in sequence:
            if frame["size"] != [640, 240]:
                raise ValueError(f"Unexpected composite dimensions for {clip}")
            frame["size"] = [320, 240]
        temp = cache.with_suffix(".tmp")
        temp.write_text(json.dumps({"source": stamp, "frames": sequence}))
        temp.replace(cache)
        clips[clip] = sequence
        print(f"{clip}  {len(sequence)} samples", flush=True)
    metadata["dataset_sha256"] = hashlib.sha256(
        json.dumps(hashes, sort_keys=True).encode()
    ).hexdigest()
    return clips, metadata


# Sweep offsets independently of all labels and predictions. Each clip starts fresh.
SCENARIOS = {
    "clean": (1, "6 Hz cached wide pose detections"),
    "jitter": (10, "Arrival delays uniform in [0, 100] ms, seeded by clip and trial"),
    "drop_one_in_six": (6, "Drop one of every six samples, all six offsets"),
    "three_hz": (2, "Retain alternating samples, both offsets"),
    "missing_poses": (
        30,
        "Empty poses for 3 consecutive samples every 30, all offsets",
    ),
    "blackout": (55, "Drop 5 s every 55 s, all integer-second start offsets"),
}


def perturb(sequence, clip, scenario, trial):
    import random

    if scenario == "clean":
        return sequence
    if scenario == "jitter":
        rng = random.Random(f"wide-v1/{clip}/{trial}")
        return [dict(f, t=f["t"] + 0.100 * rng.random()) for f in sequence]
    if scenario == "drop_one_in_six":
        return [f for i, f in enumerate(sequence) if i % 6 != trial]
    if scenario == "three_hz":
        return sequence[trial::2]
    if scenario == "missing_poses":
        return [
            dict(f, people=[]) if (i - trial) % 30 < 3 else f
            for i, f in enumerate(sequence)
        ]
    if scenario == "blackout":
        return [f for f in sequence if (f["t"] - trial) % 55 >= 5]
    raise ValueError(f"Unknown scenario {scenario}")


def replay(sequence):
    """Use the live process and gap reset, with cached poses and a local event sink."""
    import numpy as np

    from live_worker import Feed

    events = []

    def capture(_device, _name, reason):
        events.append({"time_s": round(feed.last_processed - 1, 3), "reason": reason})

    feed = Feed(None, "offline", "URFD", capture)
    usable = resets = 0
    if sequence:
        w, h = sequence[0]["size"]
        image = np.empty((h, w, 3), dtype=np.uint8)
        for frame in sequence:
            previous = feed.detector
            before = previous.usable
            # Keep the first timestamp nonzero. Feed uses zero for startup.
            feed.process(frame["t"] + 1, image, lambda _img, f=frame: f["people"])
            if previous is not feed.detector:
                resets += 1
                before = 0
            usable += feed.detector.usable - before
    return {
        "events": events,
        "frames": feed.processed,
        "frames_with_pose": usable,
        "resets": resets,
    }


def measure(sequence, clip, scenario, clean):
    """Count every replay, including fully blind trials and unchanged offsets."""
    runs = SCENARIOS[scenario][0]
    flagged = no_frames = no_pose = resets = affected = affected_flags = 0
    for trial in range(runs):
        variant = perturb(sequence, clip, scenario, trial)
        changed = variant != sequence
        result = replay(variant) if changed else clean
        flagged += bool(result["events"])
        no_frames += not result["frames"]
        no_pose += not result["frames_with_pose"]
        resets += result["resets"]
        affected += changed
        affected_flags += changed and bool(result["events"])
    return {
        "flagged": flagged,
        "no_frames": no_frames,
        "no_pose": no_pose,
        "resets": resets,
        "affected": affected,
        "affected_flagged": affected_flags,
    }


def summarize(rows, scenario):
    runs = SCENARIOS[scenario][0]
    out = {}
    for fall, label in [(True, "fall"), (False, "adl")]:
        cases = [row for row in rows if row["fall"] == fall]
        scores = [row["trials"][scenario] for row in cases]
        totals = {key: sum(r[key] for r in scores) for key in scores[0]}
        total_runs = len(scores) * runs
        out[label] = dict(
            runs=total_runs,
            **totals,
            flagged_fraction=round(totals["flagged"] / total_runs, 4),
            lost_flags=sum(
                runs - item["flagged"]
                for row, item in zip(cases, scores)
                if row["clean"]["events"]
            ),
            new_flags=sum(
                item["flagged"]
                for row, item in zip(cases, scores)
                if not row["clean"]["events"]
            ),
        )
    return out


def evaluate(clips, metadata):
    import detector
    import live_worker

    report = {
        "dataset": "URFD camera 0. Both splits previously seen. Odd development, even held-out.",
        "scope": [
            "Any Feed flag anywhere in a clip counts. No onset annotations or room masks.",
            "Cached 320 x 240 RGB poses. No live decoding, cameras, notification or timing tests.",
            "Stress changes timestamps, available frames or poses after inference. No pixel occlusion simulated.",
            "Trials reuse clips and are not independent. Clips are shorter than a 55 s cycle.",
            "A no_pose trial has zero usable poses, including no_frames trials. It stays in the denominator.",
            "Affected trials differ from the clean input. Flag losses and gains compare to the same clean clip.",
        ],
        "inference": metadata,
        "detector_sha256": digest(Path(detector.__file__)),
        "live_worker_sha256": digest(Path(live_worker.__file__)),
        "scenarios": {
            key: {"runs_per_clip": count, "method": method}
            for key, (count, method) in SCENARIOS.items()
        },
        "splits": {},
    }
    for split in ("development", "held-out"):
        rows = []
        for clip, fall, group in cases():
            if split != group:
                continue
            sequence = clips[clip]
            clean = replay(sequence)
            trials = {key: measure(sequence, clip, key, clean) for key in SCENARIOS}
            rows.append({"clip": clip, "fall": fall, "clean": clean, "trials": trials})
        summary = {key: summarize(rows, key) for key in SCENARIOS}
        report["splits"][split] = {
            "summary": summary,
            "missed": [
                r["clip"] for r in rows if r["fall"] and not r["clean"]["events"]
            ],
            "false_flags": [
                r["clip"] for r in rows if not r["fall"] and r["clean"]["events"]
            ],
            "approx_nonfall_s": round(
                sum(r["clean"]["frames"] for r in rows if not r["fall"]) / RATE, 2
            ),
            "clips": rows,
        }
    return report


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT / "wide-current.json")
    args = parser.parse_args()
    report = evaluate(*extract())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    for name, split in report["splits"].items():
        print(name, "missed", split["missed"], "false flags", split["false_flags"])
        for key, result in split["summary"].items():
            print(
                key,
                *(f"{label} {s['flagged']}/{s['runs']}" for label, s in result.items()),
            )


if __name__ == "__main__":
    main()
