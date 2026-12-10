"""The PC pipeline: sensor lines in, features, three models, fusion, state for the dashboard, logs."""
from __future__ import annotations

import csv
import json
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config as C
from .danger_model import DangerModel
from .features import NodeFeatures
from .fusion import Fusion
from .gas_model import GasModel

CUE_BITS = {"gas": 1, "co": 2, "heat": 4, "cam": 8, "drift": 16, "flame": 32}


class Pipeline:
    def __init__(self, ffmc=90.0, fwi=30.0, wind=20.0, cnn=None, camera_thread=None,
                 log_dir: Path = C.ROOT / "logs", baseline_samples=None):
        self.gas = GasModel()
        self.danger = DangerModel()
        self.cnn, self.cam = cnn, camera_thread
        cam_thr = cnn.threshold_recall90 if cnn else 1.1
        self.fusion = Fusion(self.gas.threshold, cam_thr)
        self.nf = NodeFeatures(baseline_samples=baseline_samples)
        self.weather = self.danger.from_weather(ffmc, fwi, wind)
        self.raw_seen = False
        self.lock = threading.Lock()
        self.history = deque(maxlen=450)              # 15 min of 2 s cycles
        self.alerts = deque(maxlen=20)
        self.state = dict(status="waiting for data", level_name="SENTINEL", level=0)
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_path = log_dir / f"decisions_{stamp}.csv"
        self.log = open(self.log_path, "w", newline="", encoding="utf-8")
        self.writer = csv.writer(self.log)
        self.writer.writerow(["time", "node_ms", "calibrating", *C.FEATURES, "p_gas", "p_cam", "p_danger",
                              "cues", "level", "event_score"])

    def set_weather(self, ffmc, fwi, wind):
        with self.lock:
            self.weather = self.danger.from_weather(ffmc, fwi, wind)

    # ------------------------------------------------------------------ one event from the source
    def handle(self, kind: str, data):
        if self.cam:
            got = self.cam.poll()
            if got:
                self.fusion.camera(got[1])
        if kind == "raw":
            self.raw_seen = True
            f = self.nf.update(data["ms"], data["mq"], data["bme_t"], data["bme_rh"], data["dht_t"], data["dht_rh"],
                               data.get("flame", 0.0))
            cues = self.nf.cues()
            cues["flame"] = self.nf.s.flame_on        # after calibration, muted while the sensor is blinded
            n_gas = int(self.nf.s.cue[:3].sum())
            self._decide(data["ms"], self.nf.calibrating, f, cues, n_gas,
                         raw=dict(mq=data["mq"], temp=self.nf.s.temp, rh=self.nf.s.rh))
        elif kind == "feat":
            if self.raw_seen:                          # the PC computes its own features: compare only
                with self.lock:
                    pc = self.state.get("features")
                    if pc is not None and not data["calibrating"]:
                        self.state["node_vs_pc_max_diff"] = float(np.max(np.abs(np.array(data["features"]) - np.array(pc))))
                return
            cues = {k: bool(data["cues"] & b) for k, b in CUE_BITS.items()}
            self._decide(data["ms"], bool(data["calibrating"]), np.array(data["features"], np.float32), cues,
                         int(cues["gas"]), raw=None)
        else:
            if data.startswith("[CAL] ") and len(data.split()) > 1:
                self.nf.node_event(data.split()[1])    # follow the node's calibration steps
            if data.startswith(("[CAL]", "[FLAME]", "[CAM]", "[LORA]", "[BME", "[MODEL]")):
                with self.lock:
                    self.state["last_node_message"] = data

    def _decide(self, ms, calibrating, f, cues, n_gas, raw):
        with self.lock:
            p_danger = self.weather["p_fire_day"]
            if calibrating:
                p_gas = 0.0
                d = dict(level=0, level_name="SENTINEL", new_fire=False, cues=[], s_node=0.0,
                         event_score=round(C.W_DANGER * p_danger, 1))
                status = "calibrating (warm-up and 60 s clean-air baseline)"
            else:
                p_gas = float(self.gas.predict(f)[0])
                d = self.fusion.step(p_gas, cues, n_gas, p_danger)
                status = "running"
            if d["new_fire"]:
                self.alerts.appendleft(dict(time=datetime.now().strftime("%H:%M:%S"), event_score=d["event_score"],
                                            cues=d["cues"], p_gas=round(p_gas, 3)))
                print(f"\n*** FIRE DETECTED  cues {d['cues']}  P(gas)={p_gas:.2f}  event score {d['event_score']}\n", flush=True)
            p_cam = self.fusion.cam_p
            self.history.append(dict(t=time.time(), p_gas=p_gas, p_cam=p_cam, level=d["level"]))
            self.state.update(status=status, node_ms=ms, calibrating=calibrating, features=[float(v) for v in f],
                              p_gas=p_gas, gas_threshold=self.gas.threshold, p_cam=p_cam,
                              cam_threshold=self.fusion.cam_threshold, weather=self.weather, raw=raw, **d)
            self.writer.writerow([datetime.now().isoformat(timespec="seconds"), ms, int(calibrating),
                                  *[f"{v:.4f}" for v in f], f"{p_gas:.4f}", "" if p_cam is None else f"{p_cam:.4f}",
                                  f"{p_danger:.4f}", "|".join(d["cues"]), d["level_name"], d["event_score"]])
            self.log.flush()

    def snapshot(self) -> dict:
        with self.lock:
            s = dict(self.state)
            s["history"] = [dict(p_gas=round(h["p_gas"], 3), p_cam=None if h["p_cam"] is None else round(h["p_cam"], 3),
                                 level=h["level"]) for h in self.history]
            s["alerts"] = list(self.alerts)
            s["camera"] = self.cam is not None
            s["log_file"] = str(self.log_path)
            return json.loads(json.dumps(s, default=float))
