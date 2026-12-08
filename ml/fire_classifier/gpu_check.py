# Author: Oussama Ben Henia — 2026
"""Check that TensorFlow sees the GPU and runs a matmul on it."""
import time

import tensorflow as tf

gpus = tf.config.list_physical_devices("GPU")
print("TF", tf.__version__, "GPUs", gpus)
with tf.device("/GPU:0" if gpus else "/CPU:0"):
    a = tf.random.normal((4096, 4096))
    tf.matmul(a, a).numpy()  # warm-up
    t = time.time()
    b = tf.matmul(a, a)
    b.numpy()
    print("matmul 4096x4096:", round(time.time() - t, 4), "s on", b.device)
