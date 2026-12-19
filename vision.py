"""Stream video frames through a pinned YOLOv8 pose export. No images retained."""

import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

import cv2
import numpy as np
import onnxruntime as ort

MODEL = Path(__file__).resolve().parent / "models/pose.onnx"
URL = "https://huggingface.co/Xenova/yolov8s-pose/resolve/9dd2818a340ad6682eb38c9d99b6c67dc054da4b/onnx/model.onnx"
SHA = "5c92815cc509a9ccb6a817f4c2816de800092964319ad179a2751eda6df35d83"
WIDE_SHA = "a9ae78d565cdbe16aab6efbec4a95962de5d2f3916a47f41be89c0f0de9ab3ef"


def check_model(download=False, nano=False, wide=False):
    model, url, checksum = MODEL, URL, SHA
    if wide:
        if nano or download:
            raise ValueError("Build the wide model locally with deploy/build_wide.py")
        model, checksum = MODEL.with_name("pose-wide.onnx"), WIDE_SHA
    if nano:
        model = MODEL.with_name("pose-nano.onnx")
        url = "https://huggingface.co/Xenova/yolov8n-pose/resolve/da4224085e2f6ce4c9ff9b670e28765194619db2/onnx/model.onnx"
        checksum = "04f6d2416266f2aba6c5ba8b26de33ed9eba3279f972ac02e33f9f1366547586"

    if download and not model.exists():
        model.parent.mkdir(exist_ok=True)
        with urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError("Model download failed SHA256 check")
        model.write_bytes(data)
    if hashlib.sha256(model.read_bytes()).hexdigest() != checksum:
        raise ValueError("Unexpected model checksum")

    return model


class Pose:
    def __init__(self, nano=False, wide=False):
        path = check_model(nano=nano, wide=wide)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("POSE_THREADS", "4"))
        self.session = ort.InferenceSession(
            str(path), opts, providers=["CPUExecutionProvider"]
        )
        spec = self.session.get_inputs()[0]
        self.input = spec.name
        self.height, self.width = spec.shape[-2:]

    def __call__(self, frame):
        h, w = frame.shape[:2]
        scale = min(self.width / w, self.height / h)
        rw, rh = round(w * scale), round(h * scale)
        x, y = (self.width - rw) // 2, (self.height - rh) // 2
        image = np.full((self.height, self.width, 3), 114, dtype=np.uint8)
        image[y : y + rh, x : x + rw] = cv2.resize(frame, (rw, rh))
        tensor = (
            np.ascontiguousarray(
                image[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32
            )
            / 255
        )
        rows = self.session.run(None, {self.input: tensor})[0][0].T
        rows = rows[rows[:, 4] >= 0.25]
        boxes = rows[:, :4].copy()
        boxes[:, :2] -= boxes[:, 2:] / 2
        result = []
        for i in np.asarray(
            cv2.dnn.NMSBoxes(boxes.tolist(), rows[:, 4].tolist(), 0.25, 0.5)
        ).flatten():
            box = boxes[i]
            box[:2] -= (x, y)
            box /= scale
            joints = rows[i, 5:].reshape(17, 3).copy()
            joints[:, :2] = (joints[:, :2] - (x, y)) / scale
            result.append(
                {
                    "box": box.round(2).tolist(),
                    "score": float(rows[i, 4]),
                    "joints": joints.round(3).tolist(),
                }
            )
        return result


def frames(path, model, rate=10):
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not (0 < fps < 1000):
            raise ValueError(f"Cannot open video or missing frame rate: {path}")
        n, due = 0, 0
        while cap.grab():
            t = n / fps
            n += 1
            if t + 1e-7 < due:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                raise ValueError(f"Undecodable frame {n}")
            h, w = frame.shape[:2]
            yield {"t": round(t, 5), "size": [w, h], "people": model(frame)}
            due += 1 / min(rate, fps)
        if n == 0 or n + 1 < cap.get(cv2.CAP_PROP_FRAME_COUNT):
            raise ValueError(f"Empty or truncated recording: {path}")
    finally:
        cap.release()


if __name__ == "__main__":
    import sys

    check_model(download=True, nano="--nano" in sys.argv)
