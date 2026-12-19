"""Clip-level research evaluation. Odd-numbered clips for tuning, even for testing."""

import argparse
import json
from pathlib import Path

from detector import analyze


def benchmark(split, extended=False):
    rows = []
    for kind, n in [("fall", 30), ("adl", 40)]:
        for i in range(1 if split == "dev" else 2, n + 1, 2):
            name = f"{kind}-{i:02}"
            path = Path("samples/rgb6") / (name + ".json")
            data = json.loads(path.read_text())
            rows.append(
                dict(clip=name, fall=kind == "fall", **analyze(data, extended=extended))
            )
    counts = {}
    for key, truth, detected in [
        ("tp", True, True),
        ("fn", True, False),
        ("fp", False, True),
        ("tn", False, False),
    ]:
        counts[key] = sum(
            r["fall"] == truth and bool(r["events"]) == detected for r in rows
        )
    counts["sensitivity"] = round(counts["tp"] / (counts["tp"] + counts["fn"]), 4)
    counts["specificity"] = round(counts["tn"] / (counts["tn"] + counts["fp"]), 4)
    counts["no_pose_clips"] = sum(r["frames_with_pose"] == 0 for r in rows)
    counts["approx_nonfall_seconds"] = round(
        sum(r["frames"] / 6 for r in rows if not r["fall"]), 2
    )
    return {
        "dataset": "URFD camera 0 RGB video",
        "split": split,
        **({"status": "exploratory replay after seeing misses"} if extended else {}),
        "rate_hz": 6,
        "summary": counts,
        "clips": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["dev", "test"])
    parser.add_argument(
        "--extended",
        action="store_true",
        help="Include experimental slower descent rule",
    )
    args = parser.parse_args()
    report = benchmark(args.split, args.extended)
    print(json.dumps(report, indent=2))
