"""Synthetic bedroom regressions. All coordinates here are artificial."""

import pytest
from fastapi.testclient import TestClient

from detector import observe, polygons
from live_worker import Feed
from pilot import DEFAULT_RULES, create_app, validate_room
from test_detector import bed, down, events, pose, up
from test_pilot import CAM, HOST, cfg, link, login, provider

SURFACE = [[0.08, 0.4], [0.7, 0.4], [0.7, 0.62], [0.08, 0.62]]
BED_ONLY = {"floor": [], "support": [SURFACE]}


def test_known_resting_geometry_no_longer_alerts_with_no_floor_outline():
    frames = [[bed]] * 120
    assert events(frames, {})[0]["reason"] == "persistent_low_pose"
    assert not events(frames, BED_ONLY)
    assert not events(frames, {"support": [SURFACE]})
    assert not observe(1, bed, [400, 240], polygons(BED_ONLY)).calibrated


@pytest.mark.parametrize("x,y", [(145, 151), (135, 93), (327, 130), (30, 132)])
def test_floor_on_each_side_of_surface_remains_eligible(x, y):
    side = pose(x=x, sy=y, hy=y + 1, flat=True)
    flags = events([[side]] * 60, BED_ONLY)
    assert [e["reason"] for e in flags] == ["persistent_low_pose"]
    assert flags[0]["zone"] == "uncalibrated"


def test_distinct_surfaces_do_not_hide_person_in_gap():
    room = {
        "support": [
            [[0.02, 0.42], [0.17, 0.42], [0.17, 0.62], [0.02, 0.62]],
            [[0.23, 0.42], [0.4, 0.42], [0.4, 0.62], [0.23, 0.62]],
        ]
    }
    assert events([[bed]] * 60, room)[0]["reason"] == "persistent_low_pose"


def test_transition_from_bed_to_floor_and_other_person():
    assert events([[bed]] * 60 + [[down]] * 60, BED_ONLY)[0]["time_s"] == 18
    second = pose(x=330, sy=183, hy=185, flat=True)
    flags = events([[bed, second], [second, bed]] * 60, BED_ONLY)
    assert [(e["track"], e["reason"]) for e in flags] == [(2, "persistent_low_pose")]


def test_fast_drop_is_not_a_sleep_exemption():
    assert events([[up]] * 9 + [[bed]] * 9, BED_ONLY)[0]["reason"] == "rapid_descent"
    assert events([[up]] * 9 + [[down]] * 9, BED_ONLY)[0]["reason"] == "rapid_descent"


def test_furniture_map_survives_reload_and_preserves_push(tmp_path):
    class Paused(Feed):
        def start(self):
            pass

    settings = cfg(tmp_path)
    for invalid in (
        {"floor": [], "support": []},
        {"support": [[]]},
        {"support": [SURFACE], "raw": 1},
    ):
        with pytest.raises(ValueError):
            validate_room(invalid)
    with TestClient(
        create_app(settings, provider([]), Paused),
        base_url=HOST,
        headers={"Origin": HOST},
    ) as c:
        login(c)
        link(c)
        assert (
            c.post("/api/room", json={"device": CAM, "room": BED_ONLY}).status_code
            == 200
        )
    app = create_app(settings, provider([]), Paused)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as c:
        login(c)
        assert c.get("/api/status").json()["furniture_only"] == [CAM]
        assert c.post("/api/start", json={"devices": [CAM]}).status_code == 200
        assert app.state.pilot.feeds[CAM].room == BED_ONLY
        rule = c.get("/api/rules").json()["persistent_low_pose"]
        assert rule == DEFAULT_RULES["persistent_low_pose"]
        assert rule["push"] and "floor" not in rule["message"]


