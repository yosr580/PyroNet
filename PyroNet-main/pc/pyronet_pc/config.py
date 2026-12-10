"""Constants shared with the firmware (firmware/field_node/field_node.ino) and the training notebooks.

Changing one of these values here without changing it in the firmware and retraining the gas model
breaks the equivalence between the PC pipeline, the board and the model.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# field node loop
SENSOR_PERIOD_S = 2.0
# self-calibration (field_node.ino "self-calibration"): warm-up until the MQ are stable, then a
# 60 s baseline that is retried if a sensor still moves; faulty MQ excluded, blinded flame sensor muted
WARMUP_MIN_MS = 90_000         # minimum MQ heater warm-up
WARMUP_MAX_MS = 300_000        # maximum warm-up, then the baseline starts anyway
WARMUP_MS = WARMUP_MAX_MS      # a node seen after this time is warm (simulator, tests)
BASELINE_MS = 60_000           # clean-air baseline (60 s = 30 samples)
BASELINE_N = 30
CAL_STABLE_MV = (10.0, 10.0, 10.0, 4.0)    # max 30-s change (AO mV) to call an MQ stable
CAL_STABLE_HOLD = 5            # consecutive stable cycles needed
CAL_MAX_TRIES = 3              # baseline attempts before accepting with a warning
MQ_OK_MIN_MV = 50.0            # AO below: disconnected / no 5 V -> sensor excluded
MQ_OK_MAX_MV = (2375.0, 2375.0, 2375.0, 1805.0)   # AO near the ADC top: saturated -> excluded
FLAME_BLIND_FRAC = 0.5         # flame on > 50 % of the baseline: flame cue muted
FLAME_CLEAR_CYCLES = 30        # 60 s fully quiet to re-enable it
HIST_N = 15                    # 30 s history
K_SIGMA = 3.0
SMOOTH = 0.4
DRIFT = 0.004
DEV_CAP = 50.0
MQ_MIN_DELTA = (30.0, 30.0, 30.0, 12.0)   # mV, MQ-2, MQ-4, MQ-5, MQ-7
MQ_NAMES = ("MQ-2", "MQ-4", "MQ-5", "MQ-7")
CO_CH = 3                      # MQ-7
TEMP_RISE_FIRE = 3.0           # degC, HEAT cue
FLAME_MIN_FRAC = 0.2           # FLAME cue: flame sensor active in >= 20 % of a cycle's samples
FLAME_SNODE_BONUS = 20.0       # added to S_node while the FLAME cue is on (same as field_node.ino)

FEATURES = ("gas_max", "gas_2nd", "gas_mean", "gas_n_over", "rise_max", "rise_mean",
            "cusum_max", "t_rise", "dt30", "drh30", "co_dev", "co_rise")

# model files
GAS_MODEL_HEADER = ROOT / "models" / "gas" / "risk_model.h"
DANGER_MODEL_HEADER = ROOT / "models" / "danger" / "danger_model.h"
FIRE_CNN_DIR = ROOT / "ml" / "fire_classifier" / "deployed"

# camera decision (thresholds of the deployed classifier, deployed.json)
CNN_FRAMES_FOR_ALARM = 3       # consecutive frames above the threshold

# event score (report section 3.7): S = 0.6 S_node + 25 P(fire day) + 15 [corroboration]
W_NODE, W_DANGER, W_CORR = 0.6, 25.0, 15.0
