// PyroNet regional danger model: logistic regression on the FWI codes (FFMC, ISI, FWI).
// Trained on the Algerian forest fires data (UCI 547 and extended set), generated file.
#pragma once
#include <math.h>

#define DANGER_MODEL_THRESHOLD 0.4857f   // P(fire day) catching 90% of fire days
static const float DANGER_CLASS_EDGES[4] = {0.10f, 0.30f, 0.60f, 0.85f};
static const char* const DANGER_CLASS_NAMES[5] = {"LOW", "MODERATE", "HIGH", "VERY HIGH", "EXTREME"};

// inputs: FFMC, ISI, FWI (Canadian Fire Weather Index codes)
static inline float danger_probability(float ffmc, float isi, float fwi) {
  float z = -19.5872926f + 0.198929654f * ffmc + 0.0740041393f * isi + 0.169948179f * fwi;
  return 1.0f / (1.0f + expf(-z));
}

static inline const char* danger_class_name(float p) {
  int c = 0;
  while (c < 4 && p >= DANGER_CLASS_EDGES[c]) c++;
  return DANGER_CLASS_NAMES[c];
}
