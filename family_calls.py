"""Owner-only call routing. Closed by default, one attempt per family member."""

import json
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import phonenumbers as pn
from cryptography.fernet import Fernet
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

CONTACTS = (("Contact 1", "EG"), ("Contact 2", "CA"))
TERMINAL = {"busy", "failed", "canceled", "no-answer", "completed"}
PROMPT = "Possible fall detected. Check the cameras now."


def number(value, region):
    if not isinstance(value, str) or not re.fullmatch(
        r"\+[\d ().-]{8,24}", value.strip(), re.ASCII
    ):
        raise ValueError("Use the full international number")
    try:
        parsed = pn.parse(value, None)
    except pn.NumberParseException:
        raise ValueError("Invalid number") from None
    if not pn.is_valid_number_for_region(parsed, region) or pn.number_type(
        parsed
    ) not in (
        pn.PhoneNumberType.MOBILE,
        pn.PhoneNumberType.FIXED_LINE,
        pn.PhoneNumberType.FIXED_LINE_OR_MOBILE,
    ):
        raise ValueError("Check the country and subscriber number")
    return pn.format_number(parsed, pn.PhoneNumberFormat.E164)


def destinations(data):
    if set(data) != dict(CONTACTS).keys():
        raise ValueError("Both family contacts are required")
    return {label: number(data[label], region) for label, region in CONTACTS}


def store_contacts(first, second, root=Path("private")):
    data = destinations({"Contact 1": first, "Contact 2": second})
    encrypted = Fernet((root / "state-key").read_bytes().strip()).encrypt(
        json.dumps(data).encode()
    )
    path = root / "family-contact-list"
    temp = root / ("contacts-" + secrets.token_hex(10))
    try:
        with temp.open("xb") as f:
            temp.chmod(0o600)
            f.write(encrypted)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load_contacts(settings):
    encrypted = settings.get("FAMILY_CONTACTS")
    if not encrypted:
        return {}
    return destinations(
        json.loads(Fernet(settings["STATE_KEY"]).decrypt(encrypted.encode()))
    )


def prompt():
    response = VoiceResponse()
    response.say(PROMPT, language="en-US")
    response.hangup()
    return str(response)


class Gateway:
    def __init__(self, settings, transport=None):
        self.sid = settings["VOICE_ACCOUNT_SID"]
        token = settings["VOICE_AUTH_TOKEN"]
        self.caller = settings["VOICE_FROM"]
        self.origin = settings["PUBLIC_ORIGIN"].rstrip("/")
        if (
            not re.fullmatch("AC[0-9a-fA-F]{32}", self.sid)
            or not re.fullmatch(r"\+[1-9][0-9]{7,14}", self.caller)
            or len(token) < 24
        ):
            raise ValueError("Invalid voice credentials")
        self.validator = RequestValidator(token)
        self.http = httpx.Client(
            base_url=f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/",
            auth=(self.sid, token),
            timeout=8,
            trust_env=False,
            transport=transport,
        )

    def dial(self, to, key):
        base = f"{self.origin}/voice/{key}"
        result = self.http.post(
            "Calls.json",
            data={
                "From": self.caller,
                "To": to,
                "Twiml": prompt(),
                "Timeout": "22",
                "TimeLimit": "45",
                "StatusCallback": base + "/status",
                "StatusCallbackMethod": "POST",
                "StatusCallbackEvent": "completed",
            },
        )
        result.raise_for_status()
        sid = result.json()["sid"]
        if not re.fullmatch(r"CA[0-9a-fA-F]{32}", sid):
            raise ValueError("Bad call ID")
        return sid


class FamilyCalls:
    def __init__(self, settings, alerts, transport=None):
        self.contacts = load_contacts(settings)
        self.gateway = None
        if settings.get("VOICE_ENABLED") == "1":
            if not self.contacts or alerts is None:
                raise ValueError("Voice routing requires contacts and Telegram")
            self.gateway = Gateway(settings, transport)
            if self.gateway.caller in self.contacts.values():
                raise ValueError("Caller must be separate from recipients")
        self.lock = threading.Lock()
        self.routes = {}
        # Two independent requests per camera, with up to two active cameras.
        self.pool = ThreadPoolExecutor(max_workers=4) if self.gateway else None

    def summary(self):
        with self.lock:
            status = "Ready" if self.gateway else "Calls off"
            if self.routes:
                status = " · ".join(
                    f"{label} {route['status']}" for label, route in self.routes.items()
                )
            return {
                "enabled": bool(self.gateway),
                "contacts": list(self.contacts),
                "status": status,
            }

    def close(self):
        if self.pool:
            self.pool.shutdown(wait=True)
            self.gateway.http.close()

    def trigger(self):
        """Called once per new live incident. Never wait for a provider response."""
        if not self.pool:
            return
        with self.lock:
            # Only the latest pair is displayed. Earlier calls continue independently.
            self.routes = {}
            for label, to in self.contacts.items():
                route = {"key": secrets.token_hex(16), "sid": None, "status": "sending"}
                self.routes[label] = route
                self.pool.submit(self._dial, to, route)

    def _dial(self, to, route):
        try:
            sid = self.gateway.dial(to, route["key"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            # A timeout may follow a successful submission. Never redial automatically.
            with self.lock:
                if route["status"] == "sending":
                    route["status"] = "submission unconfirmed"
            return
        with self.lock:
            if route["status"] == "sending":
                route.update(sid=sid, status="submitted")

    def callback(self, key, fields, signature):
        api = self.gateway
        if (
            not api
            or not re.fullmatch("[a-f0-9]{32}", key)
            or not signature
            or not signature.isascii()
            or not api.validator.validate(
                f"{api.origin}/voice/{key}/status", fields, signature
            )
            or fields.get("AccountSid") != api.sid
        ):
            raise PermissionError
        sid = fields.get("CallSid", "")
        status = fields.get("CallStatus")
        if not re.fullmatch("CA[0-9a-fA-F]{32}", sid) or status not in TERMINAL:
            return
        with self.lock:
            for label, route in self.routes.items():
                # A signed completion may arrive before the dial request returns.
                if (
                    route["key"] == key
                    and fields.get("To") == self.contacts[label]
                    and route["sid"] in (None, sid)
                    and route["status"] not in TERMINAL
                ):
                    route.update(sid=sid, status=status)
                    return


if __name__ == "__main__":
    import sys
    from getpass import getpass

    if not sys.stdin.isatty():
        raise SystemExit("Use a private terminal")
    store_contacts(getpass("Contact 1 in Egypt (+20): "), getpass("Contact 2 in Canada (+1): "))
    print("Both numbers validated and encrypted. No calls placed.")
