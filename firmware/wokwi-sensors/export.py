"""Assemble a standalone Wokwi project without copying local credentials."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 'sensor_console'


def export(destination):
    destination.mkdir(parents=True)
    for name in ('diagram.json', 'ld2420.chip.json', 'ld2420.chip.c',
                 'mh-z19.chip.json', 'mh-z19.chip.c'):
        (destination / name).write_bytes((HERE / name).read_bytes())
    for name in ('control.h', 'telemetry.h'):
        (destination / name).write_bytes((SOURCE / name).read_bytes())
    sketch = (SOURCE / 'sensor_console.ino').read_text()
    (destination / 'sketch.ino').write_text(
        '#define G11_PRESENCE_PIN 32\n#define G11_RELAY_ACTIVE_HIGH 1\n' + sketch)
    (destination / 'libraries.txt').write_text('DHT sensor library\nAdafruit Unified Sensor\n')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 export.py NEW_DIRECTORY')
    export(Path(sys.argv[1]))
