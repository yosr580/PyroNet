"""Step-by-step Python port of the field node sensor processing (readSensors + computeFeatures).

Feed it the RAW lines of the field node (unsmoothed MQ voltages, BME280 and DHT11 readings) and it
produces, cycle by cycle, the same 12 features as the firmware: exponential smoothing, 60 s
clean-air baseline after the warm-up, threshold max(3 sigma, minimum step), CUSUM, slow baseline
tracking, 30 s history. tests/test_features.py checks it against the C code of the firmware.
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


class NodeFeatures:
    """One instance per field node. Call update() once per RAW line (one 2 s cycle)."""

    def __init__(self, warmup_ms: int = C.WARMUP_MS, baseline_ms: int = C.BASELINE_MS,
                 baseline_samples: int | None = None):
        self.warmup_ms, self.baseline_ms = warmup_ms, baseline_ms
        self.baseline_samples = baseline_samples      # count-based baseline (tests / replays)
        self.s = NodeState()
        self.first = True
        self.sum = np.zeros(4)
        self.sumsq = np.zeros(4)
        self.count = 0
        self.hist = np.zeros((C.HIST_N, 4))
        self.t_hist = np.zeros(C.HIST_N)
        self.rh_hist = np.zeros(C.HIST_N)
        self.pos = 0
        self.fill = 0
        self.bme_base = float("nan")
        self.dht_base = float("nan")
        self.start_ms = None

    # ------------------------------------------------------------------ one cycle
    def update(self, ms: int, mq_raw, bme_t=None, bme_rh=None, dht_t=None, dht_rh=None) -> np.ndarray:
        s = self.s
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

        if self.start_ms is None:
            self.start_ms = ms
        in_window, window_over = self._baseline_window(ms)
        if in_window:
            self.sum += s.mq_mv
            self.sumsq += s.mq_mv ** 2
            self.count += 1
        elif window_over and s.calibrating and self.count > 0:
            s.base = self.sum / self.count
            s.noise = np.sqrt(np.maximum(0.0, self.sumsq / self.count - s.base ** 2))
            s.cusum[:] = 0
            s.calibrating = False
            if bme_ok:
                self.bme_base = bme_t
            if dht_ok:
                self.dht_base = dht_t

        s.drift = False
        if s.calibrating:
            s.delta[:] = 0
            s.cue[:] = False
        else:
            s.thr = np.maximum(C.K_SIGMA * s.noise, C.MQ_MIN_DELTA)
            s.delta = s.mq_mv - s.base
            s.cue = s.delta > s.thr
            s.cusum = np.maximum(0.0, s.cusum + s.delta - s.thr / 2)
            s.drift = bool((s.cusum > 10 * s.thr).any())
            quiet = (s.delta < s.thr / 2) & (s.cusum == 0)
            s.base[quiet] += C.DRIFT * (s.mq_mv[quiet] - s.base[quiet])

        r = 0.0
        if bme_ok and not math.isnan(self.bme_base):
            r = max(r, bme_t - self.bme_base)
        if dht_ok and not math.isnan(self.dht_base):
            r = max(r, dht_t - self.dht_base)
        s.t_rise = r
        return self._features(clim_ok)

    def _baseline_window(self, ms):
        if self.baseline_samples is not None:       # count-based (replays and tests)
            n = self.count
            return (n < self.baseline_samples and self.s.calibrating), n >= self.baseline_samples
        return (self.warmup_ms <= ms < self.warmup_ms + self.baseline_ms,
                ms >= self.warmup_ms + self.baseline_ms)

    def _features(self, clim_ok):
        s = self.s
        old = (self.pos + C.HIST_N - min(self.fill, C.HIST_N)) % C.HIST_N
        thr = np.where(s.thr > 0, s.thr, C.MQ_MIN_DELTA)
        dev = np.zeros(4) if s.calibrating else np.clip(s.delta / thr, -C.DEV_CAP, C.DEV_CAP)
        rise = np.clip((s.mq_mv - self.hist[old]) / thr, -C.DEV_CAP, C.DEV_CAP) if self.fill > 0 else np.zeros(4)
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
