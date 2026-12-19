"""Send only generic, short-lived alerts to the owner's enrolled browser."""

import json
import re
import secrets
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import webpush

from ring_link import encoded


def validate(sub):
    url = urlsplit(sub["endpoint"])
    if not (
        url.scheme == "https"
        and url.netloc
        in {
            "web.push.apple.com",
            "fcm.googleapis.com",
            "updates.push.services.mozilla.com",
        }
        and url.path.startswith("/")
        and len(sub["endpoint"]) < 3000
    ):
        raise ValueError("Unsupported push endpoint")
    for key, size in [("p256dh", 87), ("auth", 22)]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{" + str(size) + r"}", sub["keys"][key]):
            raise ValueError("Invalid push key")
    return {
        "endpoint": sub["endpoint"],
        "keys": {k: sub["keys"][k] for k in ("auth", "p256dh")},
    }


class Phone:
    def __init__(self, store, origin):
        self.store, self.origin = store, origin
        if "vapid" not in store.data:
            pair = Vapid()
            pair.generate_keys()
            store.data["vapid"] = pair.private_pem().decode()
            store.save()
        self.key = Vapid.from_pem(store.data["vapid"].encode())
        self.public = encoded(
            self.key.public_key.public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
        )

    def send(self, sub, test=False, receipt=None, custom=None):
        validate(sub)
        message = (
            "TEST · Check the cameras now. No action needed."
            if test
            else (custom or "Check the cameras now.")
        )
        result = webpush(
            subscription_info=sub,
            data=json.dumps(
                {"body": message, "id": secrets.token_hex(10), "receipt": receipt}
            ),
            vapid_private_key=self.key,
            vapid_claims={"sub": self.origin},
            timeout=8,
            ttl=60,
            headers={"Urgency": "high"},
        )
        result.raise_for_status()
