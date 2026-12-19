# Private camera pilot

The prototype runs as a single private service for one Ring account, up to four explicitly selected cameras, one Telegram owner and one optional web push subscription. The recording viewer stays separate on the Mac. This is an experiment. A successful connection, a green process check or an accepted push is insufficient evidence of reliable monitoring. Keep other help arrangements in place.

## Access and deployment

Use a new Ubuntu 24.04 x86-64 instance with a public IPv4 and key-based SSH. The deployment script assumes a dedicated empty instance and configures nginx, systemd, cron and a short-lived Let's Encrypt IP certificate. It replaces the default nginx site. Do not use it on an existing shared host. Allow HTTPS, HTTP for certificate renewals and restricted SSH. The worker needs outbound HTTPS and RTSPS over TCP 322.

Use a dedicated SSH key under private/pilot_ed25519. Verify the SSH host key against the provider's console before saving the entry in private/known_hosts. Keep the private directory owner-only. Retain the random owner-key and Fernet state-key securely. The owner key enables camera controls. The state key protects saved authorization tokens and the web push subscription. Losing either key requires recovery or re-linking. No credentials, videos, cached poses or billing data are in the source archive.

For a fresh Contabo Ubuntu 24.04 instance provisioned with a password, put the initial root password in `private/contabo-bootstrap` with mode 0600. After verifying the host key, run `python deploy/bootstrap.py SERVER_IPV4`. This installs the pilot public key, tests a new login with the key, disables SSH password authentication and checks access again. Keep the password secure for console recovery. Skip this step if key-only login is already configured.

Run `python vision.py` and `python vision.py --nano` to fetch the two pinned model files. Build the live model locally with `uv run --no-project --with onnx==1.20.1 --with numpy==2.5.5 python deploy/build_wide.py`. This changes the input grid of the verified YOLOv8s pose export, preserves the learned weights, and checks the output hash. Run `python deploy/upload.py SERVER_IPV4` from this project directory once the host and keys are available. The allowlisted transfer includes the models and a root-only environment file through SSH. Leaving all three Ring app values absent permits an iPhone test before linking. Set all three for camera access. The uploader reads the following files in private/.

| File | Value |
| --- | --- |
| client-id | Ring app Client ID |
| client-secret | Ring app Client Secret |
| hmac-key | Ring app HMAC signing key |
| state-key | Fernet key |
| owner-key | Random high entropy pilot login key |
| telegram-token | Optional dedicated Telegram Bot API token |
| telegram-owner | Paired positive numeric Telegram user ID, required with the token |

Do not send these values through chat. The server runs the live worker as an unprivileged user. Never enable request logging for the linking page or RTSP transport. The host has access to decrypted data during operation. The paired phone receives text only. Default messages contain no location, audio or video. Custom text may appear on its lock screen. Camera labels, the latest 30 flags and feed statistics stay in process memory. Account data, pending grants, selected device IDs and phone credentials persist encrypted on disk. Use the Ring app to revoke access, then stop the worker and remove service data when retiring this pilot.

On the Hetzner pilot, keep `private/hetzner-ip` and `private/hetzner-host` together. The uploader checks the address and hostname before reusing the HTTPS origin accepted by Ring. If the IP changes, confirm the new hostname and update the app’s URLs before relinking.

## Ring setup

