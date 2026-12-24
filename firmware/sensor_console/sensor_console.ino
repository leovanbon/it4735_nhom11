#include <DHT.h>
#include "telemetry.h"

#ifndef G11_PRESENCE_PIN
#define G11_PRESENCE_PIN 33
#endif

constexpr int DHT_PIN = 27;
constexpr int CO2_RX_PIN = 16;
constexpr int CO2_TX_PIN = 17;
constexpr int PRESENCE_PIN = G11_PRESENCE_PIN;
constexpr int OCCUPANCY_LED_PIN = 23;
static_assert(PRESENCE_PIN != OCCUPANCY_LED_PIN, "Radar and occupancy LED need separate pins");
constexpr unsigned long SAMPLE_INTERVAL_MS = 5000;
constexpr unsigned long CO2_WARMUP_MS = 180000;
constexpr unsigned long CO2_REPLY_TIMEOUT_MS = 1500;
constexpr int C8_MIN_PPM = 400;
constexpr int MAX_PPM = 5000;
constexpr unsigned long PRESENCE_HOLD_MS = 3000;

DHT dht(DHT_PIN, DHT22);
HardwareSerial co2Serial(2);
uint8_t co2Bytes[18];
size_t co2ByteCount;
bool c8Protocol = false;
unsigned long lastSampleAt;
unsigned long lastPresenceAt;
bool occupied;

int readCO2() {
  co2ByteCount = 0;
  // C8 broadcasts faster than this sketch samples. Discard the queued readings.
  const int queued = co2Serial.available();
  for (int i = 0; i < queued; ++i) {
    co2Serial.read();
  }
  const uint8_t request[] = {0xff, 0x01, 0x86, 0, 0, 0, 0, 0, 0x79};
  uint8_t response[16];
  size_t frameSize = 0;
  size_t length = 0;
  bool badChecksum = false;
  if (!c8Protocol) {
    co2Serial.write(request, sizeof(request));
  }
  const unsigned long started = millis();
  while (millis() - started < CO2_REPLY_TIMEOUT_MS) {
    const int byte = co2Serial.read();
    if (byte < 0) {
      delay(1);
      continue;
    }
    if (co2ByteCount < sizeof(co2Bytes)) {
      co2Bytes[co2ByteCount++] = byte;
    }
    if (length < 2) {
      if (length == 1 && response[0] == 0xff && byte == 0x86) {
        frameSize = 9;
      } else if (length == 1 && response[0] == 0x42 && byte == 0x4d) {
        frameSize = 16;
      } else {
        length = 0;
        if (byte == 0xff || byte == 0x42) {
          response[length++] = byte;
        }
        continue;
      }
    }
    response[length++] = byte;
    if (length != frameSize) {
      continue;
    }

    if (frameSize == 16) {
      // C8 broadcast frames store the low eight bits of the sum in the last byte.
      uint8_t sum = 0;
      for (size_t i = 0; i < frameSize - 1; ++i) {
        sum += response[i];
      }
      if (sum == response[15]) {
        c8Protocol = true;
        return (response[6] << 8) | response[7];
      }
    } else {
      uint8_t sum = 0;
      for (size_t i = 1; i < frameSize; ++i) {
        sum += response[i];
      }
      if (sum == 0) {
        c8Protocol = false;
        return (response[2] << 8) | response[3];
      }
    }
    badChecksum = true;
    length = 0;
  }
  if (badChecksum) {
    return -3;
  }
  if (co2ByteCount == 0) {
    return -1;
  }
  return length >= 2 ? -4 : -2;
}

void setup() {
  Serial.begin(115200);
  control::begin();
  Serial.printf("Relay GPIO%d active %s\n", control::RELAY_PIN, control::RELAY_ON == HIGH ? "HIGH" : "LOW");
  dht.begin();
  co2Serial.begin(9600, SERIAL_8N1, CO2_RX_PIN, CO2_TX_PIN);
  pinMode(PRESENCE_PIN, INPUT_PULLDOWN);
  pinMode(OCCUPANCY_LED_PIN, OUTPUT);
  digitalWrite(OCCUPANCY_LED_PIN, LOW);
  Serial.printf("Room monitor: DHT22 GPIO27 | CO2 RX16/TX17 | LD2420 GPIO%d\n", PRESENCE_PIN);
  telemetry::begin();
}

