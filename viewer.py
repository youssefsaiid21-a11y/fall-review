"""Loopback-only recording review app. Run from this project with python viewer.py."""

import base64
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

from detector import analyze
from vision import Pose, frames

ROOT = Path(__file__).resolve().parent
ADDRESS = "127.0.0.1:8765"
SAMPLES = {"fall-02", "fall-04", "fall-18", "fall-30", "adl-02"}
LOCK = threading.Lock()
MODEL = None


def preview(image):
    h, w = image.shape[:2]
    if max(h, w) > 640:
        ratio = 640 / max(h, w)
        image = cv2.resize(image, (round(w * ratio), round(h * ratio)))
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise ValueError("Invalid frame")
    return base64.b64encode(buf).decode("ascii")


def review(path, name=None):
    global MODEL
    cached = None
    if name:
        cache = ROOT / "samples" / "rgb6" / (name + ".json")
        if cache.is_file():
            cached = json.loads(cache.read_text())
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if (
            not 6 <= fps <= 120
            or not 0 < n <= fps * 60
            or cap.get(3) * cap.get(4) > 4096 * 2160
        ):
            raise ValueError(
                "Use an MP4 up to 60 seconds, 4K or smaller, at 6–120 fps."
            )
    finally:
        cap.release()
    if cached is None and MODEL is None:
        MODEL = Pose()
    images = []

    def infer(frame):
        if name:
            frame = frame[:, frame.shape[1] // 2 :]
        if len(images) >= 360:
            raise ValueError("Recording exceeds 60 seconds.")
        images.append(preview(frame))
        return cached[len(images) - 1]["people"] if cached is not None else MODEL(frame)

    data = list(frames(path, infer, rate=6))
    if name:
        for f in data:
            f["size"][0] //= 2
    return {
        "baseline": analyze(data),
        "extended": analyze(data, extended=True),
        "frames": data,
        "images": images,
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_data(self, body, kind="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error_json(self, msg, status=400):
        self.send_data(json.dumps({"error": msg}).encode(), status=status)

    def do_GET(self):
        if self.headers.get("Host") != ADDRESS:
            return self.error_json("Loopback access only", 403)
        if self.path in ("/", "/calibrate.html"):
            return self.send_data(
                (
                    ROOT / ("viewer.html" if self.path == "/" else "calibrate.html")
                ).read_bytes(),
                "text/html",
            )
        name = self.path.removeprefix("/sample/")
        if name not in SAMPLES:
            return self.error_json("Unknown recording", 404)
        self.run_review(ROOT / "samples" / (name + ".mp4"), name)

    def do_POST(self):
        if (
            self.path != "/review"
            or self.headers.get("Host") != ADDRESS
            or self.headers.get("Origin") != "http://" + ADDRESS
            or self.headers.get("X-Review") != "clip"
        ):
            return self.error_json("Local viewer only", 403)
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or not 12 <= int(length) <= 64 * 1024**2:
            return self.error_json("Choose one MP4 up to 64 MB.", 413)
        raw = self.rfile.read(int(length))
        if len(raw) != int(length) or raw[4:8] != b"ftyp":
            return self.error_json("Please choose a standard MP4 recording.")
        with tempfile.NamedTemporaryFile(suffix=".mp4") as f:
            f.write(raw)
            f.flush()
            self.run_review(Path(f.name))

    def run_review(self, path, name=None):
        if not LOCK.acquire(blocking=False):
            return self.error_json(
                "Another clip is still processing. Retry shortly.", 409
            )
        try:
            if not path.is_file():
                return self.error_json(
                    "Sample unavailable. Run fetch_samples.py or choose your own recording.",
                    404,
                )
            try:
                data = review(path, name)
            except ValueError as exc:
                return self.error_json(str(exc))
            except (OSError, RuntimeError, cv2.error, IndexError):
                return self.error_json(
                    "Could not analyze video. Check model setup and MP4 compatibility.",
                    500,
                )
            self.send_data(json.dumps(data).encode())
        finally:
            LOCK.release()


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
        print("Local recording review at http://" + ADDRESS, flush=True)
        server.serve_forever()
