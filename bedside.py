"""Calibrated, supplementary bedside check. No network or storage of video."""

import hashlib
import json
from collections import deque
from dataclasses import dataclass
from math import hypot, isfinite

import cv2


def rectangle(bounds):
    left, top, right, bottom = bounds
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("Invalid normalized rectangle")
    return left, top, right, bottom


@dataclass(frozen=True)
class Box:
    t: float
    x: float
    y: float
    w: float
    h: float

    def distance(self, other):
        return hypot(self.x - other.x, self.y - other.y)


def candidate(t, people):
    # Avoid inferring a fall by switching between people. The model here is
    # the pinned pose export, applied to the crop before resizing.
    visible = [p for p in people if p["score"] >= 0.35]
    if len(visible) != 1:
        return None
    person = visible[0]
    x, y, w, h = person["box"]
    if not (all(map(isfinite, (x, y, w, h))) and w > 0 and h > 0):
        return None
    if max(j[2] for j in person["joints"][5:7]) < 0.35:
        return None
    return Box(t, x + w / 2, y + h / 2, w, h)


def binding(device, room):
    return hashlib.sha256(
        json.dumps([device, room], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Bedside:
    """Track one continuous, sideways transition to a partly hidden position."""

    def __init__(self, edge, *, tolerance=0.72, resume=True):
        self.edge = rectangle(edge)
        self.tolerance = tolerance
        self.resume = resume
        self.size = self.last = None
        self.recent = deque()
        self.reset()

    def reset(self):
        self.recent.clear()
        self.previous = self.origin = self.anchor = None
        self.confirmations = 0
        self.unseen = 0

    def step(self, t, shape, people):
        if not isfinite(t) or (self.last is not None and t <= self.last):
            raise ValueError("Expected ordered timestamps")
        paused = (
            self.resume
            and self.anchor is not None
            and self.size == shape
            and self.confirmations >= 6
            and not self.unseen
            and self.previous
            and self.tolerance < t - self.previous.t <= 1.25
        )
        if self.size != shape or (t - self.last > self.tolerance and not paused):
            self.reset()
        self.last, self.size = t, shape
        box = candidate(t, people)
        if box is None:
            if people or (self.previous and t - self.previous.t > 0.4 and not paused):
                self.reset()
            return False
        if paused:
            # An interruption can only pause an already established candidate.
            # Never construct an approach out of disconnected tracks.
            self.recent.clear()
            if (
                box.distance(self.previous) > 0.25 * self.previous.h
                or not 0.72 <= box.h / self.previous.h <= 1.3
            ):
                self.reset()
            else:
                self.unseen += t - self.previous.t
                self.resumed = t
        if self.previous and (
            (t - self.previous.t > self.tolerance and not paused)
            or box.distance(self.previous) > 0.5 * self.previous.h
        ):
            self.reset()
        self.previous = box
        while self.recent and t - self.recent[0].t > 2:
            self.recent.popleft()
        left, top, right, bottom = self.edge
        w, h = shape
        near = left <= box.x / w <= right and top <= box.y / h <= bottom
        if self.anchor:
            if (
                not near
                or box.h > 0.75 * self.origin.h
                or box.distance(self.anchor) > 0.30 * self.origin.h
            ):
                self.origin = self.anchor = None
            else:
                self.confirmations += 1
                # Require actual repeated observations, not just wall time.
                if (
                    t - self.anchor.t - self.unseen >= 4
                    and self.confirmations >= 13
                    and (not self.unseen or t - self.resumed >= 1)
                ):
                    self.reset()
                    return True
        if not self.anchor and near and box.w >= 0.85 * box.h:
            for start in self.recent:
                if (
                    0.5 <= t - start.t <= 2
                    and start.h >= 1.5 * start.w
                    and box.h <= 0.6 * start.h
                    and abs(box.x - start.x) >= 0.8 * start.h
                ):
                    self.origin, self.anchor = start, box
                    self.confirmations = 1
                    self.unseen = 0
                    break
        self.recent.append(box)
        return False


class MotionGate:
    """Wake the extra inference pass for seven seconds after local motion."""

    def __init__(self, crop):
        self.crop = rectangle(crop)
        self.prev = None
        self.until = -1
        self.last = None

    def select(self, t, image):
        l, u, r, b = self.crop
        h, w = image.shape[:2]
        view = image[int(u * h) : int(b * h), int(l * w) : int(r * w)]
        gray = cv2.cvtColor(cv2.resize(view, (80, 64)), cv2.COLOR_BGR2GRAY)
        if self.prev is not None and t - self.last <= 1.25:
            if (cv2.absdiff(gray, self.prev) > 22).mean() >= 0.012:
                self.until = t + 7
        else:
            self.until = -1
        self.prev = gray
        self.last = t
        return view if t <= self.until else None


class Companion:
    """One low priority worker with a single latest frame and no video storage."""

    def __init__(self, config, stop, emit, factory):
        from queue import Queue

        self.stop, self.emit, self.factory = stop, emit, factory
        self.gate = MotionGate(config["crop"])
        self.tracker = Bedside(config["edge"])
        self.pending = Queue(maxsize=1)
        self.samples = self.processed = self.skipped = self.errors = self.flags = 0
        self.ready = False
        self.last_flag = None

    def submit(self, t, image):
        from queue import Empty, Full

        try:
            view = self.gate.select(t, image)
            self.samples += 1
            if view is None:
                return
            try:
                self.pending.put_nowait((t, view))
            except Full:
                try:
                    self.pending.get_nowait()
                    self.skipped += 1
                except Empty:
                    pass
                self.pending.put_nowait((t, view))
        except Exception:  # noqa: BLE001 - isolate optional analysis from the main feed
            self.errors += 1

    def process(self, t, view, model):
        h, w = view.shape[:2]
        hit = self.tracker.step(t, (w, h), model(view))
        self.processed += 1
        if (
            hit
            and (self.last_flag is None or t - self.last_flag >= 60)
            and not self.stop.is_set()
        ):
            self.last_flag = t
            self.flags += 1
            self.emit()

    def run(self):
        import os
        import sys
        import threading
        import time
        from queue import Empty

        if sys.platform.startswith("linux"):
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 2)
            except OSError:
                pass
        model = None
        while not self.stop.is_set():
            try:
                if model is None:
                    model = self.factory()
                    self.ready = True
                try:
                    t, view = self.pending.get(timeout=0.5)
                except Empty:
                    continue
                try:
                    if time.monotonic() - t > 0.45:
                        self.skipped += 1
                        continue
                    self.process(t, view, model)
                finally:
                    del view
            except Exception:  # noqa: BLE001 - isolate optional analysis from the main feed
                self.ready = False
                self.errors += 1
                self.tracker.reset()
                model = None
                self.stop.wait(5)

    def summary(self):
        return {
            "ready": self.ready,
            "samples": self.samples,
            "processed": self.processed,
            "skipped": self.skipped,
            "errors": self.errors,
            "flags": self.flags,
        }
