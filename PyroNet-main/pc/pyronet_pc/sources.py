"""Where the data comes from: the field node over USB, a recorded log, or a built-in simulator; and
where the camera frames come from: the ESP32-CAM over Wi-Fi or a folder of images."""
from __future__ import annotations

import glob
import math
import os
import queue
import threading
import time
import urllib.request

import numpy as np

from . import config as C


def parse_line(line: str):
    """One serial line of the field node -> ("raw", dict) | ("feat", dict) | ("log", str)."""
    line = line.strip()
    if line.startswith("RAW,"):
        p = line.split(",")
        try:
            v = [float(x) for x in p[2:]]
            return "raw", dict(ms=int(p[1]), mq=v[0:4], bme_t=v[4], bme_rh=v[5], hpa=v[6], dht_t=v[7], dht_rh=v[8],
                               flame=v[9] if len(v) > 9 else 0.0)    # older logs have no flame column
        except (ValueError, IndexError):
            return "log", line
    if line.startswith("FEAT,"):
        p = line.split(",")
        try:
            return "feat", dict(ms=int(p[1]), calibrating=int(p[2]), cues=int(p[3]), level=int(p[4]),
                                features=[float(x) for x in p[5:5 + len(C.FEATURES)]])
        except (ValueError, IndexError):
            return "log", line
    return "log", line


class SerialSource:
    """Field node on a USB port. Every line is also written to a log file for later replay."""

    def __init__(self, port: str, baud: int = 115200, log_path: str | None = None):
        import serial
        self.ser = serial.Serial(port, baud, timeout=1)
        self.log = open(log_path, "a", encoding="utf-8") if log_path else None

    def __iter__(self):
        while True:
            raw = self.ser.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").rstrip()
            if self.log:
                self.log.write(line + "\n")
                self.log.flush()
            yield parse_line(line)


class ReplaySource:
    """A serial log written by the pipeline (logs/serial_*.txt) or any text file of RAW / FEAT lines."""

    def __init__(self, path: str, speed: float = 0.0):
        self.path, self.speed = path, speed

    def __iter__(self):
        last_ms = None
        with open(self.path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                kind, data = parse_line(line)
                if kind == "raw" and self.speed > 0:
                    if last_ms is not None:
                        time.sleep(max(0.0, (data["ms"] - last_ms) / 1000.0 / self.speed))
                    last_ms = data["ms"]
                yield kind, data


class Simulator:
    """Synthetic field node producing RAW lines, for testing without hardware.

    Scenarios (5 min of clean air first, then the event):
      clean     nothing happens
      smoulder  slow rise of all MQ channels, strong CO, +4 degC, humidity drop (smouldering litter)
      flame     fast rise of all channels, CO, +8 degC
      lighter   butane: MQ-2 and MQ-5 only, no CO, no heat
      alcohol   ethanol: MQ-2 strong, MQ-5 moderate, no CO, no heat
    """
    BASE = np.array([420.0, 380.0, 510.0, 230.0])
    EVENT = {"clean": (0, 0, 0, 0, 0, 0), "smoulder": (180, 60, 140, 160, 4.0, 600),
             "flame": (350, 90, 260, 220, 8.0, 120), "lighter": (300, 20, 240, 5, 0.0, 30),
             "alcohol": (380, 15, 120, 10, 0.0, 60)}

    def __init__(self, scenario: str = "smoulder", speed: float = 10.0, duration_s: int = 1500, seed: int = 0):
        if scenario not in self.EVENT:
            raise ValueError(f"scenario must be one of {list(self.EVENT)}")
        self.scenario, self.speed, self.duration = scenario, speed, duration_s
        self.rng = np.random.default_rng(seed)

    def __iter__(self):
        d2, d4, d5, d7, heat, ramp = self.EVENT[self.scenario]
        amp = np.array([d2, d4, d5, d7], float)
        onset = 300.0
        t0 = C.WARMUP_MS                                     # the simulated node is already warm
        drift = np.zeros(4)
        for k in range(int(self.duration / C.SENSOR_PERIOD_S)):
            t = k * C.SENSOR_PERIOD_S
            drift += self.rng.normal(0, 0.3, 4)
            x = 0.0 if t < onset or ramp == 0 else min(1.0, (t - onset) / ramp)
            gas = self.BASE + drift + amp * x + self.rng.normal(0, 4, 4)
            temp = 24 + heat * x + self.rng.normal(0, 0.05)
            rh = 48 - 6 * x * (heat > 0) + self.rng.normal(0, 0.3)
            line = (f"RAW,{t0 + int(t * 1000)},{gas[0]:.1f},{gas[1]:.1f},{gas[2]:.1f},{gas[3]:.1f},"
                    f"{temp:.2f},{rh:.1f},1012.0,{temp - 0.4:.1f},{rh + 2:.0f}")
            yield parse_line(line)
            if self.speed > 0:
                time.sleep(C.SENSOR_PERIOD_S / self.speed)


# ---------------------------------------------------------------------------------------- cameras
class HttpCamera:
    """ESP32-CAM running firmware/cam_side: GET http://<ip>/capture returns one JPEG."""

    def __init__(self, url: str, timeout: float = 5.0):
        url = url.rstrip("/")
        self.url = url if url.endswith("/capture") else url + "/capture"
        self.timeout = timeout

    def grab(self) -> bytes | None:
        try:
            with urllib.request.urlopen(self.url, timeout=self.timeout) as r:
                return r.read()
        except OSError:
            return None


class FolderCamera:
    """Plays the JPEG / PNG images of a folder in name order, in a loop (tests, demos)."""

    def __init__(self, folder: str):
        self.files = sorted(p for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True)
                            if p.lower().endswith((".jpg", ".jpeg", ".png")))
        if not self.files:
            raise ValueError(f"no images in {folder}")
        self.i = 0

    def grab(self) -> bytes:
        from io import BytesIO
        from PIL import Image
        path = self.files[self.i % len(self.files)]
        self.i += 1
        buf = BytesIO()
        Image.open(path).convert("RGB").save(buf, "JPEG", quality=90)
        return buf.getvalue()


class CameraThread(threading.Thread):
    """Grabs a frame every `period` seconds and runs the CNN on it, outside the sensor loop."""

    def __init__(self, camera, cnn, period: float = 2.0):
        super().__init__(daemon=True)
        self.camera, self.cnn, self.period = camera, cnn, period
        self.latest = queue.Queue(maxsize=1)
        self.last_jpeg = None
        self.last_p = None
        self.errors = 0

    def run(self):
        while True:
            jpeg = self.camera.grab()
            if jpeg:
                try:
                    p = self.cnn.predict_jpeg(jpeg) if self.cnn else None
                    self.last_jpeg, self.last_p = jpeg, p
                    if self.latest.full():
                        self.latest.get_nowait()
                    self.latest.put_nowait((time.time(), p))
                except Exception:
                    self.errors += 1
            else:
                self.errors += 1
            time.sleep(self.period)

    def poll(self):
        """Latest (time, p_fire) produced since the last call, or None."""
        try:
            return self.latest.get_nowait()
        except queue.Empty:
            return None