def test_distant_person_cannot_jump_to_large_flat_furniture_pose():
    from detector import Detector

    far = pose(x=145, sy=13, hy=34)
    far["box"] = [130, 1, 30, 60]
    resting = pose(x=190, sy=123, hy=125, flat=True)
    resting["box"] = [112, 55, 136, 135]
    tracker = Detector(BED_ONLY)
    for t, p in [(0, far), (0.18, far), (0.38, far), (0.70, resting), (0.88, resting)]:
        assert not tracker.step({"t": t, "size": [400, 240], "people": [p]})
    assert tracker.counter == 2
    # A closer person on the floor is still eligible even after losing the
    # original distant track.
    assert any(
        tracker.step({"t": 1 + i / 6, "size": [400, 240], "people": [down]})
        for i in range(60)
    )


def test_expansion_after_gap_needs_support_and_an_implausibly_high_top():
    from detector import cost

    a = pose(x=180, sy=75, hy=96)
    a["box"] = [154, 60, 40, 76]
    b = pose(x=180, sy=125, hy=130, flat=True)
    b["box"] = [82, 40, 125, 139]
    room = polygons(BED_ONLY)
    start = observe(0, a, (400, 240), room)
    assert cost(start, observe(0.54, b, (400, 240), room)) == 100
    assert cost(start, observe(0.54, b, (400, 240), polygons({}))) < 100
    assert cost(start, observe(0.28, b, (400, 240), room)) < 100


def test_sideways_jump_to_different_torso_is_not_a_fall():
    from detector import cost

    room = polygons({})
    standing = pose(x=120, sy=25, hy=55)
    standing["box"] = [95, 10, 40, 90]
    wide = pose(x=245, sy=110, hy=112, flat=True)
    wide["box"] = [98, 40, 162, 100]
    a = observe(0, standing, (400, 240), room)
    b = observe(0.3, wide, (400, 240), room)
    assert cost(a, b) == 100
    # A real sideways drop may move both points but become much shorter.
    wide["box"][3] = 46
    assert cost(a, observe(0.3, wide, (400, 240), room)) < 100


def test_switch_to_shorter_upright_person_needs_a_visible_descent():
    # Simulate a second person becoming visible behind the bed.
    short = pose(x=120, sy=150, hy=180)
    short["box"] = [96, 130, 48, 88]
    assert not events([[up]] * 6 + [[short]] * 4, BED_ONLY)
    # A head-on collapse may keep the shoulders above the hips. Preserve
    # the alert if the camera saw an intermediate stage of the drop.
    mid = pose(x=110, sy=100, hy=138)
    mid["box"] = [85, 83, 50, 122]
    flags = events([[up]] * 6 + [[mid], [short], [short]], BED_ONLY)
    assert [f["reason"] for f in flags] == ["rapid_descent"]


def test_flat_bedding_jump_cannot_capture_existing_track():
    from detector import cost

    room = polygons(BED_ONLY)
    standing = pose(x=145, sy=45, hy=75)
    standing["box"] = [125, 20, 40, 100]
    wide = pose(x=155, sy=115, hy=125, flat=True)
    wide["box"] = [70, 80, 135, 103]
    a = observe(0, standing, (400, 240), room)
    assert cost(a, observe(0.3, wide, (400, 240), room)) == 100
    # A real fall may finish just as wide but with much less visible height.
    wide["box"][3] = 50
    assert cost(a, observe(0.3, wide, (400, 240), room)) < 100


def test_clipped_shoulders_cannot_establish_the_start_of_a_fall():
    clipped = pose(sy=5, hy=48)
    clipped["box"] = [70, 0, 60, 180]
    assert not events([[clipped]] * 5 + [[down]] * 4, BED_ONLY)
    assert events([[clipped]] * 5 + [[up]] * 4 + [[down]] * 4, BED_ONLY)


def test_full_height_reach_stays_quiet_but_floor_pose_still_alerts():
    reach = pose(sy=125, hy=140, flat=True)
    reach["box"] = [38, 60, 140, 177]
    assert not events([[up]] * 6 + [[reach]] * 5, BED_ONLY)
    flags = events([[up]] * 6 + [[reach]] * 2 + [[down]] * 4, BED_ONLY)
    assert [f["reason"] for f in flags] == ["rapid_descent"]
