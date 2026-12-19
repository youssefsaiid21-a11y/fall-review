"""Synthetic cropped views only. No camera, account or alert channel."""

import pytest

from robustness.bedside import first_flag, rectangle

EDGE = (0.25, 0.25, 0.50, 0.55)


def person(x, y=80, w=65, h=55):
    return {
        "score": 0.9,
        "box": [x - w / 2, y - h / 2, w, h],
        "joints": [[x, y, 0.8]] * 17,
    }


def sequence():
    # Continuous movement from a tall silhouette into a partially hidden one.
    poses = [person(260 - i * 20, w=50, h=120) for i in range(6)]
    poses += [person(140)] * 36
    return [(i / 6, (400, 200), [p]) for i, p in enumerate(poses)]


def test_confirmation_waits_for_observed_dwell():
    frames = sequence()
    assert first_flag(frames[:30], EDGE) is None
    assert first_flag(frames, EDGE) == 5


def test_still_or_walking_person():
    frames = sequence()
    assert first_flag(frames[6:], EDGE) is None
    assert (
        first_flag([(t, size, [person(140, h=120)]) for t, size, _ in frames], EDGE)
        is None
    )
    assert first_flag(frames, (0, 0, 0.15, 1)) is None


def test_gap_loss_or_other_person_cancels_candidate():
    frames = sequence()
    assert first_flag(frames[:15] + frames[20:], EDGE) is None
    for occlusion in (
        [],
        [person(140), person(280)],
        [person(278)],
        [person(140, h=120)],
    ):
        obscured = [
            (t, shape, occlusion if 2 < t < 3 else pp) for t, shape, pp in frames
        ]
        assert first_flag(obscured, EDGE) is None


def test_no_person_switch_or_stationary_bending():
    frames = sequence()
    assert (
        first_flag(frames[:1] + [(t, s, [person(140)]) for t, s, _ in frames[1:]], EDGE)
        is None
    )
    assert (
        first_flag(
            [(t, s, [person(140, h=120 if t < 1 else 55)]) for t, s, _ in frames], EDGE
        )
        is None
    )


def test_invalid_time_or_geometry():
    with pytest.raises(ValueError):
        first_flag(sequence()[:2] * 2, EDGE)
    with pytest.raises(ValueError):
        rectangle((0.7, 0, 0.1, 1))


def test_gap_tolerance_is_an_explicit_experiment():
    from robustness.bedside import gap_sweep

    frames = sequence()
    assert gap_sweep(frames, EDGE, 2, 3, 2) == [None] * 6
    assert gap_sweep(frames, EDGE, 2, 3, 2, tolerate_two_drops=True) == [5] * 6
    assert gap_sweep(frames, EDGE, 2, 3, 4, tolerate_two_drops=True) == [None] * 6
    with pytest.raises(ValueError):
        gap_sweep(frames, EDGE, 2, 3, 0)


def test_bounded_pause_needs_matching_position_and_fresh_evidence():
    from bedside import Bedside

    def replay(rows):
        b = Bedside(EDGE)
        return [t for t, s, p in rows if b.step(t, s, p)]

    frames = sequence()
    # A four-frame gap after establishing the low position delays the flag.
    hits = replay(frames[:16] + frames[20:])
    assert len(hits) == 1 and hits[0] >= 5.8
    assert not replay(frames[:16] + frames[26:])
    assert not replay(frames[:5] + frames[10:])
    assert not replay(frames[:16] + [(t, s, [person(165)]) for t, s, _ in frames[20:]])
    assert not replay(frames[:16] + frames[20:32] + frames[36:])


def test_crop_gate_motion_quiet_and_timeout():
    import numpy as np

    from bedside import MotionGate

    gate = MotionGate((0.5, 0, 1, 1))
    frame = np.zeros((120, 240, 3), dtype=np.uint8)
    assert gate.select(0, frame) is None
    frame[:, :120] = 250
    assert gate.select(0.1, frame) is None
    frame[:, 120:] = 100
    assert gate.select(0.3, frame).shape == (120, 120, 3)
    for i in range(1, 15):
        assert gate.select(0.3 + i * 0.5, frame) is not None
    assert gate.select(7.5, frame) is None
    assert gate.select(10, frame) is None


def test_companion_stop_throttle_and_full_queue():
    import threading

    import numpy as np

    from bedside import Companion

    stop = threading.Event()
    events = []
    view = np.zeros((200, 400, 3), dtype=np.uint8)
    worker = Companion(
        {"crop": (0, 0, 1, 1), "edge": EDGE}, stop, lambda: events.append(1), None
    )
    worker.submit(0, view)
    worker.submit(0.1, view + 100)
    worker.submit(0.2, view + 100)
    assert worker.skipped == 1 and worker.pending.qsize() == 1
    for offset in [0, 10, 70, 150]:
        if offset == 150:
            stop.set()
        for t, shape, people in sequence():
            worker.process(t + offset, view, lambda _, p=people: p)
    assert events == [1, 1] and worker.flags == 2


def test_config_binding_requires_same_camera_and_geometry():
    from bedside import binding

    assert binding("a", {"floor": []}) != binding("b", {"floor": []})
    assert binding("a", {"floor": []}) != binding("a", {})


def test_live_confirmation_allows_sparse_observations_without_linking_long_gaps():
    from bedside import Bedside

    for phase in range(2):
        monitor = Bedside(EDGE)
        flags = [
            t
            for t, size, people in sequence()[phase::2]
            if monitor.step(t, size, people)
        ]
        assert len(flags) == 1 and flags[0] >= 5
    broken = sequence()[:2] + sequence()[8:]
    monitor = Bedside(EDGE)
    assert not any(monitor.step(*row) for row in broken)
