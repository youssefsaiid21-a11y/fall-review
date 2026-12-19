"""Score manually reviewed recordings. Mark every target's onset and end in seconds."""

import argparse
import json
from pathlib import Path

from detector import analyze
from vision import Pose, frames


def score(records):
    totals = {
        "targets": 0,
        "matched": 0,
        "unmatched_flags": 0,
        "repeated_flags": 0,
        "negative_clips_with_no_pose": 0,
        "unmatched_on_negative_clips": 0,
    }
    negative_seconds = 0
    delays = []
    results = []
    for name, windows, report in records:
        duration = report["last_sample_s"] + 1 / 6
        for start, end in windows:
            if not 0 <= start < end <= duration + 0.01:
                raise ValueError(f"Invalid review window in {name}")
        totals["targets"] += len(windows)
        matched = set()
        unmatched = []
        if not windows:
            if report["frames_with_pose"]:
                negative_seconds += duration
            else:
                totals["negative_clips_with_no_pose"] += 1
        for event in report["events"]:
            t = event["time_s"]
            hits = [i for i, (start, end) in enumerate(windows) if start <= t <= end]
            first = next((i for i in hits if i not in matched), None)
            if first is not None:
                matched.add(first)
                delays.append(round(t - windows[first][0], 3))
            elif hits:
                totals["repeated_flags"] += 1
            else:
                totals["unmatched_flags"] += 1
                totals["unmatched_on_negative_clips"] += int(not windows)
                unmatched.append(t)
        totals["matched"] += len(matched)
        results.append(
            {
                "recording": name,
                "missed_windows": [
                    w for i, w in enumerate(windows) if i not in matched
                ],
                "unmatched_times": unmatched,
                **report,
            }
        )
    if not results:
        raise ValueError("Empty manifest")
    return {
        **totals,
        "missed": totals["targets"] - totals["matched"],
        "approx_negative_hours": round(negative_seconds / 3600, 5),
        "flags_per_negative_hour": round(
            3600 * totals["unmatched_on_negative_clips"] / negative_seconds, 3
        )
        if negative_seconds
        else None,
        "seconds_from_onset_to_flag": delays,
        "recordings": results,
    }


def runs(manifest, extended=False):
    model = Pose()
    root = manifest.parent
    for row in json.loads(manifest.read_text()):
        source = root / row["clip"]
        if not source.is_file():
            raise ValueError(f"Missing clip {source}")
        room = json.loads((root / row["room"]).read_text()) if row.get("room") else None
        yield (
            row["clip"],
            row["windows"],
            analyze(frames(source, model, rate=6), room, extended),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--extended",
        action="store_true",
        help="Include experimental slower descent rule",
    )
    args = parser.parse_args()
    print(json.dumps(score(runs(args.manifest, args.extended)), indent=2))
