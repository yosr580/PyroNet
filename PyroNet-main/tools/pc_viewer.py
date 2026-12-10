"""
PyroNet - PC viewer for the field node (USB)
Shows the live camera image (enlarged), the latest sensor line, and the full log.
Every image is saved in ./captures/ with a timestamp.

Install once:   pip install pyserial pillow
Run:            python tools/pc_viewer.py COM5        (your port; close the Arduino Serial Monitor first)
"""
import base64, datetime, io, pathlib, queue, sys, threading
import tkinter as tk

import serial
from PIL import Image, ImageTk

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM5"
BAUD = 115200
SCALE = 2                      # 320x240 camera images shown as 640x480
OUT = pathlib.Path("captures")
OUT.mkdir(exist_ok=True)

lines = queue.Queue()


def reader():
    try:
        ser = serial.Serial(PORT, BAUD, timeout=1)
    except serial.SerialException as e:
        lines.put(f"[viewer] cannot open {PORT}: {e}")
        return
    while True:
        raw = ser.readline()
        if raw:
            lines.put(raw.decode(errors="ignore").strip())


root = tk.Tk()
root.title(f"PyroNet field node - {PORT}")
root.configure(bg="#111")

image_label = tk.Label(root, text="waiting for the first image...", fg="#ccc", bg="#222",
                       width=60, height=18)
image_label.pack(padx=8, pady=8)
banner = tk.Label(root, text="", fg="white", bg="#111", font=("Arial", 22, "bold"))
banner.pack(fill="x", padx=8)
status = tk.Label(root, text="", fg="#f80", bg="#111", font=("Consolas", 11), anchor="w", justify="left")
status.pack(fill="x", padx=8)
sensors = tk.Label(root, text="", fg="#eee", bg="#111", font=("Consolas", 10), anchor="w",
                   justify="left", wraplength=900)
sensors.pack(fill="x", padx=8)
log = tk.Text(root, height=14, width=120, font=("Consolas", 9), bg="#000", fg="#9f9")
log.pack(fill="both", expand=True, padx=8, pady=8)


def show_image(data: bytes):
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = OUT / f"field_{ts}.jpg"
    path.write_bytes(data)
    im = Image.open(io.BytesIO(data))
    im = im.resize((im.width * SCALE, im.height * SCALE), Image.BICUBIC)
    tk_img = ImageTk.PhotoImage(im)
    image_label.configure(image=tk_img, text="", width=im.width, height=im.height)
    image_label.image = tk_img             # keep a reference
    status.configure(text=f"last image {ts}: {len(data)} bytes -> {path}")


def poll():
    while not lines.empty():
        line = lines.get()
        if line.startswith("IMG,") and "base64," in line:
            try:
                show_image(base64.b64decode(line.split("base64,", 1)[1]))
            except Exception as e:      # incomplete line, bad JPEG...
                log.insert("end", f"[viewer] bad image: {e}\n")
            continue
        if line.startswith("[SENS]"):
            sensors.configure(text=line)
            if "FIRE DETECTED" in line:
                banner.configure(text="FIRE DETECTED", bg="#c00")
            elif "level=" in line:
                banner.configure(text="", bg="#111")
        log.insert("end", line + "\n")
        log.see("end")
    root.after(50, poll)


threading.Thread(target=reader, daemon=True).start()
poll()
root.mainloop()
