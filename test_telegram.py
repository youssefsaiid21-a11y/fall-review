"""Isolated Telegram transport and full pilot notification checks."""

import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

import telegram_alerts
from pilot import Pilot
from telegram_alerts import Alerts, Bot, BotError
from test_pilot import CAM, cfg


class MockBot:
    def __init__(self):
        self.sent = []
        self.responses = []

    def call(self, method, **args):
        if method == "sendMessage":
            self.sent.append(args)
        else:
            self.responses.append((method, args))


def callback(data, owner=123, sender=123, kind="private"):
    return {
        "callback_query": {
            "id": "reply",
            "data": data,
            "from": {"id": sender},
            "message": {"chat": {"id": owner, "type": kind}},
        }
    }


@pytest.fixture
def scheduled(monkeypatch):
    now = [1000.0]
    clock = SimpleNamespace(time=time.time, monotonic=lambda: now[0])
    monkeypatch.setattr(telegram_alerts, "time", clock)
    return Alerts(MockBot(), 123), now


def test_private_pair_and_ack(scheduled):
    alerts, now = scheduled
    key = alerts.alert("Check the cameras now.", device=CAM)
    alerts.deliver_due()
    assert alerts.alert("Updated", device=CAM) == key
    assert len(alerts.bot.sent) == 1
    assert (
        alerts.bot.sent[0]["chat_id"] == 123
        and not alerts.bot.sent[0]["disable_notification"]
    )
    button = alerts.bot.sent[0]["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "I’m checking"
    for kwargs in [{"owner": 124}, {"sender": 125}, {"kind": "group"}]:
        alerts.handle(callback(button["callback_data"], **kwargs))
        assert key in alerts.pending
    now[0] += 29
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 1
    now[0] += 1
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 1
    assert alerts.bot.sent[-1]["text"] == "Check the cameras now."
    alerts.handle(callback(button["callback_data"]))
    assert not alerts.pending
    now[0] += 32
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 1


def test_test_is_delayed_and_never_repeats(scheduled):
    alerts, now = scheduled
    alerts.handle(callback("test", sender=999))
    assert not alerts.next_test
    alerts.handle(callback("test"))
    now[0] += 9
    alerts.deliver_due()
    assert not alerts.bot.sent
    now[0] += 1
    alerts.deliver_due()
    assert alerts.bot.sent[0]["text"].startswith("TEST · Check the cameras now")
    now[0] += 31
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 1
    alerts.handle(callback("ack:" + next(iter(alerts.pending))))
    assert alerts.status == "Test acknowledged"


def test_reminder_expiry_and_routing(tmp_path, scheduled):
    alerts, now = scheduled
    app = Pilot(cfg(tmp_path))
    app.telegram = alerts
    app.feeds[CAM] = object()
    app.notify(CAM, "Private room", "rapid_descent")
    for _ in range(11):
        alerts.deliver_due()
        now[0] += 30
    assert len(alerts.bot.sent) == 1
    assert not alerts.pending
    assert all(
        m["text"].startswith("Check the cameras now")
        and "Private room" not in m["text"]
        for m in alerts.bot.sent
    )
    app.store.data["rules"] = {"rapid_descent": {"push": False}}
    app.last_alert.clear()
    app.notify(CAM, "Private room", "rapid_descent")
    assert not alerts.pending
    app.ring.client.close()


def test_untrusted_commands_ignored(scheduled):
    alerts, _ = scheduled
    for chat, user, age in [(456, 456, 0), (123, 999, 0), (123, 123, 300)]:
        alerts.handle(
            {
                "message": {
                    "chat": {"type": "private", "id": chat},
                    "from": {"id": user, "is_bot": False},
                    "date": time.time() - age,
                    "text": "/tone",
                }
            }
        )
    assert not alerts.bot.responses


def test_http_api_no_secret_leak():
    def endpoint(req):
        assert req.url.host == "api.telegram.org"
        assert json.loads(req.content)["chat_id"] == 123
        return httpx.Response(403, json={"ok": False, "description": "private-details"})

    token = "12345678:" + "x" * 35
    bot = Bot(token, httpx.MockTransport(endpoint))
    with pytest.raises(BotError) as error:
        bot.call("sendMessage", chat_id=123, text="test")
    assert token not in str(error.value) and "private-details" not in str(error.value)
    bot.http.close()


@pytest.mark.parametrize(
    "failure", ["offline", "unavailable", "bad_json", "missing_id"]
)
def test_recover_first_send_without_repeating_calls(scheduled, failure):
    alerts, now = scheduled
    attempts, incidents = [], []

    def endpoint(req):
        attempts.append(json.loads(req.content))
        if len(attempts) == 1:
            if failure == "offline":
                raise httpx.ConnectTimeout("offline")
            if failure == "unavailable":
                return httpx.Response(503, json={"ok": False})
            if failure == "missing_id":
                return httpx.Response(200, json={"ok": True, "result": {}})
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    alerts.bot = Bot("12345678:" + "x" * 35, httpx.MockTransport(endpoint))
    try:
        key = alerts.alert(
            "Check the cameras now. Possible fall.",
            device=CAM,
            on_new=lambda: incidents.append(1),
        )
        alerts.deliver_due()
        assert alerts.status == "Send failed"
        now[0] += 1
        alerts.deliver_due()
        assert len(attempts) == 1
        now[0] += 1
        alerts.deliver_due()
        assert len(attempts) == 2
        assert alerts.pending[key]["count"] == 1
        now[0] += 29
        alerts.deliver_due()
        assert len(attempts) == 2
        now[0] += 1
        alerts.deliver_due()
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert attempts[0]["chat_id"] == 123 and incidents == [1]
    finally:
        alerts.close()


def test_rate_limit_respects_delay_and_original_expiry(scheduled):
    alerts, now = scheduled
    times = []

    def endpoint(req):
        times.append(now[0])
        return httpx.Response(
            429, json={"ok": False, "parameters": {"retry_after": 65}}
        )

    alerts.bot = Bot("12345678:" + "x" * 35, httpx.MockTransport(endpoint))
    try:
        alerts.alert("Alert", device=CAM)
        for _ in range(301):
            alerts.deliver_due()
            now[0] += 1
        assert times == [1000, 1065, 1130, 1195, 1260]
        assert not alerts.pending
    finally:
        alerts.close()


@pytest.mark.parametrize("failure", ["timeout", "forbidden", "offline"])
def test_no_retry_storm_or_extension_on_outage(scheduled, failure):
    alerts, now = scheduled
    times = []

    def endpoint(req):
        times.append(now[0])
        if failure == "timeout":
            raise httpx.ReadTimeout("delivery unknown")
        if failure == "offline":
            raise httpx.ConnectError("no connection")
        return httpx.Response(403, json={"ok": False})

    alerts.bot = Bot("12345678:" + "x" * 35, httpx.MockTransport(endpoint))
    try:
        alerts.alert("Alert", device=CAM)
        for _ in range(360):
            alerts.deliver_due()
            now[0] += 1
        expected = list(range(1000, 1300, 30))
        if failure == "offline":
            expected[1:1] = [1002, 1006, 1014]
        assert times == expected
        assert not alerts.pending
    finally:
        alerts.close()


def test_success_never_queues_a_reminder(scheduled):
    alerts, now = scheduled
    key = alerts.alert("Alert", device=CAM)
    alerts.deliver_due()
    work = []
    executor = SimpleNamespace(submit=lambda fn, *args: work.append((fn, args)))
    now[0] += 30
    alerts.deliver_due(executor=executor)
    now[0] += 30
    alerts.deliver_due(executor=executor)
    assert not work
    alerts.handle(callback("ack:" + key))
    assert len(alerts.bot.sent) == 1 and not alerts.pending


def test_test_and_live_incidents_do_not_merge(scheduled):
    alerts, now = scheduled
    test = alerts.alert("ignored", test=True, device=CAM)
    alerts.deliver_due()
    live = alerts.alert("Live", device=CAM)
    assert live != test
    alerts.handle(callback("ack:" + test))
    alerts.deliver_due()
    assert [m["text"] for m in alerts.bot.sent] == [telegram_alerts.TEST, "Live"]
    alerts.handle(callback("ack:" + test))
    assert live in alerts.pending
    now[0] += 300
    alerts.handle(callback("ack:" + live))
    assert alerts.bot.responses[-1][1]["text"] == "This alert is no longer active."


def test_scheduled_test_cannot_interrupt_live_alert(scheduled):
    alerts, now = scheduled
    alerts.handle(callback("test"))
    now[0] += 5
    alerts.alert("Live", device=CAM)
    alerts.deliver_due()
    now[0] += 5
    alerts.deliver_due()
    assert [m["text"] for m in alerts.bot.sent] == ["Live"]


def test_ack_during_send_cannot_restore_pending_status(scheduled):
    alerts, _ = scheduled
    key = alerts.alert("Live", device=CAM)
    original = alerts.bot.call

    def send(method, **args):
        if method == "sendMessage":
            alerts.handle(callback("ack:" + key))
        return original(method, **args)

    alerts.bot.call = send
    alerts.deliver_due()
    assert not alerts.pending
    assert alerts.status == "Acknowledged"


def test_owner_ack_matches_the_camera_message(scheduled):
    alerts, now = scheduled
    original = alerts.bot.call

    def send(method, **args):
        original(method, **args)
        if method == "sendMessage":
            return {"message_id": len(alerts.bot.sent)}

    alerts.bot.call = send
    first = alerts.alert("First", device="one")
    second = alerts.alert("Second", device="two")
    alerts.deliver_due()
    tap = callback("ack:" + first)
    tap["callback_query"]["message"]["message_id"] = 2
    alerts.handle(tap)
    assert set(alerts.pending) == {first, second}
    now[0] += 30
    alerts.deliver_due()
    tap["callback_query"]["message"]["message_id"] = 1
    alerts.handle(tap)
    assert set(alerts.pending) == {second}
    replacement = alerts.alert("New", device="one")
    alerts.handle(tap)
    assert set(alerts.pending) == {replacement, second}


@pytest.mark.parametrize(
    "broken",
    [
        {"id": None},
        {"data": None},
        {"from": None},
        {"message": None},
        {"from": {"is_bot": True, "id": 123}},
    ],
)
def test_malformed_callback_cannot_cancel_alert(scheduled, broken):
    alerts, _ = scheduled
    key = alerts.alert("First", device=CAM)
    bad = callback("ack:" + key)
    bad["callback_query"].update(broken)
    alerts.handle(bad)
    assert key in alerts.pending and not alerts.bot.responses


def test_poll_survives_malformed_items_and_callback_response_failure(scheduled):
    alerts, _ = scheduled
    first = alerts.alert("First", device="one")
    second = alerts.alert("Second", device="two")
    alerts.bot.http = SimpleNamespace(close=lambda: None)

    def updates(offset, timeout):
        alerts.stop.set()
        return [
            None,
            {"update_id": "bad"},
            {"update_id": 3, "message": None},
            {"update_id": 4, **callback("ack:" + first)},
            {"update_id": 5, **callback("ack:" + second)},
        ]

    def send(method, **args):
        if method == "answerCallbackQuery":
            raise BotError()

    alerts.bot.call = send
    alerts.bot.updates = updates
    try:
        alerts.poll()
        assert alerts.offset == 6 and not alerts.pending
    finally:
        alerts.close()


def test_slow_camera_send_does_not_delay_other_camera(scheduled):
    alerts, _ = scheduled
    blocked = threading.Event()
    release = threading.Event()
    second = threading.Event()
    original = alerts.bot.call

    def send(method, **args):
        if args["text"] == "First":
            blocked.set()
            release.wait(4)
        else:
            second.set()
        original(method, **args)

    alerts.bot.call = send
    alerts.bot.http = SimpleNamespace(close=lambda: None)
    alerts.sender = threading.Thread(target=alerts.send_pending, daemon=True)
    alerts.sender.start()
    try:
        alerts.alert("First", device="a")
        assert blocked.wait(2)
        alerts.alert("Second", device="b")
        assert second.wait(2)
    finally:
        release.set()
        alerts.close()
    assert sorted(m["text"] for m in alerts.bot.sent) == ["First", "Second"]
    assert all(m["chat_id"] == 123 for m in alerts.bot.sent)


def test_wide_recorded_fall_to_private_telegram(tmp_path, scheduled, monkeypatch):
    """Exercise the deployed pose model through a mock Telegram transport."""
    from pathlib import Path

    import cv2

    from live_worker import Feed, live_model

    recording = Path("samples/fall-02.mp4")
    if not recording.exists() or not Path("models/pose-wide.onnx").exists():
        pytest.skip("Requires local research clip and wide export")
    monkeypatch.setenv("POSE_SIZE", "wide")
    monkeypatch.setenv("POSE_THREADS", "1")
    model = live_model()
    assert (model.width, model.height) == (384, 224)
    alerts, _ = scheduled
    app = Pilot(cfg(tmp_path))
    app.telegram = alerts
    feed = Feed(None, CAM, "Private room", app.notify)
    app.feeds[CAM] = feed
    cap = cv2.VideoCapture(str(recording))
    try:
        assert cap.get(cv2.CAP_PROP_FPS) == 30
        for index in range(int(cap.get(cv2.CAP_PROP_FRAME_COUNT))):
            assert cap.grab()
            if index % 5 == 0:
                ok, frame = cap.retrieve()
                assert ok
                # The public research clip pairs depth and RGB side by side.
                feed.process(100 + index / 30, frame[:, frame.shape[1] // 2 :], model)
        alerts.deliver_due()
        assert [event["reason"] for event in app.events] == ["rapid_descent"]
        assert len(alerts.bot.sent) == 1
        message = alerts.bot.sent[0]
        assert message["chat_id"] == 123
        assert message["text"] == "Check the cameras now. Possible fall."
        assert not app.calls.summary()["enabled"]
    finally:
        cap.release()
        app.ring.client.close()
        app.calls.close()
