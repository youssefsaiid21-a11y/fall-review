"""Set up key-only SSH on a new, dedicated Contabo Ubuntu pilot server."""

import ipaddress
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def bootstrap(address):
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Expected the public IPv4 assigned in the Contabo console")
    private = Path("private").resolve()
    known = private / "known_hosts"
    password = private / "contabo-bootstrap"
    identity = private / "pilot_ed25519"
    if not known.is_file() or not identity.is_file():
        raise ValueError("Missing verified host key or pilot SSH key")
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(identity)])
    ssh = [
        "ssh",
        "-F",
        "/dev/null",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "UserKnownHostsFile=" + str(known),
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-i",
        str(identity),
        "-o",
        "NumberOfPasswordPrompts=1",
        "root@" + str(ip),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        helper = Path(tmp) / "askpass"
        helper.write_text('#!/bin/sh\nexec cat "$BOOTSTRAP_FILE"\n')
        helper.chmod(0o700)
        subprocess.run(
            [
                *ssh,
                """set -eu
test "$(id -u)" = 0
grep -qx 'ID=ubuntu' /etc/os-release
grep -q '^VERSION_ID="24.04"' /etc/os-release
umask 077
mkdir -p /root/.ssh
touch /root/.ssh/authorized_keys
read -r pub
if ! grep -qxF "$pub" /root/.ssh/authorized_keys; then
    printf '\\n%s\\n' "$pub" >> /root/.ssh/authorized_keys
fi""",
            ],
            input=public,
            check=True,
            env={
                **os.environ,
                "SSH_ASKPASS_REQUIRE": "force",
                "SSH_ASKPASS": str(helper),
                "BOOTSTRAP_FILE": str(password),
            },
        )
    key_only = [
        *ssh[:1],
        "-o",
        "BatchMode=yes",
        "-o",
        "PreferredAuthentications=publickey",
        *ssh[1:],
    ]
    # Authenticate on a separate connection with only the new key before
    # disabling password logins. Leave local console recovery available.
    subprocess.run(
        [
            *key_only,
            """set -eu
file=/etc/ssh/sshd_config.d/00-fall-review.conf
printf '%s\\n' 'PasswordAuthentication no' 'KbdInteractiveAuthentication no' 'PermitRootLogin prohibit-password' > "$file"
/usr/sbin/sshd -t
/usr/sbin/sshd -T | grep -qx 'passwordauthentication no'
/usr/sbin/sshd -T | grep -qx 'kbdinteractiveauthentication no'
systemctl reload ssh""",
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    subprocess.run(
        [*key_only, 'test "$(id -u)" = 0'], check=True, stdin=subprocess.DEVNULL
    )


if __name__ == "__main__":
    bootstrap(sys.argv[1])
