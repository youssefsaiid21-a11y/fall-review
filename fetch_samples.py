"""Research benchmark only. See README for URFD attribution and usage terms."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def fetch(name):
    dest = Path("samples") / (name + ".mp4")
    if not dest.is_file():
        tmp = dest.with_suffix(".part")
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--retry",
                "2",
                "--max-time",
                "90",
                f"https://fenix.ur.edu.pl/mkepski/ds/data/{name}-cam0.mp4",
                "-o",
                str(tmp),
            ],
            check=True,
        )
        tmp.replace(dest)
    print(name, dest.stat().st_size, flush=True)


if __name__ == "__main__":
    Path("samples").mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(
            pool.map(
                fetch,
                [
                    f"{kind}-{i:02}"
                    for i in range(1, 41)
                    for kind in ("fall", "adl")
                    if kind == "adl" or i <= 30
                ],
            )
        )
