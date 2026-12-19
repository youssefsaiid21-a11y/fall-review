"""Offline rule checks with synthetic COCO keypoints, independent of inference."""

from copy import deepcopy
from math import inf, nan

import pytest

from detector import Detector, analyze
from test_detector import ROOM, bed, down, events, pose, seq, up


def frame(t, *people):
    return {"t": t, "size": [400, 240], "people": list(people)}


@pytest.mark.parametrize(
    "bad",
    [
        {"t": nan},
        {"t": inf},
        {"t": None},
        {"t": True},
        {"size": [400, 0]},
        {"size": [400, nan]},
        {"size": [400]},
        {"people": None},
        {"people": "bad"},
    ],
)
def test_reject_corrupt_header_before_advancing_detector(bad):
    detector = Detector(ROOM)
    detector.step(frame(0, up))
    with pytest.raises(ValueError):
        detector.step(frame(0.2, up) | bad)
    assert (detector.frames, detector.usable, detector.last) == (1, 1, 0)
    assert detector.step(frame(0.2, up)) == []


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        {},
        up | {"score": nan},
        up | {"score": 1.2},
        up | {"box": [0, 0, 100]},
        up | {"box": [nan, 0, 60, 180]},
        up | {"box": [0, 0, 60, -180]},
        up | {"joints": [[1, 2, 0.9]]},
        up | {"joints": [[1, 2, 0.9], None]},
    ],
)
def test_corrupt_person_does_not_mask_other_person(invalid):
    assert analyze([frame(0, invalid)])["status"] == "no_usable_pose"
    result = events([[up, invalid]] * 6 + [[invalid, down]] * 8)
    assert [(e["track"], e["reason"]) for e in result] == [(1, "rapid_descent")]


def test_out_of_range_pixels_do_not_overflow_matching_or_zone_checks():
    oversized = up | {"box": [50, 50, 1e308, 1e308]}
    invalid_joints = pose(sy=1e308)
    rows = [frame(t, oversized, invalid_joints) for t in (0, 0.2)]
    assert analyze(rows, ROOM)["status"] == "no_usable_pose"
    with pytest.raises(ValueError):
        analyze([frame(0, up) | {"size": [1e-320, 240]}], ROOM)


def test_one_corrupt_joint_preserves_good_side_and_lost_pair_is_unusable():
    partial = deepcopy(down)
    partial["joints"][6][1] = nan
    partial["joints"][11][2] = inf
    assert events([[up]] * 6 + [[partial]] * 6)[0]["action"] == "priority_review"
    partial["joints"][12][0] = inf
    assert analyze([frame(0, partial)])["status"] == "no_usable_pose"


def test_corrupt_row_is_not_evidence_of_disappearance():
    rows = [[up]] * 6 + [[pose(sy=90, hy=117)], [down], [{}]]
    assert not events(rows)
    assert events(rows + [[]])[0]["reason"] == "lost_after_descent"
    assert events(rows + [[down]])[0]["reason"] == "rapid_descent"


def test_reacquired_low_pose_can_still_use_pre_gap_upright():
    # Known ambiguity. The descent is unobserved and only a small shift while
    # flat follows the gap. Retaining the upright reference can still flag it.
    rows = [
        frame(0, up),
        frame(0.65, pose(sy=160, hy=178, flat=True)),
        frame(0.91, down),
        frame(1.10, down),
    ]
    rows.extend(frame(1.10 + i / 6, down) for i in range(1, 50))
    result = analyze(rows, ROOM, extended=True)["events"]
    assert [(e["reason"], e["time_s"]) for e in result] == [("rapid_descent", 1.1)]


def test_short_dropout_preserves_track_and_recovery_after_descent_loss():
    midpoint = pose(sy=90, hy=117)
    rows = [[up]] * 6 + [[], [up], [midpoint], [down], []] + [[down]] * 80
    result = events(rows)
    assert [(e["track"], e["reason"], e["action"]) for e in result] == [
        (1, "lost_after_descent", "review")
    ]


def test_two_separate_people_descending_with_order_changes():
    other = pose(x=300)
    other_down = pose(x=300, sy=178, hy=180, flat=True)
    rows = [[up, other]] * 6 + [[other, down]] * 8 + [[down, other_down]] * 60
    assert [(e["track"], e["reason"]) for e in events(rows)] == [
        (1, "rapid_descent"),
        (2, "rapid_descent"),
    ]


def test_walker_like_intermittent_hip_occlusion_and_then_complete_occlusion():
    rows = [[pose(x=90 + i, hidden=i % 3 == 1)] for i in range(60)]
    rows += [[pose(x=150, sy=178, hy=180, flat=True, hidden=True)]] * 60
    result = analyze(seq(rows), ROOM, extended=True)
    # A true descent with both hips always hidden is a known blind spot.
    assert result["frames_with_pose"] == 40
    assert result["events"] == []


@pytest.mark.parametrize("drop", [45, 75])
def test_controlled_sit_or_kneel_staying_vertical(drop):
    rows = [[up]] * 6
    for i in range(1, 13):
        amount = drop * i / 12
        seated = pose(sy=50 + amount, hy=100 + amount)
        seated["box"] = [65, 20 + amount, 70, 180 - amount]
        rows.append([seated])
    rows += [[seated]] * 60
    assert not analyze(seq(rows), ROOM, extended=True)["events"]


def test_torso_straddling_furniture_and_floor_is_not_fully_supported():
    edge = pose(sy=143, hy=157, flat=True)
    assert not events([[bed]] * 60)
    result = events([[edge]] * 90)
    assert [(e["zone"], e["action"]) for e in result] == [("floor", "priority_review")]


def test_experimental_accelerating_drop_needs_two_misses():
    middle = pose(sy=83, hy=121)
    end = pose(sy=155, hy=175)
    end["box"] = [30, 100, 145, 135]
    rows = [[up]] * 5 + [[middle], [end]]
    assert not analyze(seq(rows + [[], []]))["events"]
    assert not analyze(seq(rows + [[]]), extended=True)["events"]
    assert not analyze(seq(rows + [[], [up], []]), extended=True)["events"]
    result = analyze(seq(rows + [[], []]), extended=True)
    assert [e["reason"] for e in result["events"]] == ["lost_after_descent"]


def test_experimental_drop_skips_furniture_and_deceleration():
    middle = pose(sy=83, hy=121)
    end = pose(sy=155, hy=175)
    end["box"] = [30, 100, 145, 135]
    rows = [[up]] * 5 + [[middle], [end], [], []]
    support = {"support": [[[0, .6], [1, .6], [1, .8], [0, .8]]]}
    assert not analyze(seq(rows), support, extended=True)["events"]
    rows[5] = [pose(sy=118, hy=155)]
    assert not analyze(seq(rows), extended=True)["events"]


def test_experimental_tilt_after_gap_needs_corroboration():
    marginal = pose(sy=119, hy=128, flat=True)
    marginal["box"] = [50, 97, 85, 90]
    frames = [frame(0, up), frame(.2, up), frame(.55, down),
              frame(.96, marginal), frame(1.14, marginal)]
    assert analyze(frames)["events"]
    assert not analyze(frames, extended=True)["events"]
    # A clear fall which stays visible must still be reported.
    assert analyze(seq([[up]] * 5 + [[down]] * 3), extended=True)["events"]
