# Author: Oussama Ben Henia — 2026
"""Build the processed PyroNet fire/smoke classification dataset from raw sources.

Raw data in data/raw/ is never modified. Everything this script produces goes
to data/processed/<version>/ and docs/dataset_report.md.

Label format (two outputs, one row per image in labels.csv):
    fire, smoke  in {1, 0, -1}
    1  = annotated present (at least one box of that class)
    0  = annotated absent  (the source labels this class and drew no box)
    -1 = not annotated by the source (unknown). Training must mask this
         output in the loss; it must not be read as "absent".

Pyro-SDIS annotates smoke only, so its fire label is -1. D-Fire and FASDD_UAV
annotate both. FIgLib has no boxes: the file name gives the time offset from
the first visible plume, so smoke = 1 for offsets >= 0, smoke = 0 before, and
fire = -1. BoWFire annotates fire only (a ground-truth mask per image), so
its smoke label is -1. Live captures (frames labelled by a person in PyroNet Live from the
ESP32-CAM) carry the label in a side file; "fire" leaves smoke at -1.

Steps:
  1. ingest   read each source, parse annotations, record every problem
  2. audit    decode every image (corruption), SHA-256 exact duplicates,
              perceptual-hash near duplicates, annotation checks
  3. group    leakage groups: camera/location where the source provides it,
              merged with near-duplicate clusters (union-find)
  4. split    seeded greedy group split, 70/15/15, balanced per source on
              image count and per-class positives. Images listed in the pinned
              split file (pyronet_v3, which keeps every v2 split) keep their
              split, so models trained on v2, v3 and v4 share their test images.
  5. write    resized images, labels.csv, splits.csv, exclusions.csv,
              report.json, docs/dataset_report.md

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/build_dataset.py
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import shutil
import tarfile
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import imagehash
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
# v1 grouped Pyro-SDIS by camera; camera IDs are "<site>-<heading>", so cameras
# of one site (overlapping views) leaked across splits. v2 groups by site.
# v3 adds FASDD_UAV and FIgLib (grouped by camera site) and pins the v2 splits.
# v4 adds BoWFire (fire only, hard negatives) and pins the v3 splits, which
# themselves keep every v2 split, so the deployed model's test images stay in test.
VERSION = "pyronet_v4"
# Environment overrides exist only for the self-test (ml/data_tools/selftest_build.py).
RAW = Path(os.environ.get("PYRONET_RAW", ROOT / "data" / "raw"))
OUT = Path(os.environ.get("PYRONET_OUT", ROOT / "data" / "processed" / VERSION))
REPORT_MD = Path(os.environ.get("PYRONET_REPORT", ROOT / "docs" / "dataset_report.md"))
# splits.csv of an earlier version whose split assignment must not change.
# An empty value disables pinning (the self-test does this).
_pin = os.environ.get("PYRONET_PIN_SPLITS", str(ROOT / "data" / "processed" / "pyronet_v3" / "splits.csv"))
PIN_SPLITS = Path(_pin) if _pin else None

SEED = 20261114
SPLIT_FRACTIONS = {"train": 0.70, "val": 0.15, "test": 0.15}
MAX_SIDE = 320  # stored resolution; the model input is 96x96, crops need margin
JPEG_QUALITY = 95
NEAR_DUP_HAMMING = 4  # pHash (64 bit) distance treated as the same scene
MIN_SIDE_FLAG = 96  # images smaller than the model input are flagged

# Official D-Fire figures (gaiasd/DFireDataset README) used to check the mirror.
DFIRE_OFFICIAL = {
    "images": 21527,
    "only_fire": 1164,
    "only_smoke": 5867,
    "fire_and_smoke": 4658,
    "none": 9838,
    "fire_boxes": 14692,
    "smoke_boxes": 11865,
}
# Official Pyro-SDIS v2.0 figures (dataset card).
PYRO_OFFICIAL = {"images": 12378, "with_smoke": 10744, "smoke_instances": 12137, "without_smoke": 1634}
# FASDD_UAV: image count and official split from the dataset description (Wang et al. 2024,
# ScienceDB doi 10.57760/sciencedb.j00104.00103). The box counts come from the mirror's
# MANIFEST.md, not from the paper, so they only show that the mirror is self-consistent.
FASDD_OFFICIAL = {"images": 25097, "split": {"train": 12551, "val": 8365, "test": 4181},
                  "class_ids": {"0": "fire", "1": "smoke"},
                  "mirror_manifest_boxes": {"fire": 36308, "smoke": 17222}}
# FASDD_CV figures from the mirror's card (seawsurf/fire_smoke_dataset_fasdd_cv), rounded there.
FASDD_CV_CARD = {"images": "95k", "only_fire": "12.5k", "only_smoke": "23.3k", "fire_and_smoke": "20.1k",
                 "none": "39.1k"}
# FASDD_CV images kept per category (None = all); see cap_fasdd_cv. The env
# override exists only for the self-test, whose fixture is a few images.
FASDD_CV_KEEP = json.loads(os.environ.get("PYRONET_FASDD_CV_KEEP", "null")) or {
    "only_fire": None, "fire_and_smoke": 7500, "none": 5000, "only_smoke": 0}
# BoWFire figures from the README.txt inside BoWFireDataset.zip.
BOWFIRE_OFFICIAL = {"images": 226, "fire": 119, "not_fire": 107, "train_patches": 240}
FIGLIB_NAME = re.compile(r"^(\d{8})_(.+)_([^_]+)$")  # <date>_<fire name>_<camera>
FIGLIB_FRAME = re.compile(r"^(\d+)_([+-]\d+)$")  # <unix time>_<offset in seconds from first visible plume>


@dataclass
class Record:
    uid: str
    source: str
    source_split: str
    orig_name: str
    group: str  # natural leakage group before near-duplicate merging
    fire: int
    smoke: int
    n_fire_boxes: int = 0
    n_smoke_boxes: int = 0
    orig_w: int = 0
    orig_h: int = 0
    sha256: str = ""
    phash: str = ""
    flags: list[str] = field(default_factory=list)
    _bytes: bytes = field(default=b"", repr=False)
    # (file, offset, size) of the image inside an uncompressed tar, read only when
    # the image is decoded. FASDD_UAV is 15 GB and does not fit in memory.
    _where: tuple | None = field(default=None, repr=False)


exclusions: list[dict] = []


def exclude(rec_or_name, source: str, reason: str) -> None:
    name = rec_or_name.orig_name if isinstance(rec_or_name, Record) else rec_or_name
    uid = rec_or_name.uid if isinstance(rec_or_name, Record) else ""
    exclusions.append({"uid": uid, "source": source, "orig_name": name, "reason": reason})


def parse_yolo(text: str, valid_classes: set[int]) -> tuple[list[tuple], list[str]]:
    """Return (boxes, problems). Problems are reported, never silently fixed."""
    boxes, problems = [], []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 5:
            problems.append(f"line {i}: {len(parts)} fields")
            continue
        try:
            c = int(float(parts[0]))
            x, y, w, h = map(float, parts[1:])
        except ValueError:
            problems.append(f"line {i}: not numeric")
            continue
        if c not in valid_classes:
            problems.append(f"line {i}: unknown class {c}")
            continue
        if w <= 0 or h <= 0:
            problems.append(f"line {i}: zero/negative size box")
        if not all(-0.01 <= v <= 1.01 for v in (x, y, w, h)):
            problems.append(f"line {i}: coordinates outside [0,1]")
        boxes.append((c, x, y, w, h))
    return boxes, problems


FATAL = ("fields", "not numeric", "unknown class")


def pyro_site(camera: str) -> str:
    """Site of a Pyro-SDIS camera: strip trailing numeric parts ("croix-augas-01-327" -> "croix-augas").

    The partner is not part of the site: the same site can appear under two partners
    (force-06 and sdis-07 both list "courmettes")."""
    return re.sub(r"(-\d+)+$", "", camera)
MAC_METADATA = "macOS metadata file (AppleDouble ._* or .DS_Store), not dataset content"


# ---------------------------------------------------------------- ingest
def ingest_pyro_sdis() -> list[Record]:
    src = RAW / "pyro-sdis" / "data"
    files = sorted(src.glob("*.parquet"))
    if not files:
        print("pyro-sdis: no parquet files, skipped")
        return []
    recs = []
    for f in files:
        split = f.name.split("-")[0]
        table = pq.read_table(f)
        for row in table.to_pylist():
            name = row["image_name"]
            boxes, problems = parse_yolo(row["annotations"] or "", {0})
            r = Record(
                uid=f"psdis_{Path(name).stem}",
                source="pyro-sdis",
                source_split=split,
                orig_name=name,
                group=f"pyro-sdis-site:{pyro_site(row['camera'])}",
                fire=-1,  # not annotated by Pyro-SDIS
                smoke=1 if boxes else 0,
                n_smoke_boxes=len(boxes),
                _bytes=row["image"]["bytes"],
            )
            r.flags += problems
            if any(any(k in p for k in FATAL) for p in problems):
                exclude(r, r.source, "unparseable annotation: " + "; ".join(problems))
                continue
            recs.append(r)
    print(f"pyro-sdis: {len(recs)} records")
    return recs


def ingest_dfire() -> list[Record]:
    mirror = RAW / "d-fire" / "mirror"
    tars = sorted(mirror.glob("*.tar"))
    if not tars:
        print("d-fire: no tar files, skipped")
        return []
    recs = []
    for t in tars:
        split = t.stem
        images, labels = {}, {}
        with tarfile.open(t) as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                p = Path(m.name)
                if p.name.startswith("._") or p.name == ".DS_Store":
                    exclude(m.name, "d-fire", MAC_METADATA)
                    continue
                data = tf.extractfile(m).read()
                if p.parent.name == "images":
                    images[p.stem] = (p.name, data)
                elif p.parent.name == "labels" and p.suffix == ".txt":
                    labels[p.stem] = data.decode("utf-8", errors="replace")
                else:
                    exclude(m.name, "d-fire", "unexpected file in archive")
        for stem, (name, data) in sorted(images.items()):
            uid = f"dfire_{stem}"
            if stem not in labels:
                exclude(Record(uid, "d-fire", split, name, "", -1, -1), "d-fire", "image has no label file")
                continue
            # D-Fire classes: 0 = smoke, 1 = fire (checked against official box counts in the report)
            boxes, problems = parse_yolo(labels[stem], {0, 1})
            nf = sum(1 for b in boxes if b[0] == 1)
            ns = sum(1 for b in boxes if b[0] == 0)
            r = Record(uid, "d-fire", split, name, f"d-fire:{uid}", int(nf > 0), int(ns > 0), nf, ns, _bytes=data)
            r.flags += problems
            if any(any(k in p for k in FATAL) for p in problems):
                exclude(r, r.source, "unparseable annotation: " + "; ".join(problems))
                continue
            recs.append(r)
        for stem in sorted(set(labels) - set(images)):
            exclude(stem + ".txt", "d-fire", "label file has no image")
    print(f"d-fire: {len(recs)} records")
    return recs


def ingest_fasdd() -> list[Record]:
    mirror = RAW / "fasdd" / "mirror"
    ann, img = mirror / "annotations.tar", mirror / "images.tar"
    if not (ann.exists() and img.exists()):
        print("fasdd-uav: annotations.tar or images.tar missing, skipped")
        return []
    labels, split_of = {}, {}
    with tarfile.open(ann) as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            p = Path(m.name)
            if p.name.startswith("._") or p.name == ".DS_Store":
                exclude(m.name, "fasdd-uav", MAC_METADATA)
            elif p.parent.name == "labels" and p.parent.parent.name == "YOLO_UAV" and p.suffix == ".txt":
                labels[p.stem] = tf.extractfile(m).read().decode("utf-8", errors="replace")
            elif p.parent.name == "YOLO_UAV" and p.suffix == ".txt":  # official split lists
                for line in tf.extractfile(m).read().decode("utf-8").splitlines():
                    if line.strip():
                        split_of[Path(line.strip()).stem] = p.stem
            # COCO, VOC and TDML hold the same annotations in other formats: not read.
    recs, seen = [], set()
    prefixes = {"fire": (1, 0), "smoke": (0, 1), "bothFireAndSmoke": (1, 1), "neitherFireNorSmoke": (0, 0)}
    with tarfile.open(img) as tf:
        for m in tf:
            if not m.isfile():
                continue
            p = Path(m.name)
            if p.name.startswith("._") or p.name == ".DS_Store":
                exclude(m.name, "fasdd-uav", MAC_METADATA)
                continue
            if p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                exclude(m.name, "fasdd-uav", "unexpected file in archive")
                continue
            stem = p.stem
            seen.add(stem)
            uid = f"fasdd_{stem}"
            if stem not in labels:
                exclude(Record(uid, "fasdd-uav", "", p.name, "", -1, -1), "fasdd-uav", "image has no label file")
                continue
            # FASDD classes: 0 = fire, 1 = smoke, the reverse of D-Fire (checked in the report
            # against the file-name prefix fire_/smoke_/bothFireAndSmoke_/neitherFireNorSmoke_).
            boxes, problems = parse_yolo(labels[stem], {0, 1})
            nf = sum(1 for b in boxes if b[0] == 0)
            ns = sum(1 for b in boxes if b[0] == 1)
            # No camera or flight identifier is published, so the natural group is the
            # image itself; frames of one flight are linked only by the near-duplicate step.
            r = Record(uid, "fasdd-uav", split_of.get(stem, ""), p.name, f"fasdd-uav:{uid}",
                       int(nf > 0), int(ns > 0), nf, ns, _where=(img, m.offset_data, m.size))
            r.flags += problems
            if stem not in split_of:
                r.flags.append("not in an official split list")
            expected = prefixes.get(stem.split("_")[0])
            if expected is not None and expected != (r.fire, r.smoke):
                r.flags.append("file-name prefix disagrees with boxes")  # the boxes decide the label
            if any(any(k in q for k in FATAL) for q in problems):
                exclude(r, r.source, "unparseable annotation: " + "; ".join(problems))
                continue
            recs.append(r)
    for stem in sorted(set(labels) - seen):
        exclude(stem + ".txt", "fasdd-uav", "label file has no image")
    print(f"fasdd-uav: {len(recs)} records")
    return recs


def zip_data_offset(f, header_offset: int) -> int:
    """Offset of a stored (uncompressed) member's data, from its local file header."""
    f.seek(header_offset)
    h = f.read(30)
    if h[:4] != b"PK\x03\x04":
        raise ValueError(f"no local file header at {header_offset}")
    name_len, extra_len = int.from_bytes(h[26:28], "little"), int.from_bytes(h[28:30], "little")
    return header_offset + 30 + name_len + extra_len


