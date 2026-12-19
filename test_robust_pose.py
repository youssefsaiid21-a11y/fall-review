"""Exercise offline replay with synthetic poses. No recordings or model needed."""

import copy
import itertools
import json

from robust_pose import ROOT, cases, measure, perturb, replay, summarize


def frames(n):
    joints = [[0, 0, 0] for _ in range(17)]
    joints[5] = [100, 50, 0.9]
    joints[11] = [100, 100, 0.9]
    person = {"score": 0.9, "joints": joints, "box": [70, 20, 60, 180]}
    return [{"t": i / 6, "size": [320, 240], "people": [person]} for i in range(n)]


def test_original_splits_preserved():
    for split in ("development", "held-out"):
        original = json.loads((ROOT / (split + ".json")).read_text())["clips"]
        assert [(clip, fall) for clip, fall, group in cases() if group == split] == [
            (row["clip"], row["fall"]) for row in original
        ]


def test_blackout_intervals_wrap_and_repeat():
    data = frames(6 * 62)
    kept = perturb(data, "demo", "blackout", 53)
    assert kept == data[18:318] + data[348:]
    report = replay(kept)
    assert report["resets"] == 1
    assert report["frames_with_pose"] == report["frames"] == 324
    assert not report["events"]


def test_blackout_from_second_frame_resets_history():
    report = replay([frames(1)[0], frames(7)[6]])
    assert report["resets"] == 1
    assert report["frames_with_pose"] == 2


def test_missing_poses_differ_from_lost_frames():
    data = frames(30)
    original = copy.deepcopy(data)
    masked = replay(perturb(data, "demo", "missing_poses", 29))
    assert masked["frames"] == 30 and masked["frames_with_pose"] == 27
    assert masked["resets"] == 0
    for trial in range(6):
        assert len(perturb(data, "demo", "drop_one_in_six", trial)) == 25
    for trial in range(2):
        assert perturb(data, "demo", "three_hz", trial) == data[trial::2]
    assert data == original


def test_jitter_seed_and_time_order():
    data = frames(60)
    first = perturb(data, "demo", "jitter", 0)
    assert first == perturb(data, "demo", "jitter", 0)
    assert first != perturb(data, "demo", "jitter", 1)
    assert all(0 <= v["t"] - f["t"] <= 0.100 for v, f in zip(first, data))
    assert all(a["t"] < b["t"] for a, b in itertools.pairwise(first))


def test_blind_trials_counted_in_denominator_and_identified():
    sequence = frames(1)
    clean = replay(sequence)
    trials = measure(sequence, "demo", "blackout", clean)
    rows = [
        {"fall": fall, "clean": clean, "trials": {"blackout": trials}}
        for fall in (True, False)
    ]
    summary = summarize(rows, "blackout")
    for group in summary.values():
        assert group["runs"] == 55
        assert group["affected"] == group["no_pose"] == group["no_frames"] == 5
        assert group["flagged"] == group["affected_flagged"] == 0


def test_image_stresses_are_fixed_shape_preserving_and_independent():
    import numpy as np

    from robust_image import dark_mono, reduced_blur

    image = np.random.default_rng(41).integers(0, 256, (240, 320, 3), dtype=np.uint8)
    original = image.copy()
    dim = dark_mono(image)
    low = reduced_blur(image)
    assert dim.shape == low.shape == image.shape
    assert np.array_equal(dim[..., 0], dim[..., 1])
    assert np.array_equal(dim[..., 1], dim[..., 2])
    assert 0.3 < dim.mean() / image.mean() < 0.4
    assert low.std() < image.std()
    assert np.array_equal(dark_mono(image), dim)
    assert np.array_equal(reduced_blur(image), low)
    assert np.array_equal(image, original)


def test_brightness_candidate_requires_dark_neutral_contrast():
    import numpy as np

    from robustness.luminance import decision, lift

    gray = np.full((60, 80, 3), 20, dtype=np.uint8)
    assert decision(gray) == "low_contrast"
    assert lift(gray) is gray
    gray[:30] = 80
    assert decision(gray) == "lift"
    assert np.array_equal(lift(gray), gray * 2.5)
    color = gray.copy()
    color[..., 1] += 12
    assert lift(color) is color
    bright = gray + 100
    assert lift(bright) is bright
