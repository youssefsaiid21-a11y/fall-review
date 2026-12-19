"""Experimental, causal fall candidate detection. Coordinates are image pixels."""

from collections import deque
from dataclasses import dataclass, field
from math import hypot

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

# The pose model and OpenCV use single-precision image coordinates. Guard
# against finite but out-of-range inputs before averaging or computing areas.
_PIXEL_LIMIT = float(np.finfo(np.float32).max)
_MIN_EXTENT = float(np.finfo(np.float32).smallest_subnormal)


@dataclass
class Observation:
    t: float
    box: tuple
    shoulder: tuple
    hip: tuple
    supported: bool
    on_floor: bool
    calibrated: bool

    @property
    def zone(self):
        if self.supported:
            return "support"
        if self.on_floor:
            return "floor"
        return "outside_floor" if self.calibrated else "uncalibrated"

    @property
    def flat(self):
        _, _, w, h = self.box
        dx = abs(self.hip[0] - self.shoulder[0])
        dy = self.hip[1] - self.shoulder[1]
        return (w >= 1.12 * h and dy < 0.9 * dx + 0.12 * h) or (
            w >= 0.73 * h and dy < 0.63 * dx
        )

    @property
    def resting_flat(self):
        # The motion path intentionally accepts shoulders dropping below the
        # hips. For a stationary posture, a deep forward bend alone is weak
        # evidence of lying down. Check tilt in both directions.
        _, _, w, h = self.box
        dx = abs(self.hip[0] - self.shoulder[0])
        dy = abs(self.hip[1] - self.shoulder[1])
        return (w >= 1.12 * h and dy < 0.9 * dx + 0.12 * h) or (
            w >= 0.73 * h and dy < 0.63 * dx
        )

    @property
    def upright(self):
        _, _, w, h = self.box
        return h > 1.24 * w and self.hip[1] - self.shoulder[1] > 0.16 * h


def polygons(room):
    if not isinstance(room, dict) or set(room) - {"floor", "support"}:
        raise ValueError("Room accepts only floor and support polygon lists")
    output = {}
    for key in ("floor", "support"):
        output[key] = []
        for points in room.get(key, []):
            poly = np.array(points, dtype=np.float32)
            if (
                poly.ndim != 2
                or poly.shape[1] != 2
                or len(poly) < 3
                or not np.isfinite(poly).all()
                or poly.min() < 0
                or poly.max() > 1
                or cv2.contourArea(poly) == 0
            ):
                raise ValueError(
                    f"Invalid {key} polygon. Use normalized [x,y] coordinates."
                )
            output[key].append(poly)
    return output


class InvalidSample(ValueError):
    """A malformed frame or individual pose supplied to the detector."""


