/*
  PyroNet - LoRa link test (SX1278 Ra-02, 433 MHz) between the field and the central node
  Upload the SAME sketch to both boards, changing only ROLE:
    field board   : #define ROLE_FIELD 1  -> sends "PING,<n>" every 2 s and waits for the ACK
    central board : #define ROLE_FIELD 0  -> listens and answers "ACK,<n>,<rssi>,<snr>"
  Same radio settings as pyronet_frame.h: 433 MHz, BW 125 kHz, SF9, CR 4/7, sync 0x12, 10 dBm.

  Wiring (both boards):
    LoRa 3.3V -> 3V3 (never 5 V)   GND -> GND
    SCK -> GPIO18   MISO -> GPIO19   MOSI -> GPIO23
    NSS -> GPIO5    RESET -> GPIO14  DIO0 -> GPIO26
    ANTENNA FITTED before powering (transmitting without it can destroy the module)
  Library: RadioLib (same version as the main firmware). Serial Monitor 115200.

  Pass: ACK rate ~100 % on the bench, RSSI around -30..-60 dBm at 1 m.
  Field test: walk away with the field board; note RSSI / SNR / loss vs distance.
  SF9 typically still decodes down to about -125 dBm RSSI and SNR -12 dB.
*/

#include <RadioLib.h>

#define ROLE_FIELD   1          // 1 = field board (sender), 0 = central board (answers)

#define LORA_NSS       5
#define LORA_DIO0      26
#define LORA_RST       14
#define LORA_FREQ_MHZ  433
#define LORA_BW_KHZ    125
#define LORA_SF        9
#define LORA_CR        7
#define LORA_SYNC      0x12
#define LORA_POWER     10

SX1278 radio = new Module(LORA_NSS, LORA_DIO0, LORA_RST, RADIOLIB_NC);

uint32_t seq = 0, sent = 0, acked = 0, received = 0;

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.printf("\n=== LoRa link test - %s board ===\n", ROLE_FIELD ? "FIELD (sender)" : "CENTRAL (answers)");

  ConfigLoRa_t cfg;
  cfg.frequency       = RADIOLIB_UNIT_MEGA(LORA_FREQ_MHZ);
  cfg.bandwidth       = RADIOLIB_UNIT_KILO(LORA_BW_KHZ);
  cfg.spreadingFactor = LORA_SF;
  cfg.codingRate      = LORA_CR;
  cfg.syncWord        = LORA_SYNC;
  cfg.power           = LORA_POWER;
  int st = radio.begin(cfg);
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("[LORA] init FAILED, code %d\n", st);
    Serial.println("  -2 (chip not found): check NSS 5, SCK 18, MISO 19, MOSI 23, RST 14, 3V3 and GND");
    Serial.println("  other codes: compare with RadioLib's error list (TypeDef.h)");
    while (true) delay(1000);
  }
  Serial.printf("[LORA] OK  %d MHz  BW %d kHz  SF%d  CR 4/%d  sync 0x%02X  %d dBm\n",
                LORA_FREQ_MHZ, LORA_BW_KHZ, LORA_SF, LORA_CR, LORA_SYNC, LORA_POWER);
}

#if ROLE_FIELD
void loop() {
  char msg[32];
  snprintf(msg, sizeof(msg), "PING,%lu", (unsigned long)++seq);
  uint32_t t0 = millis();
  int st = radio.transmit((uint8_t*)msg, strlen(msg));
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("#%lu TX failed, code %d\n", (unsigned long)seq, st);
    delay(2000);
    return;
  }
  sent++;

  uint8_t buf[64] = {0};
  st = radio.receive(buf, sizeof(buf) - 1, 1500);      // same ACK wait as field_node
  if (st == RADIOLIB_ERR_NONE) {
    size_t len = radio.getPacketLength();
    if (len >= sizeof(buf)) len = sizeof(buf) - 1;
    buf[len] = 0;
    unsigned long n = 0; int rRssi = 0; float rSnr = 0;
    if (sscanf((char*)buf, "ACK,%lu,%d,%f", &n, &rRssi, &rSnr) == 3 && n == seq) {
      acked++;
      Serial.printf("#%lu ACK in %lu ms | here: RSSI %.0f dBm SNR %.1f dB | central heard: RSSI %d dBm SNR %.1f dB | loss %.0f %%\n",
                    (unsigned long)seq, (unsigned long)(millis() - t0), radio.getRSSI(), radio.getSNR(),
                    rRssi, rSnr, 100.0 * (sent - acked) / sent);
    } else {
      Serial.printf("#%lu unexpected reply: \"%s\"\n", (unsigned long)seq, (char*)buf);
    }
  } else if (st == RADIOLIB_ERR_RX_TIMEOUT) {
    Serial.printf("#%lu no ACK (timeout) | loss %.0f %%\n", (unsigned long)seq, 100.0 * (sent - acked) / sent);
  } else if (st == RADIOLIB_ERR_CRC_MISMATCH) {
    Serial.printf("#%lu ACK damaged (CRC error) - weak link or interference\n", (unsigned long)seq);
  } else {
    Serial.printf("#%lu RX error, code %d\n", (unsigned long)seq, st);
  }
  delay(2000);
}

#else
void loop() {
  uint8_t buf[64] = {0};
  int st = radio.receive(buf, sizeof(buf) - 1, 1500);
  if (st == RADIOLIB_ERR_RX_TIMEOUT) return;           // nothing yet, listen again
  if (st == RADIOLIB_ERR_CRC_MISMATCH) { Serial.println("packet damaged (CRC error)"); return; }
  if (st != RADIOLIB_ERR_NONE) { Serial.printf("RX error, code %d\n", st); return; }

  size_t len = radio.getPacketLength();
  if (len >= sizeof(buf)) len = sizeof(buf) - 1;
  buf[len] = 0;
  float rssi = radio.getRSSI(), snr = radio.getSNR();
  received++;

  unsigned long n = 0;
  if (sscanf((char*)buf, "PING,%lu", &n) != 1) {
    Serial.printf("got %u bytes that are not a test PING (another PyroNet node?) RSSI %.0f\n", (unsigned)len, rssi);
    return;
  }
  char ack[48];
  snprintf(ack, sizeof(ack), "ACK,%lu,%d,%.1f", n, (int)rssi, snr);
  radio.transmit((uint8_t*)ack, strlen(ack));          // answer at once: the field board waits 1.5 s
  Serial.printf("PING #%lu | RSSI %.0f dBm  SNR %.1f dB | ACK sent | total received %lu\n",
                n, rssi, snr, (unsigned long)received);
}
#endif