def roboflow_class_names(text: str) -> list[str]:
    """Class names from a Roboflow data.yaml: `names: [a, b]` or a block list."""
    m = re.search(r"^names:\s*\[(.*?)\]", text, re.M | re.S)
    if m:
        return [n.strip().strip("'\"") for n in m.group(1).split(",") if n.strip()]
    block = re.search(r"^names:\s*\n((?:[ \t]+.*\n?)+)", text, re.M)
    if block:
        return [re.sub(r"^\s*(?:-|\d+:)\s*", "", ln).strip().strip("'\"") for ln in block.group(1).splitlines() if ln.strip()]
    return []


def ingest_fasdd_cv() -> list[Record]:
    """FASDD_CV (ground-level part of FASDD), from a Roboflow YOLO export on HF.

    Layout: {train,valid,test}/images/<prefix>_CV<n>_jpg.rf.<hash>.jpg and the
    matching labels/*.txt, plus data.yaml with the class names. Roboflow resized
    the images (longer side 640 px). The class ids are taken from data.yaml, not
    assumed, and checked against the FASDD file-name prefix (fire_, smoke_,
    bothFireAndSmoke_, neitherFireNorSmoke_). Members are stored uncompressed,
    so images are read lazily by offset, like FASDD_UAV. The Roboflow split is
    recorded as source_split but not used. No camera or source-video ID is
    published: leakage groups come from near-duplicate clusters only.
    """
    import zipfile

    src = RAW / "fasdd" / "cv_mirror" / "FASDD_CV.zip"
    if not src.exists():
        print("fasdd-cv: FASDD_CV.zip missing, skipped")
        return []
    with zipfile.ZipFile(src) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        yaml = [i for i in infos if Path(i.filename).name == "data.yaml"]
        names = roboflow_class_names(z.read(yaml[0]).decode("utf-8", "replace")) if yaml else []
        if sorted(names) != ["fire", "smoke"]:
            raise SystemExit(f"fasdd-cv: data.yaml class names {names!r}, expected fire and smoke")
        fire_id, smoke_id = names.index("fire"), names.index("smoke")
        labels = {}
        for i in infos:
            p = Path(i.filename)
            if p.parent.name == "labels" and p.suffix == ".txt" and not p.name.startswith("._"):
                labels[(p.parent.parent.name, p.stem)] = z.read(i).decode("utf-8", errors="replace")
    recs, seen = [], set()
    prefixes = {"fire": (1, 0), "smoke": (0, 1), "bothFireAndSmoke": (1, 1), "neitherFireNorSmoke": (0, 0)}
    with open(src, "rb") as f:
        for i in infos:
            p = Path(i.filename)
            if p.name.startswith("._") or p.name == ".DS_Store" or i.filename.startswith("__MACOSX/"):
                exclude(i.filename, "fasdd-cv", MAC_METADATA)
                continue
            if p.parent.name == "labels" or p.name in ("data.yaml",) or p.suffix.lower() in (".txt", ".md"):
                continue  # labels are read above; data.yaml and README files are metadata
            if p.parent.name != "images" or p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                exclude(i.filename, "fasdd-cv", "unexpected file in archive")
                continue
            if i.compress_type != zipfile.ZIP_STORED:
                raise SystemExit(f"fasdd-cv: {i.filename} is compressed; lazy offset reading needs stored members")
            split = p.parent.parent.name
            seen.add((split, p.stem))
            base = p.stem.split("_jpg.rf.")[0]  # Roboflow appends _jpg.rf.<hash>
            uid = f"fasddcv_{base}"
            if (split, p.stem) not in labels:
                exclude(Record(uid, "fasdd-cv", split, p.name, "", -1, -1), "fasdd-cv", "image has no label file")
                continue
            boxes, problems = parse_yolo(labels[(split, p.stem)], {fire_id, smoke_id})
            nf = sum(1 for b in boxes if b[0] == fire_id)
            ns = sum(1 for b in boxes if b[0] == smoke_id)
            r = Record(uid, "fasdd-cv", split, i.filename, f"fasdd-cv:{uid}", int(nf > 0), int(ns > 0), nf, ns,
                       _where=(src, zip_data_offset(f, i.header_offset), i.file_size))
            r.flags += problems
            expected = prefixes.get(base.split("_")[0])
            if expected is not None and expected != (r.fire, r.smoke):
                r.flags.append("file-name prefix disagrees with boxes")  # the boxes decide the label
            if any(any(k in q for k in FATAL) for q in problems):
                exclude(r, r.source, "unparseable annotation: " + "; ".join(problems))
                continue
            recs.append(r)
    for split, stem in sorted(set(labels) - seen):
        exclude(f"{split}/labels/{stem}.txt", "fasdd-cv", "label file has no image")
    dup = Counter(r.uid for r in recs)
    if any(n > 1 for n in dup.values()):  # the same FASDD image exported twice (e.g. augmented copies)
        raise SystemExit(f"fasdd-cv: duplicate base names {[u for u, n in dup.items() if n > 1][:5]}")
    print(f"fasdd-cv: {len(recs)} records (class ids: fire {fire_id}, smoke {smoke_id})")
    return recs  # main() applies cap_fasdd_cv after the card check, which needs every image


