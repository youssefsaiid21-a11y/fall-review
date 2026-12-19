"""Run one recording per batch job. Emit a single JSON result to stdout."""

import argparse
import json
from pathlib import Path

from detector import analyze
from vision import Pose, frames

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument(
        "--room", type=Path, help="JSON normalized polygons for this camera"
    )
    parser.add_argument(
        "--extended",
        action="store_true",
        help="Include experimental slower descent rule",
    )
    args = parser.parse_args()
    if not args.clip.is_file():
        parser.error("Expected a local recording")
    room = json.loads(args.room.read_text()) if args.room else None
    print(
        json.dumps(
            analyze(frames(args.clip, Pose(), rate=6), room, args.extended), indent=2
        )
    )
