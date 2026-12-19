"""Failure injection with in-memory sessions, mock providers and fake cameras."""

import hmac
import json
import threading
import time

import httpx
import numpy as np
from fastapi.testclient import TestClient

from live_worker import Feed
from pilot import Pilot, create_app
from telegram_alerts import Alerts
from test_pilot import ACCOUNT, CAM, HOST, cfg, link, login, provider
from test_telegram import MockBot, callback


class Paused(Feed):
    def start(self):
        pass


def offline(tmp_path, names=(CAM,)):
    app = Pilot(cfg(tmp_path), feed_class=Paused)
    app.store.data["owner"] = {"id": ACCOUNT}
    app.ring.devices = lambda: {v: "Sample" for v in names}
    return app


def test_retired_worker_cannot_emit_for_replacement(tmp_path):
    app = offline(tmp_path)
    app.start([CAM])
    old = app.feeds[CAM]
    app.start([CAM])
    old.notify(CAM, "old", "rapid_descent")
    assert not app.events
    app.feeds[CAM].notify(CAM, "new", "rapid_descent")
    assert len(app.events) == 1


def test_new_alert_after_ack_even_within_push_cooldown(tmp_path):
    app = offline(tmp_path)
    app.telegram = Alerts(MockBot(), 123)
    app.start([CAM])
    for count in (1, 2):
        app.notify(CAM, "room", "rapid_descent")
        app.telegram.deliver_due()
        assert len(app.telegram.bot.sent) == count
        button = app.telegram.bot.sent[-1]["reply_markup"]["inline_keyboard"][0][0]
        app.telegram.handle(callback(button["callback_data"]))
    assert not app.calls.summary()["enabled"]


def webhook(client, kind, device):
    body = json.dumps(
        {
            "meta": {"account_id": ACCOUNT},
            "data": {"type": kind, "attributes": {"source": device}},
        }
    ).encode()
    sig = "sha256=" + hmac.digest(b"test-hmac", body, "sha256").hex()
    return client.post("/ring/webhook", content=body, headers={"X-Signature": sig})


