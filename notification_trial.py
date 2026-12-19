"""Isolated, single-phone Web Push trial. No camera or owner credentials."""

import asyncio
import hmac
import json
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse

from phone import Phone, validate

ROOT = Path(__file__).resolve().parent


class Memory:
    def __init__(self):
        self.data = {}

    def save(self):
        pass


def trial(origin, code, delay=8, report=lambda status: None):
    if not origin.startswith("https://") or not code.isdigit() or len(code) != 8:
        raise ValueError("Invalid trial setup")
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    phone = Phone(Memory(), origin)
    state = app.state
    state.code = code
    state.session = None
    state.subscription = None
    state.receipt = None
    state.attempts = 0
    state.sent = 0
    state.last = None
    state.task = None
    state.phase = "unpaired"
    state.end = time.monotonic() + 1800

    def stage(phase):
        state.phase = phase
        report(phase)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.headers.get("host") != urlsplit(origin).netloc:
            return Response(status_code=400)
        if time.monotonic() >= state.end:
            return Response(status_code=410)
        if request.method == "POST":
            if request.headers.get("origin") != origin:
                return Response(status_code=403)
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 5 or int(size) > 4096:
                return Response(status_code=413)
        if request.url.path.startswith("/test/"):
            cookie = request.cookies.get("__Host-trial", "")
            if (
                not state.session
                or not cookie.isascii()
                or not hmac.compare_digest(cookie, state.session)
            ):
                return Response(status_code=401)
        res = await call_next(request)
        res.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return res

    @app.get("/")
    async def home():
        return FileResponse(ROOT / "trial.html")

    @app.get("/manifest.webmanifest")
    async def manifest():
        spec = json.loads((ROOT / "manifest.webmanifest").read_text())
        spec.update(name="Fall review test", short_name="Alert test")
        return Response(json.dumps(spec), media_type="application/manifest+json")

    @app.get("/{asset}")
    async def asset(asset: str):
        if asset not in ("trial.js", "sw.js", "icon.svg"):
            return Response(status_code=404)
        return FileResponse(ROOT / asset)

    @app.post("/pair")
    async def pair(payload: dict, res: Response):
        if state.code is None or state.attempts >= 10:
            return Response(status_code=410)
        state.attempts += 1
        guess = str(payload.get("code", ""))
        if not guess.isascii() or not hmac.compare_digest(guess, state.code):
            return Response(status_code=403)
        state.code = None
        state.session = secrets.token_urlsafe(32)
        res.set_cookie(
            "__Host-trial",
            state.session,
            max_age=1800,
            secure=True,
            httponly=True,
            samesite="strict",
        )
        stage("authorized")
        return {"ok": True}

    @app.get("/test/status")
    async def status():
        return {
            "phase": state.phase,
            "key": phone.public,
            "paired": bool(state.subscription),
        }

    @app.post("/test/subscribe")
    async def subscribe(payload: dict):
        try:
            sub = validate(payload)
            if urlsplit(sub["endpoint"]).netloc != "web.push.apple.com":
                return Response(status_code=400)
        except (ValueError, KeyError, TypeError, AttributeError):
            return Response(status_code=400)
        if state.subscription and state.subscription != sub:
            return Response(status_code=409)
        state.subscription = sub
        stage("paired")
        return {"ok": True}

    async def send():
        await asyncio.sleep(delay)
        if time.monotonic() >= state.end:
            return
        token = secrets.token_urlsafe(32)
        state.receipt = token
        stage("sending")
        try:
            await asyncio.to_thread(phone.send, state.subscription, True, token)
        except Exception as exc:  # noqa: BLE001 -- keep subscription details private
            if state.receipt == token:
                state.receipt = None
                status = getattr(getattr(exc, "response", None), "status_code", None)
                stage("expired" if status in (404, 410) else "failed")
            return
        if state.receipt == token:
            stage("accepted")
            await asyncio.sleep(75)
            if state.receipt == token:
                stage("unconfirmed")

    @app.post("/test/send")
    async def test():
        if not state.subscription or state.phase == "posted":
            return Response(status_code=409)
        now = time.monotonic()
        if state.sent >= 4 or (state.last is not None and now - state.last < 25):
            return Response(status_code=429)
        if state.task and not state.task.done():
            state.task.cancel()
        state.sent += 1
        state.last = now
        state.receipt = None
        stage("scheduled")
        state.task = asyncio.create_task(send())
        return {"ok": True}

    @app.post("/phone/receipt")
    async def receipt(payload: dict):
        value = str(payload.get("id", ""))
        if (
            not state.receipt
            or not value.isascii()
            or not hmac.compare_digest(state.receipt, value)
        ):
            return Response(status_code=403)
        state.receipt = None
        stage("posted")
        state.end = min(state.end, time.monotonic() + 60)
        return Response(status_code=204)

    return app
