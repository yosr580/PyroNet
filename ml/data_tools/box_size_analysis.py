# Author: Oussama Ben Henia — 2026
"""Measure smoke and fire box sizes as the 96x96 model sees them.

The model squashes the whole frame to 96x96, so a box of normalised width w and
height h covers about (96*w) x (96*h) pixels at the model input. This script
reports that size per source and class, and, when a run's
test_predictions.csv exists, the smoke AUC per box-size bin, to test whether
small plumes explain the weak Pyro-SDIS smoke results.

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/box_size_analysis.py [ml/fire_classifier/runs/<run>]
"""
from __future__ import annotations

import json
import sys
import tarfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
IMG = 96


def boxes(text: str) -> list[tuple[int, float, float]]:
    out = []
    for line in (text or "").splitlines():
        p = line.split()
        if len(p) == 5:
            try:
                out.append((int(float(p[0])), float(p[3]), float(p[4])))
            except ValueError:
                pass
    return out


def collect() -> pd.DataFrame:
    rows = []
    for f in sorted((RAW / "pyro-sdis" / "data").glob("*.parquet")):
        t = pq.read_table(f, columns=["image_name", "annotations"]).to_pylist()
        for r in t:
            uid = "psdis_" + Path(r["image_name"]).stem
            for c, w, h in boxes(r["annotations"]):
                rows.append((uid, "pyro-sdis", "smoke", w, h))
    for t in sorted((RAW / "d-fire" / "mirror").glob("*.tar")):
        with tarfile.open(t) as tf:
            for m in tf.getmembers():
                p = Path(m.name)
                if m.isfile() and p.parent.name == "labels" and p.suffix == ".txt" and not p.name.startswith("._"):
                    txt = tf.extractfile(m).read().decode("utf-8", "replace")
                    for c, w, h in boxes(txt):
                        rows.append(("dfire_" + p.stem, "d-fire", "smoke" if c == 0 else "fire", w, h))
    df = pd.DataFrame(rows, columns=["uid", "source", "cls", "w", "h"])
    df["w96"], df["h96"] = df.w * IMG, df.h * IMG
    df["min_side96"] = np.minimum(df.w96, df.h96)
    df["area_frac"] = df.w * df.h
    return df


def auc(y, p):
    order = np.argsort(p, kind="mergesort")
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    _, inv, cnt = np.unique(p, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, weights=ranks)
    ranks = (sums / cnt)[inv]
    pos = y == 1
    n1, n0 = pos.sum(), (~pos).sum()
    return float((ranks[pos].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else float("nan")


def main(run: Path | None) -> None:
    df = collect()
    q = [0.1, 0.25, 0.5, 0.75, 0.9]
    summary = {}
    for (s, c), g in df.groupby(["source", "cls"]):
        summary[f"{s}/{c}"] = {
            "boxes": int(len(g)),
            "min_side_px96_quantiles": dict(zip(map(str, q), np.round(g.min_side96.quantile(q).to_numpy(), 1).tolist())),
            "share_min_side_below_3px": round(float((g.min_side96 < 3).mean()), 3),
            "share_min_side_below_5px": round(float((g.min_side96 < 5).mean()), 3),
            "area_pct_median": round(float(g.area_frac.median() * 100), 3),
        }
    print(json.dumps(summary, indent=1))
    out = {"box_sizes": summary}

    if run and (run / "test_predictions.csv").exists():
        pr = pd.read_csv(run / "test_predictions.csv")
        # Largest smoke box per image decides its size bin.
        big = df[df.cls == "smoke"].groupby("uid").min_side96.max().rename("smoke_side96")
        pr = pr.merge(big, left_on="uid", right_index=True, how="left")
        cols = [c for c in pr.columns if c.startswith("p_smoke_")]
        bins = [0, 3, 5, 8, 15, 1e9]
        labels = ["<3px", "3-5px", "5-8px", "8-15px", ">=15px"]
        res = {}
        for src in ["pyro-sdis", "d-fire"]:
            s = pr[pr.source == src]
            neg = s[s.smoke == 0]
            pos = s[s.smoke == 1].copy()
            pos["bin"] = pd.cut(pos.smoke_side96, bins, labels=labels, right=False)
            res[src] = {}
            for b in labels:
                pb = pos[pos.bin == b]
                if len(pb) < 20:
                    continue
                y = np.r_[np.ones(len(pb)), np.zeros(len(neg))]
                res[src][b] = {"n_pos": int(len(pb)), "n_neg": int(len(neg)),
                               **{c.replace("p_smoke_", "auc_"): round(auc(y, np.r_[pb[c], neg[c]]), 3) for c in cols}}
        print(json.dumps(res, indent=1))
        out["smoke_auc_by_box_size"] = res
        (run / "box_size_analysis.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
