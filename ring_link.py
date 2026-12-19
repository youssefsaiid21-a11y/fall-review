"""Ring-driven OAuth for one household, one backend process."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path

import httpx
from cryptography.fernet import Fernet

API = "https://api.amazonvision.com/v1"
OAUTH = "https://oauth.ring.com/oauth/token"
LINK = "/accounts/me/app-integrations"


def encoded(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def nonce_for(key, stamp, account):
    return encoded(hmac.digest(key.encode(), f"{stamp}:{account}".encode(), "sha256"))


class LinkError(Exception):
    pass


class Store:
    """Encrypted, atomic state file. Supply the key independently of the file."""

    def __init__(self, path, key):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.cipher = Fernet(key)
        self.data = (
            json.loads(self.cipher.decrypt(self.path.read_bytes()))
            if self.path.exists()
            else {}
        )
        self.data.setdefault("hardware", str(uuid.uuid4()))
        self.save()

    def save(self):
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            with os.fdopen(
                os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "wb"
            ) as f:
                f.write(self.cipher.encrypt(json.dumps(self.data).encode()))
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.path)


class Ring:
    def __init__(self, store, config, transport=None):
        self.store = store
        self.id = config["RING_CLIENT_ID"]
        self.secret = config["RING_CLIENT_SECRET"]
        self.signing = config["RING_HMAC_KEY"]
        if not all((self.id, self.secret, self.signing)):
            raise ValueError("Missing Ring credentials")
        self.client = httpx.Client(
            headers={
                "User-Agent": "FallReview/1.0",
                "Hardware_Id": store.data["hardware"],
            },
            timeout=8,
            transport=transport,
            trust_env=False,
        )

    def grant(self, **form):
        res = self.client.post(
            OAUTH, data={"client_id": self.id, "client_secret": self.secret, **form}
        )
        res.raise_for_status()
        response = res.json()
        return {
            "access": response["access_token"],
            "refresh": response.get("refresh_token") or form.get("refresh_token"),
            "expires": time.time() + int(response["expires_in"]),
        }

    def api(self, token, method, path, body=None):
        res = self.client.request(
            method,
            API + path,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
            json=body,
        )
        res.raise_for_status()
        return res.json() if method == "GET" else None

    def exchange(self, client_id, code):
        if client_id != self.id or not code or len(code) > 4096:
            raise LinkError("Invalid grant")
        digest = hashlib.sha256(code.encode()).hexdigest()
        with self.store.lock:
            db = self.store.data
            if (
                db.get("pending", {}).get("digest") == digest
                or db.get("owner", {}).get("digest") == digest
            ):
                return
            pair = self.grant(grant_type="authorization_code", code=code)
            user = self.api(pair["access"], "GET", "/users/me")["data"]
            if db.get("owner") and user["id"] != db["owner"]["id"]:
                raise LinkError("Different account already linked")
            email = user["attributes"]["email"]
            if "@" not in email or not pair["refresh"]:
                raise LinkError("Missing Ring profile or refresh token")
            db["pending"] = dict(
                pair, id=user["id"], email=email, digest=digest, until=time.time() + 600
            )
            self.store.save()

    def claim(self, stamp, nonce):
        with self.store.lock:
            db = self.store.data
            p = db.get("pending")
            now = time.time()
            if (
                not p
                or p["until"] < now
                or len(stamp) != 13
                or not stamp.isascii()
                or not stamp.isdecimal()
                or not 0 <= now - int(stamp) / 1000 <= 600
            ):
                raise LinkError("No fresh pending authorization")
            if not nonce.isascii() or not secrets.compare_digest(
                nonce_for(self.signing, stamp, p["id"]), nonce
            ):
                raise LinkError("Invalid link")
            local, domain = p["email"].rsplit("@", 1)
            masked = local[:1] + "***@" + domain
            if not p.get("accepted"):
                self.api(
                    p["access"],
                    "POST",
                    LINK,
                    {"account_identifier": masked, "nonce": nonce},
                )
                p["accepted"] = True
                self.store.save()
            self.api(p["access"], "PATCH", LINK, {"status": "completed"})
            db["owner"] = db.pop("pending")
            self.store.save()
            return masked

    def access(self, stale=None):
        with self.store.lock:
            owner = self.store.data.get("owner")
            if owner is None:
                raise LinkError("Camera account disconnected")
            if time.time() + 120 >= owner["expires"] or owner["access"] == stale:
                updated = self.grant(
                    grant_type="refresh_token", refresh_token=owner["refresh"]
                )
                owner.update(updated)
                self.store.save()
            return owner["access"]

    def devices(self):
        token = self.access()
        try:
            result = self.api(token, "GET", "/devices")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
            result = self.api(self.access(stale=token), "GET", "/devices")
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise TypeError("Invalid camera list")
        devices = {}
        for item in result["data"]:
            if not isinstance(item, dict) or item.get("type") != "devices":
                raise ValueError("Invalid camera record")
            device, attrs = item.get("id"), item.get("attributes")
            if (
                not isinstance(device, str)
                or not device
                or device in devices
                or not isinstance(attrs, dict)
                or not isinstance(attrs.get("name"), str)
            ):
                raise ValueError("Invalid camera fields")
            devices[device] = attrs["name"]
        return devices

    def webhook(self, raw, signature):
        expected = "sha256=" + hmac.digest(self.signing.encode(), raw, "sha256").hex()
        if not signature.isascii() or not secrets.compare_digest(signature, expected):
            raise LinkError("Invalid signature")
        event = json.loads(raw)
        with self.store.lock:
            db = self.store.data
            owner = db.get("owner")
            if not owner or event["meta"]["account_id"] != owner["id"]:
                return False
            if event["data"]["type"] == "app_integration_removed":
                for key in ("owner", "pending", "selected", "rooms", "telegram_reminders"):
                    db.pop(key, None)
                # The pilot stops readers before persisting, even if disk I/O fails.
                return True
            if event["data"]["type"] == "device_removed":
                source = event["data"]["attributes"]["source"]
                if not isinstance(source, str) or not source:
                    raise ValueError("Invalid device")
                return source
        return False
