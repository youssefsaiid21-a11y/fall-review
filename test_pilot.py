import hmac
import json
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from live_worker import Feed
from pilot import create_app
from ring_link import nonce_for

HOST = "https://pilot.invalid"
CAM = "ava1.ring.device.test"
ACCOUNT = "ava1.ring.account.test"


def cfg(tmp_path):
    return {
        "PUBLIC_ORIGIN": HOST,
        "STATE_KEY": Fernet.generate_key(),
        "STATE_PATH": str(tmp_path / "state"),
        "OWNER_KEY": "p" * 40,
        "RING_CLIENT_ID": "testapp",
        "RING_CLIENT_SECRET": "secret",
        "RING_HMAC_KEY": "test-hmac",
    }


def provider(calls, cameras=(CAM,)):
    def ring(req):
        calls.append((req.method, req.url.path))
        assert req.headers["Hardware_Id"] and req.headers["User-Agent"].startswith(
            "FallReview"
        )
        if req.url.host == "oauth.ring.com":
            data = parse_qs(req.content.decode())
            assert data["client_secret"] == ["secret"]
            if data.get("code") == ["bad"]:
                return httpx.Response(400)
            return httpx.Response(
                200,
                json={
                    "access_token": "private-test-token",
                    "refresh_token": "new-refresh-token",
                    "expires_in": 14400,
                },
            )
        assert req.headers["Authorization"] == "Bearer private-test-token"
        if req.url.path == "/v1/users/me":
            return httpx.Response(
                200,
                json={
                    "data": {"id": ACCOUNT, "attributes": {"email": "test@example.com"}}
                },
            )
        if req.url.path == "/v1/accounts/me/app-integrations":
            body = json.loads(req.content)
            if req.method == "POST":
                assert body["account_identifier"] == "t***@example.com"
            else:
                assert req.method == "PATCH" and body["status"] == "completed"
            return httpx.Response(204)
        if req.url.path == "/v1/devices":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": camera,
                            "type": "devices",
                            "attributes": {"name": "Sample"},
                        }
                        for camera in cameras
                    ]
                },
            )
        raise AssertionError(req.url.path)

    return httpx.MockTransport(ring)


def login(client):
    assert client.post("/api/login", json={"key": "p" * 40}).status_code == 200


def link(client):
    for _ in range(2):
        assert (
            client.post(
                "/ring/token", data={"client_id": "testapp", "code": "sample"}
            ).status_code
            == 200
        )
    stamp = str(int(time.time() * 1000))
    body = {"time": stamp, "nonce": nonce_for("test-hmac", stamp, ACCOUNT)}
    assert client.post("/api/claim", json={**body, "nonce": "wrong"}).status_code == 403
    old = str(int(stamp) - 601000)
    assert (
        client.post(
            "/api/claim",
            json={"time": old, "nonce": nonce_for("test-hmac", old, ACCOUNT)},
        ).status_code
        == 403
    )
    assert client.post("/api/claim", json=body).status_code == 200
    assert client.post("/api/claim", json=body).status_code == 403


