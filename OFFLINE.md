# Fall review prototype

This is a recorded-video experiment. It flags moments for human review. No messages are sent. A recording with no flags can still contain a fall. Keep existing care arrangements in place.

## Run one clip

Python 3.12 and a CPU are sufficient for offline analysis. For a fresh checkout run the following from the project folder.

```sh
uv venv --python 3.12
uv pip install -r requirements-live.txt pytest
.venv/bin/python vision.py
.venv/bin/python -m pytest -q test_*.py
```

Use a constant-frame-rate recording from a single fixed camera with at least six frames per second. Only use footage with the permission of those recorded. Keep private files in the ignored private directory. The detector reads the recording without writing images. Treat times, filenames, room maps and outputs as private too.

```sh
.venv/bin/python main.py private/clip.mp4
.venv/bin/python main.py private/clip.mp4 --room private/room.json
```

Open calibrate.html locally to draw floor and furniture areas on a still frame. It exports normalized image coordinates to room.json. Use one map per fixed view. Review edge cases beside furniture both with and without the map. A shoulder and hip projected onto a bed may belong to someone on the floor behind it. A marked area gives only a two-dimensional estimate of support.

## What a flag means

The CPU worker runs a pretrained [YOLOv8s pose export](https://huggingface.co/Xenova/yolov8s-pose) through ONNX Runtime at six samples per second of recorded video. The model page lists AGPL-3.0. The downloader verifies a pinned SHA-256. Fall rules are hand-coded. The model was not trained on this family's footage.

* **rapid_descent** requires a burst of downward motion, shoulder and hip descent, a change of posture and a subsequent observation. An event projected onto furniture receives ordinary review.
* **lost_after_descent** means the pose disappeared after several observations of rapid descent. This may indicate occlusion or a pose estimation error. A single missed sample can trigger this low-certainty flag, which counts in the benchmark.
* **persistent_low_pose** requires about eight seconds in a horizontal-looking posture. With a map the hip must project into the floor and the torso must not appear supported. Without a map the system cannot distinguish a sofa from the floor.

Time is in seconds from the start of the recording. A track is a short-lived number, not a person's identity. All people can produce flags. The tracker matches boxes across frames and can switch identities when people overlap. It uses visible hips and shoulders without requiring ankles. If both hips or both shoulders become hidden, the pose may be unusable. A walker can cause this. The detector can also miss a slow slide that ends sitting upright or a fall toward the camera. Track loss can produce duplicate incidents. Both review levels require human judgment.

## Evaluate in the actual rooms

With consent, begin with routine footage during the day and at night. Include walking with the walker, bending, prayer, sitting quickly, getting into bed, resting on the sofa and visits where people cross paths. Check that the relevant floor is visible. Use genuine historical events only if already available. Do not ask anyone to fall. A consenting, capable helper already lying safely on a mat can test the persistent-pose path independently.

Review whole clips before scoring, including intervals without flags. Record each target's start and last acceptable flag time, in seconds. Include long clips without falls. Use separate days to tune and to test. For example, save the following as private/manifest.json with paths relative to that file.

```json
[
  {"clip":"walker.mp4","room":"room.json","windows":[]},
  {"clip":"already_down.mp4","room":"room.json","windows":[[0,15]]}
]
```

```sh
.venv/bin/python evaluate.py private/manifest.json > private/results.json
```

A flag can match one target. Timing uses recorded video time, excluding compute and delivery. For overlapping people manually verify whose movement triggered the flag. The false flag rate uses the duration of reviewed negative recordings with at least one usable pose. A wholly unusable negative clip is counted separately. Check coverage manually because empty rooms or partial pose loss can make the rate look better. Monitor missed events, duplicate flags and delay by room, lighting and activity. Clip-level accuracy does not estimate monthly false calls.

## Cloud batch job

The Dockerfile stages only the code and model needed for a single clip. Fetch the model with vision.py before building. On a Docker host with access to the input files, run the following.

```sh
docker build -t fall-review:pilot .
docker run --rm --network none --read-only -v "$PWD/private:/input:ro" fall-review:pilot /input/clip.mp4 --room /input/room.json
```

For a private cloud batch worker, mount the input read-only at /input, give UID 10001 read access and capture stdout privately. The model is included in the build so the job needs no outbound access. Do not publish private footage or build it into the image. The worker processes one complete recording per process. It does not retain track history across clips. Verify throughput on the chosen instance before considering live use. No cloud resources have been provisioned.

## Reproduce the research comparison

[UR Fall Detection Dataset](https://fenix.ur.edu.pl/mkepski/ds/uf.html), camera 0. Bogdan Kwolek and Michal Kepski, “Human fall detection on embedded platform using depth maps and wireless accelerometer,” Computer Methods and Programs in Biomedicine 117(3), 489–501, 2014. The authors specify noncommercial academic use and [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Keep the research samples separate from deployment. The detector uses no training on these videos. Its thresholds were tuned on the odd clips.

```sh
.venv/bin/python fetch_samples.py
.venv/bin/python cache_poses.py
.venv/bin/python benchmark.py dev > development.json
.venv/bin/python benchmark.py test > held-out.json
```

The download script uses curl. The cache script extracts only the RGB half of the paired videos. Clear the samples/rgb6 cache before rerunning with another model or sampling scheme. Each split has 15 staged fall clips and 20 daily activity clips. The even clips were reserved for testing. Subjects and rooms can overlap across the two splits. A clip counts as flagged if any review event occurs anywhere in it. This does not validate timing, identity, night vision, floor calibration, performance around a walker or detection of people already down. The clips are short and the fall frequency is artificially high.

## Historical results and experimental follow-up

These results predate the latest rules. See the [current decision comparison](robustness/DECISIONS.md) for the newer replay.

The frozen baseline flagged 12 of 15 held-out fall clips, including 9 rapid descent flags and 3 uncertain track losses. It missed fall-04, fall-08 and fall-30. It flagged 0 of 20 everyday clips, roughly 153 seconds of negative footage. See held-out.json for every clip. These results are too limited for claims about household safety or long-term false alarm rates.

After inspecting the misses, I added an optional rule for slower descents. It looks for a sustained horizontal posture and a substantial change in shoulder height, hip height and body width relative to the last upright view. Run the following to replay it.

```sh
.venv/bin/python benchmark.py test --extended > replay.json
.venv/bin/python main.py private/clip.mp4 --room private/room.json --extended
.venv/bin/python evaluate.py private/manifest.json --extended
```

The replay flagged 14 of the same 15 falls and 0 of the same 20 daily activities. This is an exploratory result on previously seen data. The remaining miss, fall-30, lost usable pose landmarks before the rule could confirm the descent. Compare both versions on fresh recordings before choosing which to use. The default remains the original baseline.

## Open the local viewer

Run `.venv/bin/python viewer.py` and open http://127.0.0.1:8765/ on the same Mac. Use the original 127.0.0.1 address. To populate the five research examples, run the research download step above. Their cached pose estimates are reused when available. Play, scrub or select a flag to inspect the pose. The alternate slower descent rule can be switched on for comparison.

Choose **Analyze an MP4** to review a trusted local camera export with permission. Use a single fixed view, 6–120 fps, up to 60 seconds, 4K and 64 MB. The local Python process uses a temporary copy during the request and removes it on normal completion. The browser holds sampled frames for playback. Close the tab after reviewing private material. Analysis uses no audio or room map. Use the command line for calibrated results.

This viewer binds only to loopback. It is a local research tool with no user authentication. Keep it off the public internet. Live cloud access requires a separate authenticated ingest integration.
