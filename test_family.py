"""No live calls. Exercise parallel alerts with an isolated Twilio transport."""

import json
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs
from xml.etree import ElementTree

import httpx
import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from family_calls import FamilyCalls, load_contacts, number, store_contacts
from pilot import Pilot, create_app
from telegram_alerts import Alerts
from test_pilot import CAM, HOST, cfg, login
from test_telegram import MockBot, callback

FIRST = "+201001234567"
SECOND = "+14165550123"
USER = "+14165550124"
SID = "AC" + "f" * 32
TOKEN = "t" * 32


@pytest.fixture
def route(tmp_path):
    settings = cfg(tmp_path)
    (tmp_path / "state-key").write_bytes(settings["STATE_KEY"])
    store_contacts(FIRST, SECOND, tmp_path)
    settings.update(
        FAMILY_CONTACTS=(tmp_path / "family-contact-list").read_text(),
        VOICE_ACCOUNT_SID=SID,
        VOICE_AUTH_TOKEN=TOKEN,
        VOICE_FROM=USER,
        VOICE_ENABLED="1",
    )
    alerts = Alerts(MockBot(), 123)
    r = SimpleNamespace(
        settings=settings, alerts=alerts, sent=[], before_response=lambda form: None
    )

    def requests(req):
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        r.sent.append(form)
        assert req.url.host == "api.twilio.com" and req.url.path.endswith("/Calls.json")
        r.before_response(form)
        return httpx.Response(
            201, json={"sid": "CA" + ("1" if form["To"] == FIRST else "2") * 32}
        )

    r.calls = FamilyCalls(settings, alerts, httpx.MockTransport(requests))
    yield r
    r.calls.close()


def signature(api, **extra):
    fields = {
        "CallSid": api["sid"],
        "To": FIRST,
        "AccountSid": SID,
        **extra,
    }
    return fields, RequestValidator(TOKEN).compute_signature(
        f"{HOST}/voice/{api['key']}/status", fields
    )


def start(r):
    event = r.alerts.alert("Check cameras", device=CAM, on_new=r.calls.trigger)
    r.calls.close()
    assert len(r.sent) == 2
    return event, r.calls.routes["Contact 1"]


def test_country_and_encryption(route, tmp_path):
    assert number("+1 (416) 555-0123", "CA") == SECOND
    for wrong, country in [
        ("+12025550123", "CA"),
        (FIRST, "CA"),
        (SECOND, "EG"),
        ("+20", "EG"),
        ("+1", "CA"),
    ]:
        with pytest.raises(ValueError):
            number(wrong, country)
    assert load_contacts(route.settings) == {"Contact 1": FIRST, "Contact 2": SECOND}
    assert FIRST not in route.settings["FAMILY_CONTACTS"]
    assert (tmp_path / "family-contact-list").stat().st_mode & 0o077 == 0
    assert not FamilyCalls(
        {**route.settings, "VOICE_ENABLED": "0"}, route.alerts
    ).gateway


def test_both_calls_and_telegram_overlap(route, tmp_path):
    # All three requests must be in flight together even during a blocked bot poll.
    barrier = threading.Barrier(3, timeout=3)
    polling = threading.Event()
    delivered = threading.Event()
    poll_release = threading.Event()

    class BusyBot(MockBot):
        http = SimpleNamespace(close=lambda: None)

        def updates(self, offset, timeout):
            polling.set()
            poll_release.wait(5)
            return []

        def call(self, method, **args):
            if method == "sendMessage":
                barrier.wait()
                delivered.set()
            super().call(method, **args)

    route.before_response = lambda form: barrier.wait()
    pilot = Pilot(cfg(tmp_path))
    pilot.feeds[CAM] = object()
    pilot.telegram = route.alerts
    pilot.calls = route.calls
    route.alerts.bot = BusyBot()
    route.alerts.start()
    try:
        assert polling.wait(2)
        pilot.notify(CAM, "Private room", "rapid_descent")
        assert delivered.wait(4)
        # Another flag while the same incident is open must not redial.
        pilot.last_alert.clear()
        pilot.notify(CAM, "Private room", "rapid_descent")
    finally:
        route.alerts.stop.set()
        poll_release.set()
        route.alerts.close()
        route.calls.close()
        pilot.ring.client.close()
    assert len(route.alerts.bot.sent) == 1
    assert route.alerts.bot.sent[0]["text"].startswith("Check the cameras now")
    assert sorted(item["To"] for item in route.sent) == sorted([FIRST, SECOND])
    assert len({item["StatusCallback"] for item in route.sent}) == 2
    for item in route.sent:
        xml = ElementTree.fromstring(item["Twiml"])
        assert [child.tag for child in xml] == ["Say", "Hangup"]
        assert xml[0].text == "Possible fall detected. Check the cameras now."
        assert item["StatusCallback"].endswith("/status")


