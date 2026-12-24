#pragma once

#define G11_WIFI_SSID "TEN_WIFI_2_4_GHZ"
#define G11_WIFI_PASSWORD "MAT_KHAU_WIFI"
// Optional second 2.4 GHz network. Enable both settings together.
// #define G11_WIFI_FALLBACK_SSID "BACKUP_NETWORK"
// #define G11_WIFI_FALLBACK_PASSWORD "BACKUP_PASSWORD"
#define G11_MQTT_URI "mqtt://192.168.1.10:18883"

#define G11_ROOM_ID "room01"
#define G11_DEVICE_ID "esp32-room01-01"

// GPIO connected to the LD2420 presence output. Defaults to 33.
// #define G11_PRESENCE_PIN 32

// Set to 1 for a relay module with the H jumper selected.
// #define G11_RELAY_ACTIVE_HIGH 1

// Optional: use a VPS URL with a Date header on its HTTP 200 response.
// It must be HTTPS and use the trust anchor defined in G11_MQTT_CA_CERT.
// #define G11_CLOCK_HTTPS_URL "https://iot.example.org/"
