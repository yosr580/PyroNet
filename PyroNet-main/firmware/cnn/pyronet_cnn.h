// PyroNet - on-device pre/post-processing for the fire classifier (ml/fire_classifier/deployed/)
// Runtime-independent: works with esp-tflite-micro (ESP-IDF), TensorFlowLite_ESP32 (Arduino) or
// an Edge Impulse BYOM library. It reproduces the training pipeline of ml/fire_classifier/train.py:
//   RGB, WHOLE frame resized to 128x128 (antialiased), then to 96x96; x/127.5 - 1;
//   int8 input  q = round(x / 0.0078431386500597) + (-1), clipped to [-128, 127]
//   int8 output p = (q - (-128)) * 0.00390625   (sigmoid probability), order [fire, smoke]
// Values from deployed.json (run 20261207-025604-v4-smokeneg-s2). The SMOKE output is not trained
// in this run and must be ignored.
// Area (box) resizing is used for the antialiased resize; TensorFlow uses a triangle filter, so
// scores can differ slightly: check PC vs device on the same JPEG before trusting thresholds.
#pragma once
#include <stdint.h>
#include <math.h>

namespace pyronet {

constexpr int   kIn          = 96;
constexpr int   kMid         = 128;
constexpr float kInScale     = 0.0078431386500597f;
constexpr int   kInZero      = -1;
constexpr float kOutScale    = 0.00390625f;
constexpr int   kOutZero     = -128;
constexpr float kFireBestF1  = 0.22f;   // validation threshold, best F1 (int8)
constexpr float kFireRecall90 = 0.41f;  // validation threshold for recall 90 % (int8)

// Area-average resize of an interleaved RGB888 image (exact pixel coverage, separable weights).
inline void resizeAreaRgb(const uint8_t* src, int sw, int sh, uint8_t* dst, int dw, int dh) {
  const float fx = (float)sw / dw, fy = (float)sh / dh;
  for (int y = 0; y < dh; y++) {
    const float y0 = y * fy, y1 = (y + 1) * fy;
    for (int x = 0; x < dw; x++) {
      const float x0 = x * fx, x1 = (x + 1) * fx;
      float acc[3] = {0, 0, 0}, wsum = 0;
      for (int sy = (int)y0; sy < (int)ceilf(y1) && sy < sh; sy++) {
        const float wy = fminf(y1, sy + 1.0f) - fmaxf(y0, (float)sy);
        if (wy <= 0) continue;
        for (int sx = (int)x0; sx < (int)ceilf(x1) && sx < sw; sx++) {
          const float wx = fminf(x1, sx + 1.0f) - fmaxf(x0, (float)sx);
          if (wx <= 0) continue;
          const float w = wx * wy;
          const uint8_t* p = src + 3 * (sy * sw + sx);
          acc[0] += w * p[0]; acc[1] += w * p[1]; acc[2] += w * p[2];
          wsum += w;
        }
      }
      uint8_t* q = dst + 3 * (y * dw + x);
      for (int c = 0; c < 3; c++) q[c] = (uint8_t)fminf(255.0f, fmaxf(0.0f, acc[c] / wsum + 0.5f));
    }
  }
}

// frame (RGB888, any size) -> int8 model input [96*96*3]. mid = scratch buffer of 128*128*3 bytes.
// bgr = true if the decoder delivers B,G,R order (check with a red object: the model expects R,G,B).
inline void prepareInput(const uint8_t* rgb, int w, int h, uint8_t* mid, uint8_t* small96, int8_t* input,
                         bool bgr = false) {
  resizeAreaRgb(rgb, w, h, mid, kMid, kMid);
  resizeAreaRgb(mid, kMid, kMid, small96, kIn, kIn);
  for (int i = 0; i < kIn * kIn * 3; i++) {
    const int src = bgr ? (i - i % 3) + (2 - i % 3) : i;   // swap channels 0 and 2 when bgr
    const float x = small96[src] / 127.5f - 1.0f;
    long q = lroundf(x / kInScale) + kInZero;
    input[i] = (int8_t)(q < -128 ? -128 : q > 127 ? 127 : q);
  }
}

inline float dequantize(int8_t q) { return (q - kOutZero) * kOutScale; }

// Alarm only after N consecutive frames above the threshold (handoff recommendation).
struct FireAlarm {
  int need = 3, hits = 0;
  bool update(float pFire, float threshold = kFireBestF1) {
    hits = (pFire >= threshold) ? hits + 1 : 0;
    return hits >= need;
  }
};

}  // namespace pyronet