def _numeric(value):
    """Reject non-numeric payloads before they reach geometry or matching."""
    try:
        data = np.asarray(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidSample("Expected numeric data") from exc
    if data.dtype.kind not in "iuf":
        raise InvalidSample("Expected numeric data")
    return data.astype(float, copy=False)


def observe(t, person, size, room):
    if not isinstance(person, dict):
        raise InvalidSample("Expected a pose")
    score = _numeric(person.get("score"))
    box = _numeric(person.get("box"))
    joints = _numeric(person.get("joints"))
    if (
        score.ndim != 0
        or not 0 <= score <= 1
        or box.shape != (4,)
        or not (np.abs(box) <= _PIXEL_LIMIT).all()
        or min(box[2:]) < _MIN_EXTENT
        or joints.ndim != 2
        or joints.shape[0] < 13
        or joints.shape[1] != 3
    ):
        raise InvalidSample("Malformed pose")

    def center(indices):
        pts = joints[indices]
        confidence = pts[:, 2]
        sane = (
            (np.abs(pts[:, :2]) <= _PIXEL_LIMIT).all(axis=1)
            & (confidence >= 0)
            & (confidence <= 1)
        )
        valid = pts[sane & (confidence >= 0.35), :2]
        if not len(valid) and not sane.all():
            raise InvalidSample("Malformed torso keypoints")
        return tuple(valid.mean(axis=0)) if len(valid) else None

    s, h = center([5, 6]), center([11, 12])
    if s is None or h is None or score < 0.35:
        return None

    def normalized(point):
        return tuple(map(float, np.array(point) / size))

    # A torso across a gap between two pieces of furniture may be on the
    # floor. Require both points on the same marked surface. Leave the
    # entire rest of the image eligible when no floor outline is available.
    hip, shoulder = normalized(h), normalized(s)
    supported = any(
        cv2.pointPolygonTest(poly, hip, False) >= 0
        and cv2.pointPolygonTest(poly, shoulder, False) >= 0
        for poly in room["support"]
    )
    return Observation(
        t,
        tuple(box),
        s,
        h,
        supported,
        any(cv2.pointPolygonTest(poly, hip, False) >= 0 for poly in room["floor"]),
        bool(room["floor"]),
    )


@dataclass
class Track:
    number: int
    extended: bool = False
    last_upright: Observation | None = None
    history: deque = field(default_factory=deque)
    down_since: float | None = None
    rapid_since: float | None = None
    normal_since: float | None = None
    emitted: bool = False
    missing_samples: int = 0

    def fast_motion(self):
        # Short windows distinguish a burst of speed from a controlled descent.
        # A long gap is never a speed measurement.
        for i, end in enumerate(self.history):
            if self.history[-1].t - end.t > 0.5:
                continue
            for j in range(i):
                start = self.history[j]
                dt = end.t - start.t
                if (
                    0.25 <= dt <= 0.55
                    and end.shoulder[1] - start.shoulder[1] > 0.8 * dt * start.box[3]
                ):
                    return True
        return False

    def sustained_descent(self, o):
        # Experimental path for a slower transition ending in a broad,
        # low posture. Retain the last upright reference beyond the speed window.
        prior = self.last_upright
        if prior is None or o.t - prior.t > 3 or self.down_since is None:
            return False
        scale = prior.box[3]
        return (
            o.t - self.down_since >= 0.5
            and o.box[2] >= 1.5 * o.box[3]
            and o.box[2] >= 1.5 * prior.box[2]
            and o.shoulder[1] - prior.shoulder[1] >= 0.45 * scale
            and o.hip[1] - prior.hip[1] >= 0.2 * scale
        )

    def update(self, o):
        t = o.t
        self.missing_samples = 0
        if self.history and t - self.history[-1].t > 0.51:
            self.down_since = self.rapid_since = self.normal_since = None
            self.last_upright = None
        while self.history and t - self.history[0].t > 1.25:
            self.history.popleft()
        # Require simultaneous hip and shoulder descent relative to the
        # person's prior image height. Bending alone mostly moves the shoulders.
        rapid = False
        for prev in self.history:
            dt = t - prev.t
            if not prev.upright or dt < 0.15 or dt > 1.0:
                continue
            scale = prev.box[3]
            # Near the top edge, a clipped torso can jump into view when the
            # model reacquires the shoulders. Wait for a usable reference.
            if prev.shoulder[1] < 0.08 * scale:
                continue
            shoulders = (o.shoulder[1] - prev.shoulder[1]) / scale
            hips = (o.hip[1] - prev.hip[1]) / scale
            # A partly hidden second person can appear much shorter. For a
            # head-on fall the torso can stay vertical, but the box broadens
            # or we can see the person passing through an intermediate height.
            compressed = (
                o.box[3] < 0.68 * scale
                and shoulders > 0.52
                and hips > 0.26
                and (
                    o.box[2] >= o.box[3]
                    or any(
                        prev.t < mid.t
                        and o.box[3] < mid.box[3] < 0.85 * scale
                        and prev.shoulder[1] + 0.12 * scale < mid.shoulder[1]
                        < o.shoulder[1] - 0.12 * scale
                        and prev.hip[1] + 0.1 * scale < mid.hip[1]
                        < o.hip[1] - 0.1 * scale
                        for mid in self.history
                    )
                )
            )
            if (
                (o.flat or compressed)
                # Torso tilt by itself can come from reaching forward. A
                # narrow, full-height box gives no evidence of body collapse.
                and (o.box[2] >= o.box[3] or o.box[3] < 0.95 * scale)
                and shoulders > 0.36
                and hips > 0.18
                and shoulders / dt > 0.55
            ):
                rapid = True
                break
        self.history.append(o)
        rapid = rapid and self.fast_motion()
        if rapid:
            if self.rapid_since is None:
                self.rapid_since = t
        elif self.rapid_since is not None and (o.upright or t - self.rapid_since > 1.3):
            self.rapid_since = None

        if o.resting_flat and not o.supported and (o.on_floor or not o.calibrated):
            if self.down_since is None:
                self.down_since = t
        else:
            self.down_since = None

        if o.upright and not rapid:
            self.last_upright = o
            if self.normal_since is None:
                self.normal_since = t
            if t - self.normal_since >= 2.0:
                self.emitted = False
        else:
            self.normal_since = None

        if self.emitted:
            return
        confirmed = rapid or o.flat
        if self.extended and not rapid and o.flat and o.box[2] < 1.2 * o.box[3]:
            # An isolated torso tilt after a pause can come from kneeling.
            # Require recent corroboration for a marginal, narrow silhouette.
            confirmed = (
                len(self.history) >= 2
                and t - self.history[-2].t <= 0.35
                and self.history[-2].flat
            )
            if not confirmed:
                self.rapid_since = None
        if (
            self.rapid_since is not None
            and t - self.rapid_since >= 0.15
            and confirmed
        ):
            kind = "rapid_descent"
        elif self.extended and self.sustained_descent(o):
            kind = "sustained_descent"
        elif self.down_since is not None and t - self.down_since >= 8:
            kind = "persistent_low_pose"
        else:
            return
        self.emitted = True
        zone = o.zone
        return {
            "time_s": round(t, 3),
            "track": self.number,
            "reason": kind,
            "zone": zone,
            "action": "review" if zone != "floor" else "priority_review",
        }

    def missing(self, t):
        # A fast descent can disappear behind furniture or leave the view.
        # Require downward motion in multiple observations before track loss.
        if self.emitted or len(self.history) < 3 or not self.fast_motion():
            return
        last, middle = self.history[-1], self.history[-2]
        self.missing_samples += 1
        if t - last.t < 0.15 or last.t - middle.t > 0.35 or last.supported:
            return
        for start in self.history:
            if not start.upright or not 0.25 <= last.t - start.t <= 1.0:
                continue
            scale = start.box[3]
            # Experimental offline check for losing sight of someone before
            # their torso levels out. Require two observed misses, a continuous
            # approach and increasing speed in both shoulders and hips.
            accelerating = (
                self.extended
                and self.missing_samples >= 2
                and 0.28 <= t - last.t <= 0.55
                and not middle.supported
                and 0 < middle.t - start.t <= 0.35
                and last.hip[1] - last.shoulder[1] < 0.2 * scale
                and last.box[2] >= last.box[3]
                and last.hip[1] - start.hip[1] > 0.30 * scale
                and all(
                    (end - mid) / (last.t - middle.t)
                    > (mid - initial) / (middle.t - start.t)
                    > 0
                    for initial, mid, end in (
                        (start.shoulder[1], middle.shoulder[1], last.shoulder[1]),
                        (start.hip[1], middle.hip[1], last.hip[1]),
                    )
                )
            )
            if (
                middle.shoulder[1] - start.shoulder[1] > 0.12 * scale
                and last.shoulder[1] - middle.shoulder[1] > 0.10 * scale
                and last.shoulder[1] - start.shoulder[1] > 0.45 * scale
                and max(last.hip[1], middle.hip[1]) - start.hip[1] > 0.10 * scale
                and (last.shoulder[1] >= last.hip[1] - 0.08 * scale or accelerating)
            ):
                self.emitted = True
                return {
                    "time_s": round(t, 3),
                    "track": self.number,
                    "reason": "lost_after_descent",
                    "zone": last.zone,
                    "action": "review",
                }


def cost(a, b):
    x, y, w, h = a.box
    X, Y, W, H = b.box
    # The pose model sometimes switches from a person to a much wider
    # region of bedding. Avoid attributing the new torso to the old track
    # when its area jumps without the height reduction of a falling person.
    if (
        b.flat
        and W >= H
        and H >= 0.85 * h
        and W > 1.75 * w
        and b.hip[1] - a.hip[1] > 0.18 * h
        and (
            ((a.supported or b.supported) and b.shoulder[1] - a.shoulder[1] > 0.5 * h)
            or (a.upright and b.shoulder[1] - a.shoulder[1] > 0.8 * h)
            or (H > 1.35 * h and b.shoulder[1] - a.shoulder[1] > h)
        )
    ):
        return 100
    # A large, spurious pose on furniture can capture a small distant track.
    # The usual matching radius scales with the larger box, so also check
    # the displacement and size change against the preceding upright pose.
    # Start a separate track rather than ignoring the new observation.
    if (
        a.upright
        and not a.supported
        and b.supported
        and b.flat
        and W * H > 4 * w * h
        and H > 1.5 * h
        and (
            b.shoulder[1] - a.shoulder[1] > 1.5 * h
            or (b.t - a.t > 0.5 and Y < y - 0.15 * h)
        )
    ):
        return 100
    # A wide box spanning multiple people can overlap the prior box even
    # though both torso landmarks have moved well beyond it. Keep genuine
    # transitions that flatten into a shorter box eligible for matching.
    if (
        W > 2 * w
        and H >= 0.85 * h
        and abs(b.shoulder[0] - a.shoulder[0]) > 0.8 * h
        and abs(b.hip[0] - a.hip[0]) > 0.7 * h
    ):
        return 100
    scale = max(h, w, H, W, 1)
    distance = hypot(x + w / 2 - X - W / 2, y + h / 2 - Y - H / 2) / scale
    overlap = max(0, min(x + w, X + W) - max(x, X)) * max(
        0, min(y + h, Y + H) - max(y, Y)
    )
    iou = overlap / max(1, w * h + W * H - overlap)
    return distance + 0.3 * (1 - iou) if distance < 0.72 else 100


class Detector:
    def __init__(self, room=None, extended=False):
        self.extended = extended
        self.room = polygons({} if room is None else room)
        self.tracks = []
        self.counter = 0
        self.last = -1
        self.frames = 0
        self.usable = 0

    def step(self, frame):
        if not isinstance(frame, dict) or not isinstance(
            frame.get("people"), (list, tuple)
        ):
            raise InvalidSample("Expected a frame with a list of people")
        timestamp = _numeric(frame.get("t"))
        size = _numeric(frame.get("size"))
        if (
            timestamp.ndim
            or not np.isfinite(timestamp)
            or timestamp < 0
            or timestamp <= self.last
        ):
            raise InvalidSample("Expected finite, increasing nonnegative timestamps")
        if size.shape != (2,) or not ((size >= 1) & (size <= _PIXEL_LIMIT)).all():
            raise InvalidSample("Expected positive frame width and height")
        t = float(timestamp)
        obs = []
        corrupt = False
        for person in frame["people"]:
            try:
                observation = observe(t, person, size, self.room)
            except InvalidSample:
                corrupt = True
                continue
            if observation is not None:
                obs.append(observation)
        self.last = t
        self.frames += 1
        self.usable += int(bool(obs))
        self.tracks = [tr for tr in self.tracks if t - tr.history[-1].t <= 0.9]
        matching = {}
        if self.tracks and obs:
            costs = np.array(
                [[cost(tr.history[-1], o) for o in obs] for tr in self.tracks]
            )
            rows, cols = linear_sum_assignment(costs)
            matching = {
                j: self.tracks[i] for i, j in zip(rows, cols) if costs[i, j] < 100
            }
        events = []
        for j, o in enumerate(obs):
            tr = matching.get(j)
            if tr is None:
                self.counter += 1
                tr = Track(self.counter, extended=self.extended)
                self.tracks.append(tr)
            event = tr.update(o)
            if event:
                events.append(event)
        # A malformed row could be any unmatched person. Wait for a clean
        # frame to confirm disappearance, while still processing valid poses.
        for tr in self.tracks:
            if not corrupt and tr.history[-1].t < t:
                event = tr.missing(t)
                if event:
                    events.append(event)
        return events


def analyze(sequence, room=None, extended=False):
    detector = Detector(room, extended)
    events = [event for frame in sequence for event in detector.step(frame)]
    if not detector.frames:
        raise ValueError("No samples")
    return {
        "events": events,
        "frames": detector.frames,
        "frames_with_pose": detector.usable,
        "last_sample_s": detector.last,
        "status": "review_only" if detector.usable else "no_usable_pose",
    }