def cap_fasdd_cv(recs: list[Record]) -> list[Record]:
    """Keep a seeded subset of FASDD_CV, by label category (from the boxes).

    Why: all 95k images would bring pyronet_v4 to about 156k images, and the
    training cache (128x128x3 uint8, 49 KB per image) would not fit in the 7 GB
    of WSL. The model is trained for fire only (user decision, 2026-12-06), so
    smoke-only images are not kept, and every fire-only image is kept.
    Dropped images are listed in exclusions.csv with the reason.
    """
    cats = defaultdict(list)
    for r in recs:
        cats[{(1, 0): "only_fire", (1, 1): "fire_and_smoke", (0, 1): "only_smoke", (0, 0): "none"}[(r.fire, r.smoke)]].append(r)
    kept = []
    for cat, rs in sorted(cats.items()):
        cap = FASDD_CV_KEEP[cat]
        rs = sorted(rs, key=lambda r: r.uid)
        if cap is not None and len(rs) > cap:
            random.Random(f"{SEED}-fasdd-cv-{cat}").shuffle(rs)
        n = len(rs) if cap is None else min(cap, len(rs))
        kept += rs[:n]
        for r in rs[n:]:
            exclude(r, r.source, f"FASDD_CV cap: {cat} keeps {n} of {len(rs)}"
                    + (" (smoke-only images are not used: fire-only training)" if cat == "only_smoke" else ""))
    print(f"fasdd-cv: kept {len(kept)} of {len(recs)} after the cap")
    return kept


