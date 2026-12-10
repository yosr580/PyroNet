/*
  PyroNet - All field node sensors at once (final wiring, same ADC settings as field_node.ino)
  Run it after each sensor passed its own test, with everything wired as in the final pinout.
  Wiring:
    MQ-2 AO -> 10k/10k divider -> GPIO34     MQ-4 AO -> divider -> GPIO35
    MQ-5 AO -> divider -> GPIO32             MQ-7 AO -> divider -> GPIO33
    (MQ VCC -> power bank 5 V, MQ GND -> common GND)
    BME280 SDA -> GPIO21, SCL -> GPIO22, VIN -> 3V3
    DHT11  S   -> GPIO27, + -> 3V3
    Flame  DO  -> GPIO13, VCC -> 3V3
  Libraries: Adafruit BME280 (+ Unified Sensor, BusIO), DHT sensor library
  Serial Monitor 115200. Prints one block every 2 s. MQ sensors need ~5 min to warm up.
*/

#include <Wire.h>
#include <Adafruit_BME280.h>
#include <DHT.h>

#define I2C_SDA       21
#define I2C_SCL       22
#define DHT_PIN       27
#define FLAME_PIN     13
#define FLAME_ACTIVE  LOW

const char*   MQ_NAMES[4] = {"MQ-2", "MQ-4", "MQ-5", "MQ-7"};
const uint8_t MQ_PINS[4]  = {34, 35, 32, 33};
const adc_attenuation_t MQ_ATTEN[4] = {ADC_2_5db, ADC_2_5db, ADC_2_5db, ADC_0db};   // as field_node
const uint16_t MQ_PIN_MAX_MV[4] = {1250, 1250, 1250, 950};                         // usable range per atten
const float MQ_DIVIDER = 2.0;

Adafruit_BME280 bme;
DHT dht(DHT_PIN, DHT11);
bool bmeOk = false;
uint32_t flameHits = 0;

void setup() {
  Serial.begin(115200);
  delay(1000);
  analogReadResolution(12);
  for (int i = 0; i < 4; i++) analogSetPinAttenuation(MQ_PINS[i], MQ_ATTEN[i]);
  pinMode(FLAME_PIN, INPUT_PULLUP);
  Wire.begin(I2C_SDA, I2C_SCL);
  bmeOk = bme.begin(0x76, &Wire) || bme.begin(0x77, &Wire);
  dht.begin();
  Serial.println("\n=== PyroNet field node - all sensors ===");
  Serial.printf("BME280: %s\n", bmeOk ? "OK" : "NOT FOUND (wiring, address, or it is a BMP280)");
}

void loop() {
  uint32_t t = millis() / 1000;
  Serial.printf("------------------------------ t = %lus %s\n", (unsigned long)t, t < 300 ? "(MQ warming up)" : "");

  for (int i = 0; i < 4; i++) {
    uint32_t raw = 0, mv = 0;
    for (int k = 0; k < 16; k++) { raw += analogRead(MQ_PINS[i]); mv += analogReadMilliVolts(MQ_PINS[i]); delay(1); }
    raw /= 16; mv /= 16;
    const char* st = raw >= 4090 ? "SATURATED -> missing divider or GND?"
                   : mv < 20     ? "~0 V -> AO disconnected / sensor not powered?"
                   : mv > MQ_PIN_MAX_MV[i] * 0.9 ? "near top of range" : "ok";
    Serial.printf("%-5s GPIO%-2u  pin %4u mV  AO %5.0f mV  %s\n", MQ_NAMES[i], MQ_PINS[i], mv, mv * MQ_DIVIDER, st);
  }

  if (bmeOk) Serial.printf("BME280  %.1f C  %.0f %%RH  %.1f hPa\n",
                           bme.readTemperature(), bme.readHumidity(), bme.readPressure() / 100.0);
  else       Serial.println("BME280  --");

  float dt = dht.readTemperature(), dh = dht.readHumidity();
  if (isnan(dt) || isnan(dh)) Serial.println("DHT11   read failed (GPIO27, 3V3, GND)");
  else                        Serial.printf("DHT11   %.1f C  %.0f %%RH\n", dt, dh);

  bool flame = digitalRead(FLAME_PIN) == FLAME_ACTIVE;
  if (flame) flameHits++;
  Serial.printf("FLAME   %s  (seen in %lu readings)\n", flame ? ">>> FLAME <<<" : "none", (unsigned long)flameHits);

  delay(2000);
}
