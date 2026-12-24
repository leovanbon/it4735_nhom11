#pragma once

#if __has_include("wifi_config.h")
#include "wifi_config.h"
#endif
#include "control.h"

#if __has_include("wifi_config.h")
#include "wifi_profiles.h"
#include <atomic>
#include "clock_sync.h"
#include <cJSON.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <mqtt_client.h>

#ifndef G11_ROOM_ID
#define G11_ROOM_ID "room01"
#endif
#ifndef G11_DEVICE_ID
#define G11_DEVICE_ID "esp32-room01-01"
#endif

#include "ota.h"

namespace telemetry {
constexpr size_t COMMAND_CAPACITY = 2048;
constexpr size_t SAMPLE_CAPACITY = 1024;
constexpr uint64_t FRESH_SAMPLE_MS = 10000;
constexpr uint64_t FRESH_PUBLISH_INTERVAL_MS = 5000;
constexpr uint64_t PUBLISH_RETRY_MS = 20000;
constexpr uint64_t MAX_SAMPLE_AGE_MS = 7ULL * 24 * 60 * 60 * 1000;
constexpr char DEVICE_ID[] = G11_DEVICE_ID;
constexpr char TELEMETRY_TOPIC[] = "g11/" G11_ROOM_ID "/telemetry";
constexpr char COMMAND_TOPIC[] = "g11/" G11_ROOM_ID "/command";
constexpr char ACK_TOPIC[] = "g11/" G11_ROOM_ID "/ack";

struct Message {
  char json[COMMAND_CAPACITY];
};

struct Sample {
  uint64_t capturedMs;
  uint32_t sequence;
  float temperature;
  float humidity;
  int co2;
  const char *co2Status;
  bool occupied;
  bool sensorError;
};

inline esp_mqtt_client_handle_t client;
inline QueueHandle_t commands;
inline QueueHandle_t publishAcks;
inline std::atomic<bool> hasIP{false};
inline std::atomic<bool> connected{false};
inline std::atomic<bool> preferFresh{false};
inline Message incoming;
inline int incomingLength;
inline int incomingOffset;
inline uint32_t bootId;
inline uint32_t sampleCount;
inline Sample samples[SAMPLE_CAPACITY];
inline size_t firstSample;
inline size_t queuedSamples;
inline Sample pending;
inline int pendingMessageId = -1;
inline uint64_t retryAtMs;
inline uint64_t lastFreshMs;
inline bool pendingActive;
inline bool started;

inline uint64_t uptimeMs() {
  return esp_timer_get_time() / 1000;
}

inline void onWifiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
  if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) {
    clock_sync::gotIp();
    hasIP = true;
    Serial.println("Wi-Fi acquired an IP address");
  } else if (event == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
    hasIP = false;
    Serial.printf("Wi-Fi disconnected (reason %u)\n", info.wifi_sta_disconnected.reason);
  } else if (event == ARDUINO_EVENT_WIFI_STA_LOST_IP) {
    hasIP = false;
    Serial.println("Wi-Fi lost its IP address");
  }
}

