/*
  PyroNet - Lecture simple de tous les capteurs (Serial Monitor 115200 bauds)
  Affiche le nom du capteur devant chaque valeur, toutes les secondes.
  Carte : "ESP32 Dev Module"
  Bibliothèque : "DHT sensor library" (Adafruit)

  Branchement :
    MQ2 AO -> diviseur 10k/10k -> GPIO34
    MQ4 AO -> diviseur 10k/10k -> GPIO35
    MQ5 AO -> diviseur 10k/10k -> GPIO32
    MQ7 AO -> diviseur 10k/10k -> GPIO33
    DHT11 DATA -> GPIO27 (VCC 3V3)
    GND commun : LM2596 OUT-  <->  GND ESP32
*/

#include <DHT.h>

#define DHT_PIN 27
DHT dht(DHT_PIN, DHT11);

const char*   NOMS[] = {"MQ2", "MQ4", "MQ5", "MQ7"};
const uint8_t PINS[] = {34, 35, 32, 33};
const float   DIVISEUR = 2.0;      // diviseur 10k / 10k

void setup() {
  Serial.begin(115200);
  delay(1000);
  analogReadResolution(12);
  dht.begin();
  Serial.println("\n=== Lecture des capteurs PyroNet ===");
}

void loop() {
  Serial.println("--------------------------------------------");

  // Capteurs de gaz MQ
  for (int i = 0; i < 4; i++) {
    uint32_t brut = 0, mv = 0;
    for (int k = 0; k < 8; k++) {             // moyenne de 8 lectures
      brut += analogRead(PINS[i]);
      mv   += analogReadMilliVolts(PINS[i]);
      delay(2);
    }
    brut /= 8;
    mv   /= 8;

    Serial.printf("%s : brut = %4u | broche ESP32 = %4u mV | sortie capteur AO = %4.0f mV",
                  NOMS[i], brut, mv, mv * DIVISEUR);
    if (brut >= 4090) Serial.print("   <-- SATURE (plus de 3,1 V sur la broche !)");
    Serial.println();
  }

  // DHT11
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) {
    Serial.println("DHT11 : erreur de lecture (verifier GPIO27, 3V3, GND)");
  } else {
    Serial.printf("DHT11 Temperature : %.1f C\n", t);
    Serial.printf("DHT11 Humidite    : %.0f %%\n", h);
  }

  delay(1000);
}
