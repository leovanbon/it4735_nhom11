"""Run the ESP32 profile timer with a fake Wi-Fi adapter and clock."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which('g++'), 'requires g++')
class WifiProfiles(unittest.TestCase):
    def test_retry_and_recovery(self):
        firmware = Path(__file__).resolve().parents[1] / 'firmware/sensor_console'
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'WiFi.h').write_text(r'''
#include <cassert>
#include <cstdint>
#include <string>
#define WIFI_STA 1
#define G11_WIFI_SSID "primary"
#define G11_WIFI_PASSWORD "one"
#ifdef DUAL
#define G11_WIFI_FALLBACK_SSID "secondary"
#define G11_WIFI_FALLBACK_PASSWORD "two"
#endif
struct {
  void printf(const char*, unsigned) {}
} Serial;
struct {
  std::string attempts;
  int disconnects = 0;
  void persistent(bool enabled) { assert(!enabled); }
  void mode(int mode) { assert(mode == WIFI_STA); }
  void setAutoReconnect(bool enabled) { assert(!enabled); }
  void disconnect(bool, bool, int) { ++disconnects; }
  void begin(const char *ssid, const char *password) {
    attempts += ssid[0];
    assert(password[0] == (ssid[0] == 'p' ? 'o' : 't'));
  }
} WiFi;
''')
            code = r'''
#include "wifi_profiles.h"
int main() {
  wifi_profiles::begin(500);
  wifi_profiles::poll(12499, false);
  assert(WiFi.attempts == "p" && WiFi.disconnects == 0);
  wifi_profiles::poll(12500, false);
  wifi_profiles::poll(60000, true);
  assert(WiFi.disconnects == 1);
  wifi_profiles::poll(60001, false);
#ifdef DUAL
  assert(WiFi.attempts == "psp");
  assert(wifi_profiles::profile == 1);
  wifi_profiles::poll(72001, false);
  assert(wifi_profiles::profile == 2);
#else
  assert(WiFi.attempts == "ppp");
#endif
}
'''
            for flags in ([], ['-DDUAL']):
                binary = Path(tmp, 'wifi-test')
                subprocess.run(['g++', '-std=c++17', *flags, '-I', tmp, '-I', firmware,
                                '-x', 'c++', '-', '-o', binary], input=code, text=True, check=True)
                subprocess.run([binary], check=True)