inline void onMqttEvent(void *, esp_event_base_t, int32_t event, void *data) {
  const auto message = static_cast<esp_mqtt_event_handle_t>(data);
  if (event == MQTT_EVENT_CONNECTED) {
    if (esp_mqtt_client_subscribe(client, COMMAND_TOPIC, 1) < 0) {
      Serial.println("MQTT command subscription failed");
    }
    preferFresh = true;
    connected = true;
    Serial.printf("MQTT connected (Wi-Fi RSSI %ld dBm)\n", static_cast<long>(WiFi.RSSI()));
  } else if (event == MQTT_EVENT_DISCONNECTED) {
    connected = false;
    incomingLength = 0;
    Serial.println("MQTT disconnected");
  } else if (event == MQTT_EVENT_PUBLISHED) {
    xQueueSend(publishAcks, &message->msg_id, 0);
  } else if (event == MQTT_EVENT_ERROR && message->error_handle) {
    const auto error = message->error_handle;
    Serial.printf("MQTT error (type %d, socket %d)\n", error->error_type, error->esp_transport_sock_errno);
  } else if (event == MQTT_EVENT_DATA) {
    if (message->current_data_offset == 0) {
      incomingOffset = 0;
      incomingLength = 0;
      if (message->topic_len == sizeof(COMMAND_TOPIC) - 1 &&
          memcmp(message->topic, COMMAND_TOPIC, sizeof(COMMAND_TOPIC) - 1) == 0 &&
          !message->retain && message->total_data_len > 0 && message->total_data_len < COMMAND_CAPACITY) {
        incomingLength = message->total_data_len;
      }
    }
    if (incomingLength == 0 || message->current_data_offset != incomingOffset ||
        message->data_len > incomingLength - incomingOffset) {
      incomingLength = 0;
      return;
    }
    memcpy(incoming.json + incomingOffset, message->data, message->data_len);
    incomingOffset += message->data_len;
    if (incomingOffset == incomingLength) {
      incoming.json[incomingLength] = '\0';
      xQueueSend(commands, &incoming, 0);
      incomingLength = 0;
    }
  }
}

inline void begin() {
  bootId = esp_random();
  commands = xQueueCreate(4, sizeof(Message));
  publishAcks = xQueueCreate(16, sizeof(int));
  if (!commands || !publishAcks) {
    Serial.println("Cannot allocate MQTT event queues");
    return;
  }
  WiFi.onEvent(onWifiEvent);
  // Let the profile timer own retries while the control loop keeps running.
  wifi_profiles::begin(uptimeMs());

  // MQTT starts after the first IP address is available.
  esp_mqtt_client_config_t config{};
  config.broker.address.uri = G11_MQTT_URI;
  config.credentials.client_id = DEVICE_ID;
#ifdef G11_MQTT_USERNAME
  config.credentials.username = G11_MQTT_USERNAME;
  config.credentials.authentication.password = G11_MQTT_PASSWORD;
#endif
#ifdef G11_MQTT_CA_CERT
  config.broker.verification.certificate = G11_MQTT_CA_CERT;
#endif
  config.session.keepalive = 30;
  config.network.reconnect_timeout_ms = 4000;
  config.network.timeout_ms = 7000;
  config.outbox.limit = 8192;
  client = esp_mqtt_client_init(&config);
  if (!client || esp_mqtt_client_register_event(client, MQTT_EVENT_ANY, onMqttEvent, nullptr) != ESP_OK) {
    Serial.println("MQTT initialization failed");
    if (client) esp_mqtt_client_destroy(client);
    client = nullptr;
  }
}

inline bool number(const cJSON *item, double low, double high, double &result) {
  if (!cJSON_IsNumber(item) || !isfinite(item->valuedouble) ||
      item->valuedouble < low || item->valuedouble > high) return false;
  result = item->valuedouble;
  return true;
}

inline bool integer(const cJSON *item, int64_t &result) {
  double value;
  if (!number(item, 1, 9007199254740991.0, value) || floor(value) != value) return false;
  result = static_cast<int64_t>(value);
  return true;
}

