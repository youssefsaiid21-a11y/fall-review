"""Local load test with the public research recordings only."""

import threading
import time

import cv2

from live_worker import Feed


class Demo:
    def access(self):
        return "offline"


def main():
    clips = []
    for path in ("fall-02", "adl-02"):
        cap = cv2.VideoCapture("samples/" + path + ".mp4")
        frames = []
        while cap.grab():
            if (int(cap.get(cv2.CAP_PROP_POS_FRAMES)) - 1) % 5:
                continue
            ok, frame = cap.retrieve()
            if ok:
                frames.append(frame[:, 320:].copy())
        cap.release()
        if not frames:
            raise ValueError("Run fetch_samples.py first")
        clips.append(frames)
    done = [threading.Event(), threading.Event()]

    def read(camera, token, stop):
        i = int(camera)
        if done[i].is_set():
            return
        began = time.monotonic()
        for j in range(120):
            if stop.is_set():
                return
            time.sleep(max(0, began + j / 6 - time.monotonic()))
            yield time.monotonic(), clips[i][j % len(clips[i])]
        done[i].set()

    events = []
    feeds = [
        Feed(
            Demo(), str(i), "Replay " + str(i), lambda *a: events.append(a), reader=read
        )
        for i in range(2)
    ]
    for f in feeds:
        f.start()
    for finish in done:
        if not finish.wait(60):
            raise TimeoutError("Replay worker failed")
    time.sleep(0.5)
    for f in feeds:
        print(f.summary())
        f.stop.set()
    print(events)
    for f in feeds:
        for th in f.threads:
            th.join(timeout=2)


if __name__ == "__main__":
    main()
