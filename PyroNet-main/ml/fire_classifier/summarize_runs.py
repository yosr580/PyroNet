# Author: Oussama Ben Henia — 2026
"""Summarise the improvement round: test AUC per output and source, mean +/- SD over seeds.

Arms are read from run folder names (<date>-<time>-<arm>-s<N>, see improve_round.sh).
Run 20261114-200517-fasdd-figlib is the base arm's seed s0 (same setup, default seed).
Writes ml/fire_classifier/runs/improve_round_summary.md and prints it.

Usage (repository root, Windows):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/fire_classifier/summarize_runs.py [--smoke]
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

RUNS = Path(__file__).resolve().parent / "runs"
BASE_S0 = "20261114-200517-fasdd-figlib"
PAT = re.compile(r"^\d{8}-\d{6}(-smoke)?-(base|improved)-(s\d)$")


def collect(smoke: bool) -> dict[str, dict[str, dict]]:
    arms: dict[str, dict[str, dict]] = defaultdict(dict)
    if not smoke and (RUNS / BASE_S0 / "metrics.json").exists():
        arms["base"]["s0"] = json.loads((RUNS / BASE_S0 / "metrics.json").read_text(encoding="utf-8"))
    for d in sorted(RUNS.iterdir()):
        m = PAT.match(d.name)
        if not m or bool(m.group(1)) != smoke or not (d / "metrics.json").exists():
            continue
        arms[m.group(2)][m.group(3)] = json.loads((d / "metrics.json").read_text(encoding="utf-8"))  # newest wins
    return arms


def fmt(vals: list[float]) -> str:
    if not vals:
        return "-"
    if len(vals) == 1:
        return f"{vals[0]:.3f}"
    return f"{np.mean(vals):.3f} ± {np.std(vals, ddof=1):.3f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="summarise the --smoke pipeline-check runs instead")
    a = ap.parse_args()
    arms = collect(a.smoke)
    if not arms:
        raise SystemExit("no improvement-round runs found in " + str(RUNS))
    names = [k for k in ("base", "improved") if k in arms]
    lines = ["# Improvement round: test AUC, mean ± SD over seeds", "",
             "base = current setup; improved = --camera-aug --balance-sources. Same model, same pyronet_v3 test set.",
             "Seeds per arm: " + "; ".join(f"{k} {sorted(arms[k])}" for k in names) + ".", ""]
    for mode in ("test_float", "test_int8"):
        lines += [f"## {mode.replace('test_', '')}", "", "| output, source | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        rows = sorted({(o, s) for k in names for m in arms[k].values() for o in ("fire", "smoke")
                       for s in ["all"] + list(m[mode][o]["by_source"])})
        for o, s in rows:
            cells = []
            for k in names:
                v = [m[mode][o]["auc"] if s == "all" else m[mode][o]["by_source"].get(s, {}).get("auc")
                     for m in arms[k].values()]
                cells.append(fmt([x for x in v if x is not None and x == x]))
            lines.append(f"| {o}, {s} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["A difference counts only if it is larger than the spread (SD) of both arms.", ""]
    text = "\n".join(lines)
    out = RUNS / ("improve_round_summary_smoke.md" if a.smoke else "improve_round_summary.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print("written:", out)


if __name__ == "__main__":
    main()
