"""Step-by-step Python port of the field node sensor processing (readSensors + computeFeatures).

Feed it the RAW lines of the field node (unsmoothed MQ voltages, BME280 and DHT11 readings) and it
produces, cycle by cycle, the same 12 features as the firmware: exponential smoothing, self-calibration
(warm-up until the MQ are stable, 60 s clean-air baseline retried if a sensor still moves, faulty MQ
excluded, blinded flame sensor muted), threshold max(3 sigma, minimum step), CUSUM, slow baseline
tracking, 30 s history. tests/test_features.py checks it against the C code of the firmware.

When the node's "[CAL] START / BASELINE / RETRY / DONE" lines are passed to node_event(), the PC
follows the node's calibration steps instead of deciding them itself (it may have missed cycles).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import config as C


def _nan(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


@dataclass
class NodeState:
    calibrating: bool = True
    mq_mv: np.ndarray = field(default_factory=lambda: np.zeros(4))
    base: np.ndarray = field(default_factory=lambda: np.zeros(4))
    noise: np.ndarray = field(default_factory=lambda: np.zeros(4))
    thr: np.ndarray = field(default_factory=lambda: np.zeros(4))
    delta: np.ndarray = field(default_factory=lambda: np.zeros(4))
    cusum: np.ndarray = field(default_factory=lambda: np.zeros(4))
    cue: np.ndarray = field(default_factory=lambda: np.zeros(4, bool))
    temp: float = float("nan")
    rh: float = float("nan")
    t_rise: float = 0.0
    drift: bool = False
    fault: np.ndarray = field(default_factory=lambda: np.zeros(4, bool))   # MQ excluded by the calibration
    flame_on: bool = False
    flame_blind: bool = False


class NodeFeatures:
    """One instance per field node. Call update() once per RAW line (one 2 s cycle)."""

    def __init__(self, warmup_ms: int = C.WARMUP_MS, baseline_ms: int = C.BASELINE_MS,
                 baseline_samples: int | None = None):
        self.warmup_ms, self.baseline_ms = warmup_ms, baseline_ms
        self.baseline_samples = baseline_samples      # count-based baseline (tests / replays)
        self.s = NodeState()
        self.first = True
        self.hist = np.zeros((C.HIST_N, 4))
        self.t_hist = np.zeros(C.HIST_N)
        self.rh_hist = np.zeros(C.HIST_N)
        self.pos = 0
        self.fill = 0
        self.bme_base = float("nan")
        self.dht_base = float("nan")
        self.synced = False                            # following the node's [CAL] lines
        self.pending = None
        self.flame_quiet = 0
        self._restart(0)                               # the node counts the warm-up from power-on

    # ------------------------------------------------------------------ calibration
    def _restart(self, ms):
        self.s.calibrating = True
        self.s.fault[:] = False
        self.phase, self.cal_start, self.cal_try, self.stable = "warmup", ms, 0, 0
        self.cal_hist = np.zeros((C.HIST_N, 4))
        self.cal_fill = self.cal_pos = 0
        self._start_baseline(ms)
        self.phase = "warmup"

    def _start_baseline(self, ms):
        self.phase, self.base_start = "baseline", ms
        self.sum, self.sumsq = np.zeros(4), np.zeros(4)
        self.sum_a, self.sum_b = np.zeros(4), np.zeros(4)
        self.count = self.count_a = self.count_b = 0
        self.flame_sum, self.flame_n = 0.0, 0

    @staticmethod
    def _out_of_range(mv):
        return (mv < C.MQ_OK_MIN_MV) | (mv > np.array(C.MQ_OK_MAX_MV))

    def node_event(self, word: str):
        """A "[CAL] <word>" line of the node (START, BASELINE, RETRY, DONE): applied at the next update()."""
        if word in ("START", "BASELINE", "RETRY", "DONE"):
            self.synced = True
            self.pending = word

    def _finish(self, bme_ok, bme_t, dht_ok, dht_t):
        s = self.s
        if self.count > 0:
            s.base = self.sum / self.count
            s.noise = np.sqrt(np.maximum(0.0, self.sumsq / self.count - s.base ** 2))
        else:                                          # joined after the node's baseline: best guess
            s.base, s.noise = s.mq_mv.copy(), np.zeros(4)
        s.cusum[:] = 0
        s.fault = self._out_of_range(s.base)
        s.calibrating = False
        self.bme_base = bme_t if bme_ok else float("nan")
        self.dht_base = dht_t if dht_ok else float("nan")
        s.flame_blind = self.flame_n > 0 and self.flame_sum / self.flame_n > C.FLAME_BLIND_FRAC
        self.flame_quiet = 0

    def _cal_step(self, ms, flame, clim):
        s = self.s
        event, self.pending = self.pending, None
        if event == "START":
            self._restart(ms)
        elif event in ("BASELINE", "RETRY"):
            s.calibrating = True                       # the node is (still) calibrating
            self._start_baseline(ms)
            return
        elif event == "DONE":
            self._finish(*clim)
            return

        if self.baseline_samples is not None and not self.synced:   # count-based: no warm-up
            if self.phase == "warmup":
                self._start_baseline(ms)
            if self.count < self.baseline_samples:
                self._accumulate(ms, flame, half=self.count < self.baseline_samples // 2)
            else:
                self._finish(*clim)
            return

        if self.phase == "warmup":
            stable = self.cal_fill >= C.HIST_N
            if stable:
                moved = np.abs(s.mq_mv - self.cal_hist[self.cal_pos]) > np.array(C.CAL_STABLE_MV)
                stable = not (moved & ~self._out_of_range(s.mq_mv)).any()
            self.cal_hist[self.cal_pos] = s.mq_mv
            self.cal_pos = (self.cal_pos + 1) % C.HIST_N
            self.cal_fill = min(self.cal_fill + 1, C.HIST_N)
            self.stable = self.stable + 1 if stable else 0
            if self.synced:
                return                                 # the node says when the baseline starts
            el = ms - self.cal_start
            if (el >= C.WARMUP_MIN_MS and self.stable >= C.CAL_STABLE_HOLD) or el >= self.warmup_ms:
                self._start_baseline(ms)
            return

        if self.synced or ms - self.base_start < self.baseline_ms:
            self._accumulate(ms, flame, half=ms - self.base_start < self.baseline_ms // 2)
            return
        moving = False
        if self.count_a > 0 and self.count_b > 0:
            trend = self.sum_b / self.count_b - self.sum_a / self.count_a
            ok = ~self._out_of_range(self.sum / self.count)
            moving = bool((ok & (np.abs(trend) > np.array(C.MQ_MIN_DELTA) / 2)).any())
        if moving and self.cal_try + 1 < C.CAL_MAX_TRIES:
            self.cal_try += 1
            self._start_baseline(ms)
            return
        self._finish(*clim)

    def _accumulate(self, ms, flame, half):
        v = self.s.mq_mv
        self.sum += v
        self.sumsq += v ** 2
        self.count += 1
        if half:
            self.sum_a += v
            self.count_a += 1
        else:
            self.sum_b += v
            self.count_b += 1
        self.flame_sum += flame
        self.flame_n += 1

    # ------------------------------------------------------------------ one cycle
    def update(self, ms: int, mq_raw, bme_t=None, bme_rh=None, dht_t=None, dht_rh=None, flame=0.0) -> np.ndarray:
        s = self.s
        flame = 0.0 if _nan(flame) else float(flame)
        mq_raw = np.asarray(mq_raw, float)
        s.mq_mv = mq_raw.copy() if self.first else C.SMOOTH * mq_raw + (1 - C.SMOOTH) * s.mq_mv
        self.first = False

        bme_ok = not _nan(bme_t) and not _nan(bme_rh) and bme_rh > 0
        dht_ok = not _nan(dht_t) and not _nan(dht_rh)
        clim_ok = bme_ok or dht_ok
        if bme_ok:
            s.temp, s.rh = bme_t, bme_rh
        elif dht_ok:
            s.temp, s.rh = dht_t, dht_rh

        if self.pending == "DONE" and not s.calibrating:
            self.pending = None                        # already calibrated: nothing to finish
        if s.calibrating or self.pending is not None:
            self._cal_step(ms, flame, (bme_ok, bme_t, dht_ok, dht_t))

        # flame: cue after calibration, muted while the sensor is blinded
        if not s.calibrating and s.flame_blind:
            self.flame_quiet = self.flame_quiet + 1 if flame == 0 else 0
            if self.flame_quiet >= C.FLAME_CLEAR_CYCLES:
                s.flame_blind = False
        s.flame_on = (not s.calibrating) and (not s.flame_blind) and flame >= C.FLAME_MIN_FRAC

        s.drift = False
        if s.calibrating:
            s.delta[:] = 0
            s.cue[:] = False
        else:
            ok = ~s.fault
            s.thr = np.where(ok, np.maximum(C.K_SIGMA * s.noise, C.MQ_MIN_DELTA), C.MQ_MIN_DELTA)
            s.delta = np.where(ok, s.mq_mv - s.base, 0.0)
            s.cue = ok & (s.delta > s.thr)
            s.cusum = np.where(ok, np.maximum(0.0, s.cusum + s.delta - s.thr / 2), 0.0)
            s.drift = bool((s.cusum > 10 * s.thr).any())
            quiet = ok & (s.delta < s.thr / 2) & (s.cusum == 0)
            s.base[quiet] += C.DRIFT * (s.mq_mv[quiet] - s.base[quiet])

        r = 0.0
        if bme_ok and not math.isnan(self.bme_base):
            r = max(r, bme_t - self.bme_base)
        if dht_ok and not math.isnan(self.dht_base):
            r = max(r, dht_t - self.dht_base)
        s.t_rise = r
        return self._features(clim_ok)

    def _features(self, clim_ok):
        s = self.s
        old = (self.pos + C.HIST_N - min(self.fill, C.HIST_N)) % C.HIST_N
        thr = np.where(s.thr > 0, s.thr, C.MQ_MIN_DELTA)
        dev = np.zeros(4) if s.calibrating else np.clip(s.delta / thr, -C.DEV_CAP, C.DEV_CAP)
        rise = np.clip((s.mq_mv - self.hist[old]) / thr, -C.DEV_CAP, C.DEV_CAP) if self.fill > 0 else np.zeros(4)
        rise = np.where(s.fault, 0.0, rise)
        srt = np.sort(dev)[::-1]
        n_over = 0 if s.calibrating else int((s.delta > thr).sum())
        cus = 0.0 if s.calibrating else min(float((s.cusum / (10 * thr)).max()), C.DEV_CAP)
        f = np.array([srt[0], srt[1], dev.mean(), n_over, rise.max(), rise.mean(), cus, s.t_rise,
                      (s.temp - self.t_hist[old]) if (self.fill > 0 and clim_ok) else 0.0,
                      (s.rh - self.rh_hist[old]) if (self.fill > 0 and clim_ok) else 0.0,
                      dev[C.CO_CH], rise[C.CO_CH]], dtype=np.float32)
        self.hist[self.pos] = s.mq_mv
        self.t_hist[self.pos] = s.temp if clim_ok else 0.0
        self.rh_hist[self.pos] = s.rh if clim_ok else 0.0
        self.pos = (self.pos + 1) % C.HIST_N
        self.fill = min(self.fill + 1, C.HIST_N)
        return f

    # ------------------------------------------------------------------ cues for the fusion
    @property
    def calibrating(self):
        return self.s.calibrating

    def cues(self) -> dict:
        s = self.s
        return dict(gas=bool(s.cue[:3].any()), co=bool(s.cue[C.CO_CH]),
                    heat=s.t_rise >= C.TEMP_RISE_FIRE, drift=s.drift)
