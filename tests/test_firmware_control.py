"""Exercise the real relay controller with stub GPIO, a virtual clock and RAM-backed preferences."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which('g++'), 'requires g++')
class ProfileFirmware(unittest.TestCase):
    def test_control_and_upgrade(self):
        firmware = Path(__file__).resolve().parents[1] / 'firmware/sensor_console'
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'Arduino.h').write_text('''
#include <stdint.h>
#include <string.h>
#include <math.h>
enum {LOW, HIGH, INPUT_PULLUP, INPUT_PULLDOWN, OUTPUT};
uint32_t tick;
uint32_t millis() { return tick; }
void digitalWrite(int, int) {}
void pinMode(int, int) {}
''')
            (folder/'Preferences.h').write_text('''
#include <map>
#include <string>
struct Preferences {
  std::map<std::string, std::string> data;
  bool begin(const char*, bool) {return true;}
  size_t getBytesLength(const char* key) {return data[key].size();}
  size_t getBytes(const char* key, void* dest, size_t n) {
    return data[key].copy(static_cast<char*>(dest), n);
  }
  size_t putBytes(const char* key, const void* src, size_t n) {
    data[key].assign(static_cast<const char*>(src), n);
    return n;
  }
};
''')
            source = '''
#include "control.h"
#include <cassert>
using namespace control;
void step(uint32_t now, bool detected, const char *expected) {
  tick = now;
  observeRadar(detected, tick);
  update();
  assert(!strcmp(fanReason(), expected));
}
int main() {
  LegacyThresholds old;
  old.tempOn = 26;
  old.tempOff = 24;
  nvs.putBytes("thresholds", &old, sizeof(old));
  begin();
  assert(config.tempOn == 26 && config.tempOff == 24);
  assert(config.vacantOn == 35 && config.vacantOff == 33);
  temperature = 32;
  co2 = 600;
  step(0, false, "temperature");
  step(1000, true, "temperature");
  step(120999, false, "temperature");
  assert(remainingSeconds == 1 && fan);
  step(121000, false, "idle");
  assert(vacant && !fan);
  co2 = 1200;
  step(122000, false, "co2");
  co2 = -1;
  step(123000, false, "co2");
  co2 = 799;
  step(124000, false, "idle");
  schedule.count = 1;
  schedule.windows[0] = {1, clockTime()+600};
  step(125000, false, "schedule");
  assert(fan);
  manualMode = true;
  manualFan = false;
  step(126000, true, "manual");
  assert(!fan && !vacant);
  manualMode = false;
  step(127000, true, "temperature");
  auto changed = config;
  changed.vacancySeconds = 60;
  assert(saveConfig(changed));
  config = Thresholds{};
  begin();
  assert(config.vacancySeconds == 60 && config.tempOn == 26);
}
'''
            binary = folder/'control'
            subprocess.run(['g++', '-std=c++17', '-I', tmp, '-I', firmware,
                            '-x', 'c++', '-', '-o', binary], input=source, text=True, check=True)
            subprocess.run([binary], check=True)
