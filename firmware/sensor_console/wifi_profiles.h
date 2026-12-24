#pragma once

#include <WiFi.h>

#if defined(G11_WIFI_FALLBACK_SSID) != defined(G11_WIFI_FALLBACK_PASSWORD)
#error "Set both fallback Wi-Fi settings together"
#endif

namespace wifi_profiles {
inline unsigned profile = 1;
inline void poll(uint64_t now, bool hasIP) {
  static uint64_t nextAttempt = 0;
  static bool fallback = false;
  if (hasIP || now < nextAttempt) return;
  if (nextAttempt) WiFi.disconnect(false, false, 0);
  nextAttempt = now + 12000;
  profile = fallback ? 2U : 1U;
  Serial.printf("Wi-Fi trying profile %u\n", profile);
#ifdef G11_WIFI_FALLBACK_SSID
  if (fallback) WiFi.begin(G11_WIFI_FALLBACK_SSID, G11_WIFI_FALLBACK_PASSWORD);
  else WiFi.begin(G11_WIFI_SSID, G11_WIFI_PASSWORD);
  fallback = !fallback;
#else
  WiFi.begin(G11_WIFI_SSID, G11_WIFI_PASSWORD);
#endif
}

inline void begin(uint64_t now) {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  poll(now, false);
}
}
