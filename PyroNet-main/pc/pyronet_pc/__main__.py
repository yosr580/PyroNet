"""PyroNet PC pipeline.

    python -m pyronet_pc --serial COM5 --camera http://192.168.4.200
    python -m pyronet_pc --simulate smoulder
    python -m pyronet_pc --replay logs/serial_20261209_101500.txt

Run from the `pc` folder (or install it with `pip install -e pc`). Open http://127.0.0.1:8080.
"""
from __future__ import annotations

import argparse
import sys
import time
import webbrowser
from datetime import datetime

from . import config as C
from .dashboard import serve
from .pipeline import Pipeline
from .sources import CameraThread, FolderCamera, HttpCamera, ReplaySource, SerialSource, Simulator


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pyronet_pc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--serial", metavar="PORT", help="field node USB port (COM5, /dev/ttyUSB0)")
    src.add_argument("--simulate", choices=list(Simulator.EVENT), help="synthetic field node, no hardware")
    src.add_argument("--replay", metavar="FILE", help="serial log recorded by a previous run")
    ap.add_argument("--camera", metavar="URL", help="ESP32-CAM address (field camera: http://192.168.4.200)")
    ap.add_argument("--camera-folder", metavar="DIR", help="folder of images instead of a live camera")
    ap.add_argument("--camera-period", type=float, default=2.0, help="seconds between camera frames")
    ap.add_argument("--camera-id", default="FIELD", help="name used when saving labelled frames")
    ap.add_argument("--ffmc", type=float, default=90.0)
    ap.add_argument("--fwi", type=float, default=30.0)
    ap.add_argument("--wind", type=float, default=20.0, help="km/h")
    ap.add_argument("--speed", type=float, default=10.0, help="simulation / replay speed-up (0 = as fast as possible)")
    ap.add_argument("--port", type=int, default=8080, help="dashboard port")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)

    cnn = cam = None
    if a.camera or a.camera_folder:
        from .fire_cnn import FireCNN
        cnn = FireCNN()
        cam = CameraThread(HttpCamera(a.camera) if a.camera else FolderCamera(a.camera_folder), cnn, a.camera_period)
        cam.start()
        print(f"[CNN] fire classifier loaded, alarm at P >= {cnn.threshold_recall90} on {C.CNN_FRAMES_FOR_ALARM} frames")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    (C.ROOT / "logs").mkdir(exist_ok=True)
    if a.serial:
        source = SerialSource(a.serial, log_path=str(C.ROOT / "logs" / f"serial_{stamp}.txt"))
        baseline = None
    elif a.simulate:
        source = Simulator(a.simulate, speed=a.speed)
        baseline = None
    else:
        source = ReplaySource(a.replay, speed=a.speed)
        baseline = C.BASELINE_N                    # a replay may start after the node's warm-up

    pipe = Pipeline(a.ffmc, a.fwi, a.wind, cnn=cnn, camera_thread=cam, baseline_samples=baseline)
    serve(pipe, a.port, a.camera_id)
    url = f"http://127.0.0.1:{a.port}"
    print(f"[GAS] model {C.GAS_MODEL_HEADER.name}, alarm at P >= {pipe.gas.threshold}")
    w = pipe.weather
    print(f"[DANGER] P(fire day) {w['p_fire_day']:.2f} -> {w['danger_class']} (FFMC {w['ffmc']}, FWI {w['fwi']}, wind {w['wind_kmh']} km/h)")
    print(f"[PC] dashboard {url}   decisions log {pipe.log_path}")
    if not a.no_browser:
        webbrowser.open(url)

    last = 0.0
    try:
        for kind, data in source:
            pipe.handle(kind, data)
            if kind == "log" and data.startswith("["):
                print("  node:", data)
            if time.time() - last > 5 and kind in ("raw", "feat"):
                s = pipe.snapshot()
                cam_txt = "" if s.get("p_cam") is None else f" | cam {s['p_cam']:.2f}"
                print(f"{s['level_name']:9s} | P(gas) {s.get('p_gas', 0):.2f}{cam_txt} | cues {'+'.join(s.get('cues', [])) or '-'} "
                      f"| S {s.get('event_score', '-')} | {s['status']}", flush=True)
                last = time.time()
        print("[PC] source finished; dashboard still open, Ctrl+C to quit")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[PC] stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())
