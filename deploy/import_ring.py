"""Import the Amazon developer app export locally. Never print any credential."""

import csv
import io
import json
import os
import re
import sys
from pathlib import Path


def normalize(s):
    return re.sub("[^a-z0-9]", "", s.lower())


def parse(text):
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        rows = list(csv.reader(io.StringIO(text)))
        if len(rows) == 2 and len(rows[0]) >= 3:
            raw = dict(zip(rows[0], rows[1]))
        elif len(rows) >= 3 and all(len(r) == 2 for r in rows):
            raw = dict(rows)
        else:
            raw = dict(re.findall(r"^([^:=\n]+)\s*[:=]\s*(\S+)\s*$", text, re.MULTILINE))
    if not isinstance(raw, dict):
        raise TypeError("Unexpected credentials file structure")
    values = {normalize(k): str(v).strip() for k, v in raw.items()}
    files = {}
    for name, labels in (
        ("client-id", ["clientid", "oauthclientid"]),
        ("client-secret", ["clientsecret", "oauthclientsecret"]),
        (
            "hmac-key",
            [
                "hmackey",
                "hmacsigningkey",
                "hmacsignaturekey",
                "hmacsecret",
                "webhooksigningkey",
                "signingkey",
            ],
        ),
    ):
        key = next((k for k in labels if k in values), None)
        if not key or not re.fullmatch(r"[A-Za-z0-9./+=:_~-]+", values[key]):
            raise ValueError("Missing or invalid field for " + name)
        files[name] = values[key]
    return files


def save(files):
    os.umask(0o077)
    root = Path("private")
    root.mkdir(exist_ok=True, mode=0o700)
    for name, val in files.items():
        path = root / name
        if path.exists() and path.read_text().strip() != val:
            raise ValueError("Existing credentials differ. Check the selected app.")
    for name, val in files.items():
        if not (root / name).exists():
            with (root / name).open("x") as f:
                f.write(val + "\n")
    print("Private app credentials staged in restricted files.")


if __name__ == "__main__":
    save(parse(Path(sys.argv[1]).read_text(encoding="utf-8-sig")))