1. Use the [Ring Developer Console](https://developer.ring.com/) to create a private application and save the credentials. Use Ring-driven account linking. Request only profile, device discovery and live video access needed by the pilot.
2. Configure these paths at the deployed HTTPS origin. Keep the account link URL free of query parameters. Ring adds the nonce and time.
   - Account Link URL — /ring/link
   - Token Exchange URL — /ring/token
   - Webhook URL — /ring/webhook
   - Homepage — /
3. Use Connect in the Developer Portal to authorize the owner account, then open the private app in Ring and grant only the intended cameras. Confirm linking on the pilot page using the pilot owner key. Enter passwords and verification codes only in the official provider UI. See the [private app instructions](https://developer.amazon.com/docs/ring/publish.html) and [Ring API](https://developer.amazon.com/docs/ring/api-documentation.html).
4. Confirm that List cameras displays the expected names. If Ring returns HTTP 406 from a cloud IP, consult Ring developer support about the fixed egress address. If encryption prevents access, do not change settings without reviewing the privacy implications.

## Telegram notifications

The bot accepts commands and acknowledgments only from the paired owner's private chat. Telegram bots have public usernames, so anyone may find the bot. Group joining is disabled. No camera frames, access tokens or camera labels are sent to Telegram. Alert text is visible to Telegram and can appear on every device signed in to the paired account. Use discreet wording if lock screen privacy matters.

The Mac can run the notification test independently with `.venv/bin/python phone_bot.py`. Run only one receiver per token. Stop the Mac receiver before starting the VPS service. The deployment includes both Telegram settings if present, along with the sound file. The VPS dashboard shows the bot connection separately from browser push. A camera flag with push enabled goes to Telegram and to any enrolled browser. Leave the browser unpaired for Telegram alone.

* Send `/tone` to receive the custom 3.6-second tone. Save it for notifications and select it in this chat's sound settings. Telegram bots cannot force a tone or override iPhone Focus or Silent Mode.
* Send `/test` or tap the test button and lock the phone. One test is queued for ten seconds later. Tap **Test received** to acknowledge. This confirms a tap by the paired account. It does not identify which device made the tap or prove audio was heard.
* A prolonged low pose triggers one advisory. The pilot groups subsequent posture flags on the same camera until there have been five minutes without another one, even after a tap or camera reconnect. Each observation remains in the short event log. This can combine separate low-posture incidents. The grouping timer is in memory. A service restart can produce another advisory. An accepted Telegram message is never intentionally repeated for the same advisory. Failed submissions can be retried.
* A rapid descent or loss of tracking after a drop overrides a pending advisory immediately. A tap on the old advisory cannot dismiss it. Telegram sends once after a successful submission. A fresh urgent detection after 60 seconds can renew an unacknowledged alert. Tap **I’m checking** to acknowledge it and allow the next urgent detection through immediately. Cameras operate independently. Telegram commands never place calls.
* The server saves pending acknowledgments and failed submissions in encrypted state for up to five minutes. After a restart, accepted messages remain eligible for acknowledgment without a resend. Tests and voice calls are never replayed. A crash during a send or before a tap is saved can cause a duplicate. Failed disk writes or an inaccurate system clock can impair recovery. The standalone Mac receiver uses memory only. Network outages, server downtime, phone settings and Telegram delays can interrupt delivery. Do not depend on this pilot as the only safety measure.

## Family calls

Calls default to off. Contact setup alone never makes a call. The pilot reads the encrypted list from `private/family-contact-list` through the deployment bundle. The dashboard exposes contact roles only. Use the secure intake card or run `python family_calls.py` in a private terminal to validate and encrypt the two numbers locally. The validator checks the Egyptian and Canadian numbering plans, without checking ownership or reachability. The contact file uses the pilot state key. Never include the key, addresses, or phone numbers in the shared archive.

When calling is enabled, a new urgent alert queues the owner’s Telegram message and submits one call each to Contact 1 in Egypt and Contact 2 in Canada in parallel. Neither call waits for Telegram or the other call. [Twilio’s default call rate](https://www.twilio.com/docs/voice/api/call-resource) is one start per second, so phones may ring at different times. Prolonged low posture alone never initiates a family call.

Each answered call plays “Possible fall detected. Check the cameras now.” once and hangs up. No keypad response is needed. Voicemail can receive the message. A completed call does not confirm that anyone heard it. The dashboard shows the latest pair of call statuses. Tapping **I’m checking** stops only the owner’s Telegram reminders.

Repeated urgent flags for a camera with a pending urgent alert do not redial. Each camera has its own pending alert. A submission timeout can occur after a call was accepted, so the service never retries calls automatically. The test button, `/test`, and review-only rules never place calls. There is no SMS or emergency dispatch.

Use a paid voice account that supports both destinations. [Twilio’s trial](https://www.twilio.com/docs/usage/trials) is restricted to the sign-up country. Before activation, confirm recipient consent, the approved spending limit, a stable caller ID that works in both countries, and the actual caller shown on each handset. Check outbound geographic permissions and HTTPS reachability for Twilio. On iPhone, save the calling number as a contact and enable Emergency Bypass for that ringtone if desired. Test end to end under supervision with Silent Mode and Focus before relying on it.

For the approved deployment, the upload script expects owner-only files `private/voice-account-sid`, `private/voice-auth-token`, and `private/voice-from` with the approved Twilio caller ID in international format. The file `private/enable-family-calls` must contain exactly `enabled` to supply credentials and activate calling on the next deployment. Remove this switch and redeploy to disable. No web endpoint enables calls or edits phone numbers. Twilio receives the dialed number, caller ID and spoken prompt. Monitor billing and verify callbacks. Pending events are memory-only and do not survive a service restart.

Run `python deploy/check_voice.py` locally to check account status, caller ID registration and standard outbound permissions for Egypt and Canada. The check makes read-only requests and leaves calling disabled if it was off. It cannot confirm that a given phone will ring.

## Optional iPhone web notifications

On iOS 16.4 or newer, open the HTTPS origin in Safari, choose Share, Add to Home Screen, and launch the saved app. Sign in using the pilot key and choose Enable notifications. Approve the iOS permission prompt. Use Send test, lock the phone and confirm receipt. Push service acceptance alone does not verify delivery. For permission details see [WebKit](https://webkit.org/blog/13878/). The browser test sends no SMS and places no calls.

Select only consented cameras. Start one camera first. Check frame counts and time since last analysis across several 60-second session boundaries, then repeat with every selected camera running together. Check for gaps, backlog and missed movements. The status page separates receiving frames from processing frames. Stop all halts analysis. Revocation or loss of the video source can interrupt coverage. This pilot does not provide redundant monitoring. A VPS outage can interrupt all three alerts.

## Recovery and evaluation

The owner dashboard lists selected cameras separately from the count with an analyzed frame in the previous two seconds. The count says nothing about who was visible or whether a fall was recognized. A frozen, nearly blank or low-contrast image can trigger a warning. These checks run on sparse pixels once per second and never suppress a flag. Image warnings stay on the dashboard. The Telegram channel reports suspected falls and is not an independent outage monitor.

The receiver retries transient discovery failures for saved selections after restart and stops retrying when the owner stops the feeds. A signed camera removal pauses that feed while the server checks current authorization. Other feeds keep running. Full unlink stops all feeds. A decoder failure switches to a normal probe for one retry and then re-enables the configured fast probe. Inference errors reload the model after a bounded delay. Queued frames older than 0.9 seconds are discarded after a stall.

For the measured limitations and repeatable outage, detector and alert tests, see [the robustness report](robustness/REPORT.md) and [replay guide](robustness/REPLAY.md). The authenticated timing endpoint exposes a rolling five minutes of relative analysis times only.

## Verification

The installer runs `python deploy/check_stream.py` on the server before enabling analysis. It uses temporary loopback certificates and a synthetic long token to check that the media library sends the whole token to a trusted endpoint and withholds requests from endpoints with an untrusted issuer or wrong hostname. It contacts no real cameras.

Install requirements-live.txt and pytest in a Python 3.12 environment and run `python -m pytest -q`. The recorded pipeline test uses the UR Fall Detection Dataset sample fall-02, if present. It substitutes Ring endpoints and the final phone delivery. With the wide export present, another test feeds that recording through the four-camera model, checks the alert text at a mock Telegram transport and verifies that calls stay disabled. A separate test encrypts a push and intercepts the outgoing HTTP request. These tests cannot prove live delivery.

The live service uses the original fall rules with a 384 × 224 input to the YOLOv8s pose model. The offline viewer still uses 640 × 640. The slower descent experiment is offline only. Run `python verify_replay.py` with cached 6 Hz test poses to compare each live worker decision to the original held-out results. This tests rule parity on cached poses. It skips live resizing and inference.

## Room setup

Open List cameras and choose Set up a room map. For each camera, use an empty-room still showing the exact camera view. In Draw a room map, outline the top of each bed or sofa. Leave the floor blank to keep the rest of the image eligible for alerts. Only add floor polygons if the full visible floor can be verified. Finish each area and save the JSON file. While the camera is stopped, choose the file under the correct camera and check that Room map saved appears. Only the coordinates are submitted. They persist in encrypted state. Recheck after the camera moves. Each camera runs without a map until you add one.

A furniture outline suppresses prolonged lying only when the estimated shoulder and hip centers are both inside that same outline. If you also add floor polygons, prolonged lying requires the hip to project onto one of them. Incorrect or shifted boundaries can hide a real event. A sustained pose takes eight seconds to flag. Fast drops can trigger review anywhere. Furniture overlap can hide real falls and an incomplete map can suppress alerts. Check both day and night views with consent, including walking with the walker, sitting, bending, transfers, reclining and visitors. Use existing recordings or a consenting adult already safely lying on a clear floor. Never ask anyone to fall. Keep a separate set of recordings for evaluation. Record missed events and false flags per reviewed hour per camera. The original benchmark did not test the room maps.

The dashboard reports completed analyses over the last ten seconds. It warns below 5.5 per second after warmup. This is an operational warning relative to a six-per-second target. No rate threshold guarantees detection. Monitor gaps and reconnections even if this warning is absent.
A walker, occlusion, severe torso tilt or a streaming gap can cause a miss. Repeated urgent flags of the same type on the same camera have a 60-second browser and voice cooldown. A new urgent flag after acknowledgment can notify Telegram again during that cooldown. A posture advisory never downgrades an urgent reminder.

## Four-camera throughput and stream renewal

On a fresh server before starting any cameras, run `POSE_SIZE=wide POSE_THREADS=1 OPENBLAS_NUM_THREADS=1 venv/bin/python capacity.py --cameras 4 --seconds 30` in the installed directory. It exercises the four inference workers with generated 1080p H.264 video. This measures compute capacity. It cannot establish Ring availability or detection accuracy.

Each worker keeps the most recent sampled frame and targets six analyses per second. Check live frame age, average analysis rate, skipped frames and longest gap for each camera across multiple session renewals. Consecutive sessions on one camera never intentionally overlap. For four cameras the service schedules closes 13.75 seconds apart on a 55-second cycle. Each worker reconnects after closing. The fast video probe falls back to normal probing after a failed start. Network stalls can cause additional gaps. A gap over 0.9 seconds resets detection history.

The four-camera pilot uses the small model with one CPU thread per feed. The wide export scored 13 of 15 staged falls and flagged 0 of 20 ordinary clips on the previously reviewed test split. On the development split it flagged 14 of 15 falls and 2 of 20 ordinary clips. These replays analyzed the RGB half of 4:3 research recordings at 6 Hz with no streaming interruptions. The clips were used in engineering decisions. They cannot predict performance in the actual rooms. Lower resolution can obscure small or distant people. Monitor missed falls and false alarms separately in each room.

The test notification includes a random single-use receipt. The phone sends it back only after its browser reports that the notification has been posted. This does not confirm that a human has read it.


## Custom signaling

Each event type can independently use push plus review or review only. You can edit the text for each type up to 140 characters. All three start with push enabled. Custom settings are stored in encrypted state. A test uses a separate fixed message so it cannot be mistaken for a real alert. Unpair removes the optional browser subscription. The Telegram account is configured separately on the server. No second recipient is configured.

## Optional bedside check

The service looks for a root-managed JSON file at `/etc/fall-review-bedside.json` readable by the service group. The file has three fields. The `binding` string comes from `bedside.binding(device_id, room)`. The `crop` and `edge` rectangles follow [the replay guide](robustness/REPLAY.md). Keep this file private. An absent file or a different camera ID or room map leaves the companion off. Recheck calibration if the camera moves. A physical change in angle cannot be detected from the ID alone.

The primary detector still runs on the full frame. A separate thread with lower CPU priority processes a single latest crop, with seven seconds of activity after local motion. It checks for sideways displacement, a change in visible proportions and four seconds near a calibrated edge. At least 13 observations are required. One interruption longer than 0.72 s and no longer than 1.25 s can pause an established candidate. The position and size must agree on return. The interruption is excluded from dwell and at least one further second is required. A longer interruption clears the track. The approach must be visible. This rule cannot confirm contact with the floor.

The owner dashboard shows extra frame, event and error counts. A new installation initially records candidate counts and events only. Use the owner alert settings to toggle **Possible bedside stumble** without changing other alert rules. The signal is separate from ordinary posture reminders and never initiates family calls. To withdraw the extra analysis, remove the calibration file and restart the service during a supervised maintenance window. A restart interrupts monitoring until all camera streams return.


## Investigating a false alarm

Rapid descent checks use the motion of both shoulders and hips. A short, narrow upright silhouette now needs an intermediate observation of shrinking height and falling torso points. The tracker splits sudden transitions to very wide, full-height shapes, particularly over furniture. A clipped starting pose near the upper frame edge may lack a usable reference. A genuine fall toward the lens, a rapid change behind furniture or an interruption that hides the intermediate movement could still be missed. The separate bedside check and prolonged posture rules remain active.

The authenticated status response keeps up to eight recent full-frame flags per feed in memory under `recent_flag_context`. Each records the time, reason, zone, observation count, count on a mapped surface, largest tracking gap, whether the track was lost and current visible track count. It has no person identifiers, video or joint coordinates. A support zone is a geometric estimate. It cannot distinguish a bed from a chair or establish which activity triggered the detector. These diagnostics disappear on restart or feed replacement.
