"""Gas risk model (LightGBM, 250 trees) evaluated on the PC from the SAME file that is flashed on the
field node: models/gas/risk_model.h. The C arrays are parsed, so the PC and the ESP32 always run the
identical model; no LightGBM installation is needed."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from . import config as C


def _array(text, name, dtype):
    m = re.search(rf"{name}\[\d+\]\s*=\s*\{{([^}}]*)\}}", text)
    if not m:
        raise ValueError(f"{name} not found in the header")
    return np.array([float(v.rstrip("f")) for v in m.group(1).split(",") if v.strip()], dtype=dtype)


def _define(text, name, cast=float):
    m = re.search(rf"#define\s+{name}\s+([-\d.eE]+)f?", text)
    return cast(m.group(1)) if m else None


class GasModel:
    def __init__(self, header: Path | str = C.GAS_MODEL_HEADER):
        text = Path(header).read_text()
        self.n_features = _define(text, "RISK_MODEL_N_FEATURES", int)
        if self.n_features != len(C.FEATURES):
            raise ValueError(f"header has {self.n_features} features, the PC pipeline uses {len(C.FEATURES)}")
        self.threshold = _define(text, "RISK_MODEL_THRESHOLD")
        self.feat = _array(text, "RM_FEAT", np.int64)
        self.thr = _array(text, "RM_THR", np.float32)
        self.left = _array(text, "RM_LEFT", np.int64)
        self.right = _array(text, "RM_RIGHT", np.int64)
        self.leaf = _array(text, "RM_LEAF", np.float32)
        self.roots = _array(text, "RM_ROOT", np.int64)

    def score(self, X) -> np.ndarray:
        """Raw score (sum of leaves) for an (n, 12) array, float32 like the firmware."""
        X = np.atleast_2d(np.asarray(X, np.float32))
        rows = np.arange(len(X))
        total = np.zeros(len(X), np.float32)
        for root in self.roots:
            node = np.full(len(X), root)
            active = node >= 0
            while active.any():
                n = node[active]
                go_left = X[rows[active], self.feat[n]] <= self.thr[n]
                node[active] = np.where(go_left, self.left[n], self.right[n])
                active = node >= 0
            total += self.leaf[~node]
        return total

    def predict(self, X) -> np.ndarray:
        """P(fire) for an (n, 12) array of node features."""
        z = self.score(X).astype(np.float32)
        return (1.0 / (1.0 + np.exp(-z))).astype(np.float32)