inline const char *applyConfig(const cJSON *value) {
  control::Thresholds thresholds;
  if (!number(cJSON_GetObjectItemCaseSensitive(value, "temp_on"), -40, 80, thresholds.tempOn) ||
      !number(cJSON_GetObjectItemCaseSensitive(value, "temp_off"), -40, 80, thresholds.tempOff) ||
      !number(cJSON_GetObjectItemCaseSensitive(value, "co2_on"), 0, 5000, thresholds.co2On) ||
      !number(cJSON_GetObjectItemCaseSensitive(value, "co2_off"), 0, 5000, thresholds.co2Off) ||
      thresholds.tempOff >= thresholds.tempOn || thresholds.co2Off >= thresholds.co2On) {
    return "Invalid fan thresholds";
  }
  const auto on = cJSON_GetObjectItemCaseSensitive(value, "vacant_temp_on");
  const auto off = cJSON_GetObjectItemCaseSensitive(value, "vacant_temp_off");
  const auto delay = cJSON_GetObjectItemCaseSensitive(value, "vacancy_seconds");
  if (on || off || delay) {
    int64_t seconds;
    if (!number(on, thresholds.tempOn, 80, thresholds.vacantOn) ||
        !number(off, thresholds.tempOff, 80, thresholds.vacantOff) ||
        thresholds.vacantOff >= thresholds.vacantOn ||
        !integer(delay, seconds) || seconds < 5 || seconds > 1800) return "Invalid vacancy settings";
    thresholds.vacancySeconds = seconds;
  } else {
    thresholds.vacantOn = fmax(control::config.vacantOn, thresholds.tempOn);
    thresholds.vacantOff = fmax(control::config.vacantOff, thresholds.tempOff);
    thresholds.vacancySeconds = control::config.vacancySeconds;
  }
  thresholds.tempAlarm = thresholds.tempOn;
  thresholds.co2Alarm = thresholds.co2On;
  const auto temp = cJSON_GetObjectItemCaseSensitive(value, "temp_alarm");
  const auto co2 = cJSON_GetObjectItemCaseSensitive(value, "co2_alarm");
  const auto humidity = cJSON_GetObjectItemCaseSensitive(value, "humidity_alarm");
  if ((temp && !number(temp, -40, 80, thresholds.tempAlarm)) ||
      (co2 && !number(co2, 0, 5000, thresholds.co2Alarm)) ||
      (humidity && !number(humidity, 0, 100, thresholds.humidityAlarm))) {
    return "Invalid alarm thresholds";
  }
  return control::saveConfig(thresholds) ? nullptr : "Cannot save thresholds";
}

inline const char *applySchedule(const cJSON *value) {
  int64_t revision;
  if (!integer(cJSON_GetObjectItemCaseSensitive(value, "revision"), revision)) return "Invalid revision";
  if (static_cast<uint64_t>(revision) < control::schedule.revision) return "Old schedule";
  const auto windows = cJSON_GetObjectItemCaseSensitive(value, "windows");
  if (!cJSON_IsArray(windows) || cJSON_GetArraySize(windows) > control::WINDOW_LIMIT) return "Invalid schedule";
  control::Schedule schedule;
  schedule.revision = revision;
  int64_t lastEnd = 0;
  const cJSON *entry;
  cJSON_ArrayForEach(entry, windows) {
    auto &window = schedule.windows[schedule.count];
    if (!cJSON_IsArray(entry) || cJSON_GetArraySize(entry) != 2 ||
        !integer(cJSON_GetArrayItem(entry, 0), window.start) ||
        !integer(cJSON_GetArrayItem(entry, 1), window.end) ||
        window.start < lastEnd || window.end <= window.start) return "Invalid window";
    lastEnd = window.end;
    ++schedule.count;
  }
  return control::saveSchedule(schedule) ? nullptr : "Cannot save schedule";
}

inline const char *apply(const cJSON *command) {
  const int64_t now = control::clockTime();
  double expires;
  if (!now) return "Waiting for NTP";
  if (!number(cJSON_GetObjectItemCaseSensitive(command, "expires_at"), now, now + 15, expires)) {
    return "Command expired or clock out of sync";
  }
  const auto type = cJSON_GetObjectItemCaseSensitive(command, "type");
  const auto value = cJSON_GetObjectItemCaseSensitive(command, "value");
  if (!cJSON_IsString(type)) return "Invalid command";
  if (strcmp(type->valuestring, "mode") == 0 && cJSON_IsString(value)) {
    if (strcmp(value->valuestring, "manual") == 0) {
      if (!control::manualMode) control::manualFan = control::fan;
      control::manualMode = true;
    } else if (strcmp(value->valuestring, "auto") == 0) {
      control::manualMode = false;
    } else {
      return "Invalid mode";
    }
    return nullptr;
  }
  if (strcmp(type->valuestring, "fan") == 0 && cJSON_IsBool(value)) {
    if (!control::manualMode) return "Switch to manual mode first";
    control::manualFan = cJSON_IsTrue(value);
    return nullptr;
  }
  if (strcmp(type->valuestring, "config") == 0) return applyConfig(value);
  if (strcmp(type->valuestring, "schedule") == 0) return applySchedule(value);
  return "Invalid command";
}

