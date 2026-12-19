"""Cache research set only for faster iterations."""

import json
from pathlib import Path

from vision import Pose, frames

if __name__ == "__main__":
    model = Pose()
    cache = Path("samples/rgb6")
    cache.mkdir(exist_ok=True, parents=True)
    for path in sorted(
        Path("samples").glob("*.mp4"),
        key=lambda p: (int(p.stem[-2:]) % 2 == 0, int(p.stem[-2:]), p.stem),
    ):
        dest = cache / (path.stem + ".json")
        if not dest.exists():
            data = list(
                frames(path, lambda img: model(img[:, img.shape[1] // 2 :]), rate=6)
            )
            for frame in data:
                frame["size"][0] //= 2
            dest.write_text(json.dumps(data))
            print(dest, len(data), sum(bool(f["people"]) for f in data), flush=True)
