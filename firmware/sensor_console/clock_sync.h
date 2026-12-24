#pragma once

#include <Arduino.h>
#include <atomic>
#include <esp_sntp.h>

#ifndef G11_NTP_SERVER
#define G11_NTP_SERVER "pool.ntp.org"
#endif

#if defined(G11_CLOCK_HTTPS_URL) && defined(G11_MQTT_CA_CERT)
#include <esp_http_client.h>
#include <string_view>
#include <strings.h>
#include <sys/time.h>
#include <time.h>
#endif

namespace clock_sync {
inline std::atomic<bool> restartSntp{false};

#if defined(G11_CLOCK_HTTPS_URL) && defined(G11_MQTT_CA_CERT)
constexpr uint32_t SNTP_FRESH_MS = 4UL * 60 * 60 * 1000;
constexpr uint32_t HTTPS_FRESH_MS = 15UL * 60 * 1000;
constexpr uint64_t HTTPS_START_DELAY_MS = 8000;
constexpr uint64_t HTTPS_RETRY_MS = 30000;
constexpr char HTTPS_URL[] = G11_CLOCK_HTTPS_URL;
static_assert(sizeof(HTTPS_URL) > sizeof("https://") &&
              std::string_view(HTTPS_URL).substr(0, 8) == "https://",
              "G11_CLOCK_HTTPS_URL must use HTTPS");

inline std::atomic<uint32_t> lastSntpSync{0};
inline std::atomic<uint32_t> lastHttpsSync{0};
inline std::atomic<bool> httpsRunning{false};
inline uint64_t nextHttpsAttempt;

inline bool syncedRecently(uint32_t lastSync, uint32_t interval) {
  return lastSync != 0 && static_cast<uint32_t>(millis() - lastSync) < interval;
}

inline void onSntpSync(struct timeval *) {
  lastSntpSync = millis();
}

inline esp_err_t readDateHeader(esp_http_client_event_t *event) {
  if (event->event_id != HTTP_EVENT_ON_HEADER || strcasecmp(event->header_key, "Date") != 0) {
    return ESP_OK;
  }
  tm utc{};
  const char *end = strptime(event->header_value, "%a, %d %b %Y %H:%M:%S GMT", &utc);
  if (end && *end == '\0' && utc.tm_year >= 124 && utc.tm_year < 200) {
    // configTime(0, 0, ...) sets the system timezone to UTC before this request.
    *static_cast<time_t *>(event->user_data) = mktime(&utc);
  }
  return ESP_OK;
}

inline void syncFromHttps(void *) {
  time_t epoch = 0;
  esp_http_client_config_t config{};
  config.url = HTTPS_URL;
  config.cert_pem = G11_MQTT_CA_CERT;
  config.event_handler = readDateHeader;
  config.user_data = &epoch;
  config.timeout_ms = 2500;
  auto client = esp_http_client_init(&config);
  if (client) {
    esp_http_client_set_header(client, "Cache-Control", "no-cache");
    if (esp_http_client_open(client, 0) == ESP_OK &&
        esp_http_client_fetch_headers(client) >= 0 &&
        esp_http_client_get_status_code(client) == 200 &&
        epoch > 0 && !syncedRecently(lastSntpSync, SNTP_FRESH_MS)) {
      const timeval time{epoch, 0};
      if (settimeofday(&time, nullptr) == 0) {
        lastHttpsSync = millis();
        Serial.println("Clock synchronized via HTTPS");
      }
    }
    esp_http_client_cleanup(client);
  }
  httpsRunning = false;
  vTaskDelete(nullptr);
}
#endif

inline void gotIp() {
  restartSntp = true;
}

inline void poll(bool hasIp, uint64_t now) {
  if (!hasIp) return;
  if (restartSntp.exchange(false)) {
#if defined(G11_CLOCK_HTTPS_URL) && defined(G11_MQTT_CA_CERT)
    esp_sntp_set_time_sync_notification_cb(onSntpSync);
    nextHttpsAttempt = now + HTTPS_START_DELAY_MS;
#endif
    configTime(0, 0, G11_NTP_SERVER, "time.cloudflare.com", "time.nist.gov");
  }
#if defined(G11_CLOCK_HTTPS_URL) && defined(G11_MQTT_CA_CERT)
  if (now >= nextHttpsAttempt &&
      !syncedRecently(lastSntpSync, SNTP_FRESH_MS) &&
      !syncedRecently(lastHttpsSync, HTTPS_FRESH_MS) &&
      !httpsRunning.exchange(true)) {
    nextHttpsAttempt = now + HTTPS_RETRY_MS;
    if (xTaskCreate(syncFromHttps, "clock_https", 6144, nullptr, 1, nullptr) != pdPASS) {
      httpsRunning = false;
    }
  }
#endif
}
}
