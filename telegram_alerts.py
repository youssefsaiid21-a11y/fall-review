"""One-owner Telegram delivery. Only Telegram's HTTPS Bot API receives messages."""

import hashlib
import json
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
TEST = "TEST · Check the cameras now. No action needed."
ACK = "I’m checking"


class BotError(Exception):
    """Keep API URLs, tokens and Telegram responses out of logs."""

    def __init__(self, message="Telegram failed", *, transient=False, retry_after=0):
        super().__init__(message)
        self.transient = transient
        self.retry_after = retry_after


class Bot:
    def __init__(self, token, transport=None):
        if not re.fullmatch(r"[0-9]{6,16}:[A-Za-z0-9_-]{30,60}", token):
            raise ValueError("Invalid Telegram token")
        self.http = httpx.Client(
            base_url=f"https://api.telegram.org/bot{token}/",
            timeout=15,
            transport=transport,
            trust_env=False,
        )

    def call(self, method, *, audio=False, **args):
        try:
            if audio:
                files = {
                    "audio": (
                        "fall-alert.mp3",
                        (ROOT / "fall-alert.mp3").read_bytes(),
                        "audio/mpeg",
                    )
                }
                res = self.http.post(method, data=args, files=files)
            else:
                res = self.http.post(method, json=args)
            data = res.json()
            if not isinstance(data, dict):
                raise TypeError
            if res.status_code == 200 and data.get("ok") is True:
                result = data["result"]
                if method == "getUpdates" and not isinstance(result, list):
                    raise TypeError
                if method == "sendMessage" and (
                    not isinstance(result, dict)
                    or type(result.get("message_id")) is not int
                ):
                    raise TypeError
                return result
            params = data.get("parameters")
            delay = params.get("retry_after") if isinstance(params, dict) else None
            raise BotError(
                f"Telegram {method} failed ({res.status_code})",
                transient=res.status_code >= 500 or res.status_code == 408,
                retry_after=delay if type(delay) is int and 0 < delay <= 2**31 else 0,
            )
        except (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.PoolTimeout,
            ValueError,
            KeyError,
            TypeError,
        ):
            raise BotError(f"Telegram {method} failed", transient=True) from None
        except (httpx.HTTPError, OSError):
            # A lost response may follow an accepted send. Keep the normal cadence.
            raise BotError(f"Telegram {method} failed") from None

    def updates(self, offset, timeout=5):
        return self.call(
            "getUpdates",
            offset=offset,
            timeout=timeout,
            allowed_updates=["message", "callback_query"],
        )


def private_sender(msg):
    if not isinstance(msg, dict):
        return None
    chat = msg.get("chat", {})
    user = msg.get("from", {})
    if (
        isinstance(chat, dict)
        and isinstance(user, dict)
        and chat.get("type") == "private"
        and chat.get("id") == user.get("id")
        and user.get("is_bot") is False
    ):
        return chat.get("id")
    return None


