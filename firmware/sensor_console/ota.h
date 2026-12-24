#pragma once
#if __has_include("ota_config.h")
#include "ota_config.h"
#include <esp_http_client.h>
#include <esp_ota_ops.h>
#include <psa/crypto.h>
#include <string_view>
#include <Preferences.h>

#if !CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
#error "OTA requires a rollback-enabled bootloader"
#endif
static_assert(std::string_view(G11_DEVICE_ID) == G11_OTA_TARGET, "Wrong OTA device");

// Defer the Arduino core's default boot confirmation until live telemetry succeeds.
extern "C" bool verifyRollbackLater() { return true; }

namespace ota {
constexpr char URL[] = "https://iot.handsomeinformaticsclub.xyz/api/firmware/" G11_DEVICE_ID;
struct Header {
  uint32_t version;
  char device[48];
  uint8_t digest[32];
  uint8_t signature[64];
};
static_assert(sizeof(Header) == 148 && offsetof(Header, signature) == 84);

inline bool authentic(const Header &header) {
  if (std::string_view(header.device, strnlen(header.device, 48)) != G11_DEVICE_ID ||
      psa_crypto_init() != PSA_SUCCESS) return false;
  psa_key_attributes_t attributes = PSA_KEY_ATTRIBUTES_INIT;
  psa_set_key_type(&attributes, PSA_KEY_TYPE_ECC_PUBLIC_KEY(PSA_ECC_FAMILY_SECP_R1));
  psa_set_key_bits(&attributes, 256);
  psa_set_key_usage_flags(&attributes, PSA_KEY_USAGE_VERIFY_MESSAGE);
  constexpr auto algorithm = PSA_ALG_ECDSA(PSA_ALG_SHA_256);
  psa_set_key_algorithm(&attributes, algorithm);
  psa_key_id_t key;
  if (psa_import_key(&attributes, OTA_PUBLIC_KEY, sizeof(OTA_PUBLIC_KEY), &key) != PSA_SUCCESS) return false;
  const auto result = psa_verify_message(key, algorithm, reinterpret_cast<const uint8_t *>(&header),
                                        offsetof(Header, signature), header.signature, sizeof(header.signature));
  psa_destroy_key(key);
  return result == PSA_SUCCESS;
}

inline bool download(esp_http_client_handle_t http) {
  Preferences history;
  if (!history.begin("g11ota", false)) return false;
  const uint32_t floor = std::max<uint32_t>(G11_RELEASE, history.getUInt("attempt", 0));
  char release[12];
  snprintf(release, sizeof(release), "%u", (unsigned)floor);
  if (esp_http_client_set_header(http, "X-G11-Release", release) != ESP_OK ||
      esp_http_client_set_header(http, "Authorization", G11_OTA_AUTH) != ESP_OK ||
      esp_http_client_open(http, 0) != ESP_OK) return false;
  const auto length = esp_http_client_fetch_headers(http);
  const auto slot = esp_ota_get_next_update_partition(nullptr);
  Header header{};
  if (!slot || slot == esp_ota_get_running_partition() || esp_http_client_get_status_code(http) != 200 ||
      length <= (int64_t)sizeof(header) || length > slot->size + sizeof(header) ||
      esp_http_client_read_response(http, reinterpret_cast<char *>(&header), sizeof(header)) != sizeof(header) ||
      header.version <= floor || !authentic(header)) return false;

  size_t left = length - sizeof(header);
  esp_ota_handle_t writer;
  if (esp_ota_begin(slot, left, &writer) != ESP_OK) return false;
  psa_hash_operation_t hash = PSA_HASH_OPERATION_INIT;
  bool ok = psa_hash_setup(&hash, PSA_ALG_SHA_256) == PSA_SUCCESS;
  uint8_t block[1024];
  const auto start = millis();
  while (ok && left && millis() - start < 120000) {
    const int count = esp_http_client_read(http, reinterpret_cast<char *>(block), std::min(left, sizeof(block)));
    ok = count > 0 && psa_hash_update(&hash, block, count) == PSA_SUCCESS &&
         esp_ota_write(writer, block, count) == ESP_OK;
    if (ok) left -= count;
  }
  ok = ok && !left && psa_hash_verify(&hash, header.digest, sizeof(header.digest)) == PSA_SUCCESS;
  psa_hash_abort(&hash);
  if (!ok) {
    esp_ota_abort(writer);
    return false;
  }
  // Reserve this release before switching slots so rollback cannot loop on it.
  return esp_ota_end(writer) == ESP_OK &&
         history.putUInt("attempt", header.version) == sizeof(uint32_t) &&
         esp_ota_set_boot_partition(slot) == ESP_OK;
}

inline std::atomic<bool> running{false};
inline bool acknowledged = false;
inline bool trial = false;
inline void worker(void *) {
  esp_http_client_config_t config{};
  config.url = URL;
  config.cert_pem = G11_MQTT_CA_CERT;
  config.timeout_ms = 8000;
  config.disable_auto_redirect = true;
  auto http = esp_http_client_init(&config);
  if (http) {
    const bool ready = download(http);
    esp_http_client_cleanup(http);
    if (ready) {
      Serial.println("OTA verified, rebooting");
      esp_restart();
    }
  }
  running = false;
  vTaskDelete(nullptr);
}

inline void poll(uint64_t now, bool online) {
  static const bool initialized = [] {
    Serial.println(G11_OTA_MARKER);
    esp_ota_img_states_t state;
    trial = esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
           state == ESP_OTA_IMG_PENDING_VERIFY;
    return true;
  }();
  (void)initialized;
  if (trial) {
    if (now >= 180000) {
      Serial.println("OTA trial timed out, requesting rollback");
      esp_ota_mark_app_invalid_rollback_and_reboot();
      return;
    }
    if (now >= 30000 && acknowledged && online && esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
      trial = false;
      Serial.println("OTA trial confirmed");
    }
    return;
  }
  static uint64_t next = 60000;
  if (!online || now < next || running) return;
  next = now + 300000;
  running = true;
  if (xTaskCreate(worker, "ota", 10240, nullptr, 1, nullptr) != pdPASS) running = false;
}
}
#endif
