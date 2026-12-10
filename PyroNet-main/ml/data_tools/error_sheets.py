# Author: Oussama Ben Henia — 2026
"""Contact sheets of a run's worst test errors, with annotated boxes drawn.

For one source and one output (default: Pyro-SDIS smoke) it writes three sheets
to <run>/errors/:
  false_negatives.jpg  labelled positive, lowest predicted score
  false_positives.jpg  labelled negative, highest predicted score
  true_positives.jpg   labelled positive, highest predicted score (reference)
Each tile shows the stored 320 px image, the annotated boxes in red, and the
predicted score. Needs <run>/test_predictions.csv from requantize.py.

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/data_tools/error_sheets.py ml/fire_classifier/runs/<run> [source] [output] [score column]
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "processed" / "pyronet_v1"
TILE_W, TILE_H, COLS, N = 320, 200, 5, 30


def pyro_boxes() -> dict[str, list[tuple[float, float, float, float]]]:
    out = {}
    for f in sorted((ROOT / "data" / "raw" / "pyro-sdis" / "data").glob("*.parquet")):
        for r in pq.read_table(f, columns=["image_name", "annotations"]).to_pylist():
            bs = []
            for line in (r["annotations"] or "").splitlines():
                p = line.split()
                if len(p) == 5:
                    bs.append(tuple(map(float, p[1:])))
            out["psdis_" + Path(r["image_name"]).stem] = bs
    return out


def sheet(rows: pd.DataFrame, score_col: str, boxes: dict, path: Path, title: str) -> None:
    n = len(rows)
    nrows = (n + COLS - 1) // COLS
    img = Image.new("RGB", (COLS * TILE_W, nrows * TILE_H + 24), "white")
    d = ImageDraw.Draw(img)
    d.text((6, 6), title, fill="black")
    for i, r in enumerate(rows.itertuples()):
        im = Image.open(DATA / "images" / r.source / f"{r.uid}.jpg").convert("RGB")
        im = im.resize((TILE_W, TILE_H - 16))
        dd = ImageDraw.Draw(im)
        for x, y, w, h in boxes.get(r.uid, []):
            W, H = im.size
            dd.rectangle([(x - w / 2) * W - 2, (y - h / 2) * H - 2, (x + w / 2) * W + 2, (y + h / 2) * H + 2],
                         outline="red", width=2)
        ox, oy = (i % COLS) * TILE_W, (i // COLS) * TILE_H + 24
        img.paste(im, (ox, oy))
        d.text((ox + 4, oy + TILE_H - 15), f"{getattr(r, score_col):.2f}  {r.uid[6:40]}", fill="black")
    img.save(path, quality=90)


def main(run: Path, source: str = "pyro-sdis", output: str = "smoke", col: str | None = None) -> None:
    col = col or f"p_{output}_float"
    pr = pd.read_csv(run / "test_predictions.csv")
    pr = pr[(pr.source == source) & (pr[output] >= 0)]
    boxes = pyro_boxes() if source == "pyro-sdis" else {}
    out = run / "errors"
    out.mkdir(exist_ok=True)
    pos, neg = pr[pr[output] == 1], pr[pr[output] == 0]
    sets = {
        "false_negatives": pos.nsmallest(N, col),
        "false_positives": neg.nlargest(N, col),
        "true_positives": pos.nlargest(N, col),
    }
    for name, rows in sets.items():
        sheet(rows, col, boxes, out / f"{source}_{output}_{name}.jpg",
              f"{source} {output} {name.replace('_', ' ')} by {col} (red = annotated box)")
        print(out / f"{source}_{output}_{name}.jpg")


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