@pytest.mark.parametrize("failed", [FIRST, SECOND], ids=["first", "second"])
def test_slow_failure_and_telegram_ack_do_not_block_other_call(route, failed):
    unblock = threading.Event()
    other = threading.Event()

    def respond(form):
        if form["To"] == failed:
            assert unblock.wait(3)
            raise httpx.ReadTimeout("simulated")
        other.set()

    route.before_response = respond
    event = route.alerts.alert("Check cameras", device=CAM, on_new=route.calls.trigger)
    try:
        route.alerts.handle(callback("ack:" + event))
        assert other.wait(2)
    finally:
        unblock.set()
        route.calls.close()
    assert not route.alerts.pending
    assert len(route.sent) == 2
    assert sorted(r["status"] for r in route.calls.routes.values()) == [
        "submission unconfirmed",
        "submitted",
    ]


@pytest.mark.parametrize(
    "status", ["no-answer", "busy", "completed", "failed", "canceled"]
)
def test_status_never_cancels_redials_or_acknowledges(route, status):
    event, target = start(route)
    fields, sig = signature(target, CallStatus=status)
    for _ in range(2):
        route.calls.callback(target["key"], fields, sig)
    assert target["status"] == status
    assert route.calls.routes["Contact 2"]["status"] == "submitted"
    assert len(route.sent) == 2 and event in route.alerts.pending


def test_no_dial_for_tests_or_review_only(route, tmp_path):
    pilot = Pilot(cfg(tmp_path))
    pilot.feeds[CAM] = object()
    pilot.telegram = route.alerts
    pilot.calls = route.calls
    pilot.store.data["rules"] = {"rapid_descent": {"push": False}}
    pilot.notify(CAM, "Private room", "rapid_descent")
    route.alerts.alert("test", test=True, on_new=route.calls.trigger)
    route.alerts.deliver_due()
    route.calls.close()
    assert not route.sent
    assert route.alerts.bot.sent[0]["text"].startswith("TEST")
    pilot.ring.client.close()


def test_voice_routes_and_redaction(route, tmp_path):
    app = create_app(
        {
            **cfg(tmp_path),
            "STATE_KEY": route.settings["STATE_KEY"],
            "FAMILY_CONTACTS": route.settings["FAMILY_CONTACTS"],
        }
    )
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as c:
        assert c.post("/voice/a/answer", data={"Digits": "1"}).status_code == 404
        login(c)
        payload = c.get("/api/status").json()
        assert payload["family"] == {
            "enabled": False,
            "contacts": ["Contact 1", "Contact 2"],
            "status": "Calls off",
        }
        assert all(
            value not in json.dumps(payload) for value in (FIRST, SECOND, TOKEN, SID)
        )
        app.state.pilot.calls = route.calls
        event, t = start(route)
        key = t["key"]
        url = f"/voice/{key}/status"
        fields, sig = signature(t, CallStatus="completed")
        assert c.post(url, data=fields).status_code == 403
        for arg in ({"To": SECOND}, {"CallSid": "CA" + "3" * 32}):
            wrong, proof = signature(t, CallStatus="completed", **arg)
            c.post(url, data=wrong, headers={"X-Twilio-Signature": proof})
            assert t["status"] == "submitted"
        response = c.post(url, data=fields, headers={"X-Twilio-Signature": sig})
        assert response.status_code == 204 and t["status"] == "completed"
        assert event in route.alerts.pending
        public = c.get("/api/status").text
        assert "Contact 1 completed" in public and "Contact 2 submitted" in public
        assert all(value not in public for value in (FIRST, SECOND, TOKEN, SID, key))


@pytest.mark.parametrize(
    ("account_type", "egypt", "caller", "ready"),
    [
        ("Full", True, USER, True),
        ("Trial", True, USER, False),
        ("Full", False, USER, False),
        ("Full", True, "", False),
    ],
    ids=["ready", "trial", "egypt-off", "no-caller"],
)
def test_read_only_voice_check(account_type, egypt, caller, ready, capsys):
    from twilio.http.http_client import TwilioHttpClient
    from twilio.http.response import Response
    from twilio.rest import Client

    from deploy.check_voice import report

    visited = []

    class FakeHttp(TwilioHttpClient):
        def request(self, method, url, **kwargs):
            assert method.upper() == "GET"
            visited.append(url)
            if url.endswith(SID + ".json"):
                data = {"sid": SID, "type": account_type, "status": "active"}
            elif url.endswith("/IncomingPhoneNumbers.json"):
                data = {"incoming_phone_numbers": [{"capabilities": {"voice": True}}]}
            elif url.endswith(("/EG", "/US")):
                data = {
                    "low_risk_numbers_enabled": egypt or url.endswith("/US"),
                    "name": "United States/Canada" if url.endswith("/US") else "Egypt",
                    "country_codes": ["1"] if url.endswith("/US") else ["20"],
                }
            else:
                raise AssertionError("Unexpected API request")
            return Response(200, json.dumps(data))

    assert report(Client(SID, TOKEN, http_client=FakeHttp()), SID, caller) is ready
    assert any(url.endswith("/EG") for url in visited)
    assert any(url.endswith("/US") for url in visited)
    output = capsys.readouterr().out
    assert not any(secret in output for secret in (SID, TOKEN, USER, FIRST, SECOND))
