from robustness.posture import ROOM, simulate


def test_reconnect_delays_prolonged_pose_instead_of_counting_unseen_time():
    times = list(range(0, 7000, 200)) + list(range(14000, 24000, 200))
    assert simulate(times, 0) == [22000]
    assert simulate(times, 0, limit=21000) == []


def test_same_flat_occupant_and_bed_across_two_sessions():
    times = list(range(0, 10000, 200)) + list(range(16000, 26000, 200))
    assert simulate(times, 0, y=120) == [8000, 24000]
    assert simulate(times, 0, y=120, room=ROOM) == []
    assert simulate(times, 0, room=ROOM) == [8000, 24000]


def test_occlusions_can_hide_a_prolonged_low_pose():
    times = list(range(0, 60000, 200))
    assert simulate(times, 0, occlusion=True) == []
    assert simulate(times, 0) == [8000]
