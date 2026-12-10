"""
PyroNet - collect labelled training data from the field node (USB).

The field node prints one "FEAT,..." line per 2-s cycle (feature vector of the local risk model).
This script saves those lines with the label YOU give while running a test scenario
(see docs/TEST_SCENARIOS.md), one CSV file per session.

Install once:  pip install pyserial
Run:           python tools/collect_serial.py COM5
               (close the Arduino Serial Monitor first)

Commands (type, then Enter):
  s <scenario>   start a new session, e.g.  s S2_smouldering_cotton   or   s F1_lighter_gas
  c              label = clean      (clean air, background)
  n              label = nuisance   (lighter gas, alcohol, exhaust, steam, hair dryer...)
  f              label = fire       (heated litter, smouldering, flame)
  x              label = ignore     (rows not used for training: setup, moving things)
  q              quit
Label rule: press f when the fire stimulus STARTS (ignition, start of heating), press c again
when it is removed AND the readings are back near baseline; use x for the messy moments in between.
"""
import csv
import datetime
import pathlib
import sys
import threading

import serial

LABELS = {"c": "clean", "n": "nuisance", "f": "fire", "x": "ignore"}
PORT = sys.argv[1] if len(sys.argv) > 1 else "COM5"
OUT = pathlib.Path(__file__).resolve().parents[1] / "data" / "risk_raw"
OUT.mkdir(parents=True, exist_ok=True)

state = {"label": "ignore", "session": None, "scenario": "", "writer": None, "file": None,
         "names": None, "rows": 0, "quit": False}
lock = threading.Lock()


def new_session(scenario: str) -> None:
    with lock:
        if state["file"]:
            state["file"].close()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in scenario) or "session"
        path = OUT / f"{stamp}_{safe}.csv"
        state["file"] = open(path, "w", newline="", encoding="utf-8")
        state["writer"] = csv.writer(state["file"])
        state["session"], state["scenario"], state["rows"] = f"{stamp}_{safe}", scenario, 0
        state["label"] = "ignore"
        header = ["session", "scenario", "label", "pc_time"] + (state["names"] or [])
        state["writer"].writerow(header)
        print(f"\n>>> new session {path.name}  (label = ignore; press c / n / f)")


def keyboard() -> None:
    while not state["quit"]:
        try:
            cmd = input().strip()
        except EOFError:
            break
        if cmd == "q":
            state["quit"] = True
        elif cmd.startswith("s "):
            new_session(cmd[2:].strip())
        elif cmd in LABELS:
            with lock:
                state["label"] = LABELS[cmd]
            print(f">>> label = {LABELS[cmd]}")
        elif cmd:
            print("commands: s <scenario> | c | n | f | x | q")


def main() -> None:
    ser = serial.Serial(PORT, 115200, timeout=1)
    print(f"Listening on {PORT}. Start with:  s <scenario name>")
    threading.Thread(target=keyboard, daemon=True).start()
    while not state["quit"]:
        line = ser.readline().decode(errors="ignore").strip()
        if not line:
            continue
        if line.startswith("FEATNAMES,"):
            state["names"] = line.split(",")[1:]
            print(f"feature names: {state['names']}")
            continue
        if line.startswith("[SENS]") or line.startswith("[LEVEL]") or "FIRE" in line[:12]:
            print(line[:160])
        if not line.startswith("FEAT,"):
            continue
        values = line.split(",")[1:]
        with lock:
            if state["writer"] is None:
                continue
            if state["names"] and len(values) != len(state["names"]):
                continue  # truncated line
            state["writer"].writerow([state["session"], state["scenario"], state["label"],
                                      datetime.datetime.now().isoformat(timespec="seconds")] + values)
            state["file"].flush()
            state["rows"] += 1
            if state["rows"] % 15 == 0:
                print(f"    [{state['session']}] {state['rows']} rows, label={state['label']}")
    if state["file"]:
        state["file"].close()
    print("saved in", OUT)


if __name__ == "__main__":
    main()
