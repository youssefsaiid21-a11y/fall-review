"""Measure paced H.264 decode and pose inference without connecting to Ring."""

import argparse
import io
import json
import threading
import time

import av
import numpy as np

from live_worker import Feed


def synthetic_clip():
    """Build one second of moving 1080p test patterns in memory."""
    data = io.BytesIO()
    with av.open(data, "w", format="mp4") as mux:
        video = mux.add_stream("libx264", rate=30)
        video.cctx.width, video.cctx.height = 1920, 1080
        video.cctx.pix_fmt = "yuv420p"
        video.cctx.options = {"preset": "ultrafast", "crf": "26"}
        video.cctx.thread_count = 2
        pattern = (
            np.random.default_rng(12)
            .integers(0, 256, size=(135, 240, 3), dtype=np.uint8)
            .repeat(8, axis=0)
            .repeat(8, axis=1)
        )
        for i in range(30):
            image = pattern.copy()
            image[360:860, 16 * i : 16 * i + 256] = pattern[80:580, 80:336]
            frame = av.VideoFrame.from_ndarray(image, format="rgb24")
            for packet in video.encode(frame):
                mux.mux(packet)
        for packet in video.encode():
            mux.mux(packet)
    return data.getvalue()


def measure(clip, cameras, seconds):
    class Offline:
        def access(self):
            return ""

    done = [threading.Event() for _ in range(cameras)]
    starts = [0.0] * cameras
    barrier = threading.Barrier(cameras, timeout=40)

    def frames(camera, token, stop):
        finished = done[int(camera)]
        if finished.is_set():
            return
        barrier.wait()
        begin = starts[int(camera)] = time.monotonic()
        for second in range(seconds):
            with av.open(io.BytesIO(clip), "r") as source:
                for i, frame in enumerate(source.decode(video=0)):
                    if stop.wait(max(0.0, begin + second + i / 30 - time.monotonic())):
                        return
                    if i % 5 == 0:
                        yield time.monotonic(), frame.to_ndarray(format="bgr24")
        finished.set()

    feeds = [
        Feed(Offline(), str(i), f"Test {i + 1}", lambda *args: None, reader=frames)
        for i in range(cameras)
    ]
    try:
        for feed in feeds:
            feed.start()
        for event in done:
            if not event.wait(seconds + 45):
                raise RuntimeError("Camera simulation stalled")
        for feed in feeds:
            deadline = time.monotonic() + 3
            while (
                feed.processed + feed.dropped < seconds * 6
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            result = feed.summary()
            print(
                json.dumps(
                    {
                        "cameras": cameras,
                        "feed": feed.name,
                        "target_frames": 6 * seconds,
                        "processed": result["processed"],
                        "skipped": result["skipped"],
                        "longest_analysis_gap_s": result["max_analysis_gap_s"],
                        "input_seconds": round(
                            feed.last - starts[int(feed.device)] + 1 / 6, 2
                        ),
                        "error": result["error"],
                    }
                ),
                flush=True,
            )
    finally:
        for feed in feeds:
            feed.stop.set()
            for thread in feed.threads:
                thread.join(timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument(
        "--cameras",
        type=int,
        choices=range(1, 5),
        help="Simulate this many cameras (default runs 1 and 2 separately)",
    )
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error("Choose between 1 and 600 seconds")
    clip = synthetic_clip()
    for count in ((args.cameras,) if args.cameras else (1, 2)):
        measure(clip, count, args.seconds)