def test_auth(tmp_path):
    calls = []
    config = cfg(tmp_path)
    app = create_app(config, provider(calls))
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        assert client.get("/api/status").status_code == 401
        assert client.get("/ring/link").status_code == 200
        assert client.get("/pilot.js").status_code == 200
        assert client.get("/.env").status_code == 404
        assert (
            client.post(
                "/api/login",
                headers={"Origin": "https://other.invalid"},
                json={"key": config["OWNER_KEY"]},
            ).status_code
            == 403
        )
        login(client)
        assert (
            client.post(
                "/ring/token", data={"client_id": "wrong", "code": "sample"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/ring/token", data={"client_id": "testapp", "code": "bad"}
            ).status_code
            == 502
        )
        link(client)
        assert calls.count(("GET", "/v1/users/me")) == 1
        assert client.get("/api/devices").json() == {CAM: "Sample"}
        assert (
            client.post("/api/start", json={"devices": ["not-authorized"]}).status_code
            == 400
        )
        app.state.pilot.store.data["owner"]["expires"] = 0
        assert client.get("/api/devices").status_code == 200
        assert calls.count(("POST", "/oauth/token")) == 3
        assert b"private-test-token" not in (tmp_path / "state").read_bytes()
        assert "private-test-token" not in client.get("/api/status").text
        assert (
            client.post(
                "/api/phone", json={"endpoint": "http://localhost/", "keys": {}}
            ).status_code
            == 400
        )
    with TestClient(
        create_app(config, provider(calls)), base_url=HOST, headers={"Origin": HOST}
    ) as client:
        login(client)
        assert client.get("/api/status").json()["linked"]
        raw = json.dumps(
            {
                "meta": {"account_id": ACCOUNT},
                "data": {"type": "app_integration_removed"},
            }
        ).encode()
        assert client.post("/ring/webhook", content=raw).status_code == 403
        sig = "sha256=" + hmac.digest(b"test-hmac", raw, "sha256").hex()
        assert (
            client.post(
                "/ring/webhook", content=raw, headers={"X-Signature": sig}
            ).status_code
            == 200
        )
        assert not client.get("/api/status").json()["linked"]


def test_explicit_camera_selection(tmp_path):
    started = []

    class Paused(Feed):
        def start(self):
            started.append(self.device)

    cameras = [f"{CAM}{i}" for i in range(5)]
    chosen = [cameras[i] for i in (3, 0, 4, 2)]
    config = cfg(tmp_path)
    app = create_app(config, provider([], cameras), Paused)
    pilot = app.state.pilot
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        link(client)
        assert client.get("/api/status").json()["max_cameras"] == 4
        assert len(client.get("/api/devices").json()) == 5
        assert not started
        for count in range(1, 5):
            started.clear()
            previous = list(pilot.feeds.values())
            ids = chosen[:count]
            assert client.post("/api/start", json={"devices": ids}).status_code == 200
            assert started == list(pilot.feeds) == ids
            assert all(feed.stop.is_set() for feed in previous)
            assert pilot.store.data["selected"] == ids

        running = dict(pilot.feeds)
        started.clear()
        for invalid in (
            [],
            cameras,
            [chosen[0], chosen[0]],
            [*chosen[:3], "unknown"],
            chosen[0],
            {chosen[0]: True},
            [None],
            [[]],
        ):
            response = client.post("/api/start", json={"devices": invalid})
            assert response.status_code == 400
            assert not started and pilot.feeds == running
            assert not any(feed.stop.is_set() for feed in running.values())
            assert pilot.store.data["selected"] == chosen

    app = create_app(config, provider([], cameras), Paused)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        assert started == chosen
        assert client.post("/api/stop").status_code == 200
        assert not app.state.pilot.feeds
        assert "selected" not in app.state.pilot.store.data


def test_reconnect_without_backlog():
    count = []

    class Fake:
        def access(self):
            return "test"

    def read(device, token, stop):
        count.append(1)
        yield time.monotonic(), None
        if len(count) == 2:
            stop.set()

    feed = Feed(Fake(), CAM, "Sample", None, reader=read)
    feed.receive()
    assert feed.sessions == 2 and feed.dropped == 1 and feed.worst_gap > 0


@pytest.mark.skipif(
    not Path("samples/fall-02.mp4").is_file(), reason="Local URFD sample required"
)
def test_recorded_end_to_end(tmp_path, monkeypatch):
    # Real decoding and pose inference. Substitute only Ring and the external delivery service.
    done = threading.Event()
    alerts = []

    class Replay(Feed):
        def start(self):
            from vision import Pose, frames

            model = Pose()
            images = []

            def capture(img):
                images.append(img[:, 320:])
                return []

            for f in frames("samples/fall-02.mp4", capture, rate=6):
                self.process(self.started + f["t"], images.pop(), model)

    app = create_app(cfg(tmp_path), provider([]), Replay)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        link(client)
        monkeypatch.setattr(
            app.state.pilot.phone,
            "send",
            lambda sub, test, receipt, message: (alerts.append(test), done.set()),
        )
        sub = {
            "endpoint": "https://web.push.apple.com/test",
            "keys": {"p256dh": "q" * 87, "auth": "q" * 22},
        }
        assert client.post("/api/phone", json=sub).status_code == 200
        assert client.post("/api/test").json()["accepted"]
        done.clear()
        assert client.post("/api/start", json={"devices": [CAM]}).status_code == 200
        assert done.wait(3)
        status = client.get("/api/status").json()
        assert status["events"][0]["reason"] == "rapid_descent"
        assert alerts == [True, False]
        assert client.post("/api/stop").status_code == 200
        assert client.get("/api/status").json()["feeds"] == []


def test_encrypted_push_payload(tmp_path, monkeypatch):
    import requests
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from ring_link import encoded

    app = create_app(cfg(tmp_path), provider([]))
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    pub = key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    sub = {
        "endpoint": "https://web.push.apple.com/test",
        "keys": {"p256dh": encoded(pub), "auth": encoded(b"a" * 16)},
    }
    sent = []

    def blocked(self, request, **kwargs):
        assert request.url == sub["endpoint"]
        assert request.headers["Authorization"].lower().startswith("vapid ")
        assert request.headers["Content-Encoding"] == "aes128gcm"
        assert b"Check the cameras" not in request.body
        assert request.headers["Urgency"] == "high"
        sent.append(len(request.body))
        response = requests.Response()
        response.status_code = 201
        return response

    monkeypatch.setattr(requests.Session, "send", blocked)
    app.state.pilot.phone.send(sub)
    assert sent[0] > 100


def test_phone_setup_before_ring(tmp_path):
    config = {k: v for k, v in cfg(tmp_path).items() if not k.startswith("RING_")}
    with TestClient(
        create_app(config), base_url=HOST, headers={"Origin": HOST}
    ) as client:
        login(client)
        assert client.get("/api/status").json()["configured"] is False
        assert client.post("/ring/token", data={"code": "x"}).status_code == 503
        assert client.post("/api/test").json()["accepted"] is False


def test_one_time_phone_receipt(tmp_path, monkeypatch):
    app = create_app(cfg(tmp_path), provider([]))
    received = []
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        monkeypatch.setattr(
            app.state.pilot.phone,
            "send",
            lambda sub, test, receipt, message: received.append(receipt),
        )
        sub = {
            "endpoint": "https://web.push.apple.com/test",
            "keys": {"p256dh": "q" * 87, "auth": "q" * 22},
        }
        assert client.post("/api/phone", json=sub).status_code == 200
        assert client.post("/api/test").json()["accepted"]
        assert client.post("/phone/receipt", json={"id": "wrong"}).status_code == 403
        assert (
            client.post("/phone/receipt", json={"id": received[0]}).status_code == 204
        )
        assert (
            client.post("/phone/receipt", json={"id": received[0]}).status_code == 403
        )
        assert "confirmed" in client.get("/api/status").json()["delivery"]


def test_custom_signals(tmp_path, monkeypatch):
    config = cfg(tmp_path)
    app = create_app(config, provider([]))
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        rules = client.get("/api/rules").json()
        rules["lost_after_descent"]["push"] = False
        rules["rapid_descent"]["message"] = "Please check in"
        assert client.post("/api/rules", json=rules).status_code == 200
        assert client.post("/api/rules", json={}).status_code == 400
        p = app.state.pilot
        p.feeds[CAM] = object()
        delivered = []
        seen = threading.Event()
        monkeypatch.setattr(
            p, "deliver", lambda message: (delivered.append(message), seen.set())
        )
        p.notify(CAM, "Bedroom", "lost_after_descent")
        assert not delivered
        p.notify(CAM, "Bedroom", "rapid_descent")
        p.notify(CAM, "Bedroom", "rapid_descent")
        assert seen.wait(1)
        assert delivered == ["Please check in"] and len(p.events) == 3
        p.feeds.clear()
    with TestClient(
        create_app(config, provider([])), base_url=HOST, headers={"Origin": HOST}
    ) as client:
        login(client)
        assert client.get("/api/rules").json() == rules


def test_camera_room_map(tmp_path):
    import base64
    import hashlib

    from test_detector import ROOM

    class Paused(Feed):
        def start(self):
            pass

    config = cfg(tmp_path)
    app = create_app(config, provider([]), Paused)
    payload = {"device": CAM, "room": ROOM}
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as c:
        page = c.get("/calibrate.html")
        script = page.text.split("<script>")[1].split("</script>")[0]
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        assert "sha256-" + digest in page.headers["Content-Security-Policy"]
        assert c.post("/api/room", json=payload).status_code == 401
        login(c)
        link(c)
        assert (
            c.post("/api/room", json={**payload, "device": "unknown"}).status_code
            == 400
        )
        for invalid in [
            {},
            {"floor": [[[0, 1]]]},
            {"floor": [[[1, 0], [1, 2], [0, 0]]]},
            {**ROOM, "photo": "private"},
        ]:
            assert (
                c.post("/api/room", json={"device": CAM, "room": invalid}).status_code
                == 400
            )
        assert c.post("/api/room", json=payload).json() == {"mapped": True}
        assert b'"floor"' not in (tmp_path / "state").read_bytes()
    app = create_app(config, provider([]), Paused)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as c:
        login(c)
        assert c.get("/api/status").json()["mapped"] == [CAM]
        assert c.post("/api/start", json={"devices": [CAM]}).status_code == 200
        assert app.state.pilot.feeds[CAM].room == ROOM
        assert (
            c.post("/api/room", json={"device": CAM, "room": None}).status_code == 409
        )
        c.post("/api/stop")
        assert c.post("/api/room", json={"device": CAM, "room": None}).json() == {
            "mapped": False
        }
        assert not c.get("/api/status").json()["mapped"]


def test_live_map_persists_across_gaps():
    import numpy as np

    from test_detector import ROOM, bed, down

    hits = []
    f = Feed(None, CAM, "Room", lambda *event: hits.append(event[-1]), room=ROOM)
    image = np.zeros((240, 400, 3))
    for start, person in [(10, bed), (24, bed), (40, down)]:
        for i in range(55):
            f.process(start + i / 6, image, lambda img, person=person: [person])
        if person is bed:
            assert not hits
    assert hits == ["persistent_low_pose"]


def test_worker_rate_exposes_slow_analysis(monkeypatch):
    f = Feed(None, CAM, "Room", None)
    f.started = 0
    f.status = "receiving"
    monkeypatch.setattr("live_worker.time.monotonic", lambda: 20)
    f.last_processed = 20
    f.recent.extend([20 - i / 3 for i in range(60)])
    assert f.summary()["analysis_hz"] == 3
    assert f.summary()["status"] == "below target rate"
    f.recent.clear()
    f.recent.extend([20 - i / 6 for i in range(60)])
    assert f.summary()["status"] == "receiving"
    f.last_processed = 15
    assert f.summary()["status"] == "waiting for analysis"


@pytest.mark.parametrize("fps", [6, 10, 15, 20, 24, 25, 30])
def test_camera_sampling_rate_and_resume(monkeypatch, fps):
    from contextlib import nullcontext
    from types import SimpleNamespace

    import live_worker

    clock = [100.0]

    def decode(video):
        assert video == 0
        for i in range(10 * fps):
            clock[0] = 100 + i / fps
            yield SimpleNamespace(to_ndarray=lambda format: None)
        for t in (114, 114.01, 114.02, 114.17, 158):
            clock[0] = t
            yield SimpleNamespace(to_ndarray=lambda format: None)

    monkeypatch.setattr(
        live_worker, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(
        live_worker.av,
        "open",
        lambda *a, **k: nullcontext(SimpleNamespace(decode=decode)),
    )
    ts = [t for t, _ in live_worker.read_stream("camera", "fake", threading.Event())]
    assert len(ts[:-2]) == 60
    assert ts[-2:] == [114, 114.17]


def test_rotations_keep_slots_and_avoid_instant_close():
    from live_worker import ROTATION_SECONDS, next_rotation

    slots = [100 + i * ROTATION_SECONDS / 4 for i in range(1, 5)]
    assert [next_rotation(100, slot) for slot in slots] == slots
    for slot in slots:
        assert next_rotation(slot + 4, slot) == slot + ROTATION_SECONDS
        assert next_rotation(slot + 13, slot) == slot + ROTATION_SECONDS
        assert next_rotation(slot - 1, slot) - (slot - 1) == ROTATION_SECONDS


def test_probe_fallback_for_camera_that_needs_more_data(monkeypatch):
    import live_worker

    probes = []

    def reader(device, token, stop, *, first_close, fast_probe):
        probes.append(fast_probe)
        if len(probes) == 1:
            raise OSError("could not start")
        stop.set()
        yield 0, None

    monkeypatch.setattr(live_worker, "read_stream", reader)
    monkeypatch.setenv("RING_FAST_PROBE", "1")
    ring = type("Camera", (), {"access": lambda self: "mock"})()
    feed = Feed(ring, CAM, "Room", None, reader=reader)
    monkeypatch.setattr(feed.stop, "wait", lambda seconds: None)
    feed.receive()
    assert probes == [True, False]


def test_slow_open_and_early_stop(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    import live_worker

    clock = [0.0]
    stop = threading.Event()

    def decode(video):
        assert not stop.is_set()
        for t in [11, 12, 14, 15, 16]:
            clock[0] = t
            yield SimpleNamespace(to_ndarray=lambda format: None)

    def open_media(url, format, options, timeout):
        assert options["analyzeduration"] == "300000"
        assert (
            options["tls_verify"] == "1" and options["allowed_media_types"] == "video"
        )
        clock[0] = 11
        return nullcontext(SimpleNamespace(decode=decode))

    monkeypatch.setattr(
        live_worker, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(live_worker.av, "open", open_media)
    assert [
        t
        for t, _ in live_worker.read_stream(
            "cam", "fake", stop, first_close=10, fast_probe=True
        )
    ] == [11, 12, 14]
    stop.set()
    assert list(live_worker.read_stream("cam", "fake", stop, fast_probe=True)) == []
