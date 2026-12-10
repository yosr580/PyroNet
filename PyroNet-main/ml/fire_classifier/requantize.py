# Author: Oussama Ben Henia — 2026
"""Re-export a trained run to int8 with different calibration sets and compare.

The int8 converter sets each tensor's range from a representative dataset.
train.py uses 300 random training images; this script tries larger sets drawn
evenly from each (source, fire, smoke) label combination, and reports test AUC
and precision/recall for each, with thresholds chosen on the int8 model's own
validation outputs. The float model is the reference.

It also writes per-image test predictions (float and every int8 variant) to
<run>/test_predictions.csv for later analysis.

Usage (repository root, Windows venv; inference only):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/fire_classifier/requantize.py ml/fire_classifier/runs/<run>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import tensorflow as tf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train as T  # noqa: E402  (same data loading, metrics and export code)

CAL_SIZES = [300, 1000, 2000]


def stratified_indices(df: pd.DataFrame, n: int, seed: int) -> np.ndarray:
    """Draw about n rows spread evenly over (source, fire, smoke) strata."""
    rng = np.random.default_rng(seed)
    strata = list(df.groupby(["source", "fire", "smoke"]).indices.values())
    per = int(np.ceil(n / len(strata)))
    picks = [rng.choice(ix, size=min(per, len(ix)), replace=False) for ix in strata]
    out = np.concatenate(picks)
    rng.shuffle(out)
    return out[:n]


def main(run: Path) -> None:
    model = tf.keras.models.load_model(run / "model.keras", compile=False)
    xtr, _, dtr = T.load_split("train", None)
    xva, yva, dva = T.load_split("val", None)
    xte, yte, dte = T.load_split("test", None)

    pva = model.predict(T.dataset(xva, yva, False, 256), verbose=0)
    pte = model.predict(T.dataset(xte, yte, False, 256), verbose=0)
    thr = T.choose_thresholds(yva, pva)
    results = {"float": {"test": T.evaluate(yte, pte, thr, dte), "thresholds": thr}}
    preds = pd.DataFrame({"uid": dte.uid, "source": dte.source, "fire": yte[:, 0], "smoke": yte[:, 1],
                          "p_fire_float": pte[:, 0], "p_smoke_float": pte[:, 1]})

    variants = [("random300", np.random.default_rng(T.SEED).choice(len(xtr), size=300, replace=False))]
    variants += [(f"strat{n}", stratified_indices(dtr, n, T.SEED)) for n in CAL_SIZES]
    for name, idx in variants:
        path = run / f"pyronet_int8_{name}.tflite"
        info = T.export_int8(model, xtr[idx], path)
        pva8 = T.predict_int8(path, xva)
        pte8 = T.predict_int8(path, xte)
        thr8 = T.choose_thresholds(yva, pva8)
        results[name] = {"n_calibration": int(len(idx)), "bytes": info["bytes"], "ops": info["ops"],
                         "thresholds": thr8, "test": T.evaluate(yte, pte8, thr8, dte),
                         "mean_abs_diff_vs_float": round(float(np.abs(pte8 - pte).mean()), 4),
                         "max_abs_diff_vs_float": round(float(np.abs(pte8 - pte).max()), 4)}
        preds[f"p_fire_{name}"], preds[f"p_smoke_{name}"] = pte8[:, 0], pte8[:, 1]
        print(name, "done", flush=True)

    (run / "requantize.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    preds.to_csv(run / "test_predictions.csv", index=False)

    rows = []
    for name, r in results.items():
        t = r["test"]
        rows.append({
            "variant": name,
            "fire_auc": t["fire"]["auc"], "fire_P": t["fire"]["best_f1"]["precision"], "fire_R": t["fire"]["best_f1"]["recall"],
            "smoke_auc": t["smoke"]["auc"], "smoke_P": t["smoke"]["best_f1"]["precision"], "smoke_R": t["smoke"]["best_f1"]["recall"],
            "smoke_auc_dfire": t["smoke"]["by_source"]["d-fire"]["auc"],
            "smoke_auc_pyro": t["smoke"]["by_source"]["pyro-sdis"]["auc"],
            "mean_diff": r.get("mean_abs_diff_vs_float", 0.0), "bytes": r.get("bytes", ""),
        })
    print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
