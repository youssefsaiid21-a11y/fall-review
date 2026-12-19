"""Replay only previously seen clips. These are engineering checks, not new validation."""

import json
import time
from pathlib import Path

from detector import analyze
from vision import Pose, frames


def main():
    model = Pose(nano=True)
    out = []
    start = time.monotonic()
    for sample in json.loads(Path("held-out.json").read_text())["clips"]:
        path = Path("samples") / (sample["clip"] + ".mp4")
        recording = list(
            frames(path, lambda img: model(img[:, img.shape[1] // 2 :]), rate=6)
        )
        for frame in recording:
            frame["size"][0] //= 2
        r = analyze(recording)
        out.append(dict(clip=sample["clip"], fall=sample["fall"], **r))
        print(path, round(time.monotonic() - start, 1), flush=True)
    Path("nano-replay.json").write_text(
        json.dumps(
            {"model": "yolov8n-pose", "status": "previously seen clips", "clips": out},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
