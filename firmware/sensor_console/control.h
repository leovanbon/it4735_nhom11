#pragma once

#include <Arduino.h>
#include <Preferences.h>
#include <time.h>

#ifndef G11_RELAY_ACTIVE_HIGH
#define G11_RELAY_ACTIVE_HIGH 0
#endif

namespace control {
constexpr int RELAY_PIN = 26;
constexpr int ALARM_PIN = 25;
constexpr int RELAY_ON = G11_RELAY_ACTIVE_HIGH ? HIGH : LOW;
constexpr int RELAY_OFF = G11_RELAY_ACTIVE_HIGH ? LOW : HIGH;
constexpr size_t WINDOW_LIMIT = 32;

struct LegacyThresholds {
  double tempOn = 30;
  double tempOff = 28;
  double co2On = 1000;
  double co2Off = 800;
  double tempAlarm = 30;
  double co2Alarm = 1000;
  double humidityAlarm = 80;
};

struct Thresholds : LegacyThresholds {
  double vacantOn = 35;
  double vacantOff = 33;
  uint32_t vacancySeconds = 120;
};

struct Window {
  int64_t start;
  int64_t end;
};

struct Schedule {
  uint64_t revision = 0;
  size_t count = 0;
  Window windows[WINDOW_LIMIT]{};
};

inline Preferences nvs;
inline bool storageReady;
inline Thresholds config;
inline Schedule schedule;
inline bool manualMode;
inline bool manualFan;
inline bool thermalDemand;
inline bool co2Demand;
inline bool vacant;
inline bool scheduled;
inline bool radarHigh;
inline uint32_t lastDetectionMs;
inline uint32_t remainingSeconds;

inline void observeRadar(bool detected, uint32_t now) {
  radarHigh = detected;
  if (detected) lastDetectionMs = now;
}

inline const char *fanReason() {
  if (manualMode) return "manual";
  if (co2Demand) return "co2";
  if (thermalDemand) return "temperature";
  return scheduled ? "schedule" : "idle";
}
inline bool fan;
inline bool alarm;
inline bool sensorError;
inline float temperature = NAN;
inline float humidity = NAN;
inline int co2 = -1;

inline int64_t clockTime() {
  const int64_t now = time(nullptr);
  return now >= 1704067200 ? now : 0;
}

inline void begin() {
  pinMode(RELAY_PIN, RELAY_OFF == HIGH ? INPUT_PULLUP : INPUT_PULLDOWN);
  digitalWrite(RELAY_PIN, RELAY_OFF);
  pinMode(RELAY_PIN, OUTPUT);
  pinMode(ALARM_PIN, OUTPUT);
  digitalWrite(ALARM_PIN, LOW);
  lastDetectionMs = millis();
  storageReady = nvs.begin("g11-control", false);
  if (storageReady) {
    Thresholds saved;
    LegacyThresholds old;
    if (nvs.getBytesLength("thresholdsV2") == sizeof(saved) &&
        nvs.getBytes("thresholdsV2", &saved, sizeof(saved)) == sizeof(saved)) {
      config = saved;
    } else if (nvs.getBytesLength("thresholds") == sizeof(old) &&
               nvs.getBytes("thresholds", &old, sizeof(old)) == sizeof(old)) {
      static_cast<LegacyThresholds &>(config) = old;
      config.vacantOn = fmax(old.tempOn, config.vacantOn);
      config.vacantOff = fmax(old.tempOff, config.vacantOff);
    }
    Schedule savedSchedule;
    if (nvs.getBytesLength("schedule") == sizeof(savedSchedule) &&
        nvs.getBytes("schedule", &savedSchedule, sizeof(savedSchedule)) == sizeof(savedSchedule) &&
        savedSchedule.count <= WINDOW_LIMIT) {
      schedule = savedSchedule;
    }
  }
}

inline void update() {
  // Count from raw OT2, independently of the short presence indicator hold.
  const uint32_t elapsed = uint32_t(millis()) - lastDetectionMs;
  const uint32_t timeout = config.vacancySeconds * 1000U;
  vacant = !radarHigh && elapsed >= timeout;
  remainingSeconds = radarHigh || vacant ? 0 : (timeout - elapsed + 999U) / 1000U;
  if (isfinite(temperature)) {
    if (temperature > (vacant ? config.vacantOn : config.tempOn)) thermalDemand = true;
    else if (temperature < (vacant ? config.vacantOff : config.tempOff)) thermalDemand = false;
  }
  if (co2 >= 0) {
    if (co2 > config.co2On) co2Demand = true;
    else if (co2 < config.co2Off) co2Demand = false;
  }
  alarm = (isfinite(temperature) && temperature > config.tempAlarm) ||
          (isfinite(humidity) && humidity > config.humidityAlarm) ||
          (co2 >= 0 && co2 > config.co2Alarm);

  const int64_t now = clockTime();
  scheduled = false;
  for (size_t i = 0; i < schedule.count && schedule.windows[i].start <= now; ++i) {
    if (now < schedule.windows[i].end) {
      scheduled = true;
      break;
    }
  }
  fan = manualMode ? manualFan : thermalDemand || co2Demand || scheduled;
  digitalWrite(RELAY_PIN, fan ? RELAY_ON : RELAY_OFF);
  digitalWrite(ALARM_PIN, alarm || sensorError ? HIGH : LOW);
}

inline bool saveConfig(const Thresholds &value) {
  if (memcmp(&value, &config, sizeof(value)) == 0) return true;
  if (!storageReady || nvs.putBytes("thresholdsV2", &value, sizeof(value)) != sizeof(value)) return false;
  config = value;
  return true;
}

inline bool saveSchedule(const Schedule &value) {
  if (value.revision == schedule.revision) return true;
  if (!storageReady || nvs.putBytes("schedule", &value, sizeof(value)) != sizeof(value)) return false;
  schedule = value;
  return true;
}
}
