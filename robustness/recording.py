"""In-memory replay of one Ring interval using the current room configuration."""

import argparse
import io
import ipaddress
import json
import os
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from detector import Observation
from live_worker import Feed
from vision import Pose

ROOT = Path(__file__).resolve().parents[1]


def retrieve(name, start, seconds):
    if start.utcoffset() is None:
        raise ValueError("Please include a UTC offset")
    ms = round(start.timestamp() * 1000)
    private = ROOT / "private"
    host = str(ipaddress.IPv4Address((private / "hetzner-ip").read_text().strip()))
    cmd = "cd /opt/fall-review && ulimit -c 0 && " + shlex.join(
        ["venv/bin/python", "-B", "-", name, str(ms), str(seconds)]
    )
    remote = subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "UserKnownHostsFile=" + str(private / "known_hosts"),
            "-i",
            str(private / "pilot_ed25519"),
            "root@" + host,
            cmd,
        ],
        input=(ROOT / "deploy/export_clip.py").read_bytes(),
        capture_output=True,
        check=False,
        timeout=105,
    )
    if remote.returncode:
        msg = remote.stderr.decode(errors="ignore").strip().splitlines()
        err = (
            msg[-1]
            if msg and msg[-1].startswith(("Ring HTTP ", "Clip unavailable ("))
            else "Secure retrieval failed"
        )
        raise RuntimeError(err)
    head, video = remote.stdout.split(b"\n", 1)
    meta = json.loads(head)
    meta["offset_ms"] = meta["start_ms"] - ms
    return meta, video


def sample(video, model, phases=4, *, start_seconds=0):
    if not np.isfinite(start_seconds) or start_seconds < 0 or phases < 1:
        raise ValueError("Invalid recording offset or phase count")
    runs = [[] for _ in range(phases)]
    due = [start_seconds + i / (phases * 6) for i in range(phases)]
    first = last = None
    with av.open(io.BytesIO(video), format="mp4") as media:
        for frame in media.decode(video=0):
            if frame.time is None:
                raise ValueError("Missing recording timestamp")
            if first is None:
                first = frame.time
            t = frame.time - first
            if last is not None and t <= last:
                raise ValueError("Non-increasing timestamps")
            last = t
            active = [i for i, d in enumerate(due) if t + 1e-6 >= d]
            if not active:
                continue
            image = frame.to_ndarray(format="bgr24")
            people = model(image)
            for i in active:
                runs[i].append((t, (frame.width, frame.height), people))
                due[i] = (t if t - due[i] >= 1 / 6 else due[i]) + 1 / 6
    if not all(runs):
        raise ValueError("Insufficient video")
    return last, runs


def replay(frames, room):
    events = []

    def capture(_, __, reason):
        events.append([round(feed.last_processed - 1, 3), reason])

    feed = Feed(None, "offline", "offline", capture, room=room)
    usable = 0
    for t, (w, h), people in frames:
        # Geometry only. Poses have already been inferred from the decoded frame.
        image = np.broadcast_to(np.uint8(0), (h, w, 3))
        prev = feed.detector
        previous = prev.usable
        feed.process(1 + t, image, lambda _, p=people: p)
        usable += feed.detector.usable - (previous if prev is feed.detector else 0)
    return {"events": events, "with_pose": usable, "samples": len(frames)}


def compare(runs, room):
    result = {"current": [replay(run, room) for run in runs]}
    with patch.object(Observation, "resting_flat", Observation.flat):
        result["pre_calibration"] = [replay(run, None) for run in runs]
        if room and len(room.get("support", [])) > 1:
            previous = dict(room, support=room["support"][:1])
            result["first_surface_only"] = [replay(run, previous) for run in runs]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("camera")
    parser.add_argument("start", type=datetime.fromisoformat)
    parser.add_argument("seconds", type=int, choices=range(1, 121), metavar="SECONDS")
    parser.add_argument("--phases", type=int, choices=[1, 2, 4], default=4)
    args = parser.parse_args()
    os.environ["POSE_THREADS"] = "1"
    meta, video = retrieve(args.camera, args.start, args.seconds)
    room = meta.pop("room")
    meta["start"] = datetime.fromtimestamp(meta.pop("start_ms") / 1000, UTC).isoformat()
    print(json.dumps(meta), flush=True)
    last, runs = sample(video, Pose(wide=True), args.phases)
    print(
        json.dumps({"decoded_span_s": round(last, 3), "replays": compare(runs, room)})
    )


if __name__ == "__main__":
    main()
