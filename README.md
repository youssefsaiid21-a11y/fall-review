# Fall Review

My family wanted a heads up if someone fell at home. We already had Ring cameras, so I wanted to see how far I could get with those and a CPU.

Someone sitting down quickly can look a lot like a fall. So can bending over to make the bed. I use YOLO to find people in each frame, then track how they move in Python. You can mark the beds, chairs and visible floor for each camera too.

[Download the demo](demo.html) and open it locally to see a simulated alert. On Telegram you can tap a button to let everyone know you're checking. Calls are optional and off by default.

Anyone in view can trigger an alert. It can also miss a fall if furniture blocks the camera or the stream cuts out, we still check in with each other.

## Try it with a recording

- Use Python 3.12 and [uv](https://docs.astral.sh/uv/).
- Put a short video you have permission to use in `private/clip.mp4`.
- These commands run locally. You don't need a Ring account for this part.

```sh
uv venv --python 3.12
uv pip install -r requirements-live.txt pytest
.venv/bin/python vision.py
.venv/bin/python main.py private/clip.mp4
.venv/bin/python -m pytest -q test_*.py
```

- The output lists timestamps to check. An empty list doesn’t guarantee everyone was safe.
- Add `--extended` to try the experimental rules on a recording. They don't change live alerts.
- Keep videos, room maps, phone numbers and keys in the ignored `private/` folder.

## What I've tested

- On 70 clips from the [UR Fall Detection Dataset](https://fenix.ur.edu.pl/mkepski/ds/uf.html), the default rules caught 27 of 30 staged falls and flagged 2 of 40 everyday activities.
- The experimental rules caught all 30 and flagged none of the 40 at six frames per second. I used those clips to tune the rules, so I wouldn't expect a perfect result in a new room.
- At three frames per second, the experimental rules missed 18 of 60 fall replays. [Here's how to repeat the comparison](robustness/DECISIONS.md).

## Where to look

- [Offline guide](OFFLINE.md) for room maps, the viewer and scoring your own clips.
- [Pilot setup](PILOT.md) for Ring, hosting and alerts.
- [Decision rules](detector.py) and the [extra bedside check](bedside.py).
- [Model details and research credits](OFFLINE.md#reproduce-the-research-comparison). Camera footage, credentials and model weights stay out of the repo.