inline void pollCommand() {
  static Message message;
  if (!commands || xQueueReceive(commands, &message, 0) != pdTRUE) return;
  auto command = cJSON_ParseWithOpts(message.json, nullptr, true);
  const auto id = cJSON_GetObjectItemCaseSensitive(command, "id");
  const auto target = cJSON_GetObjectItemCaseSensitive(command, "target");
  if (cJSON_IsString(id) && strlen(id->valuestring) == 32 &&
      strspn(id->valuestring, "0123456789abcdef") == 32 &&
      cJSON_IsString(target) && strcmp(target->valuestring, DEVICE_ID) == 0) {
    const char *reason = apply(command);
    control::update();
    char payload[320];
    snprintf(payload, sizeof(payload),
             "{\"device_id\":\"%s\",\"source\":\"hardware\",\"id\":\"%s\",\"status\":\"%s\",\"error\":\"%s\"}",
             DEVICE_ID, id->valuestring, reason ? "rejected" : "applied", reason ? reason : "");
    esp_mqtt_client_enqueue(client, ACK_TOPIC, payload, 0, 1, 0, true);
  }
  cJSON_Delete(command);
}

inline void send(bool occupied, const char *co2Status) {
  if (queuedSamples == SAMPLE_CAPACITY) {
    firstSample = (firstSample + 1) % SAMPLE_CAPACITY;
    --queuedSamples;
  }
  samples[(firstSample + queuedSamples) % SAMPLE_CAPACITY] = {
      uptimeMs(), ++sampleCount, control::temperature, control::humidity,
      control::co2, co2Status, occupied, control::sensorError};
  ++queuedSamples;
}

inline int publish(const Sample &sample, uint64_t ageMs, bool buffered) {
  char temp[16] = "null", rh[16] = "null", co2[16] = "null", measured[24] = "null";
  if (isfinite(sample.temperature)) snprintf(temp, sizeof(temp), "%.1f", sample.temperature);
  if (isfinite(sample.humidity)) snprintf(rh, sizeof(rh), "%.1f", sample.humidity);
  if (sample.co2 >= 0) snprintf(co2, sizeof(co2), "%d", sample.co2);
  const int64_t now = control::clockTime();
  if (now) snprintf(measured, sizeof(measured), "%lld", static_cast<long long>(now) - static_cast<long long>(ageMs / 1000));
  char payload[1024];
  int length = snprintf(
      payload, sizeof(payload),
      "{\"device_id\":\"%s\",\"source\":\"hardware\",\"sample_id\":\"%08lx-%08lx\","
      "\"measured_at\":%s,\"sample_age_ms\":%llu,\"buffered\":%s,"
      "\"temperature\":%s,\"humidity\":%s,\"co2\":%s,\"co2_status\":\"%s\","
      "\"occupied\":%s,\"sensor_error\":%s",
      DEVICE_ID, static_cast<unsigned long>(bootId), static_cast<unsigned long>(sample.sequence),
      measured, static_cast<unsigned long long>(ageMs), buffered ? "true" : "false",
      temp, rh, co2, sample.co2Status, sample.occupied ? "true" : "false", sample.sensorError ? "true" : "false");
  if (length < 0 || static_cast<size_t>(length) + 1 >= sizeof(payload)) return -1;
  if (buffered) {
    payload[length++] = '}';
    payload[length] = '\0';
  } else {
    const auto &t = control::config;
    const int controlLength = snprintf(
        payload + length, sizeof(payload) - length,
#ifdef G11_RELEASE
        ",\"firmware_version\":%u,\"ota_trial\":%s,\"wifi_profile\":%u"
#endif
        ",\"alarm\":%s,\"fan\":%s,\"mode\":\"%s\",\"schedule_revision\":%llu,"
        "\"profile\":\"%s\",\"vacancy_remaining_s\":%lu,\"fan_reason\":\"%s\","
        "\"config\":{\"temp_on\":%.17g,\"temp_off\":%.17g,\"co2_on\":%.17g,\"co2_off\":%.17g,"
        "\"vacant_temp_on\":%.17g,\"vacant_temp_off\":%.17g,\"vacancy_seconds\":%lu,"
        "\"temp_alarm\":%.17g,\"co2_alarm\":%.17g,\"humidity_alarm\":%.17g}}",
#ifdef G11_RELEASE
        G11_RELEASE, ota::trial ? "true" : "false", wifi_profiles::profile,
#endif
        control::alarm ? "true" : "false", control::fan ? "true" : "false",
        control::manualMode ? "manual" : "auto",
        static_cast<unsigned long long>(control::schedule.revision),
        control::vacant ? "vacant" : "occupied", (unsigned long)control::remainingSeconds, control::fanReason(),
        t.tempOn, t.tempOff, t.co2On, t.co2Off, t.vacantOn, t.vacantOff, (unsigned long)t.vacancySeconds,
        t.tempAlarm, t.co2Alarm, t.humidityAlarm);
    if (controlLength < 0 || static_cast<size_t>(controlLength) >= sizeof(payload) - length) return -1;
    length += controlLength;
  }
  return esp_mqtt_client_enqueue(client, TELEMETRY_TOPIC, payload, length, 1, 0, true);
}

