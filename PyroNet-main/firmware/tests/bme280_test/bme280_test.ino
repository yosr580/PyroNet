/*
  PyroNet - BME280 + DHT11 test (field node)
  1) scans the I2C bus and prints every address found (BME280 = 0x76 or 0x77)
  2) reads the BME280 (T, RH, pressure) and the DHT11 (T, RH) every 2 s, side by side
  Wiring: BME280 VIN/VCC -> 3V3, GND -> GND, SDA -> GPIO21, SCL -> GPIO22
          DHT11  +  -> 3V3, -  -> GND, S -> GPIO27
  Libraries: "Adafruit BME280 Library" (+ Adafruit Unified Sensor, Adafruit BusIO), "DHT sensor library"
  Serial Monitor 115200
*/

#include <Wire.h>
#include <Adafruit_BME280.h>
#include <DHT.h>

#define I2C_SDA 21
#define I2C_SCL 22
#define DHT_PIN 27

Adafruit_BME280 bme;
DHT dht(DHT_PIN, DHT11);
bool bmeOk = false;

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== BME280 + DHT11 test ===");
  Wire.begin(I2C_SDA, I2C_SCL);

  Serial.print("I2C scan:");
  int n = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) { Serial.printf(" 0x%02X", a); n++; }
  }
  Serial.println(n ? "" : " nothing found -> check SDA 21 / SCL 22 / 3V3 / GND");

  bmeOk = bme.begin(0x76, &Wire) || bme.begin(0x77, &Wire);
  if (bmeOk) Serial.printf("BME280 OK (chip id 0x%02X)\n", bme.sensorID());
  else Serial.println("BME280 not started: wrong address, wiring, or the board is a BMP280 (no humidity, chip id 0x58)");
  dht.begin();
}

void loop() {
  if (bmeOk)
    Serial.printf("BME280: %.1f C  %.0f %%  %.1f hPa", bme.readTemperature(), bme.readHumidity(),
                  bme.readPressure() / 100.0);
  else
    Serial.print("BME280: --");
  float t = dht.readTemperature(), h = dht.readHumidity();
  if (isnan(t) || isnan(h)) Serial.println("   |   DHT11: read failed");
  else Serial.printf("   |   DHT11: %.1f C  %.0f %%\n", t, h);
  delay(2000);
}
