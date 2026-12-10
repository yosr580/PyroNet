"""Fire classifier (MobileNetV2 0.35, int8) run on the PC with the deployed TFLite model of
ml/fire_classifier/deployed/. Preprocessing is the one of the training code (train.py / live_web.py):
whole frame resized to 128x128 with antialiasing, then to 96x96, scaled to [-1, 1], quantised with
the model's input parameters. Output 0 is P(fire); the smoke output of this run is not trained."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

import numpy as np

from . import config as C

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")


def _interpreter(path: Path):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            import tensorflow as tf
            Interpreter = tf.lite.Interpreter
    return Interpreter(model_path=str(path))


def _resize(img: np.ndarray, size: int) -> np.ndarray:
    """Antialiased resize. TensorFlow (as in training) when installed, otherwise Pillow's bilinear
    filter, which is also antialiased when shrinking; scores can differ by about 0.01."""
    try:
        import tensorflow as tf
        return tf.image.resize(img, (size, size), antialias=True).numpy()
    except ImportError:
        from PIL import Image
        im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
        return np.asarray(im.resize((size, size), Image.BILINEAR), np.float32)


class FireCNN:
    def __init__(self, model_dir: Path | str = C.FIRE_CNN_DIR):
        model_dir = Path(model_dir)
        self.info = json.loads((model_dir / "deployed.json").read_text())
        th = self.info["thresholds_int8_from_val"]["fire"]
        self.threshold_f1, self.threshold_recall90 = th["best_f1"], th["recall90"]
        self.it = _interpreter(model_dir / "pyronet_int8.tflite")
        self.it.allocate_tensors()
        self.inp, self.out = self.it.get_input_details()[0], self.it.get_output_details()[0]

    def preprocess(self, rgb: np.ndarray) -> np.ndarray:
        x = _resize(rgb.astype(np.float32), 128)
        x = np.floor(np.clip(x, 0, 255))                         # the uint8 cache step of training
        x = _resize(x, 96) / 127.5 - 1.0
        scale, zero = self.inp["quantization"]
        return np.clip(np.round(x / scale + zero), -128, 127).astype(np.int8)[None]

    def predict_rgb(self, rgb: np.ndarray) -> float:
        self.it.set_tensor(self.inp["index"], self.preprocess(rgb))
        self.it.invoke()
        q = self.it.get_tensor(self.out["index"])[0, 0]
        scale, zero = self.out["quantization"]
        return float((int(q) - zero) * scale)

    def predict_jpeg(self, data: bytes) -> float:
        from PIL import Image
        return self.predict_rgb(np.asarray(Image.open(io.BytesIO(data)).convert("RGB")))
