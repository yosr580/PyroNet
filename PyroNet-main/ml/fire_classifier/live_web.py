# Author: Oussama Ben Henia — 2026
"""Browser interface for a live webcam test of a trained PyroNet int8 model (development tool).

A local HTTP server (standard library, bound to 127.0.0.1 only) serves
live_web/index.html and runs the full-int8 TFLite model. The page reads the
webcam in the browser, posts JPEG frames to /predict and draws the scores.

Preprocessing matches train.py exactly (function `plain`): the whole frame is
squashed to 128x128 with antialiasing, then to 96x96, scaled to [-1, 1] and
quantised with the model's input scale and zero point. The only extra step is
the browser's JPEG encoding of the frame (quality 0.92).

A laptop webcam is not the ESP32-CAM and indoor scenes are far from the
training data, so this checks the pipeline; it does not measure accuracy.

With --esp32 http://<camera-ip>, the server fetches frames from the
ESP32-CAM's /capture endpoint (Espressif CameraWebServer example) instead of
the browser webcam, so the page shows and labels frames from the real sensor.
Only that fixed URL is ever fetched; the page cannot choose another one.

Labelling: the Clear / Smoke / Fire buttons (keys 1, 2, 3) save the current
frame with the true label given by the person watching, the model's scores
and the camera ID to data/raw/live_captures/<camera>/<YYYYMMDD>/. These are
the site frames for per-camera thresholds and fine-tuning;
ml/data_tools/build_dataset.py reads them (source "live-captures").

Routes: GET /  (page), GET /info (model, thresholds, frame source),
        GET /esp32frame (only with --esp32), POST /predict (JPEG body),
        POST /snapshot (JPEG body, ?fire=&smoke= query) -> <run>/live_snapshots/,
        POST /label (JPEG body, ?label=clear|smoke|fire&camera=&fire=&smoke=) -> data/raw/live_captures/.

Usage (repository root, Windows):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/fire_classifier/live_web.py [--run RUN_DIR] [--esp32 URL] [--port 8765] [--no-browser]
Without --run, the deployed model (ml/fire_classifier/deployed/deployed.json) is
used, or the newest non-smoke run with a pyronet_int8.tflite if none is deployed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
import numpy as np
import tensorflow as tf

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "ml" / "fire_classifier" / "runs"
PAGE = Path(__file__).resolve().parent / "live_web" / "index.html"
IMG, CACHE = 96, 128  # must match train.py
MAX_BODY = 8 * 1024 * 1024
OPERA_GX = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Opera GX" / "opera.exe"
DEPLOYED = Path(__file__).resolve().parent / "deployed" / "deployed.json"
CAPTURES = Path(os.environ.get("PYRONET_CAPTURES", ROOT / "data" / "raw" / "live_captures"))
# True label chosen by the person watching -> (fire, smoke); -1 = not stated.
# "fire" leaves smoke unstated: flames usually come with some smoke.
LABELS = {"clear": (0, 0), "smoke": (0, 1), "fire": (1, -1)}
CAMERA_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def default_run() -> Path:
    if DEPLOYED.exists():
        run = ROOT / json.loads(DEPLOYED.read_text(encoding="utf-8"))["run_path"]
        if (run / "pyronet_int8.tflite").exists():
            return run
        print(f"deployed run {run} not found, using the newest run", flush=True)
    return newest_run()


def save_label(data: bytes, q: dict, model_run: str, device: str) -> Path:
    """Write one labelled frame (JPEG + JSON side file). Raises ValueError on bad input."""
    label = q.get("label", [""])[0]
    camera = q.get("camera", [""])[0]
    if label not in LABELS:
        raise ValueError(f"label must be one of {sorted(LABELS)}")
    if not CAMERA_ID.match(camera):
        raise ValueError("camera ID: 1-40 characters, letters, digits, '-' or '_'")
    tf.io.decode_jpeg(data, channels=3)  # refuse anything that is not a JPEG before writing it
    now = time.time()
    folder = CAPTURES / camera / time.strftime("%Y%m%d", time.localtime(now))
    folder.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
    fire, smoke = LABELS[label]
    side = {"camera": camera, "device": device, "label": label, "fire": fire, "smoke": smoke,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), "model_run": model_run,
            "scores": {k: float(q[k][0]) for k in ("fire", "smoke") if k in q}}
    (folder / f"{stem}.jpg").write_bytes(data)
    (folder / f"{stem}.json").write_text(json.dumps(side), encoding="utf-8")
    return folder / f"{stem}.jpg"


def newest_run() -> Path:
    # Run folders are <date>-<time>[-smoke][-tag]; "-smoke" marks a pipeline check, not a real model.
    runs = [p.parent for p in RUNS.glob("*/pyronet_int8.tflite") if "-smoke" not in p.parent.name]
    if not runs:
        raise SystemExit(f"no run with pyronet_int8.tflite under {RUNS}")
    return max(runs, key=lambda r: r.name)


class Model:
    def __init__(self, run: Path):
        self.run = run
        self.metrics = json.loads((run / "metrics.json").read_text(encoding="utf-8"))
        self.it = tf.lite.Interpreter(model_path=str(run / "pyronet_int8.tflite"))
        self.it.allocate_tensors()
        self.d, self.o = self.it.get_input_details()[0], self.it.get_output_details()[0]
        self.lock = threading.Lock()  # one interpreter, many request threads

    def info(self) -> dict:
        m = self.metrics
        return {
            "run": self.run.name,
            "data": m.get("data"),
            "thresholds": {k: m["thresholds_from_val_int8"][k]["best_f1"] for k in ("fire", "smoke")},
            "recall90": {k: m["thresholds_from_val_int8"][k]["recall90"] for k in ("fire", "smoke")},
            "test_auc_int8": {k: m["test_int8"][k]["auc"] for k in ("fire", "smoke")},
            "tflite_bytes": m["tflite"]["bytes"],
        }

    def predict(self, jpeg: bytes) -> dict:
        t0 = time.perf_counter()
        img = tf.io.decode_jpeg(jpeg, channels=3)
        x = tf.cast(tf.image.resize(img, (CACHE, CACHE), antialias=True), tf.uint8)  # the cache step
        x = tf.image.resize(x, (IMG, IMG), antialias=True)  # plain()
        x = (tf.cast(x, tf.float32) / 127.5 - 1.0).numpy()
        si, zi = self.d["quantization"]
        so, zo = self.o["quantization"]
        q = np.clip(np.round(x / si + zi), -128, 127).astype(np.int8)[None]
        with self.lock:
            self.it.set_tensor(self.d["index"], q)
            self.it.invoke()
            out = self.it.get_tensor(self.o["index"])[0]
        p = (out.astype(np.float32) - zo) * so
        return {"fire": round(float(p[0]), 4), "smoke": round(float(p[1]), 4),
                "ms": round((time.perf_counter() - t0) * 1000, 1)}


def make_handler(model: Model, esp32: str | None = None):
    capture_url = esp32.rstrip("/") + "/capture" if esp32 else None
    device = "esp32" if esp32 else "webcam"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet: one line per request would flood the console
            pass

        def send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.send(code, json.dumps(obj).encode(), "application/json")

        def body(self) -> bytes | None:
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0 or n > MAX_BODY:
                self.send_json({"error": f"body size {n} outside 1..{MAX_BODY}"}, 413)
                return None
            return self.rfile.read(n)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/info":
                self.send_json(dict(model.info(), source=device, esp32=esp32))
            elif path == "/esp32frame" and capture_url:
                try:
                    with urllib.request.urlopen(capture_url, timeout=5) as r:
                        data = r.read(MAX_BODY + 1)
                    if len(data) > MAX_BODY:
                        raise ValueError("frame larger than MAX_BODY")
                    self.send(200, data, "image/jpeg")
                except Exception as e:  # camera offline, Wi-Fi drop: tell the page, keep serving
                    self.send_json({"error": f"ESP32-CAM {capture_url}: {type(e).__name__}: {e}"}, 502)
            else:
                self.send_json({"error": "not found"}, 404)

        def do_POST(self):
            url = urlparse(self.path)
            data = self.body()
            if data is None:
                return
            try:
                if url.path == "/predict":
                    self.send_json(model.predict(data))
                elif url.path == "/snapshot":
                    q = parse_qs(url.query)
                    snap = model.run / "live_snapshots"
                    snap.mkdir(exist_ok=True)
                    stem = time.strftime("%Y%m%d-%H%M%S")
                    (snap / f"{stem}.jpg").write_bytes(data)
                    scores = {k: float(q[k][0]) for k in ("fire", "smoke") if k in q}
                    (snap / f"{stem}.json").write_text(json.dumps(scores), encoding="utf-8")
                    self.send_json({"saved": str((snap / f"{stem}.jpg").relative_to(ROOT))})
                elif url.path == "/label":
                    p = save_label(data, parse_qs(url.query), model.run.name, device)
                    shown = p.relative_to(ROOT) if p.is_relative_to(ROOT) else p
                    self.send_json({"saved": shown.as_posix()})
                else:
                    self.send_json({"error": "not found"}, 404)
            except Exception as e:  # bad JPEG, disk error: report it to the page
                self.send_json({"error": f"{type(e).__name__}: {e}"}, 400)

    return Handler


def open_browser(url: str) -> None:
    # Browser work on this machine uses Opera GX; fall back to the default browser.
    if OPERA_GX.exists():
        subprocess.Popen([str(OPERA_GX), url])
    else:
        webbrowser.open(url)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path, default=None)
    ap.add_argument("--esp32", default=None, help="ESP32-CAM base URL, e.g. http://192.168.1.50 (frames from /capture)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if a.esp32 and not re.match(r"^https?://[^/\s]+/?$", a.esp32):
        raise SystemExit("--esp32 must be a base URL such as http://192.168.1.50")
    model = Model((a.run if a.run else default_run()).resolve())
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(model, a.esp32))
    url = f"http://127.0.0.1:{a.port}/"
    src = f"ESP32-CAM {a.esp32}" if a.esp32 else "browser webcam"
    print(f"PyroNet live: {url}  model {model.run.name}  frames: {src}  (Ctrl+C or close this window to stop)", flush=True)
    if not a.no_browser:
        open_browser(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