void loop() {
  const unsigned long now = millis();
  const bool detected = digitalRead(PRESENCE_PIN) == HIGH;
  control::observeRadar(detected, now);
  control::update();
  telemetry::poll();
  if (detected) {
    occupied = true;
    lastPresenceAt = now;
  } else if (now - lastPresenceAt >= PRESENCE_HOLD_MS) {
    occupied = false;
  }
  // Start the hold with a dark half-cycle so a dropout is visible immediately.
  const bool blink = occupied && ((now - lastPresenceAt) / 500UL) % 2;
  digitalWrite(OCCUPANCY_LED_PIN, detected || blink ? HIGH : LOW); 
  if (now - lastSampleAt < SAMPLE_INTERVAL_MS) {  // 5 secs
    delay(1);
    return;
  }
  lastSampleAt = now;
  const float humidity = dht.readHumidity();
  const float temperature = dht.readTemperature();
  const int ppm = readCO2();

  const unsigned long elapsed = millis();
  const bool outOfRange = ppm > MAX_PPM || (c8Protocol && ppm >= 0 && ppm < C8_MIN_PPM);
  Serial.printf("[%lus] ", elapsed / 1000);
  if (isnan(temperature) || isnan(humidity)) {
    Serial.print("DHT22: no valid reading");
  } else {
    Serial.printf("DHT22: %.1f C, %.1f %%RH", temperature, humidity);
  }

  if (ppm == -1) {
    Serial.print(" | CO2: UART timeout");
  } else if (ppm == -2) {
    Serial.print(" | CO2: invalid UART header");
  } else if (ppm == -3) {
    Serial.print(" | CO2: checksum mismatch");
  } else if (ppm == -4) {
    Serial.print(" | CO2: incomplete UART frame");
  } else if (outOfRange) {
    Serial.printf(" | CO2: OUT OF RANGE (raw: %d ppm)", ppm);
  } else {
    Serial.printf(" | CO2 (%s): %d ppm", c8Protocol ? "C8" : "MH-Z19", ppm);
  }
  if (ppm < 0 && co2ByteCount > 0) {
    Serial.print(" [RX:");
    for (size_t i = 0; i < co2ByteCount; ++i) {
      Serial.printf(" %02X", static_cast<unsigned>(co2Bytes[i]));
    }
    Serial.print("]");
  }
  if (elapsed < CO2_WARMUP_MS) {
    Serial.printf(" (warm-up, %lus left)", (CO2_WARMUP_MS - elapsed + 999) / 1000);
  }
  Serial.printf(" | LD2420: %s\n", occupied ? "PRESENT" : "CLEAR");
  const char *co2Status = "ok";
  if (ppm < 0) co2Status = "uart_error";
  else if (outOfRange) co2Status = "out_of_range";
  else if (elapsed < CO2_WARMUP_MS) co2Status = "warmup";
  control::temperature = temperature >= -40 && temperature <= 80 ? temperature : NAN;
  control::humidity = humidity >= 0 && humidity <= 100 ? humidity : NAN;
  control::co2 = strcmp(co2Status, "ok") == 0 ? ppm : -1;
  control::sensorError = !isfinite(control::temperature) || !isfinite(control::humidity) || ppm < 0 || outOfRange;
  control::update();
  Serial.printf("Profile=%s remaining=%lus fan=%s reason=%s temp_on=%.1f temp_off=%.1f\n",
                control::vacant ? "vacant" : "occupied", (unsigned long)control::remainingSeconds,
                control::fan ? "on" : "off", control::fanReason(),
                control::vacant ? control::config.vacantOn : control::config.tempOn,
                control::vacant ? control::config.vacantOff : control::config.tempOff);
  telemetry::send(occupied, co2Status);
}
