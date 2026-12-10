# Author: Oussama Ben Henia — 2026
"""Self-test for build_dataset.py on a small synthetic dataset.

Builds fake Pyro-SDIS parquet and D-Fire tar files in a temporary folder with
known defects, runs the builder on them, and checks that each defect is
detected and that no leakage group spans two splits.

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/selftest_build.py
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from PIL import Image

HERE = Path(__file__).resolve().parent


def lab_of(labels: pd.DataFrame, uid: str) -> tuple[int, int]:
    return tuple(int(v) for v in labels.set_index("uid").loc[uid, ["fire", "smoke"]])


def jpeg(seed: int, size=(200, 150)) -> bytes:
    rng = np.random.default_rng(seed)
    # Smooth random field so pHash is stable and distinct between seeds.
    small = rng.integers(0, 255, (6, 8, 3), dtype=np.uint8)
    im = Image.fromarray(small).resize(size, Image.Resampling.BICUBIC)
    b = io.BytesIO()
    im.save(b, format="JPEG", quality=95)
    return b.getvalue()


def write_tar(path: Path, files: dict[str, bytes], gz: bool = False) -> None:
    with tarfile.open(path, "w:gz" if gz else "w") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))


def run_build(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", "-X", "utf8", str(HERE / "build_dataset.py")], env=env,
                          capture_output=True, text=True)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pyronet_selftest_"))
    raw, out, rep = tmp / "raw", tmp / "out", tmp / "report.md"
    (raw / "pyro-sdis" / "data").mkdir(parents=True)
    (raw / "d-fire" / "mirror").mkdir(parents=True)

    # Pyro-SDIS: 3 cameras x 4 images; camera C appears in both official splits.
    rows = {"train": [], "val": []}
    k = 0
    for cam in ["A-10", "B-20", "C-30"]:
        for j in range(4):
            split = "val" if (cam == "C-30" and j == 3) else "train"
            ann = "0 0.5 0.5 0.1 0.1" if j % 2 == 0 else ""
            rows[split].append({"image": {"bytes": jpeg(100 + k), "path": None}, "annotations": ann,
                                "image_name": f"p_{cam}_{j}.jpg", "partner": "sdis", "camera": cam, "date": "2025"})
            k += 1
    rows["train"][1]["annotations"] = "0 0.5 0.5"  # malformed line -> exclusion
    for cam in ["X-1", "X-200"]:  # two headings of one site
        rows["train"].append({"image": {"bytes": jpeg(900 + len(cam)), "path": None}, "annotations": "",
                              "image_name": f"p_{cam}_0.jpg", "partner": "sdis", "camera": cam, "date": "2025"})
    for split, rs in rows.items():
        pq.write_table(pa.Table.from_pylist(rs), raw / "pyro-sdis" / "data" / f"{split}-00000-of-00001.parquet")

    # D-Fire: 10 images with assorted defects.
    files = {}
    for i in range(10):
        files[f"train/images/d{i}.jpg"] = jpeg(500 + i)
        files[f"train/labels/d{i}.txt"] = ["1 0.5 0.5 0.2 0.2", "0 0.5 0.5 0.2 0.2", ""][i % 3].encode()
    files["train/images/d8.jpg"] = b"not a jpeg"                     # corrupted
    files["train/images/d9.jpg"] = files["train/images/d0.jpg"]       # exact duplicate of d0
    files["train/labels/d9.txt"] = b""                                # ... with a different label
    files["train/images/d7.jpg"] = jpeg(500 + 6, size=(201, 151))    # near duplicate of d6
    del files["train/labels/d5.txt"]                                  # missing label
    files["train/labels/orphan.txt"] = b"0 0.5 0.5 0.1 0.1"           # label without image
    files["train/labels/d4.txt"] = b"1 0.5 0.5 0.0 0.2"               # zero-width box (flag only)
    files["train/images/._d2.jpg"] = b"AppleDouble-header"  # macOS metadata
    files["train/labels/._d2.txt"] = b"AppleDouble-header"
    files["train/.DS_Store"] = b"Bud1"
    write_tar(raw / "d-fire" / "mirror" / "train.tar", files)

    # FASDD_UAV: classes 0 = fire, 1 = smoke (reverse of D-Fire); images and labels in two tars.
    (raw / "fasdd" / "mirror").mkdir(parents=True)
    fa_lab = {"annotations/YOLO_UAV/labels/fire_UAV000001.txt": b"0 0.5 0.5 0.1 0.1",
              "annotations/YOLO_UAV/labels/smoke_UAV000002.txt": b"1 0.5 0.5 0.1 0.1",
              "annotations/YOLO_UAV/labels/bothFireAndSmoke_UAV000003.txt": b"0 0.5 0.5 0.1 0.1\n1 0.2 0.2 0.1 0.1",
              "annotations/YOLO_UAV/labels/neitherFireNorSmoke_UAV000004.txt": b"",
              "annotations/YOLO_UAV/labels/fire_UAV000005.txt": b"1 0.5 0.5 0.1 0.1",  # prefix disagrees
              "annotations/YOLO_UAV/._labels": b"AppleDouble-header",
              "annotations/YOLO_UAV/train.txt": b"./images/fire_UAV000001.jpg\n./images/smoke_UAV000002.jpg\n",
              "annotations/YOLO_UAV/val.txt": b"./images/bothFireAndSmoke_UAV000003.jpg\n",
              "annotations/YOLO_UAV/test.txt": b"./images/neitherFireNorSmoke_UAV000004.jpg\n./images/fire_UAV000005.jpg\n"}
    write_tar(raw / "fasdd" / "mirror" / "annotations.tar", fa_lab)
    fa_img = {f"images/{Path(n).stem}.jpg": jpeg(700 + i) for i, n in enumerate(fa_lab) if "/labels/" in n and "._" not in n}
    fa_img["images/._fire_UAV000001.jpg"] = b"AppleDouble-header"
    # Cross-source near duplicate: this FASDD image is D-Fire's d6 at another size.
    fa_lab["annotations/YOLO_UAV/labels/smoke_UAV000006.txt"] = b"1 0.5 0.5 0.1 0.1"
    fa_lab["annotations/YOLO_UAV/train.txt"] += b"./images/smoke_UAV000006.jpg\n"
    write_tar(raw / "fasdd" / "mirror" / "annotations.tar", fa_lab)
    fa_img["images/smoke_UAV000006.jpg"] = jpeg(500 + 6, size=(202, 152))
    write_tar(raw / "fasdd" / "mirror" / "images.tar", fa_img)

    # FIgLib: two headings of site "rm" and one of site "sp"; offset >= 0 means smoke.
    (raw / "figlib").mkdir(parents=True)
    for j, cam in enumerate(["rm-n-mobo-c", "rm-s-mobo-c", "sp-e-mobo-c"]):
        seq = f"20250101_TestFire_{cam}"
        write_tar(raw / "figlib" / f"{seq}.tgz",
                  {f"Data/{seq}/{1700000000 + k}_{off:+06d}.jpg": jpeg(800 + 10 * j + k)
                   for k, off in enumerate([-120, -60, 0, 60])}, gz=True)

    # BoWFire: labels from the masks; one image whose mask contradicts its name,
    # one without a mask, a 50x50 training patch, macOS metadata and a README.
    def png(arr: np.ndarray) -> bytes:
        b = io.BytesIO()
        Image.fromarray(arr).save(b, format="PNG")
        return b.getvalue()
    def rgb_png(seed: int) -> bytes:
        return png(np.asarray(Image.open(io.BytesIO(jpeg(seed)))))
    white, black = np.zeros((150, 200), np.uint8), np.zeros((150, 200), np.uint8)
    white[40:60, 50:90] = 255
    (raw / "bowfire").mkdir(parents=True)
    with zipfile.ZipFile(raw / "bowfire" / "BoWFireDataset.zip", "w") as z:
        z.writestr("BoWFireDataset/README.txt", "test")
        z.writestr("BoWFireDataset/dataset.csv", "#Image\tGroundTruth")
        z.writestr("BoWFireDataset/dataset/img/fire000.png", rgb_png(1100))
        z.writestr("BoWFireDataset/dataset/gt/fire000_gt.png", png(white))
        z.writestr("BoWFireDataset/dataset/img/not_fire000.png", rgb_png(1101))
        z.writestr("BoWFireDataset/dataset/gt/not_fire000_gt.png", png(black))
        z.writestr("BoWFireDataset/dataset/img/fire001.png", rgb_png(1102))       # mask says no fire
        z.writestr("BoWFireDataset/dataset/gt/fire001_gt.png", png(black))
        z.writestr("BoWFireDataset/dataset/img/not_fire001.png", rgb_png(1103))   # no mask
        z.writestr("BoWFireDataset/train/fire01.jpg", jpeg(1104, size=(50, 50)))
        z.writestr("BoWFireDataset/dataset/img/.DS_Store", b"Bud1")
        z.writestr("__MACOSX/BoWFireDataset/dataset/img/._fire000.png", b"AppleDouble-header")

    # FASDD_CV (Roboflow export): data.yaml lists smoke first, so id 0 = smoke here and
    # the reader must take the ids from data.yaml. One prefix disagreement, one image
    # without a label, one label without an image.
    (raw / "fasdd" / "cv_mirror").mkdir(parents=True)
    rf = "_jpg.rf.0123abcd"
    with zipfile.ZipFile(raw / "fasdd" / "cv_mirror" / "FASDD_CV.zip", "w", zipfile.ZIP_STORED) as z:
        z.writestr("data.yaml", "train: ../train/images\nnc: 2\nnames: ['smoke', 'fire']\n")
        z.writestr("README.roboflow.txt", "export")
        for split, stem, lab, seed in [("train", "fire_CV000001", "1 0.5 0.5 0.1 0.1", 1200),
                                       ("train", "smoke_CV000002", "0 0.5 0.5 0.1 0.1", 1201),
                                       ("valid", "neitherFireNorSmoke_CV000003", "", 1202),
                                       ("test", "fire_CV000004", "0 0.5 0.5 0.1 0.1", 1203),
                                       ("test", "bothFireAndSmoke_CV000005", None, 1204)]:
            z.writestr(f"{split}/images/{stem}{rf}.jpg", jpeg(seed))
            if lab is not None:
                z.writestr(f"{split}/labels/{stem}{rf}.txt", lab)
        z.writestr(f"valid/labels/smoke_CV000009{rf}.txt", "0 0.5 0.5 0.1 0.1")

    # Live captures: one ESP32 camera on two days, one webcam frame, one side file without image,
    # one side file with an invalid label.
    def live(cam: str, day: str, stem: str, meta: dict, seed: int | None) -> None:
        d = raw / "live_captures" / cam / day
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{stem}.json").write_text(json.dumps(dict({"camera": cam}, **meta)), encoding="utf-8")
        if seed is not None:
            (d / f"{stem}.jpg").write_bytes(jpeg(seed))
    esp = {"device": "esp32"}
    live("cam1", "20261120", "101500-000", dict(esp, label="clear", fire=0, smoke=0), 1000)
    live("cam1", "20261120", "101600-000", dict(esp, label="smoke", fire=0, smoke=1), 1001)
    live("cam1", "20261121", "090000-000", dict(esp, label="fire", fire=1, smoke=-1), 1002)
    live("cam1", "20261121", "090100-000", dict(esp, label="clear", fire=0, smoke=0), None)   # no image
    live("cam1", "20261121", "090200-000", dict(esp, label="x", fire=2, smoke=0), 1003)       # bad label
    live("lap", "20261120", "120000-000", {"device": "webcam", "label": "clear", "fire": 0, "smoke": 0}, 1004)

    # First build keeps every FASDD_CV image; the pinned rebuild below uses the real cap.
    no_cap = json.dumps({"only_fire": None, "fire_and_smoke": None, "none": None, "only_smoke": None})
    env = dict(os.environ, PYRONET_RAW=str(raw), PYRONET_OUT=str(out), PYRONET_REPORT=str(rep),
               PYRONET_PIN_SPLITS="", PYRONET_FASDD_CV_KEEP=no_cap)
    r = run_build(env)
    if r.returncode:
        print(r.stdout, r.stderr)
        return 1
    labels = pd.read_csv(out / "labels.csv")
    splits = pd.read_csv(out / "splits.csv")
    ex = pd.read_csv(out / "exclusions.csv")
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    reasons = " || ".join(ex.reason)

    checks = {
        "malformed pyro line excluded": "unparseable annotation" in reasons and "p_A-10_1.jpg" in set(ex.orig_name),
        "corrupted image excluded": "corrupted image" in reasons,
        "exact duplicate excluded": "exact duplicate of dfire_d0" in reasons,
        "duplicate label conflict reported": len(report["exact_duplicate_label_conflicts"]) == 1,
        "missing label excluded": "image has no label file" in reasons,
        "orphan label reported": "label file has no image" in reasons,
        "zero-size box flagged, image kept": "zero/negative" in labels.set_index("uid").loc["dfire_d4", "flags"],
        "pyro fire label is -1": set(labels[labels.source == "pyro-sdis"].fire) == {-1},
        "dfire classes mapped (d0 fire, d1 smoke)": tuple(labels.set_index("uid").loc["dfire_d0", ["fire", "smoke"]]) == (1, 0)
        and tuple(labels.set_index("uid").loc["dfire_d1", ["fire", "smoke"]]) == (0, 1),
        "near duplicates share a group": splits.set_index("uid").loc["dfire_d6", "group"] == splits.set_index("uid").loc["dfire_d7", "group"],
        "site C official-split overlap reported": report["source_checks"]["pyro-sdis"]["official_split_site_overlap"] == ["pyro-sdis-site:C"],
        "cameras of one site share a group": splits.set_index("uid").loc["psdis_p_X-1_0", "group"] == splits.set_index("uid").loc["psdis_p_X-200_0", "group"],
        "no group spans two splits": report["leakage_check_groups_in_multiple_splits"] == 0,
        "every kept image written": all((out / p).exists() for p in labels.path),
        "report written": rep.exists(),
        "macOS metadata listed, not ingested": (ex[ex.source == "d-fire"].reason.str.startswith("macOS metadata").sum() == 3)
        and not labels.uid.str.contains(r"\._").any() and "unparseable" not in " ".join(ex[ex.orig_name.str.contains("._d2", regex=False)].reason),
        "dfire official image count excludes metadata": report["source_checks"]["d-fire"]["observed"]["images"] == 10,
        "fasdd classes mapped (0 fire, 1 smoke)": lab_of(labels, "fasdd_fire_UAV000001") == (1, 0)
        and lab_of(labels, "fasdd_smoke_UAV000002") == (0, 1) and lab_of(labels, "fasdd_bothFireAndSmoke_UAV000003") == (1, 1)
        and lab_of(labels, "fasdd_neitherFireNorSmoke_UAV000004") == (0, 0),
        "fasdd official split read": report["source_checks"]["fasdd-uav"]["observed"]["split"] == {"train": 3, "val": 1, "test": 2},
        "fasdd prefix disagreement flagged": "prefix disagrees" in labels.set_index("uid").loc["fasdd_fire_UAV000005", "flags"],
        "fasdd macOS metadata not ingested": not labels.uid.str.contains(r"\._").any()
        and ex[ex.source == "fasdd-uav"].reason.str.startswith("macOS metadata").sum() == 2,
        "figlib smoke from offset, fire -1": set(labels[labels.source == "figlib"].fire) == {-1}
        and lab_of(labels, "figlib_20250101_TestFire_rm-n-mobo-c_1700000001_-00060") == (-1, 0)
        and lab_of(labels, "figlib_20250101_TestFire_rm-n-mobo-c_1700000002_+00000") == (-1, 1),
        "cross-source near duplicate: same group, same split":
        splits.set_index("uid").loc["fasdd_smoke_UAV000006", "group"] == splits.set_index("uid").loc["dfire_d6", "group"]
        and splits.set_index("uid").loc["fasdd_smoke_UAV000006", "split"] == splits.set_index("uid").loc["dfire_d6", "split"],
        "figlib headings of one site share a group": splits.set_index("uid").loc["figlib_20250101_TestFire_rm-n-mobo-c_1700000000_-00120", "group"]
        == splits.set_index("uid").loc["figlib_20250101_TestFire_rm-s-mobo-c_1700000000_-00120", "group"],
        "live: ESP32 frames kept with side-file labels": lab_of(labels, "live_cam1_20261120_101500-000") == (0, 0)
        and lab_of(labels, "live_cam1_20261120_101600-000") == (0, 1) and lab_of(labels, "live_cam1_20261121_090000-000") == (1, -1),
        "live: webcam frame excluded": (ex.source.eq("live-captures") & ex.reason.str.startswith("device 'webcam'")).sum() == 1
        and not labels.uid.str.startswith("live_lap_").any(),
        "live: missing image and bad label excluded": "side file has no image" in reasons
        and (ex.source.eq("live-captures") & ex.reason.str.startswith("unparseable annotation")).sum() == 1,
        "live: one camera-day is one group": splits.set_index("uid").loc["live_cam1_20261120_101500-000", "group"]
        == splits.set_index("uid").loc["live_cam1_20261120_101600-000", "group"],
        "live: source check counts camera-days": report["source_checks"]["live-captures"]["observed"]["camera_days"] == 2,
        "bowfire: fire from mask, smoke -1": lab_of(labels, "bowfire_fire000") == (1, -1)
        and lab_of(labels, "bowfire_not_fire000") == (0, -1),
        "bowfire: mask decides, name disagreement flagged": lab_of(labels, "bowfire_fire001") == (0, -1)
        and "prefix disagrees with mask" in labels.set_index("uid").loc["bowfire_fire001", "flags"],
        "bowfire: missing mask, patch and metadata excluded":
        (ex.source.eq("bowfire") & ex.reason.str.startswith("image has no ground-truth")).sum() == 1
        and (ex.source.eq("bowfire") & ex.reason.str.startswith("50x50")).sum() == 1
        and (ex.source.eq("bowfire") & ex.reason.str.startswith("macOS metadata")).sum() == 2
        and not (ex.source.eq("bowfire") & ex.reason.str.startswith("unexpected")).any()
        and set(labels[labels.source == "bowfire"].uid) == {"bowfire_fire000", "bowfire_not_fire000", "bowfire_fire001"},
        "fasdd-cv: class ids from data.yaml": lab_of(labels, "fasddcv_fire_CV000001") == (1, 0)
        and lab_of(labels, "fasddcv_smoke_CV000002") == (0, 1) and lab_of(labels, "fasddcv_neitherFireNorSmoke_CV000003") == (0, 0),
        "fasdd-cv: boxes decide, prefix disagreement flagged": lab_of(labels, "fasddcv_fire_CV000004") == (0, 1)
        and "prefix disagrees" in labels.set_index("uid").loc["fasddcv_fire_CV000004", "flags"],
        "fasdd-cv: missing and orphan labels reported, metadata not excluded":
        (ex.source.eq("fasdd-cv") & ex.reason.str.startswith("image has no label")).sum() == 1
        and (ex.source.eq("fasdd-cv") & ex.reason.str.startswith("label file has no image")).sum() == 1
        and not (ex.source.eq("fasdd-cv") & ex.reason.str.startswith("unexpected")).any(),
        "fasdd-cv: lazily read images written": (out / "images" / "fasdd-cv" / "fasddcv_fire_CV000001.jpg").exists()
        and report["source_checks"]["fasdd-cv"]["observed"]["split"] == {"train": 2, "valid": 1, "test": 1},
        "bowfire: source check counts": report["source_checks"]["bowfire"]["observed"]["images"] == 4
        and report["source_checks"]["bowfire"]["observed"]["file_name_prefix_disagrees"] == 1,
    }

    # Second build with pinned splits: invert the first build's split of every
    # D-Fire image and require the rebuild to keep exactly the pinned split.
    pin = tmp / "pins.csv"
    pinned = splits[splits.uid.str.startswith("dfire_")].copy()
    pinned["split"] = pinned.split.map({"train": "test", "val": "train", "test": "val"})
    pinned[["uid", "split"]].to_csv(pin, index=False)
    out2 = tmp / "out2"
    r2 = run_build(dict(env, PYRONET_OUT=str(out2), PYRONET_PIN_SPLITS=str(pin),
                        PYRONET_FASDD_CV_KEEP=json.dumps({"only_fire": None, "fire_and_smoke": 0, "none": 0, "only_smoke": 0})))
    if r2.returncode:
        print(r2.stdout, r2.stderr)
        return 1
    s2 = pd.read_csv(out2 / "splits.csv").set_index("uid").split
    rep2 = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    checks["pinned images keep their split"] = all(s2[u] == s for u, s in zip(pinned.uid, pinned.split) if u in s2.index)
    checks["pinned report: none moved, none missing"] = (rep2["pinned_splits"]["pinned_images_whose_split_changed"] == 0
                                                        and rep2["pinned_splits"]["pinned_images_missing_from_this_build"] == 0)
    checks["pinned build: no group spans two splits"] = rep2["leakage_check_groups_in_multiple_splits"] == 0
    l2, ex2 = pd.read_csv(out2 / "labels.csv"), pd.read_csv(out2 / "exclusions.csv")
    checks["fasdd-cv cap: fire-only kept, smoke-only and others dropped with reason"] = (
        set(l2[l2.source == "fasdd-cv"].uid) == {"fasddcv_fire_CV000001"}
        and ex2.reason.str.contains("smoke-only images are not used").sum() == 2
        and rep2["source_checks"]["fasdd-cv"]["observed"]["images"] == 5
        and rep2["source_checks"]["fasdd-cv"]["cap"]["kept"] == 1)
    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    print(f"temp dir: {tmp}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
