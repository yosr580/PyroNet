"""The PC feature computation must equal the field node firmware (reference produced by compiling
computeFeatures() and the MQ loop of firmware/field_node/field_node.ino)."""
import numpy as np
import pandas as pd

from conftest import DATA
from pyronet_pc import config as C
from pyronet_pc.features import NodeFeatures


def test_features_match_firmware():
    inp = pd.read_csv(DATA / "features_input.csv").to_numpy(float)
    exp = pd.read_csv(DATA / "features_expected_firmware.csv")
    nf = NodeFeatures(baseline_samples=C.BASELINE_N)
    out = np.array([nf.update(i * 2000, r[:4], r[4], r[5]) for i, r in enumerate(inp)])
    got = out[exp.step.astype(int).to_numpy()]
    assert np.abs(got - exp[list(C.FEATURES)].to_numpy()).max() < 1e-3


def test_calibration_then_running():
    nf = NodeFeatures(baseline_samples=C.BASELINE_N)
    for i in range(C.BASELINE_N):
        nf.update(i * 2000, [400, 380, 500, 230], 24.0, 50.0)
        assert nf.calibrating
    nf.update(C.BASELINE_N * 2000, [400, 380, 500, 230], 24.0, 50.0)
    assert not nf.calibrating


def test_time_based_warmup_like_the_board():
    nf = NodeFeatures()
    nf.update(10_000, [400, 380, 500, 230], 24.0, 50.0)
    assert nf.calibrating                       # still warming up (5 min)
    for k in range(31):
        nf.update(C.WARMUP_MS + k * 2000, [400, 380, 500, 230], 24.0, 50.0)
    assert not nf.calibrating
