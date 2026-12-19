"""All messages stay in a fake transport. Exercise posture noise and escalation."""

import pytest

import pilot
import telegram_alerts
from detector import observe, polygons
from pilot import Pilot
from telegram_alerts import Alerts, BotError
from test_detector import bed, down, events, pose
from test_pilot import CAM, cfg
from test_telegram import MockBot, callback


@pytest.fixture
def setup(tmp_path, monkeypatch):
    class Clock:
        t = 1000

        def time(self):
            return 1_800_000_000 + self.t

        def monotonic(self):
            return self.t

    clock = Clock()
    monkeypatch.setattr(pilot, "time", clock)
    monkeypatch.setattr(telegram_alerts, "time", clock)
    app = Pilot(cfg(tmp_path))
    app.store.data["owner"] = {"id": "private-user"}
    app.feeds = {CAM: object(), "other": object()}
    app.telegram = Alerts(MockBot(), 123, store=app.store)
    calls = []
    app.calls.trigger = lambda: calls.append(1)
    yield app, clock, app.telegram, calls
    app.ring.client.close()


def low(app, device=CAM):
    app.notify(device, "Private camera", "persistent_low_pose")


def test_five_minutes_repeated_flags_and_five_reminders_become_one(setup):
    app, clock, alerts, calls = setup
    # Replay intervals from the repeated low-posture incident, plus a reconnect.
    for t in range(360):
        if t in {0, 14, 33, 70, 152, 162, 285, 335}:
            low(app)
        alerts.deliver_due()
        clock.t += 1
    assert len(app.events) == 8 and len(alerts.bot.sent) == 1 and not calls
    clock.t = 1635
    low(app)
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 2


def test_tap_does_not_let_the_next_reconnect_bypass_grouping(setup):
    app, clock, alerts, calls = setup
    low(app)
    alerts.deliver_due()
    key = next(iter(alerts.pending))
    alerts.handle(callback("ack:" + key))
    assert not alerts.pending
    clock.t += 55
    low(app)
    low(app, "other")
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 2 and not calls
    assert [v["device"] for v in alerts.pending.values()] == ["other"]


@pytest.mark.parametrize("reason", ["rapid_descent", "lost_after_descent"])
def test_urgent_elevates_posture_immediately_and_old_tap_cannot_clear(setup, reason):
    app, clock, alerts, calls = setup
    low(app)
    alerts.deliver_due()
    key = next(iter(alerts.pending))
    clock.t += 3
    app.notify(CAM, "room", reason)
    alerts.deliver_due()
    assert calls == [1]
    assert len(alerts.bot.sent) == 2
    alerts.handle(callback("ack:" + key))
    assert key not in alerts.pending and len(alerts.pending) == 1
    clock.t += 30
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 2
    assert alerts.bot.sent[1]["text"] == pilot.DEFAULT_RULES[reason]["message"]


def test_low_cannot_downgrade_pending_drop(setup):
    app, clock, alerts, calls = setup
    app.notify(CAM, "room", "rapid_descent")
    alerts.deliver_due()
    clock.t += 30
    low(app)
    alerts.deliver_due()
    assert [m["text"] for m in alerts.bot.sent] == [
        pilot.DEFAULT_RULES["rapid_descent"]["message"]
    ]
    assert calls == [1]


def test_single_posture_retries_failures_and_stays_single_after_restart(setup):
    app, clock, alerts, _calls = setup

    class FailOnce(MockBot):
        failed = False

        def call(self, method, **args):
            if not self.failed:
                self.failed = True
                raise BotError(transient=True)
            return super().call(method, **args)

    alerts.bot = FailOnce()
    low(app)
    alerts.deliver_due()
    assert not alerts.bot.sent
    clock.t += 3
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 1
    rebooted = Alerts(MockBot(), 123, store=app.store)
    clock.t += 60
    rebooted.deliver_due()
    assert not rebooted.bot.sent and len(rebooted.pending) == 1
    rebooted.alert("drop", device=CAM)
    rebooted.deliver_due()
    assert [m["text"] for m in rebooted.bot.sent] == ["drop"]


def test_forward_fold_is_not_stationary_lying_and_floor_is_still_eligible():
    bent = pose(sy=176, hy=114, flat=True)
    o = observe(1, bent, [400, 240], polygons({}))
    assert o.flat and not o.resting_flat
    assert not events([[bent]] * 120, {})
    assert events([[down]] * 60, {})[0]["reason"] == "persistent_low_pose"


def test_chair_bed_and_gap_are_separate():
    room = {
        "support": [
            [[0.05, 0.44], [0.3, 0.44], [0.3, 0.62], [0.05, 0.62]],
            [[0.39, 0.44], [0.88, 0.44], [0.88, 0.62], [0.39, 0.62]],
        ]
    }
    chair = pose(x=260, sy=130, hy=133, flat=True)
    gap = pose(x=158, sy=130, hy=134, flat=True)
    assert not events([[bed, chair]] * 100, room)
    assert events([[gap]] * 60, room)[0]["reason"] == "persistent_low_pose"


def test_bedside_observation_then_owner_only_with_urgent_independent(setup):
    app, clock, alerts, calls = setup
    app.notify(CAM, "room", "bedside_stumble")
    assert not alerts.pending and not calls and len(app.events) == 1
    app.store.data["rules"] = {
        "bedside_stumble": {"push": True, "message": "check now"}
    }
    low(app)
    alerts.deliver_due()
    clock.t += 45
    app.notify(CAM, "room", "bedside_stumble")
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 2 and not calls
    assert alerts.bot.sent[-1]["text"] == "check now"
    clock.t += 1
    app.notify(CAM, "room", "rapid_descent")
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 3 and calls == [1]


def test_no_timer_spam_but_a_fresh_detection_can_alert_again(setup):
    app, clock, alerts, calls = setup
    app.notify(CAM, "room", "rapid_descent")
    key = next(iter(alerts.pending))
    for _ in range(120):
        alerts.deliver_due()
        clock.t += 1
    assert len(alerts.bot.sent) == 1
    app.notify(CAM, "room", "rapid_descent")
    alerts.deliver_due()
    assert len(alerts.bot.sent) == 2 and calls == [1]
    alerts.handle(callback("ack:" + key))
    assert key not in alerts.pending and len(alerts.pending) == 1
