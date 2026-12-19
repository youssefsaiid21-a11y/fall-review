"""One video-only TLS reader and one latest-frame inference loop per camera."""

import logging
import os
import threading
import time
import zlib
from collections import deque
from queue import Empty, Full, Queue
from urllib.parse import quote

import av
import certifi
import numpy as np

from bedside import Companion
from detector import Detector
from vision import Pose

# Never forward FFmpeg diagnostics containing RTSP credentials.
av.logging.set_level(av.logging.PANIC)
logging.getLogger("libav").disabled = True


ROTATION_SECONDS = 55.0


def next_rotation(now, first_close):
    """Keep the planned close in its original slot even after slow reconnects."""
    if first_close is None:
        return now + ROTATION_SECONDS
    delay = (first_close - now) % ROTATION_SECONDS
    # If a retry opens just before its slot, don't immediately close it.
    return now + (delay if delay >= 8 else ROTATION_SECONDS)


def read_stream(device, token, stop, *, first_close=None, fast_probe=False):
    url = (
        "rtsps://video.rtsp.amazonvision.com:322/v1/devices/"
        + quote(device, safe="")
        + "/stream?token="
        + quote(token, safe="")
    )
    options = {
        "rtsp_transport": "tcp",
        "allowed_media_types": "video",
        "tls_verify": "1",
        "ca_file": certifi.where(),
    }
    if fast_probe:
        options.update(analyzeduration="300000", probesize="262144")
    start = time.monotonic()
    deadline = next_rotation(start, first_close)
    with av.open(url, format="rtsp", options=options, timeout=(12, 8)) as media:
        # Budget for connection setup as well as decoding. A slow open can
        # span a planned close, so allow a few frames before rescheduling.
        deadline = min(start + ROTATION_SECONDS, max(deadline, time.monotonic() + 4))
        if stop.is_set():
            return
        due = None
        for frame in media.decode(video=0):
            now = time.monotonic()
            if stop.is_set() or now >= deadline:
                return
            # Keep a fixed phase across non-divisible source rates such as 15 fps.
            # Restart the schedule after stalls instead of replaying a backlog.
            if due is None or now - due >= 1 / 6:
                due = now
            if now + 1e-6 >= due:
                due += 1 / 6
                yield now, frame.to_ndarray(format="bgr24")


def live_model():
    size = os.environ.get("POSE_SIZE", "small")
    if size not in {"small", "nano", "wide"}:
        raise ValueError("Unknown pose input")
    return Pose(nano=size == "nano", wide=size == "wide")