inline void flushSamples(uint64_t now) {
  int messageId;
  while (xQueueReceive(publishAcks, &messageId, 0) == pdTRUE) {
    if (pendingActive && messageId == pendingMessageId) {
#ifdef G11_RELEASE
      ota::acknowledged = true;
#endif
      pendingActive = false;
      pendingMessageId = -1;
      retryAtMs = 0;
    }
  }
  if (!hasIP || !connected || now < retryAtMs) return;
  if (!pendingActive && queuedSamples) {
    const size_t newest = (firstSample + queuedSamples - 1) % SAMPLE_CAPACITY;
    const bool fresh = (preferFresh.exchange(false) || now - lastFreshMs >= FRESH_PUBLISH_INTERVAL_MS)
                       && now - samples[newest].capturedMs < FRESH_SAMPLE_MS;
    pending = samples[fresh ? newest : firstSample];
    if (!fresh) firstSample = (firstSample + 1) % SAMPLE_CAPACITY;
    --queuedSamples;
    pendingActive = true;
  }
  if (!pendingActive) return;
  const uint64_t age = now - pending.capturedMs;
  if (age >= MAX_SAMPLE_AGE_MS) {
    pendingActive = false;
    pendingMessageId = -1;
    return;
  }
  const bool buffered = pending.sequence != sampleCount || age >= FRESH_SAMPLE_MS;
  const int id = publish(pending, age, buffered);
  if (id < 0) {
    retryAtMs = now + 1000;
    Serial.println("MQTT telemetry not queued; retrying");
    return;
  }
  pendingMessageId = id;
  retryAtMs = now + PUBLISH_RETRY_MS;
  if (buffered) {
    Serial.printf("MQTT replay sample %lu (age %llu ms, %u queued)\n",
                  static_cast<unsigned long>(pending.sequence), static_cast<unsigned long long>(age),
                  static_cast<unsigned>(queuedSamples));
  } else {
    lastFreshMs = now;
  }
}

inline void poll() {
  const uint64_t now = uptimeMs();
  wifi_profiles::poll(now, hasIP);
#ifdef G11_RELEASE
  ota::poll(now, hasIP && connected);
#endif
  if (!client) return;
  clock_sync::poll(hasIP, now);
  if (!started && hasIP && now >= retryAtMs) {
    started = esp_mqtt_client_start(client) == ESP_OK;
    if (!started) {
      Serial.println("MQTT start failed; retrying");
      retryAtMs = now + 4000;
    }
  }
  pollCommand();
  flushSamples(now);
}
}
#else
namespace telemetry {
inline void begin() {}
inline void poll() {}
inline void send(bool, const char *) {}
}
#endif