def eventually(check, timeout=4):
    expiry = time.monotonic() + timeout
    while time.monotonic() < expiry:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_signed_device_revocation_preserves_other_feeds(tmp_path):
    authorized = [CAM + str(i) for i in range(4)]
    api = create_app(cfg(tmp_path), provider([], authorized), Paused)
    p = api.state.pilot
    with TestClient(api, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        link(client)
        p.start(authorized.copy())
        feeds = p.feeds.copy()
        removed = authorized.pop()
        for _ in range(2):
            assert webhook(client, "device_removed", removed).status_code == 200
        assert eventually(lambda: set(p.feeds) == set(authorized))
        assert feeds[removed].stop.is_set()
        assert all(
            p.feeds[k] is feeds[k] and not feeds[k].stop.is_set() for k in authorized
        )
        assert p.store.data["selected"] == authorized


def test_partial_revocation_rechecks_access(tmp_path):
    api = create_app(cfg(tmp_path), provider([]), Paused)
    p = api.state.pilot
    with TestClient(api, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        link(client)
        p.start([CAM])
        checked = threading.Event()

        def confirm():
            checked.set()
            return {CAM: "Sample"}

        p.ring.devices = confirm
        assert webhook(client, "device_removed", CAM).status_code == 200
        assert checked.wait(2)
        assert eventually(lambda: CAM in p.feeds and not p.feeds[CAM].stop.is_set())


def test_startup_retries_transient_discovery_failure(tmp_path):
    conf = cfg(tmp_path)
    p = Pilot(conf, feed_class=Paused)
    p.store.data.update(owner={"id": ACCOUNT}, selected=[CAM])
    p.store.save()
    api = create_app(conf, feed_class=Paused)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("offline")
        return {CAM: "Sample", CAM + "extra": "Other"}

    p = api.state.pilot
    p.ring.devices = flaky
    with TestClient(api, base_url=HOST, headers={"Origin": HOST}):
        assert eventually(lambda: list(p.feeds) == [CAM])


def test_stop_during_discovery_cannot_restart(tmp_path):
    app = offline(tmp_path)
    app.store.data["selected"] = [CAM]

    def stop_mid_request():
        app.stop()
        return {CAM: "Sample"}

    app.ring.devices = stop_mid_request
    app.restore()
    assert not app.feeds and "selected" not in app.store.data


def test_worker_recovers_after_inference_exception():
    attempts = []
    frame = np.zeros((8, 8, 3), np.uint8)

    def load():
        attempts.append(1)

        def predict(image):
            if len(attempts) == 1:
                raise RuntimeError("private URL or token must never leak")
            return []

        return predict

    feed = Feed(None, CAM, "Room", None, model_factory=load)
    thread = threading.Thread(target=feed.consume, daemon=True)
    feed.q.put((time.monotonic(), frame))
    thread.start()
    try:
        assert eventually(lambda: len(attempts) >= 2)
        feed.q.put_nowait((time.monotonic(), frame))
        assert eventually(lambda: feed.processed == 1)
        assert not feed.stop.is_set()
        assert "private URL" not in str(feed.summary())
    finally:
        feed.stop.set()
        thread.join(2)


def test_view_warnings_are_transient_and_no_frame_storage():
    feed = Feed(None, CAM, "room", None)
    black = np.zeros((32, 32, 3), np.uint8)
    feed.check_view(0, black)
    assert "black" in feed.summary()["quality_warning"]
    feed.check_view(1, black + 120)
    assert "contrast" in feed.summary()["quality_warning"]
    for tick in range(2, 6):
        feed.check_view(tick, black + 120)
    assert "frozen" in feed.summary()["quality_warning"]
    feed.check_view(
        6, np.random.default_rng(22).integers(0, 256, (32, 32, 3), np.uint8)
    )
    assert feed.summary()["quality_warning"] is None
    assert not any(isinstance(value, np.ndarray) for value in vars(feed).values())


def test_timing_private_and_bounded(tmp_path):
    api = create_app(cfg(tmp_path), provider([]), Paused)
    with TestClient(api, base_url=HOST, headers={"Origin": HOST}) as client:
        assert client.get("/api/timing").status_code == 401
        login(client)
        link(client)
        p = api.state.pilot
        p.start([CAM])
        feed = p.feeds[CAM]
        now = time.monotonic()
        feed.started = now - 500
        feed.recent.extend([now - 400, now - 8, now - 1, now + 1])
        assert feed.timing(now) == {
            "duration_ms": 300000,
            "analyses_ms": [292000, 299000],
        }
        data = client.get("/api/timing")
        assert (
            data.status_code == 200
            and CAM not in data.text
            and "Sample" not in data.text
        )
        assert len(data.json()[0]["analyses_ms"]) == 2


def test_startup_recovers_available_subset_without_selecting_new_devices(tmp_path):
    p = offline(tmp_path, [CAM, "extra"])
    p.store.data["selected"] = [CAM, "temporarily-missing"]
    assert p.restore() is False
    first = p.feeds[CAM]
    assert list(p.feeds) == [CAM]
    p.ring.devices = lambda: {
        CAM: "camera",
        "temporarily-missing": "returned",
        "extra": "not selected",
    }
    assert p.restore() is True
    assert p.feeds[CAM] is first and list(p.feeds) == p.store.data["selected"]


def test_bad_discovery_does_not_erase_selection(tmp_path):
    p = Pilot(cfg(tmp_path), feed_class=Paused)
    p.store.data.update(owner={"id": ACCOUNT}, selected=[CAM])
    p.ring.access = lambda: "mock"
    p.removals.add(CAM)
    for malformed in ([None], {}, [1], [{"type": "devices"}], [{"type": "unknown"}]):
        p.ring.api = lambda *args, malformed=malformed: {"data": malformed}
        assert p.restore() is False
        assert p.store.data["selected"] == [CAM] and p.removals == {CAM}


def test_removal_during_selection(tmp_path):
    import pytest

    p = offline(tmp_path)
    p.start([CAM])

    def revoke():
        p.ring.webhook = lambda *a: "target"
        p.webhook(b"", "")
        return {"target": "sample"}

    p.ring.devices = revoke
    with pytest.raises(ValueError, match="Selection changed"):
        p.start(["target"])
    assert list(p.feeds) == [CAM]


def test_account_revocation_during_disk_failure(tmp_path, monkeypatch):
    config = cfg(tmp_path)
    api = create_app(config, provider([]), Paused)
    p = api.state.pilot
    with TestClient(api, base_url=HOST, headers={"Origin": HOST}) as client:
        login(client)
        link(client)
        p.start([CAM])
        old = p.feeds[CAM]

        def fail():
            raise OSError("disk")

        with monkeypatch.context() as patch:
            patch.setattr(p.store, "save", fail)
            assert webhook(client, "app_integration_removed", CAM).status_code == 503
            assert old.stop.is_set() and not p.feeds
            assert "owner" not in p.store.data
            assert p.save_pending
        assert eventually(lambda: not p.save_pending)
        reopened = create_app(config, provider([]), Paused)
        assert "owner" not in reopened.state.pilot.store.data


def test_probe_recovers_after_one_fallback(monkeypatch):
    import live_worker

    attempts = []

    def read(camera, token, stop, **kw):
        attempts.append(kw["fast_probe"])
        if len(attempts) == 1:
            raise RuntimeError("redacted")
        if len(attempts) == 3:
            stop.set()
        yield time.monotonic(), None

    monkeypatch.setenv("RING_FAST_PROBE", "1")
    monkeypatch.setattr(live_worker, "read_stream", read)
    ring = type("Fake", (), {"access": lambda self: "mock"})()
    feed = Feed(ring, CAM, "sample", None, reader=read)
    monkeypatch.setattr(feed.stop, "wait", lambda seconds: None)
    feed.receive()
    assert attempts == [True, False, True]
    assert feed.read_failures == 1


def test_delivery_failure_does_not_end_inference():
    def fail(*args):
        raise RuntimeError("partial delivery")

    feed = Feed(None, CAM, "Room", fail)
    feed.detector.step = lambda frame: [{"reason": "rapid_descent"}]
    for i in range(2):
        feed.process(1 + i / 6, np.zeros((4, 4, 3)), lambda image: [])
    assert feed.dispatch_failures == feed.processed == 2
    assert not feed.stop.is_set()


def test_flag_context_distinguishes_support_and_floor_without_storing_pose():
    from test_detector import ROOM, bed, down, up

    for target, zone in [(down, "floor"), (bed, "support")]:
        sent = []
        feed = Feed(
            None, CAM, "Room", lambda *args, dest=sent: dest.append(args), room=ROOM
        )
        image = np.zeros((240, 400, 3), np.uint8)
        for i, person in enumerate([up] * 8 + [target] * 10):
            feed.process(1 + i / 6, image, lambda _, p=person: [p])
        (row,) = feed.summary()["recent_flag_context"]
        assert row["zone"] == zone and row["visible_tracks"] == 1
        assert row["reason"] == sent[0][-1] == "rapid_descent"
        assert all(type(v) in (bool, int, str) for v in row.values())
        assert row["max_track_gap_ms"] == 167
