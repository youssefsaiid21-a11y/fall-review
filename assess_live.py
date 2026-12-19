"""Bounded read-only sampling of authenticated pilot health. Never reads media."""

import argparse
import itertools
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx


def summarize(rows, fails):
    first, last = rows[0], rows[-1]
    duration = last[0] - first[0]
    report = {
        "seconds": round(duration, 1),
        "samples": len(rows),
        "unavailable_polls": fails,
        "max_sample_interval_s": round(
            max(b[0] - a[0] for a, b in itertools.pairwise(rows)), 2
        ),
        "telegram_online": sum(tg for _, _, tg in rows),
        "feeds": [],
    }
    overlaps = [
        sum(f["last_analyzed_s"] is None or f["last_analyzed_s"] > 2 for f in r)
        for _, r, _ in rows
    ]
    report.update(stale_concurrency={str(n): overlaps.count(n) for n in range(5)})
    for i, (start, end) in enumerate(zip(first[1], last[1])):
        data = [r[1][i] for r in rows]
        ages = [f["last_analyzed_s"] for f in data if f["last_analyzed_s"] is not None]
        stale = sum(t is None or t > 2 for t in [f["last_analyzed_s"] for f in data])
        total = end["processed"] - start["processed"]
        report["feeds"].append(
            {
                "slot": i + 1,
                "sessions_started": end["sessions"] - start["sessions"],
                "analyses": total,
                "hz": round(total / duration, 3),
                "skipped": end["skipped"] - start["skipped"],
                "stale_samples": stale,
                "stale_pct": round(100 * stale / len(data), 1),
                "mapped": end["mapped"],
                "age_max_s": max(ages, default=None),
                "age_p95_s": statistics.quantiles(ages, n=100)[94]
                if len(ages) > 1
                else None,
                "probe_fast_end": end.get("fast_probe"),
                "process_max_gap_s": end["max_analysis_gap_s"],
                "errors_seen": sum(bool(f.get("error")) for f in data),
                "view_warning_polls": (
                    sum(bool(f.get("quality_warning")) for f in data)
                    if "quality_warning" in end
                    else None
                ),
                "read_failures": end.get("read_failures", 0)
                - start.get("read_failures", 0)
                if "read_failures" in end
                else None,
                "model_failures": end.get("model_failures", 0)
                - start.get("model_failures", 0)
                if "model_failures" in end
                else None,
                "dispatch_failures": end.get("dispatch_failures", 0)
                - start.get("dispatch_failures", 0)
                if "dispatch_failures" in end
                else None,
            }
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=240)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--timing",
        type=Path,
        help="Save the last five minutes of anonymous analysis times",
    )
    args = parser.parse_args()
    if args.output.exists() or (args.timing and args.timing.exists()):
        parser.error("Choose new output paths")
    if not 10 <= args.seconds <= 3600:
        parser.error("choose 10 to 3600 s")
    path = Path("private")
    url = "https://" + (path / "hetzner-host").read_text().strip()
    rows = []
    fails = 0
    names = None
    start = datetime.now(UTC).isoformat(timespec="seconds")
    with httpx.Client(
        base_url=url, headers={"origin": url}, trust_env=False, timeout=6
    ) as client:
        client.post(
            "/api/login", json={"key": (path / "owner-key").read_text().strip()}
        ).raise_for_status()
        until = time.monotonic() + args.seconds
        while True:
            tick = time.monotonic()
            try:
                response = client.get("/api/status")
                response.raise_for_status()
                s = response.json()
                feeds = s["feeds"]
                seq = [f["name"] for f in feeds]
                if (
                    len(seq) != 4
                    or len(set(seq)) != 4
                    or not s["linked"]
                    or (names and names != seq)
                ):
                    raise SystemExit("Selection changed. Run a new window.")
                if rows and any(
                    f["processed"] < old["processed"]
                    for f, old in zip(feeds, rows[-1][1])
                ):
                    raise SystemExit("Counter reset. Run a new window.")
                names = seq
                rows.append((time.monotonic(), feeds, s["telegram"]["online"]))
            except httpx.HTTPError:
                fails += 1
            if time.monotonic() >= until:
                break
            time.sleep(max(0, tick + 1 - time.monotonic()))
        if args.timing:
            response = client.get("/api/timing")
            response.raise_for_status()
            series = response.json()
            if len(series) != 4 or not all(
                set(item) == {"duration_ms", "analyses_ms"} for item in series
            ):
                raise SystemExit("Unexpected timing data")
            with args.timing.open("x") as target:
                json.dump(series, target)
    if len(rows) < 2:
        raise SystemExit("Too few samples")
    result = {"utc_start": start, **summarize(rows, fails)}
    with args.output.open("x") as target:
        json.dump(result, target, indent=2)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
