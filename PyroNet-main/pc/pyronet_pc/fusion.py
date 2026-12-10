"""Decision logic of PyroNet, on the PC: cues, escalation level, event score.

The same rules as the boards:
  - cues: GAS (MQ-2/4/5 above threshold, CUSUM drift, or the gas model above its threshold),
          CO (MQ-7), HEAT (+3 degC), CAM (fire CNN above its threshold on 3 consecutive frames),
          FLAME (IR flame sensor active in >= 20 % of the cycle)
  - level: 0 SENTINEL, 1 WATCH (one cue), 2 SUSPECTED (gas model alarm, two gas sensors, or flame alone),
           3 FIRE (two DIFFERENT cues), confirmed when it holds in 3 of the last 5 cycles
  - event score (report section 3.7): S = 0.6 * S_node + 25 * P(fire day) + 15 * [corroboration]
"""
from __future__ import annotations

from collections import deque

from . import config as C

LEVELS = ["SENTINEL", "WATCH", "SUSPECTED", "FIRE"]


class Fusion:
    def __init__(self, gas_threshold: float, cam_threshold: float):
        self.gas_threshold, self.cam_threshold = gas_threshold, cam_threshold
        self.history = deque([0] * 5, maxlen=5)
        self.cam_streak = 0
        self.cam_p = None
        self.level = 0

    def camera(self, p_fire: float | None):
        """Called for each analysed camera frame."""
        self.cam_p = p_fire
        self.cam_streak = self.cam_streak + 1 if (p_fire is not None and p_fire >= self.cam_threshold) else 0

    def step(self, p_gas: float, cues: dict, n_gas_sensors: int, p_danger: float) -> dict:
        gas_model = p_gas >= self.gas_threshold
        cam = self.cam_streak >= C.CNN_FRAMES_FOR_ALARM or cues.get("cam", False)
        active = {"GAS": cues.get("gas", False) or cues.get("drift", False) or gas_model,
                  "CO": cues.get("co", False), "HEAT": cues.get("heat", False), "CAM": cam,
                  "FLAME": cues.get("flame", False)}
        kinds = sum(active.values())
        if kinds >= 2:
            cand = 3
        elif gas_model or n_gas_sensors >= 2 or active["FLAME"]:
            cand = 2
        elif kinds >= 1:
            cand = 1
        else:
            cand = 0
        self.history.append(cand)
        level = 0
        for L in (3, 2, 1):
            if sum(h >= L for h in self.history) >= 3:
                level = L
                break
        new_fire = level == 3 and self.level < 3
        self.level = level
        s_node = min(100.0, 100.0 * p_gas + (C.FLAME_SNODE_BONUS if active["FLAME"] else 0.0))
        corr = active["CAM"] or active["HEAT"] or active["FLAME"]
        score = min(100.0, C.W_NODE * s_node + C.W_DANGER * p_danger + (C.W_CORR if corr else 0.0))
        return dict(level=level, level_name=LEVELS[level], new_fire=new_fire,
                    cues=[k for k, v in active.items() if v], s_node=round(s_node, 1),
                    event_score=round(score, 1))
