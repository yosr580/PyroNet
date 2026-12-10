"""Fire classifier on the PC: loads the deployed int8 model, same quantisation as the ESP32-CAM code."""
import io

import numpy as np
import pytest

tflite = pytest.importorskip("tensorflow", reason="TensorFlow not installed (pip install -r requirements-cnn.txt)")

from pyronet_pc.fire_cnn import FireCNN  # noqa: E402


@pytest.fixture(scope="module")
def cnn():
    return FireCNN()


def test_quantisation_matches_firmware(cnn):
    scale, zero = cnn.inp["quantization"]
    assert abs(scale - 0.0078431386500597) < 1e-9 and zero == -1          # pyronet_cnn.h kInScale / kInZero
    oscale, ozero = cnn.out["quantization"]
    assert abs(oscale - 0.00390625) < 1e-9 and ozero == -128               # kOutScale / kOutZero


def test_prediction_is_a_probability(cnn):
    from PIL import Image
    rgb = (np.random.default_rng(0).random((240, 320, 3)) * 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "JPEG")
    p = cnn.predict_jpeg(buf.getvalue())
    assert 0.0 <= p <= 1.0
