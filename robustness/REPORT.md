# Four-camera fall detection pilot
**18 December 2026 • Engineering assessment • Supplementary monitoring only**

**Keep human check-ins in place while testing the pilot.** Four selected cameras are linked, Telegram is enabled for the owner, and automatic family calls are off. The detector can miss a fall even when all four cameras are streaming. Two views now have furniture outlines. None has a verified floor map. The largest outstanding risks are image quality, gaps during renewal, and hidden body landmarks. There is no validated accuracy or false-alarm rate for this household.

## Replaying the original Ring recordings

**19 December 2026, local time.** The historical video endpoint returned both requested windows as complete recordings. I ran the same wide pose model and detector code as the deployed worker. I used the owner's prior identification of the two activities as false alarms. Neither was a confirmed fall. Four sampling offsets at six frames per second test sensitivity to timing within each recording. They do not provide eight independent examples.

|Recording|Earlier stationary rule, no outlines|Earlier rule, bed only|Current rule and outlines|
|---|---:|---:|---:|
|Bed, 62 seconds|4 of 4 flagged|0 of 4|0 of 4|
|Chair, 37 seconds|4 of 4 flagged|4 of 4|0 of 4|

All earlier flags were for prolonged posture. The bed replay first flagged between 22.1 and 34.2 seconds into the clip. The chair replay first flagged between 12.2 and 12.6 seconds in. The chair comparison changed both the tilt rule and the chair outline. It cannot isolate their contributions. At least one usable pose was present in every sample. This cannot establish identity, real-time delivery or uninterrupted visibility during the original stream. The model, room settings and live service were left unchanged in this replay.

