"""Set up the owner's Telegram sound and interactive test while awaiting a VPS."""

import argparse
import os
import signal
import time
from pathlib import Path

from telegram_alerts import Alerts, Bot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tone", action="store_true")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    path = Path("private")

    def log(stage):
        (path / "telegram-status").write_text(stage)
        print(stage, flush=True)

    bot = Bot((path / "telegram-token").read_text().strip())
    owner = (path / "telegram-owner").read_text().strip()
    alerts = Alerts(bot, owner, report=log)
    if bot.call("getMe")["can_join_groups"] or bot.call("getWebhookInfo")["url"]:
        raise SystemExit(
            "Check group privacy and webhook configuration before running."
        )
    signal.signal(signal.SIGTERM, lambda *args: alerts.stop.set())
    try:
        if args.tone:
            bot.call(
                "setMyCommands",
                scope={"type": "chat", "chat_id": int(owner)},
                commands=[
                    {
                        "command": "test",
                        "description": "Send a single test in ten seconds",
                    },
                    {
                        "command": "tone",
                        "description": "Get the custom notification sound",
                    },
                ],
            )
            alerts.send_tone()
        if args.test:
            alerts.next_test = time.monotonic() + 10
            alerts.last_test = time.monotonic()
            alerts.stage("Test scheduled")
        alerts.poll()
    finally:
        alerts.close()


if __name__ == "__main__":
    main()