class Alerts:
    def __init__(self, bot, owner, report=lambda stage: None, *, store=None):
        self.bot = bot
        self.owner = int(owner)
        if self.owner <= 0:
            raise ValueError("Expected a private Telegram user")
        self.report = report
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.sender = None
        self.lock = threading.RLock()
        self.pending = {}
        self.send_after = 0
        self.next_test = None
        self.last_test = -100
        self.offset = 0
        self.status = "Ready"
        self.online = False
        self.thread = None
        self.store = store
        self.unsaved = False
        if store is not None:
            self._restore()

    def _binding(self):
        # Snapshot the account reference without waiting for disk or token refresh.
        if self.store is None:
            return None
        account = self.store.data.get("owner")
        account_id = account.get("id") if isinstance(account, dict) else None
        if isinstance(account_id, str) and account_id:
            return hashlib.sha256(
                json.dumps([self.owner, account_id]).encode()
            ).hexdigest()
        return None

    def _checkpoint(self):
        if self.store is None:
            return
        # Always take store before alerts. Snapshot the latest state after
        # acquiring the writer lock so an older send cannot undo an ack.
        with self.store.lock:
            binding = self._binding()
            with self.lock:
                now = time.monotonic()
                items = {
                    item["device"]: {
                        "key": key,
                        "text": item["text"],
                        "started": item["started"],
                        "delay": min(
                            300, max(item["next"], self.send_after) - item["created"]
                        ),
                        "messages": sorted(item["message_ids"]),
                        "count": item["count"],
                        "single": item["single"],
                    }
                    for key, item in self.pending.items()
                    if binding
                    and item["binding"] == binding
                    and not item["test"]
                    and item["device"]
                    and now < item["until"]
                }
            if items:
                self.store.data["telegram_reminders"] = {
                    "binding": binding,
                    "saved": time.time(),
                    "items": items,
                }
            elif (
                self.store.data.pop("telegram_reminders", None) is None
                and not self.unsaved
            ):
                return
            try:
                self.store.save()
                self.unsaved = False
            except OSError:
                # Keep sending from memory and retry only the state write.
                self.unsaved = True

    def _restore(self):
        with self.store.lock:
            saved = self.store.data.get("telegram_reminders")
            if saved is None:
                return
            binding = self._binding()
            wall, now = time.time(), time.monotonic()
            if (
                binding
                and isinstance(saved, dict)
                and saved.get("binding") == binding
                and type(saved.get("saved")) in (float, int)
                and wall - 300 < saved["saved"] <= wall
                and isinstance(saved.get("items"), dict)
            ):
                for device, row in saved["items"].items():
                    if not isinstance(row, dict):
                        continue
                    key, text = row.get("key"), row.get("text")
                    started, delay = row.get("started"), row.get("delay")
                    messages, count = row.get("messages"), row.get("count")
                    if not (
                        isinstance(device, str)
                        and device
                        and isinstance(key, str)
                        and re.fullmatch("[a-f0-9]{24}", key)
                        and key not in self.pending
                        and isinstance(text, str)
                        and 1 <= len(text) <= 140
                        and type(started) in (float, int)
                        and wall - 300 < started <= saved["saved"]
                        and type(delay) in (float, int)
                        and 0 <= delay <= 300
                        and type(count) is int
                        and 0 <= count <= 10
                        and isinstance(messages, list)
                        and len(messages) <= count
                        and all(type(m) is int for m in messages)
                    ):
                        continue
                    created = now - (wall - started)
                    self.pending[key] = {
                        "device": device,
                        "text": text,
                        "binding": binding,
                        "test": False,
                        "started": started,
                        "created": created,
                        "until": created + 300,
                        "next": created + delay,
                        "message_ids": set(messages),
                        "count": count,
                        "single": row.get("single") is True,
                        "failures": 0,
                    }
        if self.pending:
            self.stage("Reminders restored")
        self._checkpoint()

    def stage(self, state):
        self.status = state
        self.report(state)

    def send_tone(self):
        self.bot.call(
            "sendAudio",
            audio=True,
            chat_id=self.owner,
            title="Fall alert",
            disable_notification="true",
            caption="Save this audio as a notification sound, then choose it for this chat. Tap the chat name and open Notifications to change the sound. When ready, use the button below and lock your iPhone.",
            reply_markup=json.dumps(
                {
                    "inline_keyboard": [
                        [{"text": "Send test in 10 seconds", "callback_data": "test"}]
                    ]
                }
            ),
        )
        self.stage("Tone sent")

    def alert(self, text, test=False, device=None, *, on_new=None, single=False):
        with self.lock:
            now = time.monotonic()
            binding = self._binding()
            if not test:
                # Never follow a live alert with a scheduled "No action needed".
                self.next_test = None
            for key, item in list(self.pending.items()):
                if (
                    device is not None
                    and not test
                    and not item["test"]
                    and item["binding"] == binding
                    and item["device"] == device
                    and now < item["until"]
                ):
                    if item["single"] and not single:
                        # A drop supersedes posture immediately. Its own token
                        # prevents a late tap or send from clearing the new alert.
                        self.pending.pop(key)
                        continue
                    if not single and item["count"] and now - item["created"] >= 60:
                        # Only a fresh detection can renew an unacknowledged
                        # urgent alert. Never redial or reuse the old button.
                        self.pending.pop(key)
                        on_new = None
                        continue
                    if item["single"] == single:
                        item["text"] = text
                    on_new = None
                    break
            else:
                key = secrets.token_hex(12)
                self.pending[key] = {
                    "text": TEST if test else text,
                    "test": test,
                    "binding": binding,
                    "device": device,
                    "started": time.time(),
                    "created": now,
                    "until": now + 300,
                    "next": now,
                    "count": 0,
                    "single": bool(single and not test),
                    "failures": 0,
                    "message_ids": set(),
                }
                self.stage("Test queued" if test else "Alert queued")
        self.wake.set()
        if on_new and not test:
            on_new()
        if not test:
            self._checkpoint()
        return key

    def deliver_due(self, *, executor=None):
        due = []
        changed = False
        with self.lock:
            now = time.monotonic()
            binding = self._binding()
            if self.next_test is not None and now >= self.next_test:
                self.next_test = None
                self.alert(TEST, True)
            for key, item in list(self.pending.items()):
                if not item["test"] and item["binding"] != binding:
                    self.pending.pop(key)
                    changed = True
                    continue
                if now >= item["until"]:
                    self.pending.pop(key)
                    changed = True
                    self.stage(
                        "Test expired"
                        if item["test"]
                        else "No acknowledgment within 5 minutes"
                    )
                    continue
                # Retry failed submissions, but a receipt awaiting a tap
                # is never a reason to send another message.
                if item["count"]:
                    continue
                if item.get("sending") or now < max(item["next"], self.send_after):
                    continue
                # Reserve until completion, even if a slow request spans a tick.
                item["sending"] = True
                due.append((key, item))
        # Network latency must not block the video worker when it queues a flag.
        for key, item in due:
            if self.stop.is_set():
                return
            if executor is None:
                self._send(key, item)
            else:
                executor.submit(self._send, key, item)
        if changed or self.unsaved:
            self._checkpoint()

    def _send(self, key, item):
        with self.lock:
            now = time.monotonic()
            if (
                self.stop.is_set()
                or item["count"]
                or self.pending.get(key) is not item
                or (not item["test"] and item["binding"] != self._binding())
                or now >= item["until"]
            ):
                return
            if now < self.send_after:
                item["sending"] = False
                item["next"] = self.send_after
                return
            if item["test"] and any(not i["test"] for i in self.pending.values()):
                self.pending.pop(key)
                return
            text = item["text"]
        try:
            response = self.bot.call(
                "sendMessage",
                chat_id=self.owner,
                text=text,
                disable_notification=False,
                reply_markup={
                    "inline_keyboard": [
                        [
                            {
                                "text": "Test received" if item["test"] else ACK,
                                "callback_data": "ack:" + key,
                            }
                        ]
                    ]
                },
            )
        except BotError as error:
            with self.lock:
                now = time.monotonic()
                if error.retry_after:
                    self.send_after = max(self.send_after, now + error.retry_after)
                if self.pending.get(key) is not item:
                    return
                if item["test"]:
                    self.pending.pop(key)
                else:
                    item["sending"] = False
                    # Only accelerate retries before the first accepted message.
                    item["failures"] += 1
                    delay = 30
                    if error.transient and not item["count"]:
                        delay = min(2 ** item["failures"], 30)
                    item["next"] = now + (error.retry_after or delay)
                self.stage("Send failed")
            self._checkpoint()
            return
        with self.lock:
            # The owner can acknowledge a previous reminder during this request.
            if self.pending.get(key) is not item:
                return
            item["count"] += 1
            if isinstance(response, dict) and type(response.get("message_id")) is int:
                item["message_ids"].add(response["message_id"])
            if not item["test"]:
                item["sending"] = False
                item["next"] = item["until"]
            self.stage("Test sent" if item["test"] else "Awaiting acknowledgment")
        if not item["test"]:
            self._checkpoint()

    def handle(self, update):
        if not isinstance(update, dict):
            return
        cb = update.get("callback_query")
        if cb is not None:
            if (
                not isinstance(cb, dict)
                or not isinstance(cb.get("id"), str)
                or not cb["id"]
            ):
                return
            msg = cb.get("message", {})
            if not isinstance(msg, dict):
                return
            chat = msg.get("chat", {})
            sender = cb.get("from")
            if (
                not isinstance(chat, dict)
                or not isinstance(sender, dict)
                or chat.get("type") != "private"
                or chat.get("id") != self.owner
                or sender.get("id") != self.owner
                or sender.get("is_bot", False) is not False
            ):
                return
            command = cb.get("data", "")
        else:
            msg = update.get("message", {})
            now = time.time()
            if (
                private_sender(msg) != self.owner
                or type(msg.get("date")) not in (int, float)
                or not now - 90 <= msg["date"] <= now + 90
            ):
                return
            command = msg.get("text", "")
        if not isinstance(command, str):
            return
        if command == "/tone":
            self.send_tone()
            return
        answer = "This alert is no longer active."
        acknowledged = False
        with self.lock:
            if command.startswith("ack:") and cb:
                key = command[4:]
                item = self.pending.get(key)
                # A tap may arrive before the first send response. Once known,
                # accept the message IDs of any reminder for this incident only.
                mid = msg.get("message_id")
                matches = item and (
                    not item["message_ids"]
                    or (type(mid) is int and mid in item["message_ids"])
                )
                if matches and time.monotonic() < item["until"]:
                    self.pending.pop(key)
                    acknowledged = not item["test"]
                    self.stage("Test acknowledged" if item["test"] else "Acknowledged")
                    answer = "Received. Thank you."
            elif command in ("test", "/test"):
                now = time.monotonic()
                if now - self.last_test >= 30 and not any(
                    not i["test"] for i in self.pending.values()
                ):
                    self.next_test = now + 10
                    self.last_test = now
                    self.stage("Test scheduled")
                    answer = "Test in 10 seconds. Lock your phone."
                else:
                    answer = "Wait 30 seconds or acknowledge the active alert."
        if acknowledged:
            self._checkpoint()
        if cb:
            self.bot.call(
                "answerCallbackQuery", callback_query_id=cb["id"], text=answer
            )

    def send_pending(self):
        # One blocked camera must not delay another camera's first alert.
        with ThreadPoolExecutor(max_workers=4) as executor:
            while not self.stop.is_set():
                self.wake.clear()
                self.deliver_due(executor=executor)
                self.wake.wait(1)

    def poll(self):
        # Outbound alerts must not wait for a long poll or its retry delay.
        self.sender = threading.Thread(target=self.send_pending, daemon=True)
        self.sender.start()
        delay = 1
        while not self.stop.is_set():
            try:
                for update in self.bot.updates(self.offset, 2):
                    if (
                        not isinstance(update, dict)
                        or type(update.get("update_id")) is not int
                    ):
                        continue
                    self.offset = update["update_id"] + 1
                    try:
                        self.handle(update)
                    except BotError:
                        # A failed callback answer mustn't discard later taps.
                        continue
                self.online = True
                delay = 1
            except BotError as error:
                self.online = False
                self.stop.wait(max(delay, error.retry_after))
                delay = min(delay * 2, 10)

    def start(self):
        self.thread = threading.Thread(target=self.poll, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)
        if self.sender:
            self.sender.join(timeout=16)
        self.bot.http.close()