[Replay comparison](history.html) · [How to repeat a private replay](REPLAY.md#private-ring-recording-replay)

## Preventing repeated messages

[Explore reminder timing](alerts.html)

The family reported that a chair and routine tasks such as folding clothes had triggered unwanted notifications. After the bed update there was **one** prolonged-posture event at 21:45:49 UTC. The old configuration repeated an unacknowledged Telegram message every 30 seconds for up to five minutes. This can explain several notifications from one flag. It does not confirm which messages the phone displayed.

The updated configuration sends one posture advisory per camera until there is a five-minute break in posture flags. The event list retains individual flags. A faster descent or loss of tracking after a drop takes priority over an advisory, has a fresh acknowledgment button and can still repeat until acknowledged. A lower-priority observation cannot overwrite it. Family calls remain disabled. Posture alone cannot initiate calls. In an offline replay with a mock transport, seven flags at the earlier observed offsets plus another after a simulated reconnect produced one message. An immediate escalation, stale acknowledgment, delivery retry, account separation and restart recovery were tested separately.

**Tradeoff.** A second low posture on the same camera can be grouped with the first, including a slow fall with no rapid motion. A different camera can flag the same person independently. The grouping timer lives in memory and can reset during a service restart. A delivery timeout can lead to a duplicate if Telegram already accepted the first request. Silence is never proof that someone is safe.

I added the confirmed chair as a separate support surface. Five synthetic positions on the chair were repeated after a gap. All ten posture flags were filtered. Six positions at or across the edge and two spanning the gap between the seat and bed all retained their flags in both sessions. The stationary posture test now checks torso tilt in either direction. This avoids interpreting a steep forward bend as horizontal solely because the shoulders are below the hips. A person who remains tilted after a fall may also be missed. The faster motion rules are unchanged. A 32.9-second sample after the chair alert produced no qualifying horizontal position before the change, so that later sample was inconclusive. The historical replay above tested the actual alert window. No household video is in the evaluation files.

### Choosing the observation time

Using four measured timing traces, I tested 240 starts with ideal horizontal landmarks. These simulated positions were always visible whenever a frame arrived. A model error or occlusion makes this optimistic. Repeated offsets are dependent. The first observation starts the timer, so ten seconds of observed posture can take more than ten seconds after the actual onset.

|Required observation|Flags by 10 seconds|Flags by 15 seconds|Flags before 30 seconds|
|---|---:|---:|---:|
|6 s|208|230|239|
|8 s|190|212|239|
|10 s|0|193|237|
|12 s|0|174|237|
|15 s|0|0|220|

I kept the existing eight-second threshold. Six seconds flagged a benign eight-second example. Fifteen seconds missed 19 more starts by the 30-second deadline than eight seconds. This supports improving the handling of furniture, posture and repeated messages first. It does not establish an optimal threshold in this home. [Duration sweep](dwell.json)

## Follow-up on a bed alert

The owner confirmed that the person was resting on a bed. The affected feed produced seven prolonged-posture flags between 21:33:05 and 21:37:50 UTC. There were no rapid-descent flags in this sequence. These could be repeated observations of one situation. A tracker reset can produce a new event and Telegram can repeat reminders for one pending incident. Event counts do not tell us how many messages were seen.

I traced bed surfaces from two live views. For the bed calibration I added only the furniture boundaries, leaving the rest of each view eligible for prolonged-posture alerts. Both estimated torso points, the centers of the visible shoulders and hips, must lie on the same marked surface for this exemption. A rapid drop can still flag anywhere. The wording for later prolonged-posture alerts makes the uncertainty explicit.

The initial 25.5-second sample taken after the alerts could not reproduce the error. The subsequent historical replay above recovered the original interval. I used the camera angles for calibration. The pose model was unchanged.

**Tests using the two installed boundaries** supplied synthetic landmarks at 10 resting positions and 14 positions near or crossing the edges. Each ran twice with a long interruption between sessions. Before calibration the detector flagged 20 of 20 resting trials. After calibration it flagged zero. All 28 edge trials flagged in both versions. These tests bypass the vision model. Camera movement, perspective, blankets, an armchair near an edge and errors in estimating hidden joints can cause new mistakes. A person on the floor projected onto a marked bed can be missed. Verify the outlines in daylight and at night. Check again after moving furniture or a camera. [Bed tests](beds.html)

## What the cameras can miss

The live worker uses YOLOv8s pose with a 384 × 224 input and hand-written motion and posture rules. The offline replay used its actual processing code, six samples per second and no room maps. It covered the same 70 short, previously reviewed public URFD clips in each condition. A clip counted as flagged if **any** rule fired at any point. That can overstate useful detection. The test group contains only about 153 seconds of everyday activity. A zero in that column cannot establish a low monthly false-alarm rate.

| Condition | Test falls flagged | Test everyday clips flagged | Development falls flagged | Development everyday clips flagged |
|---|---:|---:|---:|---:|
| Original color | 13/15 | 0/20 | 14/15 | 2/20 |
| Full brightness grayscale | 9/15 | 0/20 | 6/15 | 1/20 |
| Color JPEG quality 30 | 8/15 | 0/20 | 8/15 | 1/20 |
| Downsampled and blurred | 5/15 | 0/20 | 6/15 | 0/20 |
| Dim grayscale JPEG | 3/15 | 0/20 | 3/15 | 0/20 |

[Compare the clips](visibility.html) · [Image results](image-current.json) · [Grayscale and compression controls](controls.json)

The simulations used the 4:3 RGB halves of research clips. Actual camera height, room geometry, clothing, infrared illumination, walker use and compression may all differ. Color loss and compression each caused misses on their own. We cannot separate the contribution of dimming in the combined test. A fixed 2.5× brightness increase recovered zero additional development falls. That change was rejected.

On the clean test set, fall-08 and fall-12 were missed. The original development false flags were adl-33 and adl-39. Dropping to three analyses per second flagged only 16 of 30 fall replays over two sampling offsets and falsely flagged one of 40 everyday replays. A five-second blackout every 55 seconds flagged 641 of 825 fall replays overall, but just **20 of 110** when any sample of the short clip fell in a blackout. Forty of those 110 lost every frame. These offsets reuse the same clips. They are not independent falls, and a clip overlap does not necessarily cover the fall itself.

## Measured service coverage

Before furniture calibration, two four-minute observations were taken at different times with the same four selected feeds. The comparison is descriptive. Network conditions, room activity and timing varied. A stale check means the last analyzed frame was over two seconds old or unavailable. Ages are rounded to a tenth of a second by the service. Frame ages use the time the service received a frame. They exclude any upstream lag. Sampling roughly once a second can understate the full gap. The earlier process recorded an interval of up to 19.05 seconds between analyses since it started.

|Camera slot|Before analyses/s|After analyses/s|Before stale checks|After stale checks|Oldest observed age before|Oldest observed age after|
|---|---:|---:|---:|---:|---:|---:|
|1|4.44|4.84|14.1%|7.6%|18.8 s|5.5 s|
|2|4.80|5.29|9.5%|5.9%|7.5 s|5.2 s|
|3|5.09|5.38|9.1%|6.3%|6.5 s|5.6 s|
|4|5.51|5.54|3.3%|2.5%|4.7 s|3.6 s|

**Before** at 21:13:01 UTC over 240.8 seconds. 87/964 camera checks were stale (9.0%). At least two feeds were stale on 8/241 polls. The Telegram poller reported online on 241/241 polls. There were 0 unavailable HTTPS checks.

**After** at 21:24:29 UTC over 240.3 seconds. 53/952 camera checks were stale (5.6%). At least two feeds were stale on 0/238 polls. The Telegram poller reported online on 238/238 polls. There were 0 unavailable HTTPS checks. One view warning appeared on one poll. No inference or dispatch failures were counted in this window. That does not verify message delivery.

[Before](before.json) · [After](after.json)

### What the gaps mean

The timing trace spans 255.0 seconds since the new readers started, including startup. The percentages below are the fraction of possible one- or three-second windows with no analyzed frame at all, assuming the window starts uniformly in that trace. They say nothing about visibility, true fall likelihood or end-to-end latency.

|Slot|Longest interval between analyses|Empty 1 s windows|Empty 3 s windows|Test fall flags lost to measured gaps|
|---|---:|---:|---:|---:|
|1|5.90 s|10.7%|6.0%|97 of 780|
|2|5.63 s|8.4%|4.1%|96 of 780|
|3|5.50 s|8.7%|4.8%|79 of 780|
|4|3.93 s|4.7%|0.8%|57 of 780|

The gap-only replay flagged 2,791 of 3,600 test fall placements, against 3,120 using the same clips without gaps. Among placements where a measured gap removed at least one sample, 80 of 477 were flagged. 130 placements were entirely unobserved. Each of the 15 falls was reused at 60 time offsets per camera. This is an illustration of sensitivity to timing. It does not score real falls in this home.

[Anonymous timing trace](timing-input.json) · [Replay results](timing-result.json)

A second five-minute trace partially overlapped this first trace and captured a longer interruption on slot 3. **The longest interval between analyses in that trace was 8.18 seconds.** A later health check reported a cumulative maximum of 10.41 seconds on slot 2. The same replay flagged 2,785 of 3,600 placements, with 185 entirely unobserved. These traces share samples and should be read separately. [Follow-up trace](followup-input.json) · [Follow-up replay](followup-result.json)

The service renews each camera separately on a 55-second cycle. [Ring documents a 60-second stream limit for line-powered cameras](https://developer.amazon.com/docs/ring/api-documentation.html). No parallel connection is deliberately made to the same camera. The other cameras may face different rooms and cannot be assumed to cover a missing view. A person who remains horizontal after reconnection may still trigger the prolonged-posture rule, but the eight-second timer restarts after a long gap.

### If someone is already lying down

I replayed the five-minute follow-up timestamps with synthetic landmarks for a person lying horizontally on the floor. The model was bypassed so the detector saw a perfect pose at every available sample. The experiment began at 60 different offsets per camera and stopped at the first flag or 30 seconds. Of 240 starts, 190 flagged by 10 seconds, 212 by 15 seconds and 239 within 30 seconds. The latest observed flag was at 29.3 seconds. Processing and phone delivery would add time. These timings do not include failures of the pose model.

Across each full five-minute trace, removing the pose for one second every six seconds prevented every prolonged-pose flag. In another simulation, a continuously visible person resting on a bed generated six flags per camera with no map, because reconnects reset the tracker. A correctly drawn synthetic furniture map suppressed all of these resting flags and kept all the floor flags. These are detector events. The notification system may combine them. Neither the geometry nor the body positions came from this home.

**Priority for reducing false alarms** is to verify each room map, including the strip of floor beside the bed or sofa. An overly broad furniture boundary could hide a real fall. Two furniture boundaries were subsequently added, as described at the top of the report. [Synthetic posture results](posture.json)

## Iterations and decisions

| Failure or experiment | Change and retest |
|---|---|
| Unexpected detector exception | Previously stopped that feed indefinitely. Model reload now retries with bounded delay and drops stale queued frames. Offline recovery passed. |
| Startup during an outage | Previously required manual restart. Retries now restore reachable saved cameras without adding new ones. A manual stop invalidates outstanding discovery. |
| Permission removal | One removal previously stopped every feed. The affected feed pauses while access is checked. Remaining cameras continue. Full unlink stops all readers, including when disk writes fail. |
| Old worker or malformed input | Retired callbacks cannot report for a replacement camera. Invalid frame headers are rejected, malformed rows isolated and invalid keypoints ignored. |
| Corrupted or frozen image | Owner dashboard warns about repeated pixels, near-black or near-white images and low contrast. These are heuristics. A static scene can look frozen and an obstruction can go unnoticed. They do not disable detection. |
| Camera startup failed once | Faster probing could remain disabled for the rest of the process. A fallback retry now returns to the configured mode once it succeeds. |
| Missed second alert | An acknowledged incident could suppress another Telegram alert for 60 seconds. A new urgent flag can notify the owner again. Existing duplicate controls remain for browser push and calls. |
| Slow or failed Telegram send | Independent camera sends, bounded retries, rate-limit delays and acknowledgment isolation. Pending reminders can resume from encrypted storage for the same recipient and Ring account within the original five minutes. Restoring them never replays calls or tests. |
| Optional slower descent rule | Left disabled. It added no development clip flags on the wide model at 6 Hz in original, blurred or dim grayscale conditions. |
| Clearing movement history after a short pose gap | Rejected. It reduced the previously reviewed test flags from 315 to 298 of 450 repeated missing-pose trials with no false-alert reduction. Some motion across occlusion remains ambiguous. |

The accepted changes preserved the original unmapped staged replay counts. They improve failure handling. The experiments did not establish better real-room sensitivity. The project suite passed 180 tests with one FastAPI test-client deprecation warning. The macOS research replays also emitted a duplicate FFmpeg class warning from OpenCV and PyAV. They completed successfully. The deployed service runs on Linux. Provider failures were simulated locally. No deliberate camera outage, real family call or test Telegram message was used in this evaluation. Each live update involved a brief service restart. No family calls were placed. Counts of completed analyses use the receiver clock and cannot measure upstream buffering or prove notification receipt.

## Remaining risks and priorities

1. **Blind spots and nighttime visibility.** Check each camera against consented day and night footage, including the area immediately beside furniture. Include ordinary walking with a walker, visitors crossing, bending, prayer, transfers, kneeling and resting. Do not stage a dangerous fall. Review quiet periods and known historical incidents as well as alarms.
2. **Furniture and posture.** A bed or sofa can resemble a floor without calibration. A fall ending seated, a slow slide, a fall toward the camera or obscured hips can be missed. Anyone in view can trigger an alert. Map empty-room floor and support areas, verify camera position after changes and evaluate on separate days before relying on those maps.
3. **No independent alarm for silence.** Coverage and view warnings appear on the owner dashboard. A failed VPS, internet connection, Ring authorization, Telegram account or silent phone can leave the family unaware. Keep a separate check-in method. Acknowledgment confirms only a tap. A crash during delivery, clock error or failed state write can still cause late, missing or duplicate reminders.
4. **Escalation is unverified.** Family calling remains off. Validate recipients, availability, phone settings and an Egypt-based response plan before activation. Repeated flags across cameras may represent the same event. A completed call could reach voicemail.
5. **Evidence is limited.** Measure missed events, time to alert, false alerts per reviewed camera-hour and time without usable video on independent footage from the actual rooms. Include sustained operation, day/night transitions, a token refresh, server reboot and a real owner-approved notification test. A few minutes of observation cannot establish continuous availability.

The pilot service processes video in memory. Ring recording settings are separate. The evaluation retained relative analysis timings, aggregate counters and public research results. The two private furniture outlines are excluded from the shareable files. No household imagery, phone numbers, tokens or camera names are in this report. [Reproduction guide](REPLAY.md) · [Pilot setup](../PILOT.md)
