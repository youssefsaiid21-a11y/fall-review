# Reproducing the wide-model replay

Use Python 3.12 with `requirements-live.txt`, the pinned local `models/pose-wide.onnx` build from [PILOT.md](../PILOT.md), and all 70 public UR Fall Detection Dataset camera 0 videos in `samples/`. See [README.md](../README.md) for the authors, research usage terms and sample setup. After setup, the replays run offline from the project root.

```sh
POSE_THREADS=1 .venv/bin/python robust_pose.py --output robustness/wide-rerun.json
POSE_THREADS=1 .venv/bin/python robust_image.py --output robustness/image-rerun.json
.venv/bin/python -m pytest -q test_robust_pose.py
```

The first pass samples the right-hand RGB half at 6 Hz and uses the 384 × 224 CPU export. Further passes reuse derived pose data under `samples/wide6/` when the clip, model, preprocessing module, software versions and transformation match. The JSON reports identify the source dataset, model, detector and worker by SHA-256. Compare those hashes before interpreting a rerun. The scripts use the local source versions. Reproducing a historical baseline requires those earlier detector and worker versions.

## Reading a report

Both splits were seen before. The odd development and even held-out splits each contain 15 staged fall clips and 20 everyday activity clips. Any flag anywhere in a clip counts. Each replay starts with a fresh, unmapped `Feed` and uses its actual `process` method with cached poses and a local callback. No camera or notification service is involved. Clip-level flags cannot establish time from onset, real-room accuracy, alert delivery or a long-run false alarm rate.

- In a wide replay, each perturbation runs separately. Jitter adds a seeded delay of up to 100 ms to each sample timestamp. The dropped-frame and 3 Hz trials sweep every sampling offset. Pose loss empties three consecutive detections every five seconds while keeping the frames. A blackout removes frames for five seconds every 55 seconds, using all 55 integer-second offsets.
- The clips are short. Most blackout offsets miss the clip. Compare `affected_flagged` with `affected` for trials where any input changed. These are clip overlaps, not verified overlaps with a fall. Phase sweeps reuse the same clips and do not add independent evidence.
- `no_pose` counts trials without usable landmarks, including `no_frames` trials. They remain in the denominator. Silence in these trials supplies no evidence of successful monitoring. `lost_flags` and `new_flags` compare each trial with its own clean clip.
- An image replay runs inference again at the same timestamps. One simulation converts the frame to gray, scales intensity to 35% and applies JPEG quality 30. The other downsizes to 96 × 72, applies a 5 × 5 Gaussian blur with sigma 1, then restores 320 × 240. These are fixed stress tests. Actual camera exposure, infrared illumination and network video compression can behave differently.

## Development-only brightness check

Run `POSE_THREADS=1 .venv/bin/python -m robustness.luminance` to reproduce `luminance-development.json`. The experiment uses only the 35 odd clips. It compares the original RGB frames and the dim monochrome JPEG simulation with and without a fixed 2.5× lift. A frame qualifies when its average luminance is at most 70, its 95th luminance percentile is at most 110 and the average difference between the brightest and darkest color channels per pixel is at most 5. If the 95th and 5th luminance percentiles differ by less than 20, the script records low contrast and skips the lift. These thresholds use an 8-bit scale.

The lift triggered on all 1,223 dim frames and none of the original frames. Both dim conditions flagged the same 3 of 15 falls and zero of 20 everyday clips. This result gives no reason to add the adjustment to the worker. The experiment stopped before trying it on even clips.

## Extra controls and timing

Run these commands from the project root with the pinned model and public samples in place.

```sh
POSE_THREADS=1 .venv/bin/python -m robustness.controls
.venv/bin/python -m robustness.chart
.venv/bin/python -m pytest -q test_*.py
.venv/bin/python -m robustness.timing
.venv/bin/python -m robustness.timing --input robustness/followup-input.json --output robustness/followup-result.json
.venv/bin/python -m robustness.posture
```

The additional controls isolate full-brightness grayscale and color JPEG quality 30. The chart reads the control and image reports. The timing commands use both anonymous traces shipped with the assessment and replay measured gaps. The posture command supplies synthetic horizontal landmarks at each follow-up analysis timestamp. It measures first flags over 60 evenly spaced starts per camera and separately counts all flags for a single pose spanning the full trace. Its synthetic floor, bed and intermittent invisibility scenarios use no camera footage. To reproduce the slower descent comparison, run `detector.analyze(sequence, extended=True)` and `detector.analyze(sequence)` on each odd clip returned by `robust_pose.extract()` and `robust_image.transformed()` for the two degradation functions. Compare whether each list of events is nonempty. No credentials are needed for offline checks.

For a **new live window**, use the authorized Mac with its private owner key and Hetzner hostname. Wait until all four feeds are running. Pick new output filenames to preserve previous runs.

```sh
.venv/bin/python assess_live.py --seconds 300 --output private/window.json --timing private/timing.json
.venv/bin/python -m robustness.timing --input private/timing.json --output private/timing-report.json
.venv/bin/python -m robustness.posture --input private/timing.json --output private/posture-report.json
```

