"""Regional danger model (logistic regression on FFMC, ISI, FWI) read from models/danger/danger_model.h,
the same file used by the central node."""
from __future__ import annotations

import math
import re
from pathlib import Path

from . import config as C


def initial_spread_index(ffmc: float, wind_kmh: float) -> float:
    """ISI of the Canadian FWI system, as computed by the central node (currentIsi())."""
    m = 147.2 * (101 - ffmc) / (59.5 + ffmc)
    f_f = 91.9 * math.exp(-0.1386 * m) * (1 + m ** 5.31 / 4.93e7)
    return 0.208 * math.exp(0.05039 * wind_kmh) * f_f


class DangerModel:
    def __init__(self, header: Path | str = C.DANGER_MODEL_HEADER):
        text = Path(header).read_text()
        m = re.search(r"float z = ([-\d.eE]+)f \+ ([-\d.eE]+)f \* ffmc \+ ([-\d.eE]+)f \* isi \+ ([-\d.eE]+)f \* fwi;", text)
        if not m:
            raise ValueError("unexpected danger_model.h format (expected inputs ffmc, isi, fwi)")
        self.b, self.w_ffmc, self.w_isi, self.w_fwi = (float(v) for v in m.groups())
        self.threshold = float(re.search(r"#define DANGER_MODEL_THRESHOLD ([\d.]+)f", text).group(1))
        edges = re.search(r"DANGER_CLASS_EDGES\[4\] = \{([^}]*)\}", text).group(1)
        self.edges = [float(v.strip().rstrip("f")) for v in edges.split(",")]
        self.names = ["LOW", "MODERATE", "HIGH", "VERY HIGH", "EXTREME"]

    def probability(self, ffmc: float, isi: float, fwi: float) -> float:
        z = self.b + self.w_ffmc * ffmc + self.w_isi * isi + self.w_fwi * fwi
        return 1.0 / (1.0 + math.exp(-z))

    def from_weather(self, ffmc: float, fwi: float, wind_kmh: float) -> dict:
        isi = initial_spread_index(ffmc, wind_kmh)
        p = self.probability(ffmc, isi, fwi)
        c = sum(p >= e for e in self.edges)
        return dict(ffmc=ffmc, fwi=fwi, wind_kmh=wind_kmh, isi=round(isi, 2), p_fire_day=p, danger_class=self.names[c])
