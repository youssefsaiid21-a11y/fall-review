"""Read-only Twilio readiness checks. No numbers or tokens appear in output."""

import re
from pathlib import Path

from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client


def report(client, sid, caller):
    account = client.api.v2010.accounts(sid).fetch()
    print("Account", account.type, account.status)
    ready = account.status == "active" and account.type == "Full"
    if caller:
        purchased = client.incoming_phone_numbers.list(phone_number=caller, limit=1)
        valid = any(n.capabilities.get("voice") for n in purchased) or bool(
            client.outgoing_caller_ids.list(phone_number=caller, limit=1)
        )
        print("Caller ID", "registered" if valid else "unavailable")
        ready &= valid
    else:
        print("Caller ID not configured")
        ready = False
    # Twilio groups the US and Canada in the US dialing permission record.
    for country, permission, prefix in (("EG", "EG", "20"), ("CA", "US", "1")):
        permissions = client.voice.v1.dialing_permissions.countries(permission).fetch()
        allowed = bool(
            permissions.low_risk_numbers_enabled
            and prefix in (permissions.country_codes or [])
        )
        if country == "CA" and "Canada" not in (permissions.name or ""):
            raise SystemExit("Verify Canadian dialing permissions in the console")
        print(country, "standard dialing", "enabled" if allowed else "disabled")
        ready &= allowed
    return ready


def main():
    root = Path(__file__).resolve().parents[1] / "private"
    sid_path, token_path, from_path = (
        root / ("voice-" + key) for key in ("account-sid", "auth-token", "from")
    )
    if not sid_path.exists() or not token_path.exists():
        raise SystemExit("Waiting for Twilio credentials")
    for path in (sid_path, token_path, from_path):
        if path.exists() and (path.is_symlink() or path.stat().st_mode & 0o077):
            raise SystemExit("Restrict Twilio files to the account owner")
    sid, token = (p.read_text().strip() for p in (sid_path, token_path))
    caller = from_path.read_text().strip() if from_path.exists() else ""
    if not re.fullmatch("AC[a-fA-F0-9]{32}", sid) or len(token) < 24:
        raise SystemExit("Invalid Twilio credentials")
    if caller and not re.fullmatch(r"\+[1-9][0-9]{7,14}", caller):
        raise SystemExit("Invalid caller ID")
    try:
        http = TwilioHttpClient(timeout=10)
        http.session.trust_env = False
        ready = report(Client(sid, token, http_client=http), sid, caller)
    except TwilioRestException as exc:
        raise SystemExit(
            f"Twilio check failed, HTTP {exc.status}, code {exc.code}"
        ) from None
    except Exception:  # noqa: BLE001 -- SDK errors may include the account or caller ID
        raise SystemExit("Could not verify Twilio configuration") from None
    if not ready:
        raise SystemExit("Calling prerequisites incomplete")
    print("Account checks passed. Handset delivery remains untested.")


if __name__ == "__main__":
    main()