The observer polls authenticated status approximately once a second. A stale poll means that the latest completed analysis used a frame received over two seconds earlier, or that no frame was yet analyzed. This includes reconnects. It does not include the time a frame spent upstream before the service received it. Failed HTTPS polls are counted separately. The process maximum is cumulative from service start. A timing snapshot contains up to 300 seconds of relative timestamps for analyzed frames, indexed by camera order, with no camera names or images.

The gap replay places each clip at 60 evenly spaced starts that fit between the first and last timestamps for each camera. It removes samples strictly inside each observed inter-analysis gap longer than 900 ms. Exposure estimates for one- and three-second windows include the leading and trailing edges. Gap replay omits these edges because their actual lengths are unknown. Results assume regular 6 Hz inference outside the gaps. They isolate one mechanism and cannot forecast clinical outcomes.

The normal tests simulate network failures, providers, delivery, restarts and state writes. They require neither a real Telegram send nor Twilio credit. Live checks only read service health, apart from signing in to the owner API. No household footage goes into the research cache.

## Notification and duration checks

Run `.venv/bin/python -m robustness.dwell` with the included follow-up trace. The sweep checks the deployed eight-second behavior against the live worker and then varies only the required observation time. Run `.venv/bin/python -m pytest -q test_dwell.py test_alert_balance.py test_bed_filter.py` for synthetic duration, delivery, escalation, furniture and gap regressions. The fixtures contain invented geometry. The deployed maps and the household imagery are excluded from the bundle.

## Private Ring recording replay

Use the signed-in deployment with the pilot's existing pinned host key and local SSH identity. On the authorized Mac, give the exact camera name from the selected four, an ISO 8601 start with numeric UTC offset, and a duration of 1–120 seconds. Request only the short window relevant to a known incident. This example uses placeholders.

```sh
ulimit -c 0
.venv/bin/python -m robustness.recording "$CAMERA" "$START_WITH_OFFSET" 40
```

The helper asks [Ring for an existing MP4](https://developer.amazon.com/docs/ring/api-documentation.html) with audio disabled. It uses the current Ring access token on the server without refreshing, modifying state, stopping streams or enabling alerts. The camera must be a unique match among the selected IDs. The first request authenticates to Ring. The signed media redirect uses a separate unauthenticated request restricted to the expected HTTPS download hosts. A different media host, invalid response, missing recording or clip over 96 MiB stops the run. A 416 response may mean there is no stored video at that time. A partial response may omit the event. Inspect the actual start, duration and decoded span before interpreting results.

Video returns over the pinned SSH connection. The replay runs the wide pose model locally, with an in-process event collector as its only output channel. No video, audio or landmarks are written as files. The output contains timing, sample counts and flag types. Keep it private. Four sampling offsets at 6 Hz share predictions from the same decoded frames. They measure timing sensitivity within a recording. The pre-calibration scenario uses the earlier stationary tilt rule and no furniture outlines. The intermediate scenario assumes that only the first support outline was present. Interpret that scenario only when the room’s calibration history is known.

A motion or posture flag counts only if it corresponds to the incident in question. Establish the time of the fall independently and check onset, first flag and recovery. A partial recording, missing view or unrelated flag cannot demonstrate success. Timings use recorded video timestamps. Actual streaming gaps, processing backlog and notification delivery are separate failure modes. Keep known calibration clips separate from a later set of untouched incidents and ordinary activity.

## Partial visibility beside furniture

The replay helpers in `robustness/bedside.py` run offline. The optional companion in `bedside.py` runs in the service only for a bound camera. It needs a fixed camera. Use two manually checked rectangles, both specified as (left, top, right, bottom) with coordinates between zero and one. The crop is relative to the full image. The edge is relative to the crop and covers the expected center of a partially visible person beside the bed. Change both if the camera moves. Keep the private geometry out of the bundle.

```python
from robustness.bedside import replay_active, replay_crop
from vision import Pose

model = Pose(wide=True)
current = replay_active(video_bytes, model, crop, edge)
historical = replay_crop(video_bytes, model, crop, edge, phases=4)
```

The active replay applies the motion gate and current tracker and reports sample counts and candidate timestamps. It omits queue pressure, throttling and dispatch. The historical replay omits the gate and uses the original 0.45 second tolerance with pauses disabled. Each historical output is the time of the first candidate in the source recording, or None. An optional start_seconds skips inference before that time. Score any earlier event separately. Check the entire video for earlier false alarms before reporting an incident detection. Compare with the unmodified worker using the same timestamps and room geometry in `robustness.recording`. No callback sends alerts in these tests.

The crop gives the pose model more detail around the obstruction. The experiment looks for one tall figure moving rapidly sideways, becoming shorter and wider in the image and remaining near the edge for four seconds. It uses a visible shoulder and bounding box because hips can disappear. It cannot infer contact with the floor. Voluntarily leaning on the bed can resemble this motion. Several people, a shift in viewpoint, a lost approach or an interruption can prevent detection.

Use `gap_sweep` with timestamped cropped poses to remove consecutive samples at each possible starting point in a chosen interval. The default maximum step is 0.45 seconds. The optional tolerate_two_drops experiment increases this to 0.55 seconds. Neither setting should be taken as independent validation. Run the synthetic tests with `.venv/bin/python -m pytest -q test_bedside.py test_recording.py`.