def ingest_figlib() -> list[Record]:
    src = RAW / "figlib"
    archives = sorted(src.glob("*.tgz"))
    if not archives:
        print("figlib: no tgz files, skipped")
        return []
    recs = []
    for a in archives:
        m_ = FIGLIB_NAME.match(a.stem)
        if not m_:
            exclude(a.name, "figlib", "archive name does not match <date>_<fire>_<camera>")
            continue
        camera = m_.group(3)
        site = camera.split("-")[0]  # "rm-n-mobo-c" -> "rm": all headings of one site share a group
        with tarfile.open(a, "r:gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                p = Path(m.name)
                if p.name.startswith("._") or p.name == ".DS_Store":
                    exclude(f"{a.name}:{m.name}", "figlib", MAC_METADATA)
                    continue
                f_ = FIGLIB_FRAME.match(p.stem)
                if p.suffix.lower() != ".jpg" or not f_:
                    exclude(f"{a.name}:{m.name}", "figlib", "unexpected file in archive")
                    continue
                offset = int(f_.group(2))
                # FIgLib has no boxes. Offset 0 is the first frame in which HPWREN saw the
                # plume, so early positive frames can be very faint at 96x96 (label noise).
                recs.append(Record(f"figlib_{a.stem}_{p.stem}", "figlib", "", f"{a.name}:{p.name}",
                                   f"figlib-site:{site}", -1, int(offset >= 0), _bytes=tf.extractfile(m).read()))
    print(f"figlib: {len(recs)} records from {len(archives)} archives")
    return recs


def ingest_bowfire() -> list[Record]:
    """BoWFire (Chino et al., SIBGRAPI 2015), read straight from the release zip.

    Only the 226 full images in dataset/img are used: 119 fire, 107 non-fire, the
    non-fire ones chosen to look like fire (sunsets, red and yellow objects). The
    fire label comes from the ground-truth mask in dataset/gt (any white pixel =
    fire); the file name (fire### / not_fire###) is an independent check, and a
    disagreement is flagged. BoWFire does not annotate smoke, so smoke = -1.
    The 240 patches in train/ are 50x50 px crops, smaller than the 96x96 model
    input, so they are excluded. No scene or photographer ID is published: the
    natural group is the image itself, merged later by near-duplicate clusters.
    """
    import zipfile

    src = RAW / "bowfire" / "BoWFireDataset.zip"
    if not src.exists():
        print("bowfire: BoWFireDataset.zip missing, skipped")
        return []
    recs = []
    with zipfile.ZipFile(src) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        gts = {Path(n).name: n for n in names if "/dataset/gt/" in n and not Path(n).name.startswith("._")}
        for n in names:
            p = Path(n)
            if n.startswith("__MACOSX/") or p.name.startswith("._") or p.name == ".DS_Store":
                exclude(n, "bowfire", MAC_METADATA)
            elif p.parent.name == "train" and p.suffix.lower() == ".jpg":
                exclude(n, "bowfire", "50x50 training patch, smaller than the 96x96 model input")
            elif p.parent.name == "img" and p.suffix.lower() == ".png":
                gt_name = gts.get(f"{p.stem}_gt.png")
                uid = f"bowfire_{p.stem}"
                if gt_name is None:
                    exclude(Record(uid, "bowfire", "", n, "", -1, -1), "bowfire", "image has no ground-truth mask")
                    continue
                with Image.open(io.BytesIO(z.read(gt_name))) as g:
                    fire = int((np.asarray(g.convert("L")) > 127).any())
                r = Record(uid, "bowfire", "dataset", n, f"bowfire:{uid}", fire, -1, _bytes=z.read(n))
                if fire != int(p.stem.startswith("fire")):
                    r.flags.append("file-name prefix disagrees with mask")  # the mask decides the label
                recs.append(r)
            elif "/dataset/gt/" in n or p.suffix.lower() in (".txt", ".csv"):
                continue  # masks are read above; README and file lists are documentation
            else:
                exclude(n, "bowfire", "unexpected file in archive")
    print(f"bowfire: {len(recs)} records")
    return recs


def ingest_live() -> list[Record]:
    """Frames labelled in PyroNet Live (ml/fire_classifier/live_web.py, /label route).

    Layout: live_captures/<camera>/<YYYYMMDD>/<HHMMSS-mmm>.jpg plus a .json side
    file with the label given by the person watching. Only frames from the
    ESP32-CAM (device "esp32") are ingested; webcam frames are listed as
    exclusions because they do not come from the target sensor.

    Leakage group: camera and day. One camera's frames are near-identical within
    a day; across days the light, weather and haze change, so a split by day
    measures how the model does on later days at the same site, which is the
    deployment case. Frames from one camera on one day never span two splits.
    """
    src = RAW / "live_captures"
    sides = sorted(src.glob("*/*/*.json"))
    if not sides:
        print("live-captures: no labelled frames, skipped")
        return []
    recs = []
    for side in sides:
        camera, day = side.parent.parent.name, side.parent.name
        name = f"{camera}/{day}/{side.stem}.jpg"
        img = side.with_suffix(".jpg")
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except ValueError as e:
            exclude(name, "live-captures", f"unreadable side file: {e}")
            continue
        if not img.exists():
            exclude(name, "live-captures", "side file has no image")
            continue
        if meta.get("device") != "esp32":
            exclude(name, "live-captures", f"device {meta.get('device')!r}, not the ESP32-CAM sensor")
            continue
        fire, smoke = meta.get("fire"), meta.get("smoke")
        if fire not in (-1, 0, 1) or smoke not in (-1, 0, 1):
            exclude(name, "live-captures", f"unparseable annotation: fire={fire!r} smoke={smoke!r}")
            continue
        recs.append(Record(f"live_{camera}_{day}_{side.stem}", "live-captures", "", name,
                           f"live:{camera}:{day}", fire, smoke, _bytes=img.read_bytes()))
    print(f"live-captures: {len(recs)} records")
    return recs


# ---------------------------------------------------------------- audit
def decode_and_hash(recs: list[Record]) -> list[Record]:
    ok = []
    for i, r in enumerate(recs):
        if r._where is not None:
            path, offset, size = r._where
            with open(path, "rb") as f:
                f.seek(offset)
                r._bytes = f.read(size)
        try:
            with Image.open(io.BytesIO(r._bytes)) as im:
                im.verify()
            with Image.open(io.BytesIO(r._bytes)) as im:
                im.load()
                r.orig_w, r.orig_h = im.size
                rgb = im.convert("RGB")
                rgb.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        except Exception as e:
            exclude(r, r.source, f"corrupted image: {type(e).__name__}: {e}")
            continue
        r.sha256 = hashlib.sha256(r._bytes).hexdigest()
        r.phash = str(imagehash.phash(rgb))
        if min(r.orig_w, r.orig_h) < MIN_SIDE_FLAG:
            r.flags.append(f"small image {r.orig_w}x{r.orig_h}")
        d = OUT / "images" / r.source
        d.mkdir(parents=True, exist_ok=True)
        rgb.save(d / f"{r.uid}.jpg", quality=JPEG_QUALITY)
        r._bytes = b""  # free memory; raw bytes stay in data/raw
        ok.append(r)
        if (i + 1) % 5000 == 0:
            print(f"  decoded {i + 1}/{len(recs)}", flush=True)
    return ok


def drop_exact_duplicates(recs: list[Record]) -> tuple[list[Record], list[dict]]:
    by_sha: dict[str, list[Record]] = defaultdict(list)
    for r in recs:
        by_sha[r.sha256].append(r)
    keep, conflicts = [], []
    for sha, rs in by_sha.items():
        keep.append(rs[0])
        labels = {(x.fire, x.smoke) for x in rs}
        for x in rs[1:]:
            exclude(x, x.source, f"exact duplicate of {rs[0].uid}")
            (OUT / "images" / x.source / f"{x.uid}.jpg").unlink(missing_ok=True)
        if len(labels) > 1:
            conflicts.append({"uids": [x.uid for x in rs], "labels": sorted(labels)})
            rs[0].flags.append("duplicate copies carried different labels: " + str(sorted(labels)))
    return keep, conflicts


def near_duplicate_pairs(recs: list[Record]) -> list[tuple[int, int]]:
    h = np.array([int(r.phash, 16) for r in recs], dtype=np.uint64)
    pairs = []
    for i in range(0, len(h), 512):
        block = h[i : i + 512, None] ^ h[None, :]
        d = np.bitwise_count(block)
        a, b = np.nonzero(d <= NEAR_DUP_HAMMING)
        for x, y in zip(a + i, b):
            if x < y:
                pairs.append((int(x), int(y)))
    return pairs


# ---------------------------------------------------------------- group
class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def assign_groups(recs: list[Record], pairs: list[tuple[int, int]]) -> dict[str, str]:
    dsu = DSU()
    for r in recs:
        dsu.find(r.group)
    for a, b in pairs:
        dsu.union(recs[a].group, recs[b].group)
    return {r.uid: dsu.find(r.group) for r in recs}


# ---------------------------------------------------------------- split
def load_pins() -> dict[str, str]:
    if PIN_SPLITS is None or not PIN_SPLITS.exists():
        return {}
    df = pd.read_csv(PIN_SPLITS)
    return dict(zip(df.uid, df.split))


def drop_pin_bridges(recs: list[Record], pairs: list[tuple[int, int]], pins: dict[str, str]):
    """Remove new images that would join pinned images of two different splits.

    A group must sit in one split, and pinned images cannot move. When near
    duplicates chain pinned images of different splits together through new
    (unpinned) images, the unpinned images of that group are excluded. The
    pinned images are then linked only by the pairs they already had in the
    pinned build, where they were in one split by construction."""
    final_group = assign_groups(recs, pairs)
    seen: dict[str, set] = defaultdict(set)
    for r in recs:
        if r.uid in pins:
            seen[final_group[r.uid]].add(pins[r.uid])
    bad = {g for g, s in seen.items() if len(s) > 1}
    if not bad:
        return recs, pairs, final_group, 0
    new_index, kept = {}, []
    for i, r in enumerate(recs):
        if final_group[r.uid] in bad and r.uid not in pins:
            exclude(r, r.source, "near-duplicate chain links pinned images of different splits")
            (OUT / "images" / r.source / f"{r.uid}.jpg").unlink(missing_ok=True)
        else:
            new_index[i] = len(kept)
            kept.append(r)
    pairs = [(new_index[a], new_index[b]) for a, b in pairs if a in new_index and b in new_index]
    return kept, pairs, assign_groups(kept, pairs), len(recs) - len(kept)


def greedy_split(recs: list[Record], final_group: dict[str, str], pins: dict[str, str] | None = None) -> dict[str, str]:
    """Assign whole groups to splits, balancing each source separately.

    A group that contains a pinned image takes that image's split. A group can
    hold images of several sources (cross-source near duplicates); once one
    source's pass has placed it, the other sources' passes keep that split."""
    rng = random.Random(SEED)
    split_of: dict[str, str] = {}
    fixed = {final_group[r.uid]: pins[r.uid] for r in recs if pins and r.uid in pins}
    by_source = defaultdict(list)
    for r in recs:
        by_source[r.source].append(r)
    for source, rs in sorted(by_source.items()):
        groups = defaultdict(list)
        for r in rs:
            groups[final_group[r.uid]].append(r)

        def vec(members):
            return np.array(
                [len(members), sum(m.smoke == 1 for m in members), sum(m.fire == 1 for m in members),
                 sum(m.smoke != 1 and m.fire != 1 for m in members)], dtype=float)

        total = vec(rs)
        total[total == 0] = 1
        cur = {s: np.zeros(4) for s in SPLIT_FRACTIONS}
        keys = sorted(groups)
        rng.shuffle(keys)
        keys.sort(key=lambda k: -len(groups[k]))  # big groups first, stable within ties
        keys.sort(key=lambda k: k not in fixed)  # groups with a fixed split first (stable sort)
        for k in keys:
            g = vec(groups[k])
            if k in fixed:
                s = fixed[k]
            else:
                deficit = {s: ((SPLIT_FRACTIONS[s] * total - cur[s]) / total) @ (g / total) for s in SPLIT_FRACTIONS}
                s = max(deficit, key=deficit.get)
                fixed[k] = s
            cur[s] += g
            for m in groups[k]:
                split_of[m.uid] = s
    return split_of


# ---------------------------------------------------------------- write
def dist(df: pd.DataFrame) -> dict:
    return {
        "images": int(len(df)),
        "fire=1": int((df.fire == 1).sum()), "fire=0": int((df.fire == 0).sum()), "fire=-1": int((df.fire == -1).sum()),
        "smoke=1": int((df.smoke == 1).sum()), "smoke=0": int((df.smoke == 0).sum()), "smoke=-1": int((df.smoke == -1).sum()),
        "fire_and_smoke": int(((df.fire == 1) & (df.smoke == 1)).sum()),
        "neither_positive": int(((df.fire != 1) & (df.smoke != 1)).sum()),
    }


def main() -> None:
    if OUT.exists():  # generated output only; raw data is never touched
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    # One source at a time: ingest, check against the official figures (before any
    # exclusion beyond parse errors), then decode, so that the raw bytes of only one
    # source are in memory. The order is fixed: among exact duplicates the first copy is kept.
    recs, ingested, checks = [], Counter(), {}
    for ingest in (ingest_pyro_sdis, ingest_dfire, ingest_fasdd, ingest_fasdd_cv, ingest_figlib, ingest_bowfire,
                   ingest_live):
        rs = ingest()
        ingested.update(r.source for r in rs)
        source_checks(rs, checks)
        if ingest is ingest_fasdd_cv and rs:
            rs = cap_fasdd_cv(rs)
            checks["fasdd-cv"]["cap"] = {"keep_per_category": FASDD_CV_KEEP, "kept": len(rs)}
        print(f"decoding and hashing {len(rs)} images", flush=True)
        recs += decode_and_hash(rs)
    if not recs:
        raise SystemExit("no sources found in data/raw")
    finish(recs, ingested, checks)


def source_checks(recs: list[Record], checks: dict) -> None:
    """Mirror / card consistency checks for the sources present in recs."""
    df_ = [r for r in recs if r.source == "d-fire"]
    if df_:
        checks["d-fire"] = {
            "official": DFIRE_OFFICIAL,
            "observed": {
                "images": len(df_) + sum(1 for e in exclusions if e["source"] == "d-fire"
                                         and e["reason"].startswith(("unparseable", "image has no label"))),
                "only_fire": sum(r.fire == 1 and r.smoke == 0 for r in df_),
                "only_smoke": sum(r.fire == 0 and r.smoke == 1 for r in df_),
                "fire_and_smoke": sum(r.fire == 1 and r.smoke == 1 for r in df_),
                "none": sum(r.fire == 0 and r.smoke == 0 for r in df_),
                "fire_boxes(class 1)": sum(r.n_fire_boxes for r in df_),
                "smoke_boxes(class 0)": sum(r.n_smoke_boxes for r in df_),
            },
        }
    ps = [r for r in recs if r.source == "pyro-sdis"]
    if ps:
        checks["pyro-sdis"] = {
            "official": PYRO_OFFICIAL,
            "observed": {
                "images": len(ps) + sum(1 for e in exclusions if e["source"] == "pyro-sdis"),
                "with_smoke": sum(r.smoke == 1 for r in ps),
                "smoke_instances": sum(r.n_smoke_boxes for r in ps),
                "without_smoke": sum(r.smoke == 0 for r in ps),
            },
            "official_split_site_overlap": sorted(
                {r.group for r in ps if r.source_split == "train"} & {r.group for r in ps if r.source_split == "val"}),
        }
    fa = [r for r in recs if r.source == "fasdd-uav"]
    if fa:
        prefix = Counter((r.orig_name.split("_")[0], f"fire={r.fire} smoke={r.smoke}") for r in fa)
        checks["fasdd-uav"] = {
            "official": FASDD_OFFICIAL,
            "observed": {
                "images": len(fa) + sum(1 for e in exclusions if e["source"] == "fasdd-uav"
                                        and e["reason"].startswith(("unparseable", "image has no label"))),
                "split": dict(Counter(r.source_split for r in fa)),
                "boxes(class 0 read as fire)": sum(r.n_fire_boxes for r in fa),
                "boxes(class 1 read as smoke)": sum(r.n_smoke_boxes for r in fa),
                # Independent check of the class ids: the file-name prefix states the content.
                "file_name_prefix_vs_labels": {f"{a} -> {b}": n for (a, b), n in sorted(prefix.items())},
            },
        }
    fg = [r for r in recs if r.source == "figlib"]
    if fg:
        checks["figlib"] = {
            "official": "none: a subset chosen by ml/data_tools/download_figlib.py (data/raw/figlib/_download_manifest.json)",
            "observed": {
                "images": len(fg), "sites": len({r.group for r in fg}),
                "sequences": len({r.orig_name.split(":")[0] for r in fg}),
                "smoke=1 (offset >= 0)": sum(r.smoke == 1 for r in fg),
                "smoke=0 (offset < 0)": sum(r.smoke == 0 for r in fg),
            },
        }
    fc = [r for r in recs if r.source == "fasdd-cv"]
    if fc:
        prefix = Counter((r.uid.split("_")[1], f"fire={r.fire} smoke={r.smoke}") for r in fc)
        checks["fasdd-cv"] = {
            "official": FASDD_CV_CARD,
            "observed": {
                "images": len(fc) + sum(1 for e in exclusions if e["source"] == "fasdd-cv"
                                        and e["reason"].startswith(("unparseable", "image has no label"))),
                "only_fire": sum(r.fire == 1 and r.smoke == 0 for r in fc),
                "only_smoke": sum(r.fire == 0 and r.smoke == 1 for r in fc),
                "fire_and_smoke": sum(r.fire == 1 and r.smoke == 1 for r in fc),
                "none": sum(r.fire == 0 and r.smoke == 0 for r in fc),
                "split": dict(Counter(r.source_split for r in fc)),
                "file_name_prefix_vs_labels": {f"{a} -> {b}": n for (a, b), n in sorted(prefix.items())},
            },
        }
    bw = [r for r in recs if r.source == "bowfire"]
    if bw:
        checks["bowfire"] = {
            "official": BOWFIRE_OFFICIAL,
            "observed": {
                "images": len(bw) + sum(1 for e in exclusions if e["source"] == "bowfire"
                                        and e["reason"].startswith("image has no ground-truth")),
                "fire (mask)": sum(r.fire == 1 for r in bw),
                "not_fire (mask)": sum(r.fire == 0 for r in bw),
                "file_name_prefix_disagrees": sum("file-name prefix disagrees with mask" in r.flags for r in bw),
                "train_patches_excluded": sum(1 for e in exclusions if e["source"] == "bowfire"
                                              and e["reason"].startswith("50x50")),
            },
        }
    lc = [r for r in recs if r.source == "live-captures"]
    if lc:
        checks["live-captures"] = {
            "official": "none: frames labelled in PyroNet Live (data/raw/live_captures)",
            "observed": {
                "images": len(lc),
                "cameras": len({r.group.split(":")[1] for r in lc}),
                "camera_days": len({r.group for r in lc}),
                "labels": {f"fire={a} smoke={b}": n for (a, b), n in sorted(Counter((r.fire, r.smoke) for r in lc).items())},
                "webcam_frames_excluded": sum(1 for e in exclusions if e["source"] == "live-captures"
                                              and e["reason"].startswith("device")),
            },
        }


def finish(recs: list[Record], ingested: Counter, checks: dict) -> None:
    recs, conflicts = drop_exact_duplicates(recs)
    print("near-duplicate search", flush=True)
    pairs = near_duplicate_pairs(recs)
    pins = load_pins()
    recs, pairs, final_group, n_bridges = drop_pin_bridges(recs, pairs, pins)
    cross = Counter(tuple(sorted((recs[a].source, recs[b].source))) for a, b in pairs)
    split_of = greedy_split(recs, final_group, pins)
    pin_moved = sum(1 for r in recs if r.uid in pins and split_of[r.uid] != pins[r.uid])
    pin_missing = set(pins) - {r.uid for r in recs}


    rows = []
    for r in recs:
        d = asdict(r)
        d.pop("_bytes", None)
        d.pop("_where", None)
        d["flags"] = " | ".join(r.flags)
        d["group"] = final_group[r.uid]
        d["natural_group"] = r.group
        d["split"] = split_of[r.uid]
        d["path"] = f"images/{r.source}/{r.uid}.jpg"
        rows.append(d)
    df = pd.DataFrame(rows)
    df.drop(columns=["split"]).to_csv(OUT / "labels.csv", index=False)
    df[["uid", "split", "group"]].to_csv(OUT / "splits.csv", index=False)
    ex = pd.DataFrame(exclusions, columns=["uid", "source", "orig_name", "reason"])
    ex.to_csv(OUT / "exclusions.csv", index=False)

    gsize = df.groupby("group").size()
    report = {
        "version": VERSION,
        "seed": SEED,
        "split_fractions": SPLIT_FRACTIONS,
        "near_dup_hamming": NEAR_DUP_HAMMING,
        "ingested": dict(ingested),
        "kept": dist(df),
        "kept_by_source": {s: dist(g) for s, g in df.groupby("source")},
        "by_split": {s: dist(g) for s, g in df.groupby("split")},
        "by_split_source": {f"{a}/{b}": dist(g) for (a, b), g in df.groupby(["split", "source"])},
        "exclusions_by_reason": Counter(e["reason"].split(":")[0].split(" of ")[0] for e in exclusions),
        "exact_duplicate_label_conflicts": conflicts,
        "near_duplicate_pairs": len(pairs),
        "near_duplicate_pairs_by_source": {f"{a}|{b}": n for (a, b), n in cross.items()},
        "groups": int(len(gsize)),
        "largest_groups": {k: int(v) for k, v in gsize.sort_values(ascending=False).head(10).items()},
        "flagged_images": int((df["flags"] != "").sum()),
        "flag_kinds": Counter(re.sub(r"\d+", "N", re.sub(r"^line \d+: ", "", f))
                              for fl in df["flags"] if fl for f in fl.split(" | ")),
        "source_checks": checks,
        "leakage_check_groups_in_multiple_splits": int((df.groupby("group").split.nunique() > 1).sum()),
        "pinned_splits": {
            "file": f"{PIN_SPLITS.parent.name}/{PIN_SPLITS.name}" if pins else None,
            "pinned_images": len(pins),
            "pinned_images_whose_split_changed": pin_moved,  # must be 0
            "pinned_images_missing_from_this_build": len(pin_missing),  # must be 0
            "new_images_excluded_as_bridges_between_pinned_splits": n_bridges,
        },
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=1, default=int), encoding="utf-8")
    write_markdown(report)
    print(json.dumps(report["kept"], indent=1))
    print("done:", OUT)


