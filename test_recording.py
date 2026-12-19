"""Recording replays use only fake traffic and the local detector."""

import json
from datetime import datetime

import httpx
import pytest

from deploy.export_clip import checked_target, fetch
from detector import Observation
from robustness.recording import compare, retrieve
from test_detector import ROOM, bed, down, pose

TARGET = "https://download-eu-south-2.prod.phoenix.devices.amazon.dev/signed"
STATE = {
    "owner": {"access": "fake"},
    "hardware": "test",
    "selected": ["yes"],
    "rooms": {"yes": ROOM},
}


def test_no_credentials_on_download_or_private_data_in_metadata():
    def send(request):
        if request.url.host == "api.amazonvision.com":
            assert request.headers["authorization"] == "Bearer fake"
            if request.method == "GET":
                devices = [
                    {"attributes": {"name": "fixture"}, "id": i} for i in ("no", "yes")
                ]
                return httpx.Response(200, json={"data": devices})
            assert request.url.path.endswith("/yes/media/video/download")
            assert not json.loads(request.content)["audio_options"]["audio_enabled"]
            return httpx.Response(303, headers={"Location": TARGET})
        assert str(request.url) == TARGET and request.method == "GET"
        assert (
            "authorization" not in request.headers
            and "hardware_id" not in request.headers
        )
        return httpx.Response(
            206,
            headers={
                "Content-Type": "video/mp4",
                "X-Media-Timestamp": "1250",
                "X-Media-Length": "650",
            },
            content=b"fixture",
        )

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        meta, video = b"".join(fetch(client, STATE, "fixture", 1000, 1)).split(b"\n", 1)
        assert json.loads(meta) == {
            "partial": True,
            "start_ms": 1250,
            "length_ms": 650,
            "room": ROOM,
        }
        assert video == b"fixture"
        with pytest.raises(ValueError):
            list(fetch(client, STATE, "other", 1000, 1))


@pytest.mark.parametrize(
    "url",
    [
        TARGET.replace("https", "http"),
        TARGET.replace("dev/", "dev.example/"),
        "https://localhost/",
        "https://127.0.0.1/",
        TARGET.replace("https://", "https://user@"),
    ],
)
def test_reject_untrusted_redirect(url):
    with pytest.raises(ValueError):
        checked_target(url)


def test_no_ambiguous_time():
    with pytest.raises(ValueError):
        retrieve("fixture", datetime(2020, 1, 1), 15)


def test_replay_boundary_does_not_change_production_rule():
    bent = pose(sy=176, hy=114, flat=True)
    original = Observation.resting_flat
    runs = [
        [(i / 6, (400, 240), [person]) for i in range(61)]
        for person in (bed, down, bent)
    ]
    result = compare(runs, {"support": ROOM["support"]})
    assert [bool(r["events"]) for r in result["current"]] == [False, True, False]
    assert all(r["events"] for r in result["pre_calibration"])
    assert original is Observation.resting_flat


def test_partial_pose_sequence_cannot_bridge_gap():
    frames = [(i / 6, (400, 240), [down]) for i in range(61) if i < 24 or i >= 40]
    assert not compare([frames], None)["current"][0]["events"]


def test_decode_uses_timestamp_grid_no_frames_or_audio_saved():
    import io

    import av
    import numpy as np

    from robustness.recording import sample

    data = io.BytesIO()
    with av.open(data, "w", format="mp4") as output:
        track = output.add_stream("mpeg4", rate=24)
        track.codec_context.width, track.codec_context.height = 64, 48
        track.codec_context.pix_fmt = "yuv420p"
        for i in range(48):
            frame = av.VideoFrame.from_ndarray(
                np.zeros((48, 64, 3), dtype=np.uint8), format="bgr24"
            )
            frame.pts = i
            for pkt in track.encode(frame):
                output.mux(pkt)
        for pkt in track.encode():
            output.mux(pkt)
    seen = []

    def model(frame):
        seen.append(frame.shape)
        return []

    last, runs = sample(data.getvalue(), model)
    assert last == pytest.approx(47 / 24)
    assert seen == [(48, 64, 3)] * 48
    for i, run in enumerate(runs):
        assert len(run) == 12
        assert [t for t, _, _ in run] == pytest.approx(
            [(i + 4 * j) / 24 for j in range(12)]
        )

    # Preserve the original recording clock while skipping earlier inference.
    from robustness.bedside import replay_crop

    seen.clear()
    _, tail = sample(data.getvalue(), model, start_seconds=1)
    assert [run[0][0] for run in tail] == pytest.approx([1 + i / 24 for i in range(4)])
    assert len(seen) == 24
    seen.clear()
    assert (
        replay_crop(
            data.getvalue(), model, (0.5, 0, 1, 1), (0, 0, 1, 1), start_seconds=1
        )
        == [None] * 4
    )
    assert seen == [(48, 32, 3)] * 24
    with pytest.raises(ValueError):
        sample(data.getvalue(), model, start_seconds=-1)

    from robustness.bedside import replay_active

    seen.clear()
    replay = replay_active(data.getvalue(), model, (0, 0, 1, 1), (0, 0, 1, 1))
    assert replay == {"samples": 12, "active": 0, "flags": []}
    assert not seen
