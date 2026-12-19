import pytest

from detector import Detector, analyze

ROOM = {
    "floor": [[[0, 0.65], [1, 0.65], [1, 1], [0, 1]]],
    "support": [[[0, 0.4], [1, 0.4], [1, 0.6], [0, 0.6]]],
}


def pose(x=100, sy=50, hy=100, flat=False, hidden=False):
    points = [[0, 0, 0] for _ in range(17)]
    for idx in (5, 6):
        points[idx] = [x - 40 if flat else x, sy, 0.9]
    for idx in (11, 12):
        points[idx] = [x, hy, 0 if hidden else 0.9]
    box = [x - 70, sy - 20, 140, 48] if flat else [x - 30, sy - 30, 60, 180]
    return {"box": box, "joints": points, "score": 0.9}


def seq(rows):
    return (
        {"t": i / 6, "size": [400, 240], "people": people}
        for i, people in enumerate(rows)
    )


up = pose()
down = pose(sy=178, hy=180, flat=True)
bed = pose(sy=133, hy=139, flat=True)


def events(rows, room=ROOM):
    return analyze(seq(rows), room)["events"]


def test_rapid_then_moving_on_floor_one_event():
    moving = [[pose(x=100 + i % 12, sy=177, hy=180, flat=True)] for i in range(100)]
    result = events([[up]] * 8 + moving)
    assert len(result) == 1
    assert result[0]["reason"] == "rapid_descent"
    assert result[0]["action"] == "priority_review"


def test_already_down_and_unmapped():
    assert events([[down]] * 48) == []
    assert events([[down]] * 49)[0]["reason"] == "persistent_low_pose"
    assert events([[down]] * 49, {})[0]["action"] == "review"


def test_slow_slide():
    slide = [[pose(sy=50 + i * 3, hy=100 + i * 2)] for i in range(40)]
    result = events(slide + [[down]] * 54)
    assert len(result) == 1 and result[0]["reason"] == "persistent_low_pose"


def test_bed_and_boundary():
    assert not events([[bed]] * 80)
    assert events([[up]] * 8 + [[bed]] * 20)[0]["action"] == "review"
    assert events([[down]] * 50)[0]["zone"] == "floor"


def test_bending_and_single_frame_glitch():
    bent = pose(sy=120, hy=100, flat=True)
    assert not events([[up]] * 8 + [[bent]] * 8 + [[up]] * 5 + [[down]] + [[up]] * 8)


def test_track_order_other_person_standing():
    stranger = pose(320)
    result = events([[up, stranger]] * 8 + [[stranger, down]] * 60)
    assert len(result) == 1 and result[0]["track"] == 1


def test_one_sided_pose_and_no_ankles():
    partial = pose(sy=178, hy=180, flat=True)
    partial["joints"][5][2] = partial["joints"][12][2] = 0
    assert events([[up]] * 4 + [[partial]] * 4)


def test_occluded_hips():
    result = analyze(seq([[pose(hidden=True)]] * 60))
    assert not result["events"] and result["status"] == "no_usable_pose"


def test_unobserved_time_does_not_count_as_down():
    assert not events([[down]] * 36 + [[]] * 4 + [[down]] * 24)


def test_recovery_rearms():
    assert len(events(([[up]] * 18 + [[down]] * 10) * 2)) == 2


def test_timestamps():
    f = next(seq([[up]]))
    detector = Detector()
    detector.step(f)
    with pytest.raises(ValueError):
        detector.step(f)


def test_invalid_zone():
    with pytest.raises(ValueError):
        Detector({"floor": [[[0, 0], [1, 1], [1, 2]]]})


def test_lost_after_descent_is_uncertain():
    midpoint = pose(sy=90, hy=117)
    result = events([[up]] * 6 + [[midpoint], [down], [], [], []])
    assert len(result) == 1
    assert (
        result[0]["reason"] == "lost_after_descent" and result[0]["action"] == "review"
    )
    assert not events([[up]] * 6 + [[], []])
    assert not events([[up]] * 6 + [[down], [], []])


def test_extended_descent_requires_recent_upright_and_low_pose():
    slow = [[pose(sy=50 + 8 * i, hy=100 + 5 * i, flat=True)] for i in range(1, 16)]
    rows = [[up]] * 6 + slow + [[down]] * 8
    assert not events(rows)
    result = analyze(seq(rows), ROOM, extended=True)
    assert [event["reason"] for event in result["events"]] == ["sustained_descent"]
    assert not analyze(seq([[down]] * 18), ROOM, extended=True)["events"]
