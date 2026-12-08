# Author: Oussama Ben Henia — 2026
"""Train the PyroNet fire/smoke classifier and export it to full-int8 TFLite.

Architecture (unchanged from the export probe of 2026-11-14): Keras MobileNetV2,
alpha 0.35, 96x96x3 input in [-1, 1], ImageNet weights, global average pooling,
dropout 0.2, Dense(2, sigmoid) -> [fire, smoke].

Data: data/processed/$PYRONET_DATA (default pyronet_v2; labels.csv + splits.csv), built by
ml/data_tools/build_dataset.py. A label of -1 means "not annotated by the
source"; that output is masked out of the loss and the metrics for that image.

Schedule: stage 1 trains the head with the backbone frozen; stage 2 fine-tunes
the whole network with early stopping on the validation loss. Decision
thresholds are chosen on the validation set. The test set is used once, at
the end, for the float model and the int8 TFLite model.

Usage (repository root):
    ml/.venv/Scripts/python.exe -I -X utf8 ml/fire_classifier/train.py            # full run
    ml/.venv/Scripts/python.exe -I -X utf8 ml/fire_classifier/train.py --smoke    # 2-minute pipeline check
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
import numpy as np
import pandas as pd
import tensorflow as tf

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "processed" / os.environ.get("PYRONET_DATA", "pyronet_v2")  # v2: Pyro-SDIS split by site
RUNS = ROOT / "ml" / "fire_classifier" / "runs"
OUTPUTS = ["fire", "smoke"]
IMG = 96
CACHE = 128  # images are cached at 128x128 so training crops have margin
SEED = 20261114


# ------------------------------------------------------------------ data
def load_split(split: str, limit: int | None, sources: list[str] | None = None,
               fire_only: bool = False, smoke_negatives: bool = False) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    labels = pd.read_csv(DATA / "labels.csv")
    splits = pd.read_csv(DATA / "splits.csv")
    df = labels.merge(splits[["uid", "split"]], on="uid")
    df = df[df.split == split]
    if sources:
        df = df[df.source.isin(sources)]
    if fire_only:
        # Fire-only training (user decision, 2026-12-06): drop images that carry no
        # fire label (Pyro-SDIS, FIgLib) and smoke-only images, and mask the smoke
        # output so it gets no gradient. The model keeps its two outputs.
        # With smoke_negatives, smoke-only images stay as fire = 0 examples: run
        # 20261206-152142 (without them) lost D-Fire fire AUC (int8 0.965 -> 0.934,
        # false alarms 300 -> 514), likely from losing haze/smoke/sky negatives.
        keep = df.fire >= 0
        if not smoke_negatives:
            keep &= ~((df.fire == 0) & (df.smoke == 1))
        df = df[keep].copy()
        df["smoke"] = -1
    df = df.sort_values("uid").reset_index(drop=True)
    if limit:
        df = df.sample(n=min(limit, len(df)), random_state=SEED).reset_index(drop=True)
    x = np.empty((len(df), CACHE, CACHE, 3), dtype=np.uint8)
    for i, p in enumerate(df.path):
        img = tf.io.decode_jpeg(tf.io.read_file(str(DATA / p)), channels=3)
        # Whole frame squashed to a square, as the firmware will resize the full camera frame.
        x[i] = tf.cast(tf.image.resize(img, (CACHE, CACHE), antialias=True), tf.uint8).numpy()
    y = df[OUTPUTS].to_numpy(dtype=np.float32)
    return x, y, df


def to_model_range(x):
    return tf.cast(x, tf.float32) / 127.5 - 1.0


def augment(x, y):
    scale = tf.random.uniform([], 0.8, 1.0)
    size = tf.cast(scale * CACHE, tf.int32)
    x = tf.image.random_crop(x, tf.stack([size, size, 3]))
    x = tf.image.resize(x, (IMG, IMG), antialias=True)
    x = tf.image.random_flip_left_right(x)
    x = tf.image.random_brightness(x, 0.15 * 255)
    x = tf.image.random_contrast(x, 0.8, 1.2)
    x = tf.image.random_saturation(x, 0.8, 1.2)  # no hue shift: flame colour is a cue
    x = tf.clip_by_value(x, 0, 255)
    if CAMERA_AUG:
        x = camera_augment(x)
    return to_model_range(x), y


# Off by default; set by --camera-aug (read when the tf.data map is traced).
CAMERA_AUG = False


def _maybe(p, fn, x):
    return tf.cond(tf.random.uniform([]) < p, lambda: fn(x), lambda: x)


def _blur(x):
    """Gaussian blur, sigma 0.3-1.2 px at 96x96: soft optics, focus error, motion."""
    sigma = tf.random.uniform([], 0.3, 1.2)
    r = tf.range(-2.0, 3.0)
    k = tf.exp(-(r ** 2) / (2 * sigma ** 2))
    k = k / tf.reduce_sum(k)
    kx = tf.tile(tf.reshape(k, [1, 5, 1, 1]), [1, 1, 3, 1])
    ky = tf.tile(tf.reshape(k, [5, 1, 1, 1]), [1, 1, 3, 1])
    y = tf.nn.depthwise_conv2d(x[None], kx, [1, 1, 1, 1], "SAME")
    return tf.nn.depthwise_conv2d(y, ky, [1, 1, 1, 1], "SAME")[0]


def camera_augment(x):
    """Simulate other cameras (phone, ESP32-CAM OV2640) on a float image in [0, 255].

    White balance: per-channel gain 0.9-1.1 (colour temperature, not a hue rotation).
    Blur, sensor noise (sigma up to 8 levels) and JPEG artefacts (quality 30-90)."""
    x = _maybe(0.5, lambda v: v * tf.random.uniform([1, 1, 3], 0.9, 1.1), x)
    x = _maybe(0.3, _blur, x)
    x = _maybe(0.3, lambda v: v + tf.random.normal(tf.shape(v), 0.0, tf.random.uniform([], 0.0, 8.0)), x)
    x = tf.clip_by_value(x, 0, 255)
    x = _maybe(0.3, lambda v: tf.image.adjust_jpeg_quality(v / 255.0, tf.random.uniform([], 30, 91, tf.int32)) * 255.0, x)
    x.set_shape((IMG, IMG, 3))
    return x


def plain(x, y):
    return to_model_range(tf.image.resize(x, (IMG, IMG), antialias=True)), y


def dataset(x, y, train: bool, batch: int, sources: np.ndarray | None = None):
    # Images are gathered from the numpy cache by index, a batch at a time.
    # from_tensor_slices((x, y)) would copy the whole cache into a second tensor,
    # which does not fit in the WSL memory (7 GB) with pyronet_v3 (about 3 GB of
    # uint8 images at 128x128).
    if train and sources is not None:
        # Source-balanced sampling (--balance-sources): each source is drawn with a
        # weight proportional to the square root of its size, so small sources
        # (FIgLib, Pyro-SDIS) are seen more often without repeating them as often
        # as equal weights would. The stream is infinite: fit() needs steps_per_epoch.
        names = sorted(set(sources))
        parts = [tf.data.Dataset.from_tensor_slices(np.flatnonzero(sources == s).astype(np.int64))
                 .shuffle((sources == s).sum(), seed=SEED, reshuffle_each_iteration=True).repeat() for s in names]
        w = np.sqrt([(sources == s).sum() for s in names])
        ds = tf.data.Dataset.sample_from_datasets(parts, weights=(w / w.sum()).tolist(), seed=SEED)
    else:
        ds = tf.data.Dataset.range(len(x))
        if train:
            ds = ds.shuffle(len(x), seed=SEED, reshuffle_each_iteration=True)

    def gather(idx):
        xb, yb = tf.numpy_function(lambda i: (x[i], y[i]), [idx], (tf.uint8, tf.float32))
        xb.set_shape((None, CACHE, CACHE, 3))
        yb.set_shape((None, len(OUTPUTS)))
        return xb, yb

    ds = ds.batch(256).map(gather).unbatch()
    ds = ds.map(augment if train else plain, num_parallel_calls=tf.data.AUTOTUNE)
    return ds.batch(batch).prefetch(tf.data.AUTOTUNE)


# ------------------------------------------------------------------ model
def build_model():
    base = tf.keras.applications.MobileNetV2(input_shape=(IMG, IMG, 3), alpha=0.35,
                                             include_top=False, weights="imagenet")
    x = tf.keras.layers.GlobalAveragePooling2D()(base.output)
    x = tf.keras.layers.Dropout(0.2)(x)
    y = tf.keras.layers.Dense(2, activation="sigmoid", name="fire_smoke")(x)
    return tf.keras.Model(base.input, y), base


def masked_bce(y_true, y_pred):
    mask = tf.cast(y_true >= 0, tf.float32)
    y = tf.clip_by_value(y_true, 0.0, 1.0)
    p = tf.clip_by_value(y_pred, 1e-7, 1 - 1e-7)
    bce = -(y * tf.math.log(p) + (1 - y) * tf.math.log(1 - p))
    return tf.reduce_sum(bce * mask) / tf.maximum(tf.reduce_sum(mask), 1.0)


class SourceBalancedVal(tf.keras.callbacks.Callback):
    """Adds val_bal_loss: the masked BCE on the validation set, averaged per source
    with equal weight, so early stopping is not driven by the largest source."""

    def __init__(self, x, y, sources):
        super().__init__()
        self.x, self.y, self.sources = x, y, sources

    def on_epoch_end(self, epoch, logs=None):
        p = np.clip(self.model.predict(dataset(self.x, self.y, False, 256), verbose=0), 1e-7, 1 - 1e-7)
        losses = []
        for s in np.unique(self.sources):
            m = (self.sources == s)[:, None] & (self.y >= 0)
            if m.any():
                yy, pp = self.y[m], p[m]
                losses.append(float(-np.mean(yy * np.log(pp) + (1 - yy) * np.log(1 - pp))))
        if logs is not None:
            logs["val_bal_loss"] = float(np.mean(losses))
        print(f"  val_bal_loss {np.mean(losses):.4f} (per-source mean)", flush=True)


# ------------------------------------------------------------------ metrics
def auc(y, p):
    """ROC AUC by the rank-sum formula, with ties averaged."""
    order = np.argsort(p)
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    for v in np.unique(p):  # average ranks of ties
        m = p == v
        if m.sum() > 1:
            ranks[m] = ranks[m].mean()
    pos = y == 1
    n1, n0 = pos.sum(), (~pos).sum()
    if n1 == 0 or n0 == 0:
        return float("nan")
    return float((ranks[pos].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def prf(y, p, t):
    pred = p >= t
    tp = int((pred & (y == 1)).sum()); fp = int((pred & (y == 0)).sum()); fn = int((~pred & (y == 1)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"threshold": round(float(t), 4), "precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4),
            "tp": tp, "fp": fp, "fn": fn}


def choose_thresholds(y, p):
    """On validation data: threshold with the best F1, and the highest threshold reaching recall >= 0.90."""
    out = {}
    for k, name in enumerate(OUTPUTS):
        m = y[:, k] >= 0
        yy, pp = y[m, k], p[m, k]
        grid = np.linspace(0.01, 0.99, 99)
        f1s = [prf(yy, pp, t)["f1"] for t in grid]
        t_f1 = grid[int(np.argmax(f1s))]
        rec_ok = [t for t in grid if prf(yy, pp, t)["recall"] >= 0.90]
        out[name] = {"best_f1": float(t_f1), "recall90": float(max(rec_ok)) if rec_ok else 0.01}
    return out


def evaluate(y, p, thresholds, df=None):
    res = {}
    for k, name in enumerate(OUTPUTS):
        m = y[:, k] >= 0
        yy, pp = y[m, k], p[m, k]
        r = {"n_labelled": int(m.sum()), "n_positive": int((yy == 1).sum()), "auc": round(auc(yy, pp), 4)}
        for tname, t in thresholds[name].items():
            r[tname] = prf(yy, pp, t)
        if df is not None:  # per source
            r["by_source"] = {}
            for s in sorted(df.source.unique()):
                ms = m & (df.source.to_numpy() == s)
                if ms.sum():
                    r["by_source"][s] = {"n": int(ms.sum()), "auc": round(auc(y[ms, k], p[ms, k]), 4),
                                         "best_f1": prf(y[ms, k], p[ms, k], thresholds[name]["best_f1"])}
        res[name] = r
    return res


# ------------------------------------------------------------------ export
def export_int8(model, rep_x: np.ndarray, path: Path) -> dict:
    def rep():
        for i in range(len(rep_x)):
            yield [plain(rep_x[i], 0)[0].numpy()[None]]

    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = rep
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    conv.inference_input_type = tf.int8
    conv.inference_output_type = tf.int8
    blob = conv.convert()
    path.write_bytes(blob)
    # No default delegates: list the model's own ops, which the firmware must support.
    it = tf.lite.Interpreter(model_content=blob, experimental_op_resolver_type=
                             tf.lite.experimental.OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES)
    it.allocate_tensors()
    d, o = it.get_input_details()[0], it.get_output_details()[0]
    ops = collections.Counter(op["op_name"] for op in it._get_ops_details())
    return {"bytes": len(blob), "input": [d["shape"].tolist(), str(d["dtype"].__name__), list(map(float, d["quantization"]))],
            "output": [o["shape"].tolist(), str(o["dtype"].__name__), list(map(float, o["quantization"]))],
            "ops": dict(ops)}


def predict_int8(path: Path, x: np.ndarray) -> np.ndarray:
    it = tf.lite.Interpreter(model_path=str(path))
    it.allocate_tensors()
    d, o = it.get_input_details()[0], it.get_output_details()[0]
    si, zi = d["quantization"]
    so, zo = o["quantization"]
    out = np.empty((len(x), 2), dtype=np.float32)
    for i in range(len(x)):
        f = plain(x[i], 0)[0].numpy()
        q = np.clip(np.round(f / si + zi), -128, 127).astype(np.int8)[None]
        it.set_tensor(d["index"], q)
        it.invoke()
        out[i] = (it.get_tensor(o["index"])[0].astype(np.float32) - zo) * so
    return out


# ------------------------------------------------------------------ main
def main():
    global SEED, CAMERA_AUG  # set from --seed / --camera-aug; read by dataset() and augment()
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="tiny run to check the pipeline")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--head-epochs", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=30)
    # Run 20261114-145633 (lr 5e-4, BatchNorm trainable) had an erratic val loss
    # (0.56 to 1.10 between epochs); 1e-4 with frozen BatchNorm is the default since.
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--train-bn", action="store_true", help="also update BatchNorm layers when fine-tuning")
    # Ablation: train and validate on these sources only (comma-separated, e.g.
    # "pyro-sdis,d-fire"). The test set is never filtered, so every arm is scored
    # on the same test images, per source.
    ap.add_argument("--sources", default="", help="train/val sources; empty = all")
    ap.add_argument("--tag", default="", help="suffix for the run folder name")
    # The test set is not filtered: fire metrics stay comparable with earlier runs,
    # and the smoke metrics of a --fire-only run describe an untrained output.
    ap.add_argument("--fire-only", action="store_true",
                    help="train/val without smoke-only images or images lacking a fire label; smoke loss masked")
    ap.add_argument("--smoke-negatives", action="store_true",
                    help="with --fire-only: keep smoke-only images as fire = 0 examples (smoke output still masked)")
    # Improvement round (off by default, so earlier runs stay reproducible):
    ap.add_argument("--seed", type=int, default=SEED, help="random seed (repeat a setup with several seeds)")
    ap.add_argument("--camera-aug", action="store_true", help="blur, noise, JPEG and white-balance augmentation")
    ap.add_argument("--balance-sources", action="store_true",
                    help="sqrt-size source sampling in training; early stopping on the per-source mean val loss")
    a = ap.parse_args()
    srcs = [s for s in a.sources.split(",") if s] or None
    SEED, CAMERA_AUG = a.seed, a.camera_aug
    tf.keras.utils.set_random_seed(SEED)

    lim = (512, 256) if a.smoke else (None, None)
    if a.smoke:
        a.head_epochs, a.epochs = 1, 1
    run = RUNS / (time.strftime("%Y%m%d-%H%M%S") + ("-smoke" if a.smoke else "") + (f"-{a.tag}" if a.tag else ""))
    run.mkdir(parents=True)
    t0 = time.time()
    if a.smoke_negatives and not a.fire_only:
        ap.error("--smoke-negatives needs --fire-only")
    xtr, ytr, dtr = load_split("train", lim[0], srcs, a.fire_only, a.smoke_negatives)
    xva, yva, dva = load_split("val", lim[1], srcs, a.fire_only, a.smoke_negatives)
    xte, yte, dte = load_split("test", lim[1])
    print(f"loaded train {len(xtr)} val {len(xva)} test {len(xte)} in {time.time() - t0:.0f}s", flush=True)

    tr = dataset(xtr, ytr, True, a.batch, dtr.source.to_numpy() if a.balance_sources else None)
    va = dataset(xva, yva, False, a.batch)
    spe = int(np.ceil(len(xtr) / a.batch))  # one "epoch" = as many batches as the plain shuffle
    fit_kw = {"steps_per_epoch": spe} if a.balance_sources else {}
    model, base = build_model()

    base.trainable = False
    model.compile(tf.keras.optimizers.Adam(1e-3), loss=masked_bce)
    h1 = model.fit(tr, validation_data=va, epochs=a.head_epochs, verbose=2, **fit_kw)

    base.trainable = True
    if not a.train_bn:
        # A non-trainable BatchNorm layer runs in inference mode in Keras 3, so its
        # ImageNet statistics stay fixed while the convolutions are fine-tuned.
        for layer in base.layers:
            if isinstance(layer, tf.keras.layers.BatchNormalization):
                layer.trainable = False
    steps = a.epochs * spe
    sched = tf.keras.optimizers.schedules.CosineDecay(a.lr, steps)
    model.compile(tf.keras.optimizers.Adam(sched), loss=masked_bce)
    monitor = "val_loss"
    cb = []
    if a.balance_sources:
        cb.append(SourceBalancedVal(xva, yva, dva.source.to_numpy()))  # must run before EarlyStopping
        monitor = "val_bal_loss"
    cb += [tf.keras.callbacks.EarlyStopping(monitor=monitor, mode="min", patience=5, restore_best_weights=True),
           tf.keras.callbacks.CSVLogger(str(run / "history.csv"))]
    h2 = model.fit(tr, validation_data=va, epochs=a.epochs, callbacks=cb, verbose=2, **fit_kw)
    model.save(run / "model.keras")

    pva = model.predict(dataset(xva, yva, False, 256), verbose=0)
    thr = choose_thresholds(yva, pva)
    pte = model.predict(dataset(xte, yte, False, 256), verbose=0)
    rep_idx = np.random.default_rng(SEED).choice(len(xtr), size=min(300, len(xtr)), replace=False)
    tfl = export_int8(model, xtr[rep_idx], run / "pyronet_int8.tflite")
    # The deployed model is the int8 one, so its thresholds are chosen on its own val outputs.
    pva8 = predict_int8(run / "pyronet_int8.tflite", xva)
    thr8 = choose_thresholds(yva, pva8)
    pte8 = predict_int8(run / "pyronet_int8.tflite", xte)

    metrics = {
        "args": vars(a), "seed": SEED, "data": str(DATA.relative_to(ROOT)),
        "n": {"train": len(xtr), "val": len(xva), "test": len(xte)},
        "head_history": {k: [round(v, 4) for v in vs] for k, vs in h1.history.items()},
        "finetune_epochs_run": len(h2.history["loss"]),
        "best_val_loss": round(float(min(h2.history["val_loss"])), 4),
        "early_stopping_monitor": monitor,
        "best_monitored": round(float(min(h2.history[monitor])), 4),
        "thresholds_from_val": thr,
        "thresholds_from_val_int8": thr8,
        "gpus": [d.name for d in tf.config.list_physical_devices("GPU")],
        "val_float": evaluate(yva, pva, thr, dva),
        "test_float": evaluate(yte, pte, thr, dte),
        "test_int8": evaluate(yte, pte8, thr8, dte),
        "int8_vs_float_test_max_abs_diff": round(float(np.abs(pte8 - pte).max()), 4),
        "int8_vs_float_test_mean_abs_diff": round(float(np.abs(pte8 - pte).mean()), 4),
        "tflite": tfl,
        "params": int(model.count_params()),
        "minutes": round((time.time() - t0) / 60, 1),
    }
    (run / "metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    print(json.dumps({k: metrics[k] for k in ["n", "best_val_loss", "thresholds_from_val", "thresholds_from_val_int8", "test_float", "test_int8",
                                              "int8_vs_float_test_mean_abs_diff", "params", "minutes"]}, indent=1))
    print("tflite bytes", tfl["bytes"], "ops", tfl["ops"])
    print("run dir:", run)


if __name__ == "__main__":
    main()
