"""Read one authorized camera interval. Invoked over pinned SSH by recording.py."""

import json
import re
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import httpx
from cryptography.fernet import Fernet

LIMIT = 96 * 1024 * 1024
API = "https://api.amazonvision.com/v1/devices"


def checked_target(url):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
        or not re.fullmatch(
            r"download-[a-z0-9-]+\.prod\.phoenix\.devices\.amazon\.dev",
            parts.hostname or "",
        )
    ):
        raise ValueError("Unexpected media host")
    return url


def fetch(client, state, name, start, seconds):
    if not 1 <= seconds <= 120 or not 0 < start <= time.time() * 1000:
        raise ValueError("Invalid interval")
    headers = {
        "Authorization": "Bearer " + state["owner"]["access"],
        "Hardware_Id": state["hardware"],
        "User-Agent": "FallReview/1.0",
    }
    listing = client.get(API, headers=headers)
    listing.raise_for_status()
    ids = [
        d["id"]
        for d in listing.json()["data"]
        if d["id"] in state["selected"] and d["attributes"]["name"] == name
    ]
    if len(ids) != 1:
        raise ValueError("Camera missing or ambiguous")
    dev = ids[0]
    url = API + "/" + quote(dev, safe="") + "/media/video/download"
    body = {
        "timestamp": start,
        "duration": seconds * 1000,
        "audio_options": {"audio_enabled": False},
    }
    for step in range(3):
        req = client.build_request(
            "POST" if not step else "GET",
            url,
            headers=headers if not step else {},
            json=body if not step else None,
        )
        with closing(client.send(req, stream=True, follow_redirects=False)) as response:
            if response.status_code in (301, 302, 303):
                url = checked_target(urljoin(url, response.headers["location"]))
                continue
            response.raise_for_status()
            if (
                response.status_code not in (200, 206)
                or response.headers.get("content-type", "").split(";")[0] != "video/mp4"
            ):
                raise ValueError("Unexpected media response")
            if int(response.headers.get("content-length", 0)) > LIMIT:
                raise ValueError("Interval too large")
            meta = {
                "partial": response.status_code == 206,
                "start_ms": int(response.headers["x-media-timestamp"]),
                "length_ms": int(
                    response.headers.get("x-media-length", seconds * 1000)
                ),
                "room": state.get("rooms", {}).get(dev),
            }
            if (
                meta["start_ms"] >= start + seconds * 1000
                or meta["start_ms"] + meta["length_ms"] <= start
            ):
                raise ValueError("No overlap")
            yield json.dumps(meta, separators=(",", ":")).encode() + b"\n"
            total = 0
            for block in response.iter_bytes(65536):
                total += len(block)
                if total > LIMIT:
                    raise ValueError("Interval too large")
                yield block
            return
    raise ValueError("Too many redirects")


def main():
    env = dict(
        line.split("=", 1)
        for line in Path("/etc/fall-review.env").read_text().splitlines()
        if line.startswith(("STATE_PATH=", "STATE_KEY="))
    )
    state = json.loads(
        Fernet(env["STATE_KEY"].encode()).decrypt(Path(env["STATE_PATH"]).read_bytes())
    )
    with httpx.Client(trust_env=False, timeout=50) as client:
        for block in fetch(
            client, state, sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
        ):
            sys.stdout.buffer.write(block)


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as exc:
        sys.exit("Ring HTTP " + str(exc.response.status_code))
    except Exception as exc:  # noqa: BLE001 -- redact provider URLs and credential errors
        sys.exit("Clip unavailable (" + type(exc).__name__ + ")")