class Feed:
    def __init__(
        self,
        ring,
        device,
        name,
        notify,
        model_factory=live_model,
        reader=read_stream,
        room=None,
        first_close=None,
        stream_lock=None,
    ):
        self.ring, self.device, self.name, self.notify = ring, device, name, notify
        self.factory, self.reader = model_factory, reader
        self.first_close = first_close
        self.stream_lock = stream_lock or threading.Lock()
        self.prefer_fast = os.environ.get("RING_FAST_PROBE") == "1"
        self.fast_probe = self.prefer_fast
        self.read_failures = self.model_failures = self.dispatch_failures = 0
        self.reloading = False
        self.last_probe = None
        self.first_frame_s = None
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.q = Queue(maxsize=1)
        self.processed = self.dropped = self.sessions = 0
        self.last = self.worst_gap = self.last_processed = self.worst_analysis_gap = 0
        self.status = "starting"
        self.error = None
        self.started = time.monotonic()
        self.room = room
        self.detector = Detector(room)
        # Five minutes at the requested six analyses per second, with margin.
        # Timestamps only. No frames, poses or camera identifiers.
        self.recent = deque(maxlen=2048)
        self.quality = None
        self._last_check = self._same_since = None
        self._sample_checksum = None
        self.bedside = None
        self.flag_context = deque(maxlen=8)

    def monitor_bedside(self, config):
        self.bedside = Companion(
            config,
            self.stop,
            lambda: self.notify(self.device, self.name, "bedside_stumble"),
            self.factory,
        )

    def start(self):
        self.status = "loading detector"
        self.threads = [
            threading.Thread(target=f, daemon=True)
            for f in (self.consume, self.receive_when_ready)
        ]
        if self.bedside:
            self.threads.append(threading.Thread(target=self.bedside.run, daemon=True))
        for thread in self.threads:
            thread.start()

    def receive_when_ready(self):
        self.ready.wait()
        # Reselecting a camera can leave the old reader unwinding in av.open.
        # Only one reader is allowed to own its connection at a time.
        with self.stream_lock:
            self.receive()

    def receive(self):
        delay = 1
        while not self.stop.is_set():
            self.status = "connecting"
            connected = False
            try:
                token = self.ring.access()
                if self.stop.is_set():
                    return
                started = time.monotonic()
                options = {}
                if self.reader is read_stream:
                    options = {
                        "first_close": self.first_close,
                        "fast_probe": self.fast_probe,
                    }
                for t, image in self.reader(self.device, token, self.stop, **options):
                    if self.stop.is_set():
                        return
                    if not connected:
                        self.sessions += 1
                        self.last_probe = self.fast_probe
                        self.first_frame_s = round(t - started, 2)
                        connected = True
                    delay = 1
                    self.status = "receiving"
                    self.error = None
                    if self.last:
                        self.worst_gap = max(self.worst_gap, t - self.last)
                    self.last = t
                    try:
                        self.q.put_nowait((t, image))
                    except Full:
                        try:
                            self.q.get_nowait()
                            self.dropped += 1
                        except Empty:
                            pass
                        self.q.put_nowait((t, image))
                    if self.bedside:
                        self.bedside.submit(t, image)
                self.status = "reconnecting"
                if connected:
                    self.fast_probe = self.prefer_fast
                    self.stop.wait(0.15)
                    continue
            except Exception as exc:  # noqa: BLE001 -- reader isolation, never log URLs
                self.error = type(exc).__name__
            self.read_failures += 1
            # Fall back for one attempt, not the rest of the process lifetime.
            self.fast_probe = self.prefer_fast and (connected or not self.fast_probe)
            self.status = "offline"
            self.stop.wait(delay)
            delay = min(delay * 2, 60)

    def consume(self):
        model = None
        delay = 1
        while not self.stop.is_set():
            try:
                if model is None:
                    model = self.factory()
                    self.ready.set()
                try:
                    t, image = self.q.get(timeout=0.5)
                except Empty:
                    continue
                if self.stop.is_set():
                    return
                if time.monotonic() - t > 0.9:
                    self.dropped += 1
                    continue
                self.check_view(t, image)
                self.process(t, image, model)
                self.reloading = False
                delay = 1
            except Exception:  # noqa: BLE001 -- worker isolation, including native runtime failures
                self.model_failures += 1
                self.reloading = True
                self.detector = Detector(self.room)
                model = None
                self.stop.wait(delay)
                delay = min(delay * 2, 30)
        self.ready.set()

    def check_view(self, t, image):
        """Heuristic image warnings. No image is saved or sent to the dashboard."""
        if self._last_check is not None and t - self._last_check < 1:
            return
        h, w = image.shape[:2]
        sample = image[:: max(1, h // 36), :: max(1, w // 64)]
        checksum = zlib.crc32(sample.tobytes())
        if (
            checksum != self._sample_checksum
            or self._last_check is None
            or t - self._last_check > 2
        ):
            self._same_since = t
        self._last_check, self._sample_checksum = t, checksum
        lo, hi = np.percentile(sample.mean(axis=2), (5, 95))
        if t - self._same_since >= 4:
            self.quality = "Repeated image. Check for a frozen camera."
        elif hi <= 15 or lo >= 240:
            self.quality = "Image nearly black or white. Check the view."
        elif hi - lo < 20:
            self.quality = "Very low contrast. Check visibility."
        else:
            self.quality = None

    def process(self, t, image, model):
        if self.last_processed:
            self.worst_analysis_gap = max(
                self.worst_analysis_gap, t - self.last_processed
            )
        if self.last_processed and t - self.last_processed > 0.9:
            self.detector = Detector(self.room)
        h, w = image.shape[:2]
        events = self.detector.step({"t": t, "size": [w, h], "people": model(image)})
        self.last_processed = t
        self.processed += 1
        self.recent.append(t)
        for event in events:
            if not self.stop.is_set():
                try:
                    self.notify(self.device, self.name, event["reason"])
                except Exception:  # noqa: BLE001 -- isolate delivery failures
                    # Keep future detections alive. An ambiguous submission
                    # must not result in duplicate outbound calls.
                    self.dispatch_failures += 1
                self.record_context(event, t)

    def record_context(self, event, t):
        """Bounded owner diagnostics. Never retain images or joint coordinates."""
        tracks = self.detector.tracks
        match = next((tr for tr in tracks if tr.number == event.get("track")), None)
        if match is None:
            return
        observations = match.history
        gaps = [b.t - a.t for a, b in zip(observations, list(observations)[1:])]
        self.flag_context.append(
            {
                "at": int(time.time()),
                "reason": event["reason"],
                "zone": event.get("zone"),
                "observations": len(observations),
                "supported": sum(int(o.supported) for o in observations),
                "max_track_gap_ms": round(1000 * max([t - observations[-1].t, *gaps])),
                "tracking_lost": observations[-1].t < t,
                "visible_tracks": sum(tr.history[-1].t == t for tr in tracks),
            }
        )

    def summary(self):
        now = time.monotonic()
        age = now - self.last_processed if self.last_processed else None
        status = self.status
        rate = sum(now - 10 < t <= now for t in self.recent.copy()) / 10
        warming = now - self.started < 10
        if self.stop.is_set():
            status = "stopped"
        elif self.reloading:
            status = "recovering detector"
        elif status == "receiving" and (age is None or age > 3):
            status = "waiting for analysis"
        elif status == "receiving" and not warming and rate < 5.5:
            status = "below target rate"
        return {
            "name": self.name,
            "status": status,
            "last_analyzed_s": round(age, 1) if age is not None else None,
            "sessions": self.sessions,
            "first_frame_s": self.first_frame_s,
            "fast_probe": self.fast_probe,
            "last_probe_fast": self.last_probe,
            "read_failures": self.read_failures,
            "model_failures": self.model_failures,
            "dispatch_failures": self.dispatch_failures,
            "quality_warning": self.quality,
            "mapped": bool(self.room),
            "analysis_hz": None if warming else round(rate, 1),
            "processed": self.processed,
            "skipped": self.dropped,
            "max_gap_s": round(self.worst_gap, 2),
            "max_analysis_gap_s": round(self.worst_analysis_gap, 2),
            "model": os.environ.get("POSE_SIZE", "small"),
            "bedside": self.bedside.summary() if self.bedside else None,
            "recent_flag_context": list(self.flag_context.copy()),
            "error": self.error,
        }

    def timing(self, now):
        """One series of relative millisecond offsets for the owner's diagnostics."""
        duration = min(300.0, max(0.0, now - self.started))
        start = now - duration
        return {
            "duration_ms": round(duration * 1000),
            "analyses_ms": [
                round((t - start) * 1000)
                for t in self.recent.copy()
                if start <= t <= now
            ],
        }
