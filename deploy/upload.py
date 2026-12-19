"""Deploy only the runtime allowlist over SSH after verifying the new host key."""

import io
import ipaddress
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

FILES = [
    "bedside.py",
    "capacity.py",
    "calibrate.html",
    "pilot.py",
    "live_worker.py",
    "phone.py",
    "telegram_alerts.py",
    "family_calls.py",
    "fall-alert.mp3",
    "ring_link.py",
    "detector.py",
    "vision.py",
    "pilot.html",
    "pilot.js",
    "sw.js",
    "icon.svg",
    "manifest.webmanifest",
    "models/pose.onnx",
    "models/pose-nano.onnx",
    "models/pose-wide.onnx",
    "deploy/setup.sh",
    "deploy/check_stream.py",
    "deploy/nginx.conf",
    "deploy/requirements.lock",
    "deploy/pilot.service",
]


def public_host(ip, root=Path("private")):
    """Keep the Ring callback origin stable when redeploying to this Hetzner IP."""
    address = root / "hetzner-ip"
    hostname = root / "hetzner-host"
    if (
        not address.exists()
        or address.read_text().strip() != ip
        or not hostname.exists()
    ):
        return ip
    host = hostname.read_text().strip()
    if (
        host
        != "static." + ".".join(reversed(ip.split("."))) + ".clients.your-server.de"
    ):
        raise ValueError("Unexpected Hetzner callback hostname")
    return host


def bundle(output, ip):
    env = {
        "PUBLIC_ORIGIN": "https://" + public_host(ip),
        "STATE_PATH": "/var/lib/fall-review/state.enc",
    }
    for key, filename in [
        ("RING_CLIENT_ID", "client-id"),
        ("RING_CLIENT_SECRET", "client-secret"),
        ("RING_HMAC_KEY", "hmac-key"),
        ("TELEGRAM_TOKEN", "telegram-token"),
        ("TELEGRAM_OWNER", "telegram-owner"),
        ("OWNER_KEY", "owner-key"),
        ("STATE_KEY", "state-key"),
    ]:
        if (
            key.startswith(("RING_", "TELEGRAM_"))
            and not (Path("private") / filename).exists()
        ):
            continue
        value = (Path("private") / filename).read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9./+=:_~-]+", value):
            raise ValueError("Invalid " + key)
        env[key] = value
    contact_file = Path("private/family-contact-list")
    if contact_file.exists():
        ciphertext = contact_file.read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_=-]+", ciphertext):
            raise ValueError("Bad encrypted contacts")
        env["FAMILY_CONTACTS"] = ciphertext
    # Saving numbers alone must never enable purchases or calls.
    if (
        Path("private/enable-family-calls").is_file()
        and Path("private/enable-family-calls").read_text().strip() == "enabled"
    ):
        if "FAMILY_CONTACTS" not in env or "TELEGRAM_OWNER" not in env:
            raise ValueError("Missing contacts or Telegram")
        for name in ("VOICE_FROM", "VOICE_ACCOUNT_SID", "VOICE_AUTH_TOKEN"):
            value = (
                (Path("private") / name.lower().replace("_", "-")).read_text().strip()
            )
            if not re.fullmatch("[a-zA-Z0-9+]+", value):
                raise ValueError("Invalid voice settings")
            env[name] = value
        env["VOICE_ENABLED"] = "1"
    if sum(k.startswith("RING_") for k in env) not in [0, 3]:
        raise ValueError("Incomplete credentials")
    if sum(k.startswith("TELEGRAM_") for k in env) not in [0, 2]:
        raise ValueError("Incomplete Telegram configuration")
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name in FILES:
            archive.add(name, "opt/fall-review/" + name, recursive=False)
        config = "".join(
            key + "=" + value + "\n" for key, value in env.items()
        ).encode()
        info = tarfile.TarInfo("etc/fall-review.env")
        info.size = len(config)
        info.mode = 0o600
        archive.addfile(info, io.BytesIO(config))


if __name__ == "__main__":
    ip = str(ipaddress.IPv4Address(sys.argv[1]))
    with tempfile.TemporaryFile() as tmp:
        bundle(tmp, ip)
        tmp.seek(0)
        subprocess.run(
            [
                "ssh",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "UserKnownHostsFile=private/known_hosts",
                "-i",
                "private/pilot_ed25519",
                "root@" + ip,
                "tar -xf - -C / && bash /opt/fall-review/deploy/setup.sh " + ip,
            ],
            stdin=tmp,
            check=True,
        )
