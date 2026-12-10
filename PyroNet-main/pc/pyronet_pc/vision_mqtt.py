"""PyroNet vision service: runs the fire CNN on the field camera images that arrive over MQTT.

The ESP32-CAM only runs while the field node suspects a fire (or for 5 min on an operator's request).
While it is awake it publishes a JPEG every 2 s on  pyronet/cam/<ID>/jpg . This service scores the
latest image with the deployed int8 model (FireCNN, threshold "recall90") and publishes

    pyronet/vision/<ID>   {"cam":"FIELD","p":0.87,"fire":true,"threshold":0.31,"ts":1765383000}

The central node uses fire=true as corroboration in the event score (S += 15), Node-RED shows it on
the dashboard and passes it to the Watchtower. Its own state is on  pyronet/pc/vision  (retained, LWT).

    python -m pyronet_pc.vision_mqtt                 (from PyroNet-main/pc, broker on this PC)
    python -m pyronet_pc.vision_mqtt --broker 192.168.4.23 --save ../runs/cam
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

from .fire_cnn import FireCNN


class VisionService:
    def __init__(self, broker: str, port: int, min_period: float, save: Path | None):
        self.cnn = FireCNN()
        self.th = self.cnn.threshold_recall90
        self.min_period, self.save = min_period, save
        self.latest: dict[str, bytes] = {}           # newest image per camera (older ones are skipped)
        self.last_run: dict[str, float] = {}
        self.cv = threading.Condition()
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pyronet-vision")
        self.c.will_set("pyronet/pc/vision", json.dumps({"online": False}), qos=1, retain=True)
        self.c.on_connect = self.on_connect
        self.c.on_message = self.on_message
        self.c.reconnect_delay_set(1, 10)
        self.broker, self.port = broker, port

    def on_connect(self, c, userdata, flags, rc, props=None):
        if rc != 0:
            print(f"[VISION] broker refused the connection ({rc})", flush=True)
            return
        c.subscribe("pyronet/cam/+/jpg")
        c.publish("pyronet/pc/vision", json.dumps({"online": True, "model": "FireCNN int8",
                                                    "threshold": self.th}), qos=1, retain=True)
        print(f"[VISION] connected to {self.broker}:{self.port}, waiting for camera images "
              f"(camera only runs when a fire is suspected)", flush=True)

    def on_message(self, c, userdata, m):
        cam = m.topic.split("/")[2]
        with self.cv:
            self.latest[cam] = bytes(m.payload)
            self.cv.notify()

    def worker(self):
        while True:
            with self.cv:
                while not self.latest:
                    self.cv.wait()
                cam, jpg = next(iter(self.latest.items()))
                del self.latest[cam]
            wait = self.min_period - (time.time() - self.last_run.get(cam, 0))
            if wait > 0:
                time.sleep(wait)
            self.last_run[cam] = time.time()
            try:
                p = self.cnn.predict_jpeg(jpg)
            except Exception as e:                    # truncated / corrupt JPEG
                print(f"[VISION] {cam}: image not readable ({e})", flush=True)
                continue
            fire = p >= self.th
            out = {"cam": cam, "p": round(p, 3), "fire": fire, "threshold": round(self.th, 3),
                   "ts": int(time.time()), "bytes": len(jpg)}
            self.c.publish(f"pyronet/vision/{cam}", json.dumps(out), qos=0, retain=False)   # never replayed: a verdict is only valid now
            print(f"[VISION] {cam}: p(fire)={p:.2f} -> {'FIRE/SMOKE' if fire else 'clear'} ({len(jpg)} B)", flush=True)
            if self.save:
                self.save.mkdir(parents=True, exist_ok=True)
                (self.save / f"{cam}_{time.strftime('%Y%m%d_%H%M%S')}_{int(p * 100):02d}.jpg").write_bytes(jpg)

    def run(self):
        threading.Thread(target=self.worker, daemon=True).start()
        while True:
            try:
                self.c.connect(self.broker, self.port, keepalive=30)
                break
            except OSError as e:
                print(f"[VISION] broker {self.broker}:{self.port} not reachable ({e}), retrying in 3 s", flush=True)
                time.sleep(3)
        self.c.loop_forever(retry_first_connection=True)


def main():
    ap = argparse.ArgumentParser(description="PyroNet fire CNN on MQTT camera images")
    ap.add_argument("--broker", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--period", type=float, default=1.0, help="at most one inference per camera every N s")
    ap.add_argument("--save", type=Path, default=None, help="folder to keep every scored image (optional)")
    a = ap.parse_args()
    VisionService(a.broker, a.port, a.period, a.save).run()


if __name__ == "__main__":
    main()
