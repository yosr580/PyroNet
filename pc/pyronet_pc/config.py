"""Constants shared with the firmware (firmware/field_node/field_node.ino) and the training notebooks.

Changing one of these values here without changing it in the firmware and retraining the gas model
breaks the equivalence between the PC pipeline, the board and the model.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# field node loop
SENSOR_PERIOD_S = 2.0
WARMUP_MS = 300_000            # MQ heater warm-up before the baseline (5 min)
BASELINE_MS = 60_000           # clean-air baseline (60 s = 30 samples)
BASELINE_N = 30
HIST_N = 15                    # 30 s history
K_SIGMA = 3.0
SMOOTH = 0.4
DRIFT = 0.004
DEV_CAP = 50.0
MQ_MIN_DELTA = (30.0, 30.0, 30.0, 12.0)   # mV, MQ-2, MQ-4, MQ-5, MQ-7
MQ_NAMES = ("MQ-2", "MQ-4", "MQ-5", "MQ-7")
CO_CH = 3                      # MQ-7
TEMP_RISE_FIRE = 3.0           # degC, HEAT cue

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
