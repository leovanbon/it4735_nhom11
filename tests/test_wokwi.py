import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1] / 'firmware/wokwi-sensors'


class WokwiDiagram(unittest.TestCase):
    def test_sample_wiring(self):
        diagram = json.loads((PROJECT/'diagram.json').read_text())
        parts = {p['id']: p for p in diagram['parts']}
        self.assertEqual(len(parts), len(diagram['parts']))
        wires = {frozenset((a, b)) for a, b, *_ in diagram['connections']}
        for wire in wires:
            for endpoint in wire:
                name, pin = endpoint.split(':')
                if name == '$serialMonitor':
                    continue
                kind = parts[name]['type']
                if kind.startswith('chip-'):
                    chip = json.loads((PROJECT/(kind[5:] + '.chip.json')).read_text())
                    self.assertIn(pin, chip['pins'])
        for path in [
            ('presence:OT2', 'esp:D32'), ('esp:D23', 'occupancyResistor:1'),
            ('occupancyResistor:2', 'occupancy:A'), ('occupancy:C', 'occupancyGround:GND'),
            ('occupancyGround:GND', 'commonGround:GND'), ('esp:D26', 'relay:IN'),
            ('relay:NO', 'loadResistor:1'), ('esp:D25', 'alarmResistor:2'),
            ('esp:D27', 'dhtBoard:7t.c'), ('esp:RX2', 'co2:TXD'), ('esp:TX2', 'co2:RXD'),
        ]:
            self.assertIn(frozenset(path), wires)
        self.assertIn('pin_init("OT2", OUTPUT_LOW)', (PROJECT/'ld2420.chip.c').read_text())
        self.assertEqual(parts['occupancy']['attrs']['color'], 'green')
        self.assertEqual(parts['occupancyResistor']['attrs']['value'], '330')
        self.assertEqual(parts['pullup']['attrs']['value'], '10000')

    def test_offline_export(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)/'sketch'
            subprocess.run([sys.executable, PROJECT/'export.py', target], check=True)
            self.assertEqual({p.name for p in target.iterdir()}, {
                'sketch.ino', 'control.h', 'telemetry.h', 'libraries.txt', 'diagram.json',
                'ld2420.chip.c', 'ld2420.chip.json', 'mh-z19.chip.c', 'mh-z19.chip.json'})
            sketch = (target/'sketch.ino').read_text()
            self.assertTrue(sketch.startswith('#define G11_PRESENCE_PIN 32\n#define G11_RELAY_ACTIVE_HIGH 1\n'))