def write_markdown(rep: dict) -> None:
    def table(d: dict) -> str:
        cols = ["images", "fire=1", "fire=0", "fire=-1", "smoke=1", "smoke=0", "smoke=-1", "fire_and_smoke", "neither_positive"]
        out = "| set | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols) + "\n"
        for k, v in d.items():
            out += f"| {k} | " + " | ".join(str(v[c]) for c in cols) + " |\n"
        return out

    md = [f"# Dataset report: {rep['version']}", "",
          "Generated by `ml/data_tools/build_dataset.py`. Do not edit by hand; rerun the script.", "",
          f"Seed {rep['seed']}, split fractions {rep['split_fractions']}, near-duplicate pHash distance <= {rep['near_dup_hamming']}.", "",
          "Label values: 1 = annotated present, 0 = annotated absent, -1 = not annotated by the source (mask in loss).", "",
          "## Images kept, by source", "", table({"all": rep["kept"], **rep["kept_by_source"]}), "",
          "## Splits", "", table(rep["by_split"]), "", table(rep["by_split_source"]), "",
          f"Groups: {rep['groups']}. Groups that appear in more than one split: "
          f"{rep['leakage_check_groups_in_multiple_splits']} (must be 0).", "",
          "Pinned splits (images of the earlier version keep their split):", "", "```",
          json.dumps(rep["pinned_splits"], indent=1), "```", "",
          "Largest leakage groups (images):", "", "```", json.dumps(rep["largest_groups"], indent=1), "```", "",
          "## Exclusions", "", f"Ingested: {rep['ingested']}", "", "```", json.dumps(rep["exclusions_by_reason"], indent=1), "```", "",
          "Every excluded file is listed with its reason in `data/processed/" + rep["version"] + "/exclusions.csv`.", "",
          f"Exact duplicates whose copies had different labels: {len(rep['exact_duplicate_label_conflicts'])}.", "",
          "## Near duplicates", "", f"Pairs: {rep['near_duplicate_pairs']}", "", "```",
          json.dumps(rep["near_duplicate_pairs_by_source"], indent=1), "```",
          "Near duplicates are kept but forced into the same split through their group.", "",
          "## Annotation flags (images kept)", "", f"Flagged images: {rep['flagged_images']}", "", "```",
          json.dumps(rep["flag_kinds"], indent=1), "```", "",
          "## Checks against official figures", "", "```", json.dumps(rep["source_checks"], indent=1), "```", ""]
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    main()
