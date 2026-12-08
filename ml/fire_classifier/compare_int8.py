# Author: Oussama Ben Henia — 2026
"""Compare int8 TFLite models on the same data split (fire output).

Usage (in WSL, through run_wsl_gpu.sh, with PYRONET_DATA set):
    PYRONET_DATA=pyronet_v4 bash ml/fire_classifier/run_wsl_gpu.sh \
        ml/fire_classifier/compare_int8.py --split test deployed runs/<run1> runs/<run2>

Each model argument is a folder under ml/fire_classifier/ holding
pyronet_int8.tflite and either metrics.json (training run:
thresholds_from_val_int8) or deployed.json (deployed model:
thresholds_int8_from_val). Every model is scored with its own
validation-chosen thresholds, as in the training runs, plus the
threshold-free AUC per source.

The split is loaded unfiltered (no --fire-only filtering), so every model is
scored on the same images whatever it was trained with. This matters for model
selection: the validation loss of a --fire-only run and of a
--fire-only --smoke-negatives run are computed on different validation images
and cannot be compared, while this script's "val" scores can.

"balanced_auc" is the mean of the per-source fire AUCs (sources without both
classes are skipped), so the large sources do not dominate the score.

Results are printed and written to runs/compare_int8_<data>_<split>.json.
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train as t  # noqa: E402

HERE = Path(__file__).resolve().parent


def thresholds(folder: Path) -> dict:
    if (folder / "metrics.json").exists():
        return json.loads((folder / "metrics.json").read_text())["thresholds_from_val_int8"]
    return json.loads((folder / "deployed.json").read_text())["thresholds_int8_from_val"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test", choices=["val", "test"])
    ap.add_argument("models", nargs="+", help="folders relative to ml/fire_classifier/")
    a = ap.parse_args()
    folders = [HERE / m for m in a.models]
    x, y, df = t.load_split(a.split, None)
    report = {"data": t.DATA.name, "split": a.split, "n": len(df), "models": {}}
    for f in folders:
        p = t.predict_int8(f / "pyronet_int8.tflite", x)
        res = t.evaluate(y, p, thresholds(f), df)["fire"]
        aucs = [r["auc"] for r in res["by_source"].values() if not math.isnan(r["auc"])]
        res["balanced_auc"] = round(sum(aucs) / len(aucs), 4)
        report["models"][f.name] = res
        print(f"\n== {f.name}  fire AUC {res['auc']}  balanced {res['balanced_auc']}"
              f"  (threshold best_f1 {res['best_f1']['threshold']})")
        for s, r in res["by_source"].items():
            b = r["best_f1"]
            print(f"  {s:12s} n={r['n']:6d}  AUC {r['auc']:.4f}  FP {b['fp']:5d}  FN {b['fn']:5d}"
                  f"  recall {b['recall']:.3f}")
    out = t.RUNS / f"compare_int8_{t.DATA.name}_{a.split}.json"
    out.write_text(json.dumps(report, indent=1))
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
