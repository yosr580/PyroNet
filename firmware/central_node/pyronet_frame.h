// PyroNet - shared LoRa frame definition (identical copy in field_node/ and central_node/)
#pragma once
#include <Arduino.h>

#define PYRO_MAGIC  0xA5
#define PYRO_ACK    0xAC

// flags
#define FLAG_CALIBRATING 0x01   // MQ warm-up / baseline not finished
#define FLAG_DHT_OK      0x02   // temperature / humidity available (BME280 or DHT11)
#define FLAG_CAM_OK      0x04   // camera answered and last image was valid
#define FLAG_BME_OK      0x08   // BME280 working (T/RH/pressure from BME280, else from DHT11)

// cues (independent evidence seen by the node)
#define CUE_GAS    0x01         // MQ-2 / MQ-4 / MQ-5 above threshold (VOC / pyrolysis gases / smoke)
#define CUE_CO     0x02         // MQ-7 above threshold (smouldering)
#define CUE_HEAT   0x04         // DHT11 temperature rise
#define CUE_CAM    0x08         // camera plume-growth verdict = SMOKE
#define CUE_DRIFT  0x10         // CUSUM: slow persistent gas rise

struct __attribute__((packed)) PyroFrame {
  uint8_t  magic;        // 0xA5
  uint8_t  nodeId;
  uint16_t seq;          // frame counter
  uint8_t  level;        // 0 Sentinel, 1 Watch, 2 Suspected, 3 Confirmed (FIRE)
  uint8_t  flags;
  uint8_t  cues;         // CUE_* bits
  uint8_t  sNode;        // local risk score 0-100 (air composition + heat + dryness)
  int16_t  temp_x10;     // degC x10
  uint8_t  rh;           // % RH
  uint8_t  vpd_x10;      // kPa x10
  int16_t  mqDev_x10[4]; // MQ2, MQ4, MQ5, MQ7 deviation from baseline, % x10
  uint16_t imgBytes;     // size of the last camera image (0 = none)
  uint8_t  camProb;      // camera smoke probability, %
  int8_t   camBearing;   // smoke direction relative to camera axis, degrees (-33..+33)
  uint16_t press_x10;    // air pressure, hPa x10 (0 = no BME280)
  uint16_t crc;          // CRC-16/CCITT of all previous bytes
};
static_assert(sizeof(PyroFrame) == 28, "PyroFrame must be 28 bytes");

static const char* LEVEL_NAMES[] = {"SENTINEL", "WATCH", "SUSPECTED", "CONFIRMED"};
static const char* MQ_NAMES[]    = {"MQ2", "MQ4", "MQ5", "MQ7"};

inline uint16_t crc16(const uint8_t* d, size_t n) {
  uint16_t c = 0xFFFF;
  for (size_t i = 0; i < n; i++) {
    c ^= (uint16_t)d[i] << 8;
    for (int b = 0; b < 8; b++) c = (c & 0x8000) ? (c << 1) ^ 0x1021 : (c << 1);
  }
  return c;
}

// LoRa settings: MUST be identical on both nodes
#define LORA_NSS       5
#define LORA_DIO0      26
#define LORA_RST       14
#define LORA_FREQ_MHZ  433
#define LORA_BW_KHZ    125
#define LORA_SF        9
#define LORA_CR        7
#define LORA_SYNC      0x12
#define LORA_POWER     10
