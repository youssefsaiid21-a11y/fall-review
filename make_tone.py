"""Render an original two-part, rising notification sound for a Telegram chat."""

from pathlib import Path

import av
import numpy as np

RATE = 44100
OUT = Path("fall-alert.mp3")


def render():
    audio = np.zeros(round(3.6 * RATE))
    for start in (0.05, 1.81):
        for offset, hz, duration, gain in (
            (0, 740, 0.31, 0.85),
            (0.23, 988, 0.32, 0.9),
            (0.46, 1319, 0.55, 0.74),
            (0.91, 988, 0.61, 0.80),
        ):
            t = np.arange(int(duration * RATE)) / RATE
            env = (1 - np.exp(-t / 0.007)) * np.exp(-t * 4.2)
            env *= np.minimum(1, (duration - t) / 0.08)
            phase = 2 * np.pi * hz * t
            sound = np.sin(phase) + 0.18 * np.sin(phase * 2) + 0.08 * np.sin(phase * 3)
            i = round((start + offset) * RATE)
            audio[i : i + t.size] += sound * env * gain
    audio = (0.72 * audio / np.max(np.abs(audio))).astype("float32")
    with av.open(str(OUT), mode="w") as container:
        container.metadata["title"] = "Fall alert"
        stream = container.add_stream("libmp3lame", rate=RATE)
        stream.cctx.layout = "mono"
        stream.cctx.bit_rate = 128000
        frame = av.AudioFrame.from_ndarray(audio[None, :], format="fltp", layout="mono")
        frame.sample_rate = RATE
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    with av.open(str(OUT)) as container:
        frames = [f.to_ndarray() for f in container.decode(audio=0)]
    data = np.concatenate(frames, axis=1)
    duration = data.shape[1] / RATE
    assert duration < 5 and OUT.stat().st_size < 300000 and 0.1 < abs(data).max() < 1
    print(round(duration, 2), "seconds,", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    render()
