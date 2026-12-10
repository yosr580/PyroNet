"""PyroNet ESP32 simulator: plays the central node + field node 1 + the field camera over MQTT,
with the same topics and JSON as the firmware. Use it to test Node-RED, the dashboard, the vision
service and the Watchtower on a PC with no board connected (or on a different network).

    python tools/central_sim.py                     scenario: calm -> gas -> flame -> FIRE -> cleared
    python tools/central_sim.py --calm              only SENTINEL frames (camera stays asleep)
    python tools/central_sim.py --fire-image my.jpg use a real fire photo for the camera images

It obeys the dashboard: "Wake the camera" (pyronet/cmd/camwake) wakes the camera for 5 min,
"Apply weather" changes FWI/wind, "Send a test SMS" is printed. The camera publishes images ONLY
while the node suspects a fire (level >= SUSPECTED) or after a wake request, as the real one.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import random
import time

import paho.mqtt.client as mqtt
from PIL import Image, ImageDraw, ImageFilter

LEVELS = ["SENTINEL", "WATCH", "SUSPECTED", "CONFIRMED"]


def scene(fire: bool, t: float) -> bytes:
    """Synthetic 640x480 hillside; with fire: flames and a smoke plume. JPEG bytes."""
    im = Image.new("RGB", (640, 480))
    d = ImageDraw.Draw(im)
    for y in range(480):                                   # sky then ground
        c = (110 + y // 6, 160 + y // 8, 220) if y < 220 else (60 + (y - 220) // 10, 90 + (y - 220) // 12, 40)
        d.line([(0, y), (640, y)], fill=c)
    for i in range(40):                                    # pines
        x, y = (i * 53) % 640, 230 + (i * 37) % 200
        d.polygon([(x, y - 40), (x - 14, y), (x + 14, y)], fill=(25, 70 + i % 30, 30))
    if fire:
        rnd = random.Random(int(t * 2))
        smoke = Image.new("L", (640, 480), 0)
        sd = ImageDraw.Draw(smoke)
        for k in range(25):
            r = 20 + k * 6
            sd.ellipse([330 + k * 7 - r, 330 - k * 14 - r, 330 + k * 7 + r, 330 - k * 14 + r], fill=150)
        smoke = smoke.filter(ImageFilter.GaussianBlur(18))
        im = Image.composite(Image.new("RGB", (640, 480), (150, 150, 150)), im, smoke)
        d = ImageDraw.Draw(im)
        for k in range(60):
            x = 260 + rnd.randint(0, 150)
            h = rnd.randint(30, 110)
            w = rnd.randint(8, 22)
            col = rnd.choice([(255, 90, 0), (255, 160, 0), (255, 220, 60), (230, 40, 0)])
            d.polygon([(x - w, 380), (x + w, 380), (x + rnd.randint(-6, 6), 380 - h)], fill=col)
        im = im.filter(ImageFilter.GaussianBlur(1.2))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=80)
    return b.getvalue()


class Sim:
    def __init__(self, a):
        self.a = a
        self.fwi, self.ffmc, self.ws, self.wd, self.fuel = 30.0, 90.0, 20.0, 225, 1
        self.seq, self.level, self.last_level = 0, 0, 0
        self.wake_until = 0.0
        self.recal_until = 0.0
        self.buzzer = False
        self.numbers = '+21600000000'
        self.test_sms = ''
        self.vision = None
        self.t0 = time.time()
        self.fire_jpg = open(a.fire_image, "rb").read() if a.fire_image else None
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pyronet-central-sim")
        self.c.will_set("pyronet/central/status", json.dumps({"online": False}), 1, True)
        self.c.on_connect = lambda c, u, f, rc, p=None: (c.subscribe("pyronet/cmd/#"), c.subscribe("pyronet/vision/FIELD"),
                                                          print("[SIM] connected to the broker", flush=True))
        self.c.on_message = self.on_message

    # ---- commands from the dashboard ----
    def on_message(self, c, u, m):
        if m.topic == "pyronet/vision/FIELD":
            self.vision = json.loads(m.payload)
            return
        print(f"[SIM] command {m.topic} {m.payload.decode(errors='replace')}", flush=True)
        if m.topic == "pyronet/cmd/camwake":
            self.wake_until = time.time() + 300
        elif m.topic == "pyronet/cmd/weather":
            d = json.loads(m.payload)
            self.fwi, self.ffmc = float(d.get("fwi", self.fwi)), float(d.get("ffmc", self.ffmc))
            self.ws, self.wd, self.fuel = float(d.get("ws", self.ws)), int(d.get("wd", self.wd)), int(d.get("fuel", self.fuel))
            self.status()
        elif m.topic == "pyronet/cmd/smstest":
            print("[SIM] (a test SMS would be sent to every alert number)", flush=True)
            self.test_sms = "1/1 test SMS sent (simulated)"
        elif m.topic == "pyronet/cmd/recal":
            self.recal_until = time.time() + 30          # the real node: warm-up 90 s+ then 60 s baseline
        elif m.topic == "pyronet/cmd/buzzer" and m.payload == b"off":
            self.buzzer = False
        elif m.topic == "pyronet/cmd/numbers":
            self.numbers = m.payload.decode()
        self.status()

    # ---- central-node maths (same as the firmware) ----
    def isi(self):
        m = 147.2 * (101 - self.ffmc) / (59.5 + self.ffmc)
        f = 91.9 * math.exp(-0.1386 * m) * (1 + m ** 5.31 / 4.93e7)
        return 0.208 * math.exp(0.05039 * self.ws) * f

    def danger(self):
        return min(self.fwi / 38, 1)

    def danger_class(self):
        f = self.fwi
        return "LOW" if f < 5 else "MODERATE" if f < 12 else "HIGH" if f < 24 else "VERY HIGH" if f < 38 else "EXTREME"

    def spread(self):
        A, B, C, L = [250, 45, 110][self.fuel], [0.035, 0.0305, 0.033][self.fuel], [1.7, 2.0, 1.85][self.fuel], [0.3, 1.5, 1.0][self.fuel]
        r = A * (1 - math.exp(-B * self.isi())) ** C
        inten = 300 * L * r
        toward = (self.wd + 180) % 360
        means = "hand crews" if inten < 500 else "engines" if inten < 2000 else "heavy machinery" if inten < 4000 else "aerial support"
        return {"toward": ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][((toward + 22) % 360) // 45], "towardDeg": toward,
                "rHead": r, "d30": int(r * 30), "d60": int(r * 60), "intensity": int(inten), "means": means}

    def cam_awake(self):
        return self.level >= 2 or time.time() < self.wake_until

    def status(self):
        s = {"online": True, "uptime": int(time.time() - self.t0), "lora": True, "uplink": False, "stations": 3,
             "sim": "SIMULATOR (no SIM800L)", "simOk": False, "numbers": len([x for x in self.numbers.split(",") if x]),
             "numbersList": self.numbers, "testSms": self.test_sms, "buzzer": self.buzzer, "csq": 18, "operator": "SIM",
             "simRegistered": False, "uplinkSsid": "", "ip": "0.0.0.0", "mqttHost": "", "pending": [], "lastSms": "-", "fwi": self.fwi, "ffmc": self.ffmc,
             "windKmh": self.ws, "windFrom": self.wd, "fuel": ["dry grass", "Aleppo pine", "maquis"][self.fuel],
             "danger": self.danger(), "dangerClass": self.danger_class(), "spread": self.spread(),
             "camera": {"online": self.cam_awake(), "awake": self.cam_awake(), "wakePending": False, "ip": "192.168.4.200"}}
        self.c.publish("pyronet/central/status", json.dumps(s), 1, True)

    # ---- one field frame ----
    def frame(self, k):
        calm = self.a.calm
        # scenario timeline (frames of 5 s): 0-5 calm, 6-9 gas rising, 10-13 + flame, 14-21 FIRE, then calm again
        ph = k % 30
        gas = 0 if calm or ph < 6 or ph >= 22 else min(45, (ph - 5) * 9)
        flame = not calm and 10 <= ph < 22
        heat = not calm and 14 <= ph < 22
        cues = {"gas": gas > 15, "co": gas > 30, "heat": heat, "cam": False, "drift": False, "flame": flame}
        vis = self.cam_awake() and self.vision and self.vision.get("fire") and time.time() - self.vision.get("ts", 0) < 60
        cues["cam"] = bool(vis)
        n_cues = sum(cues[x] for x in ("gas", "co", "heat", "flame", "cam"))
        level = 3 if (n_cues >= 2 and ph >= 14 and ph < 22) else 2 if (flame or gas > 30) else 1 if gas > 15 else 0
        if calm:
            level = 0
        s_node = min(100, int(10 + gas * 1.3 + (20 if flame else 0) + (15 if heat else 0)))
        corr = flame or heat or cues["cam"]
        S = max(0, min(100, round(0.6 * s_node + 25 * self.danger() + (15 if corr else 0))))
        self.level = level
        self.seq += 1
        t = 31.0 + (6 if heat else 0) + random.uniform(-0.2, 0.2)
        f = {"node": 1, "seq": self.seq, "level": level, "levelName": LEVELS[level], "calibrating": k < 2 or time.time() < self.recal_until, "S": S, "sNode": s_node,
             "danger": self.danger(), "dangerClass": self.danger_class(), "cues": cues, "t": round(t, 1), "rh": 28, "vpd": 3.2,
             "p": 1009.5, "mq": {"MQ2": gas * 1.0, "MQ4": gas * 0.6, "MQ5": gas * 0.7, "MQ7": gas * 0.9 if cues["co"] else 1.0},
             "camOk": self.cam_awake(), "camAwake": self.cam_awake(), "camProb": int(100 * self.vision["p"]) if vis else 0,
             "camBearing": 4, "via": "LORA" if k % 7 else "WIFI", "rssi": -78 + random.randint(-4, 4), "lost": 0}
        self.c.publish("pyronet/node/1/frame", json.dumps(f))
        print(f"[SIM] frame #{self.seq} {LEVELS[level]:9s} S={S:3d} cues={[c for c in cues if cues[c]]} camera "
              f"{'AWAKE' if self.cam_awake() else 'asleep'}", flush=True)
        if level >= 3 and self.last_level < 3:
            self.buzzer = True
            sp = self.spread()
            self.c.publish("pyronet/node/1/alert", json.dumps({"node": 1, "level": "FIRE", "S": S, "toward": sp["toward"],
                                                               "d30": sp["d30"], "d60": sp["d60"], "means": sp["means"]}), 1, True)
        if level < 3 and self.last_level >= 3:
            self.buzzer = False
            self.c.publish("pyronet/node/1/alert", json.dumps({"node": 1, "level": "cleared"}), 1, True)
        self.last_level = level

    def run(self):
        self.c.connect(self.a.broker, self.a.port, 30)
        self.c.loop_start()
        time.sleep(1)
        k, last_frame, last_status, last_img, was_awake = 0, 0.0, 0.0, 0.0, None
        while True:
            now = time.time()
            if now - last_frame >= self.a.period:
                last_frame = now
                self.frame(k)
                k += 1
            if now - last_status >= 10:
                last_status = now
                self.status()
            awake = self.cam_awake()
            if awake != was_awake:
                was_awake = awake
                self.c.publish("pyronet/cam/FIELD/status", json.dumps({"id": "FIELD", "awake": awake, "online": awake,
                                                                       "ip": "192.168.4.200", "camera": "ok"}), 1, True)
                print(f"[SIM] camera {'WAKES UP (fire suspected or operator request)' if awake else 'goes to sleep'}", flush=True)
            if awake and now - last_img >= 2:
                last_img = now
                fire_now = self.level >= 2
                jpg = self.fire_jpg if (fire_now and self.fire_jpg) else scene(fire_now, now)
                self.c.publish("pyronet/cam/FIELD/jpg", jpg)
            time.sleep(0.1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--broker", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--period", type=float, default=5.0, help="seconds between field frames")
    ap.add_argument("--calm", action="store_true", help="no fire, camera stays asleep")
    ap.add_argument("--fire-image", help="JPEG shown by the camera while fire is suspected")
    Sim(ap.parse_args()).run()
