"""Replays and timing perturbations for the optional bedside check."""

from bedside import Bedside, rectangle
from robustness.recording import sample


def first_flag(frames, edge, *, tolerate_two_drops=False):
    monitor = Bedside(
        edge, tolerance=0.55 if tolerate_two_drops else 0.45, resume=False
    )
    for t, shape, people in frames:
        if monitor.step(t, shape, people):
            return round(t, 3)
    return None


def gap_sweep(frames, edge, start, stop, drops, *, tolerate_two_drops=False):
    """Delete a run of samples at each onset in [start, stop)."""
    if drops < 1 or stop <= start:
        raise ValueError("Expected positive drop count and interval")
    frames = list(frames)
    return [
        first_flag(
            frames[:i] + frames[i + drops :],
            edge,
            tolerate_two_drops=tolerate_two_drops,
        )
        for i, (t, _, _) in enumerate(frames)
        if start <= t < stop and i + drops <= len(frames)
    ]


def replay_crop(video, model, crop, edge, phases=4, *, start_seconds=0):
    left, top, right, bottom = rectangle(crop)
    rectangle(edge)

    def predict(image):
        h, w = image.shape[:2]
        return model(
            image[int(top * h) : int(bottom * h), int(left * w) : int(right * w)]
        )

    def resized(run):
        for t, (w, h), people in run:
            yield (
                t,
                (int(right * w) - int(left * w), int(bottom * h) - int(top * h)),
                people,
            )

    _, runs = sample(video, predict, phases, start_seconds=start_seconds)
    return [first_flag(resized(run), edge) for run in runs]


def replay_active(video, model, crop, edge, *, start_seconds=0):
    """Run the motion gate and live tracker in order. No queue or outbound calls."""
    import io

    import av

    from bedside import MotionGate

    if start_seconds < 0:
        raise ValueError("Invalid start time")
    monitor = Bedside(edge)
    gate = MotionGate(crop)
    due = start_seconds
    first = last = None
    flags = []
    samples = active = 0
    with av.open(io.BytesIO(video), format="mp4") as media:
        for frame in media.decode(video=0):
            if frame.time is None:
                raise ValueError("Missing timestamp")
            if first is None:
                first = frame.time
            t = frame.time - first
            if last is not None and t <= last:
                raise ValueError("Non-increasing timestamps")
            last = t
            if t + 1e-6 < due:
                continue
            due = (t if t - due >= 1 / 6 else due) + 1 / 6
            samples += 1
            view = gate.select(t, frame.to_ndarray(format="bgr24"))
            if view is not None:
                active += 1
                h, w = view.shape[:2]
                if monitor.step(t, (w, h), model(view)):
                    flags.append(round(t, 3))
    if not samples:
        raise ValueError("No samples")
    return {"samples": samples, "active": active, "flags": flags}
