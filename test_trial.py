import time

import pytest
from fastapi.testclient import TestClient

from notification_trial import trial
from phone import Phone

BASE = "https://trial.invalid"
SUB = {
    "endpoint": "https://web.push.apple.com/testing",
    "keys": {"p256dh": "q" * 87, "auth": "q" * 22},
}
CODE = "01234567"


def test_private_trial(monkeypatch):
    calls = []
    monkeypatch.setattr(Phone, "send", lambda self, *args: calls.append(args))
    phases = []
    app = trial(BASE, CODE, delay=0, report=phases.append)
    with TestClient(app, base_url=BASE, headers={"origin": BASE}) as c:
        assert c.get("/").status_code == 200
        for path in ["/trial.js", "/icon.svg", "/sw.js", "/manifest.webmanifest"]:
            assert c.get(path).status_code == 200
        for path in [
            "/ring/link",
            "/api/devices",
            "/api/status",
            "/private/owner-key",
            "/pilot.js",
            "/docs",
        ]:
            assert c.get(path).status_code == 404
        assert c.get("/test/status").status_code == 401
        assert (
            c.post(
                "/pair",
                json={"code": CODE},
                headers={"origin": "https://other.invalid"},
            ).status_code
            == 403
        )
        assert c.post("/pair", json={"code": "wrong"}).status_code == 403
        assert c.post("/pair", json={"code": CODE}).status_code == 200
        assert c.post("/pair", json={"code": CODE}).status_code == 410
        assert c.post("/test/send", json={}).status_code == 409
        assert (
            c.post(
                "/test/subscribe",
                json={**SUB, "endpoint": "https://fcm.googleapis.com/test"},
            ).status_code
            == 400
        )
        assert c.post("/test/subscribe", json=SUB).status_code == 200
        assert (
            c.post(
                "/test/subscribe", json={**SUB, "endpoint": SUB["endpoint"] + "x"}
            ).status_code
            == 409
        )
        assert c.post("/test/send", json={}).status_code == 200
        for _ in range(100):
            if calls:
                break
            time.sleep(0.01)
        assert len(calls) == 1 and calls[0][:2] == (SUB, True)
        assert c.post("/test/send", json={}).status_code == 429
        c.cookies.clear()
        assert c.post("/phone/receipt", json={"id": "bad"}).status_code == 403
        assert c.post("/phone/receipt", json={"id": calls[0][2]}).status_code == 204
        assert c.post("/phone/receipt", json={"id": calls[0][2]}).status_code == 403
        assert phases[-1] == "posted" and app.state.end <= time.monotonic() + 60
        app.state.end = 0
        assert c.get("/").status_code == 410


def test_attempt_limit():
    with TestClient(trial(BASE, CODE), base_url=BASE, headers={"origin": BASE}) as c:
        for _ in range(10):
            assert c.post("/pair", json={"code": "x"}).status_code == 403
        assert c.post("/pair", json={"code": CODE}).status_code == 410
    with pytest.raises(ValueError):
        trial("http://bad", CODE)
