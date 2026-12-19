"""Private, single-process Ring pilot. Run behind the TLS reverse proxy."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from bedside import binding
from detector import polygons
from family_calls import FamilyCalls
from live_worker import ROTATION_SECONDS, Feed
from phone import Phone, validate
from ring_link import LinkError, Ring, Store
from telegram_alerts import Alerts, Bot

ROOT = Path(__file__).resolve().parent
MAX_CAMERAS = 4


DEFAULT_RULES = {
    "bedside_stumble": {
        "push": False,
        "message": "Check the cameras now. Possible stumble beside the bed.",
    },
    "rapid_descent": {
        "push": True,
        "message": "Check the cameras now. Possible fall.",
    },
    "persistent_low_pose": {
        "push": True,
        "message": "Check the cameras now. Prolonged low posture. A fall is unconfirmed.",
    },
    "lost_after_descent": {
        "push": True,
        "message": "Check the cameras now. Lost sight after a sudden drop.",
    },
}


def clean_rules(payload):
    if set(payload) != set(DEFAULT_RULES):
        raise ValueError("Unknown event categories")
    result = {}
    for reason, rule in payload.items():
        if not isinstance(rule, dict) or type(rule.get("push")) is not bool:
            raise ValueError("Missing notification choice")
        message = rule.get("message")
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 140:
            raise ValueError("Invalid alert text")
        result[reason] = {"push": rule["push"], "message": message.strip()}
    return result


def validate_room(room):
    if not isinstance(room, dict) or not (room.get("floor") or room.get("support")):
        raise ValueError("Include a floor or furniture area")
    for areas in room.values():
        if not isinstance(areas, list) or len(areas) > 24:
            raise ValueError("Invalid area list")
        for area in areas:
            if not isinstance(area, list) or not 3 <= len(area) <= 96:
                raise ValueError("Invalid outline")
            for pair in area:
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(type(n) in (float, int) and 0 <= n <= 1 for n in pair)
                ):
                    raise ValueError("Invalid point")
    polygons(room)
    return room


class Pilot:
    def __init__(self, settings, transport=None, feed_class=Feed):
        self.origin = settings["PUBLIC_ORIGIN"].rstrip("/")
        if not self.origin.startswith("https://"):
            raise ValueError("Use HTTPS")
        self.admin = settings["OWNER_KEY"]
        if len(self.admin) < 32:
            raise ValueError("Use a high entropy owner secret")
        self.store = Store(settings["STATE_PATH"], settings["STATE_KEY"])
        self.ring = (
            Ring(self.store, settings, transport)
            if settings.get("RING_CLIENT_ID")
            else None
        )
        self.phone = Phone(self.store, self.origin)
        self.telegram = None
        token, owner = settings.get("TELEGRAM_TOKEN"), settings.get("TELEGRAM_OWNER")
        if bool(token) != bool(owner):
            raise ValueError("Incomplete Telegram configuration")
        if token:
            self.telegram = Alerts(Bot(token), owner, store=self.store)
        self.calls = FamilyCalls(settings, self.telegram)
        self.feeds = {}
        self.stream_locks = {}
        self.generation = 0
        self.recheck = threading.Event()
        self.closing = threading.Event()
        self.recovery = ""
        self.save_pending = False
        self.removals = set()
        self.feed_class = feed_class
        self.lock = threading.RLock()
        self.delivery = "None yet"
        self.last_alert = {}
        self.last_posture = {}
        self.events = deque(maxlen=30)
        self.sessions = {}
        self.last_test = 0
        self.test_receipt = None
        self.bedside = None

    def notify(self, device, name, reason):
        with self.lock:
            if device not in self.feeds:
                return
            now = time.time()
            self.events.appendleft({"at": int(now), "name": name, "reason": reason})
            with self.store.lock:
                rule = self.store.data.get("rules", {}).get(
                    reason, DEFAULT_RULES[reason]
                )
            identifier = (device, reason)
            if not rule["push"]:
                return
            clock = time.monotonic()
            posture = reason == "persistent_low_pose"
            bedside = reason == "bedside_stumble"
            if posture:
                # Group repeated posture flags across camera reconnects and taps.
                # The event log still contains every observation. Faster fall
                # paths and other cameras never consult this quiet period.
                last = self.last_posture.get(device)
                self.last_posture[device] = clock
                if last is not None and clock - last < 300:
                    return
            cooling = clock - self.last_alert.get(identifier, -60) < 60
            if not cooling:
                self.last_alert[identifier] = clock
            if self.telegram:
                # Telegram coalesces unacknowledged incidents. A fresh flag
                # after acknowledgment must still reach the owner.
                self.telegram.alert(
                    rule["message"],
                    # A posture reminder must not swallow a new bedside event.
                    # Keep urgent call eligibility independent of this advisory.
                    device="bedside:" + device if bedside else device,
                    single=posture or bedside,
                    on_new=None
                    if cooling or posture or bedside
                    else self.calls.trigger,
                )
                with self.store.lock:
                    if not self.store.data.get("phone"):
                        return
            if cooling:
                return
            threading.Thread(
                target=self.deliver, kwargs={"message": rule["message"]}, daemon=True
            ).start()

    def deliver(self, test=False, message=None):
        with self.store.lock:
            sub = self.store.data.get("phone")
        if not sub:
            self.delivery = "No phone paired"
            return False
        try:
            receipt = secrets.token_urlsafe(32) if test else None
            if test:
                self.test_receipt = receipt
            self.phone.send(sub, test, receipt, message)
            if not test or self.test_receipt == receipt:
                self.delivery = "Accepted by push service. Check your phone."
            return True
        except Exception:  # noqa: BLE001 -- prevent leaking subscription URLs
            self.delivery = "Push failed. Reconnect phone and retry."
            return False

    def stop(self, clear=True):
        with self.lock:
            self.generation += 1
            self.removals.clear()
            self.recovery = ""
            for feed in self.feeds.values():
                feed.stop.set()
            self.feeds.clear()
            if clear:
                self.last_posture.clear()
                with self.store.lock:
                    self.store.data.pop("selected", None)
                    if not self._persist_stop():
                        self.recheck.set()
                        raise OSError("Camera stop not yet persisted")

    def _persist_stop(self):
        """On disk failure keep cameras stopped and retry the state write."""
        try:
            self.store.save()
        except OSError:
            self.save_pending = True
            return False
        self.save_pending = False
        return True

    def _launch(self, ids, devices):
        # Caller owns the pilot lock. Retain healthy readers during recovery.
        epoch = time.monotonic()
        for slot, device in enumerate(ids, 1):
            if device not in devices or device in self.feeds:
                continue
            self._open_feed(
                device, devices[device], epoch + slot * ROTATION_SECONDS / len(ids)
            )

    def _open_feed(self, device, name, deadline):
        def notify_current(source, label, reason):
            with self.lock:
                if self.feeds.get(device) is feed and source == device:
                    self.notify(source, label, reason)

        feed = self.feed_class(
            self.ring,
            device,
            name,
            notify_current,
            room=self.store.data.get("rooms", {}).get(device),
            first_close=deadline,
            stream_lock=self.stream_locks.setdefault(device, threading.Lock()),
        )
        if self.bedside and self.bedside.get("binding") == binding(device, feed.room):
            try:
                feed.monitor_bedside(self.bedside)
            except (ValueError, TypeError, KeyError):
                self.bedside = None
        self.feeds[device] = feed
        feed.start()

    def restore(self):
        """Recheck a saved selection without blocking a stop on Ring I/O."""
        with self.lock, self.store.lock:
            if self.save_pending and not self._persist_stop():
                return False
            ids = list(self.store.data.get("selected", []))
            version = self.generation
            if not ids or not self.ring or self.closing.is_set():
                return True
            if (
                len(ids) > MAX_CAMERAS
                or not all(isinstance(i, str) and i for i in ids)
                or len(set(ids)) != len(ids)
            ):
                self.recovery = "Invalid saved selection. Select cameras again."
                return True
            if not self.removals and all(i in self.feeds for i in ids):
                return True
        try:
            devices = self.ring.devices()
        except (httpx.HTTPError, LinkError, ValueError, TypeError, KeyError, OSError):
            with self.lock:
                if version == self.generation:
                    self.recovery = "Ring access check failed. Retrying automatically."
            return False
        with self.lock, self.store.lock:
            if version != self.generation or self.closing.is_set():
                return True
            # Only discard an explicitly removed camera after Ring no longer
            # lists it. One scope can be revoked while others remain active.
            removed = self.removals.difference(devices)
            if removed:
                ids = [i for i in ids if i not in removed]
                for device in removed:
                    self.store.data.get("rooms", {}).pop(device, None)
                self.store.data["selected"] = ids
                if not self._persist_stop():
                    return False
            self.removals.clear()
            self._launch(ids, devices)
            missing = sum(i not in self.feeds for i in ids)
            self.recovery = (
                f"{missing} selected camera(s) unavailable. Retrying."
                if missing
                else "Ring removed camera access. Review the remaining selection."
                if removed
                else ""
            )
            return not missing

    def recover_loop(self):
        delay = 1
        while not self.closing.is_set():
            self.recheck.wait()
            self.recheck.clear()
            if self.closing.is_set():
                break
            while not self.restore():
                if self.recheck.wait(delay):
                    break
                delay = min(60, delay * 2)
            else:
                delay = 1

    def webhook(self, raw, signature):
        with self.lock, self.store.lock:
            action = self.ring.webhook(raw, signature)
            if action is True:
                self.stop(clear=False)
                if not self._persist_stop():
                    self.recheck.set()
                    raise OSError("Account removal not yet persisted")
            elif action:
                # This also invalidates an in-flight selection of a camera
                # which was not active when the webhook arrived.
                self.generation += 1
                self.recheck.set()
                if action not in self.store.data.get("selected", []):
                    return
                removed = self.feeds.pop(action, None)
                if removed is not None:
                    removed.stop.set()
                self.removals.add(action)
                self.recovery = "Checking camera permissions with Ring."

    def start(self, ids):
        with self.lock:
            if (
                not isinstance(ids, list)
                or not 1 <= len(ids) <= MAX_CAMERAS
                or not all(isinstance(i, str) and i for i in ids)
                or len(set(ids)) != len(ids)
            ):
                raise ValueError(f"Select between 1 and {MAX_CAMERAS} distinct cameras")
            version = self.generation
        devices = self.ring.devices()
        with self.lock, self.store.lock:
            if version != self.generation or self.closing.is_set():
                raise ValueError("Selection changed during discovery")
            if not all(i in devices for i in ids):
                raise ValueError("Unknown camera")
            old = self.store.data.get("selected")
            self.store.data["selected"] = list(ids)
            try:
                self.store.save()
            except OSError:
                self.store.data["selected"] = old or []
                raise
            self.stop(clear=False)
            self._launch(ids, devices)


def create_app(config=None, transport=None, feed_class=Feed):
    p = Pilot(os.environ if config is None else config, transport, feed_class)
    if config is None:
        try:
            calibrated = json.loads(Path("/etc/fall-review-bedside.json").read_text())
            if isinstance(calibrated, dict):
                p.bedside = calibrated
        except (ValueError, OSError):
            pass

    @asynccontextmanager
    async def lifespan(app):
        if p.telegram:
            p.telegram.start()
        recovery = threading.Thread(target=p.recover_loop, daemon=True)
        recovery.start()
        if not await run_in_threadpool(p.restore):
            p.recheck.set()
        yield
        p.closing.set()
        p.recheck.set()
        p.stop(clear=False)
        await run_in_threadpool(recovery.join, 10)
        await run_in_threadpool(p.calls.close)
        if p.telegram:
            await run_in_threadpool(p.telegram.close)
        if p.ring:
            p.ring.client.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.pilot = p

    # Only the local editor's own inline script can run. It cannot send requests.
    editor = (ROOT / "calibrate.html").read_text()
    script = editor.split("<script>", 1)[1].split("</script>", 1)[0]
    map_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()

    @app.get("/calibrate.html")
    def calibrate():
        return Response(editor, media_type="text/html")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if p.ring is None and path in (
            "/ring/token",
            "/ring/webhook",
            "/api/claim",
            "/api/devices",
            "/api/room",
            "/api/start",
        ):
            return Response(status_code=503)
        if path.startswith("/api/"):
            if request.method != "GET" and request.headers.get("origin") != p.origin:
                return Response(status_code=403)
            if (
                path != "/api/login"
                and p.sessions.get(request.cookies.get("__Host-session"), 0)
                <= time.time()
            ):
                return Response(status_code=401)
        if int(request.headers.get("content-length", "0")) > 32768:
            return Response(status_code=413)
        res = await call_next(request)
        csp = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; style-src 'unsafe-inline'; form-action 'self'"
        if path == "/calibrate.html":
            csp = (
                "default-src 'none'; img-src blob:; style-src 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
                f"script-src 'sha256-{map_hash}'"
            )
        res.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": csp,
            }
        )
        return res

    @app.exception_handler(LinkError)
    async def denied(request, exc):
        return Response("Ring link rejected. Start a new authorization.", 403)

    @app.exception_handler(OSError)
    async def storage_error(request, exc):
        return Response("Local storage unavailable. Check camera status.", 503)

    @app.exception_handler(httpx.HTTPError)
    async def unavailable(request, exc):
        return Response(
            "Ring request failed. Verify the account and server access.", 502
        )

    @app.exception_handler(ValueError)
    @app.exception_handler(KeyError)
    @app.exception_handler(TypeError)
    async def invalid(request, exc):
        return Response("Invalid request or provider response.", 400)

    @app.get("/")
    @app.get("/ring/link")
    def home():
        return FileResponse(ROOT / "pilot.html")

    @app.get("/{asset}")
    def asset(asset: str):
        if asset not in ("pilot.js", "sw.js", "manifest.webmanifest", "icon.svg"):
            raise HTTPException(404)
        return FileResponse(ROOT / asset)

    @app.get("/health/ready")
    def ready():
        return {"service": "ready"}

    @app.post("/ring/token")
    async def exchange(r: Request):
        raw = await r.body()
        form = parse_qs(raw.decode(), max_num_fields=12)
        await run_in_threadpool(p.ring.exchange, form["client_id"][0], form["code"][0])
        return Response(status_code=200)

    @app.post("/ring/webhook")
    async def webhook(r: Request):
        await run_in_threadpool(
            p.webhook, await r.body(), r.headers.get("x-signature", "")
        )
        return Response(status_code=200)

    @app.post("/voice/{key}/status")
    async def voice(key: str, r: Request):
        if (
            not p.calls.gateway
            or r.url.query
            or r.headers.get("content-type", "").split(";")[0]
            != "application/x-www-form-urlencoded"
        ):
            return Response(status_code=403)
        params = parse_qs(
            (await r.body()).decode(), keep_blank_values=True, max_num_fields=100
        )
        if any(len(values) != 1 for values in params.values()):
            return Response(status_code=400)
        fields = {k: v[0] for k, v in params.items()}
        try:
            p.calls.callback(key, fields, r.headers.get("x-twilio-signature", ""))
        except PermissionError:
            return Response(status_code=403)
        return Response(status_code=204)

    @app.post("/api/login")
    def login(payload: dict, res: Response):
        if not hmac.compare_digest(str(payload["key"]).encode(), p.admin.encode()):
            raise HTTPException(403)
        session = secrets.token_urlsafe(32)
        p.sessions = {s: t for s, t in p.sessions.items() if t > time.time()}
        p.sessions[session] = time.time() + 86400
        res.set_cookie(
            "__Host-session",
            session,
            secure=True,
            httponly=True,
            samesite="lax",
            max_age=86400,
        )
        return {"ok": True}

    @app.post("/api/claim")
    def claim(payload: dict):
        with p.lock:
            masked = p.ring.claim(payload["time"], payload["nonce"])
            p.stop()
            return {"account": masked}

    @app.get("/api/status")
    def status():
        with p.lock, p.store.lock:
            return {
                "configured": p.ring is not None,
                "linked": p.ring is not None and bool(p.store.data.get("owner")),
                "phone": bool(p.store.data.get("phone")),
                "family": p.calls.summary(),
                "telegram": (
                    {"online": p.telegram.online, "status": p.telegram.status}
                    if p.telegram
                    else None
                ),
                "feeds": [f.summary() for f in p.feeds.values()],
                "selected_count": len(p.store.data.get("selected", [])),
                "recovery": (
                    "Storage unavailable. Stop may not survive a restart. Retrying."
                    if p.save_pending
                    else p.recovery
                ),
                "max_cameras": MAX_CAMERAS,
                "mapped": list(p.store.data.get("rooms", {})),
                "furniture_only": [
                    device
                    for device, room in p.store.data.get("rooms", {}).items()
                    if room.get("support") and not room.get("floor")
                ],
                "events": list(p.events),
                "bedside_alerts": p.store.data.get("rules", {}).get(
                    "bedside_stumble", DEFAULT_RULES["bedside_stumble"]
                )["push"],
                "delivery": p.delivery,
                "push_key": p.phone.public,
            }

    @app.get("/api/rules")
    def get_rules():
        with p.store.lock:
            return {**DEFAULT_RULES, **p.store.data.get("rules", {})}

    @app.get("/api/timing")
    def timing():
        with p.lock:
            now = time.monotonic()
            return [f.timing(now) for f in p.feeds.values()]

    @app.post("/api/rules")
    def rules(payload: dict):
        clean = clean_rules(payload)
        with p.store.lock:
            p.store.data["rules"] = clean
            p.store.save()
        return clean

    @app.get("/api/devices")
    def devices():
        return p.ring.devices()

    @app.post("/api/room")
    def save_room(payload: dict):
        device, room = payload["device"], payload["room"]
        if set(payload) != {"device", "room"} or not isinstance(device, str):
            raise ValueError("Invalid camera")
        if room is not None:
            validate_room(room)
        with p.lock:
            if device in p.feeds:
                raise HTTPException(409, "Stop this camera before editing its map")
            if device not in p.ring.devices():
                raise ValueError("Unknown camera")
            with p.store.lock:
                if not p.store.data.get("owner"):
                    raise LinkError("Disconnected")
                rooms = p.store.data.setdefault("rooms", {})
                if room is None:
                    rooms.pop(device, None)
                else:
                    rooms[device] = room
                p.store.save()
        return {"mapped": room is not None}

    @app.post("/api/start")
    def start(payload: dict):
        p.start(payload["devices"])
        return {"ok": True}

    @app.post("/api/stop")
    def stop():
        p.stop()
        return {"ok": True}

    @app.post("/api/phone")
    def phone(payload: dict):
        sub = validate(payload)
        with p.store.lock:
            if p.store.data.get("phone", sub) != sub:
                raise HTTPException(409)
            p.store.data["phone"] = sub
            p.store.save()
        return {"ok": True}

    @app.post("/api/unpair")
    def unpair():
        with p.store.lock:
            p.store.data.pop("phone", None)
            p.store.save()
        return {"ok": True}

    @app.post("/phone/receipt")
    def receipt(payload: dict):
        with p.lock:
            token = str(payload.get("id", ""))
            if (
                not p.test_receipt
                or not token.isascii()
                or time.time() - p.last_test > 180
                or not hmac.compare_digest(p.test_receipt, token)
            ):
                raise HTTPException(403)
            p.test_receipt = None
            p.delivery = "Phone confirmed the test notification was posted."
        return Response(status_code=204)

    @app.post("/api/test")
    def test():
        with p.lock:
            if time.time() - p.last_test < 10:
                raise HTTPException(429)
            p.last_test = time.time()
        return {"accepted": p.deliver(True), "message": p.delivery}

    return app
