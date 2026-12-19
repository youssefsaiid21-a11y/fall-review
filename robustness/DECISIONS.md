# How the fall rules were tested

- Both versions use the same cached YOLOv8s poses from the wide CPU model. Only the decision rules change.
- The default column uses the rules used by the live pilot. The experimental column uses `--extended` offline.
- Each replay starts with no history. We count a clip once if it produces any flag. This measures whether a flag occurred somewhere in the clip. It doesn't establish who fell, the exact timing or whether a message arrived.
- The test uses camera 0 of the UR Fall Detection Dataset without room maps. See the [dataset credits](../OFFLINE.md#reproduce-the-research-comparison).

| Replay | Default fall flags | Experimental fall flags | Default flags on ordinary activity | Experimental flags on ordinary activity |
|---|---:|---:|---:|---:|
| Six frames per second | 27/30 | 30/30 | 2/40 | 0/40 |
| Three frames per second, both starting offsets | 35/60 | 42/60 | 1/80 | 1/80 |
| Randomly drop 20% of samples, ten runs per clip | 214/300 | 248/300 | 10/400 | 0/400 |

## What changed

- The earlier experimental rule looks for a slower drop followed by a broad, sustained low posture. That caught two missed falls in the original replay.
- A new rule looks for shoulders and hips dropping faster over consecutive observations before the track disappears. It needs two missing observations and rejects a final pose on marked furniture.
- A second change asks for another nearby observation when a narrow, tilted posture is the only evidence left after a rapid movement.
- A person kneeling quickly and then disappearing from view can still look like a fall. Waiting for confirmation can miss a fall if the camera loses sight of the person.

## Repeat it

Run the README setup first. The wide model builder needs the original pose model and a pinned version of ONNX.

```sh
uv pip install onnx==1.20.1
.venv/bin/python deploy/build_wide.py
.venv/bin/python fetch_samples.py
.venv/bin/python -m robustness.decisions
```

The first run builds the local pose cache. The comparison uses the same frame schedules for both versions. Each random run drops samples independently with probability 0.2. The experiment reuses the same 70 clips, including the clips used to choose the rules. A separate set of unseen recordings is needed before changing the live default.
