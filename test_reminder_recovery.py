"""Offline Telegram restart tests using disposable encrypted state."""

import json
import threading

import pytest
from cryptography.fernet import Fernet

import telegram_alerts
from ring_link import Store
from telegram_alerts import Alerts
from test_telegram import MockBot, callback


class QuietBot(MockBot):
    def call(self, method, **args):
        super().call(method, **args)
        if method == "sendMessage":
            return {"message_id": len(self.sent) + 10}


@pytest.fixture
def restart(tmp_path, monkeypatch):
    class Clock:
        wall = 1_800_000_000
        mono = 4000

        def time(self):
            return self.wall

        def monotonic(self):
            return self.mono

        def advance(self, seconds):
            self.wall += seconds
            self.mono += seconds

    clock = Clock()
    monkeypatch.setattr(telegram_alerts, "time", clock)
    path, key = tmp_path / "state", Fernet.generate_key()
    store = Store(path, key)
    store.data["owner"] = {"id": "account-A"}
    store.save()

    def boot(recipient=123):
        clock.mono = 2
        return Alerts(QuietBot(), recipient, store=Store(path, key))

    return clock, boot


def test_encrypted_restart_preserves_ack_without_sending_again(restart):
    clock, boot = restart
    alerts, calls = boot(), []
    key = alerts.alert("Initial", device="cam", on_new=lambda: calls.append(1))
    alerts.deliver_due()
    clock.advance(10)
    assert alerts.alert("Updated message", device="cam") == key
    assert b"Updated message" not in alerts.store.path.read_bytes()
    saved = json.dumps(alerts.store.data["telegram_reminders"])
    assert "account-A" not in saved and "callback_query" not in saved
    restored = boot()
    assert list(restored.pending) == [key]
    clock.advance(19)
    restored.deliver_due()
    assert not restored.bot.sent
    clock.advance(1)
    restored.deliver_due()
    assert not restored.bot.sent
    assert (
        restored.alert("Another", device="cam", on_new=lambda: calls.append(1)) == key
    )
    assert calls == [1]
    again = boot()
    tap = callback("ack:" + key)
    tap["callback_query"]["message"]["message_id"] = 999
    again.handle(tap)
    assert key in again.pending
    tap["callback_query"]["message"]["message_id"] = 11
    again.handle(tap)
    assert not boot().pending
    assert "telegram_reminders" not in again.store.data


@pytest.mark.parametrize("elapsed", [-1, 300, 301])
def test_stale_or_future_reminders_purged_at_boot(restart, elapsed):
    clock, boot = restart
    boot().alert("Live", device="cam")
    clock.advance(elapsed)
    restored = boot()
    assert not restored.pending and "telegram_reminders" not in restored.store.data
    restored.deliver_due()
    assert not restored.bot.sent


def test_restarting_never_extends_lifetime_or_copies_tests(restart):
    clock, boot = restart
    alerts = boot()
    alerts.alert("Test", test=True, device="cam")
    key = alerts.alert("Live", device="cam")
    alerts.alert("Unbound")
    for i in range(3):
        clock.advance(99)
        alerts = boot()
        assert list(alerts.pending) == [key]
        alerts.deliver_due()
        assert [m["text"] for m in alerts.bot.sent] == (["Live"] if i == 0 else [])
    clock.advance(3)
    alerts.deliver_due()
    assert not alerts.pending and not boot().pending


@pytest.mark.parametrize("change", ["telegram", "ring", "unlink"])
def test_different_or_missing_owner_never_inherits_messages(restart, change):
    _, boot = restart
    alerts = boot()
    alerts.alert("Live", device="cam")
    if change == "ring":
        alerts.store.data["owner"]["id"] = "account-B"
    elif change == "unlink":
        alerts.store.data.pop("owner")
    alerts.store.save()
    other = boot(456 if change == "telegram" else 123)
    other.deliver_due()
    assert not other.pending and not other.bot.sent
    assert "telegram_reminders" not in other.store.data
    assert not boot().pending


def test_changed_account_drops_already_restored_reminders(restart):
    _, boot = restart
    boot().alert("Live", device="cam")
    restored = boot()
    restored.store.data.pop("owner")
    restored.deliver_due()
    assert not restored.pending and not restored.bot.sent


def test_failed_write_keeps_delivery_and_retries_only_the_state(restart, monkeypatch):
    _, boot = restart
    alerts = boot()
    calls = []
    save = alerts.store.save

    def fail():
        raise OSError("unavailable")

    monkeypatch.setattr(alerts.store, "save", fail)
    key = alerts.alert("Live", device="cam", on_new=lambda: calls.append(1))
    alerts.deliver_due()
    assert alerts.unsaved and len(alerts.bot.sent) == 1
    monkeypatch.setattr(alerts.store, "save", save)
    alerts.deliver_due()
    assert not alerts.unsaved and key in boot().pending
    assert len(alerts.bot.sent) == 1 and calls == [1]
    tap = callback("ack:" + key)
    tap["callback_query"]["message"]["message_id"] = 11
    monkeypatch.setattr(alerts.store, "save", fail)
    alerts.handle(tap)
    assert alerts.unsaved and not alerts.pending
    monkeypatch.setattr(alerts.store, "save", save)
    alerts.deliver_due()
    assert not boot().pending


def test_disk_write_does_not_hold_alert_lock(restart, monkeypatch):
    _, boot = restart
    alerts = boot()
    entered, release = threading.Event(), threading.Event()

    def wait():
        entered.set()
        release.wait(3)

    monkeypatch.setattr(alerts.store, "save", wait)
    worker = threading.Thread(
        target=alerts.alert, args=("Live",), kwargs={"device": "cam"}
    )
    worker.start()
    try:
        assert entered.wait(2)
        assert alerts.wake.is_set()
        assert alerts.lock.acquire(timeout=1)
        alerts.lock.release()
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive()


def test_expired_camera_does_not_drop_a_newer_independent_alert(restart):
    clock, boot = restart
    alerts = boot()
    alerts.alert("First", device="A")
    clock.advance(180)
    key = alerts.alert("Second", device="B")
    clock.advance(120)
    restored = boot()
    assert list(restored.pending) == [key]
    assert list(restored.store.data["telegram_reminders"]["items"]) == ["B"]
    restored.deliver_due()
    assert [m["text"] for m in restored.bot.sent] == ["Second"]
