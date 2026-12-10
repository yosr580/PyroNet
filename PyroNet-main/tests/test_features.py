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


# ---------------------------------------------------------------- self-calibration (as field_node.ino)
def _feed(nf, t0_ms, n, mq, flame=0.0):
    for k in range(n):
        nf.update(t0_ms + k * 2000, mq, 24.0, 50.0, flame=flame)
    return t0_ms + n * 2000


def test_warmup_ends_early_when_stable():
    nf = NodeFeatures()
    t = _feed(nf, 0, 50, [400, 380, 500, 230])       # stable from the start: baseline after 90 s
    assert nf.phase == "baseline" or not nf.calibrating
    t = _feed(nf, t, 40, [400, 380, 500, 230])
    assert not nf.calibrating and t < C.WARMUP_MAX_MS


def test_warmup_waits_while_heating():
    nf = NodeFeatures()
    ms = 0
    for k in range(100):                              # MQ-2 still falling 1 mV / cycle (15 mV / 30 s)
        nf.update(ms, [600 - k, 380, 500, 230], 24.0, 50.0)
        ms += 2000
    assert nf.phase == "warmup"                       # 200 s, not stable yet


def test_baseline_retried_when_gas_drifts():
    nf = NodeFeatures()
    t = _feed(nf, 0, 50, [400, 380, 500, 230])        # warm-up done, baseline running
    assert nf.phase == "baseline"
    for k in range(30):                               # MQ-7 creeps up 20 mV during the baseline
        nf.update(t, [400, 380, 500, 230 + k * 0.7], 24.0, 50.0)
        t += 2000
    _feed(nf, t, 2, [400, 380, 500, 251])
    assert nf.calibrating and nf.cal_try == 1


def test_faulty_mq_excluded_and_blind_flame_muted():
    nf = NodeFeatures()
    t = _feed(nf, 0, 90, [400, 0, 500, 230], flame=1.0)    # MQ-4 unplugged, flame sensor in the sun
    assert not nf.calibrating
    assert list(nf.s.fault) == [False, True, False, False]
    assert nf.s.flame_blind
    nf.update(t, [400, 0, 500, 230], 24.0, 50.0, flame=1.0)
    assert not nf.s.flame_on and not nf.s.cue[1]
    t = _feed(nf, t + 2000, C.FLAME_CLEAR_CYCLES, [400, 0, 500, 230], flame=0.0)
    nf.update(t, [400, 0, 500, 230], 24.0, 50.0, flame=0.6)
    assert nf.s.flame_on                              # quiet for 60 s: flame cue back


def test_pc_follows_node_cal_lines():
    nf = NodeFeatures()
    t = _feed(nf, 0, 3, [400, 380, 500, 230])
    nf.node_event("BASELINE")
    t = _feed(nf, t, 10, [400, 380, 500, 230])
    assert nf.phase == "baseline" and nf.count == 9
    nf.node_event("DONE")
    nf.update(t, [400, 380, 500, 230], 24.0, 50.0)
    assert not nf.calibrating
    nf.node_event("START")                            # 'c' typed on the node
    nf.update(t + 2000, [400, 380, 500, 230], 24.0, 50.0)
    assert nf.calibrating and nf.phase == "warmup"
