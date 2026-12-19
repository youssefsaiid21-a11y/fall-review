from evaluate import score


def sample(*times, usable=True):
    return {
        "last_sample_s": 60 - 1 / 6,
        "frames_with_pose": int(usable),
        "events": [{"time_s": t} for t in times],
    }


def test_one_to_one_and_misses():
    result = score([("a", [[2, 8], [12, 18]], sample(3, 4, 20)), ("b", [], sample(10))])
    assert result["matched"] == 1 and result["missed"] == 1
    assert result["seconds_from_onset_to_flag"] == [1]
    assert result["repeated_flags"] == 1
    assert result["unmatched_flags"] == 2
    assert result["flags_per_negative_hour"] == 60


def test_zero_pose_does_not_hide_a_miss_or_count_as_negative_time():
    result = score(
        [("a", [], sample(usable=False)), ("b", [[1, 10]], sample(usable=False))]
    )
    assert result["missed"] == 1
    assert result["negative_clips_with_no_pose"] == 1
    assert result["flags_per_negative_hour"] is None
