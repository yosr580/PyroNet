# Author: Oussama Ben Henia — 2026
"""Download a subset of HPWREN FIgLib fire-ignition sequences into data/raw/figlib/.

FIgLib (https://www.hpwren.ucsd.edu/FIgLib/) holds about 460 sequence archives
(25-100 MB each, the whole archive is over 100 GB). Licence: CC BY-NC 4.0,
(c) The Regents of the University of California; credit HPWREN. Non-commercial
use, including training machine-learning models, is allowed.

Selection, to get many distinct locations for few gigabytes:
  * colour imagers only: camera names ending in "-c" ("-m" is monochrome/near-IR,
    unlike the ESP32-CAM; names without a suffix are skipped because their sensor
    type is not stated in the name);
  * one sequence per camera site (first token of the camera name, e.g. "rm" in
    "rm-n-mobo-c"), the most recent one, since newer cameras have higher resolution;
  * at most --max sequences and --max-gb gigabytes.

Archive names: <YYYYMMDD>_<fire name>_<camera>.tgz. Inside, image names carry the
offset in seconds from the first visible plume (..._-02400.jpg ... _+00000.jpg ...),
which the dataset builder turns into smoke labels.

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/download_figlib.py [--max 40] [--max-gb 3]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_sources import RAW, UA, fetch  # noqa: E402

BASE = "https://cdn.hpwren.ucsd.edu/HPWREN-FIgLib-Data/Tar/"
DEST = RAW / "figlib"
NAME = re.compile(r"^(\d{8})_(.+)_([^_]+)\.tgz$")


def get(url: str, method: str = "get", tries: int = 6):
    for i in range(tries):
        try:
            r = requests.request(method, url, headers=UA, timeout=(30, 180), allow_redirects=True)
            r.raise_for_status()
            return r
        except Exception as e:
            print(f"  retry {i + 1} {url}: {type(e).__name__}", flush=True)
    raise RuntimeError(f"failed: {url}")


def select(names: list[str], max_n: int) -> list[dict]:
    by_site: dict[str, dict] = {}
    for n in names:
        m = NAME.match(n)
        if not m:
            continue
        date, fire, cam = m.groups()
        if not cam.endswith("-c"):
            continue
        site = cam.split("-")[0]
        if site not in by_site or date > by_site[site]["date"]:
            by_site[site] = {"file": n, "date": date, "fire": fire, "camera": cam, "site": site}
    chosen = sorted(by_site.values(), key=lambda d: d["date"], reverse=True)
    return chosen[:max_n]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--max-gb", type=float, default=3.0)
    a = ap.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)

    names = sorted(set(re.findall(r'([0-9]{8}_[^"\s<>/]+?\.tgz)', get(BASE + "index.html").text)))
    chosen = select(names, a.max)
    print(f"{len(names)} archives listed, {len(chosen)} selected (colour, one per site)", flush=True)

    manifest, total = [], 0
    for c in chosen:
        size = int(get(BASE + c["file"], "head").headers.get("Content-Length", 0))
        if total + size > a.max_gb * 1e9:
            print(f"skip {c['file']}: would exceed {a.max_gb} GB", flush=True)
            continue
        dest = DEST / c["file"]
        fetch(BASE + c["file"], dest, size, None)
        with tarfile.open(dest, "r:gz") as tf:  # full read: checks gzip integrity
            jpgs = [m.name for m in tf.getmembers() if m.isfile() and m.name.lower().endswith(".jpg")]
        total += size
        manifest.append({**c, "bytes": size, "jpgs": len(jpgs)})
        (DEST / "_download_manifest.json").write_text(json.dumps(
            {"source": BASE, "licence": "CC BY-NC 4.0 (HPWREN data use terms)", "selection": vars(a),
             "archives": manifest}, indent=1), encoding="utf-8")
        print(f"  {c['file']}: {len(jpgs)} jpg, total {total / 1e9:.2f} GB", flush=True)
    print(f"done figlib: {len(manifest)} archives, {total / 1e9:.2f} GB", flush=True)


if __name__ == "__main__":
    main()
